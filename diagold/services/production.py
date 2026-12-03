"""Order -> job -> route -> vouchers -> bag: the production-planning rules.

Everything the screens do to production data goes through here, so the rules
the client stated on 11 September hold no matter which screen (or test) is
talking:

* saving an order allots one job per line, from one global sequence (TR1);
* a job cannot receive an issue voucher until it has a mapped route;
* every issue and receive names a worker (R7);
* loss per step is issued net weight - received net weight - scrap - dust,
  derived on the fly and never stored (TR4);
* a step that carries no metal (CAD) saves with no weight and no loss (TR5);
* stones in a job's bag are a ledger of movements; balance is derived (TR6);
* a location cannot issue more than it holds, and a job cannot return more
  than it holds.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from diagold.db.models import (
    Account,
    WorkerProcess,
    DefaultProcessStep,
    InventoryReturn,
    InventoryReturnLine,
    Job,
    JobBagLine,
    JobBagMovement,
    JobStep,
    JobVoucher,
    Location,
    ManufacturingProcess,
    MaterialStock,
    Metal,
    Order,
    OrderLine,
    PrintLog,
    ProductSku,
    ProductSkuStone,
    SettingLabourRate,
    SettingType,
    StockMovement,
    StoneGroup,
    StoneInfo,
    StoneIssue,
    StoneIssueLine,
    StoneSize,
    StoneSku,
)
from diagold.services import costing

# The client's three heads for stone stock (S1 D4, reaffirmed 18 Sept D9),
# keyed by the Stone Group master's code.
STONE_GROUP_LABELS: dict[str, str] = {"DIA": "DIAMOND", "POLKI": "POLKI", "CS": "COLOR STONE"}
OTHER_GROUP = "OTHER"

ZERO = Decimal("0")
D2 = Decimal("0.01")
D3 = Decimal("0.001")
D4 = Decimal("0.0001")


class ProductionError(ValueError):
    """A rule the client stated was about to be broken. The message is the
    sentence shown to the person at the screen. A ValueError so the generic
    form dialog can refuse the save with it."""


def _dec(value: Any) -> Decimal:
    if value is None or value == "":
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


def next_job_no(session: Session) -> int:
    """Max + 1, never below Tools > Option "Starting Job No" (legacy 25001)."""
    from diagold.services import settings
    try:
        start = int(settings.opt("legacy.production_planning_starting_job_no", session) or 0)
    except ValueError:
        start = 0
    return max(next_number(session, Job.job_no), start)


def next_number(session: Session, column) -> int:
    """The next free number in an explicit sequence (job no, order no, vr no).

    Live numbers migrate as they are, so this is max + 1, never autoincrement.
    A stray text value in the column would otherwise restart the sequence at
    1 and collide with everything, so those are skipped.
    """
    from diagold.db.session import number_lock
    number_lock(session, f"{column.class_.__tablename__}.{column.key}")
    current = session.scalar(select(func.max(column)))
    try:
        return int(current or 0) + 1
    except (TypeError, ValueError):
        numbers = [int(v) for v in session.scalars(select(column))
                   if str(v).strip().isdigit()]
        return (max(numbers) + 1) if numbers else 1


# --------------------------------------------------------------------------
# Stone reference helpers
# --------------------------------------------------------------------------
def stone_group_label(session: Session, stone_sku_id: int | None,
                      particulars: str = "", cache: dict | None = None) -> str:
    """DIAMOND / POLKI / COLOR STONE for a stone, via the Stone master's group.

    A Stone SKU names its stone in free text ("EMERALD PEAR"); the Stone
    master carries the same name with a group. Text that matches no stone
    (e.g. "daank") lands in OTHER rather than being guessed.
    """
    key = ("sku", stone_sku_id) if stone_sku_id else ("txt", (particulars or "").strip().lower())
    if cache is not None and key in cache:
        return cache[key]
    name = particulars or ""
    if stone_sku_id:
        sku = session.get(StoneSku, stone_sku_id)
        name = (sku.stone or sku.sku_code) if sku else name
    label = OTHER_GROUP
    if name.strip():
        info = session.scalar(select(StoneInfo).where(
            func.lower(StoneInfo.name) == name.strip().lower()))
        if info is None:
            # "POLKI 14-16" -> "POLKI"; "DIA.(-2)" -> starts with DIA
            head = name.strip().split(" ")[0].lower()
            info = session.scalar(select(StoneInfo).where(
                func.lower(StoneInfo.name) == head))
        if info is not None and info.stone_group_id:
            grp = session.get(StoneGroup, info.stone_group_id)
            if grp is not None:
                label = STONE_GROUP_LABELS.get(grp.code.upper(), grp.name.upper())
        elif name.strip().upper().startswith("DIA"):
            label = "DIAMOND"
        elif name.strip().upper().startswith("POLKI"):
            label = "POLKI"
    if cache is not None:
        cache[key] = label
    return label


def stone_price(session: Session, stone_sku_id: int | None) -> tuple[Decimal, str]:
    """(price per unit, unit) for valuing stock. Cost price when the catalogue
    has one, else sale price - inventory is valued at cost (assumption)."""
    if not stone_sku_id:
        return ZERO, "Cts"
    sku = session.get(StoneSku, stone_sku_id)
    if sku is None:
        return ZERO, "Cts"
    price = _dec(sku.cost_price) or _dec(sku.sale_price)
    return price, (sku.per or "Cts")


def stone_amount(price: Decimal, unit: str, pcs: int, weight: Decimal) -> Decimal:
    qty = _dec(pcs) if (unit or "").lower().startswith("pc") else _dec(weight)
    return (price * qty).quantize(Decimal("0.01"))


def parse_order_remark(text: str) -> list[dict[str, Any]]:
    """The legacy keeps a job's stone requirement as text on the order:
    "daank/411/19.92, DIA./241/2.81, POLKI/411/28.75". Parse it into
    (particulars, pcs, weight) lines; anything that does not fit is skipped."""
    out: list[dict[str, Any]] = []
    for part in (text or "").split(","):
        bits = [b.strip() for b in part.strip().split("/")]
        if len(bits) < 2 or not bits[0]:
            continue
        try:
            pcs = int(float(bits[1])) if bits[1] else 0
            wt = Decimal(bits[2]) if len(bits) > 2 and bits[2] else ZERO
        except (ValueError, ArithmeticError):
            continue
        out.append({"particulars": bits[0], "pcs": pcs, "weight": wt})
    return out


# --------------------------------------------------------------------------
# Orders -> jobs
# --------------------------------------------------------------------------
def sync_jobs_for_order(session: Session, order: Order) -> list[Job]:
    """Make the order's jobs match its lines: one job per line (R1).

    A line that already has a job keeps it (and the job picks up any change
    to SKU, metal, pieces or dates); a new line gets the next job number; a
    line that was removed cancels its job - unless the job has moved, in
    which case the save is refused so history is never silently detached.
    """
    session.flush()
    existing = {
        j.line_sno: j for j in session.scalars(
            select(Job).where(Job.order_id == order.id, Job.status != "cancelled")
        )
    }
    seen: set[int] = set()
    jobs: list[Job] = []
    for line in order.lines:
        seen.add(line.sno)
        job = existing.get(line.sno)
        if job is None:
            job = Job(job_no=next_job_no(session), order_id=order.id,
                      line_sno=line.sno, status="pending")
            session.add(job)
        job.product_sku_id = line.product_sku_id
        job.account_id = order.account_id
        job.c_ref = line.c_ref
        job.metal_id = line.metal_id
        job.colour = line.colour
        job.pcs = line.pcs or 1
        job.prod_del_date = line.delivery_date or order.delivery_date
        session.flush()
        if not job.id or not session.scalars(
            select(JobBagLine.id).where(JobBagLine.job_id == job.id).limit(1)
        ).first():
            seed_bag_requirements(session, job)
        # A repair order's line names a stock piece: its job is that piece's
        # repair job, keeping the old Stock No (9 Oct T-06).
        if order.is_repair and line.stock_item_id and job.status != "transferred":
            from diagold.db.models import StockItem
            from diagold.services import repair
            item = session.get(StockItem, line.stock_item_id)
            if item is not None:
                repair.link(session, job, item)
        jobs.append(job)

    for sno, job in existing.items():
        if sno in seen:
            continue
        if _job_has_movements(session, job):
            raise ProductionError(
                f"Line {sno} cannot be removed: job {job.job_no} already has "
                "material issued against it. Cancel the job's vouchers first."
            )
        job.status = "cancelled"
        if job.repair_item_id:
            from diagold.services import repair
            repair.release(session, job)
    session.flush()
    return jobs


JOBS_ON_SAVE_SETTING = "pp.jobs_on_order_save"


def order_saved(session: Session, order: Order) -> None:
    """After an order is saved: allot its jobs now (setting on, or a repair
    order), or leave its lines for Production - Planning ▸ Job Card (the
    legacy way, 12 Oct video) and only bring jobs already made up to date."""
    from diagold.services import settings
    if order.is_repair or settings.opt_on(JOBS_ON_SAVE_SETTING, session):
        sync_jobs_for_order(session, order)
    else:
        refresh_order_jobs(session, order)


def refresh_order_jobs(session: Session, order: Order) -> None:
    """Jobs already exploded from the order follow an edit of their line (SKU,
    metal, colour, C-Ref, dates); a removed line cancels its jobs unless one
    has moved, when the save is refused. Pieces stay as the Job Card set them."""
    session.flush()
    lines = {l.sno: l for l in order.lines}
    for job in session.scalars(select(Job).where(Job.order_id == order.id,
                                                 Job.status != "cancelled")):
        line = lines.get(job.line_sno)
        if line is None:
            if _job_has_movements(session, job):
                raise ProductionError(
                    f"Line {job.line_sno} cannot be removed: job {job.job_no} already has "
                    "material issued against it. Cancel the job's vouchers first.")
            job.status = "cancelled"
            continue
        job.product_sku_id = line.product_sku_id
        job.account_id = order.account_id
        job.c_ref = line.c_ref
        job.metal_id = line.metal_id
        job.colour = line.colour
        job.prod_del_date = line.delivery_date or order.delivery_date
    session.flush()


def line_pending_pcs(session: Session, order: Order, line: OrderLine) -> int:
    made = session.scalar(select(func.coalesce(func.sum(Job.pcs), 0)).where(
        Job.order_id == order.id, Job.line_sno == line.sno, Job.status != "cancelled"))
    return max(int(line.pcs or 0) - int(made or 0), 0)


def pending_for_explode(session: Session) -> list[dict[str, Any]]:
    """Job Card ▸ Show Orders: "Pending Orders For Explode" - every order line
    with pieces not yet made into jobs (12 Oct video)."""
    rows = []
    for order in session.scalars(select(Order).order_by(Order.order_no)):
        client = session.get(Account, order.account_id) if order.account_id else None
        for line in order.lines:
            left = line_pending_pcs(session, order, line)
            if left <= 0:
                continue
            metal = session.get(Metal, line.metal_id) if line.metal_id else None
            sku = session.get(ProductSku, line.product_sku_id) if line.product_sku_id else None
            rows.append({
                "_order_id": order.id, "_sno": line.sno, "ord_no": order.order_no,
                "ord_date": order.order_date, "ref_no": order.ref,
                "client": client.name if client else "stock",
                "sku": sku.sku_code if sku else line.sku_desc, "c_ref": line.c_ref,
                "metal": f"{metal.name} {metal.print_on_tag}".strip() if metal else "",
                "col": line.colour, "size": line.size or "-",
                "del_dt": line.delivery_date or order.delivery_date,
                "ord_pcs": int(line.pcs or 0), "pending": left,
                "repair": 1 if order.is_repair else 0,
            })
    return rows


def last_job_no(session: Session) -> int | None:
    return session.scalar(select(func.max(Job.job_no)))


def next_job_card_vr(session: Session) -> int:
    return next_number(session, Job.job_card_vr)


def explode_orders(session: Session, lines: list[dict[str, Any]], *,
                   vr_date: date | None = None) -> tuple[int, list[int]]:
    """Job Card save: each picked order line becomes Prod Pcs ÷ Job/Pcs jobs
    (the last takes the remainder), all on one Job Card voucher number.
    Returns (vr no, job numbers)."""
    if not lines:
        raise ProductionError("Pick the order lines with Show Orders first.")
    vr_no = next_job_card_vr(session)
    made: list[int] = []
    for ln in lines:
        order = session.get(Order, ln["order_id"])
        line = next((l for l in order.lines if l.sno == ln["sno"]), None) if order else None
        if line is None:
            raise ProductionError("That order line no longer exists - Show Orders again.")
        left = line_pending_pcs(session, order, line)
        prod = int(ln.get("prod_pcs") or 0)
        per = int(ln.get("job_pcs") or prod or 0)
        if prod <= 0 or per <= 0:
            raise ProductionError(f"Order {order.order_no} line {line.sno}: Prod Pcs and "
                                  "Job/Pcs must be 1 or more.")
        if prod > left:
            raise ProductionError(f"Order {order.order_no} line {line.sno}: only {left} "
                                  f"pc(s) are left to make, not {prod}.")
        while prod > 0:
            pcs = min(per, prod)
            prod -= pcs
            job = Job(job_no=next_job_no(session), order_id=order.id, line_sno=line.sno,
                      status="pending", product_sku_id=line.product_sku_id,
                      account_id=order.account_id, c_ref=line.c_ref,
                      metal_id=line.metal_id, colour=line.colour, pcs=pcs,
                      prod_date=vr_date or date.today(),
                      prod_del_date=ln.get("due") or line.delivery_date
                      or order.delivery_date, job_card_vr=vr_no)
            session.add(job)
            session.flush()
            seed_bag_requirements(session, job)
            made.append(job.job_no)
    session.flush()
    return vr_no, made


def delete_order(session: Session, order: Order) -> None:
    """Delete an order together with the jobs its lines allotted.

    An order is deletable only while nothing has happened to it on the
    floor. A job with a voucher posted, stones issued against it, or a
    return booked is history, and history is never detached - the order
    stays and the message says which job holds it up.
    """
    jobs = list(session.scalars(select(Job).where(Job.order_id == order.id)))
    for job in jobs:
        if _job_has_movements(session, job) or session.scalars(
            select(StoneIssue.id).where(StoneIssue.job_id == job.id).limit(1)
        ).first() or session.scalars(
            select(InventoryReturn.id).where(InventoryReturn.job_id == job.id).limit(1)
        ).first():
            raise ProductionError(
                f"Order {order.order_no} cannot be deleted: job {job.job_no} "
                "already has vouchers or stones against it. Cancel those "
                "first, or leave the order in place - it is part of the "
                "job's history."
            )
    for job in jobs:
        if job.repair_item_id:
            from diagold.services import repair
            repair.release(session, job)
        for line in session.scalars(select(JobBagLine).where(JobBagLine.job_id == job.id)):
            session.delete(line)
        for log in session.scalars(select(PrintLog).where(PrintLog.job_id == job.id)):
            session.delete(log)
        session.delete(job)           # steps go with it
    for log in session.scalars(select(PrintLog).where(PrintLog.order_id == order.id)):
        session.delete(log)
    session.delete(order)             # lines go with it
    session.flush()


def _job_has_movements(session: Session, job: Job) -> bool:
    if session.scalars(select(JobVoucher.id).where(JobVoucher.job_id == job.id).limit(1)).first():
        return True
    return bool(session.scalars(
        select(JobBagMovement.id).join(JobBagLine)
        .where(JobBagLine.job_id == job.id).limit(1)
    ).first())


def seed_bag_requirements(session: Session, job: Job) -> None:
    """A new job's bag starts with the SKU's stone lines as its requirement,
    so Req and Pnd are visible before a single stone is issued."""
    order = session.get(Order, job.order_id) if job.order_id else None
    if order is not None and order.is_repair:
        # UNCONFIRMED (2 Oct Q9 / D8, probable): a repair does not carry the
        # old piece's stone detail forward, so its bag starts empty.
        return
    stones = session.scalars(
        select(ProductSkuStone).where(ProductSkuStone.product_id == job.product_sku_id)
    ).all() if job.product_sku_id else []
    if not stones:
        # No stone grid on the SKU: the order remark may carry the
        # requirement as text (18 Sept R14) - "daank/411/19.92, DIA./241/2.81".
        order = session.get(Order, job.order_id) if job.order_id else None
        for line in parse_order_remark(order.remark if order else ""):
            session.add(JobBagLine(
                job_id=job.id, stone_sku_id=None, particulars=line["particulars"],
                size="", unit="ct",
                req_pcs=line["pcs"] * max(int(job.pcs or 1), 1),
                req_wt=line["weight"] * max(int(job.pcs or 1), 1),
            ))
        session.flush()
        return
    for st in stones:
        sku = session.get(StoneSku, st.stone_sku_id) if st.stone_sku_id else None
        size = session.get(StoneSize, st.size_id) if st.size_id else None
        session.add(JobBagLine(
            # a stone the SKU still names but which no longer exists keeps
            # its description and loses the link, rather than failing the save
            job_id=job.id, stone_sku_id=sku.id if sku else None,
            particulars=(sku.stone if sku else "") or st.description,
            size=(size.name if size else "") or (sku.size if sku else ""),
            s_type=(sku.stone_type if sku else ""),
            setting_type_id=st.setting_type_id,
            unit="ct" if (st.per or "Cts").lower().startswith("ct") else "pcs",
            req_pcs=int(st.pieces or 0) * max(int(job.pcs or 1), 1),
            req_wt=_dec(st.weight_cts) * max(int(job.pcs or 1), 1),
        ))
    session.flush()  # the session runs with autoflush off


# --------------------------------------------------------------------------
# Routes (Job Mapping)
# --------------------------------------------------------------------------
def group_names(session: Session) -> list[str]:
    names = session.scalars(
        select(DefaultProcessStep.group_name).where(DefaultProcessStep.is_active == True)
        .distinct().order_by(DefaultProcessStep.group_name)
    ).all()
    names = [n or "Default" for n in names]
    if "Default" in names:
        names.remove("Default")
        names.insert(0, "Default")
    return names


def group_steps(session: Session, group_name: str) -> list[ManufacturingProcess]:
    rows = session.scalars(
        select(DefaultProcessStep)
        .where(DefaultProcessStep.group_name == group_name,
               DefaultProcessStep.is_active == True)
        .order_by(DefaultProcessStep.step_no)
    ).all()
    out = []
    for r in rows:
        p = session.get(ManufacturingProcess, r.process_id) if r.process_id else None
        if p is not None:
            out.append(p)
    return out


def _step_has_vouchers(session: Session, step: JobStep) -> bool:
    return bool(session.scalars(
        select(JobVoucher.id).where(JobVoucher.step_id == step.id).limit(1)
    ).first())


def map_job(session: Session, job: Job, group_name: str,
            start: date | None = None, days_per_step: int = 1) -> list[JobStep]:
    """Copy a process group's ordered steps onto the job with a due date per
    step. Refused once material has moved on the current route."""
    processes = group_steps(session, group_name)
    if not processes:
        raise ProductionError(
            f"Process group '{group_name}' has no steps. Add them under "
            "Master > Set Default Process first."
        )
    if job.repair_item_id:
        # A repaired piece is already made: its route starts at the repair
        # process, not at CAD (17 Nov T-06: job 25007 went CAD -> CASTING).
        from diagold.services import settings
        first = (settings.opt("pp.repair_start_process", session) or "").strip().lower()
        at = next((i for i, p in enumerate(processes) if p.name.strip().lower() == first),
                  None)
        if at:
            processes = processes[at:]
    start = start or job.prod_date or date.today()
    rows = [
        {"process_id": p.id,
         "due_date": start + timedelta(days=days_per_step * i)}
        for i, p in enumerate(processes, start=1)
    ]
    return set_job_steps(session, job, rows)


def set_job_steps(session: Session, job: Job, rows: list[dict]) -> list[JobStep]:
    """Replace the job's route with the given (process_id, due_date) rows.

    Steps that already carry vouchers are kept in place - the route may grow
    (a repair step inserted) but history is never cut out from under it.
    """
    session.flush()
    kept = {s.process_id: s for s in job.steps if _step_has_vouchers(session, s)}
    wanted = [r for r in rows if r.get("process_id")]
    if not wanted:
        raise ProductionError("A route needs at least one process step.")
    for pid, step in kept.items():
        if pid not in [r["process_id"] for r in wanted]:
            proc = session.get(ManufacturingProcess, pid)
            raise ProductionError(
                f"'{proc.name if proc else pid}' already has vouchers on this "
                "job and cannot be removed from its route."
            )
    for step in list(job.steps):
        if step.process_id not in kept:
            session.delete(step)
    session.flush()
    used: set[int] = set()
    out: list[JobStep] = []
    for seq, r in enumerate(wanted, start=1):
        pid = int(r["process_id"])
        proc = session.get(ManufacturingProcess, pid)
        if proc is None:
            raise ProductionError("One of the route steps is not a known process.")
        step = kept.get(pid) if pid not in used else None
        used.add(pid)
        if step is None:
            step = JobStep(job_id=job.id, process_id=pid,
                           weight_bearing=bool(proc.weight_bearing))
            session.add(step)
        step.seq = seq
        step.due_date = r.get("due_date")
        out.append(step)
    if job.status == "pending":
        job.status = "mapped"
    if job.mapped_on is None:
        job.mapped_on = date.today()
    session.flush()
    session.refresh(job)
    return out


def copy_route_to_siblings(session: Session, job: Job) -> int:
    """'Copy To All' - apply this job's route to every other job of its order.
    Returns how many jobs were mapped."""
    if not job.steps:
        raise ProductionError(f"Job {job.job_no} has no route to copy yet.")
    if not job.order_id:
        return 0
    rows = [{"process_id": s.process_id, "due_date": s.due_date} for s in job.steps]
    n = 0
    for sibling in session.scalars(
        select(Job).where(Job.order_id == job.order_id, Job.id != job.id,
                          Job.status != "cancelled")
    ):
        set_job_steps(session, sibling, rows)
        n += 1
    return n


def route_string(session: Session, job: Job) -> str:
    """The short form shown in headers: 'HM RHM PP ST FP fs Meena Puwai'."""
    parts = []
    for s in job.steps:
        p = session.get(ManufacturingProcess, s.process_id)
        if p is not None:
            parts.append(p.short_code or p.name)
    return " ".join(parts)


def pending_jobs(session: Session) -> list[Job]:
    """'Pending Jobs For Definition' - allotted, not yet routed (UX4)."""
    return list(session.scalars(
        select(Job).where(Job.status == "pending").order_by(Job.job_no)
    ))


# --------------------------------------------------------------------------
# Issue / receive vouchers
# --------------------------------------------------------------------------
def open_issue(session: Session, step: JobStep) -> JobVoucher | None:
    """The first issue on this step not yet received back in full."""
    job = session.get(Job, step.job_id)
    return next((v for v in _step_issues(session, step)
                 if issue_left(session, job, v) > 0), None)


def issue_share(job: Job, issue: JobVoucher) -> Decimal:
    """The pieces an issue carries: its split share, else the whole job."""
    return _dec(issue.share) if issue.share is not None else _dec(job.pcs or 1)


# Part receipts (19 Nov, legacy job 30083 NS-2341): one issue of 1 pc to the
# karigar comes back as 0.5 + 0.5 on two receipts, and each part goes on
# through the route by itself (COLOUR 0.5 while the other 0.5 is still at
# HandMade). A receipt's share is the pieces it brought back; none = all that
# was left of its issue.
def _step_issues(session: Session, step: JobStep) -> list[JobVoucher]:
    return list(session.scalars(select(JobVoucher).where(
        JobVoucher.step_id == step.id, JobVoucher.kind == "issue").order_by(JobVoucher.id)))


def receipts_of(session: Session, issue: JobVoucher) -> list[JobVoucher]:
    return list(session.scalars(select(JobVoucher).where(
        JobVoucher.kind == "receive", JobVoucher.issue_id == issue.id).order_by(JobVoucher.id)))


def back_share(job: Job, issue: JobVoucher, receive: JobVoucher) -> Decimal:
    """The pieces one receipt brought back."""
    return _dec(receive.share) if receive.share is not None else issue_share(job, issue)


def issue_left(session: Session, job: Job, issue: JobVoucher) -> Decimal:
    """Pieces of an issue still with the karigar."""
    back = sum((back_share(job, issue, r) for r in receipts_of(session, issue)), ZERO)
    return max(issue_share(job, issue) - back, ZERO)


def step_shares(session: Session, job: Job, step: JobStep) -> tuple[Decimal, Decimal, list]:
    """(issued, still out, open issues) on a step, in pieces."""
    issues = _step_issues(session, step)
    left = {v.id: issue_left(session, job, v) for v in issues}
    open_ = [v for v in issues if left[v.id] > 0]
    return (sum((issue_share(job, v) for v in issues), ZERO),
            sum((left[v.id] for v in open_), ZERO), open_)


def step_received(session: Session, job: Job, step: JobStep) -> Decimal:
    """Pieces received back on a step, all its issues together."""
    return sum((back_share(job, v, r) for v in _step_issues(session, step)
                for r in receipts_of(session, v)), ZERO)


def step_available(session: Session, job: Job, step: JobStep) -> Decimal:
    """Pieces that may go out on this step now: what came back from the step
    before it (the whole job for the first step), less what is issued here."""
    pcs = _dec(job.pcs or 1)
    steps = list(job.steps)
    at = next((i for i, s_ in enumerate(steps) if s_.id == step.id), 0)
    # A step done twice (rework: HandMade -> Repair HM -> HandMade again, job
    # 28853) counts once - nothing gives more pieces than the job has.
    base = min(step_received(session, job, steps[at - 1]), pcs) if at > 0 else pcs
    issued = sum((issue_share(job, v) for v in _step_issues(session, step)), ZERO)
    return max(base - issued, ZERO)


def issued_weights(issue: JobVoucher) -> tuple[Decimal | None, Decimal | None]:
    """What a receipt starts at: the issued gross / net, or - an issue that
    went out unweighed with Extra metal (HandMade: Extra 10.000) - that metal
    as the gross and net (19 Nov; legacy job 30093: Extra 6.785, received
    6.785 / 6.785)."""
    gross = _dec(issue.gross_wt) if issue.gross_wt is not None else None
    net = _dec(issue.net_wt) if issue.net_wt is not None else None
    if gross is None and net is None and _dec(issue.extra) > 0:
        gross = net = _dec(issue.extra)
    return gross, net


def available_weights(session: Session, job: Job,
                      step: JobStep) -> tuple[Decimal | None, Decimal | None]:
    """Gross and net that may go out on this step: what came back from the
    step before, less what is already issued here - the part's own weight
    (job 30083: COLOUR issues 6.755, then 10.530). Else the last weights."""
    steps = list(job.steps)
    at = next((i for i, s_ in enumerate(steps) if s_.id == step.id), 0)
    if at == 0:
        return last_weights(session, job)
    prev = steps[at - 1]
    backs = [r for v in _step_issues(session, prev) for r in receipts_of(session, v)]
    if not backs or any(r.net_wt is None for r in backs):
        return last_weights(session, job)
    out = [v for v in _step_issues(session, step) if v.net_wt is not None]
    gross = sum((_dec(r.gross_wt) for r in backs), ZERO) - sum((_dec(v.gross_wt) for v in out), ZERO)
    net = sum((_dec(r.net_wt) for r in backs), ZERO) - sum((_dec(v.net_wt) for v in out), ZERO)
    if net <= 0:
        return last_weights(session, job)
    return max(gross, ZERO).quantize(D3), net.quantize(D3)


def step_done(session: Session, job: Job, step: JobStep) -> bool:
    return step_received(session, job, step) >= _dec(job.pcs or 1)


def post_voucher(session: Session, job: Job, step: JobStep, kind: str,
                 worker_id: int | None, *, vr_date: date | None = None,
                 vr_time: str = "", pcs: int = 0, gross_wt: Any = None,
                 net_wt: Any = None, vr_no: int | None = None,
                 user_id: int | None = None, **extra: Any) -> JobVoucher:
    """Record an ISSUE to a worker or a RECEIVE back from them on one step."""
    if kind not in JobVoucher.KINDS:
        raise ProductionError(f"Unknown voucher kind '{kind}'.")
    if job.status == "cancelled":
        raise ProductionError(f"Job {job.job_no} is cancelled.")
    if job.status == "transferred":
        raise ProductionError(
            f"Job {job.job_no} is already in ready stock. To correct it, delete its "
            "stock item in Item Search - the job comes back to Pending for MFG "
            "Transfer - then fix it here and transfer it again."
        )
    if not job.steps:
        raise ProductionError(
            f"Job {job.job_no} has no route yet. Map it in Job Mapping before "
            "issuing anything on it."
        )
    if step.job_id != job.id:
        raise ProductionError("That step does not belong to this job.")
    if not worker_id:
        raise ProductionError(
            "Worker is required - every issue and receive must say who has "
            "the piece."
        )
    if session.get(Account, worker_id) is None:
        raise ProductionError("The worker is not on the Account master.")

    gross = None if gross_wt in (None, "") else _dec(gross_wt)
    net = None if net_wt in (None, "") else _dec(net_wt)
    stone_wt = _dec(extra.get("stone_wt"))
    if step.weight_bearing:
        # The weight that matters is what comes BACK: loss is derived from the
        # receive. The client's own live rows issue HandMade with no metal
        # weight (Vr 3018 carried only stones, Vr 3019 nothing at all), so an
        # issue may go out unweighed; a receive on a metal step may not.
        if kind == "receive" and not (net and net > 0) and \
                receive_weight_optional(session, step):
            pass
        elif kind == "receive" and not (net and net > 0):
            # Unless nothing weighed went out either: the 12 Oct walkthrough
            # issues and receives CASTING on job 29456 with no weight at all
            # (Vr 3247 / 3245) - the first weight is HandMade's 50.000.
            _i, _o, open_now = step_shares(session, job, step)
            out = next((v for v in open_now if v.worker_id == worker_id), None) \
                or (open_now[0] if open_now else None)
            if out is None or _dec(out.net_wt) > 0 or any(
                    _dec(extra.get(k)) > 0 for k in ("scrap", "dust", "rej_wt")):
                raise ProductionError(
                    "This step carries metal - enter the gross and net weight "
                    "received back from the worker."
                )
    else:
        # Design-only step: nothing is weighed, so nothing may be typed.
        if (gross and gross > 0) or (net and net > 0):
            raise ProductionError(
                "This step (design only) carries no metal weight. Leave the "
                "weights empty."
            )
        gross = net = None

    issue_ref = None
    share = None
    if kind == "receive":
        _iss, _out, open_ = step_shares(session, job, step)
        # Split step: the receipt closes the issue to this worker.
        issue_ref = next((v for v in open_ if v.worker_id == worker_id), None) \
            or (open_[0] if open_ else None)
        if issue_ref is None:
            raise ProductionError(
                "Nothing is out on this step - issue it to a worker before "
                "receiving it back."
            )
        # Work issued to one karigar is received from that karigar (17 Nov
        # T-11: Vr 54 went on SUBROTO PALASH while job 25007 was out with
        # SUBROTO MAITI, and PALASH's Mt Bal fell to -91.763).
        # A part back (0.5 of 1 pc): the receipt keeps its share; without one
        # it brings back all that is still out on the issue.
        left = issue_left(session, job, issue_ref)
        if extra.get("share") not in (None, "", 0):
            share = _dec(extra.get("share"))
            if share <= 0:
                raise ProductionError("The pieces received must be more than 0.")
            if share > left:
                raise ProductionError(
                    f"Only {left.normalize():f} pc of Vr {issue_ref.vr_no} is still out with "
                    "the karigar.")
        else:
            share = left
        if share >= issue_share(job, issue_ref):
            share = None                       # the whole issue back at once
        if worker_id is None:
            worker_id = issue_ref.worker_id
        elif issue_ref.worker_id and issue_ref.worker_id != worker_id:
            who = session.get(Account, issue_ref.worker_id)
            proc = session.get(ManufacturingProcess, step.process_id)
            raise ProductionError(
                f"Job {job.job_no} {proc.name if proc else ''} was issued to "
                f"{who.name if who else 'another karigar'} (Vr {issue_ref.vr_no}) - receive it "
                "from that karigar, or change the karigar on the issue first.")
    else:
        issued, out, open_ = step_shares(session, job, step)
        total = _dec(job.pcs or 1)
        avail = step_available(session, job, step)
        if extra.get("share") not in (None, "", 0):
            share = _dec(extra.get("share"))
            if share <= 0:
                raise ProductionError("The split share must be more than 0.")
            if share > total:
                raise ProductionError(f"The job has {job.pcs} pc - a share cannot be more.")
        if avail <= 0 and not open_ and step_done(session, job, step):
            avail = total                      # rework: the whole piece goes again
        if avail <= 0:
            raise ProductionError(
                "This step is already out in full - receive it back first." if open_
                else "Nothing has come back from the step before yet - receive it first.")
        if share is None:
            share = avail
        if share > avail:
            raise ProductionError(
                f"Only {avail.normalize():f} pc of this step is left to issue.")
        if share >= total:
            share = None                       # the whole job: no split
    allow = extra.get("allow_loss_pct")
    if allow in (None, ""):
        allow = default_allow_loss_pct(session, step, issue_ref, worker_id)
    allow = _dec(allow)
    if allow < 0 or allow >= 100:
        raise ProductionError("Allowed loss % must be between 0 and 100.")
    manual_price, manual_amt = _dec(extra.get("manual_price")), _dec(extra.get("manual_amt"))
    if not manual_price and kind == "receive":
        # The karigar's L Price for the process (Select Worker Process, 17 Nov
        # T-01) is his labour per gram, on the net received when none is typed.
        wp = worker_process(session, worker_id, step.process_id)
        if wp is not None and _dec(wp.labour_price) > 0:
            manual_price = _dec(wp.labour_price)
            if not manual_amt and net is not None:
                manual_amt = (manual_price * _dec(net)).quantize(D2)
    v = JobVoucher(
        vr_no=vr_no or next_number(session, JobVoucher.vr_no),
        kind=kind, job_id=job.id, step_id=step.id,
        issue_id=issue_ref.id if issue_ref is not None else None,
        worker_id=worker_id, vr_date=vr_date or date.today(), vr_time=vr_time,
        pcs=int(pcs or 0), share=share, gross_wt=gross, net_wt=net,
        stone_wt=stone_wt, extra=_dec(extra.get("extra")),
        finding=_dec(extra.get("finding")), mould=_dec(extra.get("mould")),
        wip_value=_dec(extra.get("wip_value")),
        del_date=extra.get("del_date"), rej_pcs=int(extra.get("rej_pcs") or 0),
        rej_wt=_dec(extra.get("rej_wt")), scrap=_dec(extra.get("scrap")),
        dust=_dec(extra.get("dust")), remark=extra.get("remark") or "",
        allow_loss_pct=allow, user_id=user_id,
        mt_price=_dec(extra.get("mt_price")), mt_amt=_dec(extra.get("mt_amt")),
        manual_price=manual_price, manual_amt=manual_amt,
        rej_type=(extra.get("rej_type") or "")[:24],
        price_on=extra.get("price_on") or "NetWt", ref_no=(extra.get("ref_no") or "")[:40],
    )
    session.add(v)
    if job.status in ("pending", "mapped"):
        job.status = "in_progress"
    # Receiving the last step of the route finishes the job. ASSUMPTION: the
    # finished piece is "in stock" at that receipt (18 Sept Q8 - it may be the
    # MFG transfer instead once that module exists).
    session.flush()
    if kind == "receive" and job.steps and step.id == job.steps[-1].id \
            and step_done(session, job, step):
        job.status = "complete"
        job.completed_on = v.vr_date
        session.flush()
    if kind == "issue":
        _claim_bag_movements(session, v)
    else:
        _claim_bag_movements(session, issue_ref)
        refresh_setting_labour(session, v)
    return v


def worker_process(session: Session, worker_id: int | None,
                   process_id: int | None) -> WorkerProcess | None:
    """The karigar's own row for a process (Account ▸ Select Worker Process)."""
    if not worker_id or not process_id:
        return None
    return session.scalar(select(WorkerProcess).where(
        WorkerProcess.account_id == worker_id, WorkerProcess.process_id == process_id))


def _l_price(session: Session, worker_id: int | None, process_id: int | None) -> Decimal | None:
    """The karigar's L Price for a process, or None when he has none."""
    wp = worker_process(session, worker_id, process_id)
    return _dec(wp.labour_price) if wp is not None and _dec(wp.labour_price) > 0 else None


def default_allow_loss_pct(session: Session, step: JobStep,
                           issue: JobVoucher | None = None,
                           worker_id: int | None = None) -> Decimal:
    """The allowed loss % a new line starts on: the karigar's own figure for
    the process (17 Nov T-01, legacy "Select Worker Process": DEEPAK HandMade
    3%, Setting 4%), else a receive takes its issue's figure, else the process
    master's (28 Sept: HandMade 3.5, Setting 3.0, PrePolish 0.35)."""
    wid = worker_id or (issue.worker_id if issue is not None else None)
    wp = worker_process(session, wid, step.process_id)
    if wp is not None:
        return _dec(wp.allow_metal_loss_pct)
    if issue is not None and issue.allow_loss_pct is not None:
        return _dec(issue.allow_loss_pct)
    process = session.get(ManufacturingProcess, step.process_id)
    return _dec(process.loss_percent if process else 0)


def part_net(issue: JobVoucher, receive: JobVoucher | None) -> Decimal | None:
    """The issued net weight a receipt answers for: all of it, or a part
    receipt's share of it (0.5 of 1 pc -> half; the parts add up to the
    issue, so the step's loss totals right)."""
    if issue.net_wt is None:
        return None
    if receive is None or receive.share is None:
        return _dec(issue.net_wt)
    whole = _dec(issue.share) if issue.share is not None else _dec(issue.pcs or 1) or Decimal(1)
    return (_dec(issue.net_wt) * _dec(receive.share) / whole).quantize(D3)


def step_loss(issue: JobVoucher | None, receive: JobVoucher | None) -> Decimal | None:
    """Loss on one issue/receive pair, or None when it cannot be known yet."""
    if issue is None or receive is None:
        return None
    if issue.net_wt in (None, 0) or receive.net_wt is None:
        return None
    # F5 metal handed back on the receipt (its Extra) is not lost (24 Nov).
    return (part_net(issue, receive) - _dec(receive.net_wt)
            - _dec(receive.scrap) - _dec(receive.dust) - _dec(receive.extra)).quantize(D3)


@dataclass
class LossDetail:
    """Loss on one received step, beside what the karigar was allowed.

    ``loss`` can be negative - setting adds stone weight, so BANG-577's
    Setting step shows -0.300 / -0.96% (28 Sept §4.5).
    """

    loss: Decimal                 # grams
    loss_pct: Decimal             # of the issued net weight
    allow_pct: Decimal
    allowed: Decimal              # grams the karigar may lose on this step
    excess: Decimal               # loss beyond the allowance (negative = under)
    # True when the step went out unweighed: nothing to subtract from, so the
    # loss is read as the allowance - the legacy HandMade row of job 28853
    # shows exactly that (1.141 = 3.5% x 32.610).
    from_allowance: bool = False


ALLOWANCE_BASIS_SETTING = "loss.allowance_basis"     # "issued" (default) / "received"
_basis_cache: tuple[float, str] = (-1e9, "issued")


def _allowance_basis() -> str:
    """The setting, read at most every few seconds - a ledger asks per row."""
    import time
    global _basis_cache
    if time.monotonic() - _basis_cache[0] > 5:
        from diagold.db.session import SessionLocal
        from diagold.services import settings
        with SessionLocal() as s:
            _basis_cache = (time.monotonic(),
                            settings.get_setting(s, ALLOWANCE_BASIS_SETTING, "issued"))
    return _basis_cache[1]


def allowed_loss(receive: JobVoucher, allow_pct: Decimal,
                 issue: JobVoucher | None = None, basis: str | None = None) -> Decimal:
    """Grams allowed on a receive: allowed % of the net weight ISSUED.

    Verified on the legacy Worker Ledger of 5 Oct (ABHIJEET DAS): 3% x 11.240
    issued = 0.337 (returned 10.530), 3% x 25.380 = 0.761, 3% x 33.220 = 0.997.
    When the step went out unweighed there is only the received weight to
    work from - job 28853's HandMade: 3.5% x 32.610 received = 1.141. The 28
    Sept ledger row "3.5% x 83.240 returned = 2.913" disagrees, so the basis
    is a setting (Tools ▸ Option) until the client confirms (28 Sept Q3,
    5 Oct Q3).
    """
    if basis is None:
        basis = _allowance_basis()
    base = receive.net_wt
    if basis == "issued" and issue is not None and issue.net_wt is not None \
            and _dec(issue.net_wt) > 0:
        base = part_net(issue, receive)
    return (_dec(base) * allow_pct / Decimal("100")).quantize(D3)


def loss_detail(process: ManufacturingProcess | None, issue: JobVoucher | None,
                receive: JobVoucher | None) -> LossDetail | None:
    """Loss, loss % and allowance for one issue/receive pair (T-04).

    loss   = issued net - received net - scrap - dust
    loss % = loss / issued net x 100
    """
    if issue is None or receive is None or receive.net_wt is None:
        return None
    allow_pct = _dec(receive.allow_loss_pct if receive.allow_loss_pct is not None
                     else issue.allow_loss_pct if issue.allow_loss_pct is not None
                     else (process.loss_percent if process else 0))
    allowed = allowed_loss(receive, allow_pct, issue)
    actual = step_loss(issue, receive)
    if actual is None:
        return LossDetail(loss=allowed, loss_pct=allow_pct.quantize(Decimal("0.01")),
                          allow_pct=allow_pct, allowed=allowed, excess=ZERO,
                          from_allowance=True)
    pct = (actual / part_net(issue, receive) * 100).quantize(Decimal("0.01"))
    return LossDetail(loss=actual, loss_pct=pct, allow_pct=allow_pct, allowed=allowed,
                      excess=(actual - allowed).quantize(D3))


@dataclass
class HistoryRow:
    step: JobStep
    process: ManufacturingProcess | None
    issue: JobVoucher | None
    receive: JobVoucher | None
    worker: str = ""
    loss: Decimal | None = None
    detail: LossDetail | None = None
    cont: bool = False          # a further part receipt of the issue above


def history_rows(session: Session, job: Job) -> list[HistoryRow]:
    """One row per issue (paired with the receive that closed it), in the
    order things happened, then any route step nothing has touched yet."""
    vouchers = session.scalars(
        select(JobVoucher).where(JobVoucher.job_id == job.id).order_by(JobVoucher.id)
    ).all()
    receives: dict[int, list[JobVoucher]] = {}
    for v in vouchers:
        if v.kind == "receive" and v.issue_id:
            receives.setdefault(v.issue_id, []).append(v)
    steps = {s.id: s for s in job.steps}
    procs = {s.id: session.get(ManufacturingProcess, s.process_id) for s in job.steps}
    rows: list[HistoryRow] = []
    touched: set[int] = set()
    for v in vouchers:
        if v.kind != "issue":
            continue
        step = steps.get(v.step_id)
        if step is None:
            continue
        touched.add(step.id)
        worker = session.get(Account, v.worker_id)
        name = worker.name if worker else ""
        if v.share is not None:
            name += f" ({_dec(v.share).normalize():f} pc)"
        # One row per receipt: a part receipt (0.5 back of 1 pc) gets a row of
        # its own under the issue, as the legacy Job History shows (19 Nov).
        for n, rcv in enumerate(receives.get(v.id) or [None]):
            detail = loss_detail(procs.get(step.id), v, rcv) if step.weight_bearing else None
            rows.append(HistoryRow(step=step, process=procs.get(step.id), issue=v,
                                   receive=rcv, worker=name,
                                   loss=detail.loss if detail else None, detail=detail,
                                   cont=n > 0))
    for s in job.steps:
        if s.id not in touched:
            rows.append(HistoryRow(step=s, process=procs.get(s.id), issue=None,
                                   receive=None))
    return rows


def job_summary(session: Session, job: Job) -> dict[str, Any]:
    """The block under Job History: PND (steps not started, by short code),
    WIP (issued, not back), Rejection, MFG transfer counts, total pcs."""
    rows = history_rows(session, job)
    pnd_parts = []
    total = _dec(job.pcs or 1)
    wip = ZERO
    for s in job.steps:
        issued, out, _open = step_shares(session, job, s)
        wip += out
        if issued < total:
            p = session.get(ManufacturingProcess, s.process_id)
            pnd_parts.append(f"{(p.short_code or p.name) if p else '?'} "
                             f"{(total - issued).normalize():f}")
    wip = wip.normalize() if wip else 0
    rejection = sum(int(r.receive.rej_pcs or 0) for r in rows if r.receive is not None)
    order = session.get(Order, job.order_id) if job.order_id else None
    return {
        "pnd": " ".join(pnd_parts),
        "wip": wip,
        "rejection": rejection,
        # Finished (last step received) and not yet priced into stock is
        # Pending for MFG Transfer; transferred is in ready stock (28 Sept R2).
        "pnd_mfg_transfer": job.pcs if job.status == "complete" else 0,
        "mfg_transfer": job.pcs if job.status == "transferred" else 0,
        "total_pcs": job.pcs,
        "order_remark": _order_remark(session, job, order),
    }


def _order_remark(session: Session, job: Job, order: Order | None) -> str:
    """The job's Order Remark; a repair job with none of its own shows the
    remark of the order the piece was first made on (legacy job 30283 carries
    29796's 'daank/245/11.03, DIA./62/0.63 ...', 17 Nov T-06)."""
    own = (order.remark or "").strip() if order else ""
    if own or not job.repair_item_id:
        return own
    from diagold.db.models import StockItem
    item = session.get(StockItem, job.repair_item_id)
    first = session.get(Job, item.job_id) if item is not None and item.job_id else None
    orig = session.get(Order, first.order_id) if first is not None and first.order_id else None
    return (orig.remark or "").strip() if orig else ""


# --------------------------------------------------------------------------
# Stock
# --------------------------------------------------------------------------
def stock_row(session: Session, location_id: int, material_class: str,
              ref_id: int | None, size: str = "", ref_text: str = "",
              create: bool = False) -> MaterialStock | None:
    stmt = select(MaterialStock).where(
        MaterialStock.location_id == location_id,
        MaterialStock.material_class == material_class,
        MaterialStock.size == (size or ""),
    )
    if ref_id:
        stmt = stmt.where(MaterialStock.ref_id == ref_id)
    else:
        stmt = stmt.where(MaterialStock.ref_id.is_(None),
                          MaterialStock.ref_text == (ref_text or ""))
    row = session.scalars(stmt).first()
    if row is None and create:
        row = MaterialStock(location_id=location_id, material_class=material_class,
                            ref_id=ref_id, ref_text=ref_text or "", size=size or "",
                            pcs=0, weight=ZERO)
        session.add(row)
        session.flush()
    return row


def stock_balance(session: Session, location_id: int, material_class: str,
                  ref_id: int | None, size: str = "", ref_text: str = "") -> tuple[int, Decimal]:
    row = stock_row(session, location_id, material_class, ref_id, size, ref_text)
    return (int(row.pcs), _dec(row.weight)) if row else (0, ZERO)


def holdings(session: Session, material_class: str, ref_id: int | None,
             size: str = "", ref_text: str = "") -> list[tuple[Location, int, Decimal]]:
    """Every location holding some of this item, most first."""
    stmt = select(MaterialStock).where(
        MaterialStock.material_class == material_class,
        MaterialStock.size == (size or ""),
        (MaterialStock.pcs > 0) | (MaterialStock.weight > 0),
    )
    if ref_id:
        stmt = stmt.where(MaterialStock.ref_id == ref_id)
    else:
        stmt = stmt.where(MaterialStock.ref_id.is_(None),
                          MaterialStock.ref_text == (ref_text or ""))
    out = []
    for row in session.scalars(stmt):
        loc = session.get(Location, row.location_id)
        if loc is not None:
            out.append((loc, int(row.pcs), _dec(row.weight)))
    out.sort(key=lambda t: (t[1], t[2]), reverse=True)
    return out


def stone_issue_shortfalls(session: Session, rows: list[dict[str, Any]]) -> list[str]:
    """Stone lines that would take a location below zero, the way the legacy
    lists them: "Primary  daank  - Cl Wt -9796.06" (12 Oct, Vr 14800)."""
    need: dict[tuple, list[Any]] = {}
    for r in rows:
        if not r.get("location_id"):
            continue
        key = (r["location_id"], r.get("stone_sku_id"), r.get("size") or "",
               "" if r.get("stone_sku_id") else (r.get("particulars") or ""))
        acc = need.setdefault(key, [0, ZERO])
        acc[0] += int(r.get("pcs") or 0)
        acc[1] += _dec(r.get("weight"))
    out = []
    for (loc_id, ref, size, text), (pcs, wt) in need.items():
        have_pcs, have_wt = stock_balance(session, loc_id, "stone", ref, size, text)
        if wt > have_wt or pcs > have_pcs:
            loc = session.get(Location, loc_id)
            sku = session.get(StoneSku, ref) if ref else None
            out.append(f"{loc.name if loc else '?'}  {sku.sku_code if sku else text}"
                       f"{' ' + size if size and sku and size not in sku.sku_code else ''}"
                       f"  - Cl Wt {(have_wt - wt).quantize(D3)}"
                       + (f", Cl Pcs {have_pcs - pcs}" if pcs > have_pcs else ""))
    return out


def adjust_stock(session: Session, location_id: int, material_class: str,
                 ref_id: int | None, d_pcs: int, d_wt: Any, size: str = "",
                 ref_text: str = "", what: str = "", *, kind: str = "adjust",
                 mv_date: date | None = None, job_id: int | None = None,
                 ref_kind: str = "", ref_no: int | None = None,
                 remark: str = "", allow_negative: bool = False,
                 account_id: int | None = None, fine_wt: Any = None,
                 value: Decimal | None = None) -> MaterialStock:
    """Move stock in (+) or out (-). Going below zero is refused unless the
    caller allows it (Inventory's block / warn / allow setting). Every call
    also writes one :class:`StockMovement`, the ledger the reports read."""
    if not location_id:
        raise ProductionError("A stock location is required.")
    if session.get(Location, location_id) is None:
        raise ProductionError("That location is not on the Location master.")
    row = stock_row(session, location_id, material_class, ref_id, size, ref_text, create=True)
    new_pcs = int(row.pcs) + int(d_pcs)
    new_wt = (_dec(row.weight) + _dec(d_wt)).quantize(D4)
    # Only taking stock out can be refused: stones coming back to a location
    # already below zero (SUNIL JI -250 pcs, 16 Nov) still go in.
    taking = int(d_pcs) < 0 or _dec(d_wt) < 0
    if taking and ((int(d_pcs) < 0 and new_pcs < 0) or (_dec(d_wt) < 0 and new_wt < 0)) \
            and not allow_negative:
        loc = session.get(Location, location_id)
        raise ProductionError(
            f"{loc.name if loc else 'The location'} holds only {row.pcs} pcs / "
            f"{_dec(row.weight)} of {what or ref_text or 'this item'} - cannot "
            f"issue {abs(int(d_pcs))} pcs / {abs(_dec(d_wt))}."
        )
    if taking and ((int(d_pcs) < 0 and new_pcs < 0) or (_dec(d_wt) < 0 and new_wt < 0)):
        _negative_alert(session, location_id, what or ref_text or "", ref_id, material_class,
                        row, d_pcs, d_wt, new_pcs, new_wt, ref_kind, ref_no, job_id)
    row.pcs, row.weight = new_pcs, new_wt
    record_movement(session, location_id, material_class, ref_id, int(d_pcs), _dec(d_wt),
                    size=size, ref_text=ref_text, kind=kind, mv_date=mv_date, job_id=job_id,
                    ref_kind=ref_kind, ref_no=ref_no, remark=remark, value=value,
                    account_id=account_id, fine_wt=fine_wt)
    session.flush()
    return row


NEGATIVE_ALERT = "negative_stock"


def _negative_alert(session: Session, location_id: int, what: str, ref_id: int | None,
                    material_class: str, row: Any, d_pcs: Any, d_wt: Any, new_pcs: int,
                    new_wt: Decimal, ref_kind: str, ref_no: int | None,
                    job_id: int | None) -> None:
    """Stock taken below zero after the warning (1 Dec video: "warning ke baad
    bhi koi le le to wo Sir ke paas reflect ho") - kept for the admin."""
    import json
    from diagold.db.models import AuditLog
    from diagold.services import auth
    loc = session.get(Location, location_id)
    name = what
    if not name and ref_id:
        if material_class == "stone":
            sku = session.get(StoneSku, ref_id)
            name = sku.sku_code if sku else ""
        else:
            from diagold.db.models import Metal
            m = session.get(Metal, ref_id)
            name = m.name if m else ""
    job = session.get(Job, job_id) if job_id else None
    u = auth.session_user()
    session.add(AuditLog(
        kind=NEGATIVE_ALERT,
        ref=f"{(ref_kind or 'stock').replace('_', ' ')} {ref_no or ''}".strip()[:80],
        reason=(f"{loc.name if loc else '?'}: {name or material_class} had {row.pcs} pcs / "
                f"{_dec(row.weight)}, took {abs(int(d_pcs))} pcs / {abs(_dec(d_wt))} -> "
                f"{new_pcs} pcs / {new_wt}")[:200],
        user_id=getattr(u, "id", None),
        user_name=(getattr(u, "full_name", "") or getattr(u, "username", "") or ""),
        before_json=json.dumps({"location": loc.name if loc else "", "item": name,
                                "pcs": int(row.pcs), "weight": str(_dec(row.weight))}),
        after_json=json.dumps({"pcs": new_pcs, "weight": str(new_wt),
                               "job_no": job.job_no if job else None})))


def record_movement(session: Session, location_id: int, material_class: str,
                    ref_id: int | None, pcs: int, weight: Decimal, *, size: str = "",
                    ref_text: str = "", kind: str = "adjust", mv_date: date | None = None,
                    job_id: int | None = None, ref_kind: str = "", ref_no: int | None = None,
                    remark: str = "", value: Decimal | None = None,
                    account_id: int | None = None, fine_wt: Any = None) -> StockMovement:
    """One ledger row. Value = quantity x the stone's price (cost) unless given."""
    group = ""
    if material_class == "stone":
        group = stone_group_label(session, ref_id, ref_text)
    if value is None:
        price, unit = stone_price(session, ref_id) if material_class == "stone" else (ZERO, "Cts")
        value = stone_amount(price, unit, pcs, weight)
    m = StockMovement(mv_date=mv_date or date.today(), location_id=location_id,
                      material_class=material_class, ref_id=ref_id, ref_text=ref_text or "",
                      size=size or "", stone_group=group, kind=kind, pcs=pcs, weight=weight,
                      value=value, job_id=job_id, ref_kind=ref_kind, ref_no=ref_no,
                      remark=remark or "", account_id=account_id, fine_wt=_dec(fine_wt))
    session.add(m)
    return m


def post_opening_stock(session: Session, location_id: int, stone_sku_id: int | None,
                       pcs: int, weight: Any, *, as_of: date, group: str = "",
                       value: Any = None, size: str = "", remark: str = "") -> StockMovement:
    """Opening balance at a location (18 Sept C-03 / R7).

    Value: what was typed wins; left blank, it is quantity x the Stone SKU's
    cost price (per its unit), or 0 for a group-only line. With a Stone SKU
    the balance row is raised too, so the pieces can be issued; a group-only
    opening (pcs / ct / value per Diamond / Polki / Colour Stone, as the
    client will supply it) feeds the ledger only.
    """
    typed = None if value in (None, "") else _dec(value)
    if stone_sku_id:
        sku = session.get(StoneSku, stone_sku_id)
        row_size = size or (sku.size if sku else "")
        stock_row(session, location_id, "stone", stone_sku_id, row_size, create=True)
        adjusted = adjust_stock(session, location_id, "stone", stone_sku_id, pcs, weight,
                                size=row_size, kind="opening", mv_date=as_of,
                                ref_kind="opening", remark=remark)
        if typed is not None:
            # adjust_stock priced the line from the catalogue; the typed value
            # is the client's own figure, so it replaces that.
            m = session.scalars(select(StockMovement)
                                .order_by(StockMovement.id.desc()).limit(1)).first()
            if m is not None:
                m.value = typed
                session.flush()
        return session.scalars(select(StockMovement)
                               .order_by(StockMovement.id.desc()).limit(1)).first()
    m = record_movement(session, location_id, "stone", None, int(pcs), _dec(weight),
                        ref_text=group or "", kind="opening", mv_date=as_of,
                        ref_kind="opening", remark=remark, value=typed)
    m.stone_group = (group or OTHER_GROUP).upper()
    session.flush()
    return m


def suggested_stone_value(session: Session, stone_sku_id: int | None, pcs: int,
                          weight: Any) -> tuple[Decimal, str]:
    """What the catalogue says a quantity of a stone is worth, and how it was
    priced ("2,000.00 / Cts") - shown before the user commits an opening."""
    price, unit = stone_price(session, stone_sku_id)
    return stone_amount(price, unit, int(pcs or 0), _dec(weight)), (
        f"{price:,.2f} per {unit} (cost price)" if price else "no price on this Stone SKU")


# --------------------------------------------------------------------------
# Stone Issue on Job-Card -> Job Bag
# --------------------------------------------------------------------------
def _find_bag_line(session: Session, job: Job, stone_sku_id: int | None,
                   particulars: str, size: str, create: bool = True) -> JobBagLine:
    stmt = select(JobBagLine).where(JobBagLine.job_id == job.id,
                                    JobBagLine.size == (size or ""))
    if stone_sku_id:
        stmt = stmt.where(JobBagLine.stone_sku_id == stone_sku_id)
    else:
        stmt = stmt.where(JobBagLine.stone_sku_id.is_(None),
                          JobBagLine.particulars == (particulars or ""))
    line = session.scalars(stmt).first()
    if line is None and create:
        sku = session.get(StoneSku, stone_sku_id) if stone_sku_id else None
        line = JobBagLine(job_id=job.id, stone_sku_id=stone_sku_id,
                          particulars=(sku.stone if sku else "") or particulars,
                          size=size or "", s_type=sku.stone_type if sku else "",
                          unit="ct")
        session.add(line)
        session.flush()
    return line


def _reject_negative_lines(lines) -> None:
    """A minus sign on pieces or weight is a slip, never a quantity. Name the
    line rather than let it fall through as "nothing entered"."""
    for l in lines:
        if (l.pcs or 0) < 0 or _dec(l.weight) < 0:
            raise ProductionError(
                f"Line {l.sno}: pieces and weight cannot be negative "
                f"({l.pcs or 0} pcs / {_dec(l.weight)})."
            )


def apply_stone_issue(session: Session, issue: StoneIssue) -> None:
    """Post a saved Stone Issue voucher: stock leaves the location, the
    pieces land in the job's bag as Received."""
    head_job = session.get(Job, issue.job_id)
    if head_job is None:
        raise ProductionError("Pick the job the stones are being issued to.")
    _reject_negative_lines(issue.lines)
    from diagold.services import inventory as INV
    allow_negative = INV.negative_mode(session) != "block"
    lines = [l for l in issue.lines if (l.pcs or 0) > 0 or _dec(l.weight) > 0]
    if not lines:
        raise ProductionError("Enter at least one stone line with pieces or weight.")
    for l in lines:
        # "For Multiple": a line may name its own job; blank means the header's.
        job = session.get(Job, l.job_id) if l.job_id else head_job
        if job is None or job.status == "cancelled":
            raise ProductionError(f"Line {l.sno}: that job is cancelled or unknown.")
        sku = session.get(StoneSku, l.stone_sku_id) if l.stone_sku_id else None
        name = (sku.sku_code if sku else l.particulars) or "stone"
        if not sku and not l.particulars:
            raise ProductionError("Each line needs a Stone SKU (or a description).")
        size = l.size or (sku.size if sku else "")
        if not issue.is_opening:
            if not l.location_id:
                raise ProductionError(f"Choose the location {name} is issued from.")
            # Inventory's block / warn / allow (Tools ▸ Option): the legacy
            # warns "Stock Negative ... Do You Want To Continue" and lets the
            # issue through (12 Oct, Vr 14800); "block" refuses it.
            adjust_stock(session, l.location_id, "stone", l.stone_sku_id,
                         -int(l.pcs or 0), -_dec(l.weight), size=size,
                         ref_text="" if sku else l.particulars, what=name,
                         kind="outward", mv_date=issue.vr_date, job_id=job.id,
                         ref_kind="stone_issue", ref_no=issue.vr_no,
                         allow_negative=allow_negative)
        bag = _find_bag_line(session, job, l.stone_sku_id, l.particulars, size)
        if bag.source_location_id is None and l.location_id:
            bag.source_location_id = l.location_id
        if l.s_type and not bag.s_type:
            bag.s_type = l.s_type
        if bag.setting_type_id is None:
            bag.setting_type_id = default_setting_type_id(session, bag)
        session.add(JobBagMovement(
            line_id=bag.id, kind="rcvd", pcs=int(l.pcs or 0), weight=_dec(l.weight),
            mv_date=issue.vr_date, location_id=l.location_id,
            ref_kind="stone_issue", ref_id=issue.id, remark=l.remark or "",
        ))
    session.flush()


def _stone_issue_bag_lines(session: Session, issue: StoneIssue) -> set[int]:
    return {m.line_id for m in session.scalars(select(JobBagMovement).where(
        JobBagMovement.ref_kind == "stone_issue", JobBagMovement.ref_id == issue.id))}


def unapply_stone_issue(session: Session, issue: StoneIssue) -> set[int]:
    """Take a posted Stone Issue on Job-Card back out: its stock movements
    (stones back into their locations) and its Received pieces in the bags.
    Returns the bag lines it touched, for the balance check."""
    touched = _stone_issue_bag_lines(session, issue)
    for m in session.scalars(select(JobBagMovement).where(
            JobBagMovement.ref_kind == "stone_issue", JobBagMovement.ref_id == issue.id)).all():
        session.delete(m)
    # Inventory's own Stone Issue (Outside / Worker) shares the ref kind; the
    # job-card one always carries the job.
    for m in session.scalars(select(StockMovement).where(
            StockMovement.ref_kind == "stone_issue", StockMovement.ref_no == issue.vr_no,
            StockMovement.job_id.is_not(None))).all():
        row = stock_row(session, m.location_id, m.material_class, m.ref_id, m.size, m.ref_text)
        if row is not None:
            row.pcs = int(row.pcs) - int(m.pcs)
            row.weight = (_dec(row.weight) - _dec(m.weight)).quantize(D4)
        session.delete(m)
    session.flush()
    return touched


def _check_bags_not_short(session: Session, line_ids: set[int], what: str) -> None:
    for lid in line_ids:
        line = session.get(JobBagLine, lid)
        if line is None:
            continue
        session.refresh(line)
        bal_pcs, bal_wt = bag_row(line)["bal"]
        if bal_pcs < 0 or bal_wt < -D3:
            job = session.get(Job, line.job_id)
            raise ProductionError(
                f"Job {job.job_no if job else ''}: {line.particulars} {line.size}".strip()
                + f" from this voucher has already gone to a karigar / back to stock - "
                f"the bag would go to {bal_pcs} pcs / {bal_wt}. Undo those first, then "
                f"{what} the voucher.")


def repost_stone_issue(session: Session, issue: StoneIssue) -> None:
    """Edit (6 Nov): a saved Stone Issue on Job-Card changed - the old postings
    come out, the voucher posts again from its lines, and no bag may be left
    holding less than has already moved on from it."""
    touched = unapply_stone_issue(session, issue)
    apply_stone_issue(session, issue)
    _check_bags_not_short(session, touched | _stone_issue_bag_lines(session, issue), "change")


def delete_stone_issue(session: Session, issue: StoneIssue, *, user_id: int | None = None) -> None:
    from diagold.db.models import DeletionLog
    touched = unapply_stone_issue(session, issue)
    _check_bags_not_short(session, touched, "delete")
    image = {"issue": {c.name: getattr(issue, c.name) for c in issue.__table__.columns},
             "lines": [{c.name: getattr(l, c.name) for c in l.__table__.columns}
                       for l in issue.lines]}
    session.add(DeletionLog(user_id=user_id, kind="stone_issue_job",
                            ref=f"Stone Issue on Job-Card Vr {issue.vr_no}",
                            before_json=json.dumps(image, default=str)))
    session.flush()


# --------------------------------------------------------------------------
# Bag ledger
# --------------------------------------------------------------------------
@dataclass
class BagRow:
    line: JobBagLine
    pcs: dict[str, int] = field(default_factory=dict)
    wt: dict[str, Decimal] = field(default_factory=dict)

    def __getitem__(self, key: str) -> tuple[int, Decimal]:
        return self.pcs.get(key, 0), self.wt.get(key, ZERO)


# The Job Card Bag's columns (19 Oct formula; 6 Nov: the stones a karigar
# hands back must show in the bag, not vanish into a net Iss):
#   Bal = Rcvd - Iss + Return - Rtn - Back - Break / Lost in the bag
# Iss    = issued to the karigars;
# Return = handed back by them on a receipt (F3) or Return from Worker - whole,
#          broken or lost; the broken / lost ones then leave as Break / Lost
#          (movement kind "back", key "ret");
# Rtn    = returned to stock; Back = out of the bag to the party (kind "out").
COLUMNS: tuple[str, ...] = ("req", "rcvd", "extra", "pnd", "iss", "ret", "rtn",
                            "break", "lost", "out", "bal")
COLUMN_LABELS: dict[str, str] = {
    "req": "Req", "rcvd": "Rcvd", "extra": "Extra", "pnd": "Pnd", "iss": "Iss",
    "ret": "Return", "rtn": "Rtn", "break": "Break", "lost": "Lost", "out": "Back",
    "bal": "Bal",
}
_MOVE_KINDS = ("rcvd", "iss", "rtn", "break", "lost", "back", "out")


def bag_row(line: JobBagLine) -> BagRow:
    """Derive every ledger column from the movements on one line.

    Bal = Rcvd - Iss + Return - Rtn - Break - Lost - Back (see COLUMNS); the
    net with the karigars stays as iss_net. Extra and Pnd are the two sides of
    Rcvd against Req.
    """
    keys = set(COLUMNS) | set(_MOVE_KINDS)
    pcs = {k: 0 for k in keys}
    wt = {k: ZERO for k in keys}
    for m in line.movements:
        if m.kind in pcs:
            pcs[m.kind] += int(m.pcs or 0)
            wt[m.kind] += _dec(m.weight)
    pcs["req"], wt["req"] = int(line.req_pcs or 0), _dec(line.req_wt)
    pcs["extra"] = max(pcs["rcvd"] - pcs["req"], 0) if pcs["req"] else 0
    wt["extra"] = max(wt["rcvd"] - wt["req"], ZERO) if wt["req"] else ZERO
    pcs["pnd"] = max(pcs["req"] - pcs["rcvd"], 0)
    wt["pnd"] = max(wt["req"] - wt["rcvd"], ZERO)
    pcs["iss_net"] = pcs["iss"] - pcs["back"]
    wt["iss_net"] = wt["iss"] - wt["back"]
    # Return = the stones a karigar handed back WHOLE (legacy Rtn: job 29677
    # 14.890 issued - 0.600 returned - 0.010 broken). Broken / lost on a
    # receipt come back into the bag and leave as Break / Lost the same
    # moment (remark "... by the karigar"), so they are not returns.
    kb_pcs, kb_wt = 0, ZERO
    for m in line.movements:
        if m.kind in ("break", "lost") and (m.remark or "").endswith("by the karigar"):
            kb_pcs += int(m.pcs or 0)
            kb_wt += _dec(m.weight)
    pcs["ret"], wt["ret"] = pcs["back"] - kb_pcs, wt["back"] - kb_wt
    pcs["bal"] = (pcs["rcvd"] - pcs["iss_net"] - pcs["rtn"] - pcs["break"] - pcs["lost"]
                  - pcs["out"])
    wt["bal"] = wt["rcvd"] - wt["iss_net"] - wt["rtn"] - wt["break"] - wt["lost"] - wt["out"]
    for k in wt:
        wt[k] = wt[k].quantize(D3)
    return BagRow(line=line, pcs=pcs, wt=wt)


def bag_ledger(session: Session, job: Job) -> list[BagRow]:
    lines = session.scalars(
        select(JobBagLine).where(JobBagLine.job_id == job.id).order_by(JobBagLine.id)
    ).all()
    return [bag_row(l) for l in lines]


def bag_move(session: Session, line: JobBagLine, kind: str, pcs: int,
             weight: Any = None, *, worker_id: int | None = None,
             location_id: int | None = None, mv_date: date | None = None,
             ref_kind: str = "", ref_id: int | None = None,
             remark: str = "") -> JobBagMovement:
    """Issue to a worker / back from the worker / return to stock / break /
    lost / out of the bag back to the party ("out" - the bag's Back column).

    Weight defaults to the line's average per piece when not given, which is
    how "returning 2 of 6 pieces at 0.680" comes to 0.227 and leaves 0.453.
    """
    if kind not in ("iss", "rtn", "break", "lost", "back", "out"):
        raise ProductionError(f"Unknown bag movement '{kind}'.")
    pcs = int(pcs or 0)
    if pcs <= 0 and _dec(weight) <= 0:
        raise ProductionError("Enter the pieces (or weight) to move.")
    row = bag_row(line)
    bal_pcs, bal_wt = row["bal"]
    if weight in (None, ""):
        if kind == "back":
            # Pieces coming back weigh what those still out with karigars
            # average - the bag's own balance is usually empty by then.
            out_pcs = row["iss"][0] - row["back"][0]
            out_wt = row["iss"][1] - row["back"][1]
            avg = (out_wt / out_pcs) if out_pcs > 0 else ZERO
        else:
            avg = (bal_wt / bal_pcs) if bal_pcs else ZERO
        weight = (avg * pcs).quantize(D4)
    weight = _dec(weight)
    name = f"{line.particulars} {line.size}".strip()
    if kind in ("iss", "rtn", "break", "lost", "out"):
        if pcs > bal_pcs or weight > bal_wt + D3:
            raise ProductionError(
                f"Job bag holds {bal_pcs} pcs / {bal_wt} of {name} - cannot "
                f"{ {'rtn': 'return', 'out': 'send back'}.get(kind, kind)} {pcs} pcs / "
                f"{weight}."
            )
    if kind == "back":
        out_pcs = row["iss"][0] - row["back"][0]
        out_wt = row["iss"][1] - row["back"][1]
        if worker_id:
            w_pcs, w_wt = out_with_worker(line, worker_id)
            out_pcs, out_wt = min(out_pcs, w_pcs), min(out_wt, w_wt)
        if weight > out_wt + D3:
            who = session.get(Account, worker_id) if worker_id else None
            raise ProductionError(
                f"Only {out_wt} of {name} is out with {who.name if who else 'a worker'}.")
        if pcs > out_pcs:
            who = session.get(Account, worker_id) if worker_id else None
            raise ProductionError(
                f"Only {out_pcs} pcs of {name} are out with "
                f"{who.name if who else 'a worker'}."
            )
    if kind == "iss" and not worker_id:
        raise ProductionError("Say which worker the stones are issued to.")
    # Stones going to or coming back from a karigar belong to the step they
    # hold for this job, so setting labour can count them (28 Sept T-05).
    voucher = None
    if kind in ("iss", "back") and worker_id and not ref_kind:
        voucher = _open_issue_for_worker(session, line.job_id, worker_id)
        if voucher is None and kind == "back":
            voucher = _last_issue_for_worker(session, line.job_id, worker_id)
        if voucher is not None:
            ref_kind, ref_id = VOUCHER_REF, voucher.id
    sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
    if kind == "rtn":
        location_id = location_id or line.source_location_id
        if not location_id:
            raise ProductionError("Choose the stock location the stones go back to.")
        adjust_stock(session, location_id, "stone", line.stone_sku_id, pcs, weight,
                     size=line.size, ref_text="" if sku else line.particulars, what=name,
                     kind="return", mv_date=mv_date, job_id=line.job_id,
                     ref_kind=ref_kind or "bag", ref_no=ref_id, remark=remark)
    if kind == "break":
        # Broken stones leave the bag but credit no saleable stock. Where they
        # go and how they are valued is open (18 Sept Q5); the ledger still
        # records them against the source location so the day book shows them.
        loc = location_id or line.source_location_id
        if loc:
            record_movement(session, loc, "stone", line.stone_sku_id, -pcs, -weight,
                            size=line.size, ref_text="" if sku else line.particulars,
                            kind="breakage", mv_date=mv_date, job_id=line.job_id,
                            ref_kind=ref_kind or "bag", ref_no=ref_id, remark=remark)
    m = JobBagMovement(line_id=line.id, kind=kind, pcs=pcs, weight=weight,
                       mv_date=mv_date or date.today(), worker_id=worker_id,
                       location_id=location_id, ref_kind=ref_kind, ref_id=ref_id,
                       remark=remark or "")
    session.add(m)
    session.flush()
    session.refresh(line)
    if voucher is not None:
        # Stones back after the step was received: the labour on that
        # receive is re-counted, so it always matches what was set.
        receive = session.scalar(select(JobVoucher).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id == voucher.id))
        if receive is not None:
            refresh_setting_labour(session, receive)
    return m


def _out_with_worker(line: JobBagLine, worker_id: int) -> int:
    """Pieces of this bag line still with one karigar: issued less back."""
    return out_with_worker(line, worker_id)[0]


def out_with_worker(line: JobBagLine, worker_id: int) -> tuple[int, Decimal]:
    """Pieces and weight of this bag line still with one karigar."""
    pcs, wt = 0, ZERO
    for m in line.movements:
        if m.worker_id != worker_id:
            continue
        if m.kind == "iss":
            pcs += int(m.pcs or 0)
            wt += _dec(m.weight)
        elif m.kind == "back":
            pcs -= int(m.pcs or 0)
            wt -= _dec(m.weight)
    return pcs, wt.quantize(D3)


# --------------------------------------------------------------------------
# Setting labour (28 Sept R8 / T-05)
# --------------------------------------------------------------------------
# Bag movements that went to (or came back from) a karigar carry the issue
# voucher of the step they were for.
VOUCHER_REF = "job_voucher"


def _open_issue_for_worker(session: Session, job_id: int,
                           worker_id: int) -> JobVoucher | None:
    job = session.get(Job, job_id)
    return next((v for v in session.scalars(
        select(JobVoucher).where(JobVoucher.job_id == job_id,
                                 JobVoucher.worker_id == worker_id,
                                 JobVoucher.kind == "issue")
        .order_by(JobVoucher.id.desc()))
        if issue_left(session, job, v) > 0), None)


def _last_issue_for_worker(session: Session, job_id: int,
                           worker_id: int) -> JobVoucher | None:
    return session.scalars(
        select(JobVoucher).where(JobVoucher.job_id == job_id,
                                 JobVoucher.worker_id == worker_id,
                                 JobVoucher.kind == "issue")
        .order_by(JobVoucher.id.desc())
    ).first()


def _claim_bag_movements(session: Session, issue: JobVoucher | None) -> None:
    """Stones handed to this karigar on this job before the step voucher was
    posted belong to that step."""
    if issue is None:
        return
    rows = session.scalars(
        select(JobBagMovement).join(JobBagLine)
        .where(JobBagLine.job_id == issue.job_id,
               JobBagMovement.worker_id == issue.worker_id,
               JobBagMovement.kind.in_(("iss", "back")),
               JobBagMovement.ref_kind == "")
    ).all()
    for m in rows:
        m.ref_kind, m.ref_id = VOUCHER_REF, issue.id
    session.flush()


def setting_rate(session: Session, setting_type_id: int | None,
                 on_date: date) -> tuple[Decimal, str]:
    """Per-piece setting rate for a setting type on a date, and where it came
    from. A dated row on the Setting Labour Chart for that setting type wins;
    otherwise the Setting Type master's price (live: Polki 30, Diam 3). Never
    a literal - a type with no rate pays 0 and says so."""
    if not setting_type_id:
        return ZERO, "no setting type"
    row = session.scalars(
        select(SettingLabourRate)
        .where(SettingLabourRate.setting_type_id == setting_type_id,
               SettingLabourRate.sku_id.is_(None),
               SettingLabourRate.is_active == True,
               SettingLabourRate.effective_from <= on_date)
        .order_by(SettingLabourRate.effective_from.desc(), SettingLabourRate.id.desc())
    ).first()
    if row is not None:
        return _dec(row.rate_per_piece), f"Setting Labour Chart from {row.effective_from}"
    st = session.get(SettingType, setting_type_id)
    if st is None:
        return ZERO, "setting type not found"
    return _dec(st.price), "Setting Type master"


@dataclass
class SettingLabourLine:
    line: JobBagLine
    setting_type: str
    issued: int
    back: int
    set_pcs: int
    rate: Decimal
    rate_source: str
    amount: Decimal


# A bag line with no Setting Type takes one from its stone group (6 Nov: the
# final-setting receipt showed labour 0.00 on every stone): Polki -> "Polki",
# Diamond -> "Diam...", anything else -> "CS". The Setting Type master holds the
# rate (Diamond 3, Polki 30 a piece - 3 Sept Q7); Job Card Bag ▸ Setting Type
# still changes it per line.
_GROUP_SETTING = {"POLKI": "polki", "DIAMOND": "diam", "COLOR STONE": "cs"}


def default_setting_type_id(session: Session, line: JobBagLine) -> int | None:
    from diagold.services import sales
    sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
    block = sales.stone_block({"s_type": line.s_type or "",
                               "label": (sku.stone if sku and sku.stone else
                                         (sku.sku_code if sku else line.particulars)) or ""})
    want = _GROUP_SETTING.get(block)
    if not want:
        return None
    for st in session.scalars(select(SettingType).where(SettingType.is_active == True)
                              .order_by(SettingType.id)):
        if (st.name or "").strip().lower().startswith(want):
            return st.id
    return None


def setting_labour_lines(session: Session, issue: JobVoucher,
                         on_date: date | None = None) -> list[SettingLabourLine]:
    """Per stone line: pieces set on this step and the labour for them.

    pieces set = issued to the karigar - back from the karigar
    labour     = pieces set x setting rate of the line's setting type

    Everything that comes back - returned whole or broken - is unpaid. On job
    28853 this reproduces the Rs 2,400 on the final-setting row exactly
    (POLKI 16-18: 43 out, 5 back of which 1 broken -> 38 x 30). That broken
    pieces are unpaid was read from the arithmetic, not said (28 Sept Q4).
    """
    on_date = on_date or date.today()
    moves = session.scalars(
        select(JobBagMovement).where(JobBagMovement.ref_kind == VOUCHER_REF,
                                     JobBagMovement.ref_id == issue.id)
        .order_by(JobBagMovement.id)
    ).all()
    per_line: dict[int, list[int]] = {}
    for m in moves:
        tally = per_line.setdefault(m.line_id, [0, 0])
        if m.kind == "iss":
            tally[0] += int(m.pcs or 0)
        elif m.kind == "back":
            tally[1] += int(m.pcs or 0)
    out: list[SettingLabourLine] = []
    for line_id, (issued, back) in per_line.items():
        line = session.get(JobBagLine, line_id)
        if line is None or issued <= 0:
            continue
        st_id = line.setting_type_id or default_setting_type_id(session, line)
        st = session.get(SettingType, st_id) if st_id else None
        rate, source = setting_rate(session, st_id, on_date)
        set_pcs = max(issued - back, 0)
        out.append(SettingLabourLine(
            line=line, setting_type=st.name if st else "", issued=issued, back=back,
            set_pcs=set_pcs, rate=rate, rate_source=source,
            amount=(Decimal(set_pcs) * rate).quantize(Decimal("0.01")),
        ))
    return out


def set_bag_setting_type(session: Session, line: JobBagLine,
                         setting_type_id: int | None) -> None:
    """Correct how a bag line is set. Receives that already counted this line
    are re-counted - at the rate of their own date, so only the type changes."""
    line.setting_type_id = setting_type_id
    session.flush()
    issue_ids = {m.ref_id for m in line.movements if m.ref_kind == VOUCHER_REF and m.ref_id}
    for receive in session.scalars(select(JobVoucher).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id.in_(issue_ids))):
        refresh_setting_labour(session, receive)


def setting_labour_statement(session: Session, date_from: date, date_to: date,
                             worker_id: int | None = None) -> list[dict[str, Any]]:
    """Month-end karigar settlement (28 Sept R8 / T-05, 3 Sept R8): every
    receive in the period that earned setting labour, line by line - pieces
    set by setting type, the rate applied on the receive date, the amount.
    Grouped by karigar, the subtotals are what each is owed."""
    q = (select(JobVoucher).where(JobVoucher.kind == "receive", JobVoucher.labour > 0,
                                  JobVoucher.vr_date >= date_from,
                                  JobVoucher.vr_date <= date_to)
         .order_by(JobVoucher.vr_date, JobVoucher.vr_no))
    if worker_id:
        q = q.where(JobVoucher.worker_id == worker_id)
    rows = []
    for rcv in session.scalars(q):
        issue = session.get(JobVoucher, rcv.issue_id) if rcv.issue_id else None
        if issue is None:
            continue
        job = session.get(Job, rcv.job_id)
        worker = session.get(Account, rcv.worker_id)
        for l in setting_labour_lines(session, issue, rcv.vr_date):
            rows.append({
                "worker": worker.name if worker else "?", "month": rcv.vr_date.strftime("%Y-%m"),
                "date": rcv.vr_date, "vrno": rcv.vr_no, "job_no": job.job_no if job else "",
                "_job_id": job.id if job else None,
                "stone": f"{l.line.particulars} {l.line.size}".strip(),
                "setting_type": l.setting_type or "—", "issued": l.issued, "back": l.back,
                "set_pcs": l.set_pcs, "rate": l.rate, "amount": l.amount,
            })
    return rows


def refresh_setting_labour(session: Session, receive: JobVoucher) -> Decimal:
    """Store the setting labour on a receive, at the rate in force on its date."""
    issue = session.get(JobVoucher, receive.issue_id) if receive.issue_id else None
    if issue is None:
        return ZERO
    total = sum((l.amount for l in setting_labour_lines(session, issue, receive.vr_date)),
                ZERO)
    receive.labour = total
    session.flush()
    return total


def link_receipt_breaks(session: Session) -> int:
    """Once (17 Nov): stones broken / lost on a receipt were saved without the
    receipt, the karigar or his step, so the receipt could not be deleted and
    the Worker Stone Ledger did not show them. Each takes them from the
    "back" posted just before it."""
    from diagold.services import settings
    key = "backfill.receipt_breaks"
    if settings.get_setting(session, key, "") == "1":
        return 0
    n = 0
    for m in session.scalars(select(JobBagMovement).where(
            JobBagMovement.kind.in_(("break", "lost")), JobBagMovement.voucher_id.is_(None),
            JobBagMovement.remark.like("% by the karigar"))):
        back = session.scalar(select(JobBagMovement).where(
            JobBagMovement.line_id == m.line_id, JobBagMovement.kind == "back",
            JobBagMovement.id < m.id).order_by(JobBagMovement.id.desc()))
        if back is None or back.voucher_id is None:
            continue
        m.voucher_id, m.worker_id = back.voucher_id, m.worker_id or back.worker_id
        m.ref_kind, m.ref_id = m.ref_kind or back.ref_kind, m.ref_id or back.ref_id
        n += 1
    settings.set_setting(session, key, "1")
    session.flush()
    return n


def backfill_setting_types(session: Session) -> int:
    """Bag lines saved before the Setting Type came from the stone get it now,
    and receipts that stored labour 0 for want of one are worked again (6 Nov).
    Safe on every start-up: only lines with no type and receipts at 0 change."""
    changed = 0
    for line in session.scalars(select(JobBagLine).where(JobBagLine.setting_type_id.is_(None))):
        st = default_setting_type_id(session, line)
        if st:
            line.setting_type_id = st
            changed += 1
    if not changed:
        return 0
    session.flush()
    for rcv in session.scalars(select(JobVoucher).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id.is_not(None))):
        if not _dec(rcv.labour):
            refresh_setting_labour(session, rcv)
    return changed


# --------------------------------------------------------------------------
# Show Pending (28 Sept R3 / UX3)
# --------------------------------------------------------------------------
# Every voucher lists only the jobs pending for it; if nothing is pending,
# nothing shows.
ACTIVE_STATUSES = ("mapped", "in_progress")


def current_step(session: Session, job: Job) -> tuple[JobStep | None, JobVoucher | None]:
    """The step a job is at: the first route step not yet received back, and
    the issue that has it out (None when it is waiting to be issued)."""
    for step in job.steps:
        _issued, _out, open_ = step_shares(session, job, step)
        if open_:
            return step, open_[0]
        if step_available(session, job, step) > 0:   # not started, or a part left
            return step, None
    return None, None


def last_weights(session: Session, job: Job) -> tuple[Decimal | None, Decimal | None]:
    """Gross and net as last weighed - what goes out on the next issue."""
    v = session.scalars(
        select(JobVoucher).where(JobVoucher.job_id == job.id, JobVoucher.net_wt.is_not(None))
        .order_by(JobVoucher.vr_date.desc(), JobVoucher.vr_time.desc(), JobVoucher.id.desc())
    ).first()
    if v is None:
        if job.repair_item_id:
            # A repair job's first issue goes out at the piece as it came in
            # (17 Nov T-06: 48.019 / 39.787).
            from diagold.db.models import StockItem
            item = session.get(StockItem, job.repair_item_id)
            if item is not None:
                return _dec(item.gross_wt), _dec(item.net_wt)
        return None, None
    if v.kind == "receive":
        issue = session.get(JobVoucher, v.issue_id) if v.issue_id else None
        if issue is not None and issue.share is not None:
            # A split step: the piece is whole again only with every share back.
            backs = session.scalars(select(JobVoucher).where(
                JobVoucher.step_id == v.step_id, JobVoucher.kind == "receive",
                JobVoucher.net_wt.is_not(None))).all()
            return (sum((_dec(b.gross_wt) for b in backs), ZERO),
                    sum((_dec(b.net_wt) for b in backs), ZERO))
    return (_dec(v.gross_wt) if v.gross_wt is not None else None), _dec(v.net_wt)


def why_not_pending(session: Session, job: Job, kind: str,
                    process_id: int | None = None) -> str:
    """Why a job typed into an issue / receive is not pending there (5 Nov T-07:
    "if it's in the handmade process it will take it; if not, it won't")."""
    if job.status == "cancelled":
        return f"Job {job.job_no} is cancelled."
    if job.status == "pending":
        return f"Job {job.job_no} is not mapped yet - give it a route in Job Mapping."
    if job.status == "complete":
        return f"Job {job.job_no} is finished - it is pending for MFG Transfer."
    if job.status == "transferred":
        return f"Job {job.job_no} is already in ready stock."
    step, out = current_step(session, job)
    proc = session.get(ManufacturingProcess, step.process_id) if step else None
    where = proc.name if proc else "?"
    if out is not None:
        who = session.get(Account, out.worker_id)
        state = f"out at {where} with {who.name if who else 'a karigar'}"
    else:
        state = f"waiting to be issued to {where}"
    if process_id and step is not None and step.process_id != process_id:
        return f"Job {job.job_no} is {state}, not at this process."
    if kind == "issue" and out is not None:
        return f"Job {job.job_no} is {state} - receive it back first."
    if kind == "receive" and out is None:
        return f"Job {job.job_no} is {state} - nothing is out to receive."
    return f"Job {job.job_no} is {state}."


def pending_steps(session: Session, kind: str, process_id: int | None = None,
                  worker_id: int | None = None) -> list[dict[str, Any]]:
    """Jobs pending for an issue (next step not yet issued) or a receive (out
    with a karigar, not back), optionally for one process / one karigar."""
    rows = []
    jobs = session.scalars(select(Job).where(Job.status.in_(ACTIVE_STATUSES))
                           .order_by(Job.job_no)).all()
    for job, step, issue, part in _pending_pairs(session, jobs, kind, process_id):
        if kind == "receive" and worker_id and issue.worker_id != worker_id:
            continue
        proc = session.get(ManufacturingProcess, step.process_id)
        worker = session.get(Account, issue.worker_id) if issue else None
        gross, net = available_weights(session, job, step)
        if kind == "receive":
            # Back at what went out until the karigar's weight is typed (17 Nov
            # T-03: COLOUR at FACTORY 30.530 -> 30.530); the issued pair stays
            # in view beside it. A part already back is off the issue's weight.
            gross, net = issued_weights(issue)
            for r in receipts_of(session, issue):
                gross = gross - _dec(r.gross_wt) if gross is not None else None
                net = net - _dec(r.net_wt) if net is not None else None
        client = session.get(Account, job.account_id) if job.account_id else None
        order = session.get(Order, job.order_id) if job.order_id else None
        rows.append({
            "_job_id": job.id, "_step_id": step.id, "job_no": job.job_no,
            "merge_group": job.merge_group,
            "sku": job.product_sku.sku_code if job.product_sku else "",
            "client": client.name if client else "stock",
            "process": proc.name if proc else "", "process_id": step.process_id,
            "weight_bearing": bool(step.weight_bearing),
            "worker": worker.name if worker else "", "worker_id": issue.worker_id if issue else None,
            "issued_on": issue.vr_date if issue else None, "vr_no": issue.vr_no if issue else None,
            "gross": gross, "net": net, "due": step.due_date,
            # The pieces this row can move: all of a plain job, the part left.
            "pcs": part.normalize() if part != part.to_integral_value() else int(part),
            "_avail": part,
            # Receive: what went out; issue: what came back last - kept in view
            # beside the weights typed (17 Nov T-03).
            "iss_gross": gross, "iss_net": net,
            # the rest of the legacy voucher grid
            "c_ref": job.c_ref, "colour": job.colour,
            "metal": (session.get(Metal, job.metal_id).name if job.metal_id else ""),
            "order_no": order.order_no if order else "",
            "order_date": order.order_date if order else None, "ref_no": order.ref if order else "",
            "allow": default_allow_loss_pct(session, step, issue,
                                            worker_id if kind == "issue" else None),
            "manual_price": _l_price(session, worker_id if kind == "issue" else
                                     (issue.worker_id if issue else None), step.process_id),
            "size": _order_line_size(session, job),
            "mt_price": metal_price(session, job.metal_id) or None,
            "price_on": issue.price_on if issue and issue.price_on else "NetWt",
            "extra": _dec(issue.extra) or None if issue else None,
            "finding": _dec(issue.finding) or None if issue else None,
            "mould": _dec(issue.mould) or None if issue else None,
        })
        row = rows[-1]
        row["mt_amt"] = ((row["mt_price"] * row["net"]).quantize(D2)
                         if row["mt_price"] and row["net"] else None)
    return rows


def _pending_pairs(session: Session, jobs, kind: str, process_id: int | None):
    """(job, step, open issue or None, pieces) for every step a job can move
    on - several per job when its parts are at different steps (19 Nov)."""
    for job in jobs:
        for step in job.steps:
            if process_id and step.process_id != process_id:
                continue
            if kind == "issue":
                avail = step_available(session, job, step)
                if avail > 0:
                    yield job, step, None, avail
            else:
                _i, _o, open_ = step_shares(session, job, step)
                for v in open_:
                    yield job, step, v, issue_left(session, job, v)


def _order_line_size(session: Session, job: Job) -> str:
    if not job.order_id:
        return ""
    line = session.scalar(select(OrderLine).where(OrderLine.order_id == job.order_id,
                                                  OrderLine.sno == job.line_sno))
    return line.size if line else ""


def metal_price(session: Session, metal_id: int | None, on_date: date | None = None) -> Decimal:
    """Mt Price on an issue / receive line: the metal's rate per gram for the
    day - the day's fine (24K) rate x the metal's purity, the way the MFG
    transfer prices metal (8,680.67 = 14,713 x 0.590)."""
    if not metal_id:
        return ZERO
    from diagold.services import mfg_pricing, rates
    metal = session.get(Metal, metal_id)
    info = rates.rate_for(session, metal_id, on_date or date.today())
    if not info.found:
        return ZERO
    return (_dec(info.rate) * mfg_pricing.title_of(metal) / 1000).quantize(D2)


def worker_metal_balance(session: Session, worker_id: int,
                         on_date: date | None = None) -> tuple[Decimal, Decimal]:
    """Mt Bal on the voucher: the karigar's closing metal balance (weight,
    fine) from the Worker Metal Ledger."""
    on_date = on_date or date.today()
    # From the start of records: the running balance is carried row to row,
    # so a karigar with nothing on the day still shows what he holds.
    rows = worker_metal_ledger(session, date(2000, 1, 1), on_date, worker_id=worker_id)
    if not rows:
        return ZERO, ZERO
    return _dec(rows[-1]["bal_wt"]), _dec(rows[-1]["bal_fine"])


def post_multi_voucher(session: Session, kind: str, worker_id: int | None,
                       lines: list[dict[str, Any]], *, vr_date: date | None = None,
                       vr_time: str = "", allow_loss_pct: Any = None,
                       user_id: int | None = None, vr_no: int | None = None) -> int:
    """One issue or receive voucher carrying several jobs, as the legacy
    "Issue To <Process>" does (Buddha Polish Vr 2333 received four jobs).
    Every line gets the same voucher number. A receive goes back from
    whoever has each job out. Returns the voucher number.

    A line may also carry ``allow`` (its own Allow Loss %), ``rej_pcs`` /
    ``rej_wt`` / ``stone_wt``, ``stones`` ({bag line id: pcs} - F3: out with
    an issue, back on a receipt) and ``metal`` ([{location_id, metal_id,
    weight, pcs}] - F5: out with an issue, back on a receipt)."""
    if not lines:
        raise ProductionError("Tick at least one job.")
    vr_no = vr_no or next_number(session, JobVoucher.vr_no)
    for ln in lines:
        _post_line_full(session, kind, worker_id, ln, vr_no, vr_date=vr_date,
                        vr_time=vr_time, allow_loss_pct=allow_loss_pct, user_id=user_id,
                        remark=ln.get("remark") or "")
    return vr_no


MERGE_SETTING = "pp.ask_merge_jobs"
RECEIVE_OPTIONAL_SETTING = "pp.receive_weight_optional"


def receive_weight_optional(session: Session, step: JobStep) -> bool:
    """A process whose receipt needs no weight (Tools ▸ Option, default
    CASTING - 19 Oct meeting)."""
    from diagold.services import settings
    names = {n.strip().lower() for n in
             (settings.opt(RECEIVE_OPTIONAL_SETTING, session) or "").split(",") if n.strip()}
    proc = session.get(ManufacturingProcess, step.process_id)
    return bool(proc and proc.name.strip().lower() in names)


def _issued_unweighed(session: Session, receive: JobVoucher) -> bool:
    issue = session.get(JobVoucher, receive.issue_id) if receive.issue_id else None
    return issue is not None and not _dec(issue.net_wt)


def merge_jobs(session: Session, job_ids: list[int], vr_no: int) -> str:
    """Merge the jobs of one issue voucher (12 Oct video, question 115): they
    share the group "M<vr no>" and are picked together from then on. A job
    already in a group brings that group's other jobs along."""
    jobs = [session.get(Job, j) for j in dict.fromkeys(job_ids)]
    jobs = [j for j in jobs if j is not None]
    if len(jobs) < 2:
        raise ProductionError("Merging needs two or more jobs.")
    old = {j.merge_group for j in jobs if j.merge_group}
    if old:
        jobs += [j for j in session.scalars(select(Job).where(Job.merge_group.in_(old)))
                 if j not in jobs]
    group = f"M{vr_no}"
    for j in jobs:
        j.merge_group = group
    session.flush()
    return group


def unmerge_job(session: Session, job_id: int) -> None:
    """Take one job out of its merge group; a group left with one job ends."""
    job = session.get(Job, job_id)
    if job is None or not job.merge_group:
        return
    group, job.merge_group = job.merge_group, ""
    session.flush()
    rest = list(session.scalars(select(Job).where(Job.merge_group == group,
                                                  Job.id != job.id)))
    if len(rest) == 1:
        rest[0].merge_group = ""
    session.flush()


def merged_with(session: Session, job: Job) -> list[int]:
    """Job numbers merged with this one (not itself)."""
    if not job.merge_group:
        return []
    return list(session.scalars(select(Job.job_no).where(
        Job.merge_group == job.merge_group, Job.id != job.id).order_by(Job.job_no)))


def _post_line_full(session: Session, kind: str, worker_id: int | None, ln: dict[str, Any],
                    vr_no: int, *, vr_date: date | None, vr_time: str, allow_loss_pct: Any,
                    user_id: int | None, remark: str = "") -> JobVoucher:
    """One line of a multi-job voucher, with its F3 stones and F5 metal."""
    job = session.get(Job, ln["job_id"])
    step = session.get(JobStep, ln["step_id"])
    who = worker_id
    if kind == "receive":
        _iss, _left, open_ = step_shares(session, job, step)
        out = next((v for v in open_ if worker_id and v.worker_id == worker_id), None) \
            or (open_[0] if open_ else None)
        if out is None:
            raise ProductionError(f"Job {job.job_no}: nothing is out on this step - "
                                  "issue it before receiving it back.")
        if worker_id and out.worker_id and out.worker_id != worker_id:
            other = session.get(Account, out.worker_id)
            proc = session.get(ManufacturingProcess, step.process_id)
            raise ProductionError(
                f"Job {job.job_no} {proc.name if proc else ''} was issued to "
                f"{other.name if other else 'another karigar'} (Vr {out.vr_no}) - receive it "
                "from that karigar, or change the karigar on the issue first (17 Nov).")
        who = out.worker_id
    stones = {k: stone_spec(v) for k, v in (ln.get("stones") or {}).items()}
    lines = {l.id: l for l in session.scalars(select(JobBagLine).where(
        JobBagLine.id.in_(list(stones.keys()))))}
    moved: list[JobBagMovement] = []
    try:
        if kind == "receive":
            # F3 on a receipt (12 Oct video, Vr 6138): per stone the pieces /
            # carats handed back whole, broken and lost. Broken and lost
            # stones come off the piece too: back into the bag, then out as
            # breakage / loss, so the bag balance shows only whole returns.
            for line_id, sp in stones.items():
                for part, then in (("", None), ("break_", "break"), ("lost_", "lost")):
                    p_, w_ = sp[part + "pcs"], sp[part + "wt"]
                    if not p_ and not w_:
                        continue
                    back = bag_move(session, lines[line_id], "back", p_,
                                    w_ if w_ else None, worker_id=who, mv_date=vr_date)
                    moved.append(back)
                    if then:
                        # With the karigar and his step named, and on this
                        # voucher: the Worker Stone Ledger shows it, and
                        # deleting the receipt takes it out too (17 Nov).
                        moved.append(bag_move(
                            session, lines[line_id], then, p_, back.weight, worker_id=who,
                            mv_date=vr_date, ref_kind=back.ref_kind, ref_id=back.ref_id,
                            remark=f"{then} by the karigar"))
            if ln.get("net") in (None, "") and ln.get("gross") not in (None, ""):
                # N-Wt = G-Wt less every stone now in the piece at 0.2 g / ct:
                # 58.100 - 51.580 ct x 0.2 = 47.784 (12 Oct, final setting).
                ln = {**ln, "net": (_dec(ln["gross"]) - piece_stone_ct(session, job)
                                    * CT_TO_GRAM).quantize(D3)}
        extra = {k: ln.get(k) for k in ("scrap", "dust", "rej_pcs", "rej_wt", "stone_wt",
                                        "extra", "finding", "mould", "mt_price", "mt_amt",
                                        "manual_price", "manual_amt", "rej_type", "price_on",
                                        "ref_no", "share", "del_date", "wip_value")
                 if ln.get(k) not in (None, "")}
        if ln.get("metal"):
            # F5 metal is the line's extra metal; the column shows its total.
            # On a receipt it is the metal the karigar hands back (24 Nov).
            extra["extra"] = sum((_dec(m["weight"]) for m in ln["metal"]), ZERO)
        if kind == "issue" and stones and ln.get("gross") not in (None, "") \
                and _dec(ln.get("net")) == _dec(ln["gross"]):
            from diagold.services import settings
            if settings.opt_on("pp.issue_net_less_stones", session):
                # Option (17 Nov Q150): stones going out with the step come off
                # the net - job 25002 final setting 12.000 with 3.300 ct -> 11.340.
                ct = sum((_dec(sp["wt"]) for sp in stones.values()), ZERO)
                ln = {**ln, "net": max(_dec(ln["gross"]) - ct * CT_TO_GRAM, ZERO).quantize(D3)}
        allow = ln.get("allow")
        v = post_voucher(session, job, step, kind, who, vr_date=vr_date, vr_time=vr_time,
                         pcs=ln.get("pcs") or job.pcs, gross_wt=ln.get("gross"),
                         net_wt=ln.get("net"), vr_no=vr_no, user_id=user_id, remark=remark,
                         allow_loss_pct=allow if allow not in (None, "") else
                         (allow_loss_pct if kind == "issue" else None), **extra)
        if kind == "issue":
            for line_id, sp in stones.items():
                moved.append(bag_move(session, lines[line_id], "iss", sp["pcs"],
                                      sp["wt"] if sp["wt"] else None, worker_id=who,
                                      mv_date=vr_date))
            if moved and not _dec(v.stone_wt):
                # Issue St Wt: the carats sent with the step (53.520, Vr 6115).
                v.stone_wt = sum((_dec(m.weight) for m in moved), ZERO).quantize(D3)
            from diagold.services import inventory as INV
            for m in ln.get("metal") or []:
                INV.metal_to_job_step(session, v, m["location_id"], m["metal_id"],
                                      m["weight"], m.get("pcs") or 0)
        else:
            from diagold.services import inventory as INV
            for m in ln.get("metal") or []:
                INV.metal_from_job_step(session, v, m["location_id"], m["metal_id"],
                                        m["weight"], m.get("pcs") or 0)
    except ProductionError as exc:
        raise ProductionError(f"Job {job.job_no}: {exc}") from exc
    for m in moved:
        m.voucher_id = v.id
    session.flush()
    if kind == "receive":
        refresh_order_remark(session, job)
    return v


# Carats to grams on a piece's weight (1 ct = 0.2 g).
CT_TO_GRAM = Decimal("0.2")


def net_for_gross(session: Session, job: Job, gross: Any, kind: str = "receive",
                  stones: dict | None = None) -> Decimal | None:
    """Net weight for a gross typed on a voucher (5 Nov T-02, the client's
    rule): Net = Gross - stones in the piece / 5 (1 ct = 0.2 g), 3 decimals.
    On a receipt the F3 stones handed back now (returned, broken, lost) are
    no longer in the piece. Every stone counts, whatever its Add In NetWt -
    to confirm (C-02). None when no gross is typed."""
    g = _dec(gross)
    if g <= 0:
        return None
    ct = piece_stone_ct(session, job)
    if kind == "receive" and stones:
        for sp in stones.values():
            sp = stone_spec(sp)
            ct -= sp["wt"] + sp["break_wt"] + sp["lost_wt"]
    return max(g - max(ct, ZERO) * CT_TO_GRAM, ZERO).quantize(D3)


def stone_spec(value: Any) -> dict[str, Any]:
    """An F3 entry: whole pieces (the old shape), (pcs, weight), or a dict
    with pcs / wt / break_pcs / break_wt / lost_pcs / lost_wt."""
    out = {"pcs": 0, "wt": ZERO, "break_pcs": 0, "break_wt": ZERO, "lost_pcs": 0,
           "lost_wt": ZERO}
    if isinstance(value, dict):
        for k in out:
            if value.get(k) not in (None, ""):
                out[k] = int(value[k]) if k.endswith("pcs") else _dec(value[k])
        if value.get("weight") not in (None, "") and not out["wt"]:
            out["wt"] = _dec(value["weight"])
    elif isinstance(value, (tuple, list)):
        out["pcs"] = int(value[0] or 0)
        out["wt"] = _dec(value[1]) if len(value) > 1 else ZERO
    else:
        out["pcs"] = int(value or 0)
    return out


def piece_stone_ct(session: Session, job: Job) -> Decimal:
    """Carats now set in the piece: every bag line issued to karigars less
    what came back, plus the old stones of a repair job."""
    total = ZERO
    for row in bag_ledger(session, job):
        total += row["iss"][1] - row["back"][1]
    from diagold.services import repair
    for st in repair.old_stones(session, job):
        total += _dec(st.get("weight"))
    return total


def _num(v: Decimal) -> str:
    """12.02, 0.5, 25 - the way the legacy order remark writes weights."""
    t = f"{_dec(v).quantize(Decimal('0.01'))}"
    return t.rstrip("0").rstrip(".") if "." in t else t


def stones_used_text(session: Session, job: Job) -> str:
    """"daank/167/12.02, DIA./412/5.55, ..." - the stones in the piece by
    stone name, as the legacy writes them into the Order Remark."""
    acc: dict[str, list] = {}
    for row in bag_ledger(session, job):
        pcs = row["iss"][0] - row["back"][0]
        wt = row["iss"][1] - row["back"][1]
        if pcs <= 0 and wt <= 0:
            continue
        sku = session.get(StoneSku, row.line.stone_sku_id) if row.line.stone_sku_id else None
        name = ((sku.stone if sku else "") or row.line.particulars or "").strip()
        a = acc.setdefault(name, [0, ZERO])
        a[0] += pcs
        a[1] += wt
    return ", ".join(f"{n}/{p}/{_num(w)}" for n, (p, w) in
                     sorted(acc.items(), key=lambda kv: kv[0].lower())) + ("," if acc else "")


REMARK_SETTING = "pp.remark_stones_used"


def refresh_order_remark(session: Session, job: Job) -> None:
    """After a receipt the legacy rewrites the Order Remark with the stones
    used (12 Oct video). Only for a one-job order - on a several-line order
    the remark is the user's own. A switch in Tools ▸ Option."""
    from diagold.services import settings
    if settings.opt(REMARK_SETTING, session) != "1" or not job.order_id:
        return
    order = session.get(Order, job.order_id)
    if order is None or order.is_repair:
        return
    n = session.scalar(select(func.count(Job.id)).where(Job.order_id == order.id,
                                                       Job.status != "cancelled"))
    if n != 1:
        return
    text = stones_used_text(session, job)
    if text:
        order.remark = text[:200]
        session.flush()


# --------------------------------------------------------------------------
# Edit / Delete a saved issue or receive voucher (28 Sept §4.4: Add, Edit,
# Save, Delete). One voucher number may carry several jobs; it is edited and
# deleted as a whole, as on the legacy screen.
# --------------------------------------------------------------------------
# What may be changed on a saved line. Which jobs are on the voucher, and the
# stones / metal sent with them (F3 / F5), change only by delete and redo.
VOUCHER_EDIT_FIELDS = ("pcs", "gross_wt", "net_wt", "stone_wt", "finding", "mould",
                       "allow_loss_pct", "rej_pcs", "rej_wt", "scrap", "dust", "mt_price",
                       "mt_amt", "manual_price", "manual_amt", "rej_type", "price_on")


def voucher_lines(session: Session, vr_no: int) -> list[JobVoucher]:
    return list(session.scalars(select(JobVoucher).where(JobVoucher.vr_no == vr_no)
                                .order_by(JobVoucher.id)))


def voucher_parts(session: Session, v: JobVoucher) -> tuple[dict[int, dict], list[dict]]:
    """What a saved voucher line carried besides weights: its F3 stones
    ({bag line: pcs / wt (+ break / lost on a receipt)}) and F5 metal lines -
    so Edit can open them and change them (19 Nov)."""
    stones: dict[int, dict] = {}
    for m in session.scalars(select(JobBagMovement).where(JobBagMovement.voucher_id == v.id)):
        sp = stones.setdefault(m.line_id, {"pcs": 0, "wt": ZERO, "break_pcs": 0,
                                           "break_wt": ZERO, "lost_pcs": 0, "lost_wt": ZERO})
        if m.kind in ("iss", "back"):
            sp["pcs"] += int(m.pcs or 0)
            sp["wt"] += _dec(m.weight)
        elif m.kind in ("break", "lost"):
            sp[m.kind + "_pcs"] += int(m.pcs or 0)
            sp[m.kind + "_wt"] += _dec(m.weight)
    for sp in stones.values():          # a receipt's back includes the broken / lost
        sp["pcs"] -= sp["break_pcs"] + sp["lost_pcs"]
        sp["wt"] -= sp["break_wt"] + sp["lost_wt"]
    metal = [{"location_id": m.location_id, "metal_id": m.ref_id, "weight": abs(_dec(m.weight)),
              "pcs": abs(int(m.pcs or 0))}
             for m in session.scalars(select(StockMovement).where(
                 StockMovement.ref_kind == VOUCHER_REF, StockMovement.ref_no == v.vr_no,
                 StockMovement.job_id == v.job_id, StockMovement.material_class == "metal"))]
    return stones, metal


def replace_job_voucher(session: Session, vr_no: int, kind: str, worker_id: int | None,
                        lines: list[dict[str, Any]], *, vr_date: date | None = None,
                        vr_time: str = "", user_id: int | None = None) -> int:
    """Edit a saved issue / receive in full, in the same voucher (19 Nov: "pehle
    Vr. ko delete karke entry kijiye - same voucher me nhi ho rha"): its jobs,
    F3 stones and F5 metal change too. The old voucher comes out (kept in the
    deletion log, refused if a later step already followed it) and posts
    again under its own number - all or nothing."""
    delete_job_voucher(session, vr_no, user_id=user_id, reason="edited (replaced)")
    session.flush()
    return post_multi_voucher(session, kind, worker_id, lines, vr_date=vr_date,
                              vr_time=vr_time, user_id=user_id, vr_no=vr_no)


def voucher_rows(session: Session, vr_no: int) -> list[dict[str, Any]]:
    """A saved voucher laid out like Show Pending rows, to open it on the
    voucher screen for editing."""
    rows = []
    for v in voucher_lines(session, vr_no):
        job = session.get(Job, v.job_id)
        step = session.get(JobStep, v.step_id)
        proc = session.get(ManufacturingProcess, step.process_id) if step else None
        worker = session.get(Account, v.worker_id)
        client = session.get(Account, job.account_id) if job.account_id else None
        order = session.get(Order, job.order_id) if job.order_id else None
        stones = sum(int(m.pcs or 0) for m in session.scalars(
            select(JobBagMovement).where(JobBagMovement.voucher_id == v.id)))
        metal = session.scalar(select(func.sum(StockMovement.weight)).where(
            StockMovement.ref_kind == VOUCHER_REF, StockMovement.ref_no == v.vr_no,
            StockMovement.job_id == v.job_id, StockMovement.material_class == "metal"))
        opt = lambda x: _dec(x) or None
        iss = _issue_of(session, v) if v.kind == "receive" else None
        rows.append({
            "iss_gross": _dec(iss.gross_wt) if iss is not None and iss.gross_wt is not None
            else None,
            "iss_net": _dec(iss.net_wt) if iss is not None and iss.net_wt is not None else None,
            "_voucher_id": v.id, "_job_id": job.id, "_step_id": v.step_id,
            "kind": v.kind, "vr_no": v.vr_no, "vr_date": v.vr_date, "vr_time": v.vr_time,
            "worker_id": v.worker_id, "worker": worker.name if worker else "",
            "job_no": job.job_no, "sku": job.product_sku.sku_code if job.product_sku else "",
            "client": client.name if client else "stock",
            "process": proc.name if proc else "", "process_id": step.process_id if step else None,
            "weight_bearing": bool(step.weight_bearing) if step else True,
            "c_ref": job.c_ref, "colour": job.colour,
            "metal": (session.get(Metal, job.metal_id).name if job.metal_id else ""),
            "size": _order_line_size(session, job),
            "order_no": order.order_no if order else "",
            "order_date": order.order_date if order else None,
            "ref_no": order.ref if order else "", "vr_ref": v.ref_no, "remark": v.remark,
            "pcs": v.pcs,
            "gross": _dec(v.gross_wt) if v.gross_wt is not None else None,
            "net": _dec(v.net_wt) if v.net_wt is not None else None,
            "stone_wt": opt(v.stone_wt), "extra": opt(v.extra), "finding": opt(v.finding),
            "mould": opt(v.mould), "allow": _dec(v.allow_loss_pct)
            if v.allow_loss_pct is not None else None,
            "rej_type": v.rej_type, "rej_pcs": v.rej_pcs or None, "rej_wt": opt(v.rej_wt),
            "scrap": opt(v.scrap), "dust": opt(v.dust), "mt_price": opt(v.mt_price),
            "mt_amt": opt(v.mt_amt), "manual_price": opt(v.manual_price),
            "manual_amt": opt(v.manual_amt), "price_on": v.price_on or "NetWt",
            "saved_stones": stones, "saved_metal": _dec(metal) if metal else ZERO,
        })
    return rows


def _voucher_image(v: JobVoucher) -> dict[str, Any]:
    return {c.name: getattr(v, c.name) for c in v.__table__.columns}


def update_voucher(session: Session, vr_no: int, lines: dict[int, dict[str, Any]], *,
                   vr_date: date | None = None, vr_time: str | None = None,
                   ref_no: str | None = None, remark: str | None = None,
                   user_id: int | None = None,
                   worker_id: int | None = None) -> list[JobVoucher]:
    """Save changes typed over a saved voucher: its date / time / RefNo /
    narration and, per line ({voucher id: {field: value}}), the weights and
    prices. Loss and setting labour are worked out again from the new figures.

    ``worker_id`` puts the voucher on another karigar (5 Nov T-04: "it went
    against the wrong worker and that can't be changed"): the issue and its
    receipt move together - a step is always issued to and received from the
    same karigar - with the stones that went with them, so both karigars'
    ledgers and bags follow."""
    rows = voucher_lines(session, vr_no)
    if not rows:
        raise ProductionError(f"Voucher {vr_no} does not exist.")
    for v in rows:
        job = session.get(Job, v.job_id)
        if job.status == "transferred":
            raise ProductionError(
                f"Job {job.job_no} is already in ready stock - delete its stock item in "
                "Item Search before changing this voucher.")
    before = [_voucher_image(v) for v in rows]
    if worker_id is not None:
        if session.get(Account, worker_id) is None:
            raise ProductionError("The worker is not on the Account master.")
        for v in rows:
            if not _pair_on(session, v, worker_id):
                _move_to_worker(session, v, worker_id)
    for v in rows:
        step = session.get(JobStep, v.step_id)
        job = session.get(Job, v.job_id)
        ch = lines.get(v.id) or {}
        for key in VOUCHER_EDIT_FIELDS:
            if key not in ch:
                continue
            val = ch[key]
            if key in ("pcs", "rej_pcs"):
                val = int(val or 0)
            elif key in ("rej_type", "price_on"):
                val = (val or ("NetWt" if key == "price_on" else ""))[:24]
            elif key in ("gross_wt", "net_wt"):
                val = None if val in (None, "") else _dec(val)
            elif key == "allow_loss_pct":
                val = None if val in (None, "") else _dec(val)
                if val is not None and (val < 0 or val >= 100):
                    raise ProductionError(f"Job {job.job_no}: allowed loss % must be "
                                          "between 0 and 100.")
            else:
                val = _dec(val)
            setattr(v, key, val)
        if step.weight_bearing:
            if v.kind == "receive" and not (v.net_wt and _dec(v.net_wt) > 0) and not (
                    receive_weight_optional(session, step) or _issued_unweighed(session, v)):
                raise ProductionError(f"Job {job.job_no}: this step carries metal - the "
                                      "net weight received back is required.")
        elif (v.gross_wt and _dec(v.gross_wt) > 0) or (v.net_wt and _dec(v.net_wt) > 0):
            raise ProductionError(f"Job {job.job_no}: this step (design only) carries no "
                                  "metal weight. Leave the weights empty.")
        if vr_date is not None:
            v.vr_date = vr_date
            if v.kind == "receive" and job.status == "complete" and job.steps \
                    and v.step_id == job.steps[-1].id:
                job.completed_on = vr_date
        if vr_time is not None:
            v.vr_time = vr_time
        if ref_no is not None:
            v.ref_no = ref_no[:40]
        if remark is not None:
            v.remark = remark[:200]
    session.flush()
    for v in rows:
        if v.kind == "receive":
            refresh_setting_labour(session, v)
    from diagold.db.models import DeletionLog
    session.add(DeletionLog(user_id=user_id, kind="job_voucher_edit",
                            ref=f"{rows[0].kind.title()} Vr {vr_no}", reason="edited",
                            before_json=json.dumps({"lines": before}, default=str)))
    session.flush()
    return rows


def _issue_of(session: Session, receive: JobVoucher) -> JobVoucher | None:
    """The issue a receipt closes: its link, else the job's last issue on the
    same step before it."""
    if receive.issue_id:
        return session.get(JobVoucher, receive.issue_id)
    return session.scalars(select(JobVoucher).where(
        JobVoucher.kind == "issue", JobVoucher.job_id == receive.job_id,
        JobVoucher.step_id == receive.step_id, JobVoucher.id < receive.id)
        .order_by(JobVoucher.id.desc())).first()


def _pair_on(session: Session, v: JobVoucher, worker_id: int) -> bool:
    """The voucher and the other half of its issue / receive pair are both on
    ``worker_id``."""
    if v.worker_id != worker_id:
        return False
    if v.kind == "receive":
        issue = _issue_of(session, v)
        return issue is None or issue.worker_id == worker_id
    return all(r.worker_id == worker_id for r in session.scalars(select(JobVoucher).where(
        JobVoucher.kind == "receive", JobVoucher.issue_id == v.id)))


def _move_to_worker(session: Session, v: JobVoucher, worker_id: int) -> None:
    """Put one issue / receive pair, and the stones that went with it, on
    ``worker_id``."""
    issue = v if v.kind == "issue" else _issue_of(session, v)
    pair = [v]
    if issue is not None:
        pair = [issue] + list(session.scalars(select(JobVoucher).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id == issue.id)))
    for x in pair:
        x.worker_id = worker_id
    ids = [x.id for x in pair]
    for m in session.scalars(select(JobBagMovement).where(
            JobBagMovement.ref_kind == VOUCHER_REF, JobBagMovement.ref_id.in_(ids))):
        if m.worker_id is not None:
            m.worker_id = worker_id
    session.flush()


def _later_vouchers(session: Session, v: JobVoucher) -> bool:
    """Anything posted on this job after this voucher's step - a later step
    issued, or (for an issue) the step already received back."""
    job = session.get(Job, v.job_id)
    order = [s.id for s in job.steps]
    pos = order.index(v.step_id) if v.step_id in order else -1
    later = order[pos + 1:]
    if later and session.scalar(select(JobVoucher.id).where(
            JobVoucher.job_id == job.id, JobVoucher.step_id.in_(later))):
        return True
    if v.kind == "issue" and session.scalar(select(JobVoucher.id).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id == v.id)):
        return True
    return False


def delete_job_voucher(session: Session, vr_no: int, *, user_id: int | None = None,
                       reason: str = "") -> list[int]:
    """Delete a saved issue / receive voucher, every job on it. Stones sent or
    handed back with it (F3) go back into the bag, metal sent with it (F5)
    goes back to its location, and a finished job that was received on it is
    open again. Only the last thing done on each job can be deleted - undo
    the later steps first. The whole voucher is kept in the deletion log.
    Returns the job numbers that were on it."""
    rows = voucher_lines(session, vr_no)
    if not rows:
        raise ProductionError(f"Voucher {vr_no} does not exist.")
    for v in rows:
        job = session.get(Job, v.job_id)
        if job.status == "transferred":
            raise ProductionError(
                f"Job {job.job_no} is already in ready stock - delete its stock item in "
                "Item Search first, then this voucher.")
        if _later_vouchers(session, v):
            raise ProductionError(
                f"Job {job.job_no} has moved on since Vr {vr_no} "
                f"({'it was received back' if v.kind == 'issue' else 'a later step was issued'}"
                ") - delete the later voucher first.")
        if v.kind == "issue" and session.scalar(select(JobBagMovement.id).where(
                JobBagMovement.kind == "back", JobBagMovement.ref_kind == VOUCHER_REF,
                JobBagMovement.ref_id == v.id)):
            raise ProductionError(
                f"Job {job.job_no}: stones have already come back from this issue - "
                "take them off in Job Card Bag first.")
    image = {"lines": [_voucher_image(v) for v in rows], "stones": [], "metal": []}
    jobs = []
    for v in rows:
        job = session.get(Job, v.job_id)
        jobs.append(job.job_no)
        # F3 stones posted with this line leave the bag ledger again.
        # Newest first: a broken stone goes before the "back" it came with.
        for m in session.scalars(select(JobBagMovement).where(
                JobBagMovement.voucher_id == v.id).order_by(JobBagMovement.id.desc())).all():
            image["stones"].append({c.name: getattr(m, c.name) for c in m.__table__.columns})
            line = m.line
            session.delete(m)
            session.flush()
            session.refresh(line)
            if bag_row(line)["bal"][0] < 0:
                raise ProductionError(
                    f"Job {job.job_no}: the stones handed back on Vr {vr_no} have already "
                    "been returned to stock - reverse that in Job Card Bag first.")
        if v.kind == "issue":
            # Stones issued from Job Card Bag and claimed by this issue are
            # still with the karigar; they wait for the next issue to him.
            for m in session.scalars(select(JobBagMovement).where(
                    JobBagMovement.ref_kind == VOUCHER_REF, JobBagMovement.ref_id == v.id)):
                m.ref_kind, m.ref_id = "", None
        # F5 metal goes back to the location it came from (an issue) or
        # leaves the location it went to (a receipt's metal return).
        for m in session.scalars(select(StockMovement).where(
                StockMovement.ref_kind == VOUCHER_REF, StockMovement.ref_no == v.vr_no,
                StockMovement.job_id == v.job_id)).all():
            image["metal"].append({c.name: getattr(m, c.name)
                                   for c in m.__table__.columns})
            row = stock_row(session, m.location_id, m.material_class, m.ref_id,
                            m.size, m.ref_text)
            if row is not None:
                row.pcs = int(row.pcs) - int(m.pcs)
                row.weight = (_dec(row.weight) - _dec(m.weight)).quantize(D4)
            session.delete(m)
        # Receipts against this issue lose the link here, not by the foreign
        # key: SQL Server cannot SET NULL on a self-reference.
        for r in session.scalars(select(JobVoucher).where(JobVoucher.issue_id == v.id)):
            r.issue_id = None
        session.delete(v)
        session.flush()
        if job.status == "complete":
            job.status, job.completed_on = "in_progress", None
        if not session.scalar(select(JobVoucher.id).where(JobVoucher.job_id == job.id)):
            job.status = "mapped"
    from diagold.db.models import DeletionLog
    session.add(DeletionLog(user_id=user_id, kind="job_voucher",
                            ref=f"{rows[0].kind.title()} Vr {vr_no}", reason=reason,
                            before_json=json.dumps(image, default=str)))
    session.flush()
    return jobs


def pending_stone_jobs(session: Session) -> list[dict[str, Any]]:
    """Stone Issue on Job-Card: jobs whose bag still needs stones (Pnd)."""
    rows = []
    for job in session.scalars(select(Job).where(Job.status.not_in(
            ("complete", "transferred", "cancelled"))).order_by(Job.job_no)):
        pnd = [b for b in bag_ledger(session, job) if b["pnd"][0] > 0 or b["pnd"][1] > 0]
        if not pnd:
            continue
        client = session.get(Account, job.account_id) if job.account_id else None
        rows.append({
            "_job_id": job.id, "job_no": job.job_no,
            "sku": job.product_sku.sku_code if job.product_sku else "",
            "client": client.name if client else "stock", "lines": len(pnd),
            "pnd_pcs": sum(b["pnd"][0] for b in pnd),
            "pnd_wt": sum((b["pnd"][1] for b in pnd), ZERO),
        })
    return rows


def pending_stone_lines(session: Session, job: Job) -> list[dict[str, Any]]:
    """The lines a Stone Issue for this job should start with: what the bag
    still needs, from where it was taken before (or where it is held)."""
    out = []
    for b in bag_ledger(session, job):
        pcs, wt = b["pnd"]
        if pcs <= 0 and wt <= 0:
            continue
        line = b.line
        loc = line.source_location_id
        if loc is None and line.stone_sku_id:
            held = holdings(session, "stone", line.stone_sku_id, line.size)
            loc = held[0][0].id if held else None
        req_pcs, req_wt = b["req"]
        out.append({
            "job_id": None, "location_id": loc, "stone_sku_id": line.stone_sku_id,
            "particulars": line.particulars, "size": line.size,
            "wt_per_pcs": (req_wt / req_pcs).quantize(D4) if req_pcs else ZERO,
            "req_pcs": req_pcs, "req_wt": req_wt, "pcs": pcs, "weight": wt,
            "price_unit": "Cts" if line.unit == "ct" else "Pcs", "s_type": line.s_type,
            "remark": "",
        })
    return out


def jobs_with_stones_in_bag(session: Session) -> list[dict[str, Any]]:
    """Job Card Bag: jobs whose bag holds stones not yet issued or returned."""
    rows = []
    for r in stones_in_job_cards(session):
        key = r["job_no"]
        if rows and rows[-1]["job_no"] == key:
            rows[-1]["lines"] += 1
            rows[-1]["bal_pcs"] += r["bal_pcs"]
            rows[-1]["bal_wt"] += r["bal_wt"]
            continue
        rows.append({"_job_id": r.get("_job_id"), "job_no": key, "sku": r["sku"],
                     "client": r["client"], "lines": 1, "bal_pcs": r["bal_pcs"],
                     "bal_wt": r["bal_wt"]})
    return rows


# --------------------------------------------------------------------------
# Karigar metal ledger (28 Sept R5 / R13 / T-04)
# --------------------------------------------------------------------------
# Is the karigar charged for every gram lost, or only for what goes beyond
# the allowance? Not yet confirmed (28 Sept Q3 / C-03). The legacy Worker
# Ledger credits the allowance against the balance (RTN 83.240 at 3.5% ->
# 2.913 off), which is "charge only the excess" - so that is the default and
# the other reading is a switch in Tools > Option.
CHARGE_ALL_LOSS_FLAG = "loss.charge_all"


def worker_metal_ledger(session: Session, date_from: date, date_to: date, *,
                        worker_id: int | None = None,
                        charge_all_loss: bool | None = None) -> list[dict[str, Any]]:
    """One row per metal movement with a karigar, with a running balance in
    grams and in fine, per karigar - the legacy Worker Ledger (28 Sept §4.13).

    ISS / RTN = a job step issued to / received back from the karigar;
    MI / MR   = metal issued / received on an Inventory voucher.
    Inward  = net weight issued (ISS) or metal issued (MI).
    Outward = net weight received back plus scrap and dust (RTN), or metal
              received (MR).
    Loss    = issued - outward on a job step; Alw L Wt = the allowance on
              it, or the wastage allowed on an MR.
    Balance = opening + inward - outward - allowance credited, where the
              allowance is credited unless the karigar is charged for all loss.
    Fine    = weight x the metal's purity (Metal master).
    """
    from diagold.db.models import InvVoucher, InvVoucherLine
    from diagold.services import settings
    if charge_all_loss is None:
        charge_all_loss = settings.flag(CHARGE_ALL_LOSS_FLAG, False, session=session)
    cap_at_loss = settings.opt_on("loss.allowance_cap", session)
    q = select(JobVoucher).where(JobVoucher.vr_date <= date_to)
    if worker_id:
        q = q.where(JobVoucher.worker_id == worker_id)
    vouchers = session.scalars(q).all()
    iq = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
          .where(InvVoucher.vr_type.in_(("metal_issue", "metal_receipt", "metal_adjustment")),
                 InvVoucher.vr_date <= date_to, InvVoucher.account_id.is_not(None)))
    if worker_id:
        iq = iq.where(InvVoucher.account_id == worker_id)
    events: list[tuple] = [(v.vr_date, v.vr_time or "", 0, v.id, "job", v) for v in vouchers]
    events += [(v.vr_date, "", 1, line.id, "inv", (v, line))
               for line, v in session.execute(iq)]
    # F5: metal handed out with a job step, straight from a location's stock.
    xq = select(StockMovement).where(StockMovement.ref_kind == "job_voucher",
                                     StockMovement.material_class == "metal",
                                     StockMovement.account_id.is_not(None),
                                     StockMovement.mv_date <= date_to)
    if worker_id:
        xq = xq.where(StockMovement.account_id == worker_id)
    events += [(m.mv_date, "", 2, m.id, "extra", m) for m in session.scalars(xq)]
    # Clients too (5 Oct R11 / D4): metal sold to them, fine of ready pieces
    # sold (and back on a return), metal received from / paid to them.
    from diagold.db.models import AccountVoucher, ReadyVoucher, ReadyVoucherLine
    cq = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
          .where(InvVoucher.vr_type == "metal_sale", InvVoucher.vr_date <= date_to,
                 InvVoucher.account_id.is_not(None)))
    if worker_id:
        cq = cq.where(InvVoucher.account_id == worker_id)
    events += [(v.vr_date, "", 3, line.id, "msale", (v, line)) for line, v in session.execute(cq)]
    rq = (select(ReadyVoucherLine, ReadyVoucher).join(ReadyVoucher)
          .where(ReadyVoucher.vr_type.in_(("rs_sale", "rs_sale_return")),
                 ReadyVoucher.vr_date <= date_to, ReadyVoucher.account_id.is_not(None)))
    if worker_id:
        rq = rq.where(ReadyVoucher.account_id == worker_id)
    events += [(v.vr_date, "", 4, line.id, "rsale", (v, line)) for line, v in session.execute(rq)]
    aq = select(AccountVoucher).where(AccountVoucher.mode == "Metal",
                                      AccountVoucher.vr_date <= date_to,
                                      AccountVoucher.account_id.is_not(None))
    if worker_id:
        aq = aq.where(AccountVoucher.account_id == worker_id)
    events += [(v.vr_date, "", 5, v.id, "mrcv", v) for v in session.scalars(aq)]
    events.sort(key=lambda e: e[:4])
    groups: dict[int, str] = {}

    def group(wid: int) -> str:
        if wid not in groups:
            a = session.get(Account, wid)
            groups[wid] = "Worker" if a is not None and a.account_type == "Worker" else "Client"
        return groups[wid]

    jobs: dict[int, Job] = {}
    steps: dict[int, JobStep | None] = {}
    procs: dict[int, ManufacturingProcess | None] = {}
    purity: dict[int | None, Decimal] = {}
    names: dict[int, str] = {}
    issues = {v.id: v for v in vouchers if v.kind == "issue"}
    balance: dict[int, list[Decimal]] = {}   # worker -> [wt, fine]
    opening_done: set[int] = set()
    rows: list[dict[str, Any]] = []

    def name(wid: int) -> str:
        if wid not in names:
            a = session.get(Account, wid)
            names[wid] = a.name if a else "?"
        return names[wid]

    def pf_of(metal_id: int | None) -> Decimal:
        if metal_id not in purity:
            metal = session.get(Metal, metal_id) if metal_id else None
            purity[metal_id] = costing.purity_fraction(metal) if metal else ZERO
        return purity[metal_id]

    for when, _t, _o, _id, source, obj in events:
        loss = allowed = inward = outward = ZERO
        alw_pct: Decimal | None = None
        is_return = False
        fine_of: Decimal | None = None     # a ready piece: its own fine (tunch + loss)
        if source == "job":
            v = obj
            step = steps.setdefault(v.step_id, session.get(JobStep, v.step_id))
            if step is None or not step.weight_bearing or v.net_wt is None:
                continue
            job = jobs.setdefault(v.job_id, session.get(Job, v.job_id))
            if job is None:
                continue
            wid, metal_id, vr_no = v.worker_id, job.metal_id, v.vr_no
            proc = procs.setdefault(step.process_id,
                                    session.get(ManufacturingProcess, step.process_id))
            if v.kind == "issue":
                inward, vrtype = _dec(v.net_wt), "ISS"
            else:
                is_return, vrtype = True, "RTN"
                outward = _dec(v.net_wt) + _dec(v.scrap) + _dec(v.dust)
                detail = loss_detail(proc, issues.get(v.issue_id), v)
                if detail is not None:
                    loss, allowed, alw_pct = detail.loss, detail.allowed, detail.allow_pct
                    if cap_at_loss:
                        allowed = min(max(loss, ZERO), allowed)
                    # The karigar is always allowed ALW % x the weight issued,
                    # credited to his balance - on a gain too (16 Nov, client:
                    # 3% x 11.800 = 0.354 though 12.500 came back). Was capped
                    # at the loss, after the legacy MANIK JI ledger (5 Nov T-09).
            job_no, job_id = job.job_no, job.id
            sku = job.product_sku.sku_code if job.product_sku else ""
            process = proc.name if proc else ""
        elif source == "extra":
            m = obj
            wid, metal_id, vr_no = m.account_id, m.ref_id, m.ref_no
            if _dec(m.weight) > 0:          # F5 on a receipt: metal handed back
                is_return, vrtype = True, "F5-R"
                outward = _dec(m.weight)
            else:
                inward, vrtype = -_dec(m.weight), "F5"
            job = jobs.setdefault(m.job_id, session.get(Job, m.job_id)) if m.job_id else None
            job_no, job_id = (job.job_no if job else ""), (job.id if job else None)
            sku = job.product_sku.sku_code if job and job.product_sku else ""
            process = "F5 metal"
        elif source == "msale":
            iv, line = obj
            wid, metal_id, vr_no = iv.account_id, line.metal_id, iv.vr_no
            inward, vrtype = _dec(line.weight), "MS"
            job_no, job_id, sku, process = "", None, "", "metal sale"
        elif source == "rsale":
            rv, line = obj
            wid, metal_id, vr_no = rv.account_id, line.metal_id, rv.vr_no
            if rv.vr_type == "rs_sale":
                inward, vrtype = _dec(line.net_wt), "RS"
            else:
                is_return, vrtype = True, "RSR"
                outward = _dec(line.net_wt)
            if line.fine_wt and line.net_wt:
                fine_of = _dec(line.fine_wt) / _dec(line.net_wt)
            job = jobs.setdefault(line.job_id, session.get(Job, line.job_id)) if line.job_id else None
            job_no, job_id = (job.job_no if job else ""), (job.id if job else None)
            sku = job.product_sku.sku_code if job and job.product_sku else ""
            process = "ready stock"
        elif source == "mrcv":
            av = obj
            wid, metal_id, vr_no = av.account_id, av.metal_id, av.vr_no
            if av.vr_type == "receipt":
                is_return, vrtype = True, "MRCV"
                outward = _dec(av.weight)
            else:
                inward, vrtype = _dec(av.weight), "MPAY"
            job_no, job_id, sku, process = "", None, "", "metal " + (
                "receive" if av.vr_type == "receipt" else "pay")
        else:
            iv, line = obj
            wid, metal_id, vr_no = iv.account_id, line.metal_id, iv.vr_no
            if iv.vr_type == "metal_adjustment":
                from diagold.services.inventory import adjustment_weight
                adj = adjustment_weight(line)
                vrtype = "MA"
                if adj >= 0:
                    inward = adj
                else:
                    is_return, outward = True, -adj
            elif iv.vr_type == "metal_issue":
                # Wastage on an issue goes on the karigar's account (25 Nov).
                inward, vrtype = _dec(line.weight) + _dec(line.wastage_wt), "MI"
            else:
                # Wastage on a receipt always comes off his account (25 Nov:
                # "wastage ka weight less hoga worker ke ledger me").
                is_return, vrtype = True, "MR"
                outward = _dec(line.weight) + _dec(line.wastage_wt)
                alw_pct = _dec(line.wastage_pct) if line.wastage_pct else None
            job_no, job_id, sku, process = (line.job_no or ""), None, "", ""
        pf = fine_of if fine_of is not None else pf_of(metal_id)
        bal = balance.setdefault(wid, [ZERO, ZERO])
        credited = ZERO if charge_all_loss else allowed
        in_range = when >= date_from
        if in_range and wid not in opening_done:
            opening_done.add(wid)
            rows.append({"worker": name(wid), "worker_id": wid, "group": group(wid),
                         "date": None, "vrno": "", "vrtype": "OPENING", "metal": "",
                         "job_no": "", "_job_id": None, "sku": "", "process": "",
                         "in_wt": None, "in_fine": None, "out_wt": None, "out_fine": None,
                         "loss_wt": None, "loss_fine": None, "alw_pct": None,
                         "alw_wt": None, "alw_fine": None, "bal_wt": bal[0].quantize(D3),
                         "bal_fine": bal[1].quantize(D3)})
        bal[0] += inward - outward - credited
        bal[1] += (inward - outward - credited) * pf
        if not in_range:
            continue
        metal = session.get(Metal, metal_id) if metal_id else None
        rows.append({
            "worker": name(wid), "worker_id": wid, "group": group(wid), "date": when,
            "vrno": vr_no, "_metal_id": metal_id, "_pf": pf,
            "vrtype": vrtype, "metal": metal.name if metal else "", "job_no": job_no,
            "_job_id": job_id, "sku": sku, "process": process,
            "in_wt": inward.quantize(D3) if inward else None,
            "in_fine": (inward * pf).quantize(D3) if inward else None,
            "out_wt": outward.quantize(D3) if outward else None,
            "out_fine": (outward * pf).quantize(D3) if outward else None,
            "loss_wt": loss if vrtype == "RTN" else None,
            "loss_fine": (loss * pf).quantize(D3) if vrtype == "RTN" else None,
            "alw_pct": alw_pct, "alw_wt": allowed if is_return else None,
            "alw_fine": (allowed * pf).quantize(D3) if is_return and allowed else None,
            "_credited": credited,
            "bal_wt": bal[0].quantize(D3), "bal_fine": bal[1].quantize(D3),
        })
    return rows


def party_metal_balance(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Worker Balance (Metal) - legacy "Worker Metal Outstanding" (5 Oct
    §4.9): one row per worker AND client per metal - inward, outward and loss
    in weight and fine, the balance owed, the metal they hold in work (WIP:
    issued on a job step, not yet back) and the process it is at."""
    acc: dict[tuple[int, str], dict[str, Any]] = {}
    for r in worker_metal_ledger(session, date(2000, 1, 1), date_to):
        if r["vrtype"] == "OPENING":
            continue
        a = acc.setdefault((r["worker_id"], r["metal"]), {
            "group": r["group"], "worker": r["worker"], "metal": r["metal"], "_wid": r["worker_id"],
            "in_wt": ZERO, "in_fine": ZERO, "out_wt": ZERO, "out_fine": ZERO, "loss_wt": ZERO,
            "loss_fine": ZERO, "bal_wt": ZERO, "bal_fine": ZERO, "_metal_id": r["_metal_id"],
            "_pf": r["_pf"]})
        for k in ("in_wt", "in_fine", "out_wt", "out_fine", "loss_wt", "loss_fine"):
            a[k] += _dec(r.get(k))
        delta = _dec(r.get("in_wt")) - _dec(r.get("out_wt")) - _dec(r.get("_credited"))
        a["bal_wt"] += delta
        a["bal_fine"] += delta * r["_pf"]
    # WIP: what each karigar holds on job steps not yet received back.
    closed = select(JobVoucher.issue_id).where(JobVoucher.kind == "receive",
                                               JobVoucher.issue_id.is_not(None),
                                               JobVoucher.share.is_(None))
    wip: dict[tuple[int, int | None], list] = {}
    for v in session.scalars(select(JobVoucher).where(
            JobVoucher.kind == "issue", JobVoucher.id.not_in(closed),
            JobVoucher.vr_date <= date_to, JobVoucher.net_wt.is_not(None))):
        job = session.get(Job, v.job_id)
        left = issue_left(session, job, v)
        if left <= 0:
            continue
        step = session.get(JobStep, v.step_id)
        proc = session.get(ManufacturingProcess, step.process_id) if step else None
        w = wip.setdefault((v.worker_id, job.metal_id), [ZERO, set()])
        # A part still out: its share of the issued net (19 Nov).
        w[0] += (_dec(v.net_wt) * left / issue_share(job, v)).quantize(D3)
        if proc:
            w[1].add(proc.name)
    rows = []
    for (wid, _m), a in acc.items():
        w = wip.get((wid, a["_metal_id"]), [ZERO, set()])
        rows.append({**{k: (v.quantize(D3) if isinstance(v, Decimal) else v)
                        for k, v in a.items() if k != "_pf"},
                     "wip_wt": w[0].quantize(D3) or None,
                     "wip_fine": (w[0] * a["_pf"]).quantize(D3) or None,
                     "process": ", ".join(sorted(w[1])), "_negative": a["bal_wt"] < 0})
    rows.sort(key=lambda r: (r["group"] != "Worker", r["worker"].lower(), r["metal"]))
    return rows


# The worker heads of Worker Fine Balance (Dept Wise), in their order (16 Nov).
WORKER_HEADS = ("Ghat Worker", "Setting Worker", "Outside Worker", "Polish Worker",
                "Other Worker")


def worker_head(department: str | None, in_house: bool) -> str:
    """A karigar's head from the Account master: an out-house karigar with a
    department (OUTSIDE HANDMADE / OUTSIDE SETTING on the client's sheet) is
    Outside; else HandMade / Ghat = Ghat, Setting = Setting, any Polish =
    Polish; CASTING, COLOUR, Meena, no department … = Other."""
    d = (department or "").strip().upper()
    if "OUTSIDE" in d or (d and not in_house):
        return "Outside Worker"
    if "GHAT" in d or "HANDMADE" in d or "HAND MADE" in d:
        return "Ghat Worker"
    if "SETTING" in d:
        return "Setting Worker"
    if "POLISH" in d:
        return "Polish Worker"
    return "Other Worker"


def worker_fine_by_head(session: Session, date_to: date) -> list[dict[str, Any]]:
    """Worker Fine Balance (Dept Wise): one row per karigar - every metal's
    balance turned to fine and added up, plus the fine still with them on job
    steps (WIP) - under its head (Ghat / Setting / Outside / Polish / Other),
    each head subtotalled. Same figures as Worker Balance (Metal)."""
    acc: dict[int, dict[str, Any]] = {}
    for r in party_metal_balance(session, date(2000, 1, 1), date_to):
        if r["group"] != "Worker":
            continue
        a = acc.setdefault(r["_wid"], {"_wid": r["_wid"], "worker": r["worker"],
                                       "bal_wt": ZERO, "bal_fine": ZERO, "wip_fine": ZERO,
                                       "metals": []})
        a["bal_wt"] += _dec(r["bal_wt"])      # weight too (17 Nov T-10)
        a["bal_fine"] += _dec(r["bal_fine"])
        a["wip_fine"] += _dec(r["wip_fine"])
        a["metals"].append(r["metal"])
    accounts = {a.id: a for a in session.scalars(
        select(Account).where(Account.id.in_(list(acc))))} if acc else {}
    order = {h: i for i, h in enumerate(WORKER_HEADS)}
    rows = []
    for wid, a in acc.items():
        acct = accounts.get(wid)
        dept = acct.department if acct else ""
        head = worker_head(dept, bool(acct.in_house) if acct else False)
        bal = a["bal_fine"].quantize(D3)
        wip = a["wip_fine"].quantize(D3)
        rows.append({"head": head, "worker": a["worker"], "department": dept or "",
                     "metals": ", ".join(sorted(set(a["metals"]))), "_wid": wid,
                     "bal_wt": a["bal_wt"].quantize(D3), "bal_fine": bal, "wip_fine": wip or None,
                     "total_fine": (bal + wip).quantize(D3), "_negative": bal < 0})
    rows.sort(key=lambda r: (order.get(r["head"], 99), r["worker"].lower()))
    return rows


def client_metal_os(session: Session, date_to: date) -> list[dict[str, Any]]:
    """Client Metal Outstanding (5 Oct §4.10, T-03): one row per client with
    the balance in fine metal and in money side by side.

    FINE O/S  = fine metal the client owes (+) / we owe (-): metal sold,
                ready pieces sold at their fine, less returns and metal
                received (Worker Balance (Metal), client rows).
    AMT O/S   = the money balance of the ledger (Dr +).
    WIP FINE  = fine of the client's jobs still in work (out or pending a step).
    PND4STK   = fine of the client's jobs finished, waiting for MFG Transfer.
    STK FINE  = fine of the client's pieces in ready stock (made on their orders).
    RepairRtn = fine of pieces out on a Ready Repair Issue to the client.
    Return    = fine of pieces the client has returned (Sale Return).
    """
    from diagold.db.models import ReadyVoucher, ReadyVoucherLine, StockItem
    from diagold.services import accounts
    nominal = accounts.nominal_ids(session)
    acc: dict[int, dict[str, Decimal]] = {}

    def add(pid: int | None, key: str, val: Decimal) -> None:
        if pid and val:
            acc.setdefault(pid, {}).setdefault(key, ZERO)
            acc[pid][key] += val

    for r in party_metal_balance(session, date(2000, 1, 1), date_to):
        if r["group"] == "Client":
            add(r["_wid"], "fine", _dec(r["bal_fine"]))
    metals: dict[int | None, Metal | None] = {}

    def fine(metal_id: int | None, wt: Any) -> Decimal:
        if metal_id not in metals:
            metals[metal_id] = session.get(Metal, metal_id) if metal_id else None
        m = metals[metal_id]
        return (_dec(wt) * costing.purity_fraction(m)) if m else ZERO

    for job in session.scalars(select(Job).where(
            Job.status.in_(("mapped", "in_progress", "complete")),
            Job.account_id.is_not(None))):
        net = last_weights(session, job)[1]
        add(job.account_id, "pnd" if job.status == "complete" else "wip",
            fine(job.metal_id, net))
    for item, job in session.execute(select(StockItem, Job).join(Job, StockItem.job_id == Job.id)
                                     .where(StockItem.status == "in_stock",
                                            Job.account_id.is_not(None))):
        add(job.account_id, "stk", fine(item.metal_id or job.metal_id, item.net_wt))
    for line, v in session.execute(
            select(ReadyVoucherLine, ReadyVoucher).join(ReadyVoucher)
            .where(ReadyVoucher.vr_type.in_(("rs_repair_issue", "rs_sale_return")),
                   ReadyVoucher.vr_date <= date_to)):
        f = _dec(line.fine_wt) or fine(line.metal_id, line.net_wt)
        if v.vr_type == "rs_sale_return":
            add(v.account_id, "ret", f)
        else:
            item = session.get(StockItem, line.stock_item_id) if line.stock_item_id else None
            if item is not None and item.status == "in_repair":
                add(v.account_id, "rep", f)
    for a in session.scalars(select(Account).where(
            Account.account_type.not_in(("Worker", "Designer")))):
        if a.id in nominal:
            continue
        amt = accounts.balance(session, a.id, upto=date_to)
        v = acc.get(a.id, {})
        if not amt and not any(v.values()):
            continue
        q = lambda k: (v.get(k) or ZERO).quantize(D3) or None
        rows_fine = (v.get("fine") or ZERO).quantize(D3)
        acc[a.id] = {**v, "_row": {
            "_wid": a.id, "client": a.name, "fine_os": rows_fine,
            "amt_os": amt.quantize(Decimal("0.01")), "wip_fine": q("wip"),
            "pnd4stk": q("pnd"), "stk_fine": q("stk"), "repair_rtn": q("rep"),
            "ret": q("ret"), "group": a.account_type, "accgroup": a.group_name or "",
            "_negative": rows_fine < 0}}
    rows = [v["_row"] for v in acc.values() if "_row" in v]
    rows.sort(key=lambda r: r["client"].lower())
    return rows


def voucher_day_book(session: Session, kind: str, date_from: date,
                     date_to: date) -> list[dict[str, Any]]:
    """Issue Day Book / Received Day Book (28 Sept §4.8): every job-step issue
    (or receive) in the period."""
    rows = []
    procs: dict[int, ManufacturingProcess | None] = {}
    q = (select(JobVoucher).where(JobVoucher.kind == kind, JobVoucher.vr_date >= date_from,
                                  JobVoucher.vr_date <= date_to)
         .order_by(JobVoucher.vr_date, JobVoucher.vr_time, JobVoucher.vr_no, JobVoucher.id))
    for v in session.scalars(q):
        job = session.get(Job, v.job_id)
        step = session.get(JobStep, v.step_id)
        proc = procs.setdefault(step.process_id, session.get(ManufacturingProcess,
                                                            step.process_id)) if step else None
        worker = session.get(Account, v.worker_id)
        row = {
            "date": v.vr_date, "time": v.vr_time, "vrno": v.vr_no,
            "process": proc.name if proc else "", "worker": worker.name if worker else "",
            "job_no": job.job_no if job else "", "_job_id": job.id if job else None,
            "sku": job.product_sku.sku_code if job and job.product_sku else "",
            "pcs": v.pcs, "g_wt": _dec(v.gross_wt) if v.gross_wt is not None else None,
            "n_wt": _dec(v.net_wt) if v.net_wt is not None else None,
            "stone_wt": _dec(v.stone_wt) or None,
        }
        if kind == "receive":
            issue = session.get(JobVoucher, v.issue_id) if v.issue_id else None
            d = loss_detail(proc, issue, v) if step and step.weight_bearing else None
            row.update({"loss": d.loss if d else None, "loss_pct": d.loss_pct if d else None,
                        "alw_pct": d.allow_pct if d else None,
                        "scrap": _dec(v.scrap) or None, "dust": _dec(v.dust) or None,
                        "labour": _dec(v.labour) or None})
        rows.append(row)
    return rows


def worker_stone_ledger(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Worker Stone Ledger (28 Sept §4.15): stones a karigar holds - issued
    from a job bag (ISS) or on an Inventory stone issue (SI), less what came
    back (BACK / SR) and what was set into the piece (SET, when the step is
    received) - in pieces and carats, running per karigar. BRK / LOS: bag
    stones broken or lost with the karigar named - shown, but they leave the
    bag, not what the karigar holds, so the balance does not move. Clients too (5 Oct T-07): stones sold (SS) or sent
    on approval (SA) to them, less approval returns (SAR)."""
    from diagold.db.models import InvVoucher, InvVoucherLine
    events: list[tuple] = []
    kinds = {"iss": ("ISS", 1), "back": ("BACK", -1), "break": ("BRK", -1),
             "lost": ("LOS", -1)}
    for m in session.scalars(select(JobBagMovement).where(
            JobBagMovement.kind.in_(tuple(kinds)), JobBagMovement.worker_id.is_not(None),
            JobBagMovement.mv_date <= date_to)):
        line = session.get(JobBagLine, m.line_id)
        job = session.get(Job, line.job_id) if line else None
        vtype, sign = kinds[m.kind]
        events.append((m.mv_date, 0, m.id, m.worker_id, vtype,
                       sign * int(m.pcs or 0), sign * _dec(m.weight),
                       line.particulars if line else "", line.size if line else "",
                       job.job_no if job else "", job.id if job else None, None,
                       _stone_allowance(session, m, line) if m.kind in ("break", "lost")
                       else None))
    # Stones set into the piece leave the karigar with the piece, when the
    # step is received back: "SET", pieces = issued - back on that step.
    linked = {m.ref_id for m in session.scalars(select(JobBagMovement).where(
        JobBagMovement.ref_kind == VOUCHER_REF))}
    for rcv in session.scalars(select(JobVoucher).where(
            JobVoucher.kind == "receive", JobVoucher.issue_id.in_(linked),
            JobVoucher.vr_date <= date_to)):
        issue = session.get(JobVoucher, rcv.issue_id)
        job = session.get(Job, rcv.job_id)
        for l in setting_labour_lines(session, issue, rcv.vr_date):
            per = (_dec(sum((_dec(m.weight) for m in l.line.movements
                             if m.kind == "iss" and m.ref_id == issue.id), ZERO))
                   - _dec(sum((_dec(m.weight) for m in l.line.movements
                               if m.kind == "back" and m.ref_id == issue.id), ZERO)))
            if l.set_pcs <= 0 and per <= 0:
                continue
            events.append((rcv.vr_date, 2, rcv.id * 1000 + l.line.id, issue.worker_id, "SET",
                           -l.set_pcs, -per, l.line.particulars, l.line.size,
                           job.job_no if job else "", job.id if job else None, rcv.vr_no, None))
    signs = {"stone_issue": ("SI", 1), "stone_receipt": ("SR", -1), "stone_sale": ("SS", 1), "stone_sale_return": ("SSR", -1),
             "stone_approval": ("SA", 1), "stone_approval_return": ("SAR", -1)}
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_type.in_(tuple(signs)),
                InvVoucher.vr_date <= date_to, InvVoucher.account_id.is_not(None)))
    for line, v in session.execute(q):
        vtype, sign = signs[v.vr_type]
        sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
        events.append((v.vr_date, 1, line.id, v.account_id, vtype,
                       sign * int(line.pcs or 0), sign * _dec(line.weight),
                       (sku.sku_code if sku else line.particulars) or "",
                       line.size or (sku.size if sku else "") or "",
                       line.job_no or "", None, v.vr_no, None))
    events.sort(key=lambda e: e[:3])
    bal: dict[int, list] = {}
    names: dict[int, tuple[str, str]] = {}
    rows = []
    for when, _o, _i, wid, vtype, pcs, wt, ssku, size, job_no, job_id, vr_no, alw in events:
        b = bal.setdefault(wid, [0, ZERO])
        info_only = vtype in ("BRK", "LOS")
        if not info_only:
            b[0] += pcs
            b[1] += wt
        if when < date_from:
            continue
        if wid not in names:
            a = session.get(Account, wid)
            names[wid] = (a.name if a else "?",
                          "Worker" if a is not None and a.account_type == "Worker" else "Client")
        ssku, size = (ssku or "").strip(), (size or "").strip()
        if size and ssku.endswith(" " + size):
            ssku = ssku[: -len(size) - 1]
        rows.append({"worker": names[wid][0], "group": names[wid][1], "_wid": wid,
                     "date": when, "vrtype": vtype, "vrno": vr_no or "",
                     "stone": f"{ssku} {size}".strip(), "ssku": ssku, "size": size,
                     "job_no": job_no, "_job_id": job_id,
                     "in_pcs": pcs if pcs > 0 and not info_only else None,
                     "in_wt": wt if wt > 0 and not info_only else None,
                     "out_pcs": -pcs if pcs < 0 and not info_only else None,
                     "out_wt": -wt if wt < 0 and not info_only else None,
                     "brk_pcs": -pcs if info_only else None,
                     "brk_wt": (-wt).quantize(D3) if info_only else None,
                     "alw_wt": alw,
                     "bal_pcs": b[0], "bal_wt": b[1].quantize(D3)})
    return rows


def _stone_allowance(session: Session, m: JobBagMovement, line: JobBagLine | None) -> Decimal | None:
    """Carats a karigar may break / lose on a step: his Allow Stone Loss % for
    the process (Select Worker Process) x the carats of that stone issued to
    him on that step. Shown beside BRK / LOS; the balance is not changed until
    the client says how the legacy settles it (17 Nov Q144)."""
    if line is None or not m.worker_id:
        return None
    issue = None
    if m.ref_kind == VOUCHER_REF and m.ref_id:
        v = session.get(JobVoucher, m.ref_id)
        issue = v if v is not None and v.kind == "issue" else (
            _issue_of(session, v) if v is not None else None)
    step = session.get(JobStep, issue.step_id) if issue is not None else None
    wp = worker_process(session, m.worker_id, step.process_id if step else None)
    if wp is None or not _dec(wp.allow_stone_loss_pct):
        return None
    issued = sum((_dec(x.weight) for x in line.movements
                  if x.kind == "iss" and x.worker_id == m.worker_id
                  and (issue is None or x.ref_id == issue.id)), ZERO)
    return (issued * _dec(wp.allow_stone_loss_pct) / 100).quantize(D3)


STONE_BAL_HEADS = {"ISS": "iss", "SI": "iss", "SS": "iss", "SA": "iss", "BACK": "rtn",
                   "SR": "rtn", "SAR": "rtn", "SET": "set", "BRK": "brk", "LOS": "los"}


def worker_stone_balance(session: Session, date_to: date) -> list[dict[str, Any]]:
    """Worker Balance (Stone) (5 Oct §4.10, T-07): per worker or client, per
    SSKU and size - pieces / carats issued (bag issue, stone issue, sale,
    approval), returned (back, receipt, approval return), set in the piece,
    and the closing they still hold; bag stones broken / lost with them
    named are shown beside it (not part of what they hold)."""
    acc: dict[tuple, dict[str, Any]] = {}
    for r in worker_stone_ledger(session, date(1900, 1, 1), date_to):
        a = acc.setdefault((r["group"] != "Worker", r["worker"], r["ssku"], r["size"]), {
            "group": r["group"], "worker": r["worker"], "ssku": r["ssku"], "size": r["size"],
            "stone": r["stone"], "pcs": 0, "weight": ZERO})
        head = STONE_BAL_HEADS.get(r["vrtype"], "iss")
        p = (r["in_pcs"] or 0) or (r["out_pcs"] or 0) or (r["brk_pcs"] or 0)
        w = (r["in_wt"] or ZERO) or (r["out_wt"] or ZERO) or (r["brk_wt"] or ZERO)
        a[f"{head}_pcs"] = a.get(f"{head}_pcs", 0) + p
        a[f"{head}_wt"] = a.get(f"{head}_wt", ZERO) + w
        a["pcs"] += (r["in_pcs"] or 0) - (r["out_pcs"] or 0)
        a["weight"] += (r["in_wt"] or ZERO) - (r["out_wt"] or ZERO)
    rows = []
    for _k, a in sorted(acc.items()):
        if not any(v for k, v in a.items() if k.endswith(("_pcs", "_wt"))):
            continue
        a = {k: (v.quantize(D3) if isinstance(v, Decimal) else v) for k, v in a.items()}
        a["_negative"] = a["pcs"] < 0 or a["weight"] < 0
        rows.append(a)
    return rows


def job_loss_total(session: Session, job: Job) -> tuple[Decimal, Decimal | None, int]:
    """Total loss on a job, as a % of its latest net weight, and the number of
    steps it covers. On job 28853 the legacy total row reads 3.574 / 11.81 -
    3.574 / 30.257 (the latest net) = 11.81%, which is the basis used here.
    (The legacy total leaves out one final-setting row that gained 0.080 g;
    why is asked as 28 Sept Q13.)"""
    rows = history_rows(session, job)
    losses = [r.loss for r in rows if r.loss is not None]
    total = sum(losses, ZERO)
    latest = None
    for v in session.scalars(select(JobVoucher).where(JobVoucher.job_id == job.id,
                                                      JobVoucher.net_wt.is_not(None))
                             .order_by(JobVoucher.vr_date, JobVoucher.vr_time,
                                       JobVoucher.id)):
        latest = _dec(v.net_wt)
    pct = (total / latest * 100).quantize(Decimal("0.01")) if latest else None
    return total.quantize(D3), pct, len(losses)


# --------------------------------------------------------------------------
# Return to inventory
# --------------------------------------------------------------------------
def job_metal_held(session: Session, job: Job) -> Decimal:
    """Metal the job is holding: everything issued on it, less what has been
    returned to stock. ASSUMPTION pending the factory session (Q6, Q8)."""
    issued = session.scalar(
        select(func.coalesce(func.sum(JobVoucher.net_wt), 0))
        .where(JobVoucher.job_id == job.id, JobVoucher.kind == "issue")
    ) or 0
    returned = session.scalar(
        select(func.coalesce(func.sum(InventoryReturnLine.weight), 0))
        .join(InventoryReturn)
        .where(InventoryReturn.job_id == job.id, InventoryReturn.material_class == "metal")
    ) or 0
    return (_dec(issued) - _dec(returned)).quantize(D3)


def apply_inventory_return(session: Session, ret: InventoryReturn) -> None:
    """Post a saved return: leaves the job, re-enters stock at the location."""
    job = session.get(Job, ret.job_id)
    if job is None:
        raise ProductionError("Pick the job the material is coming back from.")
    if not ret.location_id:
        raise ProductionError("Choose the location the material returns to.")
    _reject_negative_lines(ret.lines)
    lines = [l for l in ret.lines if (l.pcs or 0) > 0 or _dec(l.weight) > 0]
    if not lines:
        raise ProductionError("Enter at least one line with pieces or weight.")
    cls = ret.material_class
    if cls == "stone":
        for l in lines:
            bag = session.get(JobBagLine, l.bag_line_id) if l.bag_line_id else None
            if bag is None or bag.job_id != job.id:
                raise ProductionError(
                    "Each stone line must pick one of this job's bag lines.")
            kind = "break" if (l.rtn_type or "").lower().startswith("break") else "rtn"
            bag_move(session, bag, kind, int(l.pcs or 0),
                     None if _dec(l.weight) == 0 else l.weight,
                     location_id=l.location_id or ret.location_id, mv_date=ret.vr_date,
                     ref_kind="inv_return", ref_id=ret.vr_no, remark=l.remark or "")
            l.particulars, l.size = bag.particulars, bag.size
            l.location_id = l.location_id or ret.location_id or bag.source_location_id
            price, unit = stone_price(session, bag.stone_sku_id)
            l.price, l.price_unit = price, unit
            l.amount = stone_amount(price, unit, int(l.pcs or 0), _dec(l.weight))
        return
    if cls == "metal":
        held = job_metal_held(session, job)
        total = sum((_dec(l.weight) for l in lines), ZERO)
        if total > held + D3:
            raise ProductionError(
                f"Job {job.job_no} holds {held} g of metal - cannot return {total} g."
            )
        for l in lines:
            if not l.metal_id:
                raise ProductionError("Each metal line must name the metal head.")
            metal = session.get(Metal, l.metal_id)
            adjust_stock(session, ret.location_id, "metal", l.metal_id, 0, l.weight,
                         what=metal.name if metal else "metal", kind="return",
                         mv_date=ret.vr_date, job_id=job.id, ref_kind="inv_return",
                         ref_no=ret.vr_no)
        return
    for l in lines:  # mould / finding - counted in pieces
        ref_id = l.mould_id if cls == "mould" else None
        if cls == "mould" and not ref_id:
            raise ProductionError("Each mould line must pick the mould.")
        if cls == "finding" and not l.particulars:
            raise ProductionError("Describe the finding being returned.")
        adjust_stock(session, ret.location_id, cls, ref_id, int(l.pcs or 0), l.weight,
                     size=l.size or "", ref_text=l.particulars if cls == "finding" else "",
                     what=l.particulars or cls, kind="return", mv_date=ret.vr_date,
                     job_id=job.id, ref_kind="inv_return", ref_no=ret.vr_no)


def post_stone_return(session: Session, job: Job, lines: list[dict[str, Any]], *,
                      vr_date: date | None = None, account_id: int | None = None,
                      user_id: int | None = None, remark: str = "") -> InventoryReturn:
    """Rtn To Inv - Stone, as the client walked it (18 Sept §4.2).

    ``lines`` come from the Show Pending list: each names a bag line of the
    job with the pieces / weight going back, Returned or Breakage, and the
    location credited (default: where the stones were picked from). The bag
    goes down; for Returned the location's stock goes up.
    """
    if job is None:
        raise ProductionError("Job No is required - enter the job the stones come back from.")
    keep = [l for l in lines if int(l.get("pcs") or 0) > 0 or _dec(l.get("weight")) > 0]
    if not keep:
        raise ProductionError("Enter the pieces (or weight) being returned on at least one line.")
    ret = InventoryReturn(vr_no=next_number(session, InventoryReturn.vr_no),
                          material_class="stone", job_id=job.id,
                          vr_date=vr_date or date.today(),
                          location_id=int(keep[0].get("location_id") or 0) or None,
                          account_id=account_id, remark=remark or "", user_id=user_id)
    if ret.location_id is None:
        first = session.get(JobBagLine, keep[0]["bag_line_id"])
        ret.location_id = first.source_location_id if first else None
    if ret.location_id is None:
        raise ProductionError("Choose the location the stones go back to.")
    session.add(ret)
    session.flush()
    for n, l in enumerate(keep, start=1):
        session.add(InventoryReturnLine(
            return_id=ret.id, sno=n, bag_line_id=l["bag_line_id"],
            rtn_type=l.get("rtn_type") or "Returned",
            location_id=l.get("location_id") or ret.location_id,
            pcs=int(l.get("pcs") or 0), weight=_dec(l.get("weight")),
            remark=l.get("remark") or "",
        ))
    session.flush()
    session.refresh(ret)
    apply_inventory_return(session, ret)
    return ret


def unapply_stone_return(session: Session, ret: InventoryReturn) -> None:
    """Take a saved Rtn To Inv - Stone back out: the stones go back into the
    job's bag and off the location they were returned to. Refused when the
    location no longer holds them (issued or sold since)."""
    for m in session.scalars(select(JobBagMovement).where(
            JobBagMovement.ref_kind == "inv_return", JobBagMovement.ref_id == ret.vr_no)).all():
        session.delete(m)
    for m in session.scalars(select(StockMovement).where(
            StockMovement.ref_kind == "inv_return", StockMovement.ref_no == ret.vr_no,
            StockMovement.material_class == "stone")).all():
        row = stock_row(session, m.location_id, m.material_class, m.ref_id, m.size, m.ref_text)
        if row is not None:
            row.pcs = int(row.pcs) - int(m.pcs)
            row.weight = (_dec(row.weight) - _dec(m.weight)).quantize(D4)
            if (row.pcs < 0 or _dec(row.weight) < -D3) and int(m.pcs or 0) + _dec(m.weight) > 0:
                loc = session.get(Location, m.location_id)
                raise ProductionError(
                    f"{loc.name if loc else 'The location'} no longer holds the stones of "
                    f"return Vr {ret.vr_no} - they have been issued or sold since. Undo that "
                    "first.")
        session.delete(m)
    session.flush()


def update_stone_return(session: Session, ret: InventoryReturn,
                        lines: dict[int, dict[str, Any]], *, vr_date: date | None = None,
                        remark: str | None = None, account_id: Any = "",
                        user_id: int | None = None) -> InventoryReturn:
    """Edit a saved Rtn To Inv - Stone (19 Nov): per line ({line id: {pcs,
    weight, rtn_type, location_id}}) the new figures; a line set to 0 goes.
    The old postings come out and the voucher posts again."""
    from diagold.db.models import DeletionLog
    before = {"voucher": {c.name: getattr(ret, c.name) for c in ret.__table__.columns},
              "lines": [{c.name: getattr(l, c.name) for c in l.__table__.columns}
                        for l in ret.lines]}
    unapply_stone_return(session, ret)
    for l in list(ret.lines):
        ch = lines.get(l.id)
        if ch is None:
            continue
        l.pcs, l.weight = int(ch.get("pcs") or 0), _dec(ch.get("weight"))
        l.rtn_type = ch.get("rtn_type") or l.rtn_type
        l.location_id = ch.get("location_id") or l.location_id
        if not l.pcs and not _dec(l.weight):
            session.delete(l)
    if vr_date is not None:
        ret.vr_date = vr_date
    if remark is not None:
        ret.remark = remark
    if account_id != "":
        ret.account_id = account_id
    session.flush()
    session.refresh(ret)
    if not ret.lines:
        raise ProductionError("Every line is 0 - delete the voucher instead.")
    ret.location_id = ret.lines[0].location_id or ret.location_id
    apply_inventory_return(session, ret)
    session.add(DeletionLog(user_id=user_id, kind="inv_return_edit",
                            ref=f"Rtn To Inv Vr {ret.vr_no}", reason="edited",
                            before_json=json.dumps(before, default=str)))
    session.flush()
    return ret


def delete_stone_return(session: Session, ret: InventoryReturn, *,
                        user_id: int | None = None, reason: str = "") -> None:
    """Delete a saved Rtn To Inv - Stone: the stones go back into the bag."""
    from diagold.db.models import DeletionLog
    image = {"voucher": {c.name: getattr(ret, c.name) for c in ret.__table__.columns},
             "lines": [{c.name: getattr(l, c.name) for c in l.__table__.columns}
                       for l in ret.lines]}
    unapply_stone_return(session, ret)
    session.add(DeletionLog(user_id=user_id, kind="inv_return",
                            ref=f"Rtn To Inv Vr {ret.vr_no}", reason=reason,
                            before_json=json.dumps(image, default=str)))
    session.delete(ret)
    session.flush()


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------
def stones_in_job_cards(session: Session) -> list[dict[str, Any]]:
    """Report A - across all open jobs: what is still lying in each bag."""
    out = []
    jobs = session.scalars(
        select(Job).where(Job.status.not_in(("complete", "transferred", "cancelled"))).order_by(Job.job_no)
    ).all()
    for job in jobs:
        client = session.get(Account, job.account_id) if job.account_id else None
        sku = session.get(ProductSku, job.product_sku_id) if job.product_sku_id else None
        for row in bag_ledger(session, job):
            bal_pcs, bal_wt = row["bal"]
            if bal_pcs <= 0 and bal_wt <= 0:
                continue
            out.append({
                "job_no": job.job_no, "_job_id": job.id, "sku": sku.sku_code if sku else "",
                "client": client.name if client else "stock",
                "stone": row.line.particulars, "size": row.line.size,
                "type": row.line.s_type, "bal_pcs": bal_pcs, "bal_wt": bal_wt,
            })
    return out


def order_day_book(session: Session, date_from: date, date_to: date,
                   term: str = "") -> list[dict[str, Any]]:
    """Report rows for the Order Day Book - one per order line, with its job."""
    orders = session.scalars(
        select(Order).where(Order.order_date >= date_from, Order.order_date <= date_to)
        .order_by(Order.order_date, Order.order_no)
    ).all()
    jobs = {(j.order_id, j.line_sno): j for j in session.scalars(
        select(Job).where(Job.status != "cancelled"))}
    out = []
    term = (term or "").strip().lower()
    for o in orders:
        client = session.get(Account, o.account_id) if o.account_id else None
        for l in o.lines:
            sku = session.get(ProductSku, l.product_sku_id) if l.product_sku_id else None
            metal = session.get(Metal, l.metal_id) if l.metal_id else None
            job = jobs.get((o.id, l.sno))
            row = {
                "date": o.order_date, "ord_no": o.order_no, "vr_type": "Order",
                "ref_no": o.ref, "particulars": client.name if client else "stock",
                "family": "", "ref": l.c_ref, "metal": metal.name if metal else "",
                "loss_pct": _dec(sku.mt_loss_pct) if sku else ZERO,
                "col": l.colour, "size": l.size, "pcs": l.pcs,
                "gwt_pcs": _dec(l.tot_gross_wt), "del_dt": l.delivery_date or o.delivery_date,
                "job_no": job.job_no if job else "", "job_pcs": job.pcs if job else 0,
                "prod_dt": job.prod_del_date if job else None,
                "priority": l.priority or o.priority, "remark": l.remark or o.remark,
                "sku": sku.sku_code if sku else l.sku_desc,
            }
            if sku and sku.family_id:
                from diagold.db.models import FamilyCategory
                fam = session.get(FamilyCategory, sku.family_id)
                row["family"] = fam.name if fam else ""
            if term and term not in " ".join(str(v) for v in row.values()).lower():
                continue
            out.append(row)
    return out


def job_label(session: Session, job: Job) -> str:
    sku = session.get(ProductSku, job.product_sku_id) if job.product_sku_id else None
    client = session.get(Account, job.account_id) if job.account_id else None
    return " · ".join(p for p in (str(job.job_no), sku.sku_code if sku else "",
                                  client.name if client else "stock") if p)
