"""Tools > Software Update: the new version from the cloud, from inside the
app (client's list 1 Dec, item 8) - see services/updater.py."""
from __future__ import annotations

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QTextEdit

from diagold import __version__
from diagold.db.session import SessionLocal
from diagold.services import updater as U
from diagold.ui.production import _Screen, _info, _warn


class _Check(QThread):
    done = Signal(object, str)

    def run(self) -> None:
        try:
            self.done.emit(U.latest(), "")
        except Exception as exc:  # noqa: BLE001 - shown to the user
            self.done.emit(None, str(exc))


class _Fetch(QThread):
    progress = Signal(int, int)
    done = Signal(object, str)

    def __init__(self, rel: U.Release) -> None:
        super().__init__()
        self.rel = rel

    def run(self) -> None:
        try:
            self.done.emit(U.download(self.rel, lambda d, t: self.progress.emit(d, t)), "")
        except Exception as exc:  # noqa: BLE001 - shown to the user
            self.done.emit(None, str(exc))


class SoftwareUpdateWidget(_Screen):
    def __init__(self, user=None, parent=None):
        super().__init__("Software Update", with_picker=False, parent=parent)
        self.header.hide()
        self.user = user
        self.button("Check for Update", self.check, primary=True)
        self.b_update = self.button("Backup and Update Now", self.update_now)
        self.b_update.setEnabled(False)
        self.button("Exit", self.close_requested.emit, secondary=True)
        self.state = QLabel(f"This version: v{__version__}")
        self.state.setWordWrap(True)
        self.outer.addWidget(self.state)
        self.notes = QTextEdit()
        self.notes.setReadOnly(True)
        self.outer.addWidget(self.notes, 1)
        how = QLabel("Update: a backup of the database first, then the new version is "
                     "downloaded and put in place of this one (server.ini and backup.bat are "
                     "kept), and the app opens again. Do it on the server first, with the app "
                     "closed on every other PC; then on each PC. Needs internet.")
        how.setWordWrap(True)
        how.setObjectName("Muted")
        self.outer.addWidget(how)
        self.rel: U.Release | None = None
        self._t = None
        QTimer.singleShot(200, self.check)

    def check(self) -> None:
        self.state.setText(f"This version: v{__version__} - checking…")
        self._t = _Check()
        self._t.done.connect(self._checked)
        self._t.start()

    def _checked(self, rel, err: str) -> None:
        if rel is None:
            self.state.setText(f"This version: v{__version__}. {err}")
            return
        self.rel = rel
        self.notes.setPlainText(rel.notes)
        if U.is_newer(rel.tag):
            admin = bool(getattr(self.user, "is_superuser", False))
            text = f"This version: v{__version__}. New: {rel.tag} is available."
            if not U.can_install():
                text += " (Updating from here works in the Windows app.)"
            elif not admin:
                text += " Only an administrator can update."
            self.state.setText(text)
            self.b_update.setEnabled(U.can_install() and admin)
        else:
            self.state.setText(f"This version: v{__version__} - up to date (latest {rel.tag}).")
            self.b_update.setEnabled(False)

    def update_now(self) -> None:
        if self.rel is None:
            return
        if QMessageBox.question(
                self, "Software Update",
                f"Update to {self.rel.tag}?\n\nClose Dia Gold CRM on every other PC first. A "
                "backup is taken, the app closes, updates and opens again.") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            from diagold.services import admin as A
            with SessionLocal() as s:
                path = A.backup_now(s)
        except Exception as exc:  # noqa: BLE001 - never update without a backup
            _warn(self, "Software Update", f"The backup failed, nothing was changed:\n{exc}")
            return
        self.state.setText(f"Backup: {path}. Downloading {self.rel.tag}…")
        self.b_update.setEnabled(False)
        self._t = _Fetch(self.rel)
        self._t.progress.connect(lambda d, t: self.state.setText(
            f"Backup taken. Downloading {self.rel.tag}… "
            + (f"{d * 100 // t}%" if t else f"{d // (1 << 20)} MB")))
        self._t.done.connect(self._fetched)
        self._t.start()

    def _fetched(self, new, err: str) -> None:
        if new is None:
            _warn(self, "Software Update", f"{err}\n\nNothing was changed.")
            self.b_update.setEnabled(True)
            return
        U.install(new)
        _info(self, "Software Update", "The app closes now and opens again updated.")
        QApplication.instance().quit()


class StartupCheck:
    """A quiet look for a newer version a little after an administrator logs
    in; a newer one is mentioned once, pointing to Tools > Software Update."""

    def __init__(self, window, user) -> None:
        self.window, self.user, self._t = window, user, None
        if getattr(user, "is_superuser", False):
            QTimer.singleShot(30_000, self._go)

    def _go(self) -> None:
        self._t = _Check()
        self._t.done.connect(self._done)
        self._t.start()

    def _done(self, rel, err: str) -> None:
        if rel is not None and U.is_newer(rel.tag):
            QMessageBox.information(
                self.window, "Software Update",
                f"A new version {rel.tag} is available (this is v{__version__}).\n\n"
                "Tools ▸ Software Update to install it.")
