"""Dia Gold CRM - application entry point.

Run:  python main.py
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Testing on the demo database (Windows: "Open DEMO (testing).bat"):
#   DiaGoldCRM --demo            the demo data in ~/DiaGoldDemo, loaded on first run
#   DiaGoldCRM --demo --reset    throw the demo away and start it again
# Set before anything reads diagold.config, which fixes the data folder. The
# working database is never touched in demo mode.
DEMO = "--demo" in sys.argv
if DEMO:
    _demo_dir = Path.home() / "DiaGoldDemo"
    if "--reset" in sys.argv and _demo_dir.exists():
        shutil.rmtree(_demo_dir)
    os.environ["DIAGOLD_DATA_DIR"] = str(_demo_dir)


def _o2d_sync_once() -> int:
    """DiaGoldCRM --o2d-sync: one O2D Google Sheet sync and out - for Windows
    Task Scheduler on the server, so the sheet stays current even when nobody
    has the app open (2 Dec 2026)."""
    from diagold.db.session import SessionLocal, init_db
    from diagold.services import o2d_sheet
    init_db()
    with SessionLocal() as s:
        ok, text = o2d_sheet.run_and_log(s)
    print(text)
    return 0 if ok else 1


if "--o2d-sync" in sys.argv:
    sys.exit(_o2d_sync_once())

from PySide6.QtWidgets import QApplication, QMessageBox

from diagold import APP_NAME
from diagold.db.session import init_db
from diagold.ui.login import LoginDialog
from diagold.ui.main_window import MainWindow
from diagold.ui.style import APP_QSS, build_palette


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Dia Gold")
    app.setStyle("Fusion")
    app.setPalette(build_palette())   # before the sheet: the sheet wins where both speak
    app.setStyleSheet(APP_QSS)
    from diagold.ui.manual_input import install
    install(app)          # every input typed by hand - no drop-down lists (16 Nov)
    from diagold.ui.reports import wait_for_reports
    app.aboutToQuit.connect(wait_for_reports)   # never quit with a report still loading

    try:
        init_db()
        from diagold.services import images
        images.refresh()      # list the photo folders in the background (17 Nov T-07)
        if DEMO:
            from diagold.db.session import SessionLocal
            from diagold.services.demo_data import load_demo
            with SessionLocal() as session:
                load_demo(session)      # idempotent: only the first run adds it
                session.commit()
    except Exception as exc:  # noqa: BLE001 - the user sees this, not a traceback
        from diagold.config import DB_LABEL, IS_SERVER
        if IS_SERVER:
            QMessageBox.critical(
                None, f"{APP_NAME} — could not reach the database server",
                f"{exc}\n\nThe server is:\n{DB_LABEL}  (server.ini)\n\nCheck the "
                "server is on and this PC is on the office network, then try again. "
                "Nothing has been changed.")
            return 1
        QMessageBox.critical(
            None, f"{APP_NAME} — could not open the data file",
            f"{exc}\n\nThe file is:\n{DB_LABEL}\n\nNothing has been changed. Send "
            "this message to the developer; a copy of that file lets us fix it.")
        return 1

    while True:
        login = LoginDialog()
        if login.exec() != LoginDialog.DialogCode.Accepted or login.current_user is None:
            return 0

        window = MainWindow(login.current_user)
        if DEMO:
            window.setWindowTitle(window.windowTitle() + "  —  DEMO DATA (testing)")
        window.show()
        from diagold.ui.o2d import start_auto_sync
        start_auto_sync(window)   # O2D Google Sheet, on the PC chosen for it
        from diagold.ui.updater import StartupCheck
        window._update_check = StartupCheck(window, login.current_user)   # a newer version?
        if login.current_user.is_superuser:
            from diagold.db.session import SessionLocal
            from diagold.services import admin as _admin
            from diagold.services import auth as _authsvc
            with SessionLocal() as _s:
                _n = _admin.unseen_negative_alerts(_s)
                _req = len(_authsvc.pending_requests(_s))
                _s.commit()
            if _req:
                QMessageBox.information(window, "Login requests",
                                        f"{_req} new login request(s) waiting.\n\n"
                                        "Tools ▸ Login Requests to accept or reject.")
            if _n:
                QMessageBox.warning(window, "Negative stock",
                                    f"Stock was taken below zero {_n} time(s) since you last "
                                    "looked.\n\nTools ▸ Negative Stock Alerts for who, when "
                                    "and what.")
        app.exec()

        if not window._relogin_requested():
            return 0
        # else: loop back to the login screen


if __name__ == "__main__":
    sys.exit(main())
