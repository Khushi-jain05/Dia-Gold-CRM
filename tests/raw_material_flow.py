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

with SessionLocal() as s:
    from diagold.db.models import StoneSku
    print("\nPolki avg weight chart")
    d0, d1 = date(2026, 4, 1), date(2026, 12, 31)
    rows = SR.stone_avg_weight_chart(s, d0, d1)
    check("polki only", {r["group"] for r in rows}, {"POLKI"})
    r = next(r for r in rows if r["sku"] == "POLKI 12-14")
    check("purchase average = wt / pcs", r["bought_avg"], (r["bought_wt"] / r["bought_pcs"]).quantize(Decimal("0.0001")))
    check("issued 20 pcs 1.6 ct -> 0.08", (r["issued_pcs"], r["issued_avg"]), (20, Decimal("0.0800")))
    # Dia Gold's chart (POLKI WEIGHT.xlsx): 12-14 = 0.07 when the SKU has no Wt/Pcs.
    check("chart from their sheet", (r["chart"], r["chart_from"]), ("0.07", "CHART"))
    # 5 Dec: 10-15% up or down is fine, past 15% is red.
    # Issue 14.29% is inside; red only for the purchase (0.165 vs 0.07).
    check("issued 0.08 vs chart 0.07 within 15%, purchase far -> red",
          (r["diff_pct"], r["bought_diff"] > 15, r["_negative"]), (Decimal("14.29"), True, True))
    from diagold.services import polki_chart as PC
    check("tolerance 15 by default", PC.tolerance(s), Decimal("15"))
    from diagold.services import polki_chart as PC
    c = PC.parse(PC.DEFAULT_TEXT)
    check("30 sizes in their chart", len(c), 30)
    check("KILWAS forms meet", [PC.standard_for(c, n).text for n in
                                ("POLKI KILWAS (1.00)", "KILWAS (.80)", "KILWAS (1.50)+")],
          ["1.00", "0.80", "1.50+"])
    check("LB / odd sizes have none", [PC.standard_for(c, n) for n in ("LB (1)", "+55", "K1")],
          [None, None, None])
    r45 = c[PC.key("45-50")]
    check("range: inside 0, outside from the edge",
          (r45.diff_pct(Decimal("0.47")), r45.diff_pct(Decimal("0.50")),
           r45.diff_pct(Decimal("0.40"))), (Decimal("0.00"), Decimal("2.04"), Decimal("-11.11")))
    check("open 1.50+", c[PC.key("KILWAS (1.50)+")].diff_pct(Decimal("2")), Decimal("0.00"))
    check("chart order", [x["size"] for x in rows if x["chart_from"] == "CHART"][:2]
          == sorted([x["size"] for x in rows if x["chart_from"] == "CHART"],
                    key=lambda z: c[PC.key(z)].order)[:2], True)
    try:
        PC.parse("10-12=abc")
        check("bad setting refused", False, True)
    except ValueError:
        check("bad setting refused", True, True)
    s.get(StoneSku, s.scalar(select(StoneSku.id).where(StoneSku.sku_code == "POLKI 12-14"))).wt_per_pcs = Decimal("0.0700")
    s.flush()
    r = next(r for r in SR.stone_avg_weight_chart(s, d0, d1) if r["sku"] == "POLKI 12-14")
    check("issued vs chart %", r["diff_pct"], Decimal("14.29"))
    sid = s.scalar(select(StoneSku.id).where(StoneSku.sku_code == "POLKI 12-14"))
    check("entry within 15% asks nothing",
          PC.warning(s, [{"stone_sku_id": sid, "pcs": 10, "weight": "0.80"}]), None)
    w = PC.warning(s, [{"stone_sku_id": sid, "pcs": 10, "weight": "0.90"},
                       {"stone_sku_id": sid, "pcs": 10, "weight": "0.50"},
                       {"stone_sku_id": sid, "pcs": 0, "weight": "0.50"}])
    check("entry past 15% asked, up and down", (w or "").count("POLKI 12-14"), 2)
    check("says how far", "+28.6%" in (w or "") and "-28.6%" in (w or ""), True)
    from diagold.services import settings as ST
    ST.set_setting(s, PC.TOL_SETTING, "30")
    check("tolerance from Option", PC.warning(s, [{"stone_sku_id": sid, "pcs": 10,
                                                  "weight": "0.90"}]), None)
    check("report follows it", PC.tolerance(s), Decimal("30"))
    check("SKU Wt/Pcs wins", r["chart_from"], "SKU")
    check("size from the code when blank", next(x["size"] for x in rows if x["sku"] == "POLKI 3"), "3")
    check("all stones wider", len(SR.stone_avg_weight_chart(s, d0, d1, True)) > len(rows), True)
    s.rollback()

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
