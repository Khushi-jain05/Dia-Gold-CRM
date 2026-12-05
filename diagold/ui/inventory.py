"""Inventory ▸ Metal and Inventory ▸ Stone (28 Sept §4.11-4.12, T-01).

Each is a submenu of the top menu, like the legacy sub-menu; every voucher
opens in its own tab. Purchase, Issue Outside / Worker and
Receipt are built on one voucher table (see services.inventory); Stone ▸
Issue On Job Card is the Production-Planning screen itself. Items the client
has not yet explained (Issue On Tree, Conversion, Bhav Cut …, C-04) open a
page that says so rather than guessing.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from diagold.db.models import Account, InvVoucher, InvVoucherLine, Location, Metal, StoneSku
from diagold.services import inventory as INV
from diagold.ui.crud import ChildSpec, CrudSpec, CrudWidget, Field

_account_label = lambda a: f"{a.code} - {a.name}"          # noqa: E731
_location_label = lambda l: f"{l.code} - {l.name}"         # noqa: E731
_metal_label = lambda m: f"{m.code} - {m.name}".strip(" -")  # noqa: E731
_stone_label = lambda s: s.sku_code                        # noqa: E731


def _dec(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal("0")


def _summary(material: str):
    def fn(rows: list[dict]) -> str:
        wt = sum((_dec(r.get("weight")) for r in rows), Decimal("0"))
        amt = sum((_dec(r.get("pcs") if (r.get("unit") or "").lower().startswith("pc")
                        else r.get("weight")) * _dec(r.get("price")) for r in rows),
                  Decimal("0"))
        pcs = sum(int(r.get("pcs") or 0) for r in rows)
        unit = "g" if material == "metal" else "ct"
        lab = sum((_dec(r.get("pcs") if (r.get("l_unit") or "").lower().startswith("pc")
                        else r.get("weight")) * _dec(r.get("l_price")) for r in rows),
                  Decimal("0"))
        return (f"{len(rows)} line(s) · {pcs} pcs · {wt:.3f} {unit} · amount {amt:,.2f}"
                + (f" · labour {lab:,.2f} · total {amt + lab:,.2f}" if lab else ""))
    return fn


def _fill_weight_amount(grid, row: int, _value) -> None:
    """Amount follows weight x price while typing (recomputed on save too)."""
    unit = (grid.cell_value(row, "unit") or "").lower()
    qty = grid.cell_value(row, "pcs") if unit.startswith("pc") else grid.cell_value(row, "weight")
    grid.set_cell_value(row, "amount", _dec(qty) * _dec(grid.cell_value(row, "price")))


def _fill_amounts(grid, row: int, value) -> None:
    _fill_weight_amount(grid, row, value)
    if grid.cell_value(row, "l_price") is not None:
        _fill_labour_amount(grid, row, value)
    if grid.cell_value(row, "wastage_pct") is not None:
        _fill_wastage(grid, row, value)


def _fill_wastage(grid, row: int, _value) -> None:
    """Wastage Wt = Weight x Wastage % / 100 as it is typed (25 Nov: 40 g at
    0.800 % = 0.320); a Wastage Wt typed over it stays until either changes."""
    pct = _dec(grid.cell_value(row, "wastage_pct"))
    wt = _dec(grid.cell_value(row, "weight"))
    grid.set_cell_value(row, "wastage_wt", (wt * pct / 100).quantize(Decimal("0.001")))


def _fill_labour_amount(grid, row: int, _value) -> None:
    """L Amount = LPrice x weight (or x pcs when L Unit is Pcs)."""
    unit = (grid.cell_value(row, "l_unit") or "").lower()
    qty = grid.cell_value(row, "pcs") if unit.startswith("pc") else grid.cell_value(row, "weight")
    grid.set_cell_value(row, "l_amount", _dec(qty) * _dec(grid.cell_value(row, "l_price")))


def voucher_spec(vr_type: str) -> CrudSpec:
    vt = INV.VOUCHER_TYPES[vr_type]
    metal = vt.material == "metal"

    def prepare(values: dict, children: dict, session) -> None:
        if not values.get("vr_no"):
            values["vr_no"] = INV.next_vr_no(session, vr_type)
        for n, r in enumerate(children.get("lines", []), start=1):
            r["sno"] = n
            INV.fill_line(session, vr_type, r)

    def validate(values: dict, children: dict) -> str | None:
        from diagold.db.session import SessionLocal
        with SessionLocal() as s:
            err = INV.check_lines(s, vr_type, values.get("account_id"),
                                  children.get("lines", []))
            if err is None and vr_type == "stone_sale_return":
                err = INV.check_sold_back(s, values.get("account_id"),
                                          children.get("lines", []),
                                          values.get("vr_no") or None)
            return err

    def warn(values: dict, children: dict, session) -> str | None:
        msgs = []
        short = INV.shortfalls(session, vr_type, children.get("lines", []),
                               bool(values.get("is_opening")))
        if short and INV.negative_mode(session) == "warn":
            msgs.append("This takes stock below zero:\n" + "\n".join(short))
        if vr_type in ("stone_purchase", "stone_issue"):
            # Polki weight per piece against their chart (5 Dec).
            from diagold.services import polki_chart as PC
            far = PC.warning(session, children.get("lines", []))
            if far:
                msgs.append(far)
        return "\n\n".join(msgs) or None

    def saved(v, _children, session) -> None:
        # A new voucher posts; an edited one takes its old postings out first.
        INV.repost_voucher(session, v)

    def before_delete(v, session) -> None:
        INV.delete_voucher(session, v)

    line_fields = [
        Field("sno", "SNo", type="int", default=1),
        Field("location_id", "Location", type="fk", fk_model=Location,
              fk_label=_location_label),
        Field("mt_type", "Type", type="choice", choices=["Actual"], default="Actual"),
    ]
    if vr_type == "metal_adjustment":
        # As the legacy Metal Adjustment (25 Nov video): Location, MtType,
        # Metal, Color, AdjWt Dr/Cr, Wastage Wt Dr/Cr, Dust Dr/Cr, IssWt,
        # RcvdWt, Price Unit, JobNo, Remark.
        drcr = ["Dr", "Cr"]
        line_fields += [
            Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label),
            Field("colour", "Color", type="choice", choices=["Y", "W", "R", ""], default="Y"),
            Field("weight", "AdjWt", type="float", decimals=3),
            Field("adj_drcr", "Dr/Cr", type="choice", choices=drcr, default="Dr"),
            Field("wastage_wt", "Wastage Wt", type="float", decimals=3),
            Field("wastage_drcr", "Dr/Cr ", type="choice", choices=drcr, default="Dr"),
            Field("dust_wt", "Dust", type="float", decimals=3),
            Field("dust_drcr", "Dr/Cr  ", type="choice", choices=drcr, default="Dr"),
            Field("iss_wt", "IssWt", type="float", decimals=3),
            Field("rcvd_wt", "RcvdWt", type="float", decimals=3),
            Field("price", "Price", type="float", decimals=2),
            Field("unit", "Unit", type="choice", choices=["Gms"], default="Gms"),
            Field("job_no", "JobNo", type="int"),
        ]
    elif metal:
        line_fields += [
            Field("metal_id", "Metal", type="fk", fk_model=Metal, fk_label=_metal_label),
            Field("colour", "Colour", type="choice", choices=["Y", "W", "R", ""], default="Y"),
            Field("pcs", "Pcs", type="int"),
            Field("weight", "Weight (g)", type="float", decimals=3,
                  on_change=_fill_amounts),
            Field("fine_wt", "Fine", type="float", decimals=3, readonly=True),
            Field("price", "Price", type="float", decimals=2, on_change=_fill_weight_amount),
            Field("unit", "Unit", type="choice", choices=["Gms"], default="Gms"),
            Field("amount", "Amount", type="float", decimals=2, readonly=True),
        ]
        if vt.party in ("supplier", "customer"):
            line_fields += [
                Field("l_price", "LPrice", type="float", decimals=2,
                      on_change=_fill_labour_amount),
                Field("l_unit", "L Unit", type="choice", choices=["Gms", "Pcs"], default="Gms"),
                Field("l_amount", "L Amount", type="float", decimals=2, readonly=True),
            ]
        if vr_type in ("metal_receipt", "metal_issue"):
            # Wastage on a receipt comes off the karigar's metal account, on
            # an issue it goes on it (25 Nov).
            line_fields += [
                Field("wastage_pct", "Wastage %", type="float", decimals=3,
                      on_change=_fill_wastage),
                Field("wastage_wt", "Wastage Wt", type="float", decimals=3),
            ]
        if vr_type == "metal_issue":
            line_fields += [Field("job_no", "Job No", type="int")]
    else:
        line_fields += [
            # SSKU = the stone's name, Size = its sizes (5 Nov T-01).
            Field("stone_sku_id", "SSKU", type="stone_sku", fk_model=StoneSku),
            Field("size", "Size", type="stone_size"),
            Field("particulars", "Particulars"),
            Field("pcs", "Pcs", type="int", on_change=_fill_weight_amount),
            Field("weight", "Weight (ct)", type="float", decimals=3,
                  on_change=_fill_weight_amount),
            Field("wt_per_pcs", "Wt/Pcs", type="float", decimals=4, readonly=True),
            Field("price", "Price", type="float", decimals=2, on_change=_fill_weight_amount),
            Field("unit", "Per", type="choice", choices=["Cts", "Pcs"], default="Cts"),
            Field("amount", "Amount", type="float", decimals=2, readonly=True),
            Field("s_type", "S Type"),
            Field("lot_no", "Lot No"),
        ]
        if vr_type == "stone_issue":
            line_fields += [Field("job_no", "JobNo", type="int")]
    line_fields += [Field("remark", "Remark")]

    head = [
        Field("vr_no", "Vr No", type="int", readonly=True),
        Field("vr_date", "Date", type="date", default=date.today, required=True),
    ]
    if vt.party != "none":
        head.append(Field("account_id", "Supplier" if vt.party == "supplier" else
                          "Account (customer)" if vt.party == "customer" else "Account (worker)",
                          type="fk", fk_model=Account, fk_label=_account_label, required=True))
    head.append(Field("ref_no", "Ref No"))
    if vr_type in ("metal_sale", "stone_sale"):
        head += [Field("mode", "Mode", type="choice", choices=["Bill", "Cash"], default="Bill",
                       help_text="Cash settles at once (never a bill outstanding); Bill is "
                                 "on credit (5 Oct T-04).")]
    if vt.party in ("supplier", "customer"):
        head += [Field("currency_code", "Currency", type="choice",
                       choices=["INR", "USD", "AED", "EUR"], default="INR", in_list=False),
                 Field("salesperson", "Salesperson", in_list=False),
                 Field("place_of_supply", "Place of Supply", in_list=False)]
    if vr_type == "metal_adjustment":
        head += [Field("is_opening", "Opening", type="bool", default=False, in_list=False),
                 Field("touch_xray", "Touch / X-Ray", type="bool", default=False,
                       in_list=False)]
    if vr_type in ("metal_issue", "stone_issue"):
        head += [Field("is_opening", "Opening", type="bool", default=False, in_list=False,
                       help_text="The karigar already held this when the system started - "
                                 "no location is reduced (assumption, 28 Sept C-04)."),
                 Field("touch_xray", "Touch / X-Ray", type="bool", default=False,
                       in_list=False),
                 Field("create_os", "Create Outstanding Issue For Cert"
                       if vr_type == "stone_issue" else "Create O/S", type="bool",
                       default=False, in_list=False,
                       help_text="Recorded; what it does is to be explained (2 Oct Q7).")]
        if vr_type == "stone_issue":
            head += [Field("worker_adjustment", "Worker Adjustment", type="bool", default=False,
                           in_list=False,
                           help_text="Recorded; what it does is to be explained (2 Oct Q7).")]
    if vr_type in ("metal_receipt", "stone_receipt"):
        head += [Field("department", "Department", in_list=False),
                 Field("recovery", "Recovery Vr", type="bool", default=False, in_list=False),
                 Field("recovery_adj", "Recovery Adj. Vr", type="bool", default=False,
                       in_list=False)]
    head += [
        Field("remark", "Narration", in_list=False),
        Field("lines", "Lines", type="child",
              help_text=("Dr puts the weight on the karigar's metal account, Cr takes it "
                         "off; no stock moves (to be confirmed)." if vt.direction == 0 else
                         "Each line leaves its Location." if vt.direction < 0 else
                         "Each line comes into its Location.")
              + (" Fine = weight × the metal's title, worked out on save."
                 if metal else (" Price defaults to the Stone SKU's sale price."
                                if vt.party == "customer"
                                else " Price defaults to the Stone SKU's cost price."))
              + (" Wastage Wt = Weight x Wastage % - it comes off the karigar's metal "
                 "account." if vr_type == "metal_receipt" else
                 " Wastage Wt = Weight x Wastage % - it goes on the karigar's metal "
                 "account." if vr_type == "metal_issue" else ""),
              child=ChildSpec(model=InvVoucherLine, fk_attr="voucher_id", order_by="sno",
                              summary=_summary(vt.material), height=200,
                              row_template={"mt_type": "Actual",
                                            "unit": "Gms" if metal else "Cts"},
                              carry=("location_id",), fields=line_fields)),
    ]
    def print_voucher(widget, selected) -> None:
        """Print the selected voucher to PDF (28 Sept T-01: every voucher prints)."""
        from PySide6.QtWidgets import QMessageBox

        from diagold.db.session import SessionLocal
        from diagold.services import documents
        if selected is None:
            QMessageBox.information(widget, "Print", "Select a voucher first.")
            return
        with SessionLocal() as s:
            v = s.get(InvVoucher, selected.id)
            acct = s.get(Account, v.account_id) if v.account_id else None
            rows = []
            for l in v.lines:
                loc = s.get(Location, l.location_id) if l.location_id else None
                item = (s.get(Metal, l.metal_id).name if l.metal_id else
                        s.get(StoneSku, l.stone_sku_id).sku_code if l.stone_sku_id
                        else l.particulars)
                rows.append(f"<tr><td>{l.sno}</td><td>{loc.name if loc else ''}</td>"
                            f"<td>{item}</td><td>{l.size or ''}</td><td align=right>{l.pcs}</td>"
                            f"<td align=right>{_dec(l.weight):.3f}</td>"
                            f"<td align=right>{_dec(l.fine_wt):.3f}</td>"
                            f"<td align=right>{_dec(l.price):,.2f}</td>"
                            f"<td align=right>{_dec(l.amount):,.2f}</td></tr>")
            html = (f"<h2>{vt.title} — Vr {v.vr_no}</h2>"
                    f"<p>Date {v.vr_date:%d-%m-%Y} · {acct.name if acct else ''}"
                    f"{' · Ref ' + v.ref_no if v.ref_no else ''}</p>"
                    "<table border=1 cellspacing=0 cellpadding=4><tr><th>#</th><th>Location"
                    "</th><th>Item</th><th>Size</th><th>Pcs</th><th>Weight</th><th>Fine</th>"
                    "<th>Price</th><th>Amount</th></tr>" + "".join(rows) + "</table>"
                    f"<p>{v.remark or ''}</p>")
            from diagold.services import admin as ADM
            html += ADM.declaration_html(s, vr_type)
            path = documents.PRINT_DIR / f"{vr_type}_{v.vr_no}.pdf"
        documents.to_pdf(html, path)
        QMessageBox.information(widget, "Print", f"Saved {path}")

    def attach_doc(widget, selected) -> None:
        """Attach Doc (legacy purchase header): bills and slips kept with the voucher."""
        from PySide6.QtWidgets import QMessageBox

        from diagold.ui.attachments import AttachDocDialog
        if selected is None:
            QMessageBox.information(widget, "Attach Doc", "Select a saved voucher first.")
            return
        AttachDocDialog(vr_type, selected.vr_no, f"{vt.title} Vr {selected.vr_no}",
                        parent=widget).exec()

    def account_info(widget, selected) -> None:
        """Account Information (2 Oct TR5): the Dr / Cr the voucher posted."""
        from PySide6.QtWidgets import QMessageBox
        from sqlalchemy import select

        from diagold.db.models import AccountEntry
        from diagold.db.session import SessionLocal
        if selected is None:
            QMessageBox.information(widget, "Account Information", "Select a voucher first.")
            return
        with SessionLocal() as s:
            rows = s.scalars(select(AccountEntry).where(AccountEntry.ref_kind == vr_type,
                                                        AccountEntry.ref_no == selected.vr_no))
            text = "\n".join(f"{'Dr' if e.debit else 'Cr'}  {e.ledger}   "
                              f"{_dec(e.debit or e.credit):,.2f}" for e in rows)
        QMessageBox.information(widget, f"Account Information — {vt.title} Vr {selected.vr_no}",
                                text or "This voucher moves stock only - it posts no accounts.")

    buttons = [("Print", print_voucher), ("Attach Doc", attach_doc),
               ("Account Information", account_info)]
    if vr_type in ("metal_issue", "metal_adjustment"):
        buttons.insert(0, ("Check Bal", lambda w, sel: CheckBalDialog(
            sel.account_id if sel is not None else None, w).exec()))
    if vr_type == "metal_adjustment":
        buttons += [("Register", lambda w, _s: _open_metal_register(w))]
    if vr_type == "stone_receipt":
        buttons.insert(0, ("Show O/S", _show_stone_os))
    if vr_type == "stone_issue":
        # The legacy Stone Issue actions (2 Oct §4.6).
        buttons[0:0] = [("Read Cert/Lot", lambda w, _s: _read_lot(w)),
                        ("Stone Import", lambda w, _s: _stone_import(w))]
        buttons += [("DC Print", lambda w, sel: _dc_print(w, sel, vt.title)),
                    ("Tag", lambda w, sel: _stone_tags(w, sel)),
                    ("Register", lambda w, _s: _open_register(w))]
    return CrudSpec(
        key=f"inventory.{vr_type}", title=vt.title, model=InvVoucher, fields=head,
        extra_buttons=buttons, side_list=True,
        order_by="-vr_no", date_field="vr_date", search_hint="Search by ref, narration…",
        editable=True, before_save=prepare, after_save=saved, validate=validate,
        warn=warn, before_delete=before_delete, fixed={"vr_type": vr_type},
        form_width=1180, singular_title=vt.title,
        form_buttons=([("Sold Stones", _sold_stones)] if vr_type == "stone_sale_return"
                      else [("Bal.Wt / Use Wt / Loss%", _bal_use_loss)]
                      if vr_type == "metal_adjustment" else []),
    )


def _sold_stones(dialog, editor) -> None:
    """Sold Stones (23 Nov): as Ready Stock Sale Return's Sold Pieces - the
    client first, then tick what comes back from the stones sold to him."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QLineEdit,
                                   QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

    from diagold.db.session import SessionLocal
    box = dialog.editors.get("account_id")
    account_id = box.currentData() if box is not None else None
    if not account_id:
        QMessageBox.information(dialog, "Sold Stones", "Choose the account first.")
        return
    vr = dialog.editors.get("vr_no")
    try:
        vr_no = int(vr.text() if hasattr(vr, "text") else vr.value()) if vr is not None else None
    except (TypeError, ValueError):
        vr_no = None
    with SessionLocal() as s:
        # Stones already on this return count as taken back.
        rows = INV.sold_stones(s, account_id, vr_no or None)
    on_form: dict[tuple, list] = {}
    for r in editor.rows():
        k = (r.get("stone_sku_id"), (r.get("particulars") or "") if not r.get("stone_sku_id")
             else "", r.get("size") or "")
        a = on_form.setdefault(k, [0, _dec(0)])
        a[0] += int(r.get("pcs") or 0)
        a[1] += _dec(r.get("weight"))
    for r in rows:
        a = on_form.get(r["_key"])
        if a:
            tp, tw = min(a[0], r["pcs"]), min(a[1], r["weight"])
            a[0] -= tp
            a[1] -= tw
            r["pcs"], r["weight"] = r["pcs"] - tp, r["weight"] - tw
    rows = [r for r in rows if r["pcs"] > 0 or r["weight"] > 0]
    cols = [("vr_no", "Sale Vr"), ("vr_date", "Date"), ("location", "Location"),
            ("stone", "SSKU"), ("size", "Size"), ("lot_no", "Lot No"), ("s_type", "S Type"),
            ("sold_pcs", "Sold Pcs"), ("sold_wt", "Sold Wt"), ("ret_pcs", "Rtn Pcs"),
            ("ret_wt", "Rtn Wt"), ("pcs", "Bal Pcs"), ("weight", "Bal Wt"),
            ("price", "Price"), ("unit", "Per")]
    dlg = QDialog(dialog)
    dlg.setWindowTitle("Sold Stones - stones sold to this account")
    dlg.setMinimumSize(1000, 460)
    lay = QVBoxLayout(dlg)
    find = QLineEdit()
    find.setPlaceholderText("Search stone, size, lot, Vr No…")
    lay.addWidget(find)
    grid = QTableWidget(len(rows), len(cols) + 1)
    grid.setHorizontalHeaderLabels([""] + [h for _k, h in cols])
    grid.verticalHeader().setVisible(False)
    grid.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    for r, row in enumerate(rows):
        tick = QTableWidgetItem("")
        tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        tick.setCheckState(Qt.CheckState.Unchecked)
        grid.setItem(r, 0, tick)
        for c, (k, _h) in enumerate(cols, start=1):
            v = row.get(k)
            text = v.strftime("%d-%m-%Y") if hasattr(v, "strftime") else (
                f"{v:,.2f}" if k == "price" else "" if v is None else str(v))
            it = QTableWidgetItem(text)
            if k in ("sold_pcs", "sold_wt", "ret_pcs", "ret_wt", "pcs", "weight", "price"):
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.setItem(r, c, it)
    grid.resizeColumnsToContents()
    grid.cellDoubleClicked.connect(lambda r, _c: grid.item(r, 0).setCheckState(
        Qt.CheckState.Unchecked if grid.item(r, 0).checkState() == Qt.CheckState.Checked
        else Qt.CheckState.Checked))

    def _filter(text: str) -> None:
        t = text.strip().lower()
        for r in range(grid.rowCount()):
            hay = " ".join(grid.item(r, c).text() for c in range(1, grid.columnCount()))
            grid.setRowHidden(r, bool(t) and t not in hay.lower())
    find.textChanged.connect(_filter)
    lay.addWidget(grid, 1)
    note = QLabel(f"{len(rows)} line(s) still with the client - tick what comes back; "
                  "the balance comes in, change the pcs / weight on the line if less."
                  if rows else "Nothing sold to this account is still with him.")
    note.setObjectName("Muted")
    lay.addWidget(note)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                          | QDialogButtonBox.StandardButton.Cancel)
    tick_all = bb.addButton("Tick All", QDialogButtonBox.ButtonRole.ActionRole)
    tick_all.clicked.connect(lambda: [grid.item(r, 0).setCheckState(Qt.CheckState.Checked)
                                      for r in range(grid.rowCount())
                                      if not grid.isRowHidden(r)])
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return
    # Rows with nothing typed in them make way for the picked lines.
    blank = [r for r in editor.rows() if not (r.get("stone_sku_id") or r.get("particulars")
                                              or r.get("pcs") or _dec(r.get("weight")))]
    if blank and len(blank) == len(editor.rows()):
        editor.set_rows([])
    for r, row in enumerate(rows):
        if grid.item(r, 0).checkState() != Qt.CheckState.Checked:
            continue
        pcs, wt = row["pcs"], row["weight"]
        editor.add_row({
            "location_id": row["location_id"], "mt_type": "Actual",
            "stone_sku_id": row["stone_sku_id"], "size": row["size"],
            "particulars": row["particulars"], "pcs": pcs, "weight": wt,
            "wt_per_pcs": (wt / pcs).quantize(_dec("0.0001")) if pcs else 0,
            "price": row["price"], "unit": row["unit"],
            "amount": INV.line_amount("stone", pcs, wt, row["price"], row["unit"]),
            "s_type": row["s_type"], "lot_no": row["lot_no"],
            "remark": f"Sale Vr {row['vr_no']}"})


def _lot_line(session, lot: str) -> dict | None:
    """The stone a lot / certificate number came in as - the latest purchase or
    receipt line carrying it - as a line for an issue."""
    from sqlalchemy import select
    q = (select(InvVoucherLine, InvVoucher).join(InvVoucher)
         .where(InvVoucherLine.lot_no == lot,
                InvVoucher.vr_type.in_(("stone_purchase", "stone_receipt",
                                        "stone_approval_return")))
         .order_by(InvVoucher.vr_date.desc(), InvVoucher.id.desc()))
    got = session.execute(q).first()
    if got is None:
        return None
    line, _v = got
    return {"location_id": line.location_id, "mt_type": "Actual",
            "stone_sku_id": line.stone_sku_id, "particulars": line.particulars,
            "size": line.size, "pcs": line.pcs, "weight": line.weight, "price": line.price,
            "unit": line.unit, "s_type": line.s_type, "lot_no": lot,
            "amount": INV.line_amount("stone", line.pcs, line.weight, line.price, line.unit)}


def _read_lot(widget) -> None:
    """Read Cert/Lot Here: scan one or more lot / certificate numbers; a new
    Stone Issue opens with a line for each, as it came in."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from diagold.db.session import SessionLocal
    text, ok = QInputDialog.getMultiLineText(
        widget, "Read Cert/Lot", "Scan or type the cert / lot numbers, one per line:")
    if not ok or not text.strip():
        return
    lines, missing = [], []
    with SessionLocal() as s:
        for n, lot in enumerate([t.strip() for t in text.splitlines() if t.strip()], start=1):
            ln = _lot_line(s, lot)
            if ln is None:
                missing.append(lot)
            else:
                lines.append({**ln, "sno": n})
    if missing:
        QMessageBox.information(widget, "Read Cert/Lot",
                                "Not found (no stone came in with it):\n" + "\n".join(missing))
    if lines:
        widget.new_with({"lines": lines})


def _stone_import(widget) -> None:
    """Stone Import: a CSV / Excel sheet of lines - SSKU, Size, Pcs, Weight,
    Price, Lot No, Location, JobNo (header names as on the grid) - opens as a
    new Stone Issue to check and save."""
    import csv

    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from sqlalchemy import select

    from diagold.db.session import SessionLocal
    path, _ = QFileDialog.getOpenFileName(widget, "Stone Import", "",
                                          "Sheets (*.csv *.xlsx);;All files (*)")
    if not path:
        return
    rows: list[dict] = []
    if path.lower().endswith(".xlsx"):
        from openpyxl import load_workbook
        ws = load_workbook(path, read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        heads = [str(h or "").strip().lower() for h in next(it, [])]
        rows = [dict(zip(heads, r)) for r in it]
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            rows = [{(k or "").strip().lower(): v for k, v in r.items()}
                    for r in csv.DictReader(fh)]
    lines, bad = [], []
    with SessionLocal() as s:
        skus = {k.sku_code.lower(): k for k in s.scalars(select(StoneSku))}
        locs = {l.name.lower(): l.id for l in s.scalars(select(Location))}
        for n, r in enumerate(rows, start=1):
            code = str(r.get("ssku") or r.get("sku") or "").strip()
            sku = skus.get(code.lower())
            if not code:
                continue
            if sku is None:
                bad.append(f"row {n}: SSKU {code} is not on the Stone SKU master")
                continue
            pcs = int(float(r.get("pcs") or 0))
            wt = Decimal(str(r.get("weight") or r.get("wt") or 0))
            price = Decimal(str(r.get("price") or sku.cost_price or 0))
            loc = locs.get(str(r.get("location") or "Primary").strip().lower())
            lines.append({"sno": len(lines) + 1, "location_id": loc, "mt_type": "Actual",
                          "stone_sku_id": sku.id, "size": str(r.get("size") or sku.size or ""),
                          "pcs": pcs, "weight": wt, "price": price, "unit": "Cts",
                          "lot_no": str(r.get("lot no") or r.get("lotno") or r.get("lot") or ""),
                          "job_no": int(float(r["jobno"])) if r.get("jobno") else None,
                          "amount": INV.line_amount("stone", pcs, wt, price, "Cts")})
    if bad:
        QMessageBox.information(widget, "Stone Import", "Skipped:\n" + "\n".join(bad))
    if lines:
        widget.new_with({"lines": lines})


def _dc_print(widget, selected, title: str) -> None:
    """DC Print: the delivery challan - stones and weights, no prices."""
    from PySide6.QtWidgets import QMessageBox

    from diagold.db.session import SessionLocal
    from diagold.services import documents
    if selected is None:
        QMessageBox.information(widget, "DC Print", "Select a voucher first.")
        return
    with SessionLocal() as s:
        v = s.get(InvVoucher, selected.id)
        acct = s.get(Account, v.account_id) if v.account_id else None
        rows = "".join(
            f"<tr><td>{l.sno}</td><td>{(s.get(StoneSku, l.stone_sku_id).sku_code if l.stone_sku_id else l.particulars)}</td>"
            f"<td>{l.size or ''}</td><td>{l.lot_no or ''}</td><td align=right>{l.pcs}</td>"
            f"<td align=right>{_dec(l.weight):.3f}</td><td>{l.job_no or ''}</td></tr>"
            for l in v.lines)
        html = (f"<h2>Delivery Challan — {title} Vr {v.vr_no}</h2>"
                f"<p>Date {v.vr_date:%d-%m-%Y} · To {acct.name if acct else ''}</p>"
                "<table border=1 cellspacing=0 cellpadding=4 width=100%><tr><th>#</th>"
                "<th>SSKU</th><th>Size</th><th>Lot</th><th>Pcs</th><th>Weight (ct)</th>"
                "<th>JobNo</th></tr>" + rows + "</table><br><br><p>Received by: ____________</p>")
        path = documents.PRINT_DIR / f"dc_{v.vr_type}_{v.vr_no}.pdf"
    documents.to_pdf(html, path)
    QMessageBox.information(widget, "DC Print", f"Saved {path}")


def _stone_tags(widget, selected) -> None:
    """Tag: a packet tag per line - SSKU, size, lot, pcs, weight, the party."""
    from PySide6.QtWidgets import QMessageBox

    from diagold.db.session import SessionLocal
    from diagold.services import documents
    if selected is None:
        QMessageBox.information(widget, "Tag", "Select a voucher first.")
        return
    with SessionLocal() as s:
        v = s.get(InvVoucher, selected.id)
        acct = s.get(Account, v.account_id) if v.account_id else None
        cells = "".join(
            "<td style='border:1px dashed #888;padding:6px' width=33%>"
            f"<b>{(s.get(StoneSku, l.stone_sku_id).sku_code if l.stone_sku_id else l.particulars)}"
            f"</b> {l.size or ''}<br>Lot {l.lot_no or '-'}<br>{l.pcs} pcs · "
            f"{_dec(l.weight):.3f} ct<br>{acct.name if acct else ''} · Vr {v.vr_no}</td>"
            + ("</tr><tr>" if i % 3 == 2 else "") for i, l in enumerate(v.lines))
        path = documents.PRINT_DIR / f"stone_tags_{v.vr_no}.pdf"
    documents.to_pdf(f"<table width=100% cellspacing=6><tr>{cells}</tr></table>", path)
    QMessageBox.information(widget, "Tag", f"Saved {path}")


def _open_metal_register(widget) -> None:
    """Register (Metal Adjustment): the Metal Day Book."""
    from diagold.ui.reports import ReportWidget, build_specs
    from diagold.ui.production import show_in_dialog
    show_in_dialog(widget, ReportWidget(build_specs()["inv_metal_day_book"]), "Metal Register",
                   (1200, 700))


def _bal_use_loss(dialog, _editor) -> None:
    """The legacy Metal Adjustment's pink box: for the karigar, between two
    dates - Bal.Wt (his metal balance at the end), Use Wt (metal issued to
    him in the period) and Loss% (loss on his job steps / that)."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QDateEdit, QDialog, QFormLayout, QMessageBox, QPushButton

    from diagold.db.session import SessionLocal
    from diagold.services import production as P
    box = dialog.editors.get("account_id")
    wid = box.currentData() if box is not None else None
    if not wid:
        QMessageBox.information(dialog, "Bal.Wt / Use Wt / Loss%", "Choose the account first.")
        return
    d = QDialog(dialog)
    d.setWindowTitle(f"{box.currentText()} — Bal.Wt / Use Wt / Loss%")
    form = QFormLayout(d)
    on = dialog.editors.get("vr_date")
    day = on.date() if on is not None and hasattr(on, "date") else QDate.currentDate()
    d0, d1 = QDateEdit(day), QDateEdit(day)
    for x in (d0, d1):
        x.setDisplayFormat("dd-MM-yyyy")
    out = QLabel("")
    out.setStyleSheet("font-weight:600; background:#F7D6D6; padding:8px;")

    def run() -> None:
        a, b = d0.date().toPython(), d1.date().toPython()
        with SessionLocal() as s:
            rows = P.worker_metal_ledger(s, date(2000, 1, 1), b, worker_id=wid)
        bal = _dec(rows[-1]["bal_wt"]) if rows else Decimal("0")
        span = [r for r in rows if r.get("date") and a <= r["date"] <= b]
        use = sum((_dec(r.get("in_wt")) for r in span), Decimal("0"))
        loss = sum((_dec(r.get("loss_wt")) for r in span), Decimal("0"))
        pct = (loss / use * 100) if use else Decimal("0")
        out.setText(f"Bal.Wt  {bal:.3f}      Use Wt  {use:.3f}      Loss%  {pct:.3f}")
    form.addRow("From", d0)
    form.addRow("To", d1)
    go = QPushButton("Show")
    go.clicked.connect(run)
    form.addRow("", go)
    form.addRow(out)
    run()
    d.exec()


def _open_register(widget) -> None:
    """Register: the Stone Day Book, where every stone voucher line is listed."""
    from diagold.ui.reports import ReportWidget, build_specs
    from diagold.ui.production import show_in_dialog
    show_in_dialog(widget, ReportWidget(build_specs()["inv_stone_day_book"]), "Stone Register",
                   (1200, 700))


def _show_stone_os(widget, _selected) -> None:
    """Show O/S (legacy Stone Receipt): stones out with a worker; the ticked
    lines open a new receipt from that worker, filled in."""
    from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QHBoxLayout,
                                   QMessageBox)
    from sqlalchemy import select

    from diagold.db.session import SessionLocal
    dlg = QDialog(widget)
    dlg.setWindowTitle("Show O/S — stones out with workers")
    dlg.setMinimumSize(820, 460)
    lay = QVBoxLayout(dlg)
    row = QHBoxLayout()
    row.addWidget(QLabel("Account"))
    acct = QComboBox()
    acct.addItem("(all)", None)
    with SessionLocal() as s:
        for a in s.scalars(select(Account).order_by(Account.name)):
            acct.addItem(a.name, a.id)
    row.addWidget(acct, 1)
    lay.addLayout(row)
    heads = ["", "Account", "Location", "Stone", "Size", "Pcs", "Weight", "Price", "Per"]
    grid = CheckBalDialog._grid(heads)
    lay.addWidget(grid, 1)
    note = QLabel("")
    note.setObjectName("Muted")
    lay.addWidget(note)
    data: list[dict] = []

    def load() -> None:
        with SessionLocal() as s:
            data[:] = INV.stone_outstanding(s, acct.currentData())
        grid.setRowCount(0)
        for r in data:
            i = grid.rowCount()
            grid.insertRow(i)
            tick = QTableWidgetItem("")
            tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            tick.setCheckState(Qt.CheckState.Unchecked)
            grid.setItem(i, 0, tick)
            for c, v in enumerate([r["account"], r["location"], r["stone"], r["size"],
                                   r["pcs"], r["weight"], r["price"], r["unit"]], start=1):
                it = QTableWidgetItem(str(v))
                if isinstance(v, (int, Decimal)):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                        | Qt.AlignmentFlag.AlignVCenter)
                grid.setItem(i, c, it)
        note.setText(f"{len(data)} line(s) outstanding. Tick the lines coming back (one "
                     "account) and press OK - a new receipt opens with them."
                     if data else "Nothing is outstanding.")

    acct.currentIndexChanged.connect(lambda _i: load())
    load()
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                          | QDialogButtonBox.StandardButton.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return
    picked = [data[i] for i in range(grid.rowCount())
              if grid.item(i, 0).checkState() == Qt.CheckState.Checked]
    if not picked:
        return
    if len({r["account_id"] for r in picked}) > 1:
        QMessageBox.information(widget, "Show O/S",
                                "Tick lines of one account - a receipt is from one worker.")
        return
    lines = [{"sno": n, "location_id": r["location_id"], "mt_type": "Actual",
              "stone_sku_id": r["stone_sku_id"], "particulars": r["particulars"],
              "size": r["size"], "pcs": r["pcs"], "weight": r["weight"],
              "price": r["price"], "unit": r["unit"], "s_type": r["s_type"],
              "amount": INV.line_amount("stone", r["pcs"], r["weight"], r["price"], r["unit"])}
             for n, r in enumerate(picked, start=1)]
    widget.new_with({"account_id": picked[0]["account_id"], "lines": lines})


class CheckBalDialog(QDialog):
    """Check Bal (legacy Metal Issue header): what the karigar holds and what
    each location has in stock, before metal is issued."""

    def __init__(self, account_id: int | None = None, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QComboBox, QHBoxLayout
        from sqlalchemy import select

        from diagold.db.session import SessionLocal
        self.setWindowTitle("Check Bal")
        self.setMinimumSize(760, 520)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Account"))
        self.account = QComboBox()
        self.account.addItem("(choose the karigar)", None)
        with SessionLocal() as s:
            for a in s.scalars(select(Account).where(Account.account_type == "Worker")
                               .order_by(Account.name)):
                self.account.addItem(a.name, a.id)
        if account_id:
            i = self.account.findData(account_id)
            if i >= 0:
                self.account.setCurrentIndex(i)
        self.account.currentIndexChanged.connect(lambda _i: self._load())
        row.addWidget(self.account, 1)
        lay.addLayout(row)
        self.bal = QLabel("")
        self.bal.setObjectName("H2")
        lay.addWidget(self.bal)
        self.metals = self._grid(["Metal", "Issued", "Received", "Wastage", "Balance", "Fine"])
        lay.addWidget(QLabel("Karigar's Inventory balance by metal"))
        lay.addWidget(self.metals, 1)
        lay.addWidget(QLabel("Stock in hand by location"))
        self.stock = self._grid(["Location", "Metal", "Weight", "Fine"])
        lay.addWidget(self.stock, 2)
        self._load()

    @staticmethod
    def _grid(heads: list[str]) -> QTableWidget:
        from diagold.ui.crud import auto_fit
        t = QTableWidget(0, len(heads))
        t.setHorizontalHeaderLabels(heads)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        return auto_fit(t)

    @staticmethod
    def _fill(t: QTableWidget, rows: list[list], red: list[bool]) -> None:
        t.setRowCount(0)
        for vals, neg in zip(rows, red):
            r = t.rowCount()
            t.insertRow(r)
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if isinstance(v, Decimal):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if neg:
                    it.setForeground(QColor("#B42318"))
                t.setItem(r, c, it)

    def _load(self) -> None:
        from diagold.db.session import SessionLocal
        with SessionLocal() as s:
            d = INV.check_balance(s, self.account.currentData())
        self.bal.setText(f"{d['worker']}: Mt Bal {d['bal_wt']:.3f} g / fine {d['bal_fine']:.3f}"
                         if d["worker"] else "Choose the karigar to see what he holds.")
        self._fill(self.metals, [[r["metal"], r["issued"], r["received"], r["wastage"],
                                  r["balance"], r["fine"]] for r in d["per_metal"]],
                   [r["_negative"] for r in d["per_metal"]])
        self._fill(self.stock, [[r["location"], r["metal"], r["weight"], r["fine"]]
                                for r in d["stock"]], [r["_negative"] for r in d["stock"]])


class _NotYet(QWidget):
    def __init__(self, title: str, why: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        h = QLabel(title)
        h.setObjectName("H1")
        lay.addWidget(h)
        t = QLabel(why)
        t.setWordWrap(True)
        t.setObjectName("Muted")
        lay.addWidget(t)
        lay.addStretch(1)


_UNEXPLAINED = ("Opened on the 28 Sept call but not explained, so it is not built on a "
                "guess. It is on the Inventory walkthrough agenda (C-04) - once the client "
                "says what it does and what it posts, it becomes a voucher like the others.")


# Inventory ▸ Metal and Inventory ▸ Stone open as submenus of the top menu,
# in the legacy order - each voucher in its own full-width tab, so every
# column of its grid is in view (29 Sept: the side list squeezed them).
SUBMENUS: dict[str, list[tuple[str, str]]] = {
    "inventory.metal": [
        ("metal_purchase", "Purchase"), ("_load", "Load Metal"),
        ("metal_issue", "Issue Outside / Worker"), ("_tree", "Issue On Tree"),
        ("metal_receipt", "Receipt"), ("_jobcard", "Issue On Job Card"),
        ("_conv", "Conversion"), ("metal_adjustment", "Adjustment"), ("_daybook", "DayBook"),
        ("_recov", "Worker Recovery"), ("_wip", "WIP Rtn"), ("_lena", "Bhav Cut [Lena]"),
        ("_dena", "Bhav Cut [Dena]"), ("_reports", "Reports"),
    ],
    "inventory.stone": [
        ("stone_purchase", "Purchase"), ("_load", "Load Stone"),
        ("stone_issue", "Issue Outside / Worker"), ("stone_receipt", "Receipt"),
        ("_jobcard", "Issue On Job Card"), ("_extra", "Extra Issue On Job Card"),
        ("_wip", "WIP Rtn"), ("_daybook", "Day Book"), ("_reports", "Reports"),
    ],
}
# Sub-screens that are only a note until the client explains them (C-04).
PENDING_EXPLANATION = {"_load", "_tree", "_conv", "_recov", "_wip", "_lena",
                       "_dena", "_extra"}


def sub_key(parent: str, key: str) -> str:
    return f"{parent}.{key}"


def sub_labels() -> dict[str, str]:
    """menu key -> tab label, e.g. inventory.metal.metal_purchase -> Metal Purchase."""
    out = {}
    for parent, items in SUBMENUS.items():
        head = "Metal" if parent.endswith("metal") else "Stone"
        for key, label in items:
            out[sub_key(parent, key)] = f"{head} {label}"
    return out


def build_screen(menu_key: str, user=None) -> QWidget:
    """The screen for one Inventory sub-menu item."""
    parent, key = menu_key.rsplit(".", 1)
    material = "metal" if parent.endswith("metal") else "stone"
    label = dict(SUBMENUS[parent])[key]
    rights = getattr(user, "rights", None)
    if key in INV.VOUCHER_TYPES:
        return CrudWidget(voucher_spec(key), rights=rights)
    if key == "_jobcard" and material == "stone":
        from diagold.ui.specs import SPECS
        return CrudWidget(SPECS["production_planning.stone_issue"], rights=rights)
    if key == "_daybook":
        from diagold.ui.reports import ReportWidget, build_specs
        return ReportWidget(build_specs()[f"inv_{material}_day_book"], user)
    if key == "_reports":
        # Normally a submenu of reports (see registry.REPORT_MENUS); opened by
        # key it shows the first of them.
        from diagold.ui.reports import ReportWidget, build_specs
        return ReportWidget(build_specs()["metal_analysis" if material == "metal"
                                          else "job_card_analysis_stone"], user)
    if key == "_jobcard":
        return _NotYet(label, "Metal against a job card is issued with the job step "
                              "itself (Job History ▸ + Issue, or Show Pending for several "
                              "jobs on one voucher). A separate metal voucher against a "
                              "job card waits for the client to say how it differs "
                              "(28 Sept C-04).")
    if key == "_extra":
        return _NotYet(label, "Asked at 36:25 on the 28 Sept call; the answer was not "
                              "audible (Q8). " + _UNEXPLAINED)
    return _NotYet(label, _UNEXPLAINED)
