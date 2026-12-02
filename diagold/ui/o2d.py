"""Tools > O2D Google Sheet: the link to the client's O2D tracker (2 Dec 2026).

The settings (sheet link, Google key file, tabs, start date, which PC syncs,
the doer name and CRM processes of every step), a Test Connection / Sync Now,
and the background sync that keeps the sheet up to date every few minutes on
the one PC chosen for it - see services/o2d_sheet.py.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QTextEdit, QWidget)

from diagold.db.session import SessionLocal
from diagold.services import o2d_sheet as O
from diagold.services import settings
from diagold.ui.numbox import SpinBox
from diagold.ui.production import _Screen, _info, _warn


class _SyncRun(QThread):
    """One sync off the screen's thread - Google can take a few seconds."""
    done = Signal(bool, str)

    def __init__(self, test_only: bool = False) -> None:
        super().__init__()
        self.test_only = test_only

    def run(self) -> None:
        with SessionLocal() as s:
            if self.test_only:
                try:
                    client = O.SheetsClient.from_settings(s)
                    title, tabs = client.title()
                except Exception as exc:  # noqa: BLE001 - shown to the user
                    self.done.emit(False, str(exc))
                    return
                main = O._opt(s, O.MAIN_TAB) or O.DEFAULT_MAIN_TAB
                form = O._opt(s, O.FORM_TAB) or O.DEFAULT_FORM_TAB
                missing = [t for t in (main, form) if t not in tabs]
                msg = f"Connected to “{title}” as {client.email}."
                if missing:
                    msg += "\nTabs not found in the sheet: " + ", ".join(missing)
                self.done.emit(not missing, msg)
                return
            ok, text = O.run_and_log(s)
            self.done.emit(ok, text)


class O2DSheetWidget(_Screen):
    def __init__(self, user=None, parent=None):
        super().__init__("O2D Google Sheet", with_picker=False, scroll=True, parent=parent)
        self.header.hide()
        self.user = user
        self.button("Save", self._save, primary=True)
        self.button("Test Connection", lambda: self._run(True))
        self.button("Sync Now", lambda: self._run(False))
        self.button("Send Everything Again", self._resend)
        self.button("Exit", self.close_requested.emit, secondary=True)
        self._thread: _SyncRun | None = None

        form = QFormLayout()
        self.enabled = QCheckBox("Keep the O2D sheet up to date from the CRM")
        self.sheet = QLineEdit()
        self.sheet.setPlaceholderText("https://docs.google.com/spreadsheets/d/…/edit")
        self.key = QLineEdit()
        self.key.setPlaceholderText("C:\\DiaGoldCRM\\google_key.json")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        key_row = QHBoxLayout()
        key_row.addWidget(self.key, 1)
        key_row.addWidget(browse)
        key_w = QWidget()
        key_w.setLayout(key_row)
        key_row.setContentsMargins(0, 0, 0, 0)
        self.main_tab = QLineEdit()
        self.form_tab = QLineEdit()
        self.from_date = QLineEdit()
        self.from_date.setPlaceholderText("dd-mm-yyyy")
        self.interval = SpinBox()
        self.interval.setRange(1, 240)
        self.interval.setSuffix(" min")
        self.this_pc = QCheckBox(f"This PC ({O.this_pc()}) does the sync")
        self.host = QLabel("")
        self.host.setObjectName("Muted")
        form.addRow("", self.enabled)
        form.addRow("Sheet link", self.sheet)
        form.addRow("Google key file", key_w)
        form.addRow("Main tab", self.main_tab)
        form.addRow("Form tab", self.form_tab)
        form.addRow("Jobs made from", self.from_date)
        form.addRow("Sync every", self.interval)
        form.addRow("", self.this_pc)
        form.addRow("", self.host)
        self.outer.addLayout(form)

        h = QLabel("Steps: the doer's name on the Form tab and the CRM processes whose "
                   "Receive marks the step Done (codes or names, comma separated). "
                   "Assortment = Stone Issue, Tag = Stock No, Parcel = Dispatch.")
        h.setWordWrap(True)
        h.setObjectName("Muted")
        self.outer.addWidget(h)
        self.grid = QTableWidget(0, 4)
        self.grid.setHorizontalHeaderLabels(["Step", "Sheet columns", "Doer name (Form tab)",
                                             "CRM processes"])
        self.grid.verticalHeader().setVisible(False)
        self.grid.horizontalHeader().setStretchLastSection(True)
        self.outer.addWidget(self.grid)
        self.last = QTextEdit()
        self.last.setReadOnly(True)
        self.last.setMaximumHeight(110)
        self.outer.addWidget(QLabel("Last sync"))
        self.outer.addWidget(self.last)
        self.load()

    def load(self) -> None:
        with SessionLocal() as s:
            g = lambda k, d="": settings.get_setting(s, k, d)  # noqa: E731
            self.enabled.setChecked(g(O.ENABLED) == "1")
            self.sheet.setText(g(O.SHEET))
            self.key.setText(g(O.KEY_FILE))
            self.main_tab.setText(g(O.MAIN_TAB) or O.DEFAULT_MAIN_TAB)
            self.form_tab.setText(g(O.FORM_TAB) or O.DEFAULT_FORM_TAB)
            self.from_date.setText(g(O.FROM_DATE) or datetime.now().strftime("%d-%m-%Y"))
            self.interval.setValue(O.interval_minutes(s))
            host = g(O.HOST)
            self.this_pc.setChecked(bool(host) and host.lower() == O.this_pc().lower())
            self.host.setText(f"Syncing PC: {host or '(none chosen)'}")
            step_list = O.steps(s)
            self.last.setPlainText(f"{g(O.LAST_RUN)}\n{g(O.LAST_RESULT)}".strip())
        self.grid.setRowCount(len(step_list))
        for i, st in enumerate(step_list):
            fixed = {"stone_pol": "Stone Issue (polki)", "stone_dia": "Stone Issue (diamond)",
                     "tag": "Stock No (tag)", "dispatch": "Dispatch (Ship Date)"}
            vals = [st.title, f"{st.actual} / {st.status}", st.form,
                    fixed.get(st.source, st.processes)]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (0, 1) or st.source in fixed and c == 3:
                    it.setFlags(it.flags() & ~it.flags().ItemIsEditable)
                self.grid.setItem(i, c, it)
        self.grid.resizeColumnsToContents()
        self._steps = step_list

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Google key file", "", "JSON (*.json)")
        if path:
            self.key.setText(path)

    def _save(self) -> bool:
        if self.from_date.text().strip():
            try:
                datetime.strptime(self.from_date.text().strip(), "%d-%m-%Y")
            except ValueError:
                _warn(self, "O2D Google Sheet", "Jobs made from: a date as dd-mm-yyyy.")
                return False
        who = getattr(self.user, "username", "")
        with SessionLocal() as s:
            put = lambda k, v: settings.set_setting(s, k, v, who)  # noqa: E731
            # Another sheet: what was written to the old one is not on it.
            if O.sheet_id(settings.get_setting(s, O.SHEET, "")) != O.sheet_id(self.sheet.text()):
                O.forget_sent(s)
            put(O.ENABLED, "1" if self.enabled.isChecked() else "0")
            put(O.SHEET, self.sheet.text().strip())
            put(O.KEY_FILE, self.key.text().strip())
            put(O.MAIN_TAB, self.main_tab.text().strip() or O.DEFAULT_MAIN_TAB)
            put(O.FORM_TAB, self.form_tab.text().strip() or O.DEFAULT_FORM_TAB)
            put(O.FROM_DATE, self.from_date.text().strip())
            put(O.INTERVAL, str(self.interval.value()))
            host = settings.get_setting(s, O.HOST, "")
            if self.this_pc.isChecked():
                host = O.this_pc()
            elif host.lower() == O.this_pc().lower():
                host = ""
            put(O.HOST, host)
            rows = {}
            for i, st in enumerate(self._steps):
                rows[st.key] = {"form": (self.grid.item(i, 2).text() if self.grid.item(i, 2)
                                         else "").strip()}
                if st.source in ("process", "none"):
                    rows[st.key]["processes"] = (self.grid.item(i, 3).text()
                                                 if self.grid.item(i, 3) else "").strip()
            O.save_steps(s, rows, who)
            s.commit()
        self.load()
        _info(self, "O2D Google Sheet", "Saved.")
        return True

    def _resend(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(
                self, "O2D Google Sheet",
                "Write every job's steps and the Form tab's Done lines again on the next "
                "sync?\n\nOnly for a sheet put back to an earlier version - on a sheet that "
                "already has them, the Form tab gets the Done lines twice.") \
                != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as s:
            n = O.forget_sent(s)
            s.commit()
        _info(self, "O2D Google Sheet", f"Done ({n} records). Press Sync Now.")

    def _run(self, test_only: bool) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        if not self._save():
            return
        self.last.setPlainText("Working…")
        self._thread = _SyncRun(test_only)
        self._thread.done.connect(self._finished)
        self._thread.start()

    def _finished(self, ok: bool, text: str) -> None:
        self.last.setPlainText(text)
        (_info if ok else _warn)(self, "O2D Google Sheet", text)


class AutoSync(QObject):
    """The background sync on the chosen PC: checks every minute whether the
    interval has passed. A sync that fails (no internet) is simply tried again
    next time - nothing in the CRM waits on it."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._thread: _SyncRun | None = None
        self._last: datetime | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(60_000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        QTimer.singleShot(15_000, self.tick)

    def tick(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        try:
            with SessionLocal() as s:
                if not O.is_sync_pc(s):
                    return
                every = O.interval_minutes(s)
        except Exception:  # noqa: BLE001 - the database is away; try next minute
            return
        if self._last and (datetime.now() - self._last).total_seconds() < every * 60 - 5:
            return
        self._last = datetime.now()
        self._thread = _SyncRun(False)
        self._thread.start()


def start_auto_sync(window) -> AutoSync:
    window._o2d_sync = AutoSync(window)
    return window._o2d_sync
