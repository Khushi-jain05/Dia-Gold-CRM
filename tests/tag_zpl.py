"""Zebra tag print (client's list 1 Dec item 6; 3 Dec video): the ZPL of a
tag, its options, and the Tag List dialog on the demo data.

    QT_QPA_PLATFORM=offscreen python tests/tag_zpl.py
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-tag-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from diagold.services import tag_print as TP

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label)
    else:
        fails.append(label)
        print("  FAIL", label, repr(got), f"(want {want!r})")


tag = TP.Tag(stock_no=46465, sku="NS-2495", job_no="30300", pcs=1, gross=Decimal("84.892"),
             net=Decimal("40.144"), price=Decimal("839340.33"),
             groups={"DIAMOND": Decimal("4.87"), "POLKI": Decimal("9.07"),
                     "COLOR STONE": Decimal("209.80")})
tag.metal = "14KT590"
z = TP.render(tag)
check("one label", (z.count("^XA"), z.count("^XZ")), (1, 1))
check("barcode = stock no", "^BCN,25,N,N,N^FD46465^FS" in z, True)
check("QR = stock no", "^BQN,2,3^FDQA,46465^FS" in z, True)
check("sku", "^FDNS-2495^FS" in z, True)
check("weights as their tag", "^FDGR: 84.892  G: 40.144^FS" in z, True)
check("metal + PR 0", ("^FD14KT590^FS" in z, "^FDPR 0^FS" in z), (True, True))
check("stones CS DIA POL in order", [z.index(f"^FD{n}^FS") for n in ("CS", "DIA", "POL")]
      == sorted(z.index(f"^FD{n}^FS") for n in ("CS", "DIA", "POL")), True)
check("stone carats", ("^FD209.80^FS" in z, "^FD4.87^FS" in z, "^FD9.07^FS" in z),
      (True, True, True))
check("stock no under QR", z.endswith("^FD46465^FS^PQ1^XZ"), True)
z2 = TP.render(tag, price=True, copies=3)
check("price as PR", "^FDPR 839340^FS" in z2, True)
check("copies", "^PQ3^XZ" in z2, True)
check("no detail", "^FDDIA^FS" in TP.render(tag, detail=False), False)
only = TP.Tag(stock_no=7, groups={"POLKI": Decimal("2")})
zo = TP.render(only)
check("only polki: first stone row", ("^FDPOL^FS" in zo, "^FDCS^FS" in zo), (True, False))
check("203 dpi smaller", "^BQN,2,2" in TP.render(tag, dpi=203)
      and "^CF0,13" in TP.render(tag, dpi=203), True)
check("polki split", (str(tag.stone("dia")), str(tag.stone("polki")), str(tag.stone("cs"))),
      ("4.87", "9.07", "209.80"))
bad = TP.Tag(stock_no=1, sku="A^B~C", c_ref="X\nY")
zb = TP.render(bad, "^XA^FO1,1^FD{sku}^FS^FO1,2^FD{c_ref}^FS^XZ")
check("^ ~ newline cleaned", zb, "^XA^FO1,1^FDA B C^FS^FO1,2^FDX Y^FS^XZ")
check("own template + unknown field", TP.render(tag, "^XA^FO0,0^FD{sku}|{nope}^FS^XZ"),
      "^XA^FO0,0^FDNS-2495|^FS^XZ")
check("blank template = default", TP.render(tag, "  ") == z, True)
check("two tags", TP.render_all([tag, tag]).count("^XA"), 2)
check("send off Windows refused", TP.can_send(), os.name == "nt")
if not TP.can_send():
    try:
        TP.send_raw("x", "^XA^XZ")
        check("send raises", False, True)
    except OSError:
        check("send raises", True, True)
p = TP.save(z, Path(os.environ["DIAGOLD_DATA_DIR"]) / "print")
check("save", p.read_text(encoding="utf-8"), z)

# -- the Tag List dialog on demo stock ---------------------------------------
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication(sys.argv)
from sqlalchemy import select
from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.services.demo_data import load_demo
with SessionLocal() as s:
    load_demo(s)
    s.commit()
from diagold.db.models import StockItem
from diagold.services import settings as S
from diagold.ui import manufacturing as M

M._info = lambda *a, **k: None
with SessionLocal() as s:
    if not s.scalar(select(StockItem.id).limit(1)):
        for n in (46465, 46466):
            s.add(StockItem(stock_no=n, pcs=1, gross_wt=Decimal("84.892"),
                            net_wt=Decimal("40.144"), price=Decimal("839340.33"),
                            source="opening", size="16", c_ref="JA1123"))
        s.commit()
    items = list(s.scalars(select(StockItem).order_by(StockItem.stock_no).limit(3)))
    check("demo stock", len(items) > 0, True)
    dlg = M.TagListDialog(None)
    dlg._add_items(s, items)
dlg._fill()
check("rows", dlg.grid.rowCount(), len(items))
check("printer default from Option", dlg.printer.currentText(), S.opt(TP.PRINTER).strip())
check("price off by default (video)", dlg.o_price.isChecked(), False)
dlg.copies.setValue(2)
zz = dlg._zpl(list(range(dlg.grid.rowCount())))
check("dialog zpl count", zz.count("^XA"), len(items))
check("dialog copies", zz.count("^PQ2"), len(items))
check("dialog barcode", f"^FDQA,{items[0].stock_no}^FS" in zz, True)
dlg._print(False)                         # off Windows: saved as ZPL, nothing marked
from diagold.services import documents
check("zpl file saved", any(documents.PRINT_DIR.glob("tags_*.zpl")), True)

print(f"\n{passes} passed, {len(fails)} failed")
sys.stdout.flush()
os._exit(1 if fails else 0)
