"""Login requests (1 Dec video): a new user asks for a login from the login
screen; it works only after an administrator accepts it with a role.

    python tests/login_requests.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-login-")

from sqlalchemy import select

from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.db.models import Role, User
from diagold.services import auth

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


def login(uid, pw):
    with SessionLocal() as s:
        try:
            return auth.authenticate(s, uid, pw).username
        except auth.AuthError as exc:
            return str(exc)


with SessionLocal() as s:
    check("existing admin unaffected", login("admin", "admin"), "admin")
    auth.request_login(s, "roj", "Roj Kumar", "pass1", "98290", "Stone Issue")
    for bad in (("roj", "Another", "pass1"), ("", "X", "pass1"), ("x2", "X", "pw")):
        try:
            auth.request_login(s, *bad)
            check(f"refused {bad[:2]}", False, True)
        except auth.AuthError:
            check(f"refused {bad[:2]}", True, True)
check("waiting -> told so", "waiting for an administrator" in login("roj", "pass1"), True)
check("wrong password still just invalid", login("roj", "nope"), "Invalid username or password.")
with SessionLocal() as s:
    pend = auth.pending_requests(s)
    check("one request listed", [u.username for u in pend], ["roj"])
    role = s.scalar(select(Role))
    rid = role.id if role else None
    auth.decide_request(s, pend[0].id, True, rid, "Mahendra Ji")
check("accepted -> logs in", login("roj", "pass1"), "roj")
with SessionLocal() as s:
    u = s.scalar(select(User).where(User.username == "roj"))
    check("accepted by / role", (u.approved_by, u.role_id, u.is_active), ("Mahendra Ji", rid, True))
    check("nothing waiting now", auth.pending_requests(s), [])
    auth.request_login(s, "baddie", "Bad", "pass2")
    auth.decide_request(s, auth.pending_requests(s)[0].id, False, None, "Vishal Sir")
check("rejected -> told so", "not accepted" in login("baddie", "pass2"), True)

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
