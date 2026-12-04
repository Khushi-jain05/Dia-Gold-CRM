"""admin / admin is for the first run only: the login screen shows it only
while it works, and logging in with it asks for a new password first.

    QT_QPA_PLATFORM=offscreen python tests/default_admin.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-admin-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox
app = QApplication.instance() or QApplication(sys.argv)
from sqlalchemy import select
from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.db.models import User
from diagold.services import auth
from diagold.ui import login as L

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label)
    else:
        fails.append(label)
        print("  FAIL", label, repr(got), f"(want {want!r})")


QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.critical = staticmethod(lambda *a, **k: None)


def hint_shown() -> bool:
    return any("First run" in w.text() for w in L.LoginDialog().findChildren(QLabel))


with SessionLocal() as s:
    check("first run open", auth.default_admin_open(s), True)
check("hint on first run", hint_shown(), True)

# Cancel the new password: no login.
L.NewPasswordDialog.exec = lambda self: QDialog.DialogCode.Rejected
d = L.LoginDialog()
d.username.setText("admin")
d.password.setText("admin")
d._attempt()
check("cancel = not logged in", (d.result(), d.current_user), (0, None))

# Same password again is refused.
with SessionLocal() as s:
    uid = s.scalar(select(User.id).where(User.username == "admin"))
    try:
        auth.change_password(s, uid, "admin", "admin")
        check("same password refused", False, True)
    except auth.AuthError:
        check("same password refused", True, True)


def set_new(self):
    self.pw.setText("Dg#2026")
    self.pw2.setText("Dg#2026")
    self._save()
    return self.result()


L.NewPasswordDialog.exec = set_new
d = L.LoginDialog()
d.username.setText("admin")
d.password.setText("admin")
d._attempt()
check("new password then in", d.result(), QDialog.DialogCode.Accepted.value)
with SessionLocal() as s:
    check("admin/admin closed", auth.default_admin_open(s), False)
    try:
        auth.authenticate(s, "admin", "admin")
        check("old login refused", False, True)
    except auth.AuthError:
        check("old login refused", True, True)
    check("new login works", auth.authenticate(s, "admin", "Dg#2026").username, "admin")
check("hint gone", hint_shown(), False)

print(f"\n{passes} passed, {len(fails)} failed")
sys.stdout.flush()
os._exit(1 if fails else 0)
