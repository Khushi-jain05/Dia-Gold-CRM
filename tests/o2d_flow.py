"""O2D Google Sheet sync (2 Dec 2026) against a stand-in for Google.

    python tests/o2d_flow.py

Runs on its own throw-away database with the demo jobs. The stand-in keeps
the sheet as {(tab, column, row): value}, the way the Sheets API would.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-o2d-")

from datetime import date

from sqlalchemy import select

from diagold.db.session import SessionLocal, init_db
init_db()
from diagold.services.demo_data import load_demo
with SessionLocal() as _s:
    load_demo(_s)
    _s.commit()
from diagold.db.models import Job, JobStep, JobVoucher, ManufacturingProcess, O2DSync
from diagold.services import o2d_sheet as O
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


class FakeSheet:
    def __init__(self):
        self.cells: dict[tuple[str, str, int], str] = {}
        self.form: list[list[str]] = []
        self.calls = 0
        self.down = False

    def get_columns(self, tab, cols, first):
        self._hit()
        out = {}
        for c in cols:
            rows = [r for (t, cc, r) in self.cells if t == tab and cc == c and r >= first]
            n = max(rows) - first + 1 if rows else 0
            out[c] = [self.cells.get((tab, c, first + i), "") for i in range(n)]
        return out

    def heading_formulas(self, tab, row):
        self._hit()
        return {c: v for (t, c, r), v in self.cells.items()
                if t == tab and r == row and str(v).startswith("=")}

    def write_cells(self, tab, cells):
        self._hit()
        for c, r, v in cells:
            if str(self.cells.get((tab, c, 6), "")).startswith("="):
                raise O.SheetError(f"Array result not expanded: {c}{r}")
            self.cells[(tab, c, r)] = v

    def append_rows(self, tab, rows):
        self._hit()
        self.form += rows

    def _hit(self):
        if self.down:
            raise O.SheetError("Could not reach Google (internet?)")
        self.calls += 1

    def row(self, r):
        return {c: v for (t, c, rr), v in self.cells.items() if rr == r and t == O.DEFAULT_MAIN_TAB}


MAIN = O.DEFAULT_MAIN_TAB
sheet = FakeSheet()
# The real sheet: rows come from the order sheet - A-F (and H, I) are one formula
# starting on A7 that fills down; K and N are ARRAYFORMULAs in the heading row;
# the step Actual / Status are a look-up typed on every row (P7, P8 ...). Job No
# (G) is typed by hand beside the order. Five of the demo jobs have a row.
sheet.cells.update({
    (MAIN, "A", 7): "=INDEX(ImportSheet!$A$1:$F3851,0)", (MAIN, "G", 7): "29057",
    (MAIN, "K", 6): "=ARRAYFORMULA(IF(F7:F=\"\",,F7:F-L7:L))",
    (MAIN, "N", 6): "=ARRAYFORMULA(VLOOKUP(E7:E,'Full Kitting'!A:B,2,0))",
    (MAIN, "P", 7): "=IFERROR(VLOOKUP(G7,FormData!A:C,2,0),\"\")",
    (MAIN, "P", 8): "=IFERROR(VLOOKUP(G8,FormData!A:C,2,0),\"\")",
    (MAIN, "G", 9): "28853", (MAIN, "G", 10): "27751", (MAIN, "G", 11): "28350",
    (MAIN, "G", 12): "28855", (MAIN, "G", 13): "28624"})
SHEET_OWNED = {"A", "B", "C", "D", "E", "F", "H", "I", "K", "N"}
_write = FakeSheet.write_cells


def _guarded(self, tab, cells):
    bad = [f"{c}{r}" for c, r, v in cells if c in SHEET_OWNED]
    if bad:
        raise O.SheetError(f"Array result was not expanded: typed in {bad[:3]}")
    self.writes = getattr(self, "writes", 0) + 1
    _write(self, tab, cells)


FakeSheet.write_cells = _guarded

with SessionLocal() as s:
    print("\nO1 first sync: rows found by Job No, nothing typed where the sheet fills itself")
    r = O.sync(s, sheet)
    n_jobs = len(O.job_rows(s))
    check("O1 the five rows on the sheet updated", r.rows_updated, 5)
    check("O1 the other jobs are reported, no row added", r.not_on_sheet, n_jobs - 5)
    check("O1 no new row", max(rr for (t, c, rr) in sheet.cells), 13)
    row9 = sheet.row(9)
    check("O1 28853 Casting actual", row9.get("Z"), "2026-09-25 13:42:00")
    check("O1 28853 Casting status", row9.get("AA"), "Done")
    check("O1 28853 Setting actual", row9.get("AY"), "2026-09-27 16:07:00")
    check("O1 28853 setting karigar (CC)", row9.get("CC"), "rakesh sarkar")
    check("O1 28853 karigar (Ghat issue)", row9.get("M"), "PRASENJIT")
    check("O1 Planned / Time Delay untouched",
          [c for (t, c, rr) in sheet.cells if rr == 9 and c in ("O", "R", "T", "W", "Y")], [])
    check("O1 27751 CAD actual over the row's look-up", sheet.row(10).get("P"),
          "2026-08-20 18:00:00")
    check("O1 nothing under the order formula or a heading ARRAYFORMULA",
          [k for k in sheet.cells if k[1] in SHEET_OWNED and k[2] >= 8], [])
    check("O1 the note names the sheet's own columns", "columns A, K, N" in r.text(), True)
    check("O1 the note names jobs not on the sheet", "not on the sheet yet" in r.text(), True)
    form_jobs = {(ln[1], ln[2]) for ln in sheet.form}
    check("O1 Form line for 28853 Casting", ("Prahalad Ji", "28853") in form_jobs, True)
    check("O1 Form line shape", [ln for ln in sheet.form if ln[2] == "28853" and ln[1] == "Prahalad Ji"],
          [["2026-09-25 13:42:00", "Prahalad Ji", "28853", "BANG-577", "Done"]])
    check("O1 no Form line for steps without a doer name",
          any(ln[1] == "" for ln in sheet.form), False)

    print("\nO2 second sync: nothing changed, nothing written")
    before = (sheet.writes, len(sheet.form))
    r = O.sync(s, sheet)
    check("O2 unchanged", (r.rows_updated, r.form_lines, r.unchanged), (0, 0, 5))
    check("O2 nothing written", (sheet.writes, len(sheet.form)), before)

    print("\nO2b the Job No is typed on the sheet: the job is written next time")
    sheet.cells[(MAIN, "G", 14)] = "28622"
    r = O.sync(s, sheet)
    check("O2b row found and updated", (r.rows_updated, sheet.row(14).get("G")), (1, "28622"))

    rows_of = {v: rr for (t, c, rr), v in sheet.cells.items() if c == "G"}
    print("\nO3 a receive in the CRM reaches the sheet on the next sync")
    job = s.scalar(select(Job).where(Job.job_no == 28350))
    st = s.scalar(select(JobStep).join(ManufacturingProcess,
                                       JobStep.process_id == ManufacturingProcess.id)
                  .where(JobStep.job_id == job.id, ManufacturingProcess.code == "SETTING"))
    if st is None:
        p = s.scalar(select(ManufacturingProcess).where(ManufacturingProcess.code == "SETTING"))
        st = JobStep(job_id=job.id, seq=99, process_id=p.id)
        s.add(st)
        s.flush()
    any_v = s.scalar(select(JobVoucher).where(JobVoucher.job_id == job.id))
    s.add(JobVoucher(vr_no=99001, kind="receive", job_id=job.id, step_id=st.id,
                     worker_id=any_v.worker_id, vr_date=date(2026, 12, 2), vr_time="11:30", pcs=1))
    s.commit()
    r = O.sync(s, sheet)
    check("O3 one row updated", r.rows_updated, 1)
    r350 = sheet.row(rows_of["28350"])
    check("O3 Setting actual", (r350.get("AY"), r350.get("AZ")), ("2026-12-02 11:30:00", "Done"))
    check("O3 Pooran Ji Done line", sheet.form[-1], ["2026-12-02 11:30:00", "Pooran Ji", "28350",
                                                      "NS-2968", "Done"])

    print("\nO4 internet down: nothing remembered, sent next time")
    s.add(JobVoucher(vr_no=99002, kind="receive", job_id=job.id,
                     step_id=s.scalar(select(JobStep.id).join(
                         ManufacturingProcess, JobStep.process_id == ManufacturingProcess.id)
                         .where(JobStep.job_id == job.id, ManufacturingProcess.code == "HANDMADE")),
                     worker_id=any_v.worker_id, vr_date=date(2026, 12, 2), vr_time="15:00", pcs=1))
    s.commit()
    sheet.down = True
    ok, text = O.run_and_log(s, sheet)
    check("O4 failed sync reported", (ok, "internet" in text), (False, True))
    check("O4 last result kept", "Not synced" in settings.get_setting(s, O.LAST_RESULT), True)
    sheet.down = False
    ok, text = O.run_and_log(s, sheet)
    check("O4 sent once back", ok, True)
    check("O4 Ghat actual now the later receive", sheet.row(rows_of["28350"]).get("AE"),
          "2026-12-02 15:00:00")

    print("\nO5 the sheet sorted by hand: a CRM row is found again by its Job No")
    r_old = rows_of["28624"]
    for (t, c, rr) in list(sheet.cells):
        if rr == r_old:
            sheet.cells[(t, c, 500)] = sheet.cells.pop((t, c, rr))
    rec = s.scalar(select(O2DSync).where(O2DSync.kind == "row", O2DSync.key == "28624"))
    rec.value_hash = ""
    s.commit()
    O.sync(s, sheet)
    check("O5 written to the moved row", sheet.row(500).get("G"), "28624")
    check("O5 no duplicate", sum(1 for (t, c, rr), v in sheet.cells.items()
                                 if c == "G" and v == "28624"), 1)

    print("\nO5b Send everything again: every row and Done line once more")
    n_form = len(sheet.form)
    check("O5b records forgotten", O.forget_sent(s) > 0, True)
    s.commit()
    r = O.sync(s, sheet)
    check("O5b rows written again", r.rows_updated >= 6, True)
    check("O5b Done lines again", len(sheet.form) - n_form, r.form_lines)

    print("\nO6 settings: doer names and processes")
    O.save_steps(s, {"polish": {"form": "Buddha Ji", "processes": "FINALPOLISH"},
                     "daank": {"processes": "DANKCHANGE"}})
    s.commit()
    by = {x.key: x for x in O.steps(s)}
    check("O6 polish doer", (by["polish"].form, by["polish"].processes), ("Buddha Ji", "FINALPOLISH"))
    check("O6 a step with a process becomes a process step", by["daank"].source, "process")
    check("O6 sheet id from link", O.sheet_id(
        "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit#gid=0"),
        "1AbCdEfGhIjKlMnOpQrStUvWxYz012345")
    check("O6 karat", (O.karat("14KT CASTING 590"), O.karat("18 KT"), O.karat("SILVER")),
          ("14 k", "18 k", "SILVER"))

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
