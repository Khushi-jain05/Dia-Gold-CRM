"""Stone balances by location and stage (5 Oct §4.10 / §4.13, T-07; TR6).

Stages a stone can be at:
  INV  - loose at a location (the stock ledger, StockMovement);
  JC   - in a job's bag (Job Card), not with a karigar;
  WIP  - out with a karigar on a job step, or set in a piece still being made;
  RDY  - set in a finished piece in ready stock;
  LOS  - broken or lost (bag breakage / transfer loss).

JC and WIP belong to the location the stones were issued from (the bag
line's source location). Groups are the client's three heads - DIAMOND,
POLKI, COLOR STONE - plus OTHER for text no stone master matches.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from diagold.db.models import (Job, JobBagLine, Location, MfgTransferLine, ProductSku, StockItem,
                               StockMovement, StoneSku)
from diagold.services import production

ZERO = Decimal("0")
D3 = Decimal("0.001")
GROUP_COLS = (("DIAMOND", "dia"), ("COLOR STONE", "cs"), ("POLKI", "pol"), ("OTHER", "oth"))
_GKEY = dict(GROUP_COLS)
OPEN_JOBS = ("pending", "mapped", "in_progress", "complete")


def _dec(v: Any) -> Decimal:
    if v in (None, ""):
        return ZERO
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _gkey(group: str) -> str:
    return _GKEY.get((group or "").upper(), "oth")


# Location Wise Stone Balance: which line each ledger movement lands on.
def _line_of(m: StockMovement) -> str:
    rk, kind = m.ref_kind or "", m.kind or ""
    if kind == "opening" or rk == "opening":
        return "opening"
    if rk == "stone_purchase":
        return "purchase"
    if rk in ("bag", "inv_return") and kind == "return":
        return "job_return"
    if kind == "breakage":
        return "breakage"
    if rk == "stone_issue":
        return "issue_job"
    if rk == "stone_sale":
        return "sale"
    if rk in ("stone_approval",):
        return "approval"
    if rk == "stock_transfer":
        return "transfer_in" if _dec(m.weight) > 0 or m.pcs > 0 else "transfer_out"
    return "receipt" if (_dec(m.weight) > 0 or m.pcs > 0) else "other_out"


INWARD_LINES = (("purchase", "Purchase"), ("receipt", "Receipt (stone receipt / approval "
                                                      "or sale return)"),
                ("job_return", "Return From Job"), ("transfer_in", "Transfer In"))
OUTWARD_LINES = (("issue_job", "Issued To Job (used in ready stock / in work)"),
                 ("sale", "Sale"), ("approval", "Approval"), ("transfer_out", "Transfer Out"),
                 ("breakage", "Breakage / Loss"), ("other_out", "Other Out"))


def _hold(line: JobBagLine) -> tuple[tuple[int, Decimal], tuple[int, Decimal]]:
    """(JC, WIP) of one bag line: JC = the bag's balance; WIP = issued to
    karigars less back (with them, or set in the piece being made)."""
    row = production.bag_row(line)
    jc = row["bal"]
    iss, back = row["iss"], row["back"]
    return jc, (iss[0] - back[0], iss[1] - back[1])


def location_stone_balance(session: Session, location_id: int | None, date_from: date,
                           date_to: date) -> list[dict[str, Any]]:
    """Rows Opening, Purchase, Receipt …, Inward Total, Issued To Job …,
    Outward Total, Closing Stock, then Balance Details (Inventory, Job Card,
    WIP, Total) - each with ct and pcs per DIA / CS / POL / OTHER.
    Closing = Opening + Inward - Outward (the loose stones at the location);
    Total = Inventory + Job Card + WIP (the location's stones incl. in work).
    Negative figures are flagged."""
    if not location_id:
        return []
    acc: dict[str, dict[str, list]] = {}

    def add(line: str, g: str, pcs: int, wt: Decimal) -> None:
        a = acc.setdefault(line, {}).setdefault(g, [0, ZERO])
        a[0] += pcs
        a[1] += wt

    for m in session.scalars(select(StockMovement).where(
            StockMovement.material_class == "stone", StockMovement.location_id == location_id,
            StockMovement.mv_date <= date_to)):
        g = _gkey(m.stone_group)
        pcs, wt = int(m.pcs or 0), _dec(m.weight)
        if m.mv_date < date_from or _line_of(m) == "opening":
            add("opening", g, pcs, wt)
            continue
        line = _line_of(m)
        add(line, g, abs(pcs), abs(wt))
    # Balance details: stones issued from here still in work (as on To).
    for bl, job in session.execute(select(JobBagLine, Job).join(Job, JobBagLine.job_id == Job.id)
                                   .where(JobBagLine.source_location_id == location_id,
                                          Job.status.in_(OPEN_JOBS))):
        g = _gkey(production.stone_group_label(session, bl.stone_sku_id, bl.particulars))
        (jp, jw), (wp, ww) = _hold(bl)
        add("d_jc", g, jp, jw)
        add("d_wip", g, wp, ww)

    def tot(lines) -> dict[str, list]:
        out: dict[str, list] = {}
        for ln in lines:
            for g, (p, w) in acc.get(ln, {}).items():
                o = out.setdefault(g, [0, ZERO])
                o[0] += p
                o[1] += w
        return out

    acc["inward"] = tot([k for k, _l in INWARD_LINES])
    acc["outward"] = tot([k for k, _l in OUTWARD_LINES])
    closing: dict[str, list] = {}
    for g in _GKEY.values():
        o = acc.get("opening", {}).get(g, [0, ZERO])
        i = acc["inward"].get(g, [0, ZERO])
        x = acc["outward"].get(g, [0, ZERO])
        closing[g] = [o[0] + i[0] - x[0], o[1] + i[1] - x[1]]
    acc["closing"] = closing
    acc["d_inv"] = closing
    acc["d_total"] = tot(["d_inv", "d_jc", "d_wip"])

    plan = ([("opening", "Opening Stock", "")]
            + [(k, l, "INWARD") for k, l in INWARD_LINES]
            + [("inward", "Inward Total", "total")]
            + [(k, l, "OUTWARD") for k, l in OUTWARD_LINES]
            + [("outward", "Outward Total", "total"), ("closing", "Closing Stock", "total"),
               ("d_inv", "Balance Details: Inventory", "BALANCE DETAILS"),
               ("d_jc", "Job Card", "BALANCE DETAILS"), ("d_wip", "WIP", "BALANCE DETAILS"),
               ("d_total", "Total (location + in work)", "total")])
    rows = []
    for key, label, section in plan:
        vals = acc.get(key, {})
        r: dict[str, Any] = {"line": label, "section": section, "_bold": section == "total"}
        neg = False
        for g in _GKEY.values():
            p, w = vals.get(g, [0, ZERO])
            r[f"{g}_wt"] = w.quantize(D3) if w else None
            r[f"{g}_pcs"] = p or None
            neg = neg or p < 0 or w < 0
        r["_negative"] = neg and key in ("closing", "d_inv", "d_total")
        rows.append(r)
    return rows


# --------------------------------------------------------------------------
# Stone Summary
# --------------------------------------------------------------------------
def stone_summary(session: Session, date_to: date, *, groups_only: bool = False
                  ) -> list[dict[str, Any]]:
    """LOCATION, GROUP, STONE, WHERE (INV / JC / WIP / RDY / LOS), PCS,
    WEIGHT, VALUE - every stone the business owns, by where it is.
    "Groups only" rolls the stones up to DIAMOND / POLKI / COLOR STONE."""
    acc: dict[tuple, list] = {}
    locs: dict[int | None, str] = {}

    def loc(lid):
        if lid not in locs:
            l = session.get(Location, lid) if lid else None
            locs[lid] = l.name if l else "(no location)"
        return locs[lid]

    from diagold.services.rowcache import RowCache
    skus = RowCache(session)

    def stone_name(sku_id, text) -> str:
        k = skus.get(StoneSku, sku_id)
        return ((k.stone or k.sku_code) if k else (text or "")).strip() or "?"

    def add(lid, group, stone, where, pcs, wt, val, ref: tuple | None = None) -> None:
        a = acc.setdefault((loc(lid), group or production.OTHER_GROUP,
                            "" if groups_only else stone, where), [0, ZERO, ZERO, {}])
        a[0] += pcs
        a[1] += wt
        a[2] += val
        if ref is not None:
            # Which jobs / pieces make up a JC / WIP / RDY line (24 Nov: click
            # it for the complete list).
            d = a[3].setdefault(ref, [0, ZERO, ZERO, set()])
            d[0] += pcs
            d[1] += wt
            d[2] += val
            d[3].add(stone)

    for m in session.scalars(select(StockMovement).where(
            StockMovement.material_class == "stone", StockMovement.mv_date <= date_to)):
        add(m.location_id, m.stone_group, stone_name(m.ref_id, m.ref_text), "INV",
            int(m.pcs or 0), _dec(m.weight), _dec(m.value))
        if m.kind == "breakage":
            add(m.location_id, m.stone_group, stone_name(m.ref_id, m.ref_text), "LOS",
                -int(m.pcs or 0), -_dec(m.weight), -_dec(m.value))
    for bl, job in session.execute(select(JobBagLine, Job).join(Job, JobBagLine.job_id == Job.id)
                                   .where(Job.status.in_(OPEN_JOBS))):
        group = production.stone_group_label(session, bl.stone_sku_id, bl.particulars)
        price, unit = production.stone_price(session, bl.stone_sku_id)
        (jp, jw), (wp, ww) = _hold(bl)
        name = stone_name(bl.stone_sku_id, bl.particulars)
        ref = (job.job_no, job.id, job.product_sku.sku_code if job.product_sku else "", None)
        for where, p, w in (("JC", jp, jw), ("WIP", wp, ww)):
            if p or w:
                add(bl.source_location_id, group, name, where, p, w,
                    production.stone_amount(price, unit, p, w), ref)
    for item in session.scalars(select(StockItem).where(StockItem.status == "in_stock")):
        job = session.get(Job, item.job_id) if item.job_id else None
        psku = skus.get(ProductSku, item.product_sku_id) if item.product_sku_id else None
        ref = (job.job_no if job else "", item.job_id, psku.sku_code if psku else "",
               item.stock_no)
        line = session.get(MfgTransferLine, item.line_id) if item.line_id else None
        stones = json.loads(line.stones_json or "[]") if line else []
        for st in stones:
            label = st.get("label") or ""
            group = (st.get("s_type") or "").upper()
            group = {"DIA": "DIAMOND", "CS": "COLOR STONE", "COLOUR STONE": "COLOR STONE"}.get(
                group, group)
            if group not in _GKEY:
                group = production.stone_group_label(session, None, label.rsplit(" ", 1)[0])
            add(item.location_id, group, label.rsplit(" ", 1)[0] if " " in label else label,
                "RDY", int(st.get("pcs") or 0), _dec(st.get("weight")), _dec(st.get("amount")),
                ref)
    order = {"RDY": 0, "INV": 1, "JC": 2, "WIP": 3, "LOS": 4}
    rows = []
    for (l, g, stone, where), (p, w, v, det) in sorted(
            acc.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], order.get(kv[0][3], 9))):
        if not p and not w:
            continue
        rows.append({"location": l, "group": g, "stone": stone, "where": where, "pcs": p,
                     "weight": w.quantize(D3), "value": v.quantize(Decimal("0.01")),
                     "_negative": p < 0 or w < 0,
                     "_jobs": [{"job_no": jn, "_job_id": jid, "sku": sku, "stock_no": sn or "",
                                "stone": ", ".join(sorted(x for x in names if x)),
                                "where": where, "pcs": dp, "weight": dw.quantize(D3),
                                "value": dv.quantize(Decimal("0.01"))}
                               for (jn, jid, sku, sn), (dp, dw, dv, names) in sorted(
                                   det.items(), key=lambda kv: (str(kv[0][0]), kv[0][3] or 0))
                               if dp or dw]})
    return rows


# --------------------------------------------------------------------------
# Metal Summary (5 Oct §4.11, T-08) - beside Metal Analysis, which stays as is
# --------------------------------------------------------------------------
METAL_STAGES = ("INV", "JC", "WIP_PND", "WIP", "WIP_@W")


def metal_summary(session: Session, date_to: date) -> list[dict[str, Any]]:
    """LOCATION, GROUP (GOLD / ALLOY / SILVER), TYPE (M), PURITY, WHERE,
    NETWT, FINE as on the date.

    INV     = the location's closing (Metal Analysis);
    JC      = metal issued from inventory against a job number whose job has
              not reached a karigar yet;
    WIP_PND = a job waiting for its next process (last net weight);
    WIP_@W  = a job step out with a karigar (net weight issued).
    A job's metal belongs to the location its metal came from (F5 / metal
    issue), else "(factory)". WIP (in process) is not told apart from
    WIP_@W here - every step in process is with a karigar."""
    from diagold.db.models import InvVoucher, InvVoucherLine, Metal
    from diagold.services import costing, inventory, registers
    acc: dict[tuple, list] = {}
    metals: dict[int | None, Any] = {}

    def metal_of(mid):
        if mid not in metals:
            metals[mid] = session.get(Metal, mid) if mid else None
        return metals[mid]

    def add(loc_name: str, mid, where: str, wt: Decimal) -> None:
        m = metal_of(mid)
        pf = costing.purity_fraction(m) if m else ZERO
        a = acc.setdefault((loc_name, (m.base_metal if m else "") or "", mid, where),
                           [ZERO, ZERO])
        a[0] += wt
        a[1] += wt * pf

    for r in inventory.metal_analysis(session, date(2000, 1, 1), date_to):
        add(r["location"], r["_metal_id"], "INV", r["closing"])
    # Where each job's metal came from.
    job_loc: dict[int, str] = {}
    for m in session.scalars(select(StockMovement).where(
            StockMovement.material_class == "metal", StockMovement.job_id.is_not(None))):
        if m.job_id not in job_loc:
            l = session.get(Location, m.location_id)
            job_loc[m.job_id] = l.name if l else "(factory)"
    started: set[int] = set()
    for r in registers.wip_register(session, date(2000, 1, 1), date_to):
        job = session.get(Job, r["_job_id"])
        started.add(job.id)
        where = "WIP_@W" if r["type"] == "WIP" else "WIP_PND"
        add(job_loc.get(job.id, "(factory)"), job.metal_id, where, _dec(r["n_wt"]))
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucher.vr_type == "metal_issue", InvVoucher.vr_date <= date_to,
                InvVoucherLine.job_no.is_not(None)))
    for line, v in session.execute(q):
        job = session.scalar(select(Job).where(Job.job_no == line.job_no))
        if job is None or job.id in started or job.status not in ("pending", "mapped"):
            continue
        l = session.get(Location, line.location_id) if line.location_id else None
        add(l.name if l else "(factory)", line.metal_id, "JC", _dec(line.weight))
    order = {w: i for i, w in enumerate(METAL_STAGES)}
    rows = []
    for (loc_name, group, mid, where), (wt, fine) in sorted(
            acc.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1], str(kv[0][2]),
                                         order[kv[0][3]])):
        if not wt:
            continue
        m = metal_of(mid)
        rows.append({"location": loc_name, "group": group, "type": "M",
                     "metal": m.name if m else "?",
                     "purity": (costing.purity_fraction(m) * 1000).quantize(Decimal("0.1"))
                     if m else None, "where": where, "net_wt": wt.quantize(D3),
                     "fine": fine.quantize(D3), "_negative": wt < 0})
    return rows


# -- Raw Material Flow (client's list, 1 Dec 2026, item 1) ----------------------
# "Flow of Raw Material (Metal, Diamond, Polki, Colour stones):
#  Purchase - Uses = Balance (Location wise)".
FLOW_BUCKETS = ("op_entry", "purchase", "issued", "received", "loss", "sale", "transfer",
                "other")
_SALE_KINDS = ("metal_sale", "stone_sale", "stone_approval", "stone_sale_return",
               "stone_approval_return")


def flow_bucket(ref_kind: str, kind: str, weight: Decimal) -> str:
    """Which column of the flow one stock movement belongs to."""
    rk, k = (ref_kind or "").lower(), (kind or "").lower()
    if k == "breakage":
        return "loss"
    if rk in ("opening", "metal_opening") or k == "opening":
        return "op_entry"
    if rk in ("metal_purchase", "stone_purchase"):
        return "purchase"
    if rk in _SALE_KINDS:
        return "sale"
    if rk == "stock_transfer" or k.startswith("transfer"):
        return "transfer"
    if rk in ("metal_issue", "stone_issue"):
        return "issued"
    if rk in ("metal_receipt", "stone_receipt", "inv_return"):
        return "received"
    if rk in ("bag", "job_voucher"):        # a job's bag / F5 metal: out, or back
        return "issued" if weight < 0 else "received"
    return "other"


def raw_material_flow(session: Session, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Per location, per metal and per stone head (DIAMOND / POLKI / COLOR
    STONE): OPENING + purchase - uses = CLOSING over the period.

    OP.ENTRY  opening-stock entries made in the period (system start)
    PURCHASE  metal / stone purchases
    ISSUED    to karigars and jobs (metal / stone issue, job bags, F5)
    RECEIVED  back from them (receipts, returns, F5 return)
    LOSS      broken / lost stones
    SALE      sold or on approval, less returns
    TRANSFER  between locations, + in / - out
    USES      ISSUED - RECEIVED + LOSS + SALE  (what the period used up)
    Metal in grams, stones in carats (and pieces)."""
    from diagold.db.models import Metal
    locs = {l.id: l.name for l in session.scalars(select(Location))}
    metals = {m.id: m.name for m in session.scalars(select(Metal))}
    acc: dict[tuple, dict[str, Decimal]] = {}
    q = select(StockMovement).where(StockMovement.mv_date <= date_to)
    for m in session.scalars(q):
        w = _dec(m.weight)
        if m.material_class == "metal":
            key = (locs.get(m.location_id, "?"), "METAL", metals.get(m.ref_id, "?"), "g")
        else:
            key = (locs.get(m.location_id, "?"), "STONE", (m.stone_group or "OTHER").upper(),
                   "ct")
        a = acc.setdefault(key, {k: ZERO for k in ("opening", "closing", "pcs") + FLOW_BUCKETS})
        a["closing"] += w
        a["pcs"] += Decimal(m.pcs or 0)
        if m.mv_date < date_from:
            a["opening"] += w
        else:
            a[flow_bucket(m.ref_kind, m.kind, w)] += w
    rows = []
    for (loc, typ, mat, unit), a in sorted(acc.items()):
        out = {k: -a[k] for k in ("issued", "loss", "sale")}    # shown as positives
        row = {"location": loc, "type": typ, "material": mat, "unit": unit,
               "head": f"{loc} · {typ} ({unit})",
               "opening": a["opening"], "op_entry": a["op_entry"], "purchase": a["purchase"],
               "issued": out["issued"], "received": a["received"], "loss": out["loss"],
               "sale": out["sale"], "transfer": a["transfer"], "other": a["other"],
               "uses": out["issued"] - a["received"] + out["loss"] + out["sale"],
               "closing": a["closing"],
               "pcs": int(a["pcs"]) if typ == "STONE" else None}
        if not any(row[k] for k in ("opening", "op_entry", "purchase", "issued", "received",
                                    "loss", "sale", "transfer", "other", "closing")):
            continue
        row["_negative"] = a["closing"] < 0
        rows.append(row)
    return rows


# -- Polki average weight chart (client's list, 1 Dec 2026, item 10) -----------
def _size_key(size: str) -> tuple:
    """'K1.5' / '12-14' / '50-55' in their natural order."""
    import re
    m = re.search(r"(\d+(?:\.\d+)?)", size or "")
    return (0, float(m.group(1)), size) if m else (1, 0.0, size or "")


def stone_avg_weight_chart(session: Session, date_from: date, date_to: date,
                           all_groups: bool = False) -> list[dict[str, Any]]:
    """Per stone size: the standard weight per piece (the Stone SKU's Wt/Pcs,
    else Dia Gold's polki chart - services/polki_chart.py) beside the average
    weight per piece actually purchased and issued in the period, and how far
    each is from it. POLKI only unless all_groups."""
    from diagold.services.production import stone_group_label
    cache: dict = {}
    acc: dict[int, dict[str, Decimal]] = {}
    q = select(StockMovement).where(StockMovement.material_class == "stone",
                                    StockMovement.ref_id.is_not(None),
                                    StockMovement.mv_date >= date_from,
                                    StockMovement.mv_date <= date_to)
    for m in session.scalars(q):
        b = flow_bucket(m.ref_kind, m.kind, _dec(m.weight))
        if b not in ("purchase", "op_entry", "issued"):
            continue
        side = "issued" if b == "issued" else "bought"
        a = acc.setdefault(m.ref_id, {k: ZERO for k in ("bought_pcs", "bought_wt",
                                                         "issued_pcs", "issued_wt")})
        a[f"{side}_pcs"] += abs(Decimal(m.pcs or 0))
        a[f"{side}_wt"] += abs(_dec(m.weight))
    from diagold.services import polki_chart as PC
    std_chart = PC.chart(session)
    tol = PC.tolerance(session)
    rows = []
    for sku in session.scalars(select(StoneSku).where(StoneSku.is_active == True)):  # noqa: E712
        group = stone_group_label(session, sku.id, cache=cache)
        if not all_groups and group != "POLKI":
            continue
        a = acc.get(sku.id, {})
        size = sku.size or (sku.sku_code.rsplit(" ", 1)[-1] if " " in sku.sku_code else "")
        # The SKU's own Wt/Pcs when filled in, else Dia Gold's polki chart.
        own = _dec(sku.wt_per_pcs)
        if group == "POLKI":
            std, src = PC.sku_standard(session, sku, size, std_chart, cache)
        else:
            std, src = (PC.Standard(size, own, own, -1), "SKU") if own else (None, "")
        bp, bw = a.get("bought_pcs", ZERO), a.get("bought_wt", ZERO)
        ip, iw = a.get("issued_pcs", ZERO), a.get("issued_wt", ZERO)
        if std is None and not bp and not ip:
            continue
        q4 = Decimal("0.0001")
        b_avg = (bw / bp).quantize(q4) if bp else None
        i_avg = (iw / ip).quantize(q4) if ip else None
        b_diff = std.diff_pct(b_avg) if std else None
        i_diff = std.diff_pct(i_avg) if std else None
        far = any(d is not None and abs(d) > tol for d in (b_diff, i_diff))
        rows.append({
            "group": group, "stone": sku.stone or (sku.sku_code.rsplit(" ", 1)[0]),
            "size": size, "sku": sku.sku_code, "chart": std.text if std else "",
            "chart_from": src,
            "bought_pcs": int(bp), "bought_wt": bw, "bought_avg": b_avg, "bought_diff": b_diff,
            "issued_pcs": int(ip), "issued_wt": iw, "issued_avg": i_avg, "diff_pct": i_diff,
            "_negative": far,
            # The chart's own order (6-8 ... 50-55, KILWAS), then the rest.
            "_order": (group, 0 if std is not None and std.order >= 0 else 1,
                       std.order if std is not None and std.order >= 0 else 0,
                       sku.stone or "", _size_key(size)),
        })
    rows.sort(key=lambda r: r["_order"])
    return rows
