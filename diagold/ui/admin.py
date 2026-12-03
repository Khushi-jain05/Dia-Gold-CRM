"""Tools ▸ Advance Options, Backup and the Audit Log (5 Oct §4.13 / §4.14,
T-11)."""
from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import QDate, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSpinBox, QTabWidget, QTableWidget,
                               QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget)
# Number boxes are text boxes (23 Nov: spin boxes showed nothing on the client's
# Windows PC); same names, same API - see diagold/ui/numbox.py.
from diagold.ui.numbox import DoubleSpinBox as QDoubleSpinBox  # noqa: E402,F811
from diagold.ui.numbox import SpinBox as QSpinBox  # noqa: E402,F811
from sqlalchemy import select

from diagold.db.models import Metal, ProductSku, StoneSku
from diagold.db.session import SessionLocal
from diagold.services import admin as A
from diagold.services.production import ProductionError
from diagold.ui.confirm import confirm_save
from diagold.ui.production import _Screen, _info, _warn
from diagold.ui.reports import Col, ReportSpec, static


def _user_name(user) -> str:
    return getattr(user, "username", "") or ""


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class AdvanceOptionsWidget(_Screen):
    def __init__(self, user=None, parent=None):
        super().__init__("Advance Options", with_picker=False, parent=parent)
        self.header.hide()
        self.user = user
        self.button("Exit", self.close_requested.emit, secondary=True)
        tabs = QTabWidget()
        tabs.addTab(self._job_tab(), "Job Card Corrections")
        tabs.addTab(self._ssku_tab(), "Update SSKU Price")
        tabs.addTab(self._delete_tab(), "Delete Item History")
        tabs.addTab(self._decl_tab(), "Declarations")
        tabs.addTab(self._layout_tab(), "Print Layouts")
        tabs.addTab(self._masters_tab(), "Masters Excel")
        self.outer.addWidget(tabs, 1)

    # -- job card corrections ---------------------------------------------
    def _job_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Job No"))
        self.job_no = QLineEdit()
        self.job_no.setMaximumWidth(140)
        self.job_no.returnPressed.connect(self._show_job)
        top.addWidget(self.job_no)
        b = QPushButton("Show")
        b.clicked.connect(self._show_job)
        top.addWidget(b)
        self.job_info = QLabel("")
        top.addWidget(self.job_info, 1)
        lay.addLayout(top)
        form = QFormLayout()
        self.metal = QComboBox()
        self.sku = QComboBox()
        self.sku.setEditable(True)
        with SessionLocal() as s:
            for m in s.scalars(select(Metal).order_by(Metal.name)):
                self.metal.addItem(m.name, m.id)
            for k in s.scalars(select(ProductSku).order_by(ProductSku.sku_code)):
                self.sku.addItem(k.sku_code, k.id)
        self.cref = QLineEdit()
        self.pcs = QSpinBox()
        self.pcs.setRange(1, 100000)
        self.add = QSpinBox()
        self.add.setRange(1, 100000)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Why - kept in the audit log (required)")
        for label, ed, field in (("Metal", self.metal, "metal_id"), ("C Ref", self.cref, "c_ref"),
                                 ("Pcs (job and order)", self.pcs, "pcs"),
                                 ("SKU", self.sku, "product_sku_id")):
            row = QHBoxLayout()
            row.addWidget(ed, 1)
            btn = QPushButton(f"Update {label.split(' (')[0]}")
            btn.clicked.connect(lambda _c=False, f=field: self._update(f))
            row.addWidget(btn)
            form.addRow(label, row)
        row = QHBoxLayout()
        row.addWidget(self.add, 1)
        btn = QPushButton("Add Pcs")
        btn.clicked.connect(self._add_pcs)
        row.addWidget(btn)
        form.addRow("Add Pcs in Job Card", row)
        form.addRow("Reason", self.reason)
        lay.addLayout(form)
        note = QLabel("A job already in ready stock cannot be changed here - correct or delete "
                      "the piece instead. The order line changes with the job. Every change is "
                      "in Tools ▸ Audit Log with before / after.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        return w

    def _job(self, s):
        return A.find_job(s, self.job_no.text())

    def _show_job(self) -> None:
        with SessionLocal() as s:
            try:
                job = self._job(s)
            except ProductionError as exc:
                self.job_info.setText(str(exc))
                return
            metal = s.get(Metal, job.metal_id) if job.metal_id else None
            sku = s.get(ProductSku, job.product_sku_id) if job.product_sku_id else None
            self.job_info.setText(f"<b>Job {job.job_no}</b> · {sku.sku_code if sku else ''} · "
                                  f"{metal.name if metal else ''} · {job.pcs} pcs · C-Ref "
                                  f"{job.c_ref or '—'} · {job.status}")
            self.metal.setCurrentIndex(max(self.metal.findData(job.metal_id), 0))
            self.sku.setCurrentIndex(max(self.sku.findData(job.product_sku_id), 0))
            self.cref.setText(job.c_ref or "")
            self.pcs.setValue(int(job.pcs or 1))

    def _update(self, field: str) -> None:
        value = {"metal_id": self.metal.currentData(), "c_ref": self.cref.text(),
                 "pcs": self.pcs.value(),
                 "product_sku_id": self.sku.itemData(self.sku.findText(self.sku.currentText()))
                 }[field]
        self._run(lambda s, job: A.update_job(s, job, field, value, self.reason.text(),
                                              self.user))

    def _add_pcs(self) -> None:
        self._run(lambda s, job: A.add_pcs(s, job, self.add.value(), self.reason.text(),
                                           self.user))

    def _run(self, fn) -> None:
        if not confirm_save(self, "the correction"):
            return
        with SessionLocal() as s:
            try:
                fn(s, self._job(s))
                s.commit()
            except ProductionError as exc:
                _warn(self, "Correction", str(exc))
                return
        self._show_job()
        _info(self, "Correction", "Saved and logged.")

    # -- SSKU price ---------------------------------------------------------
    def _ssku_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        top = QHBoxLayout()
        self.ssku = QComboBox()
        self.ssku.setEditable(True)
        with SessionLocal() as s:
            codes = sorted({(k.stone or k.sku_code) for k in s.scalars(select(StoneSku))}
                           | {k.sku_code for k in s.scalars(select(StoneSku))})
        self.ssku.addItems(codes)
        self.all_size = QCheckBox("All Size")
        self.all_size.setChecked(True)
        self.size = QLineEdit()
        self.size.setPlaceholderText("SIZE")
        self.new_price = QDoubleSpinBox()
        self.new_price.setRange(0, 1e9)
        self.new_price.setDecimals(2)
        self.ssku_reason = QLineEdit()
        self.ssku_reason.setPlaceholderText("Reason (required)")
        for x in (QLabel("SSKU"), self.ssku, self.all_size, self.size, QLabel("New Price"),
                  self.new_price):
            top.addWidget(x)
        b1 = QPushButton("Preview")
        b1.clicked.connect(self._preview)
        b2 = QPushButton("Update Ready Stock")
        b2.setObjectName("Primary")
        b2.clicked.connect(self._apply)
        top.addWidget(b1)
        top.addWidget(b2)
        lay.addLayout(top)
        lay.addWidget(self.ssku_reason)
        self.preview = _table(["Stock No", "SKU", "Stone", "Pcs", "Ct", "Old Price", "New Price",
                               "Old Amt", "New Amt", "Piece Price", "→ New"])
        lay.addWidget(self.preview, 1)
        return w

    def _args(self):
        return (self.ssku.currentText().strip(),
                None if self.all_size.isChecked() else self.size.text().strip() or None,
                Decimal(str(self.new_price.value())))

    def _preview(self) -> list:
        with SessionLocal() as s:
            rows = A.ssku_price_preview(s, *self._args())
        self.preview.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, k in enumerate(("stock_no", "sku", "stone", "pcs", "weight", "old_price",
                                   "new_price", "old_amount", "new_amount", "piece_old",
                                   "piece_new")):
                v = r[k]
                self.preview.setItem(i, c, QTableWidgetItem(
                    f"{v:,.2f}" if isinstance(v, Decimal) and k != "weight" else str(v)))
        return rows

    def _apply(self) -> None:
        rows = self._preview()
        if not rows:
            _info(self, "Update SSKU Price", "No piece in ready stock carries that stone.")
            return
        if QMessageBox.question(self, "Update SSKU Price",
                                f"Re-price {len(rows)} stone line(s) on pieces in ready stock?"
                                ) != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as s:
            try:
                n = A.ssku_price_apply(s, *self._args(), self.ssku_reason.text(), self.user)
                s.commit()
            except ProductionError as exc:
                _warn(self, "Update SSKU Price", str(exc))
                return
        self._preview()
        _info(self, "Update SSKU Price", f"{n} piece(s) updated and logged.")

    # -- delete item --------------------------------------------------------
    def _delete_tab(self) -> QWidget:
        w = QWidget()
        lay = QFormLayout(w)
        self.del_no = QLineEdit()
        self.del_sku = QCheckBox("Delete SKU also (only when nothing else uses it)")
        self.del_reason = QLineEdit()
        b = QPushButton("Delete")
        b.clicked.connect(self._delete)
        lay.addRow("Stock No", self.del_no)
        lay.addRow("", self.del_sku)
        lay.addRow("Reason", self.del_reason)
        lay.addRow("", b)
        return w

    def _delete(self) -> None:
        if QMessageBox.question(self, "Delete", f"Delete Stock No {self.del_no.text()} from "
                                "ready stock?") != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as s:
            try:
                msg = A.delete_item_history(s, self.del_no.text(),
                                            delete_sku=self.del_sku.isChecked(),
                                            reason=self.del_reason.text(), user=self.user)
                s.commit()
            except ProductionError as exc:
                _warn(self, "Delete", str(exc))
                return
        _info(self, "Delete", msg)

    # -- declarations ---------------------------------------------------------
    def _decl_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Document"))
        self.doc = QComboBox()
        self.doc.addItems(list(A.DECLARATION_DOCS))
        self.doc.currentIndexChanged.connect(lambda _i: self._load_decl())
        top.addWidget(self.doc)
        top.addStretch(1)
        lay.addLayout(top)
        self.decl_lines = [QLineEdit() for _ in range(max(A.DECLARATION_DOCS.values()))]
        form = QFormLayout()
        for i, e in enumerate(self.decl_lines, 1):
            form.addRow(f"Line {i}", e)
        lay.addLayout(form)
        b = QPushButton("Save")
        b.setObjectName("Primary")
        b.clicked.connect(self._save_decl)
        lay.addWidget(b)
        note = QLabel("Printed at the foot of that document (sale, approval, purchase and "
                      "stone vouchers, the order print).")
        note.setObjectName("Muted")
        lay.addWidget(note)
        lay.addStretch(1)
        self._load_decl()
        return w

    def _load_decl(self) -> None:
        doc = self.doc.currentText()
        with SessionLocal() as s:
            lines = A.declarations(s, doc)
        n = A.DECLARATION_DOCS[doc]
        for i, e in enumerate(self.decl_lines):
            e.setVisible(i < n)
            e.setText(lines[i] if i < n else "")

    def _save_decl(self) -> None:
        doc = self.doc.currentText()
        with SessionLocal() as s:
            A.set_declarations(s, doc, [e.text() for e in self.decl_lines], _user_name(self.user))
            s.commit()
        _info(self, "Declarations", f"Saved for {doc}.")

    # -- print layouts --------------------------------------------------------
    def _layout_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        top = QHBoxLayout()
        self.layout_name = QComboBox()
        self.layout_name.addItems(list(A.LAYOUTS))
        self.layout_name.currentIndexChanged.connect(lambda _i: self._load_layout())
        top.addWidget(QLabel("Layout"))
        top.addWidget(self.layout_name)
        top.addStretch(1)
        lay.addLayout(top)
        form = QFormLayout()
        self.l_title = QLineEdit()
        self.l_header = QTextEdit()
        self.l_header.setMaximumHeight(70)
        self.l_footer = QTextEdit()
        self.l_footer.setMaximumHeight(70)
        self.l_prices = QCheckBox("Show prices")
        self.l_stones = QCheckBox("Show stone detail")
        form.addRow("Title", self.l_title)
        form.addRow("Header lines", self.l_header)
        form.addRow("", self.l_prices)
        form.addRow("", self.l_stones)
        form.addRow("Footer lines", self.l_footer)
        lay.addLayout(form)
        b = QPushButton("Save")
        b.setObjectName("Primary")
        b.clicked.connect(self._save_layout)
        lay.addWidget(b)
        note = QLabel("Each client picks DEFAULT or CLIENT for the Sale Invoice and the Packing "
                      "List in Masters ▸ Account. What the client's own layout must look like "
                      "is still to be shared (asked) - title, header / footer lines and which "
                      "columns show can be set here meanwhile.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        self._load_layout()
        return w

    def _load_layout(self) -> None:
        with SessionLocal() as s:
            v = A.layout(s, self.layout_name.currentText())
        self.l_title.setText(v["title"])
        self.l_header.setPlainText(v["header"])
        self.l_footer.setPlainText(v["footer"])
        self.l_prices.setChecked(bool(v["show_prices"]))
        self.l_stones.setChecked(bool(v["show_stones"]))

    def _save_layout(self) -> None:
        with SessionLocal() as s:
            A.set_layout(s, self.layout_name.currentText(), {
                "title": self.l_title.text().strip(),
                "header": self.l_header.toPlainText().strip(),
                "footer": self.l_footer.toPlainText().strip(),
                "show_prices": self.l_prices.isChecked(),
                "show_stones": self.l_stones.isChecked()}, _user_name(self.user))
            s.commit()
        _info(self, "Print Layouts", "Saved.")

    # -- masters excel --------------------------------------------------------
    def _masters_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("One workbook with every master list side by side: Item, Family, "
                             "Style, Metal, Color, Stone, Shape, Type, Quality, Group, Origin, "
                             "Treatment, CreationType, Vendors, Clients."))
        b = QPushButton("Masters Excel")
        b.setObjectName("Primary")
        b.clicked.connect(self._masters)
        lay.addWidget(b)
        imp = QPushButton("Import Masters Excel")
        imp.setToolTip("The same sheet back in: adds every Item, Family, Metal, Colour, Stone, "
                       "Vendor and Client not in the system yet (nothing is changed or removed).")
        imp.clicked.connect(self._import_masters)
        lay.addWidget(imp)
        st = QPushButton("Import Stone SKU List")
        st.setToolTip("The legacy Stone SKU List (SSKU, STONE, SHAPE, C PRICE, SIZE): adds every "
                      "Stone SKU and size not in the system yet (nothing is changed or removed).")
        st.clicked.connect(self._import_stone_list)
        lay.addWidget(st)
        lg = QPushButton("Import from Legacy DIAGOLD…")
        lg.setToolTip("Reads the legacy database (Diagold26 on the SQL Server) and loads its "
                      "masters, accounts and Product SKUs - and, at cut-over, the opening stock. "
                      "Only adds and fills blanks; a report lists every difference.")
        lg.clicked.connect(self._import_legacy)
        lay.addWidget(lg)
        tl = QPushButton("Parties to Tally…")
        tl.setToolTip("The party ledgers (clients, suppliers, karigars) as Tally ledger masters - "
                      "an XML file for Tally's Import, or sent straight to Tally on the network.")
        tl.clicked.connect(lambda: TallyPartiesDialog(self).exec())
        lay.addWidget(tl)
        lay.addStretch(1)
        return w

    def _import_legacy(self) -> None:
        if not getattr(self.user, "is_superuser", False):
            _warn(self, "Import from Legacy DIAGOLD", "Only an administrator can run the import.")
            return
        LegacyImportDialog(self).exec()

    def _masters(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Masters Excel", "masters.xlsx",
                                              "Excel (*.xlsx)")
        if not path:
            return
        with SessionLocal() as s:
            n = A.masters_excel(s, path)
        _info(self, "Masters Excel", f"Saved {path} ({n} entries).")


    def _import_masters(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Masters Excel", "", "Excel (*.xlsx)")
        if not path:
            return
        from diagold.services import master_import as MI
        with SessionLocal() as s:
            try:
                added = MI.import_masters(s, path)
                s.commit()
            except Exception as exc:  # noqa: BLE001 - a wrong file; shown to the user
                _warn(self, "Import Masters Excel", f"Could not read the sheet: {exc}")
                return
        _info(self, "Import Masters Excel", "Added: " + ", ".join(
            f"{k} {v}" for k, v in added.items() if k != "Location") +
            "\nAlready there: skipped.")

    def _import_stone_list(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Stone SKU List", "", "Excel (*.xlsx)")
        if not path:
            return
        from diagold.services import stone_master as SM
        with SessionLocal() as s:
            try:
                added = SM.import_stone_list(s, path)
                s.commit()
            except Exception as exc:  # noqa: BLE001 - a wrong file; shown to the user
                _warn(self, "Import Stone SKU List", f"Could not read the sheet: {exc}")
                return
        _info(self, "Import Stone SKU List", "Added: " + ", ".join(
            f"{k} {v}" for k, v in added.items()) + "\nAlready there: skipped.")


class TallyPartiesDialog(QDialog):
    """Parties to Tally (client's list 1 Dec, next step): which parties, then
    an XML file for Tally's Import or a direct send to Tally's XML server."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from diagold.services import tally as T
        self.T = T
        self.setWindowTitle("Parties to Tally")
        self.resize(620, 360)
        lay = QVBoxLayout(self)
        self.clients = QCheckBox("Clients (Sundry Debtors)")
        self.suppliers = QCheckBox("Suppliers (Sundry Creditors)")
        self.workers = QCheckBox("Karigars / workers (Sundry Creditors)")
        for b in (self.clients, self.suppliers, self.workers):
            b.setChecked(True)
            lay.addWidget(b)
        form = QFormLayout()
        with SessionLocal() as s:
            self.company = QLineEdit(T.company(s))
            self.url = QLineEdit(T.url(s))
        self.company.setPlaceholderText("blank = the company open in Tally")
        form.addRow("Tally company", self.company)
        form.addRow("Tally address", self.url)
        lay.addLayout(form)
        note = QLabel("File: Tally ▸ Import ▸ Masters (Prime) or Gateway ▸ Import Data ▸ Masters "
                      "(ERP 9). Send: Tally open on that PC with its XML server on (port 9000). "
                      "Only the party masters (name, group, address, state, GSTIN, PAN, contact, "
                      "credit days, opening balance) - no bills.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        self.out = QLabel("")
        self.out.setWordWrap(True)
        lay.addWidget(self.out, 1)
        btns = QHBoxLayout()
        save = QPushButton("Save XML File…")
        save.setObjectName("Primary")
        save.clicked.connect(self._save)
        send = QPushButton("Send to Tally")
        send.clicked.connect(self._send)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for b in (save, send):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(close)
        lay.addLayout(btns)

    def _xml(self) -> tuple[str, int]:
        kinds = [k for k, b in (("clients", self.clients), ("suppliers", self.suppliers),
                                ("workers", self.workers)) if b.isChecked()]
        with SessionLocal() as s:
            from diagold.services import settings as ST
            ST.set_setting(s, self.T.COMPANY, self.company.text().strip())
            ST.set_setting(s, self.T.URL, self.url.text().strip() or self.T.DEFAULT_URL)
            s.commit()
            accs = self.T.parties(s, kinds)
            return self.T.envelope(accs, self.company.text()), len(accs)

    def _save(self) -> None:
        xml, n = self._xml()
        if not n:
            _warn(self, "Parties to Tally", "No party of the ticked kinds.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save for Tally", "DiaGold_Parties_Tally.xml",
                                              "XML (*.xml)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(xml)
            self.out.setText(f"{n} parties saved to {path}. In Tally: Import ▸ Masters.")

    def _send(self) -> None:
        xml, n = self._xml()
        if not n:
            _warn(self, "Parties to Tally", "No party of the ticked kinds.")
            return
        try:
            r = self.T.send(xml, self.url.text().strip() or self.T.DEFAULT_URL)
        except ConnectionError as exc:
            _warn(self, "Parties to Tally", str(exc))
            return
        text = (f"{n} parties sent - Tally created {r['created']}, altered {r['altered']}, "
                f"errors {r['errors']}.")
        if r["first_error"]:
            text += f"\nFirst error: {r['first_error']}"
        self.out.setText(text)


class _ImportRun(QThread):
    """The import off the screen's thread: it reads tens of thousands of rows."""
    done = Signal(str, bool)

    def __init__(self, params: dict, dry_run: bool, as_of) -> None:
        super().__init__()
        self.params, self.dry_run, self.as_of = params, dry_run, as_of

    def run(self) -> None:
        from diagold.services import legacy_import as LI
        try:
            legacy = LI.Legacy(**self.params)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            self.done.emit(f"Could not reach the legacy database:\n{exc}", False)
            return
        try:
            with SessionLocal() as s:
                report = LI.import_all(s, legacy, self.as_of)
                if self.dry_run:
                    s.rollback()
                else:
                    s.commit()
            self.done.emit(report.text(), True)
        except Exception as exc:  # noqa: BLE001 - shown to the user; nothing was saved
            self.done.emit(f"The import stopped and nothing was saved:\n{exc}", False)
        finally:
            legacy.close()


class LegacyImportDialog(QDialog):
    """Admin > Masters Excel > Import from Legacy DIAGOLD (go-live, 11 Nov).

    The legacy database is read with the same server.ini login when it is on
    the same server (diagold_app has read access to Diagold26)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from diagold.config import _ini_value
        self.setWindowTitle("Import from Legacy DIAGOLD")
        self.resize(860, 640)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.server = QLineEdit(_ini_value("Server") or "SERVER2\\ERP")
        self.port = QLineEdit(_ini_value("Port"))
        self.database = QLineEdit("Diagold26")
        self.login = QLineEdit(_ini_value("UID"))
        self.password = QLineEdit(_ini_value("PWD"))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        for label, w in (("Legacy server", self.server), ("Port (blank = instance name)", self.port),
                         ("Legacy database", self.database), ("Login", self.login),
                         ("Password", self.password)):
            form.addRow(label, w)
        self.openings = QCheckBox("Also load the opening stock (ready pieces, stones, metal) as on")
        self.as_of = QDateEdit(QDate.currentDate())
        self.as_of.setCalendarPopup(True)
        self.as_of.setDisplayFormat("dd-MM-yyyy")
        row = QHBoxLayout()
        row.addWidget(self.openings)
        row.addWidget(self.as_of)
        row.addStretch(1)
        lay.addLayout(form)
        lay.addLayout(row)
        note = QLabel("Masters and Product SKUs can be loaded any time and again later - what is "
                      "already here is matched, never added twice. Load the opening stock ONCE, "
                      "on cut-over day. Run 'Check (nothing saved)' first and read the report.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.out.setFontFamily("Courier New")
        lay.addWidget(self.out, 1)
        btns = QHBoxLayout()
        self.b_check = QPushButton("Check (nothing saved)")
        self.b_run = QPushButton("Import")
        self.b_run.setObjectName("Primary")
        self.b_save = QPushButton("Save Report…")
        b_close = QPushButton("Close")
        self.b_check.clicked.connect(lambda: self._start(True))
        self.b_run.clicked.connect(lambda: self._start(False))
        self.b_save.clicked.connect(self._save)
        b_close.clicked.connect(self.reject)
        for b in (self.b_check, self.b_run, self.b_save):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(b_close)
        lay.addLayout(btns)
        self._run: _ImportRun | None = None

    def _start(self, dry_run: bool) -> None:
        as_of = self.as_of.date().toPython() if self.openings.isChecked() else None
        if not dry_run:
            msg = "Load the legacy masters and Product SKUs into this database?"
            if as_of:
                msg += (f"\n\nThe opening stock as on {as_of:%d-%m-%Y} is loaded too - do this "
                        "once, on cut-over day.")
            if QMessageBox.question(self, "Import", msg) != QMessageBox.StandardButton.Yes:
                return
        port = self.port.text().strip()
        params = {"server": self.server.text().strip(), "database": self.database.text().strip(),
                  "user": self.login.text().strip(), "password": self.password.text(),
                  "port": int(port) if port.isdigit() else None}
        self.out.setPlainText("Working… this takes a few minutes.")
        for b in (self.b_check, self.b_run, self.b_save):
            b.setEnabled(False)
        self._dry = dry_run
        self._run = _ImportRun(params, dry_run, as_of)
        self._run.done.connect(self._finished)
        self._run.start()

    def _finished(self, text: str, ok: bool) -> None:
        if ok:
            text = ("CHECK ONLY - nothing was saved.\n\n" if self._dry
                    else "Saved.\n\n") + text
        self.out.setPlainText(text)
        for b in (self.b_check, self.b_run, self.b_save):
            b.setEnabled(True)

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save Report", "legacy_import_report.txt",
                                              "Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.out.toPlainText())

    def reject(self) -> None:
        if self._run is not None and self._run.isRunning():
            _warn(self, "Import", "The import is still running - wait for it to finish.")
            return
        super().reject()


class BackupWidget(_Screen):
    def __init__(self, user=None, parent=None):
        super().__init__("Backup", with_picker=False, parent=parent)
        self.header.hide()
        self.user = user
        self.button("Backup Now", self._backup, primary=True)
        self.button("Copy Selected To…", self._copy)
        self.button("Exit", self.close_requested.emit, secondary=True)
        self.where = QLabel("")
        self.outer.addWidget(self.where)
        self.grid = _table(["File", "Taken", "Size (KB)"])
        self.outer.addWidget(self.grid, 1)
        from diagold.config import IS_SERVER
        note = QLabel(
            "A dated copy of the whole database, written by the SQL Server itself. Backup "
            "Path (Tools ▸ Option ▸ Settings ▸ Others) is a folder ON THE SERVER; blank uses "
            "the server's own backup folder. Restore is done on the server (ask us)."
            if IS_SERVER else
            "A dated copy of the whole database. The folder is Backup Path in Tools ▸ "
            "Option ▸ Settings ▸ Others. To restore, close the app and put the copy "
            "back in place of diagold.sqlite3 (or ask us).")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.outer.addWidget(note)
        self.refresh()

    def refresh(self) -> None:
        with SessionLocal() as s:
            self.where.setText(f"Folder: {A.backup_dir(s)}")
            rows = A.backups(s)
        self._rows = rows
        self.grid.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, k in enumerate(("file", "at", "size_kb")):
                self.grid.setItem(i, c, QTableWidgetItem(str(r[k])))

    def _backup(self) -> None:
        with SessionLocal() as s:
            path = A.backup_now(s)
        self.refresh()
        _info(self, "Backup", f"Saved {path}")

    def _copy(self) -> None:
        r = self.grid.currentRow()
        if r < 0:
            return
        folder = QFileDialog.getExistingDirectory(self, "Copy backup to")
        if folder:
            _info(self, "Backup", f"Copied to {A.copy_backup(self._rows[r]['path'], folder)}")


class LoginRequestsWidget(_Screen):
    """Tools > Login Requests (1 Dec video): logins asked for from the login
    screen, waiting for an administrator to accept - with the role (the work
    they get) - or reject."""

    def __init__(self, user=None, parent=None):
        super().__init__("Login Requests", with_picker=False, parent=parent)
        self.header.hide()
        self.user = user
        self.button("Accept", lambda: self._decide(True), primary=True)
        self.button("Reject", lambda: self._decide(False))
        self.button("Refresh", self.refresh)
        self.button("Exit", self.close_requested.emit, secondary=True)
        row = QHBoxLayout()
        row.addWidget(QLabel("Role on accept (the work they get)"))
        self.role = QComboBox()
        row.addWidget(self.role, 1)
        self.outer.addLayout(row)
        self.grid = _table(["Name", "User ID", "Mobile", "Their work", "Asked on"])
        self.outer.addWidget(self.grid, 1)
        note = QLabel("Accept makes the login active with the role chosen; finer rights per "
                      "screen are set in Manage Users & Rights. Only an administrator can "
                      "accept or reject.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        self.outer.addWidget(note)
        self.refresh()

    def refresh(self) -> None:
        from diagold.db.models import Role
        from diagold.services import auth
        with SessionLocal() as s:
            self._rows = [(u.id, u.full_name, u.username, u.mobile_number, u.request_note,
                           u.requested_at.strftime("%d-%m-%Y %H:%M") if u.requested_at else "")
                          for u in auth.pending_requests(s)]
            roles = [(r.id, r.name) for r in s.scalars(select(Role).order_by(Role.name))]
        self.role.clear()
        self.role.addItem("(no role yet)", None)
        for rid, name in roles:
            self.role.addItem(name, rid)
        self.grid.setRowCount(len(self._rows))
        for i, r in enumerate(self._rows):
            for c, v in enumerate(r[1:]):
                self.grid.setItem(i, c, QTableWidgetItem(str(v or "")))

    def _decide(self, accept: bool) -> None:
        from diagold.services import auth
        if not getattr(self.user, "is_superuser", False):
            _warn(self, "Login Requests", "Only an administrator can accept or reject.")
            return
        r = self.grid.currentRow()
        if r < 0 or r >= len(self._rows):
            _warn(self, "Login Requests", "Pick a request first.")
            return
        uid, name = self._rows[r][0], self._rows[r][1]
        with SessionLocal() as s:
            try:
                auth.decide_request(s, uid, accept, self.role.currentData() if accept else None,
                                    getattr(self.user, "full_name", "") or
                                    getattr(self.user, "username", ""))
            except auth.AuthError as exc:
                _warn(self, "Login Requests", str(exc))
                return
        self.refresh()
        _info(self, "Login Requests", f"{name}: {'accepted' if accept else 'rejected'}.")


def negative_alerts_spec() -> ReportSpec:
    return ReportSpec(
        key="negative_alerts", title="Negative Stock Alerts",
        columns=static([Col("at", "WHEN"), Col("user", "USER"), Col("voucher", "VOUCHER"),
                        Col("location", "LOCATION"), Col("item", "ITEM"), Col("job_no", "JOB NO"),
                        Col("had", "HAD"), Col("now", "WENT TO")]),
        query=lambda s, a, b, **_k: A.negative_alerts(s, a, b), filter_column="user",
        negative_key="_negative", date_default="month", show_total=False,
        note="Every time stock was taken below zero after the warning (Tools ▸ Option ▸ "
             "Inventory = Warn) - who, when, which voucher, what the location held and what it "
             "went to. An administrator is told of new ones at login.")


def audit_spec() -> ReportSpec:
    return ReportSpec(
        key="audit_log", title="Audit Log",
        columns=static([Col("at", "WHEN"), Col("user", "USER"), Col("kind", "WHAT"),
                        Col("ref", "REF"), Col("reason", "REASON"), Col("before", "BEFORE"),
                        Col("after", "AFTER")]),
        query=lambda s, a, b, **_k: A.audit_rows(s, a, b), filter_column="kind",
        note="Every correction made with Tools ▸ Advance Options - who, when, why, and the "
             "values before and after. Instead of a SQL window (5 Oct §4.13).")
