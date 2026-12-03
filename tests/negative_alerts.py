"""Negative stock (1 Dec video): a warning, and stock taken below zero after
it is kept for the admin (Negative Stock Alerts, login notice).

    python tests/negative_alerts.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-neg-")

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.services.demo_data import load_demo
with SessionLocal() as _s:
    load_demo(_s)
    _s.commit()
from diagold.db.models import Location, MaterialStock, StoneSku
from diagold.services import admin as A
from diagold.services import auth
from diagold.services import inventory as INV
from diagold.services import production as P
from diagold.services import settings

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


class U:
    id, username, full_name, is_superuser = None, "rohit", "Rohit Singh", False


with SessionLocal() as s:
    check("default is warn", INV.negative_mode(s), "warn")
    auth.set_session_user(U())
    row = s.scalar(select(MaterialStock).where(MaterialStock.material_class == "stone",
                                               MaterialStock.pcs > 0))
    loc, sku = s.get(Location, row.location_id), s.get(StoneSku, row.ref_id)
    have = int(row.pcs)
    # within stock: no alert
    P.adjust_stock(s, loc.id, "stone", sku.id, -1, Decimal("0.01"), size=row.size,
                   kind="outward", ref_kind="stone_issue", ref_no=901, allow_negative=True)
    check("no alert inside the stock", A.negative_alerts(s, date(2000, 1, 1), date(2100, 1, 1)), [])
    # past the stock, after the warning
    P.adjust_stock(s, loc.id, "stone", sku.id, -(have + 5), Decimal("-1"), size=row.size,
                   kind="outward", ref_kind="stone_issue", ref_no=902, allow_negative=True)
    al = A.negative_alerts(s, date(2000, 1, 1), date(2100, 1, 1))
    check("one alert", len(al), 1)
    check("who", al[0]["user"], "Rohit Singh")
    check("which voucher", al[0]["voucher"], "stone issue 902")
    check("where / what", (al[0]["location"], al[0]["item"]), (loc.name, sku.sku_code))
    check("went below zero", al[0]["now"].startswith("-"), True)
    check("admin told once", A.unseen_negative_alerts(s), 1)
    check("not told again", A.unseen_negative_alerts(s), 0)
    # stock coming back to a location below zero is no alert
    P.adjust_stock(s, loc.id, "stone", sku.id, 2, Decimal("0.1"), size=row.size,
                   kind="return", ref_kind="inv_return", ref_no=903, allow_negative=True)
    check("a return is no alert", len(A.negative_alerts(s, date(2000, 1, 1), date(2100, 1, 1))), 1)
    # block: refused, nothing logged
    settings.set_setting(s, INV.NEGATIVE_SETTING, "block")
    try:
        P.adjust_stock(s, loc.id, "stone", sku.id, -100, Decimal("-1"), size=row.size,
                       kind="outward", ref_kind="stone_issue", ref_no=904,
                       allow_negative=INV.negative_mode(s) != "block")
        check("block refuses", False, True)
    except P.ProductionError:
        check("block refuses", True, True)
    check("refused = no alert", len(A.negative_alerts(s, date(2000, 1, 1), date(2100, 1, 1))), 1)
    s.rollback()
    auth.set_session_user(None)

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
