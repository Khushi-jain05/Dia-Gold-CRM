"""Stone Issue on Job Card as in the client's video (5 Dec): "already issued"
notice on a new voucher, and the Location carried to the next line."""
import os, sys, tempfile
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp()
from PySide6.QtWidgets import QApplication, QMessageBox
app = QApplication([])
from sqlalchemy import select
from diagold.db.session import SessionLocal, init_db
from diagold.services.demo_data import load_demo
init_db()
with SessionLocal() as s:
    load_demo(s); s.commit()
from diagold.db.models import StoneIssue, Location
from diagold.ui import specs as S
from diagold.ui.crud import FormDialog
told = []
QMessageBox.information = staticmethod(lambda *a, **k: told.append(a[2]))
spec = S.SPECS["production_planning.stone_issue"]
with SessionLocal() as s:
    job_id = s.scalar(select(StoneIssue.job_id))
    loc2 = s.scalars(select(Location.id)).all()[-1]
    form = FormDialog(spec, None, s)
    S._stone_issue_job_picked(form, job_id)
    S._stone_issue_job_picked(form, job_id)
    ok = []
    ok.append(("told once", len(told) == 1 and "already issued" in told[0]))
    grid = next(w for w in form.findChildren(object) if hasattr(w, "_new_row_values"))
    grid.btn_add.click()
    r0 = grid.table.rowCount() - 1
    grid.set_cell_value(r0, "location_id", loc2)
    grid.btn_add.click()
    r1 = grid.table.rowCount() - 1
    ok.append(("location carried", grid.cell_value(r1, "location_id") == loc2))
    ok.append(("price unit Cts", grid.cell_value(r1, "price_unit") == "Cts"))
    ed = FormDialog(spec, s.scalar(select(StoneIssue)), s)
    n = len(told); S._stone_issue_job_picked(ed, job_id)
    ok.append(("edit says nothing", len(told) == n))
for name, good in ok:
    print(("  PASS " if good else "  FAIL ") + name)
fails = [n for n, g in ok if not g]
print(f"{len(ok) - len(fails)} passed, {len(fails)} failed")
sys.stdout.flush(); os._exit(1 if fails else 0)
