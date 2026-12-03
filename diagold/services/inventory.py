"""Inventory - metal and stone vouchers, their postings, and the ledgers read
from them (28 Sept R1 / R13 / R14, T-01, T-10).

Rules (from the 28 Sept notes):

* Every voucher line posts one stock-ledger row; location and worker balances
  are always the running sum of those rows - never typed.
* Fine weight = weight x the metal's title, stored at posting time.
* Voucher numbers run per voucher type.
* Going below zero at a location is a setting - block, warn or allow - and
  defaults to WARN, because the legacy Metal Analysis already carries
  negative closings (Primary 24KT Gold -1,030.359 g) that migration must
  accept (28 Sept Q6).
* Deleting a voucher reverses its postings and writes a DeletionLog row.

What Load Metal, Issue On Tree, Conversion, Adjustment, Worker Recovery, WIP
Rtn and Bhav Cut do was not explained (C-04); those stay placeholders.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from diagold.db.models import (
    Account,
    AccountEntry,
    DeletionLog,
    InvVoucher,
    InvVoucherLine,
    Job,
    Location,
    MaterialStock,
    Metal,
    StockMovement,
    StoneSku,
)
from diagold.services import costing, production, settings
from diagold.services.production import ProductionError

ZERO = Decimal("0")
D3 = Decimal("0.001")
D4 = Decimal("0.0001")


@dataclass(frozen=True)
class VoucherType:
    key: str
    title: str
    material: str          # metal / stone
    direction: int         # +1 into the location, -1 out of it
    party: str             # what the Account is: supplier / worker
    legacy: str            # VrType as the legacy ledgers print it


VOUCHER_TYPES: dict[str, VoucherType] = {v.key: v for v in (
    VoucherType("metal_purchase", "Metal Purchase", "metal", +1, "supplier", "MP"),
    VoucherType("metal_issue", "Metal Issue Outside / Worker", "metal", -1, "worker", "MI"),
    VoucherType("metal_receipt", "Metal Receipt", "metal", +1, "worker", "MR"),
    VoucherType("stone_purchase", "Stone Purchase", "stone", +1, "supplier", "SP"),
    VoucherType("stone_issue", "Stone Issue Outside / Worker", "stone", -1, "worker", "SI"),
    VoucherType("stone_receipt", "Stone Receipt", "stone", +1, "worker", "SR"),
    # Sale side (2 Oct Session 3 §4.10, T-09): Sale ▸ Metal, Sale ▸ Stone ▸ …
    VoucherType("metal_sale", "Metal Sale", "metal", -1, "customer", "MS"),
    VoucherType("stone_sale", "Stone Sale", "stone", -1, "customer", "SS"),
    VoucherType("stone_approval", "Stone Approval", "stone", -1, "customer", "SA"),
    # Stones sold and brought back by the client (18 Nov): back into the
    # location, Dr Sales Return / Cr the client, knocked off his bills.
    VoucherType("stone_sale_return", "Stone Sale Return", "stone", +1, "customer", "SSR"),
    VoucherType("stone_approval_return", "Stone Approval Return", "stone", +1, "customer",
                "SAR"),
    # Purchase ▸ Opening Stock ▸ Metal (2 Oct §4.5, T-07): metal a location
    # already held when the system started - no party, no accounts.
    VoucherType("metal_opening", "Metal Opening Stock", "metal", +1, "none", "MO"),
    # Inventory > Metal > Adjustment (25 Nov video): the karigar's metal
    # account set right - no stock moves (direction 0). ASSUMPTION to confirm.
    VoucherType("metal_adjustment", "Metal Adjustment", "metal", 0, "worker", "MA"),
)}


def adjustment_weight(line: Any) -> Decimal:
    """A Metal Adjustment line on the karigar's metal account: AdjWt, Wastage
    Wt and Dust, each + when Dr (he owes it), - when Cr (credited to him)."""
    def signed(wt: Any, drcr: Any) -> Decimal:
        w = _dec(wt)
        return -w if (drcr or "Dr").strip().lower().startswith("c") else w
    return (signed(line.weight, line.adj_drcr) + signed(line.wastage_wt, line.wastage_drcr)
            + signed(line.dust_wt, line.dust_drcr))
SALE_TYPES = ("metal_sale", "stone_sale")
SALE_RETURN_TYPES = ("stone_sale_return",)
SALES_LEDGER = "Sales A/c"

NEGATIVE_SETTING = "inventory.negative_stock"
NEGATIVE_MODES = ("block", "warn", "allow")


def _dec(value: Any) -> Decimal:
    if value is None or value == "":
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


def negative_mode(session: Session) -> str:
    """warn / block / allow - Tools > Option > Inventory. Warn by default: the
    client (1 Dec video) wants a warning, and when someone goes on past it the
    stock taken below zero shows to the admin (Negative Stock Alerts)."""
    mode = settings.get_setting(session, NEGATIVE_SETTING, "warn")
    return mode if mode in NEGATIVE_MODES else "warn"


def next_vr_no(session: Session, vr_type: str) -> int:
    from diagold.db.session import number_lock
    number_lock(session, f"inv_vouchers.{vr_type}")
    nos = session.scalars(select(InvVoucher.vr_no).where(InvVoucher.vr_type == vr_type)).all()
    return (max(nos) + 1) if nos else 1


# --------------------------------------------------------------------------
# Line arithmetic
# --------------------------------------------------------------------------
def line_fine(session: Session, metal_id: int | None, weight: Any) -> Decimal:
    metal = session.get(Metal, metal_id) if metal_id else None
    return (costing.fine_metal_weight(metal, weight) if metal else ZERO).quantize(D4)


def line_amount(material: str, pcs: Any, weight: Any, price: Any, unit: str) -> Decimal:
    """Metal: weight x price per gram. Stone: carats (or pieces) x price."""
    qty = _dec(pcs) if (unit or "").lower().startswith("pc") else _dec(weight)
    return (qty * _dec(price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fill_line(session: Session, vr_type: str, row: dict[str, Any]) -> None:
    """Derived columns on one line, recomputed before every save."""
    vt = VOUCHER_TYPES[vr_type]
    if vt.material == "metal":
        row["fine_wt"] = line_fine(session, row.get("metal_id"), row.get("weight"))
        row["unit"] = row.get("unit") or "Gms"
        if vr_type in ("metal_receipt", "metal_issue"):
            pct = _dec(row.get("wastage_pct"))
            if pct and not _dec(row.get("wastage_wt")):
                row["wastage_wt"] = (_dec(row.get("weight")) * pct / 100).quantize(D3)
        row["l_unit"] = row.get("l_unit") or "Gms"
        row["l_amount"] = line_amount("metal", row.get("pcs"), row.get("weight"),
                                      row.get("l_price"), row["l_unit"])
    else:
        row["unit"] = row.get("unit") or "Cts"
        pcs = int(row.get("pcs") or 0)
        row["wt_per_pcs"] = (_dec(row.get("weight")) / pcs).quantize(Decimal("0.0001")) \
            if pcs else ZERO
        sku = session.get(StoneSku, row.get("stone_sku_id")) if row.get("stone_sku_id") else None
        if sku is not None:
            row["size"] = row.get("size") or sku.size or ""
            row["s_type"] = row.get("s_type") or sku.stone_type or ""
            if not _dec(row.get("price")):
                # Selling and approval are at the sale price; everything else at cost.
                row["price"] = (_dec(sku.sale_price) or _dec(sku.cost_price)) \
                    if vt.party == "customer" else (_dec(sku.cost_price) or _dec(sku.sale_price))
    row["amount"] = line_amount(vt.material, row.get("pcs"), row.get("weight"),
                                row.get("price"), row.get("unit") or "")


def check_lines(session: Session, vr_type: str, account_id: int | None,
                rows: list[dict[str, Any]]) -> str | None:
    """A sentence to refuse the save with, or None."""
    vt = VOUCHER_TYPES[vr_type]
    if not account_id and vt.party != "none":
        return f"Choose the {'supplier' if vt.party == 'supplier' else 'customer' if vt.party == 'customer' else 'worker / party'}."
    real = [r for r in rows if _dec(r.get("weight")) or int(r.get("pcs") or 0)
            or (vr_type == "metal_adjustment"
                and (_dec(r.get("wastage_wt")) or _dec(r.get("dust_wt"))))]
    if not real:
        return "Enter at least one line with a weight (or pieces)."
    for n, r in enumerate(real, start=1):
        if _dec(r.get("weight")) < 0 or int(r.get("pcs") or 0) < 0:
            return f"Line {n}: weight and pieces cannot be negative."
        if not r.get("location_id"):
            return f"Line {n}: choose the location."
        if vt.material == "metal" and not r.get("metal_id"):
            return f"Line {n}: choose the metal."
        if vt.material == "stone" and not (r.get("stone_sku_id") or r.get("particulars")):
            return f"Line {n}: choose the stone SKU (or describe the stone)."
    return None


def shortfalls(session: Session, vr_type: str, rows: list[dict[str, Any]],
               is_opening: bool = False) -> list[str]:
    """Lines that would take a location below zero."""
    vt = VOUCHER_TYPES[vr_type]
    if vt.direction >= 0 or is_opening:
        return []
    need: dict[tuple, list[Any]] = {}
    for r in rows:
        if not r.get("location_id"):
            continue
        ref = r.get("metal_id") if vt.material == "metal" else r.get("stone_sku_id")
        size = "" if vt.material == "metal" else (r.get("size") or "")
        text = "" if ref else (r.get("particulars") or "")
        key = (r["location_id"], ref, size, text)
        acc = need.setdefault(key, [0, ZERO])
        acc[0] += int(r.get("pcs") or 0)
        acc[1] += _dec(r.get("weight"))
    out = []
    for (loc_id, ref, size, text), (pcs, wt) in need.items():
        have_pcs, have_wt = production.stock_balance(session, loc_id, vt.material, ref, size, text)
        if wt > have_wt or (vt.material == "stone" and pcs > have_pcs):
            loc = session.get(Location, loc_id)
            name = (session.get(Metal, ref).name if vt.material == "metal" and ref else
                    session.get(StoneSku, ref).sku_code if ref else text)
            out.append(f"{loc.name if loc else '?'} holds {have_wt} of {name}; this takes "
                       f"{wt} - it goes to {have_wt - wt}.")
    return out


# --------------------------------------------------------------------------
# Posting
# --------------------------------------------------------------------------
def post_voucher(session: Session, v: InvVoucher) -> None:
    """Post a saved voucher's lines to the stock ledger."""
    vt = VOUCHER_TYPES[v.vr_type]
    mode = negative_mode(session)
    short = shortfalls(session, v.vr_type, [
        {"location_id": l.location_id, "metal_id": l.metal_id, "stone_sku_id": l.stone_sku_id,
         "size": l.size, "particulars": l.particulars, "pcs": l.pcs, "weight": l.weight}
        for l in v.lines], v.is_opening)
    if short and mode == "block":
        raise ProductionError("Not enough stock:\n" + "\n".join(short))
    if vt.direction == 0:
        return          # an adjustment of the karigar's account: no stock moves
    if v.is_opening and vt.direction < 0:
        # ASSUMPTION: an Opening issue records what a karigar already held when
        # the system started - no location is reduced (28 Sept C-04).
        return
    for l in v.lines:
        wt, pcs = _dec(l.weight), int(l.pcs or 0)
        if not wt and not pcs:
            continue
        ref = l.metal_id if vt.material == "metal" else l.stone_sku_id
        sku = session.get(StoneSku, l.stone_sku_id) if l.stone_sku_id else None
        size = "" if vt.material == "metal" else (l.size or (sku.size if sku else "") or "")
        production.adjust_stock(
            session, l.location_id, vt.material, ref, vt.direction * pcs, vt.direction * wt,
            size=size, ref_text="" if ref else (l.particulars or ""),
            what=l.particulars or "", kind="inward" if vt.direction > 0 else "outward",
            mv_date=v.vr_date, ref_kind=v.vr_type, ref_no=v.vr_no, remark=l.remark or "",
            allow_negative=mode != "block", account_id=v.account_id,
            fine_wt=vt.direction * _dec(l.fine_wt),
            value=(vt.direction * _dec(l.amount)) if _dec(l.amount) else None,
        )
    post_accounts(session, v)


PURCHASE_LEDGER = "Purchase A/c"


def post_accounts(session: Session, v: InvVoucher) -> None:
    """The accounting a voucher posts, for its total: a purchase is Dr
    Purchase A/c, Cr the supplier (28 Sept §4.12); a metal / stone sale is Dr
    the customer, Cr Sales A/c (2 Oct TR5) - and, in Cash mode, settled at
    once (5 Oct T-04). Issues, receipts and approvals move stock only."""
    from diagold.services import accounts
    sale = v.vr_type in SALE_TYPES
    if v.vr_type in SALE_RETURN_TYPES:
        _post_sale_return(session, v)
        return
    if not (v.vr_type.endswith("_purchase") or sale):
        return
    total = sum((_dec(l.amount) + _dec(l.l_amount) for l in v.lines),
                ZERO).quantize(Decimal("0.01"))
    if not total or not v.account_id:
        return
    vt = VOUCHER_TYPES[v.vr_type]
    text = f"{vt.title} Vr {v.vr_no}" + (f" · Ref {v.ref_no}" if v.ref_no else "")
    mode = v.mode or "Bill"
    if sale:
        accounts.post(session, on=v.vr_date, ref_kind=v.vr_type, ref_no=v.vr_no, narration=text,
                      dr=v.account_id, cr=accounts.nominal(session, SALES_LEDGER).id,
                      amount=total, mode=mode)
        # Cash-mode or not, the party owes it until the Receipt (16 Nov).
    else:
        accounts.post(session, on=v.vr_date, ref_kind=v.vr_type, ref_no=v.vr_no, narration=text,
                      dr=accounts.nominal(session, PURCHASE_LEDGER).id, cr=v.account_id,
                      amount=total, mode=mode)


def _post_sale_return(session: Session, v: InvVoucher) -> None:
    """Stone Sale Return: Dr Sales Return A/c, Cr the client; the amount
    knocks off his open bills, oldest first (as a Ready Stock Sale Return)."""
    from diagold.services import accounts
    from diagold.services.sales import SALES_RETURN_LEDGER
    total = sum((_dec(l.amount) for l in v.lines), ZERO).quantize(Decimal("0.01"))
    if not total or not v.account_id:
        return
    vt = VOUCHER_TYPES[v.vr_type]
    text = f"{vt.title} Vr {v.vr_no}" + (f" · Ref {v.ref_no}" if v.ref_no else "")
    accounts.post(session, on=v.vr_date, ref_kind=v.vr_type, ref_no=v.vr_no, narration=text,
                  dr=accounts.nominal(session, SALES_RETURN_LEDGER).id, cr=v.account_id,
                  amount=total, mode=v.mode or "Bill")
    accounts.allocate(session, party_id=v.account_id, side="receivable",
                      source_kind=v.vr_type, source_no=v.vr_no, amount=total, on=v.vr_date)


def post_entry(session: Session, *, on: date, amount: Decimal, ref_kind: str, ref_no: int,
               narration: str, debit_ledger: str = "", debit_account_id: int | None = None,
               credit_ledger: str = "", credit_account_id: int | None = None,
               mode: str = "") -> None:
    """One double entry: Dr one side, Cr the other, for ``amount``. A side is
    a party Account or a nominal ledger by name (Sales A/c, Cash …), which is
    an Account too (5 Oct T-01)."""
    from diagold.services import accounts
    dr = debit_account_id or accounts.nominal(session, debit_ledger).id
    cr = credit_account_id or accounts.nominal(session, credit_ledger).id
    accounts.post(session, on=on, ref_kind=ref_kind, ref_no=ref_no, narration=narration,
                  dr=dr, cr=cr, amount=amount, mode=mode)


def remove_entries(session: Session, ref_kind: str, ref_no: int) -> None:
    from diagold.services import accounts
    for e in session.scalars(select(AccountEntry).where(
            AccountEntry.ref_kind == ref_kind, AccountEntry.ref_no == ref_no)).all():
        session.delete(e)
    accounts.remove_allocations(session, ref_kind, ref_no)
    session.flush()


def _vr_code(ref_kind: str) -> str:
    if ref_kind in VOUCHER_TYPES:
        return VOUCHER_TYPES[ref_kind].legacy
    from diagold.services import sales
    if ref_kind in sales.READY_TYPES:
        return sales.READY_TYPES[ref_kind].code
    return ref_kind


def backfill_wt_per_pcs(session: Session) -> int:
    """Wt/Pcs on stone lines saved before the column existed."""
    n = 0
    for l in session.scalars(select(InvVoucherLine).where(
            InvVoucherLine.stone_sku_id.is_not(None) | (InvVoucherLine.particulars != ""),
            InvVoucherLine.pcs > 0, InvVoucherLine.wt_per_pcs == 0)):
        l.wt_per_pcs = (_dec(l.weight) / int(l.pcs)).quantize(Decimal("0.0001"))
        n += 1
    return n


def backfill_accounts(session: Session) -> int:
    """Post the accounting of purchases saved before it was posted. Safe to
    run every start: a voucher that already has its entries is skipped."""
    done = {(k, n) for k, n in session.execute(
        select(AccountEntry.ref_kind, AccountEntry.ref_no))}
    n = 0
    for v in session.scalars(select(InvVoucher).where(
            InvVoucher.vr_type.in_(("metal_purchase", "stone_purchase") + SALE_TYPES))):
        if (v.vr_type, v.vr_no) not in done:
            post_accounts(session, v)
            n += 1
    return n


def account_ledger(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Account Ledger: every accounting entry with a running balance per
    ledger (Dr positive, Cr negative); entries before the From date make up
    each ledger's opening."""
    rows, bal = [], {}
    q = select(AccountEntry).where(AccountEntry.entry_date <= date_to).order_by(
        AccountEntry.entry_date, AccountEntry.id)
    for e in session.scalars(q):
        name = e.ledger
        if e.account_id:
            acct = session.get(Account, e.account_id)
            name = acct.name if acct else name
        b = bal.get(name, ZERO) + _dec(e.debit) - _dec(e.credit)
        bal[name] = b
        if e.entry_date < date_from:
            continue
        rows.append({"ledger": name, "date": e.entry_date,
                     "vrtype": _vr_code(e.ref_kind),
                     "vrno": e.ref_no, "narration": e.narration,
                     "debit": _dec(e.debit) or None, "credit": _dec(e.credit) or None,
                     "balance": abs(b), "drcr": "Dr" if b >= 0 else "Cr"})
    rows.sort(key=lambda r: (r["ledger"].lower(), r["date"]))
    return rows


def metal_to_job_step(session: Session, voucher: Any, location_id: int, metal_id: int,
                      weight: Any, pcs: int = 0) -> None:
    """F5 on an issue voucher (28 Sept §4.4 / T-03): metal handed out with a
    job step, taken from a location's stock and booked to the karigar."""
    wt = _dec(weight)
    if wt <= 0:
        return
    if not location_id or not metal_id:
        raise ProductionError("F5 Metal: choose the location and the metal.")
    short = shortfalls(session, "metal_issue", [{"location_id": location_id,
                                                 "metal_id": metal_id, "weight": wt}])
    if short and negative_mode(session) == "block":
        raise ProductionError("Not enough stock:\n" + "\n".join(short))
    production.adjust_stock(
        session, location_id, "metal", metal_id, -int(pcs or 0), -wt, kind="outward",
        mv_date=voucher.vr_date, job_id=voucher.job_id, ref_kind="job_voucher",
        ref_no=voucher.vr_no, allow_negative=negative_mode(session) != "block",
        account_id=voucher.worker_id, fine_wt=-line_fine(session, metal_id, wt),
        remark="metal with a job step (F5)")


def metal_from_job_step(session: Session, voucher: Any, location_id: int, metal_id: int,
                        weight: Any, pcs: int = 0) -> None:
    """F5 on a receive voucher (24 Nov): metal the karigar hands back with
    the step, into a location's stock and off his metal balance."""
    wt = _dec(weight)
    if wt <= 0:
        return
    if not location_id or not metal_id:
        raise ProductionError("F5 Metal: choose the location and the metal.")
    production.adjust_stock(
        session, location_id, "metal", metal_id, int(pcs or 0), wt, kind="inward",
        mv_date=voucher.vr_date, job_id=voucher.job_id, ref_kind="job_voucher",
        ref_no=voucher.vr_no, account_id=voucher.worker_id,
        fine_wt=line_fine(session, metal_id, wt), remark="metal back with a job step (F5)")


def _reverse_postings(session: Session, v: InvVoucher, what: str) -> None:
    """Take a saved voucher's stock movements and account entries back out."""
    from diagold.services import accounts
    vt = VOUCHER_TYPES[v.vr_type]
    if accounts.bill_has_allocations(session, v.vr_type, v.vr_no):
        raise ProductionError(f"{vt.title} {v.vr_no} has receipts / payments knocked off "
                              f"against it - delete those first, then {what} it.")
    remove_entries(session, v.vr_type, v.vr_no)
    moves = session.scalars(select(StockMovement).where(
        StockMovement.ref_kind == v.vr_type, StockMovement.ref_no == v.vr_no)).all()
    for m in moves:
        row = production.stock_row(session, m.location_id, m.material_class, m.ref_id,
                                   m.size, m.ref_text)
        if row is not None:
            row.pcs = int(row.pcs) - int(m.pcs)
            row.weight = (_dec(row.weight) - _dec(m.weight)).quantize(D4)
            if vt.direction > 0 and (row.pcs < 0 or _dec(row.weight) < 0) \
                    and negative_mode(session) == "block":
                raise ProductionError(
                    f"{vt.title} {v.vr_no} cannot be {what}d - what it brought in has "
                    "already gone out again.")
        session.delete(m)
    for e in session.scalars(select(AccountEntry).where(
            AccountEntry.ref_kind == v.vr_type, AccountEntry.ref_no == v.vr_no)).all():
        session.delete(e)
    session.flush()


def repost_voucher(session: Session, v: InvVoucher, *, user_id: int | None = None) -> None:
    """Edit (19 Oct meeting, item 5): a saved voucher changed - its old stock
    movements and account entries come out and the voucher posts again from
    its new lines. A first save simply posts."""
    had = session.scalar(select(StockMovement.id).where(
        StockMovement.ref_kind == v.vr_type, StockMovement.ref_no == v.vr_no).limit(1)) or \
        session.scalar(select(AccountEntry.id).where(
            AccountEntry.ref_kind == v.vr_type, AccountEntry.ref_no == v.vr_no).limit(1))
    if had:
        _reverse_postings(session, v, "edit")
        session.add(DeletionLog(user_id=user_id, kind=v.vr_type, reason="edited",
                                ref=f"{VOUCHER_TYPES[v.vr_type].title} {v.vr_no}",
                                before_json="{}"))
    post_voucher(session, v)


def delete_voucher(session: Session, v: InvVoucher, *, user_id: int | None = None) -> None:
    """Reverse a voucher's postings and keep the whole voucher in the log."""
    vt = VOUCHER_TYPES[v.vr_type]
    _reverse_postings(session, v, "delete")

    def image(obj) -> dict[str, Any]:
        return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}

    session.add(DeletionLog(
        user_id=user_id, kind=v.vr_type, ref=f"{vt.title} {v.vr_no}",
        before_json=json.dumps({"voucher": image(v), "lines": [image(l) for l in v.lines]},
                               default=str)))
    session.flush()


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------
def metal_analysis(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Location x metal: opening / inward / outward / closing weight, fine and
    base (GOLD / ALLOY), as the legacy Metal Analysis (28 Sept §4.14)."""
    acc: dict[tuple[int, int | None], dict[str, Decimal]] = {}
    for m in session.scalars(select(StockMovement).where(
            StockMovement.material_class == "metal", StockMovement.mv_date <= date_to)):
        a = acc.setdefault((m.location_id, m.ref_id), {k: ZERO for k in (
            "opening", "inward", "outward", "fine")})
        w = _dec(m.weight)
        if m.mv_date < date_from or m.kind == "opening":
            a["opening"] += w
        elif w >= 0:
            a["inward"] += w
        else:
            a["outward"] += -w
        a["fine"] += _dec(m.fine_wt)
    rows = []
    for (loc_id, metal_id), a in acc.items():
        loc = session.get(Location, loc_id)
        metal = session.get(Metal, metal_id) if metal_id else None
        closing = a["opening"] + a["inward"] - a["outward"]
        rows.append({
            "location": loc.name if loc else "?", "_location_id": loc_id,
            "_metal_id": metal_id, "type": "Actual", "metal": metal.name if metal else "?",
            "title": (costing.purity_fraction(metal) * 1000).quantize(Decimal("0.1"))
            if metal else ZERO,
            "opening": a["opening"].quantize(D3), "inward": a["inward"].quantize(D3),
            "outward": a["outward"].quantize(D3), "closing": closing.quantize(D3),
            "fine": a["fine"].quantize(D3), "base": (metal.base_metal if metal else "") or "",
            "_negative": closing < 0,
        })
    rows.sort(key=lambda r: (r["location"].lower(), r["metal"].lower()))
    return rows


def location_ledger(session: Session, location_id: int, material: str, ref_id: int | None,
                    date_from: date, date_to: date) -> list[dict[str, Any]]:
    """One location's movements of one metal (or stone), with running closing."""
    q = (select(StockMovement)
         .where(StockMovement.location_id == location_id,
                StockMovement.material_class == material,
                StockMovement.mv_date <= date_to)
         .order_by(StockMovement.mv_date, StockMovement.id))
    if ref_id:
        q = q.where(StockMovement.ref_id == ref_id)
    bal, rows, opened = ZERO, [], False
    for m in session.scalars(q):
        w = _dec(m.weight)
        if m.mv_date < date_from:
            bal += w
            continue
        if not opened:
            rows.append({"date": None, "vrno": "", "vrtype": "OPENING", "particulars": "",
                         "job_no": "", "inward": None, "outward": None, "closing": bal})
            opened = True
        bal += w
        acct = session.get(Account, m.account_id) if m.account_id else None
        vt = VOUCHER_TYPES.get(m.ref_kind)
        if m.ref_kind == "job_voucher":
            # F5 metal with a job step: F5 out to the karigar, F5-R back (24 Nov).
            vrtype = "F5-R" if w > 0 else "F5"
        else:
            vrtype = vt.legacy if vt else (m.ref_kind or m.kind).upper()
        job = session.get(Job, m.job_id) if m.job_id else None
        rows.append({
            "date": m.mv_date, "vrno": m.ref_no or "", "vrtype": vrtype,
            "particulars": acct.name if acct else (m.remark or ""),
            "job_no": job.job_no if job else "", "_job_id": m.job_id,
            "inward": w if w > 0 else None, "outward": -w if w < 0 else None,
            "closing": bal.quantize(D3),
        })
    return rows


def worker_balances(session: Session, date_to: date) -> list[dict[str, Any]]:
    """Worker Balance (Metal) from Inventory: issued to each karigar less
    received back and wastage allowed, in weight and fine, per metal."""
    acc: dict[tuple[int, int], dict[str, Decimal]] = {}
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_type.in_(("metal_issue", "metal_receipt", "metal_adjustment")),
                InvVoucher.vr_date <= date_to))
    for line, v in session.execute(q):
        if not v.account_id or not line.metal_id:
            continue
        a = acc.setdefault((v.account_id, line.metal_id), {k: ZERO for k in (
            "issued", "received", "wastage", "fine")})
        w = _dec(line.weight)
        if v.vr_type == "metal_adjustment":
            adj = adjustment_weight(line)
            a["issued" if adj >= 0 else "received"] += abs(adj)
            a["fine"] += line_fine(session, line.metal_id, adj)
        elif v.vr_type == "metal_issue":
            # Wastage on an issue goes on the karigar too (25 Nov).
            a["issued"] += w + _dec(line.wastage_wt)
            metal = session.get(Metal, line.metal_id)
            a["fine"] += _dec(line.fine_wt) + costing.fine_metal_weight(metal, line.wastage_wt)
        else:
            a["received"] += w
            a["wastage"] += _dec(line.wastage_wt)
            metal = session.get(Metal, line.metal_id)
            a["fine"] -= _dec(line.fine_wt) + costing.fine_metal_weight(metal, line.wastage_wt)
    rows = []
    for (acct_id, metal_id), a in acc.items():
        acct = session.get(Account, acct_id)
        metal = session.get(Metal, metal_id)
        bal = a["issued"] - a["received"] - a["wastage"]
        rows.append({"worker": acct.name if acct else "?", "metal": metal.name if metal else "?",
                     "issued": a["issued"].quantize(D3), "received": a["received"].quantize(D3),
                     "wastage": a["wastage"].quantize(D3), "balance": bal.quantize(D3),
                     "fine": a["fine"].quantize(D3), "_negative": bal < 0})
    rows.sort(key=lambda r: (r["worker"].lower(), r["metal"].lower()))
    return rows


def check_balance(session: Session, account_id: int | None,
                  on_date: date | None = None) -> dict[str, Any]:
    """Check Bal on Metal Issue (28 Sept §4.12): before issuing, what the
    karigar already holds - the Worker Metal Ledger closing and, per metal,
    the Inventory issue / receipt balance - and what each location has in
    stock to issue from."""
    on_date = on_date or date.today()
    acct = session.get(Account, account_id) if account_id else None
    wt = fine = ZERO
    per_metal = []
    if acct is not None:
        wt, fine = production.worker_metal_balance(session, acct.id, on_date)
        per_metal = [r for r in worker_balances(session, on_date) if r["worker"] == acct.name]
    stock = []
    for row in session.scalars(select(MaterialStock).where(
            MaterialStock.material_class == "metal", MaterialStock.weight != 0)):
        loc = session.get(Location, row.location_id)
        metal = session.get(Metal, row.ref_id) if row.ref_id else None
        stock.append({"location": loc.name if loc else "?",
                      "metal": metal.name if metal else row.ref_text,
                      "weight": _dec(row.weight).quantize(D3),
                      "fine": line_fine(session, row.ref_id, row.weight).quantize(D3),
                      "_negative": _dec(row.weight) < 0})
    stock.sort(key=lambda r: (r["location"].lower(), r["metal"].lower()))
    return {"worker": acct.name if acct else "", "bal_wt": wt, "bal_fine": fine,
            "per_metal": per_metal, "stock": stock}


def stone_outstanding(session: Session, account_id: int | None = None) -> list[dict[str, Any]]:
    """Show O/S on Stone Receipt (28 Sept §4.11): stones issued outside / to a
    worker and not yet received back, per account, location, stone and size -
    what the receipt can bring in."""
    acc: dict[tuple, dict[str, Any]] = {}
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_type.in_(("stone_issue", "stone_receipt"))))
    if account_id:
        q = q.where(InvVoucher.account_id == account_id)
    for line, v in session.execute(q):
        if not v.account_id:
            continue
        key = (v.account_id, line.location_id, line.stone_sku_id, line.particulars or "",
               line.size or "")
        a = acc.setdefault(key, {"pcs": 0, "weight": ZERO, "price": ZERO, "unit": "Cts",
                                 "s_type": ""})
        sign = 1 if v.vr_type == "stone_issue" else -1
        a["pcs"] += sign * int(line.pcs or 0)
        a["weight"] += sign * _dec(line.weight)
        if sign > 0:
            a["price"], a["unit"] = _dec(line.price), line.unit or "Cts"
            a["s_type"] = line.s_type or a["s_type"]
    rows = []
    for (acct_id, loc_id, sku_id, part, size), a in acc.items():
        if a["pcs"] <= 0 and a["weight"] <= 0:
            continue
        acct = session.get(Account, acct_id)
        loc = session.get(Location, loc_id) if loc_id else None
        sku = session.get(StoneSku, sku_id) if sku_id else None
        rows.append({"account_id": acct_id, "account": acct.name if acct else "?",
                     "location_id": loc_id, "location": loc.name if loc else "",
                     "stone_sku_id": sku_id, "stone": sku.sku_code if sku else part,
                     "particulars": part, "size": size, "pcs": a["pcs"],
                     "weight": a["weight"].quantize(D3), "price": a["price"],
                     "unit": a["unit"], "s_type": a["s_type"]})
    rows.sort(key=lambda r: (r["account"].lower(), r["stone"].lower(), r["size"]))
    return rows


def sold_stones(session: Session, account_id: int | None,
                exclude_vr_no: int | None = None) -> list[dict[str, Any]]:
    """Sold Stones on Stone Sale Return (23 Nov, as Ready Stock Sale Return's
    Sold Pieces): per Stone Sale line to this client, what is still with him -
    the sale less what came back on earlier returns (taken off the oldest
    sale first, per stone / size). ``exclude_vr_no`` leaves out the return
    being edited."""
    if not account_id:
        return []
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.account_id == account_id,
                InvVoucher.vr_type.in_(("stone_sale", "stone_sale_return")))
         .order_by(InvVoucher.vr_date, InvVoucher.vr_no, InvVoucherLine.sno))
    sales: list[dict[str, Any]] = []
    back: dict[tuple, list[Any]] = {}
    for line, v in session.execute(q):
        key = (line.stone_sku_id, (line.particulars or "") if not line.stone_sku_id else "",
               line.size or "")
        if v.vr_type == "stone_sale_return":
            if exclude_vr_no is not None and v.vr_no == exclude_vr_no:
                continue
            b = back.setdefault(key, [0, ZERO])
            b[0] += int(line.pcs or 0)
            b[1] += _dec(line.weight)
            continue
        loc = session.get(Location, line.location_id) if line.location_id else None
        sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
        sales.append({"_key": key, "vr_no": v.vr_no, "vr_date": v.vr_date,
                      "location_id": line.location_id, "location": loc.name if loc else "",
                      "stone_sku_id": line.stone_sku_id,
                      "stone": sku.sku_code if sku else (line.particulars or ""),
                      "particulars": line.particulars or "", "size": line.size or "",
                      "sold_pcs": int(line.pcs or 0), "sold_wt": _dec(line.weight),
                      "price": _dec(line.price), "unit": line.unit or "Cts",
                      "s_type": line.s_type or "", "lot_no": line.lot_no or ""})
    rows = []
    for r in sales:
        b = back.setdefault(r["_key"], [0, ZERO])
        take_p, take_w = min(b[0], r["sold_pcs"]), min(b[1], r["sold_wt"])
        b[0] -= take_p
        b[1] -= take_w
        r["ret_pcs"], r["ret_wt"] = take_p, take_w.quantize(D3)
        r["pcs"], r["weight"] = r["sold_pcs"] - take_p, (r["sold_wt"] - take_w).quantize(D3)
        if r["pcs"] > 0 or r["weight"] > 0:
            r["sold_wt"] = r["sold_wt"].quantize(D3)
            rows.append(r)
    return rows


def check_sold_back(session: Session, account_id: int | None, rows: list[dict[str, Any]],
                    exclude_vr_no: int | None = None) -> str | None:
    """A Stone Sale Return takes back only what was sold to this client and
    not yet returned (as a Ready Stock Sale Return takes only pieces sold to
    that account)."""
    have: dict[tuple, list[Any]] = {}
    for r in sold_stones(session, account_id, exclude_vr_no):
        h = have.setdefault(r["_key"], [0, ZERO])
        h[0] += r["pcs"]
        h[1] += r["weight"]
    want: dict[tuple, list[Any]] = {}
    for r in rows:
        if not (_dec(r.get("weight")) or int(r.get("pcs") or 0)):
            continue
        sku_id = r.get("stone_sku_id")
        key = (sku_id, (r.get("particulars") or "") if not sku_id else "", r.get("size") or "")
        w = want.setdefault(key, [0, ZERO])
        w[0] += int(r.get("pcs") or 0)
        w[1] += _dec(r.get("weight"))
    for key, (pcs, wt) in want.items():
        h = have.get(key, [0, ZERO])
        if pcs > h[0] or wt > h[1]:
            sku = session.get(StoneSku, key[0]) if key[0] else None
            name = (sku.sku_code if sku else key[1]) + (f" {key[2]}" if key[2] else "")
            return (f"{name}: only {h[0]} pcs / {h[1]:.3f} ct sold to this client is still "
                    f"with him - a return cannot take back {pcs} pcs / {wt:.3f} ct. "
                    "Sold Stones lists what can come back.")
    return None


def day_book(session: Session, date_from: date, date_to: date,
             material: str | None = None) -> list[dict[str, Any]]:
    """Every Inventory voucher line in the period."""
    rows = []
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_date >= date_from, InvVoucher.vr_date <= date_to)
         .order_by(InvVoucher.vr_date, InvVoucher.vr_type, InvVoucher.vr_no,
                   InvVoucherLine.sno))
    for line, v in session.execute(q):
        vt = VOUCHER_TYPES.get(v.vr_type)
        if vt is None or (material and vt.material != material):
            continue
        acct = session.get(Account, v.account_id) if v.account_id else None
        loc = session.get(Location, line.location_id) if line.location_id else None
        if vt.material == "metal":
            metal = session.get(Metal, line.metal_id) if line.metal_id else None
            item = metal.name if metal else ""
        else:
            sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
            item = (sku.sku_code if sku else line.particulars) or ""
        rows.append({
            "date": v.vr_date, "vrtype": vt.legacy, "voucher": vt.title, "vrno": v.vr_no,
            "account": acct.name if acct else "", "location": loc.name if loc else "",
            "item": item, "size": line.size, "pcs": line.pcs, "weight": _dec(line.weight),
            "fine": _dec(line.fine_wt), "price": _dec(line.price), "amount": _dec(line.amount),
            "wastage": _dec(line.wastage_wt) or None,
        })
    return rows


# --------------------------------------------------------------------------
# Sale-side registers (2 Oct §4.10, T-09)
# --------------------------------------------------------------------------
def _lines(session: Session, date_from: date, date_to: date, types: tuple[str, ...]):
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_type.in_(types), InvVoucher.vr_date >= date_from,
                InvVoucher.vr_date <= date_to)
         .order_by(InvVoucher.vr_date, InvVoucher.vr_no, InvVoucherLine.sno))
    return session.execute(q)


def metal_sale_register(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    rows = []
    for line, v in _lines(session, date_from, date_to, ("metal_sale",)):
        acct = session.get(Account, v.account_id) if v.account_id else None
        loc = session.get(Location, line.location_id) if line.location_id else None
        metal = session.get(Metal, line.metal_id) if line.metal_id else None
        rows.append({"date": v.vr_date, "vrno": v.vr_no, "ref_no": v.ref_no,
                     "particulars": acct.name if acct else "", "location": loc.name if loc else "",
                     "metal": metal.name if metal else "", "col": line.colour, "pcs": line.pcs,
                     "weight": _dec(line.weight), "fine": _dec(line.fine_wt),
                     "curr": v.currency_code, "price": _dec(line.price), "unit": line.unit,
                     "amount": _dec(line.amount)})
    return rows


def stone_register(session: Session, date_from: date, date_to: date,
                   types: tuple[str, ...]) -> list[dict[str, Any]]:
    """Stone Sale Register / Stone Approval Register: DATE, VRNO, REFNO,
    PARTICULARS, LOCATION, SSKU, SIZE, LOTNO, PCS, WEIGHT, CURR, PRICE, UNIT,
    AMOUNT."""
    rows = []
    for line, v in _lines(session, date_from, date_to, types):
        acct = session.get(Account, v.account_id) if v.account_id else None
        loc = session.get(Location, line.location_id) if line.location_id else None
        sku = session.get(StoneSku, line.stone_sku_id) if line.stone_sku_id else None
        sign = -1 if v.vr_type in SALE_RETURN_TYPES else 1     # a return takes off
        rows.append({"date": v.vr_date, "vrno": v.vr_no, "vrtype": VOUCHER_TYPES[v.vr_type].legacy,
                     "ref_no": v.ref_no, "particulars": acct.name if acct else "",
                     "location": loc.name if loc else "",
                     "ssku": (sku.sku_code if sku else line.particulars) or "",
                     "size": line.size, "lot_no": line.lot_no, "pcs": sign * (line.pcs or 0),
                     "weight": sign * _dec(line.weight), "curr": v.currency_code,
                     "price": _dec(line.price), "unit": line.unit,
                     "amount": sign * _dec(line.amount)})
    return rows


def stone_approval_analysis(session: Session, date_from: date,
                            date_to: date) -> list[dict[str, Any]]:
    """Per party and stone: sent on approval, returned, balance still out."""
    acc: dict[tuple, dict[str, Any]] = {}
    for line, v in _lines(session, date(2000, 1, 1), date_to,
                          ("stone_approval", "stone_approval_return")):
        key = (v.account_id, line.stone_sku_id, line.particulars or "", line.size or "")
        a = acc.setdefault(key, {"out_pcs": 0, "out_wt": ZERO, "ret_pcs": 0, "ret_wt": ZERO,
                                 "price": ZERO, "unit": line.unit})
        if v.vr_type == "stone_approval":
            a["out_pcs"] += int(line.pcs or 0)
            a["out_wt"] += _dec(line.weight)
            a["price"] = _dec(line.price)
        else:
            a["ret_pcs"] += int(line.pcs or 0)
            a["ret_wt"] += _dec(line.weight)
    rows = []
    for (acct_id, sku_id, part, size), a in acc.items():
        acct = session.get(Account, acct_id) if acct_id else None
        sku = session.get(StoneSku, sku_id) if sku_id else None
        bal_pcs, bal_wt = a["out_pcs"] - a["ret_pcs"], a["out_wt"] - a["ret_wt"]
        rows.append({"particulars": acct.name if acct else "",
                     "ssku": (sku.sku_code if sku else part) or "", "size": size,
                     "out_pcs": a["out_pcs"], "out_wt": a["out_wt"], "ret_pcs": a["ret_pcs"],
                     "ret_wt": a["ret_wt"], "bal_pcs": bal_pcs, "bal_wt": bal_wt,
                     "price": a["price"], "unit": a["unit"],
                     "bal_amount": line_amount("stone", bal_pcs, bal_wt, a["price"],
                                               a["unit"] or "")})
    rows.sort(key=lambda r: (r["particulars"].lower(), r["ssku"].lower()))
    return rows
