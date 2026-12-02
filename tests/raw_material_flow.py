"""Raw Material Flow (client's list 1 Dec, item 1): Purchase - Uses = Balance,
location wise, on the demo data.

    python tests/raw_material_flow.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-rmf-")

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.services.demo_data import load_demo
with SessionLocal() as _s:
    load_demo(_s)
    _s.commit()
from diagold.db.models import StockMovement
from diagold.services import stone_reports as SR

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


B = SR.flow_bucket
check("purchase", B("metal_purchase", "inward", Decimal(5)), "purchase")
check("stone issue to job", B("stone_issue", "outward", Decimal(-1)), "issued")
check("karigar return", B("inv_return", "return", Decimal(1)), "received")
check("breakage is loss", B("inv_return", "breakage", Decimal(-1)), "loss")
check("bag out / back", (B("bag", "outward", Decimal(-1)), B("bag", "return", Decimal(1))),
      ("issued", "received"))
check("F5 out / back", (B("job_voucher", "outward", Decimal(-1)),
                        B("job_voucher", "inward", Decimal(1))), ("issued", "received"))
check("sale / approval return", (B("stone_sale", "outward", Decimal(-1)),
                                 B("stone_approval_return", "inward", Decimal(1))),
      ("sale", "sale"))
check("transfer", B("stock_transfer", "transfer_out", Decimal(-1)), "transfer")
check("opening entry", B("opening", "opening", Decimal(1)), "op_entry")

with SessionLocal() as s:
    d0, d1 = date(2026, 4, 1), date(2026, 12, 31)
    rows = SR.raw_material_flow(s, d0, d1)
    check("rows", len(rows) > 0, True)
    total = s.scalar(select(func.sum(StockMovement.weight))) or 0
    check("closings add up to the ledger", sum(r["closing"] for r in rows), Decimal(str(total)))
    broken = [r for r in rows if r["opening"] + r["op_entry"] + r["purchase"] - r["issued"]
              + r["received"] - r["loss"] - r["sale"] + r["transfer"] + r["other"] != r["closing"]]
    check("OPENING + IN - OUT = CLOSING on every row", broken, [])
    check("USES = ISSUED - RECEIVED + LOSS + SALE",
          [r for r in rows if r["uses"] != r["issued"] - r["received"] + r["loss"] + r["sale"]], [])
    check("stones by head only", {r["material"] for r in rows if r["type"] == "STONE"}
          <= {"DIAMOND", "POLKI", "COLOR STONE", "OTHER"}, True)
    check("metal in grams, stone in carats",
          {(r["type"], r["unit"]) for r in rows}, {("METAL", "g"), ("STONE", "ct")}
          & {(r["type"], r["unit"]) for r in rows})
    later = SR.raw_material_flow(s, date(2027, 1, 1), date(2027, 1, 31))
    check("a later period opens with the closing", sorted((r["head"], r["material"], r["opening"])
                                                         for r in later),
          sorted((r["head"], r["material"], r["closing"]) for r in rows))

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
