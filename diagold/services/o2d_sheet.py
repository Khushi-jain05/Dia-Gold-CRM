"""The client's O2D Google Sheet, kept up to date from the CRM (2 Dec 2026).

"crm se direct sheet me update ho time to time without any manual help" - the
order-to-delivery tracker (Google Sheet "O2D FMS") was filled by hand: orders
typed in, and each department marking a job "Done" from a phone app. Now the
CRM writes it:

* **Main tab** ("Form responses 3", one row per job, data from row 7): the
  order columns (Timestamp, Party, New/Repeat, SKU, Delivery date, Job No,
  Color, Karat, Tag No, Karigar) and, for every step, the
  Actual date-time and "Done". A job the sheet already has (its Job No in
  column G) keeps its own order columns - only the blanks the CRM knows about
  are written there; a job the sheet does not have goes on the next empty row.
  The sheet's own formulas (Planned, Time Delay, Lead, the pending tabs) are
  never written to.
* **Form tab** ("Form": Date/Time, Name, Job No, sku, Status): one "Done" line
  per step under the doer's name, as the phone app added it - the Doer Pending
  tab and FormData read these.

When a step is done in the CRM:
  a process step (CAD, Caming, Casting, Ghat, Polish, Color, Setting, Puwai)
  - its Receive voucher; Assortment Polki / Diamond - a Stone Issue to the job
  with polki / diamond in it; Tag - the piece's Stock No; Parcel - the
  dispatch (Ship Date) of the sale it went on. Which CRM processes make which
  step, and the doer's name on the Form tab, are settings (Tools > O2D Google
  Sheet).

Nothing is ever cleared on the sheet: a value the CRM no longer has (a
receive deleted) stays as it was. A sync that cannot reach Google changes
nothing here and is tried again next time - entries in the CRM never wait on it.

Google access is a service account: its JSON key file on the PC that syncs,
and the sheet shared with the account's e-mail as Editor.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from diagold.db.models import (Account, Job, JobStep, JobVoucher, ManufacturingProcess, Metal,
                               O2DSync, Order, OrderLine, ReadyVoucher, ReadyVoucherLine,
                               StockItem, StoneIssue, StoneIssueLine)
from diagold.db.models.sku import ProductSku
from diagold.services import settings

# -- settings ------------------------------------------------------------------
ENABLED = "o2d.enabled"
SHEET = "o2d.sheet"              # the sheet's link or id
KEY_FILE = "o2d.key_file"        # service-account JSON key, on the syncing PC
MAIN_TAB = "o2d.main_tab"
FORM_TAB = "o2d.form_tab"
FROM_DATE = "o2d.from_date"      # jobs made on / after this date (dd-mm-yyyy)
INTERVAL = "o2d.interval_min"
HOST = "o2d.sync_host"           # the one PC that syncs (its computer name)
STEPS = "o2d.steps"              # {step: {"form": name, "processes": "A,B"}}
LAST_RUN = "o2d.last_run"
LAST_RESULT = "o2d.last_result"

DEFAULT_MAIN_TAB = "Form responses 3"
DEFAULT_FORM_TAB = "Form"
FIRST_ROW = 7                    # rows 1-6 of the main tab are headings
DEFAULT_INTERVAL = 5


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    actual: str            # main tab column of the Actual date-time
    status: str            # main tab column of "Done"
    form: str              # doer's name on the Form tab ("" = no Form line)
    source: str            # process / stone_pol / stone_dia / tag / dispatch / none
    processes: str = ""    # CRM process codes or names, comma separated


# The main tab's step blocks, in the sheet's order (O2D FMS copy, 30 Nov).
STEP_LIST: tuple[Step, ...] = (
    Step("cad", "CAD", "P", "Q", "Gaurang Ji", "process", "CAD"),
    Step("caming", "Caming", "U", "V", "Sunil Ji", "process", "CAMMING"),
    Step("casting", "Casting", "Z", "AA", "Prahalad Ji", "process", "CASTING,CAST"),
    Step("ghat", "Ghat", "AE", "AF", "Rajesh Ji", "process", "HANDMADE"),
    Step("assort_polki", "Assortment (Polki)", "AJ", "AK", "Rajat Ji", "stone_pol"),
    Step("polish", "Polish", "AO", "AP", "Sunil Verma", "process", "PREPOLISH,POL"),
    Step("color", "Color (Utrai)", "AT", "AU", "Akash Ji", "process", "COLOUR"),
    Step("setting", "Setting", "AY", "AZ", "Pooran Ji", "process", "SETTING,SET"),
    Step("puwai", "Puwai", "BD", "BE", "Subham Ji Puwai", "process", "PUWAI"),
    Step("tag", "Tag No.", "BH", "BI", "Chandrabhan Ji", "tag"),
    Step("parcel", "Parcel", "BL", "BM", "Subham Ji Parcel", "dispatch"),
    Step("stock", "Physical Stock Check", "BP", "BQ", "Sharad Ji", "none"),
    Step("scan", "Job Card Scan", "BT", "BU", "", "none"),
    Step("cut_stone", "Cut & Stone", "CA", "CB", "", "none"),
    Step("daank", "Daank Polki", "CF", "CG", "", "none"),
    Step("assort_diamond", "Assortment (Diamond)", "CI", "CJ", "", "stone_dia"),
)
# Order columns of the main tab.
COL_TIME, COL_PARTY, COL_NEW, COL_SKU, COL_DELIVERY = "A", "B", "D", "E", "F"
COL_JOB, COL_COLOR, COL_KARAT, COL_TAG, COL_START, COL_KARIGAR = "G", "H", "I", "J", "K", "M"
COL_SET_KARIGAR = "CC"
ORDER_COLS = (COL_TIME, COL_PARTY, COL_NEW, COL_SKU, COL_DELIVERY, COL_COLOR, COL_KARAT)
KARIGAR_STEP = "ghat"     # the karigar column shows who has the job at Ghat


def _opt(session: Session, key: str, default: str = "") -> str:
    return (settings.get_setting(session, key, default) or "").strip()


def steps(session: Session) -> list[Step]:
    """The step list with the doer names / processes saved in the options."""
    try:
        saved = json.loads(_opt(session, STEPS) or "{}")
    except ValueError:
        saved = {}
    out = []
    for s in STEP_LIST:
        o = saved.get(s.key) or {}
        procs = o.get("processes", s.processes)
        source = s.source
        if source == "none" and procs:
            source = "process"
        out.append(Step(s.key, s.title, s.actual, s.status, o.get("form", s.form), source,
                        procs))
    return out


def save_steps(session: Session, rows: dict[str, dict[str, str]], user: str = "") -> None:
    settings.set_setting(session, STEPS, json.dumps(rows), user)


def sheet_id(text: str) -> str:
    """The id out of a sheet link (docs.google.com/spreadsheets/d/<id>/edit)."""
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", text or "")
    return m.group(1) if m else (text or "").strip()


def this_pc() -> str:
    return socket.gethostname()


def is_sync_pc(session: Session) -> bool:
    return (_opt(session, ENABLED) == "1"
            and _opt(session, HOST).lower() == this_pc().lower())


def interval_minutes(session: Session) -> int:
    try:
        return max(1, int(_opt(session, INTERVAL) or DEFAULT_INTERVAL))
    except ValueError:
        return DEFAULT_INTERVAL


def from_date(session: Session) -> date | None:
    t = _opt(session, FROM_DATE)
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    return None


# -- Google Sheets ---------------------------------------------------------------
class SheetError(RuntimeError):
    pass


class SheetsClient:
    """The few Sheets API calls the sync needs, signed with a service account."""

    API = "https://sheets.googleapis.com/v4/spreadsheets/"
    SCOPE = "https://www.googleapis.com/auth/spreadsheets"

    def __init__(self, key_info: dict[str, Any], spreadsheet_id: str, timeout: int = 30):
        self.info, self.sid, self.timeout = key_info, spreadsheet_id, timeout
        self._token, self._expires = "", 0.0

    @classmethod
    def from_settings(cls, session: Session) -> "SheetsClient":
        path = Path(_opt(session, KEY_FILE))
        if not path.is_file():
            raise SheetError(f"Google key file not found: {path}")
        sid = sheet_id(_opt(session, SHEET))
        if not sid:
            raise SheetError("The O2D sheet link is not set.")
        return cls(json.loads(path.read_text(encoding="utf-8")), sid)

    @property
    def email(self) -> str:
        return self.info.get("client_email", "")

    def _access_token(self) -> str:
        if self._token and time.time() < self._expires - 60:
            return self._token
        from google.auth import crypt, jwt
        now = int(time.time())
        signer = crypt.RSASigner.from_service_account_info(self.info)
        uri = self.info.get("token_uri", "https://oauth2.googleapis.com/token")
        assertion = jwt.encode(signer, {"iss": self.email, "scope": self.SCOPE, "aud": uri,
                                        "iat": now, "exp": now + 3600})
        body = urllib.parse.urlencode({
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion.decode() if isinstance(assertion, bytes) else assertion,
        }).encode()
        data = self._http("POST", uri, body, {"Content-Type": "application/x-www-form-urlencoded"})
        self._token, self._expires = data["access_token"], time.time() + int(data.get("expires_in", 3600))
        return self._token

    def _http(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> dict:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=_ssl()) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise SheetError(f"Google said {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SheetError(f"Could not reach Google (internet?): {exc}") from exc

    def _call(self, method: str, path: str, payload: Any = None, query: dict | None = None):
        url = self.API + self.sid + path
        if query:
            url += "?" + urllib.parse.urlencode(query, doseq=True)
        body = json.dumps(payload).encode() if payload is not None else None
        return self._http(method, url, body, {"Authorization": "Bearer " + self._access_token(),
                                              "Content-Type": "application/json"})

    def title(self) -> tuple[str, list[str]]:
        meta = self._call("GET", "", query={"fields": "properties.title,sheets.properties.title"})
        return (meta.get("properties", {}).get("title", ""),
                [s["properties"]["title"] for s in meta.get("sheets", [])])

    def get_columns(self, tab: str, cols: Iterable[str], first: int) -> dict[str, list[str]]:
        cols = list(cols)
        data = self._call("GET", "/values:batchGet", query={
            "ranges": [f"{_q(tab)}!{c}{first}:{c}" for c in cols],
            "valueRenderOption": "FORMATTED_VALUE", "majorDimension": "COLUMNS"})
        out = {}
        for c, vr in zip(cols, data.get("valueRanges", [])):
            vals = vr.get("values") or [[]]
            out[c] = [str(v) for v in vals[0]]
        return out

    def heading_formulas(self, tab: str, row: int) -> dict[str, str]:
        """{column: formula} of one heading row - the sheet's ARRAYFORMULAs."""
        data = self._call("GET", f"/values/{urllib.parse.quote(f'{_q(tab)}!A{row}:DZ{row}')}",
                          query={"valueRenderOption": "FORMULA"})
        vals = (data.get("values") or [[]])[0]
        return {_col(i): str(v) for i, v in enumerate(vals)
                if isinstance(v, str) and v.startswith("=")}

    def write_cells(self, tab: str, cells: list[tuple[str, int, str]]) -> None:
        for i in range(0, len(cells), 500):
            part = cells[i:i + 500]
            try:
                self._call("POST", "/values:batchUpdate", {
                    "valueInputOption": "USER_ENTERED",
                    "data": [{"range": f"{_q(tab)}!{c}{r}", "values": [[v]]}
                             for c, r, v in part]})
            except SheetError as exc:
                raise SheetError(_which_cell(str(exc), tab, part)) from exc

    def append_rows(self, tab: str, rows: list[list[str]]) -> None:
        for i in range(0, len(rows), 500):
            self._call("POST", f"/values/{urllib.parse.quote(_q(tab) + '!A:E')}:append",
                       {"values": rows[i:i + 500]},
                       query={"valueInputOption": "USER_ENTERED",
                              "insertDataOption": "INSERT_ROWS"})


def _col(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _which_cell(msg: str, tab: str, part: list[tuple[str, int, str]]) -> str:
    """Google names a refused cell only by its place in the batch ("Invalid
    data[148]"); say which cell that is, and what to do when it is locked."""
    m = re.search(r"data\[(\d+)\]", msg)
    if not m or int(m.group(1)) >= len(part):
        return msg
    c, r, _v = part[int(m.group(1))]
    where = f"{tab}!{c}{r}"
    if "protected" in msg.lower():
        return (f"The sheet has {where} locked (Data > Protect sheets and ranges). Add the "
                "CRM's e-mail to who can edit that protected range, then sync again.\n\n" + msg)
    return f"{where}: {msg}"


def _ssl():
    """Certificates from certifi when it is there (a Python without the
    system's own list), else the system's."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _q(tab: str) -> str:
    return "'" + tab.replace("'", "''") + "'"


# -- what the sheet should hold --------------------------------------------------
def _fmt(v: Any) -> str:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    return "" if v is None else str(v).strip()


def karat(metal_name: str) -> str:
    """'14KT CASTING 590' -> '14 k', as the sheet writes it."""
    m = re.search(r"(\d{1,2})\s*K", metal_name or "", re.I)
    return f"{m.group(1)} k" if m else (metal_name or "")


def _when(v: JobVoucher) -> datetime:
    t = (v.vr_time or "").strip()
    try:
        hh, mm = (int(x) for x in t.split(":")[:2])
    except ValueError:
        hh, mm = 0, 0
    return datetime(v.vr_date.year, v.vr_date.month, v.vr_date.day, hh, mm)


def _proc_match(p: ManufacturingProcess, wanted: set[str]) -> bool:
    return bool(wanted) and ((p.code or "").upper() in wanted or (p.name or "").upper() in wanted
                             or (p.short_code or "").upper() in wanted)


@dataclass
class JobRow:
    job_no: int
    sku: str
    order: dict[str, str] = field(default_factory=dict)     # order columns
    known: dict[str, str] = field(default_factory=dict)     # tag / karigars
    done: dict[str, datetime] = field(default_factory=dict)  # step -> when

    def cells(self, step_list: list[Step], with_order: bool) -> dict[str, str]:
        out = {COL_JOB: str(self.job_no)}
        if with_order:
            out.update({k: v for k, v in self.order.items() if v})
        out.update({k: v for k, v in self.known.items() if v})
        for s in step_list:
            when = self.done.get(s.key)
            if when:
                out[s.actual] = _fmt(when)
                out[s.status] = "Done"
        return out


def job_rows(session: Session, step_list: list[Step] | None = None) -> list[JobRow]:
    """Every job from the start date on, with what the CRM knows of each step."""
    step_list = step_list or steps(session)
    start = from_date(session)
    q = select(Job).where(Job.status != "cancelled", Job.repair_item_id.is_(None))
    if start:
        q = q.where(Job.created_at >= datetime(start.year, start.month, start.day))
    jobs = list(session.scalars(q.order_by(Job.job_no)))
    if not jobs:
        return []
    ids = [j.id for j in jobs]
    procs = {p.id: p for p in session.scalars(select(ManufacturingProcess))}
    metals = {m.id: m.name for m in session.scalars(select(Metal))}
    accounts = {a.id: a.name for a in session.scalars(select(Account))}
    orders = {o.id: o for o in session.scalars(
        select(Order).where(Order.id.in_({j.order_id for j in jobs if j.order_id})))}
    lines = {(ln.order_id, ln.sno): ln for ln in session.scalars(
        select(OrderLine).where(OrderLine.order_id.in_(list(orders))))} if orders else {}
    first_job = dict(session.execute(
        select(Job.product_sku_id, func.min(Job.job_no)).where(Job.product_sku_id.is_not(None))
        .group_by(Job.product_sku_id)).all())
    skus = {s.id: s.sku_code for s in session.scalars(
        select(ProductSku).where(ProductSku.id.in_({j.product_sku_id for j in jobs
                                                    if j.product_sku_id})))}
    # Receive / issue vouchers per job and step.
    step_proc = {st.id: procs.get(st.process_id) for st in session.scalars(
        select(JobStep).where(JobStep.job_id.in_(ids)))}
    received: dict[int, list[tuple[ManufacturingProcess, datetime]]] = {}
    issued: dict[int, list[tuple[ManufacturingProcess, int, datetime]]] = {}
    for v in session.scalars(select(JobVoucher).where(JobVoucher.job_id.in_(ids))):
        p = step_proc.get(v.step_id)
        if p is None:
            continue
        if v.kind == "receive":
            received.setdefault(v.job_id, []).append((p, _when(v)))
        elif v.kind == "issue":
            issued.setdefault(v.job_id, []).append((p, v.worker_id, _when(v)))
    # Stone issues: polki / diamond by the stone's name.
    stones: dict[int, dict[str, datetime]] = {}
    for iss, ln in session.execute(
            select(StoneIssue, StoneIssueLine).join(StoneIssueLine,
                                                    StoneIssueLine.issue_id == StoneIssue.id)
            .where(StoneIssue.is_opening == False)):  # noqa: E712
        jid = ln.job_id or iss.job_id
        if jid not in ids:
            continue
        text = f"{ln.particulars} {ln.s_type}".upper()
        when = datetime.combine(iss.vr_date, datetime.min.time())
        for kind, marks in (("pol", ("POL",)), ("dia", ("DIA",))):
            if any(m in text for m in marks):
                d = stones.setdefault(jid, {})
                d[kind] = max(d.get(kind, when), when)
    # Tag: the piece made from the job; Parcel: the dispatch of its sale.
    pieces: dict[int, StockItem] = {}
    for it in session.scalars(select(StockItem).where(StockItem.job_id.in_(ids))):
        pieces.setdefault(it.job_id, it)
    shipped: dict[int, datetime] = {}
    piece_job = {it.id: jid for jid, it in pieces.items()}
    if piece_job:
        for v, ln in session.execute(
                select(ReadyVoucher, ReadyVoucherLine)
                .join(ReadyVoucherLine, ReadyVoucherLine.voucher_id == ReadyVoucher.id)
                .where(ReadyVoucherLine.stock_item_id.in_(list(piece_job)),
                       ReadyVoucher.ship_date.is_not(None))):
            jid = piece_job[ln.stock_item_id]
            when = datetime.combine(v.ship_date, datetime.min.time())
            shipped[jid] = max(shipped.get(jid, when), when)

    by_key = {s.key: s for s in step_list}
    out = []
    for j in jobs:
        o = orders.get(j.order_id)
        ln = lines.get((j.order_id, j.line_sno)) if o else None
        party = accounts.get(j.account_id) or (accounts.get(o.account_id) if o else "") or ""
        if not party and o is not None and o.order_type == "Stock":
            party = "Stock"
        sku = skus.get(j.product_sku_id, "")
        delivery = (ln.delivery_date if ln and ln.delivery_date else None) or \
            (o.delivery_date if o else None) or j.prod_del_date
        row = JobRow(j.job_no, sku)
        row.order = {
            COL_TIME: _fmt(j.created_at), COL_PARTY: party,
            COL_NEW: ("Repeat" if first_job.get(j.product_sku_id, j.job_no) < j.job_no
                      else "New") if j.product_sku_id else "",
            COL_SKU: sku, COL_DELIVERY: _fmt(delivery), COL_COLOR: j.colour or "",
            COL_KARAT: karat(metals.get(j.metal_id, "")),
        }
        it = pieces.get(j.id)
        if it is not None:
            row.known[COL_TAG] = str(it.stock_no)
            row.done["tag"] = it.created_at
        for key, col in ((KARIGAR_STEP, COL_KARIGAR), ("setting", COL_SET_KARIGAR)):
            s = by_key.get(key)
            wanted = {x.strip().upper() for x in (s.processes if s else "").split(",") if x.strip()}
            first = sorted((w for w in issued.get(j.id, []) if _proc_match(w[0], wanted)),
                           key=lambda w: w[2])
            if first:
                row.known[col] = accounts.get(first[0][1], "")
        for s in step_list:
            if s.source == "process":
                wanted = {x.strip().upper() for x in s.processes.split(",") if x.strip()}
                times = [t for p, t in received.get(j.id, []) if _proc_match(p, wanted)]
                if times:
                    row.done[s.key] = max(times)
            elif s.source in ("stone_pol", "stone_dia"):
                t = stones.get(j.id, {}).get(s.source[-3:])
                if t:
                    row.done[s.key] = t
            elif s.source == "dispatch" and j.id in shipped:
                row.done[s.key] = shipped[j.id]
        out.append(row)
    return out


def _hash(cells: dict[str, str]) -> str:
    return hashlib.sha1(json.dumps(cells, sort_keys=True).encode()).hexdigest()


# -- the sync --------------------------------------------------------------------
@dataclass
class SyncResult:
    rows_added: int = 0
    rows_updated: int = 0
    form_lines: int = 0
    unchanged: int = 0
    notes: list[str] = field(default_factory=list)

    def text(self) -> str:
        t = (f"{self.rows_added} new job rows, {self.rows_updated} rows updated, "
             f"{self.form_lines} Done lines on the Form tab, {self.unchanged} unchanged.")
        return "\n".join([t] + self.notes)


def sync(session: Session, client: Any = None, *, now: datetime | None = None) -> SyncResult:
    """Bring the sheet up to date. Commits what was written; raises SheetError
    (nothing remembered as sent) when Google cannot be reached."""
    client = client or SheetsClient.from_settings(session)
    main = _opt(session, MAIN_TAB) or DEFAULT_MAIN_TAB
    form = _opt(session, FORM_TAB) or DEFAULT_FORM_TAB
    step_list = steps(session)
    res = SyncResult()
    rows = job_rows(session, step_list)
    have = {(r.kind, r.key): r for r in session.scalars(select(O2DSync))}

    # Main tab: only the jobs whose cells changed since the last sync.
    todo = []
    for r in rows:
        rec = have.get(("row", str(r.job_no)))
        cells = r.cells(step_list, with_order=rec is None or rec.created)
        h = _hash(cells)
        if rec is not None and rec.value_hash == h:
            res.unchanged += 1
            continue
        todo.append((r, rec, h))
    if todo:
        # A column whose heading (row 6) holds a formula - an ARRAYFORMULA that
        # fills the whole column (P.Start Date, Total, Lead, Priority, CRM Name)
        # - is the sheet's own: one value typed under it breaks it (#REF!).
        own = set(client.heading_formulas(main, FIRST_ROW - 1))
        if own:
            res.notes.append("Left to the sheet's own formulas: columns " + ", ".join(sorted(
                own, key=lambda c: (len(c), c))))
        cols = client.get_columns(main, ("A", COL_JOB), FIRST_ROW)
        a_col, g_col = cols.get("A", []), cols.get(COL_JOB, [])
        at = {}
        for i, v in enumerate(g_col):
            k = v.strip().split(".")[0]
            if k.isdigit():
                at.setdefault(int(k), FIRST_ROW + i)
        last = max([FIRST_ROW + i for i, v in enumerate(a_col) if v.strip()]
                   + [FIRST_ROW + i for i, v in enumerate(g_col) if v.strip()] + [FIRST_ROW - 1])
        writes: list[tuple[str, int, str]] = []
        for r, rec, h in todo:
            row = at.get(r.job_no)
            created = rec.created if rec is not None else False
            if row is None and rec is not None and rec.created and rec.sheet_row:
                row = rec.sheet_row
            if row is None:
                last += 1
                row, created = last, True
                res.rows_added += 1
            else:
                res.rows_updated += 1
            cells = {c: v for c, v in r.cells(step_list, with_order=created).items()
                     if c not in own}
            writes += [(c, row, v) for c, v in cells.items()]
            if rec is None:
                rec = O2DSync(kind="row", key=str(r.job_no))
                session.add(rec)
                have[("row", rec.key)] = rec
            rec.sheet_row, rec.created, rec.value_hash = row, created, _hash(cells)
            rec.sent_at = now or datetime.now()
        client.write_cells(main, writes)
        session.flush()

    # Form tab: one Done line per step, once.
    lines, recs = [], []
    for r in rows:
        for s in step_list:
            when = r.done.get(s.key)
            if not when or not s.form or ("form", f"{r.job_no}:{s.key}") in have:
                continue
            lines.append([_fmt(when), s.form, str(r.job_no), r.sku, "Done"])
            recs.append(O2DSync(kind="form", key=f"{r.job_no}:{s.key}",
                                sent_at=now or datetime.now()))
    if lines:
        client.append_rows(form, lines)
        session.add_all(recs)
        res.form_lines = len(lines)
    session.commit()
    return res


def run_and_log(session: Session, client: Any = None) -> tuple[bool, str]:
    """One sync, with its outcome kept for the O2D screen. Never raises."""
    stamp = datetime.now().strftime("%d-%m-%Y %H:%M")
    try:
        text = sync(session, client).text()
        ok = True
    except Exception as exc:  # noqa: BLE001 - shown on the screen, tried again next time
        session.rollback()
        text, ok = f"Not synced: {exc}", False
    settings.set_setting(session, LAST_RUN, stamp)
    settings.set_setting(session, LAST_RESULT, text[:1000])
    session.commit()
    return ok, f"{stamp}  {text}"
