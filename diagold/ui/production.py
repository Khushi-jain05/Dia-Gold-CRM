"""Production-Planning screens (11 September session).

Job History, Job Card Bag and Job Mapping are read and operated, not typed
into a form, so they are hand-built around the shared header card (UX2)
rather than generated from a CrudSpec. Order, Stone Issue and Return to
Inventory are vouchers with lines and stay on the generic form; their rules
live in ``services/production.py``.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QDate, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableView,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
# Number boxes are text boxes (23 Nov: spin boxes showed nothing on the client's
# Windows PC); same names, same API - see diagold/ui/numbox.py.
from diagold.ui.numbox import DoubleSpinBox as QDoubleSpinBox  # noqa: E402,F811
from diagold.ui.numbox import SpinBox as QSpinBox  # noqa: E402,F811
from sqlalchemy import select

from diagold.db.models import (
    Account,
    InventoryReturn,
    InventoryReturnLine,
    Job,
    JobBagLine,
    JobComment,
    JobStep,
    JobVoucher,
    Location,
    ManufacturingProcess,
    Metal,
    StockMovement,
    Order,
    PrintLog,
    PrintTemplate,
    ProductSku,
    SettingType,
    StoneSku,
    User,
)
from diagold.db.session import SessionLocal
from diagold.menu import MENU_BY_KEY
from diagold.services import documents, production, rates, settings
from diagold.services.production import ProductionError
from diagold.ui.confirm import confirm_save
from diagold.ui.crud import ROW_HEIGHT, CrudWidget, auto_fit, fill_width
from diagold.ui import photo_cache

# Legacy colour cues (UX1, UX3) - kept as tints so the text stays readable.
TINT_ISSUE = QColor("#FBE7E7")
TINT_RECEIVE = QColor("#E3F3E6")
TINT_ISS = QColor("#FFF4C2")
TINT_BREAK = QColor("#FBE3E3")
TINT_LOST = QColor("#F5C6C6")
TINT_BAL = QColor("#DDF2E2")
TINT_GROUP = QColor("#EEF0F3")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _s(value: Any, places: int = 3) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, Decimal):
        return f"{value:.{places}f}"
    if isinstance(value, float):
        return f"{value:.{places}f}"
    if isinstance(value, (date, datetime)):
        return value.strftime("%d-%b-%y")
    return str(value)


def _item(text: Any, tint: QColor | None = None, right: bool = False,
          bold: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(_s(text))
    if tint is not None:
        it.setBackground(tint)
    if right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    return it


def _table(headers: list[str], stretch_last: bool = True,
           ledger: bool = False) -> QTableWidget:
    """A read-only grid.

    ``ledger`` is for the wide per-step / per-stone tables (twenty-odd
    columns): headers are two lines ("Break" over "Pcs") so a column is only
    as wide as its numbers, cells carry less padding, and the spare width is
    handed to the first column by :func:`_fit_columns` rather than to the
    last - otherwise the far columns fall off the right edge of a laptop.
    """
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(stretch_last and not ledger)
    t.setAlternatingRowColors(False)
    if ledger:
        t.setObjectName("Ledger")
        t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
    return auto_fit(t)


def _fit_columns(t: QTableWidget, flex: int = 0) -> None:
    """Size every column to what it holds and share the spare width so the
    grid fills its viewport; when the columns need more than the viewport
    there is nothing spare and the grid scrolls. (``flex`` is kept for the
    callers; the spare is now shared rather than given to one column.)"""
    fill_width(t)


class _FrozenColumns(QTableView):
    """Keeps the first ``n`` columns of a wide table in view while the rest
    scroll sideways - Job History has twenty-five columns and the reader
    needs to know which step a row belongs to when looking at its far end.

    A second view over the same model and selection, laid over the left edge
    of the main table and kept in step with its row scrolling and widths.
    """

    def __init__(self, table: QTableWidget, n: int):
        super().__init__(table)
        self.table, self.n = table, n
        self.setModel(table.model())
        self.setSelectionModel(table.selectionModel())
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.verticalHeader().hide()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setDefaultAlignment(table.horizontalHeader().defaultAlignment())
        self.setObjectName("Frozen")
        table.viewport().stackUnder(self)
        table.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
        self.verticalScrollBar().valueChanged.connect(table.verticalScrollBar().setValue)
        table.horizontalHeader().sectionResized.connect(lambda *_: self.sync())
        table.verticalHeader().sectionResized.connect(lambda *_: self.sync())
        table.model().rowsInserted.connect(lambda *_: self.sync())
        table.model().modelReset.connect(lambda *_: self.sync())
        self.sync()

    def sync(self) -> None:
        t = self.table
        if not shiboken6.isValid(t) or not shiboken6.isValid(self):
            return  # the model resets once more while the screen is torn down
        if self.font() != t.font():
            self.setFont(t.font())      # the grid's text steps down to fit; ours too
        for c in range(t.columnCount()):
            self.setColumnHidden(c, c >= self.n)
            if c < self.n:
                self.setColumnWidth(c, t.columnWidth(c))
        for r in range(t.rowCount()):
            self.setRowHeight(r, t.rowHeight(r))
        # the main header is two lines tall; ours must match or the rows drift
        self.horizontalHeader().setFixedHeight(t.horizontalHeader().height())
        width = sum(t.columnWidth(c) for c in range(self.n))
        self.setGeometry(t.frameWidth(), t.frameWidth(), width,
                         t.viewport().height() + t.horizontalHeader().height())
        self.setVisible(width > 0 and t.rowCount() > 0)


def _header_text(table: QTableWidget, c: int) -> str:
    """A header label on one line, for CSV and print."""
    return table.horizontalHeaderItem(c).text().replace("\n", " ")


def _qdate(d: date | None) -> QDate:
    d = d or date.today()
    return QDate(d.year, d.month, d.day)


def _pydate(w: QDateEdit) -> date:
    q = w.date()
    return date(q.year(), q.month(), q.day())


def show_in_dialog(parent: QWidget | None, widget: QWidget, title: str,
                   size: tuple[int, int] = (1180, 720)) -> None:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(0, 0, 0, 0)
    from diagold.ui.declutter import declutter
    declutter(widget)
    lay.addWidget(widget)
    dlg.resize(*size)
    # Full screen (24 Nov: "koi bhi entry ko enter karne par ye screen full
    # screen size me hi open ho"), with the restore / maximise buttons.
    dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint
                       | Qt.WindowType.WindowMinimizeButtonHint)
    dlg.setWindowState(dlg.windowState() | Qt.WindowState.WindowMaximized)
    dlg.exec()


def _warn(parent: QWidget, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


def _info(parent: QWidget, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def _workers(session) -> list[Account]:
    rows = list(session.scalars(
        select(Account).where(Account.account_type == "Worker",
                              Account.is_active == True).order_by(Account.name)))
    if rows:
        return rows
    return list(session.scalars(select(Account).order_by(Account.name)))


def _export_csv(parent: QWidget, table: QTableWidget, suggested: str) -> None:
    path, _ = QFileDialog.getSaveFileName(parent, "Export", suggested, "CSV (*.csv)")
    if not path:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([_header_text(table, c) for c in range(table.columnCount())])
        for r in range(table.rowCount()):
            w.writerow([(table.item(r, c).text() if table.item(r, c) else "")
                        for c in range(table.columnCount())])
    _info(parent, "Export", f"Saved {path}")


def _table_to_html(title: str, table: QTableWidget) -> str:
    head = "".join(f"<th>{_header_text(table, c)}</th>"
                   for c in range(table.columnCount()))
    rows = []
    for r in range(table.rowCount()):
        cells = "".join(
            f"<td>{table.item(r, c).text() if table.item(r, c) else ''}</td>"
            for c in range(table.columnCount()))
        rows.append(f"<tr>{cells}</tr>")
    return (f"<h2>{title}</h2><table border='1' cellspacing='0' cellpadding='3' "
            f"width='100%'><tr style='background:#eee'>{head}</tr>{''.join(rows)}</table>"
            f"<p style='color:#666;font-size:8pt'>Printed "
            f"{datetime.now().strftime('%d-%b-%Y %H:%M')}</p>")


def _print_table(parent: QWidget, title: str, table: QTableWidget, stem: str) -> None:
    path = documents.PRINT_DIR / f"{stem}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.pdf"
    documents.to_pdf(_table_to_html(title, table), path)
    _info(parent, "Print", f"Saved {path}")


# --------------------------------------------------------------------------
# shared pieces: job picker and header card
# --------------------------------------------------------------------------
class JobPicker(QWidget):
    """Type a job number or pick from the list. Emits the job id."""

    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lab = QLabel("Job No")
        lab.setObjectName("Muted")
        lay.addWidget(lab)
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo.setMinimumWidth(220)
        # Long labels ("28350 · NS-2968 · RUBY SINGH") must not widen the row.
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(28)
        # The styled combo's padding swallowed the first character of the text.
        self.combo.lineEdit().setTextMargins(6, 0, 0, 0)
        lay.addWidget(self.combo)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setToolTip("Refresh the job list")
        self.btn_refresh.clicked.connect(self.refresh)
        lay.addWidget(self.btn_refresh)
        lay.addStretch(1)
        self.combo.currentIndexChanged.connect(self._picked)
        self.combo.lineEdit().returnPressed.connect(self._jump)
        self.refresh()

    def _picked(self, _i: int) -> None:
        # Show the start of the label (the job number), not its tail.
        self.combo.lineEdit().setCursorPosition(0)
        self.changed.emit(self.combo.currentData())

    def refresh(self) -> None:
        current = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        with SessionLocal() as s:
            jobs = list(s.scalars(select(Job).where(Job.status != "cancelled")))

            def order(job) -> tuple:
                # Jobs on the floor first, newest first - what F11 is reached
                # for. A job number that is not a whole number (a stray text
                # value in the file) must not take the screen down with it.
                try:
                    n = int(job.job_no)
                except (TypeError, ValueError):
                    n = -1
                return (job.status != "in_progress", -n)

            jobs.sort(key=order)
            for job in jobs:
                self.combo.addItem(job.label, job.id)
        comp = QCompleter([self.combo.itemText(i) for i in range(self.combo.count())], self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.combo.setCompleter(comp)
        idx = self.combo.findData(current) if current is not None else 0
        self.combo.setCurrentIndex(max(idx, 0))
        self.combo.blockSignals(False)
        self.combo.lineEdit().setCursorPosition(0)
        self.changed.emit(self.combo.currentData())

    def _jump(self) -> None:
        text = self.combo.currentText().strip()
        for i in range(self.combo.count()):
            if self.combo.itemText(i).split(" · ")[0] == text or \
                    self.combo.itemText(i).lower() == text.lower():
                self.combo.setCurrentIndex(i)
                return

    def job_id(self) -> int | None:
        return self.combo.currentData()

    def set_job(self, job_id: int) -> None:
        idx = self.combo.findData(job_id)
        if idx < 0:
            self.refresh()
            idx = self.combo.findData(job_id)
        if idx >= 0:
            self.combo.setCurrentIndex(idx)
            self.combo.lineEdit().setCursorPosition(0)


class JobHeaderCard(QFrame):
    """Job No, SKU, client, order, metal, pcs, route and photo - the same card
    on every job screen (UX2)."""

    FIELDS = (("job_no", "Job No"), ("sku", "SKU"), ("c_ref", "C-Ref"),
              ("ord_ref", "Ord-Ref"), ("client", "Client"), ("order", "Ord No"),
              ("metal", "Metal"), ("pcs", "Pcs"), ("delivery", "Delivery"),
              ("route", "Route"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(18)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.values: dict[str, QLabel] = {}
        self._grid = grid
        self._labels: dict[str, QLabel] = {}
        for i, (key, label) in enumerate(self.FIELDS):
            r, c = divmod(i, 3)
            k = QLabel(label)
            k.setObjectName("Muted")
            v = QLabel("—")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            # A long route string or metal head wraps; it must never set the
            # minimum width of the whole screen.
            v.setWordWrap(True)
            v.setMinimumWidth(60)
            if key in ("job_no", "client"):
                f = v.font()
                f.setBold(True)
                v.setFont(f)
            self.values[key] = v
            self._labels[key] = k
            grid.addWidget(k, r, c * 2)
            grid.addWidget(v, r, c * 2 + 1)
        for c in range(3):
            grid.setColumnStretch(c * 2 + 1, 1)
        lay.addLayout(grid, 1)
        self.photo = QLabel("no photo")
        self.photo.setObjectName("ImageSlot")
        self.photo.setFixedSize(96, 96)
        self.photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._photo_path = ""
        # The product photo enlarges on click, as on the legacy screens (UX5).
        self.photo.mousePressEvent = lambda _e: self._enlarge()
        lay.addWidget(self.photo)

    def set_compact(self) -> None:
        """Two lines and a small photo (5 Nov T-10: Job History on one screen)."""
        g = self._grid
        for key, _l in self.FIELDS:
            g.removeWidget(self._labels[key])
            g.removeWidget(self.values[key])
        per_row = (len(self.FIELDS) + 1) // 2
        for i, (key, _l) in enumerate(self.FIELDS):
            r, c = divmod(i, per_row)
            g.addWidget(self._labels[key], r, c * 2)
            g.addWidget(self.values[key], r, c * 2 + 1)
            self.values[key].setWordWrap(key == "route")   # a long route wraps, never cut
        for c in range(per_row):
            g.setColumnStretch(c * 2 + 1, 1)
        g.setVerticalSpacing(2)
        self.layout().setContentsMargins(12, 6, 12, 6)
        self._photo_size = 48
        self.photo.setFixedSize(48, 48)
        if not self._photo_path:
            self.photo.setText("—")

    def set_legacy(self) -> None:
        """Laid out as the legacy Job History card (23 Nov): Job No / SKU /
        C-Ref / Ord-Ref down the left; the SKU, Client and Ord No / Dt boxed;
        the metal in large type with the PCS beside it, the route under it;
        the photo at the right."""
        g = self._grid
        for key, _l in self.FIELDS:
            g.removeWidget(self._labels[key])
            g.removeWidget(self.values[key])
        for c in range(8):
            g.setColumnStretch(c, 0)
        lay = self.layout()
        lay.removeItem(g)
        lay.removeWidget(self.photo)
        lab, val = self._labels, self.values

        def bold(w: QLabel, pt: int | None = None) -> QLabel:
            # The app style sheet sets label fonts, so size goes by style sheet.
            w.setStyleSheet("font-weight: 700;" + (f" font-size: {pt}px;" if pt else ""))
            return w
        left = QGridLayout()
        left.setVerticalSpacing(2)
        for r, key in enumerate(("job_no", "sku", "c_ref", "ord_ref")):
            left.addWidget(lab[key], r, 0)
            left.addWidget(bold(val[key], 13 if key in ("job_no", "sku") else None), r, 1)
        lay.addLayout(left)

        def boxed(*rows) -> QFrame:
            fr = QFrame()
            fr.setObjectName("LegacyBox")
            fr.setStyleSheet("QFrame#LegacyBox { border: 1px solid #C9CCD3; "
                             "border-radius: 4px; }")
            gl = QGridLayout(fr)
            gl.setContentsMargins(6, 2, 6, 2)
            gl.setVerticalSpacing(0)
            for r, items in enumerate(rows):
                for c, w in enumerate(items):
                    gl.addWidget(w, r, c)
            return fr
        self.sku_big = bold(QLabel("—"), 13)
        mid = QVBoxLayout()
        mid.setSpacing(2)
        mid.addWidget(boxed((self.sku_big,)))
        mid.addWidget(boxed((lab["client"], bold(val["client"])),
                            (lab["order"], bold(val["order"]))))
        lay.addLayout(mid, 2)
        self.metal_big = val["metal"]
        bold(self.metal_big, 15)
        lab["pcs"].setText("PCS")
        lab["pcs"].setAlignment(Qt.AlignmentFlag.AlignCenter)
        bold(val["pcs"], 18)
        val["pcs"].setAlignment(Qt.AlignmentFlag.AlignCenter)
        pcs = QVBoxLayout()
        pcs.setSpacing(0)
        pcs.addWidget(lab["pcs"])
        pcs.addWidget(val["pcs"])
        top = QHBoxLayout()
        top.addWidget(self.metal_big, 1)
        top.addLayout(pcs)
        rt = QFrame()
        rt.setObjectName("LegacyBox")
        rt.setStyleSheet("QFrame#LegacyBox { border: 1px solid #C9CCD3; border-radius: 4px; }")
        rl = QVBoxLayout(rt)
        rl.setContentsMargins(8, 2, 8, 2)
        rl.setSpacing(0)
        rl.addLayout(top)
        bold(val["route"])
        rl.addWidget(val["route"])
        dl = QHBoxLayout()
        dl.addWidget(lab["delivery"])
        dl.addWidget(val["delivery"], 1)
        rl.addLayout(dl)
        lay.addWidget(rt, 3)
        lab["metal"].hide()
        lab["route"].hide()
        self._photo_size = 64
        self.photo.setFixedSize(64, 64)
        lay.addWidget(self.photo)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(10)
        left.setVerticalSpacing(0)
        self._legacy = True

    def _enlarge(self) -> None:
        if not self._photo_path:
            return
        big = QLabel()
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        big.setPixmap(photo_cache.load(self._photo_path).scaled(
            720, 720, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        show_in_dialog(self, big, "Photo", (760, 760))

    def clear(self) -> None:
        for v in self.values.values():
            v.setText("—")
        self.photo.setPixmap(QPixmap())
        self.photo.setText("no photo")

    def set_job(self, session, job: Job | None) -> None:
        if job is None:
            self.clear()
            return
        sku = session.get(ProductSku, job.product_sku_id) if job.product_sku_id else None
        order = session.get(Order, job.order_id) if job.order_id else None
        client = session.get(Account, job.account_id) if job.account_id else None
        metal = session.get(Metal, job.metal_id) if job.metal_id else None
        vals = {
            "job_no": str(job.job_no),
            "sku": sku.sku_code if sku else "",
            "c_ref": job.c_ref, "ord_ref": order.ref if order else "",
            "client": client.name if client else "stock",
            # A repair job says which piece it repairs, or that none was
            # picked on Repair List - then no old stones come with it (16 Nov).
            "order": (f"{order.order_no} dt {_s(order.order_date)}" if order else "") + (
                f"  ·  REPAIR of Stock {job.old_stock_no}" if job.repair_item_id else
                "  ·  REPAIR - no piece picked (Order ▸ Repair List)"
                if order is not None and order.is_repair else ""),
            "metal": (f"{metal.name} {metal.print_on_tag} {job.colour}-".strip()
                      if metal else job.colour),
            "pcs": str(job.pcs),
            "delivery": _s(job.prod_del_date or (order.delivery_date if order else None)),
            "route": (production.route_string(session, job) or "(not mapped)")
            + (f"  ·  merged with {', '.join(map(str, production.merged_with(session, job)))}"
               if job.merge_group else ""),
        }
        for k, v in vals.items():
            self.values[k].setText(v or "—")
        if getattr(self, "_legacy", False):
            self.sku_big.setText(sku.sku_code if sku else "—")
            self.values["pcs"].setText(f"{Decimal(str(job.pcs or 0)).normalize():f}")
        path = sku.photo if sku else ""
        pix = photo_cache.load(path)
        self._photo_path = path if not pix.isNull() else ""
        self.photo.setCursor(Qt.CursorShape.PointingHandCursor if self._photo_path
                             else Qt.CursorShape.ArrowCursor)
        self.photo.setToolTip("Click to enlarge" if self._photo_path else "")
        if not pix.isNull():
            self.photo.setText("")
            n = getattr(self, "_photo_size", 96)
            self.photo.setPixmap(pix.scaled(n, n, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
        else:
            self.photo.setPixmap(QPixmap())
            self.photo.setText("no photo")


class _Screen(QWidget):
    """Common frame: title, an optional job picker and a header card."""

    open_requested = Signal(str)
    close_requested = Signal()

    def __init__(self, title: str, with_picker: bool = True, parent=None,
                 scroll: bool = False, pin_header: bool = False):
        super().__init__(parent)
        self.user = None
        self.job_id: int | None = None
        top_lay = None
        if scroll and pin_header:
            # The title, buttons and job card stay put; only what is below them
            # scrolls (19 Nov: Job History's product details fixed on top).
            wrap = QVBoxLayout(self)
            wrap.setContentsMargins(0, 0, 0, 0)
            wrap.setSpacing(0)
            top = QWidget()
            top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            top_lay = QVBoxLayout(top)
            top_lay.setContentsMargins(24, 20, 24, 6)
            top_lay.setSpacing(10)
            wrap.addWidget(top)
            self.scroll_area = QScrollArea()
            self.scroll_area.setObjectName("FormScroll")
            self.scroll_area.setWidgetResizable(True)
            self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body = QWidget()
            body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.scroll_area.setWidget(body)
            wrap.addWidget(self.scroll_area, 1)
            self.outer = QVBoxLayout(body)
        elif scroll:
            # The whole screen scrolls like a page, so grids can show every
            # row instead of hiding them behind small inner scroll areas.
            wrap = QVBoxLayout(self)
            wrap.setContentsMargins(0, 0, 0, 0)
            self.scroll_area = QScrollArea()
            self.scroll_area.setObjectName("FormScroll")
            self.scroll_area.setWidgetResizable(True)
            self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body = QWidget()
            body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.scroll_area.setWidget(body)
            wrap.addWidget(self.scroll_area)
            self.outer = QVBoxLayout(body)
        else:
            self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(24, 6 if top_lay is not None else 20, 24, 20)
        self.outer.setSpacing(10)
        head = top_lay if top_lay is not None else self.outer
        h1 = QLabel(title)
        h1.setObjectName("H1")
        head.addWidget(h1)
        # Two rows of buttons, not one: the things done to the job (issue,
        # receive, return...) sit beside the job picker; prints, reports and
        # links to other screens go on a second row. One row of nine buttons
        # plus the picker is wider than a laptop's content area, and Qt then
        # clips the whole screen - the last buttons and the last table columns
        # simply fall off the right edge.
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(8)
        # Wraps onto a second line on a narrow screen (6 Oct: the Sale screen's
        # button row made the window wider than a 1366-px laptop).
        from diagold.ui.flow import FlowLayout
        self.secondary = FlowLayout(spacing=8)
        self.picker: JobPicker | None = None
        self._one_row = with_picker
        self._n_first = 0
        if with_picker:
            self.picker = JobPicker()
            self.picker.changed.connect(self._on_job)
            self.job_id = self.picker.job_id()  # the first emit happened before connect
            self.toolbar.addWidget(self.picker)
            # Every button on the Job No line (23 Nov: Show Pending / Save /
            # Edit / Delete / Print / Exit together, no second row under the
            # job); a long set wraps beside the picker, never off the screen.
            box = QWidget()
            box.setLayout(self.secondary)
            self.toolbar.addWidget(box, 1)
            head.addLayout(self.toolbar)
        else:
            head.addLayout(self.toolbar)
            head.addLayout(self.secondary)
        self.secondary.addStretch(1)
        self.header = JobHeaderCard()
        head.addWidget(self.header)
        if with_picker:
            self.header.set_compact()       # two lines: the grid moves up (23 Nov)

    def button(self, label: str, slot: Callable, primary: bool = False,
               secondary: bool = False) -> QPushButton:
        b = QPushButton(label)
        if primary:
            b.setObjectName("Primary")
        b.clicked.connect(slot)
        from diagold.ui.shortcuts import bind
        bind(b)                       # Alt+A Add, Ctrl+S Save ... (4 Dec)
        if self._one_row:
            # the main actions first, then the rest, all on the Job No line
            if secondary:
                self.secondary.insertWidget(self.secondary.count(), b)
            else:
                self.secondary.insertWidget(self._n_first, b)
                self._n_first += 1
        elif secondary:
            # keep the stretch first so these sit against the right edge
            self.secondary.insertWidget(self.secondary.count(), b)
        else:
            self.toolbar.addWidget(b)
        return b

    def _on_job(self, job_id) -> None:
        self.job_id = job_id
        self.refresh()

    def refresh(self) -> None:  # pragma: no cover - overridden
        pass

    def show_job(self, job_id: int) -> None:
        if self.picker is not None:
            self.picker.set_job(job_id)


# --------------------------------------------------------------------------
# Job History (T-01)
# --------------------------------------------------------------------------
ISSUE_COLS = [("vr_date", "Date"), ("vr_time", "Time"), ("vr_no", "VrNo"), ("pcs", "Pcs"),
              ("gross_wt", "G-Wt"), ("net_wt", "N-Wt"), ("stone_wt", "Stone"),
              ("extra", "Extra"), ("finding", "Finding"), ("mould", "Mould"),
              ("wip_value", "WIP Value"), ("del_date", "Del-Date")]
# Legacy Job History order (23 Nov screenshot): the issue side ends with
# Del-Date, the receive side starts with its Date; Loss (g) / Loss % follow.
RECEIVE_COLS = [("vr_date", "Date"), ("vr_time", "Time"), ("vr_no", "VrNo"), ("pcs", "Pcs"), ("gross_wt", "G-Wt"), ("net_wt", "N-Wt"),
                ("rej_pcs", "Rej Pcs"), ("rej_wt", "Rej Wt"), ("scrap", "Scrap"),
                ("dust", "Dust"), ("allow_loss_pct", "Alw L %"), ("labour", "Labour")]


class StoneBagDialog(QDialog):
    """F3 on an issue / receive voucher - the "Stone Job Bag" pop-up (28 Sept
    §4.7, 12 Oct video): the job's stone lines with their setting type and
    price. On an issue, the pieces and carats going to the karigar (a pearl
    or sarafa line may go by weight only, pcs 0). On a receive, per stone the
    Return / Break / Loss pieces and carats - the rest count as set."""

    ISSUE_COLS = (("pcs", "Issue Pcs"), ("wt", "Issue Cts"))
    RECEIVE_COLS = (("pcs", "Return Pcs"), ("wt", "Return Cts"), ("break_pcs", "Break Pcs"),
                    ("break_wt", "Break Cts"), ("lost_pcs", "Loss Pcs"), ("lost_wt", "Loss Cts"))

    def __init__(self, job_id: int, kind: str, worker_id: int | None,
                 current: dict[int, Any], parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setWindowTitle("Stone Job Bag (F3)")
        self.setMinimumSize(980, 400)
        lay = QVBoxLayout(self)
        issue = kind == "issue"
        note = QLabel("Pieces / carats going to the karigar with this step (from the bag's "
                      "balance). A line by weight only (pearls, sarafa) takes carats with 0 pcs."
                      if issue else
                      "What the karigar hands back - whole (Return), broken (Break) or lost "
                      "(Loss). Leave the carats blank to take the average weight. What stays "
                      "with the piece is set, and N-Wt = G-Wt less those stones x 0.2 g.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        self.edit_cols = self.ISSUE_COLS if issue else self.RECEIVE_COLS
        self.fixed = ["Stone", "Size", "S Type", "Setting Type", "Setting Price",
                      "In bag Pcs" if issue else "With karigar Pcs",
                      "In bag Cts" if issue else "With karigar Cts"]
        self.grid = _table(self.fixed + [h for _k, h in self.edit_cols])
        self.rows: list[int] = []
        self._caps: list[tuple[int, Decimal]] = []
        with SessionLocal() as s:
            job = s.get(Job, job_id)
            for b in production.bag_ledger(s, job):
                if issue:
                    cap = b["bal"]
                else:
                    cap = production.out_with_worker(b.line, worker_id) if worker_id \
                        else (0, Decimal("0"))
                if cap[0] <= 0 and cap[1] <= 0:
                    continue
                st = s.get(SettingType, b.line.setting_type_id) if b.line.setting_type_id \
                    else None
                rate, _src = production.setting_rate(s, b.line.setting_type_id, date.today())
                r = self.grid.rowCount()
                self.grid.insertRow(r)
                self.rows.append(b.line.id)
                self._caps.append((cap[0], Decimal(str(cap[1]))))
                for c, v in enumerate([b.line.particulars, b.line.size, b.line.s_type,
                                       st.name if st else "—", f"{rate:,.2f}", cap[0],
                                       f"{Decimal(str(cap[1])):.3f}"]):
                    it = _item(v, right=c >= 4)
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    self.grid.setItem(r, c, it)
                spec = production.stone_spec(current.get(b.line.id, 0))
                for j, (k, _h) in enumerate(self.edit_cols):
                    v = spec[k]
                    it = _item(v if v else "", TINT_RECEIVE, right=True)
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                                | Qt.ItemFlag.ItemIsEditable)
                    self.grid.setItem(r, len(self.fixed) + j, it)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        _fit_columns(self.grid, 0)
        lay.addWidget(self.grid, 1)
        if not self.rows:
            lay.addWidget(QLabel("Nothing to show - the bag holds no stones for this."
                                 if issue else "This karigar holds no stones from this job."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        fill = buttons.addButton("All" if issue else "Click For Return All Stone",
                                 QDialogButtonBox.ButtonRole.ActionRole)
        fill.clicked.connect(self._fill_all)
        if not issue:
            none = buttons.addButton("None back", QDialogButtonBox.ButtonRole.ActionRole)
            none.clicked.connect(self._clear)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _fill_all(self) -> None:
        base = len(self.fixed)
        for r, (pcs, wt) in enumerate(self._caps):
            self.grid.item(r, base).setText(str(pcs) if pcs else "")
            self.grid.item(r, base + 1).setText(f"{wt:.3f}" if wt else "")

    def _clear(self) -> None:
        for r in range(self.grid.rowCount()):
            for j in range(len(self.edit_cols)):
                self.grid.item(r, len(self.fixed) + j).setText("")

    def _ok(self) -> None:
        self.values: dict[int, dict[str, Any]] = {}
        base = len(self.fixed)
        for r, line_id in enumerate(self.rows):
            spec: dict[str, Any] = {}
            name = f"{self.grid.item(r, 0).text()} {self.grid.item(r, 1).text()}".strip()
            for j, (k, h) in enumerate(self.edit_cols):
                text = self.grid.item(r, base + j).text().strip().replace(",", "")
                if not text:
                    continue
                try:
                    v = int(text) if k.endswith("pcs") else Decimal(text)
                except (ValueError, ArithmeticError):
                    _warn(self, "Stone Job Bag", f"{name}: {h} must be a number.")
                    return
                if v < 0:
                    _warn(self, "Stone Job Bag", f"{name}: {h} cannot be negative.")
                    return
                if v:
                    spec[k] = v
            if not spec:
                continue
            cap_pcs, cap_wt = self._caps[r]
            pcs = sum(int(spec.get(k, 0)) for k in ("pcs", "break_pcs", "lost_pcs"))
            wt = sum((Decimal(str(spec.get(k, 0))) for k in ("wt", "break_wt", "lost_wt")),
                     Decimal("0"))
            if pcs > cap_pcs or wt > cap_wt + Decimal("0.001"):
                _warn(self, "Stone Job Bag",
                      f"{name}: at most {cap_pcs} pcs / {cap_wt:.3f} ct "
                      + ("are in the bag." if self.kind == "issue" else "are with the karigar."))
                return
            self.values[line_id] = spec
        self.accept()


class MetalLinesDialog(QDialog):
    """F5 Metal, as the legacy pop-up under the voucher (24 Nov video): a grid
    headed by the job's SKU - Location, MtType, Metal, Title, Color, Pcs,
    Weight, Price, Amount - one row per location / metal, totals under it.

    On an issue the metal leaves each location for the karigar and the total
    is the line's Issue ExtraMt; on a receipt (Rtn Pcs / Rtn Wt) it is the
    metal he hands back, into the location (F5-R on its ledger). The first
    row starts on MISCELLANEOS and the job's metal, as the legacy one; Enter
    on the last Weight or Add Row (Ctrl+N) opens the next row."""

    def __init__(self, current: list[dict], parent=None, kind: str = "issue",
                 job_id: int | None = None):
        super().__init__(parent)
        self.kind = kind
        issue = kind == "issue"
        self.setWindowTitle("Metal (F5)" if issue else "Metal Return (F5)")
        self.setMinimumWidth(900)
        self._job_metal: int | None = None
        sku = ""
        with SessionLocal() as s:
            locs = list(s.scalars(select(Location).where(Location.is_active == True)
                                  .order_by(Location.name)))
            self._locations = [(l.name, l.id) for l in locs]
            metals = list(s.scalars(select(Metal).where(Metal.is_active == True)
                                    .order_by(Metal.name)))
            self._metals = [(m.name, m.id) for m in metals]
            self._metal_info = {m.id: (m.print_on_tag or "", m.colour or "",
                                       float(production.metal_price(s, m.id) or 0))
                                for m in metals}
            misc = next((l.id for l in locs if l.name.strip().lower().startswith("miscellan")),
                        None)
            self._default_loc = misc
            if job_id:
                job = s.get(Job, job_id)
                if job is not None:
                    self._job_metal = job.metal_id
                    sku = job.product_sku.sku_code if job.product_sku else ""
        box = QVBoxLayout(self)
        head = QLabel(sku or ("Metal issued with the step" if issue else "Metal returned"))
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.setStyleSheet("font-weight:700; font-size:14px;")
        box.addWidget(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(4)
        heads = ("Location", "MtType", "Metal", "Title", "Color",
                 "Pcs" if issue else "Rtn Pcs", "Weight" if issue else "Rtn Wt",
                 "Price", "Amount", "")
        for c, h in enumerate(heads):
            lab = QLabel(h)
            lab.setStyleSheet("font-weight:600;")
            self.grid.addWidget(lab, 0, c)
        for c, st in ((0, 3), (2, 3), (5, 1), (6, 2), (7, 2), (8, 2)):
            self.grid.setColumnStretch(c, st)
        box.addLayout(self.grid)
        self.total = QLabel()
        self.rows: list[dict] = []
        for c in current or []:
            self._add_row(c)
        if not self.rows:
            self._add_row()
        bar = QHBoxLayout()
        add = QPushButton("Add Row  (Ctrl+N)")
        add.setAutoDefault(False)
        add.clicked.connect(lambda: self._add_row(focus=True))
        bar.addWidget(add)
        bar.addStretch(1)
        self.total.setStyleSheet("font-weight:600;")
        bar.addWidget(self.total)
        box.addLayout(bar)
        hint = QLabel("Each row leaves its location's stock for the karigar (worker metal "
                      "ledger); the total weight is the Issue ExtraMt of this line." if issue else
                      "Metal the karigar hands back: each row goes into its location's stock "
                      "(F5-R on its ledger) and off his metal balance; it is not counted as "
                      "loss on the step.")
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        box.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for b_ in buttons.buttons():
            b_.setAutoDefault(False)
            b_.setDefault(False)
        box.addWidget(buttons)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self._add_row(focus=True))
        self._sum()
        QTimer.singleShot(0, lambda: self.rows[-1]["weight"].setFocus())

    def _add_row(self, c: dict | None = None, focus: bool = False) -> None:
        loc, met = QComboBox(), QComboBox()
        for name, i in self._locations:
            loc.addItem(name, i)
        for name, i in self._metals:
            met.addItem(name, i)
        mt = QLabel("Actual")
        title, colour, amount = QLabel(), QLabel(), QLabel()
        amount.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        pcs = QSpinBox()
        pcs.setRange(0, 100000)
        wt = QDoubleSpinBox()
        wt.setDecimals(3)
        wt.setRange(0, 1_000_000)
        price = QDoubleSpinBox()
        price.setDecimals(2)
        price.setRange(0, 100_000_000)
        rm = QToolButton()
        rm.setText("\u2715")
        rm.setToolTip("Remove this row")
        rm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row = {"location": loc, "metal": met, "mt": mt, "title": title, "colour": colour,
               "pcs": pcs, "weight": wt, "price": price, "amount": amount, "rm": rm}

        def metal_changed(_i=0) -> None:
            t, col, rate = self._metal_info.get(met.currentData(), ("", "", 0.0))
            title.setText(t)
            colour.setText(col)
            price.setValue(rate)
            self._sum()

        met.currentIndexChanged.connect(metal_changed)
        if c:
            loc.setCurrentIndex(max(loc.findData(c.get("location_id")), 0))
            met.setCurrentIndex(max(met.findData(c.get("metal_id")), 0))
            wt.setValue(float(c.get("weight") or 0))
            pcs.setValue(int(c.get("pcs") or 0))
        else:
            if self._default_loc and not self.rows:
                loc.setCurrentIndex(max(loc.findData(self._default_loc), 0))
            elif self.rows:
                loc.setCurrentIndex(self.rows[-1]["location"].currentIndex())
            want = self.rows[-1]["metal"].currentData() if self.rows else self._job_metal
            if want:
                met.setCurrentIndex(max(met.findData(want), 0))
        metal_changed()
        if c and c.get("price") not in (None, ""):
            price.setValue(float(c["price"]))
        rm.clicked.connect(lambda: self._remove(row))
        wt.valueChanged.connect(self._sum)
        price.valueChanged.connect(self._sum)
        pcs.valueChanged.connect(self._sum)
        wt.returnPressed.connect(lambda: self._enter_on(row))
        r = self.grid.rowCount()
        for col, w in enumerate((loc, mt, met, title, colour, pcs, wt, price, amount, rm)):
            self.grid.addWidget(w, r, col)
        self.rows.append(row)
        self._sum()
        if focus:
            loc.setFocus()

    def _enter_on(self, row: dict) -> None:
        """Enter on the last row's weight: the next row, as the legacy grid."""
        if row is self.rows[-1] and row["weight"].value() > 0:
            self._add_row(focus=True)

    def _remove(self, row: dict) -> None:
        if len(self.rows) == 1:         # the last row is only cleared
            row["weight"].setValue(0)
            row["pcs"].setValue(0)
            return
        for w in (v for v in row.values() if isinstance(v, QWidget)):
            self.grid.removeWidget(w)
            w.hide()
            w.deleteLater()
        self.rows.remove(row)
        self._sum()

    def _sum(self, *_a) -> None:
        tp, tw, ta = 0, Decimal("0"), Decimal("0")
        for r in self.rows:
            w = Decimal(str(r["weight"].value()))
            amt = (w * Decimal(str(r["price"].value()))).quantize(Decimal("0.01"))
            r["amount"].setText(f"{amt:,.2f}" if amt else "")
            tp += r["pcs"].value()
            tw += w
            ta += amt
        self.total.setText(f"Total  {tp} pcs  ·  {tw:.3f} g  ·  {ta:,.2f}")

    def lines(self) -> list[dict]:
        return [{"location_id": r["location"].currentData(),
                 "metal_id": r["metal"].currentData(),
                 "weight": Decimal(str(r["weight"].value())), "pcs": r["pcs"].value(),
                 "price": Decimal(str(r["price"].value()))}
                for r in self.rows if r["weight"].value() > 0]


class VoucherDialog(QDialog):
    """Post one issue or receive voucher on a job step. F3 Stone, F4 Finding,
    F5 Metal and F7 Mould work as on the legacy voucher (28 Sept UX4)."""

    def __init__(self, job_id: int, kind: str, user_id: int | None, parent=None):
        super().__init__(parent)
        self.job_id, self.kind, self.user_id = job_id, kind, user_id
        self.setWindowTitle("Issue to worker" if kind == "issue" else "Receive from worker")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.step = QComboBox()
        self.worker = QComboBox()
        self._bearing: dict[int, bool] = {}
        first_free = None
        with SessionLocal() as s:
            job = s.get(Job, job_id)
            for st in job.steps:
                p = s.get(ManufacturingProcess, st.process_id)
                open_iss = production.open_issue(s, st)
                tag = " (out)" if open_iss else ""
                if not st.weight_bearing:
                    tag += " — design only, no weights"
                self._bearing[st.id] = bool(st.weight_bearing)
                self.step.addItem(f"{st.seq} · {p.name if p else '?'}{tag}", st.id)
                avail = production.step_available(s, job, st)
                if avail > 0 and (open_iss or avail < Decimal(job.pcs or 1)):
                    self.step.setItemText(self.step.count() - 1, self.step.itemText(
                        self.step.count() - 1) + f" — {avail.normalize():f} pc to issue")
                if kind == "issue" and first_free is None and st.weight_bearing and avail > 0:
                    first_free = self.step.count() - 1
                if kind == "receive" and open_iss:
                    self.step.setCurrentIndex(self.step.count() - 1)
                    w = s.get(Account, open_iss.worker_id)
                    self._default_worker = open_iss.worker_id
            for w in _workers(s):
                self.worker.addItem(w.name, w.id)
        if getattr(self, "_default_worker", None):
            i = self.worker.findData(self._default_worker)
            if i >= 0:
                self.worker.setCurrentIndex(i)
        with SessionLocal() as s:
            nxt, out = production.current_step(s, s.get(Job, job_id))
        nxt_i = self.step.findData(nxt.id) if nxt is not None else -1
        if kind == "issue" and first_free is not None and out is not None:
            self.step.setCurrentIndex(first_free)       # a part ready for the next step
        elif kind == "issue" and nxt_i >= 0 and out is None:
            # Open on the job's next step in route order (19 Oct: the process
            # sequence) - CAD / CAMMING too, they just carry no weights.
            self.step.setCurrentIndex(nxt_i)
        elif kind == "issue" and first_free is not None:
            self.step.setCurrentIndex(first_free)
        self.date = QDateEdit(_qdate(None))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.time = QLineEdit(datetime.now().strftime("%H:%M"))
        self.time.setMaximumWidth(80)
        # Pcs may be a part of the piece (0.5 of 1 pc, 19 Nov): it starts at what
        # the step can move now; fewer is a part going out / coming back.
        self.pcs = QDoubleSpinBox()
        self.pcs.setDecimals(3)
        self.pcs.setRange(0, 100000)
        self.pcs.setValue(1)
        self._full = Decimal(1)
        self.gross = self._wt()
        self.net = self._wt()
        # Net follows Gross - stones in the piece / 5 (5 Nov T-02) until it is
        # typed over by hand.
        self._net_by_hand = False
        self._setting_net = False
        self.gross.valueChanged.connect(lambda _v: self._net_from_gross())
        self.net.valueChanged.connect(self._net_typed)
        # Allowed loss % (28 Sept R5): starts on the process master's figure
        # (a receive on its issue's) and can be changed for this line.
        self.allow = QDoubleSpinBox()
        self.allow.setDecimals(4)
        self.allow.setRange(0, 99.9999)
        self.allow.setSuffix(" %")
        # Split a step across karigars (5 Oct §4.15): the share of the job's
        # pieces this issue carries - 0 = all that is left of the step.
        self.share = QDoubleSpinBox()
        self.share.setDecimals(3)
        self.share.setRange(0, 100000)
        self.share.setSpecialValueText("all that is left")
        self.share.setToolTip("Split the step: e.g. 0.4 to one karigar now and 0.1 to "
                              "another. Each receives back his own share.")
        form.addRow("Process step *", self.step)
        form.addRow("Worker *", self.worker)
        if kind == "issue":
            form.addRow("Split share (pcs)", self.share)
        else:
            # A part back (19 Nov, legacy job 30083: 1 pc out, 0.5 + 0.5 back).
            self.share.setSpecialValueText("all that is still out")
            self.share.setToolTip("Only part of the piece back now: e.g. 0.5 of 1 pc. The "
                                  "rest stays with the karigar; this part goes on by itself.")
            form.addRow("Pcs back (part)", self.share)
        form.addRow("Date", self.date)
        form.addRow("Time", self.time)
        form.addRow("Pcs", self.pcs)
        form.addRow("Gross Wt (g)", self.gross)
        form.addRow("Net Wt (g)", self.net)
        self._iss: tuple = (None, None)
        if kind == "receive":
            # What went out on this step, in view while the weight back is
            # typed; it starts at that, "Same as issued" puts it back (17 Nov T-03).
            row = QHBoxLayout()
            self.issued = QLabel("")
            row.addWidget(self.issued, 1)
            same = QPushButton("Same as issued")
            same.clicked.connect(self._same_as_issued)
            row.addWidget(same)
            form.addRow("Issued", row)
        form.addRow("Allow Loss %", self.allow)
        self.extra: dict[str, QWidget] = {}
        if kind == "issue":
            for key, label in (("stone_wt", "Stone Wt"), ("extra", "Extra"),
                               ("finding", "Finding"), ("mould", "Mould"),
                               ("wip_value", "WIP Value")):
                self.extra[key] = self._wt(2 if key == "wip_value" else 3)
                form.addRow(label, self.extra[key])
        else:
            self.extra["del_date"] = QDateEdit(_qdate(None))
            self.extra["del_date"].setCalendarPopup(True)
            self.extra["del_date"].setDisplayFormat("yyyy-MM-dd")
            form.addRow("Del-Date", self.extra["del_date"])
            self.extra["rej_pcs"] = QSpinBox()
            self.extra["rej_pcs"].setRange(0, 100000)
            form.addRow("Rej Pcs", self.extra["rej_pcs"])
            for key, label in (("rej_wt", "Rej Wt"), ("scrap", "Scrap"), ("dust", "Dust")):
                self.extra[key] = self._wt()
                form.addRow(label, self.extra[key])
        self.remark = QLineEdit()
        form.addRow("Narration", self.remark)
        # Hot-key pop-ups, as on the legacy voucher line.
        self.stone_moves: dict[int, int] = {}
        self.metal_lines: list[dict] = []
        keys = QHBoxLayout()
        b3 = QPushButton("F3 Stone")
        b3.clicked.connect(self._stones)
        keys.addWidget(b3)
        if kind == "issue":
            b4 = QPushButton("F4 Finding")
            b4.clicked.connect(lambda: self.extra["finding"].setFocus())
            b5 = QPushButton("F5 Metal")
            b5.clicked.connect(self._metal)
            b7 = QPushButton("F7 Mould")
            b7.clicked.connect(lambda: self.extra["mould"].setFocus())
            for b in (b4, b5, b7):
                keys.addWidget(b)
            QShortcut(QKeySequence("F4"), self, activated=lambda: self.extra["finding"].setFocus())
            QShortcut(QKeySequence("F7"), self, activated=lambda: self.extra["mould"].setFocus())
        else:
            # F5 on a receipt: metal returned by the karigar (24 Nov).
            b5 = QPushButton("F5 Metal Return")
            b5.clicked.connect(self._metal)
            keys.addWidget(b5)
        QShortcut(QKeySequence("F5"), self, activated=self._metal)
        QShortcut(QKeySequence("F3"), self, activated=self._stones)
        keys.addStretch(1)
        form.addRow("", keys)
        self.picked = QLabel("")
        self.picked.setObjectName("Muted")
        self.picked.setWordWrap(True)
        form.addRow("", self.picked)
        if kind == "receive":
            # Mt Bal: what the karigar holds in metal, before this receipt.
            self.mt_bal = QLabel("")
            form.addRow("Mt Bal", self.mt_bal)
            self.worker.currentIndexChanged.connect(lambda _i: self._show_mt_bal())
            self._show_mt_bal()
        self.hint = QLabel("")
        self.hint.setObjectName("Muted")
        self.hint.setWordWrap(True)
        form.addRow("", self.hint)
        self.step.currentIndexChanged.connect(lambda _i: self._step_changed())
        # The karigar's own Allow Loss % for the process (17 Nov T-01).
        self.worker.currentIndexChanged.connect(lambda _i: self._refresh_allow())
        self._step_changed()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _step_changed(self) -> None:
        """A design-only step takes no weights: grey the boxes and say why,
        rather than letting the figures be typed and refusing the save."""
        bearing = self._bearing.get(self.step.currentData(), True)
        self._refresh_allow()
        self._refresh_pcs()
        self.allow.setEnabled(bearing)
        for w in (self.gross, self.net):
            w.setEnabled(bearing)
            if not bearing:
                w.setValue(0)
            w.setToolTip("" if bearing else "This step carries no metal weight.")
        if bearing and self.kind == "issue":
            # The next process goes out at what came back last (19 Oct meeting,
            # item 1: after a receipt with loss the next issue must pick the
            # new gross / net by itself).
            with SessionLocal() as s:
                job_ = s.get(Job, self.job_id)
                st_ = next((x for x in job_.steps if x.id == self.step.currentData()), None)
                # The part's own weight when parts go on separately (19 Nov).
                gross, net = (production.available_weights(s, job_, st_) if st_ is not None
                              else production.last_weights(s, job_))
            self._setting_net = True       # the carried-forward pair, as weighed
            self.gross.setValue(float(gross or 0))
            self.net.setValue(float(net or 0))
            self._setting_net = False
        if self.kind == "receive":
            self._iss = (None, None)
            text = ""
            with SessionLocal() as s:
                job = s.get(Job, self.job_id)
                step = next((st for st in job.steps if st.id == self.step.currentData()), None)
                issue = production.open_issue(s, step) if step is not None else None
                if issue is not None and bearing:
                    # Unweighed issue with Extra metal: that metal (19 Nov).
                    self._iss = production.issued_weights(issue)
                    who = s.get(Account, issue.worker_id) if issue.worker_id else None
                    g, n = (f"{Decimal(str(x)):.3f}" if x is not None else "—"
                            for x in self._iss)
                    text = f"G-Wt {g}  ·  N-Wt {n}   (Vr {issue.vr_no}" + (
                        f", {who.name})" if who else ")")
            self.issued.setText(text)
            if bearing:
                self._same_as_issued()
        self.hint.setText(
            "Loss is derived from what comes back: issued net − received net − scrap − dust. "
            "The karigar is allowed Allow Loss % of the net weight received back."
            if bearing else
            "This step is design only (no metal goes out or comes back), so the weight "
            "boxes are off. Pick a step like CASTING or HandMade to enter weights.")

    def _refresh_pcs(self) -> None:
        """Pcs: all the step can move now - the part still out on a receipt,
        what came back from the step before on an issue."""
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            step = next((st for st in job.steps if st.id == self.step.currentData()), None)
            if step is None:
                return
            if self.kind == "receive":
                issue = production.open_issue(s, step)
                full = production.issue_left(s, job, issue) if issue is not None \
                    else Decimal(job.pcs or 1)
            else:
                full = production.step_available(s, job, step) or Decimal(job.pcs or 1)
        self._full = full
        self.pcs.setValue(float(full))

    def _refresh_allow(self) -> None:
        """Allow Loss %: the karigar's figure for the process, else the
        issue's, else the process master's."""
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            step = next((st for st in job.steps if st.id == self.step.currentData()), None)
            if step is None:
                return
            issue = production.open_issue(s, step) if self.kind == "receive" else None
            self.allow.setValue(float(production.default_allow_loss_pct(
                s, step, issue, self.worker.currentData())))

    def _same_as_issued(self) -> None:
        gross, net = self._iss
        if gross is None and net is None:
            return
        self._setting_net = True
        self.gross.setValue(float(gross or 0))
        self.net.setValue(float(net or 0))
        self._setting_net = False

    def _show_mt_bal(self) -> None:
        wid = self.worker.currentData()
        if not wid:
            self.mt_bal.setText("—")
            return
        from diagold.services.reports import fy_range
        a, b = fy_range()
        with SessionLocal() as s:
            rows = production.worker_metal_ledger(s, a, b, worker_id=wid)
        if not rows:
            self.mt_bal.setText("0.000 g")
            return
        last = rows[-1]
        self.mt_bal.setText(f"<b>{last['bal_wt']} g</b> · fine {last['bal_fine']}")

    def _stones(self) -> None:
        dlg = StoneBagDialog(self.job_id, self.kind, self.worker.currentData(),
                             self.stone_moves, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.stone_moves = dlg.values
            self._show_picked()
            self._net_from_gross()

    def _net_typed(self, _v) -> None:
        if not self._setting_net:
            self._net_by_hand = True

    def _net_from_gross(self) -> None:
        if self._net_by_hand or self._setting_net or not self.gross.isEnabled():
            return
        with SessionLocal() as s:
            net = production.net_for_gross(s, s.get(Job, self.job_id), self.gross.value(),
                                           self.kind, self.stone_moves)
        self._setting_net = True
        self.net.setValue(float(net or 0))
        self._setting_net = False

    def _metal(self) -> None:
        dlg = MetalLinesDialog(self.metal_lines, self, self.kind, self.job_id)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.metal_lines = dlg.lines()
            self._show_picked()

    def _show_picked(self) -> None:
        parts = []
        if self.stone_moves:
            n = sum(production.stone_spec(v)["pcs"] for v in self.stone_moves.values())
            parts.append(f"F3: {n} stone pcs "
                         + ("to issue" if self.kind == "issue" else "coming back"))
        for m in self.metal_lines:
            parts.append(f"F5: {m['weight']} g metal"
                         + ("" if self.kind == "issue" else " back"))
        self.picked.setText("  ·  ".join(parts))

    @staticmethod
    def _wt(places: int = 3) -> QDoubleSpinBox:
        w = QDoubleSpinBox()
        w.setDecimals(places)
        w.setRange(0, 1_000_000)
        w.setSpecialValueText(" ")  # zero shows blank: "not weighed"
        return w

    def _save(self) -> None:
        if not confirm_save(self, "this issue" if self.kind == "issue" else "this receipt"):
            return
        def val(w) -> Any:
            if isinstance(w, QDoubleSpinBox):
                return None if w.value() == 0 else Decimal(str(w.value()))
            if isinstance(w, QSpinBox):
                return w.value()
            if isinstance(w, QDateEdit):
                return _pydate(w)
            return w.text().strip()
        extras = {k: val(w) for k, w in self.extra.items()}
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            step = next((st for st in job.steps if st.id == self.step.currentData()), None)
            worker_id = self.worker.currentData()
            try:
                # The same path as the multi-job voucher: stones back first on
                # a receipt (N-Wt follows from them when left blank), F3 / F5
                # out with an issue.
                ln = {**{k: v for k, v in extras.items() if v not in (None, "")},
                      "job_id": job.id, "step_id": step.id if step else None,
                      "pcs": int(self.pcs.value()) or None,
                      "gross": val(self.gross), "net": val(self.net),
                      "allow": Decimal(str(self.allow.value())),
                      # Fewer pieces than the step can move: a part (19 Nov).
                      "share": (Decimal(str(self.share.value())) if self.share.value() else
                                Decimal(str(self.pcs.value()))
                                if 0 < Decimal(str(self.pcs.value())) < self._full else None),
                      "stones": self.stone_moves, "metal": self.metal_lines}
                if step is None:
                    raise ProductionError("Choose the step.")
                production._post_line_full(
                    s, self.kind, worker_id, ln,
                    production.next_number(s, JobVoucher.vr_no), vr_date=_pydate(self.date),
                    vr_time=self.time.text().strip(), allow_loss_pct=None,
                    user_id=self.user_id, remark=self.remark.text().strip())
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        self.accept()


def voucher_view(parent: QWidget, voucher_id: int) -> None:
    """Drill-down from Job History (28 Sept R6 / T-09): the voucher behind a
    cell - every job on that voucher number, the stones that went with it, the
    loss and labour - with Print."""
    with SessionLocal() as s:
        v = s.get(JobVoucher, voucher_id)
        if v is None:
            return
        kind = "Issue To" if v.kind == "issue" else "Received From"
        step = s.get(JobStep, v.step_id)
        proc = s.get(ManufacturingProcess, step.process_id) if step else None
        worker = s.get(Account, v.worker_id)
        title = (f"{kind} {proc.name if proc else ''} — Vr {v.vr_no} · "
                 f"{_s(v.vr_date)} {v.vr_time} · {worker.name if worker else ''}")
        same = s.scalars(select(JobVoucher).where(JobVoucher.vr_no == v.vr_no,
                                                  JobVoucher.kind == v.kind,
                                                  JobVoucher.vr_date == v.vr_date)
                         .order_by(JobVoucher.id)).all()
        lines = _table(["Job No", "SKU", "Process", "Worker", "Pcs", "G-Wt", "N-Wt",
                        "Stone", "Extra", "Finding", "Mould", "Scrap", "Dust", "Allow %",
                        "Loss", "Loss %", "Labour", "Remark"])
        stones = _table(["Job No", "Stone", "Size", "Setting Type", "Issued", "Back", "Set",
                         "Rate / pc", "Labour"])
        for x in same:
            job = s.get(Job, x.job_id)
            st = s.get(JobStep, x.step_id)
            pr = s.get(ManufacturingProcess, st.process_id) if st else None
            wk = s.get(Account, x.worker_id)
            issue = x if x.kind == "issue" else (s.get(JobVoucher, x.issue_id) if x.issue_id
                                                 else None)
            receive = x if x.kind == "receive" else None
            d = production.loss_detail(pr, issue, receive) if receive and st and \
                st.weight_bearing else None
            r = lines.rowCount()
            lines.insertRow(r)
            vals = [job.job_no if job else "", job.product_sku.sku_code if job and
                    job.product_sku else "", pr.name if pr else "", wk.name if wk else "",
                    x.pcs, x.gross_wt, x.net_wt, x.stone_wt, x.extra, x.finding, x.mould,
                    x.scrap, x.dust, x.allow_loss_pct, d.loss if d else "",
                    f"{d.loss_pct:.2f}" if d else "",
                    f"{Decimal(str(x.labour)):,.2f}" if x.labour else "", x.remark]
            for c, val in enumerate(vals):
                lines.setItem(r, c, _item(val, TINT_ISSUE if x.kind == "issue" else TINT_RECEIVE,
                                          right=c >= 4 and c != 17))
            if issue is not None:
                for l in production.setting_labour_lines(s, issue, x.vr_date):
                    r2 = stones.rowCount()
                    stones.insertRow(r2)
                    for c, val in enumerate([job.job_no if job else "", l.line.particulars,
                                             l.line.size, l.setting_type or "—", l.issued,
                                             l.back, l.set_pcs, f"{l.rate:,.2f}",
                                             f"{l.amount:,.2f}"]):
                        stones.setItem(r2, c, _item(val, right=c >= 4))
    lines.resizeColumnsToContents()
    stones.resizeColumnsToContents()
    lines.setMaximumHeight(60 + 34 * max(len(same), 1))
    box = QWidget()
    lay = QVBoxLayout(box)
    head = QLabel(f"<b>{title}</b> — {len(same)} job(s) on this voucher")
    head.setWordWrap(True)
    lay.addWidget(head)
    lay.addWidget(lines)
    lay.addWidget(QLabel("<b>Stones with the karigar on this step</b>"
                         if stones.rowCount() else "No stones went with this step."))
    if stones.rowCount():
        lay.addWidget(stones)
    pr_btn = QPushButton("Print Voucher")
    pr_btn.clicked.connect(lambda: _print_table(box, title, lines, f"voucher_{v.kind}_{v.vr_no}"))
    # Edit this entry straight from Job History (19 Oct meeting, item 1): the
    # voucher opens on its process screen with its figures, change and Save.
    ed_btn = QPushButton("Edit")
    ed_btn.setObjectName("Primary")
    kind, vr_no = v.kind, v.vr_no

    def edit() -> None:
        from diagold.ui.manufacturing import ProcessVoucherWidget
        w = ProcessVoucherWidget(kind, getattr(parent, "user", None))
        w.edit_vr(vr_no)
        box.window().close()
        show_in_dialog(parent, w, f"Edit {title}")
        if hasattr(parent, "refresh"):
            parent.refresh()
    ed_btn.clicked.connect(edit)
    # Delete it from here too (6 Nov): the jobs go back to pending for the
    # step, stones and metal sent with it come back; kept in the deletion log.
    del_btn = QPushButton("Delete")

    def delete() -> None:
        if QMessageBox.question(
                box, "Delete", f"Delete {title}?\n\nThe job(s) go back to pending for this "
                "step and the stones / metal on it come back. It is kept in the deletion "
                "log.") != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as s2:
            try:
                production.delete_job_voucher(s2, vr_no,
                                              user_id=getattr(getattr(parent, "user", None),
                                                              "id", None))
                s2.commit()
            except ProductionError as exc:
                s2.rollback()
                _warn(box, "Cannot delete", str(exc))
                return
        box.window().close()
        if hasattr(parent, "refresh"):
            parent.refresh()
    del_btn.clicked.connect(delete)
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(ed_btn)
    row.addWidget(del_btn)
    row.addWidget(pr_btn)
    lay.addLayout(row)
    show_in_dialog(parent, box, title, (1100, 520))


class PendingDialog(QDialog):
    """Show Pending: the jobs pending for this screen, and nothing else - if
    nothing is pending the list says so (28 Sept R3 / UX3). Double-click or
    Open picks one."""

    def __init__(self, title: str, note: str, columns: list[tuple[str, str]],
                 rows: list[dict[str, Any]], empty: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(720, 420)
        self.rows = rows
        self.picked: dict[str, Any] | None = None
        lay = QVBoxLayout(self)
        head = QLabel(note if rows else empty)
        head.setObjectName("Muted")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.grid = _table([label for _k, label in columns])
        for row in rows:
            r = self.grid.rowCount()
            self.grid.insertRow(r)
            for c, (key, _l) in enumerate(columns):
                v = row.get(key)
                self.grid.setItem(r, c, _item(v, right=isinstance(v, (int, Decimal))
                                              and key not in ("job_no",)))
        self.grid.resizeColumnsToContents()
        self.grid.cellDoubleClicked.connect(lambda r, _c: self._pick(r))
        lay.addWidget(self.grid, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.addButton("Open", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setEnabled(bool(rows))
        buttons.accepted.connect(self._pick_selected)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        if rows:
            self.grid.selectRow(0)

    def _pick_selected(self) -> None:
        sel = self.grid.selectionModel().selectedRows()
        if sel:
            self._pick(sel[0].row())

    def _pick(self, r: int) -> None:
        self.picked = self.rows[r]
        self.accept()


class PendingVoucherDialog(QDialog):
    """Show Pending on Job History: the legacy "Issue To <Process>" /
    "Received From <Process>" voucher. Pick the process, see only the jobs
    pending for it, tick several and save them on ONE voucher number - or
    open one job's own voucher (28 Sept R3 / R4)."""

    GROSS, NET, SCRAP, DUST = 7, 8, 9, 10

    def __init__(self, user_id: int | None, parent=None):
        super().__init__(parent)
        self.user_id = user_id
        self.open_job: tuple[int, str] | None = None
        self.setWindowTitle("Show Pending — issue / receive")
        self.setMinimumSize(1020, 560)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.r_issue = QRadioButton("Issue To")
        self.r_receive = QRadioButton("Received From")
        self.r_issue.setChecked(True)
        self.process = QComboBox()
        self.process.addItem("All processes", None)
        self.worker = QComboBox()
        with SessionLocal() as s:
            for p in s.scalars(select(ManufacturingProcess).where(
                    ManufacturingProcess.is_active == True).order_by(ManufacturingProcess.name)):
                self.process.addItem(p.name, p.id)
            for w in _workers(s):
                self.worker.addItem(w.name, w.id)
        self.date = QDateEdit(_qdate(None))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd-MM-yyyy")
        self.time = QLineEdit(datetime.now().strftime("%H:%M"))
        self.time.setMaximumWidth(64)
        self.allow = QDoubleSpinBox()
        self.allow.setDecimals(4)
        self.allow.setRange(0, 99.9999)
        self.allow.setSuffix(" %")
        self.allow.setToolTip("Allowed loss % for every ticked line. With 'process "
                              "default' ticked, each line takes its process's figure.")
        self.use_default_allow = QCheckBox("process default")
        self.use_default_allow.setChecked(True)
        self.use_default_allow.toggled.connect(lambda on: self.allow.setEnabled(not on))
        self.allow.setEnabled(False)
        for w in (self.r_issue, self.r_receive, QLabel("Process"), self.process,
                  QLabel("Worker"), self.worker, QLabel("Date"), self.date, self.time,
                  QLabel("Allow Loss"), self.allow, self.use_default_allow):
            top.addWidget(w)
        top.addStretch(1)
        lay.addLayout(top)
        self.hint = QLabel("")
        self.hint.setObjectName("Muted")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.grid = _table(["", "Job No", "SKU", "Client", "Process", "With", "Out since",
                            "Gross Wt", "Net Wt", "Scrap", "Dust"])
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                  | QAbstractItemView.EditTrigger.AnyKeyPressed)
        lay.addWidget(self.grid, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.b_open = buttons.addButton("Open Job", QDialogButtonBox.ButtonRole.ActionRole)
        self.b_unmerge = buttons.addButton("Unmerge", QDialogButtonBox.ButtonRole.ActionRole)
        self.b_unmerge.setToolTip("Take the selected job out of its merged group")
        self.b_unmerge.clicked.connect(self._unmerge)
        self.b_save = buttons.addButton("Save as one voucher",
                                        QDialogButtonBox.ButtonRole.ActionRole)
        self.b_save.setObjectName("Primary")
        self.b_open.clicked.connect(self._open_selected)
        self.b_save.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        for sig in (self.r_issue.toggled, self.process.currentIndexChanged,
                    self.worker.currentIndexChanged):
            sig.connect(lambda *_: self.reload())
        self.grid.itemChanged.connect(self._tick_merged)
        self.reload()

    def _tick_merged(self, item: QTableWidgetItem) -> None:
        """Merged jobs go together: ticking one ticks the rest of its group."""
        if item.column() != 0 or not hasattr(self, "rows"):
            return
        group = self.rows[item.row()].get("merge_group") if item.row() < len(self.rows) else ""
        if not group:
            return
        self.grid.blockSignals(True)
        for r, row in enumerate(self.rows):
            if row.get("merge_group") == group and r != item.row():
                self.grid.item(r, 0).setCheckState(item.checkState())
        self.grid.blockSignals(False)

    def _unmerge(self) -> None:
        sel = self.grid.selectionModel().selectedRows()
        if not sel or not self.rows[sel[0].row()].get("merge_group"):
            _info(self, "Unmerge", "Select a merged job (its Job No shows the group).")
            return
        with SessionLocal() as s:
            production.unmerge_job(s, self.rows[sel[0].row()]["_job_id"])
            s.commit()
        self.reload()

    @property
    def kind(self) -> str:
        return "issue" if self.r_issue.isChecked() else "receive"

    def reload(self) -> None:
        issue = self.kind == "issue"
        with SessionLocal() as s:
            # A receive lists every karigar's jobs; each comes back from whoever
            # has it out, so the worker box only matters for an issue.
            self.rows = production.pending_steps(s, self.kind, self.process.currentData())
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        for row in self.rows:
            r = self.grid.rowCount()
            self.grid.insertRow(r)
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.grid.setItem(r, 0, chk)
            job_no = (f"{row['job_no']} ({row['merge_group']})" if row.get("merge_group")
                      else row["job_no"])
            vals = [job_no, row["sku"], row["client"], row["process"],
                    row["worker"] or "—", row["issued_on"]]
            for c, v in enumerate(vals, start=1):
                it = _item(v)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.grid.setItem(r, c, it)
            # Issue: weights start on what was last weighed. Receive: typed in.
            wb = row["weight_bearing"]
            for c, v in ((self.GROSS, row["gross"] if issue else None),
                         (self.NET, row["net"] if issue else None),
                         (self.SCRAP, None), (self.DUST, None)):
                editable = wb and (issue and c in (self.GROSS, self.NET) or not issue)
                it = _item(v if wb else "", TINT_RECEIVE if editable else None, right=True)
                flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                if editable:
                    flags |= Qt.ItemFlag.ItemIsEditable
                it.setFlags(flags)
                self.grid.setItem(r, c, it)
        self.grid.blockSignals(False)
        _fit_columns(self.grid, 3)
        self.hint.setText(
            (f"{len(self.rows)} job(s) waiting to be issued" if issue else
             f"{len(self.rows)} job(s) out with a karigar") +
            (" for this process." if self.process.currentData() else ".") +
            ("  Tick the jobs, choose the worker, check the weights (green) and Save as one "
             "voucher; or select one and Open Job." if self.rows else
             "  Nothing is pending - it will show here as soon as it is."))
        self.worker.setEnabled(issue)
        self.worker.setToolTip("The karigar the ticked jobs are issued to." if issue else
                               "Each job comes back from the karigar who has it.")

    def _num(self, r: int, c: int) -> Decimal | None:
        it = self.grid.item(r, c)
        text = (it.text() if it else "").replace(",", "").strip()
        try:
            return Decimal(text) if text else None
        except Exception:  # noqa: BLE001 - a typo reads as blank and is refused below
            return None

    def _open_selected(self) -> None:
        sel = self.grid.selectionModel().selectedRows()
        if not sel:
            _info(self, "Show Pending", "Select a job first.")
            return
        row = self.rows[sel[0].row()]
        self.open_job = (row["_job_id"], self.kind)
        self.accept()

    def _save(self) -> None:
        lines = []
        for r, row in enumerate(self.rows):
            if self.grid.item(r, 0).checkState() != Qt.CheckState.Checked:
                continue
            lines.append({"job_id": row["_job_id"], "step_id": row["_step_id"],
                          "gross": self._num(r, self.GROSS), "net": self._num(r, self.NET),
                          "scrap": self._num(r, self.SCRAP), "dust": self._num(r, self.DUST)})
        if not lines:
            _info(self, "Save", "Tick the jobs to put on this voucher.")
            return
        what = f"{'issue' if self.kind == 'issue' else 'receipt'} of {len(lines)} job(s)"
        if self.kind == "issue":
            what += f" to {self.worker.currentText()}"
        if not confirm_save(self, what):
            return
        # The legacy issue asks "Do you want to merge jobs?" (12 Oct video).
        merge = False
        if self.kind == "issue" and len(lines) > 1 and settings.opt_on(production.MERGE_SETTING):
            ans = QMessageBox.question(
                self, "Merge", "Do you want to merge jobs?\n\nYes keeps these jobs "
                "together from now on (each keeps its own weights and stones).",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.No)
            if ans == QMessageBox.StandardButton.Cancel:
                return
            merge = ans == QMessageBox.StandardButton.Yes
        allow = None if self.use_default_allow.isChecked() else Decimal(str(self.allow.value()))
        with SessionLocal() as s:
            try:
                vr = production.post_multi_voucher(
                    s, self.kind, self.worker.currentData(), lines,
                    vr_date=_pydate(self.date), vr_time=self.time.text().strip(),
                    allow_loss_pct=allow, user_id=self.user_id)
                group = production.merge_jobs(s, [ln["job_id"] for ln in lines], vr) \
                    if merge else ""
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        _info(self, "Saved", f"Vr {vr}: {len(lines)} job(s)."
              + (f" Merged as {group}." if group else ""))
        self.reload()


class JobHistoryWidget(_Screen):
    """The complete life of a job in one view (R5, §4.6)."""

    def __init__(self, user=None, parent=None):
        super().__init__("Job History", parent=parent, scroll=True, pin_header=True)
        self.user = user
        # One compact row (5 Nov T-10): the everyday actions as buttons, the
        # rest under More.
        self.button("+ Issue", lambda: self._voucher("issue"), primary=True)
        self.button("+ Receive", lambda: self._voucher("receive"))
        self.button("Show Pending", self._show_pending)
        self.button("Update", lambda: self.open_requested.emit("production_planning.job_mapping"))
        from PySide6.QtWidgets import QMenu, QToolButton
        more = QToolButton()
        more.setText("More ▾")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        for label, slot in (
                ("Setting Labour", self._setting_labour), ("MFG Price", self._mfg_price),
                ("Link", self._link),
                ("Stone Bag", lambda: self.open_requested.emit("production_planning.stone_issue"))):
            menu.addAction(label, slot)
        more.setMenu(menu)
        self.toolbar.addWidget(more)
        # Every column shows, as on the legacy screen (23 Nov); Compact hides
        # the rarely filled ones when wanted.
        self.compact = QCheckBox("Compact")
        self.compact.setChecked(False)
        self.compact.setToolTip("Hide the columns rarely filled (Time, Extra, Finding, Mould, "
                                "WIP Value, Del-Date, Rej, Scrap, Dust)")
        self.compact.toggled.connect(lambda _on: self._apply_compact())
        self.toolbar.addWidget(self.compact)
        self.header.set_legacy()
        self.outer.setSpacing(4)
        self.outer.setContentsMargins(24, 2, 24, 4)
        # The tab already says Job History; its line goes to the job (23 Nov).
        for h1 in self.findChildren(QLabel, "H1"):
            h1.hide()

        legend = QLabel("A step can be split across karigars: + Issue with a Split share "
                        "(0.4 pc, then 0.1 pc); each receives his own share back. "
                        "Double-click a pink cell for its issue voucher, a green cell for its "
                        "receipt.  Loss (issued net − received net − scrap − dust) and Loss % "
                        "(of the issued net) are beside the worker; a loss in italics went out "
                        "unweighed and is read as the allowance. Issue columns are tinted pink and receive columns green, so "
                        "the whole step reads across one row.  F11 opens this screen.  Update "
                        "opens the route in Job Mapping; Stone Return opens the return "
                        "voucher on this job.")
        legend_text = legend.text()

        # Loss sits with Process and Worker, not at the far right: it is the
        # number the row exists for, and the reader should never have to
        # scroll twenty columns to find it. The frozen block carries all three.
        # The legacy order: Process, Worker, the issue (pink), the receipt
        # (green), then Loss (g) and Loss % (23 Nov screenshot).
        headers = (["Process", "Worker"] + [l for _, l in ISSUE_COLS]
                   + [l for _, l in RECEIVE_COLS] + ["Loss (g)", "Loss %"])
        self.grid = _table(headers, ledger=True)
        self.grid.horizontalHeader().setToolTip(legend_text)
        self.grid.verticalHeader().setDefaultSectionSize(20)     # tighter rows (T-10, 23 Nov)
        # Every step and every stone line is in view at once: both grids are
        # as tall as their rows and the page itself scrolls (29 Sept - an
        # inner scroll area nobody noticed hid the stone lines).
        self.grid.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.frozen = _FrozenColumns(self.grid, 2)
        # Double-click a pink (issue) cell for the issue voucher, a green
        # (receive) cell for the receipt (28 Sept R6 / UX2).
        self.grid.cellDoubleClicked.connect(self._drill)
        # Right-click a step: Metal Ledger (24 Nov video, as the legacy one).
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.frozen.doubleClicked.connect(lambda i: self._drill(i.row(), i.column()))

        self.stone_box = QGroupBox("Stones on this job")
        sl = QVBoxLayout(self.stone_box)
        sl.setContentsMargins(4, 2, 4, 2)
        self.stones = _table(["Location", "SSKU", "Description", "Size", "LotNo", "Wt/Pcs",
                              "Pcs", "Weight", "Rtn", "Break", "Loss", "S Type", "Remark"])
        self.stones.verticalHeader().setDefaultSectionSize(20)      # one page (23 Nov)
        self.stones.setProperty("_fits_width", True)       # 13 short columns, no side scroll
        # Only when the stones do not fit what is left of the screen do they
        # scroll inside their box - the buttons stay in view (23 Nov).
        self.stones.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sl.addWidget(self.stones)
        # Order Remark carries what the client asked for (stones, notes), so it
        # sits right under the job card as a highlighted note, not in the
        # muted footer where nobody saw it.
        self.remark = QLabel("")
        self.remark.setObjectName("OrderRemark")
        self.remark.setWordWrap(True)
        self.remark.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.remark.hide()
        self.outer.addWidget(self.grid)
        # The stone list takes all the room left above the pinned foot (23 Nov:
        # no empty band under it on a big screen).
        self.outer.addWidget(self.stone_box, 1)

        # Status summary with the Order Remark beside it (T-10).
        foot = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        foot.addWidget(self.summary, 1)
        # The Order Remark kept small, the buttons right under it, so the
        # whole job fits without scrolling (23 Nov).
        right = QVBoxLayout()
        right.setSpacing(6)
        self.remark.setMaximumHeight(64)
        self.remark.setStyleSheet("padding: 4px 10px;")
        right.addWidget(self.remark)
        foot.addLayout(right, 2)
        # Pinned to the bottom of the screen, outside the scrolling part, as
        # the job card is pinned to the top: the remark and the buttons are
        # always in view, however many steps the job has (23 Nov).
        foot_box = QWidget()
        foot_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        foot.setContentsMargins(24, 4, 24, 6)
        foot_box.setLayout(foot)
        self.layout().addWidget(foot_box)
        # The legacy buttons along the foot.
        from diagold.ui.flow import FlowLayout
        bar = FlowLayout(spacing=6)
        for label, slot in (
                ("Print", self._print), ("Stone Dtls", lambda: self.stones.setFocus()),
                ("WIP Costing", self._wip),
                ("Job Bag", lambda: self.open_requested.emit("production_planning.job_card_bag")),
                ("Add Comments", self._add_comment),
                ("Stone Return", lambda: self.open_requested.emit(
                    "production_planning.inv_return")),
                ("Exit", self.close_requested.emit)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            bar.addWidget(b)
        self._foot_bar = bar
        right.addLayout(bar)
        right.addStretch(1)
        self.comments = QLabel("")
        self.comments.setObjectName("Muted")
        self.comments.setWordWrap(True)
        self.outer.addWidget(self.comments)
        self.refresh()

    # Columns rarely filled, hidden while Compact is ticked (5 Nov T-10).
    _RARE_ISSUE = {"vr_time", "extra", "finding", "mould", "wip_value", "del_date"}
    _RARE_RECEIVE = {"vr_time", "rej_pcs", "rej_wt", "scrap", "dust"}
    _BLANK_ZERO = {"stone_wt", "extra", "finding", "mould", "rej_pcs", "rej_wt", "scrap",
                   "dust"}

    def _apply_compact(self) -> None:
        on = self.compact.isChecked()
        base = 2
        for n, (k, _l) in enumerate(ISSUE_COLS):
            self.grid.setColumnHidden(base + n, on and k in self._RARE_ISSUE)
        base += len(ISSUE_COLS)
        for n, (k, _l) in enumerate(RECEIVE_COLS):
            self.grid.setColumnHidden(base + n, on and k in self._RARE_RECEIVE)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        self._fit_stones()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        _fit_columns(self.grid)
        self._names_whole()
        self.frozen.sync()
        self._fit_stones()

    def _names_whole(self) -> None:
        """Process and Worker read in full ("HandMade", not "Hand...")."""
        for c in (0, 1):
            # Measured in the frozen view too - it draws these two columns.
            need = max(self.grid.sizeHintForColumn(c), self.frozen.sizeHintForColumn(c))
            self.grid.setColumnWidth(c, min(need + 12, 180))

    def refresh(self) -> None:
        self.grid.setRowCount(0)
        self.stones.setRowCount(0)
        if not self.job_id:
            self.header.clear()
            self.summary.setText("")
            self.remark.setText("")
            self.remark.hide()
            self.comments.setText("")
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            self.header.set_job(s, job)
            self._row_steps: list[int] = []
            self._row_vouchers: list[tuple[int | None, int | None]] = []
            for row in production.history_rows(s, job):
                self._row_vouchers.append((row.issue.id if row.issue else None,
                                           row.receive.id if row.receive else None))
                r = self.grid.rowCount()
                self.grid.insertRow(r)
                self._row_steps.append(row.step.id)
                self.grid.setItem(r, 0, _item("" if row.cont else
                                              (row.process.name if row.process else ""),
                                              bold=row.issue is not None))
                self.grid.setItem(r, 1, _item("" if row.cont else row.worker))
                loss_item = _item(row.loss, right=True, bold=True)
                pct_item = _item(f"{row.detail.loss_pct:.2f}" if row.detail else "", right=True)
                if row.detail is not None:
                    tip = (f"Allowed {row.detail.allow_pct:g}% = {row.detail.allowed} g; "
                           f"beyond the allowance: {row.detail.excess} g")
                    if row.detail.from_allowance:
                        tip = ("Issued unweighed, so the loss is read as the allowance. "
                               + tip)
                        f = loss_item.font()
                        f.setItalic(True)
                        loss_item.setFont(f)
                    loss_item.setToolTip(tip)
                    pct_item.setToolTip(tip)
                last = 2 + len(ISSUE_COLS) + len(RECEIVE_COLS)
                self.grid.setItem(r, last, loss_item)
                self.grid.setItem(r, last + 1, pct_item)
                c = 2
                for key, _ in ISSUE_COLS:
                    # A further part receipt: the issue is on the row above.
                    v = getattr(row.issue, key, None) if row.issue and not row.cont else None
                    if key == "pcs" and v is not None and row.issue.share is not None:
                        v = Decimal(str(row.issue.share)).normalize()
                    if key == "del_date" and row.issue and not row.cont and v is None:
                        v = job.prod_del_date
                    if key in self._BLANK_ZERO and v is not None and not Decimal(str(v)):
                        v = None            # the legacy leaves an empty cell, not 0.000
                    self.grid.setItem(r, c, _item(v, TINT_ISSUE, right=key not in
                                                  ("vr_date", "vr_time", "del_date"),
                                                  bold=key == "pcs"))
                    c += 1
                for key, _ in RECEIVE_COLS:
                    v = getattr(row.receive, key, None) if row.receive else None
                    if key == "pcs" and row.receive is not None and row.receive.share is not None:
                        v = Decimal(str(row.receive.share)).normalize()     # 0.5 back
                    if key in self._BLANK_ZERO and v is not None and not Decimal(str(v)):
                        v = None
                    if key == "labour":
                        v = f"{Decimal(str(v)):,.2f}" if v else ""
                    elif key == "allow_loss_pct" and v is not None:
                        v = f"{Decimal(str(v)):.2f}"
                    self.grid.setItem(r, c, _item(v, TINT_RECEIVE, right=key not in
                                                  ("vr_date", "vr_time"), bold=key == "pcs"))
                    c += 1
            _fit_columns(self.grid)
            self._names_whole()
            self.frozen.sync()
            for b in production.bag_ledger(s, job):
                r = self.stones.rowCount()
                self.stones.insertRow(r)
                loc = s.get(Location, b.line.source_location_id) if b.line.source_location_id else None
                sku = s.get(StoneSku, b.line.stone_sku_id) if b.line.stone_sku_id else None
                rc_pcs, rc_wt = b["rcvd"]
                per = (rc_wt / rc_pcs).quantize(Decimal("0.0001")) if rc_pcs else ""
                vals = [loc.name if loc else "", sku.sku_code if sku else "",
                        b.line.particulars, b.line.size, "", per, rc_pcs, rc_wt,
                        # Rtn = handed back whole by the karigars (5 Nov R4).
                        f"{b['ret'][0]} / {b['ret'][1]}", f"{b['break'][0]} / {b['break'][1]}",
                        f"{b['lost'][0]} / {b['lost'][1]}", b.line.s_type, ""]
                for c, v in enumerate(vals):
                    self.stones.setItem(r, c, _item(v, right=c in (5, 6, 7)))
            # A repair job: the old piece's stones come with it (status OLD) -
            # they were in the piece, never issued, so the bag has none (16 Nov).
            from diagold.services import repair
            for st in repair.old_stones(s, job):
                r = self.stones.rowCount()
                self.stones.insertRow(r)
                pcs, wt = int(st.get("pcs") or 0), Decimal(str(st.get("weight") or 0))
                per = (wt / pcs).quantize(Decimal("0.0001")) if pcs else ""
                vals = [f"Old Stock {job.old_stock_no or ''}".strip(), st.get("ssku") or "",
                        st.get("label") or "", st.get("size") or "", "", per, pcs, wt,
                        "", "", "", st.get("s_type") or "", "OLD"]
                for c, v in enumerate(vals):
                    self.stones.setItem(r, c, _item(v, right=c in (5, 6, 7)))
            self.stones.resizeColumnsToContents()
            self._fit_stones()
            # Once more when the new rows are laid out (a new issue adds a
            # row): the steps grid shows them all, the stones give way.
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._refit)
            sm = production.job_summary(s, job)
            total_loss, total_pct, n_loss = production.job_loss_total(s, job)
            labour = sum((Decimal(str(v.labour or 0)) for v in s.scalars(
                select(JobVoucher).where(JobVoucher.job_id == job.id,
                                         JobVoucher.kind == "receive"))), Decimal("0"))
            self.summary.setText(
                (f"<b>LOSS: {total_loss:.3f} g"
                 + (f" ({total_pct}%)" if total_pct is not None else "")
                 + f"</b> · {n_loss} step(s)   " if n_loss else "")
                + (f"<b>Setting labour: {labour:,.2f}</b>" if labour else "")
                + "<table cellspacing=1>"
                + "".join(
                    f"<tr><td><b>{a}</b></td><td>&nbsp;:&nbsp;{va}</td>"
                    f"<td>&nbsp;&nbsp;&nbsp;<b>{b}</b></td><td>&nbsp;:&nbsp;{vb}</td></tr>"
                    for (a, va), (b, vb) in (
                        (("PND", sm["pnd"] or ""), ("WIP", sm["wip"] or "")),
                        (("Rejection", sm["rejection"] or ""),
                         ("PND For MFG Transfer", sm["pnd_mfg_transfer"] or "")),
                        (("MFG Transfer", sm["mfg_transfer"] or ""),
                         ("TOTAL PCS", f"<b>{sm['total_pcs']}</b>"))))
                + "</table>")
            # Order Remark carries the stone requirement as text in the legacy
            # ("daank/411/19.92, DIA./241/2.81"); show it and what it parses to.
            parsed = production.parse_order_remark(sm["order_remark"])
            extra = ("  →  " + ", ".join(f"{p['particulars']} {p['pcs']} pcs / {p['weight']}"
                                        for p in parsed)) if parsed else ""
            self.remark.setText(f"<b>ORDER REMARK:</b>&nbsp; {sm['order_remark'] or '—'}"
                                + (f"<br><span style='color:#7A5B00'>{extra.strip(' →')}</span>"
                                   if extra else ""))
            self.remark.setVisible(True)
            notes = list(s.scalars(select(JobComment).where(JobComment.job_id == job.id)
                                   .order_by(JobComment.created_at.desc()).limit(8)))
            if notes:
                lines = []
                for n in notes:
                    who = s.get(User, n.user_id) if n.user_id else None
                    lines.append(f"{n.created_at.strftime('%d-%b %H:%M')} · "
                                 f"{who.full_name if who else '—'}: {n.text}")
                self.comments.setText("<b>Comments</b><br>" + "<br>".join(lines))
            else:
                self.comments.setText("")

    def _link(self) -> None:
        """Link: files kept with the job - a CAD, a photo, the client's sketch
        (what the legacy Link holds is still to be confirmed)."""
        if not self.job_id:
            return
        from diagold.ui.attachments import AttachDocDialog
        with SessionLocal() as s:
            job_no = s.get(Job, self.job_id).job_no
        AttachDocDialog("job", job_no, f"Job {job_no}", user=self.user, parent=self).exec()

    def _drill(self, row: int, col: int) -> None:
        if not self.job_id or row >= len(getattr(self, "_row_vouchers", [])):
            return
        issue_id, receive_id = self._row_vouchers[row]
        receive_side = col >= 2 + len(ISSUE_COLS)
        vid = receive_id if receive_side and receive_id else issue_id
        if vid is None:
            _info(self, "Job History", "Nothing has been issued on this step yet.")
            return
        voucher_view(self, vid)

    def _grid_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        idx = self.grid.indexAt(pos)
        menu = QMenu(self)
        menu.addAction("Metal Ledger", lambda: self._metal_ledger(idx.row(), idx.column()))
        if idx.isValid():
            menu.addAction("Open Voucher", lambda: self._drill(idx.row(), idx.column()))
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _metal_ledger(self, row: int, col: int) -> None:
        """The metal ledger of the location the step's F5 metal left / went
        back to (F5 / F5-R); without F5 metal, the location the job's metal
        is kept at by default (MISCELLANEOS) for the job's metal."""
        if not self.job_id:
            return
        from diagold.services import reports as R
        from diagold.ui.reports import show_metal_ledger
        vids = list(self._row_vouchers[row]) if 0 <= row < len(
            getattr(self, "_row_vouchers", [])) else []
        if vids and col >= 0:
            receive_side = col >= 2 + len(ISSUE_COLS)
            first = vids[1] if receive_side and vids[1] else vids[0]
            vids = [first] + [v for v in vids if v and v != first]
        picks: list[tuple[int, int, str]] = []
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            for vid in [v for v in vids if v]:
                v = s.get(JobVoucher, vid)
                for m in s.scalars(select(StockMovement).where(
                        StockMovement.ref_kind == production.VOUCHER_REF,
                        StockMovement.ref_no == v.vr_no, StockMovement.job_id == v.job_id,
                        StockMovement.material_class == "metal")):
                    loc, met = s.get(Location, m.location_id), s.get(Metal, m.ref_id)
                    key = (m.location_id, m.ref_id,
                           f"{loc.name if loc else '?'} · {met.name if met else ''}")
                    if key not in picks:
                        picks.append(key)
                if picks:
                    break
            if not picks and job is not None and job.metal_id:
                loc = s.scalar(select(Location).where(Location.name.ilike("miscellan%")))
                met = s.get(Metal, job.metal_id)
                if loc is not None:
                    picks.append((loc.id, job.metal_id, f"{loc.name} · {met.name if met else ''}"))
        d0, d1 = R.fy_range()
        if not picks:
            _info(self, "Metal Ledger", "No F5 metal on this step and no MISCELLANEOS location.")
            return
        if len(picks) > 1:
            name, ok = QInputDialog.getItem(self, "Metal Ledger", "Ledger of:",
                                            [p[2] for p in picks], 0, False)
            if not ok:
                return
            picks = [p for p in picks if p[2] == name]
        lid, mid, name = picks[0]
        show_metal_ledger(self, self.user, lid, mid, name, d0, d1)

    @staticmethod
    def _fit_height(table: QTableWidget, min_rows: int = 1) -> None:
        """Make a grid exactly as tall as its rows (and its sideways scroll bar)."""
        rows = max(table.rowCount(), min_rows)
        hh = table.horizontalHeader()
        # The header as laid out (two wrapped lines), not its one-line hint -
        # else the last step row hid behind the edge and the grid scrolled.
        h = max(hh.height(), hh.sizeHint().height()) + 2 * table.frameWidth() + 8
        h += sum(table.rowHeight(r) for r in range(table.rowCount()))
        h += (rows - table.rowCount()) * table.verticalHeader().defaultSectionSize()
        if table.horizontalScrollBar().maximum() > 0 or (
                table.columnCount() > 12 and not table.property("_fits_width")):
            h += table.horizontalScrollBar().sizeHint().height()
        table.setFixedHeight(h)

    def _refit(self) -> None:
        if shiboken6.isValid(self):
            _fit_columns(self.grid)
            self._names_whole()
            self._fit_stones()

    def _fit_stones(self) -> None:
        """Steps and stones show every row; the page scrolls if they are long."""
        self._apply_compact()
        self._fit_height(self.grid, 3)
        n = self.stones.rowCount()
        # At least the header and two lines; it grows into the free space and
        # scrolls inside only when the screen is short.
        least = (self.stones.horizontalHeader().sizeHint().height()
                 + 2 * self.stones.frameWidth()
                 + 1 * self.stones.verticalHeader().defaultSectionSize() + 4)
        self.stones.setMinimumHeight(least)
        self.stones.setMaximumHeight(16777215)
        self.stone_box.setTitle(f"Stones on this job — {n} line{'s' if n != 1 else ''}"
                                if n else "Stones on this job — none issued to it yet")
        self.frozen.sync()

    def _show_pending(self) -> None:
        dlg = PendingVoucherDialog(getattr(self.user, "id", None), self)
        dlg.exec()
        if dlg.open_job is not None:
            job_id, kind = dlg.open_job
            self.show_job(job_id)
            self._voucher(kind)
        else:
            self.refresh()

    def _setting_labour(self) -> None:
        """Pieces set x setting-type rate for every receive that earned labour
        on this job (28 Sept R8)."""
        if not self.job_id:
            return
        t = _table(["Step", "Worker", "Receive Vr", "Stone", "Size", "Setting Type",
                    "Issued", "Back", "Set", "Rate / pc", "Rate from", "Labour"])
        total = Decimal("0")
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            for row in production.history_rows(s, job):
                if row.issue is None or row.receive is None:
                    continue
                for l in production.setting_labour_lines(s, row.issue, row.receive.vr_date):
                    total += l.amount
                    r = t.rowCount()
                    t.insertRow(r)
                    vals = [row.process.name if row.process else "", row.worker,
                            row.receive.vr_no, l.line.particulars, l.line.size,
                            l.setting_type or "—", l.issued, l.back, l.set_pcs, l.rate,
                            l.rate_source, l.amount]
                    for c, v in enumerate(vals):
                        t.setItem(r, c, _item(v, right=c >= 6 and c != 10))
        t.resizeColumnsToContents()
        box = QWidget()
        lay = QVBoxLayout(box)
        note = QLabel(f"Total setting labour on this job: <b>{total:,.2f}</b>.  Pieces set = "
                      "issued to the karigar − back from the karigar; everything that comes "
                      "back, whole or broken, is unpaid (to confirm - 28 Sept Q4).  The rate "
                      "is the Setting Type's, as it stood on the receive date; a Setting "
                      "Labour Chart row for the type overrides it from its date.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        lay.addWidget(t)
        show_in_dialog(self, box, "Setting Labour", (980, 440))

    def _mfg_price(self) -> None:
        """Fill Prices preview for this job, from today's masters (28 Sept T-07).
        Nothing is saved - the MFG Ready Stock Transfer voucher is the
        Manufacturing module."""
        if not self.job_id:
            return
        from diagold.services import mfg_pricing
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            result = mfg_pricing.fill_prices(s, job, date.today())
        t = _table(["Component", "How", "Amount"])
        for comp, how, amount in result.as_rows():
            r = t.rowCount()
            t.insertRow(r)
            bold = comp in ("Total cost", "Price per piece", "Tag price")
            t.setItem(r, 0, _item(comp, bold=bold))
            t.setItem(r, 1, _item(how))
            t.setItem(r, 2, _item(amount, right=True, bold=bold))
        st = _table(["Stone", "Pcs", "Weight", "Per", "Price", "Amount"])
        for sc in result.stones:
            r = st.rowCount()
            st.insertRow(r)
            for c, v in enumerate([sc.label, sc.pcs, sc.weight, sc.unit, sc.price, sc.amount]):
                st.setItem(r, c, _item(v, right=c >= 1 and c != 3))
        t.resizeColumnsToContents()
        st.resizeColumnsToContents()
        box = QWidget()
        lay = QVBoxLayout(box)
        note = QLabel("Preview only - the price the MFG Ready Stock Transfer would fill "
                      "today. Stones are those that went to a karigar and did not come back, "
                      "at the Stone SKU's sale price.<br>" + "<br>".join(result.notes))
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        lay.addWidget(t)
        lay.addWidget(st)
        show_in_dialog(self, box, "MFG Price (Fill Prices preview)", (900, 620))

    def _voucher(self, kind: str) -> None:
        if not self.job_id:
            _info(self, "Job History", "Pick a job first.")
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            if not job.steps:
                _warn(self, "No route",
                      f"Job {job.job_no} has no route yet. Map it in Job Mapping first.")
                return
        dlg = VoucherDialog(self.job_id, kind, getattr(self.user, "id", None), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            step_id = dlg.step.currentData()
            self.refresh()
            self._show_step(step_id)

    def _add_comment(self) -> None:
        if not self.job_id:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Add Comments")
        dlg.setMinimumWidth(460)
        lay = QVBoxLayout(dlg)
        box = QPlainTextEdit()
        box.setPlaceholderText("Note on this job — timestamped and attributed to you.")
        lay.addWidget(box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted or not box.toPlainText().strip():
            return
        if not confirm_save(self, "the comment"):
            return
        with SessionLocal() as s:
            s.add(JobComment(job_id=self.job_id, user_id=getattr(self.user, "id", None),
                             text=box.toPlainText().strip()))
            s.commit()
        self.refresh()

    def _show_step(self, step_id: int | None) -> None:
        """Select and scroll to the row of a step - after an issue or receive,
        that is the row the user is checking."""
        if not step_id or not hasattr(self, "_row_steps"):
            return
        for r, sid in enumerate(self._row_steps):
            if sid == step_id:
                self.grid.selectRow(r)
                self.grid.scrollToItem(self.grid.item(r, 0),
                                       QAbstractItemView.ScrollHint.PositionAtCenter)
                return

    def _print(self) -> None:
        if not self.job_id:
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            tpl = documents.templates_for(s, "job_sheet")
            if not tpl:
                _warn(self, "Print", "No Job Sheet template is active.")
                return
            path = documents.print_job(s, job, tpl[0], getattr(self.user, "id", None))
            s.commit()
        _info(self, "Print", f"Saved {path}")

    def _wip(self) -> None:
        """What is out with workers right now, valued at today's metal rate.
        The costing rule itself is for the factory session (Q6/Q8)."""
        if not self.job_id:
            return
        t = _table(["Process", "Worker", "Net Wt out (g)", "Stone Wt", "WIP Value typed",
                    "Metal value @ today's rate"])
        total = Decimal("0")
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            metal = s.get(Metal, job.metal_id) if job.metal_id else None
            info = rates.rate_for(s, metal.id, date.today()) if metal else None
            from diagold.services import costing
            per_g = costing.sku_metal_rate(info.rate, metal) if (info and metal) else Decimal("0")
            for row in production.history_rows(s, job):
                if row.issue is None or row.receive is not None:
                    continue
                net = Decimal(str(row.issue.net_wt or 0))
                value = (net * per_g).quantize(Decimal("0.01"))
                total += value
                r = t.rowCount()
                t.insertRow(r)
                for c, v in enumerate([row.process.name if row.process else "", row.worker,
                                       net, row.issue.stone_wt, row.issue.wip_value, value]):
                    t.setItem(r, c, _item(v, right=c >= 2))
        box = QWidget()
        lay = QVBoxLayout(box)
        note = QLabel(f"Metal rate used: {per_g:.2f}/g"
                      + (f" (rate of {info.effective_date})" if info and info.found
                         else " (no daily rate on file)")
                      + f".  Open WIP metal value: {total:,.2f}.  How WIP should be "
                        "costed is for the factory session (Q6, Q8) - this is a "
                        "straight net-weight x rate view.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        lay.addWidget(note)
        lay.addWidget(t)
        show_in_dialog(self, box, "WIP Costing", (900, 480))


# --------------------------------------------------------------------------
# Job Card Bag (T-02)
# --------------------------------------------------------------------------
class MovementDialog(QDialog):
    KINDS = {"iss": "Issue to worker", "back": "Return from worker",
             "rtn": "Return to stock", "break": "Broken", "lost": "Lost",
             "out": "Back (out of the bag to the party)"}

    def __init__(self, row: production.BagRow, kind: str, parent=None):
        super().__init__(parent)
        self.row, self.kind = row, kind
        self.setWindowTitle(self.KINDS[kind])
        self.setMinimumWidth(420)
        form = QFormLayout(self)
        bal_pcs, bal_wt = row["bal"]
        name = f"{row.line.particulars} {row.line.size}".strip()
        cap = bal_pcs if kind != "back" else row["iss"][0] - row["back"][0]
        head = QLabel(f"<b>{name}</b> — in bag {bal_pcs} pcs / {bal_wt} {row.line.unit}")
        form.addRow(head)
        self.pcs = QSpinBox()
        self.pcs.setRange(0, max(cap, 0))
        self.pcs.setValue(min(1, max(cap, 0)))
        self.weight = QDoubleSpinBox()
        self.weight.setDecimals(4)
        self.weight.setRange(0, 1_000_000)
        self._avg = (bal_wt / bal_pcs) if bal_pcs else Decimal("0")
        self.pcs.valueChanged.connect(self._follow)
        self._follow(self.pcs.value())
        form.addRow("Pcs", self.pcs)
        form.addRow(f"Weight ({row.line.unit})", self.weight)
        self.worker = self.location = None
        with SessionLocal() as s:
            if kind in ("iss", "back"):
                self.worker = QComboBox()
                for w in _workers(s):
                    self.worker.addItem(w.name, w.id)
                form.addRow("Worker *", self.worker)
            if kind == "rtn":
                self.location = QComboBox()
                for loc in s.scalars(select(Location).order_by(Location.name)):
                    self.location.addItem(loc.name, loc.id)
                if row.line.source_location_id:
                    i = self.location.findData(row.line.source_location_id)
                    if i >= 0:
                        self.location.setCurrentIndex(i)
                form.addRow("Back to location *", self.location)
        self.date = QDateEdit(_qdate(None))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Date", self.date)
        self.remark = QLineEdit()
        form.addRow("Remark", self.remark)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _follow(self, pcs: int) -> None:
        self.weight.setValue(float((self._avg * pcs).quantize(Decimal("0.0001"))))

    def values(self) -> dict[str, Any]:
        return {
            "pcs": self.pcs.value(), "weight": Decimal(str(self.weight.value())),
            "worker_id": self.worker.currentData() if self.worker else None,
            "location_id": self.location.currentData() if self.location else None,
            "mv_date": _pydate(self.date), "remark": self.remark.text().strip(),
        }


class JobBagWidget(_Screen):
    """Per-job stone ledger with the two reports the client asked for (R3, R4)."""

    def __init__(self, user=None, parent=None):
        super().__init__("Job Card Bag", parent=parent)
        self.user = user
        self.button("Show Pending", self._show_pending, primary=True)
        self.button("Issue to Worker", lambda: self._move("iss"))
        self.button("Return from Worker", lambda: self._move("back"))
        self.button("Return to Stock", lambda: self._move("rtn"))
        self.button("Back", lambda: self._move("out"))
        # Break and Lost are rarer; they sit on the second row so the first
        # row stays inside a laptop's width.
        self.button("Break", lambda: self._move("break"), secondary=True)
        self.button("Lost", lambda: self._move("lost"), secondary=True)
        self.button("Print", self._print, secondary=True)
        self.button("Stone Issue",
                    lambda: self.open_requested.emit("production_planning.stone_issue"),
                    secondary=True)
        self.button("Stones in Job Cards", self._report_all, secondary=True)
        self.button("Bag Balance Report", self._report_bag, secondary=True)
        self.button("Setting Type", self._set_setting_type, secondary=True)
        self.button("Job History", lambda: self.open_requested.emit("production_planning.job_history"),
                    secondary=True)

        headers = ["Particulars", "Size", "Type", "Setting"]
        for col in production.COLUMNS:
            lab = production.COLUMN_LABELS[col]
            headers += [f"{lab}\nPcs", f"{lab}\nWt"]
        self.grid = _table(headers, ledger=True)
        self.grid.setMinimumHeight(220)
        self.outer.addWidget(self.grid, 1)
        # A job whose SKU carries no stones has an empty bag; say so, rather
        # than leaving a blank grid that looks broken.
        self.empty = QLabel()
        self.empty.setObjectName("Muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setVisible(False)
        self.outer.addWidget(self.empty, 1)
        legend = QLabel("Bal = Rcvd − Iss + Return − Rtn − Back − Break / Lost in the bag.  "
                        "Return = handed back whole by the karigars; stones broken or lost at "
                        "a karigar's bench show in Break / Lost but leave the piece, not the "
                        "bag.  Tints: Iss yellow, Return blue, Break pink, Lost red, Bal green.")
        legend.setObjectName("Muted")
        legend.setWordWrap(True)
        self.outer.addWidget(legend)
        self._rows: list[production.BagRow] = []
        self.refresh()

    def refresh(self) -> None:
        self.grid.setRowCount(0)
        self._rows = []
        if not self.job_id:
            self.header.clear()
            return
        tints = {"iss": TINT_ISS, "ret": QColor("#E3EEFB"), "break": TINT_BREAK,
                 "lost": TINT_LOST, "bal": TINT_BAL}
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            self.header.set_job(s, job)
            self._rows = production.bag_ledger(s, job)
            setting_names = {st.id: st.name for st in s.scalars(select(SettingType))}
        for b in self._rows:
            r = self.grid.rowCount()
            self.grid.insertRow(r)
            # A line the job needs but has never received is a requirement,
            # not stock in the bag - it reads as "(to issue)".
            waiting = b["bal"] == (0, Decimal("0.000")) and b["rcvd"][0] == 0
            name = b.line.particulars + ("  (to issue)" if waiting else "")
            self.grid.setItem(r, 0, _item(name, bold=not waiting))
            self.grid.setItem(r, 1, _item(b.line.size))
            self.grid.setItem(r, 2, _item(b.line.s_type))
            self.grid.setItem(r, 3, _item(setting_names.get(b.line.setting_type_id, "")))
            c = 4
            for col in production.COLUMNS:
                pcs, wt = b[col]
                tint = tints.get(col)
                self.grid.setItem(r, c, _item(pcs, tint, right=True, bold=col == "bal"))
                self.grid.setItem(r, c + 1, _item(wt, tint, right=True, bold=col == "bal"))
                c += 2
        _fit_columns(self.grid)
        self._show_empty_state(job)

    def _show_empty_state(self, job) -> None:
        empty = not self._rows
        self.grid.setVisible(not empty)
        frozen = getattr(self, "frozen", None)
        if frozen is not None:
            frozen.setVisible(not empty)
        self.empty.setVisible(empty)
        if empty:
            self.empty.setText(
                f"<b>Job {job.job_no if job else ''} has nothing in its bag yet.</b>"
                "<br><br>Stones reach a bag two ways: the SKU's own stone list becomes "
                "the job's requirement when the order is saved, and <b>Stone Issue on "
                "Job-Card</b> puts real stones into it.<br><br>Use the <b>Stone Issue</b> "
                "button above, issue stones to this job, then come back here.")

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        _fit_columns(self.grid)

    def _show_pending(self) -> None:
        """Jobs whose bag holds stones not yet issued to a karigar or returned."""
        with SessionLocal() as s:
            rows = production.jobs_with_stones_in_bag(s)
        dlg = PendingDialog(
            "Show Pending — stones lying in job bags",
            "Jobs whose bag holds stones not yet issued to a karigar or returned to stock.",
            [("job_no", "Job No"), ("sku", "SKU"), ("client", "Client"),
             ("lines", "Lines"), ("bal_pcs", "Bal Pcs"), ("bal_wt", "Bal Wt")],
            rows, "No bag holds any stones right now.", self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.picked:
            self.show_job(dlg.picked["_job_id"])

    def _set_setting_type(self) -> None:
        """How the selected stone is set - the setting labour rate is read from
        it (28 Sept R8). Usually copied from the SKU's stone line."""
        row = self._selected_row()
        if row is None:
            return
        with SessionLocal() as s:
            types = list(s.scalars(select(SettingType).where(SettingType.is_active == True)
                                   .order_by(SettingType.name)))
        labels = ["(none - no setting labour)"] + [f"{t.name}  ·  {t.price}/pc" for t in types]
        current = next((i + 1 for i, t in enumerate(types)
                        if t.id == row.line.setting_type_id), 0)
        name = f"{row.line.particulars} {row.line.size}".strip()
        choice, ok = QInputDialog.getItem(self, "Setting Type",
                                          f"How is {name} set on this job?", labels,
                                          current, False)
        if not ok:
            return
        idx = labels.index(choice)
        if not confirm_save(self, "the setting type"):
            return
        with SessionLocal() as s:
            line = s.get(JobBagLine, row.line.id)
            production.set_bag_setting_type(s, line, types[idx - 1].id if idx else None)
            s.commit()
        self.refresh()

    def _selected_row(self) -> production.BagRow | None:
        if not self._rows:
            _info(self, "Job Card Bag",
                  "This job's bag is empty, so there is nothing to issue, return or write "
                  "off yet.\n\nPut stones into it first: Production Planning ▸ Stone Issue "
                  "on Job-Card (the Stone Issue button above opens it).")
            return None
        rows = self.grid.selectionModel().selectedRows()
        if not rows or not self._rows:
            _info(self, "Job Card Bag", "Select a stone line first.")
            return None
        return self._rows[rows[0].row()]

    def _move(self, kind: str) -> None:
        row = self._selected_row()
        if row is None:
            return
        bal_pcs, bal_wt = row["bal"]
        req_pcs, req_wt = row["req"]
        name = f"{row.line.particulars} {row.line.size}".strip()
        if bal_pcs <= 0 and bal_wt <= 0 and kind != "back":
            # A line can be here as the SKU's requirement with nothing issued
            # into the bag yet; "cannot issue 2 of 0" does not explain that.
            if req_pcs or req_wt:
                _info(self, "Nothing in the bag for this line",
                      f"{name} is what this job needs ({req_pcs} pcs / {req_wt}), but "
                      "none of it has been issued into the bag yet.\n\nIssue the stones "
                      "first: the Stone Issue button above opens Stone Issue on Job-Card.")
            else:
                _info(self, "Nothing in the bag for this line",
                      f"Nothing is left in the bag for {name}.")
            return
        dlg = MovementDialog(row, kind, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if not confirm_save(self, MovementDialog.KINDS[kind].lower()):
            return
        v = dlg.values()
        with SessionLocal() as s:
            line = s.get(JobBagLine, row.line.id)
            try:
                production.bag_move(s, line, kind, v["pcs"], v["weight"],
                                    worker_id=v["worker_id"], location_id=v["location_id"],
                                    mv_date=v["mv_date"], remark=v["remark"])
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        self.refresh()

    def _print(self) -> None:
        if not self.job_id:
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            title = f"Job Card Bag — Job {job.job_no}"
        _print_table(self, title, self.grid, f"job_bag_{self.job_id}")

    def _report_bag(self) -> None:
        """Report B - this job's ledger with totals."""
        if not self._rows:
            return
        t = _table(["Particulars", "Size", "Type", "Rcvd Pcs", "Rcvd Wt", "Iss Pcs", "Iss Wt",
                    "Rtn Pcs", "Rtn Wt", "Break Pcs", "Break Wt", "Lost Pcs", "Lost Wt",
                    "Bal Pcs", "Bal Wt"])
        tot = {k: [0, Decimal("0")] for k in ("rcvd", "iss", "rtn", "break", "lost", "bal")}
        for b in self._rows:
            r = t.rowCount()
            t.insertRow(r)
            vals = [b.line.particulars, b.line.size, b.line.s_type]
            for k in tot:
                pcs, wt = b[k]
                tot[k][0] += pcs
                tot[k][1] += wt
                vals += [pcs, wt]
            for c, v in enumerate(vals):
                t.setItem(r, c, _item(v, right=c >= 3))
        r = t.rowCount()
        t.insertRow(r)
        vals = ["TOTAL", "", ""]
        for k in tot:
            vals += tot[k]
        for c, v in enumerate(vals):
            t.setItem(r, c, _item(v, TINT_GROUP, right=c >= 3, bold=True))
        t.resizeColumnsToContents()
        self._report_dialog("Job Card Bag balance", t, f"bag_balance_{self.job_id}")

    def _report_all(self) -> None:
        """Report A - what is lying in every open job card."""
        t = _table(["Job No", "SKU", "Client", "Stone", "Size", "Type", "Bal Pcs", "Bal Wt"])
        with SessionLocal() as s:
            for row in production.stones_in_job_cards(s):
                r = t.rowCount()
                t.insertRow(r)
                for c, k in enumerate(("job_no", "sku", "client", "stone", "size", "type",
                                       "bal_pcs", "bal_wt")):
                    t.setItem(r, c, _item(row[k], right=c >= 6))
        t.resizeColumnsToContents()
        self._report_dialog("Stones lying in job cards", t, "stones_in_job_cards")

    def _report_dialog(self, title: str, table: QTableWidget, stem: str) -> None:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 12, 16, 12)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(f"{table.rowCount()} row(s)"))
        bar.addStretch(1)
        b1 = QPushButton("Export CSV")
        b1.clicked.connect(lambda: _export_csv(box, table, f"{stem}.csv"))
        b2 = QPushButton("Print")
        b2.clicked.connect(lambda: _print_table(box, title, table, stem))
        bar.addWidget(b1)
        bar.addWidget(b2)
        lay.addLayout(bar)
        lay.addWidget(table)
        show_in_dialog(self, box, title, (1000, 560))


# --------------------------------------------------------------------------
# Job Card (12 Oct video, Vr 930)
# --------------------------------------------------------------------------
class ExplodePickDialog(QDialog):
    """Show Orders: "Pending Orders For Explode" - tick the order lines to
    make jobs of (a double-click takes one)."""

    COLS = (("ord_no", "Ord No"), ("ord_date", "Ord Date"), ("ref_no", "Ref No"),
            ("client", "Client"), ("sku", "SKU"), ("c_ref", "C-Ref"), ("metal", "Metal"),
            ("col", "Col"), ("size", "Size"), ("del_dt", "Del Dt"), ("ord_pcs", "OrdPc"),
            ("pending", "Pending"), ("repair", "Repair"))

    def __init__(self, rows: list[dict[str, Any]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Pending Orders For Explode")
        self.setMinimumSize(980, 440)
        self.rows = rows
        lay = QVBoxLayout(self)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Ord No / client / SKU…")
        self.find.textChanged.connect(self._filter)
        lay.addWidget(self.find)
        self.grid = _table([""] + [l for _k, l in self.COLS])
        for row in rows:
            r = self.grid.rowCount()
            self.grid.insertRow(r)
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.grid.setItem(r, 0, chk)
            for c, (k, _l) in enumerate(self.COLS, start=1):
                self.grid.setItem(r, c, _item(row.get(k), right=k in ("ord_pcs", "pending")))
        _fit_columns(self.grid, 5)
        self.grid.cellDoubleClicked.connect(self._take_one)
        lay.addWidget(self.grid, 1)
        if not rows:
            note = QLabel("No order is waiting for its jobs.")
            note.setObjectName("Muted")
            lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _filter(self, text: str) -> None:
        t = text.strip().lower()
        for r, row in enumerate(self.rows):
            hay = f"{row['ord_no']} {row['client']} {row['sku']} {row['ref_no']}".lower()
            self.grid.setRowHidden(r, bool(t) and t not in hay)

    def _take_one(self, r: int, _c: int) -> None:
        self.grid.item(r, 0).setCheckState(Qt.CheckState.Checked)
        self.accept()

    def picked(self) -> list[dict[str, Any]]:
        return [row for r, row in enumerate(self.rows)
                if self.grid.item(r, 0).checkState() == Qt.CheckState.Checked]


class JobCardWidget(_Screen):
    """Production - Planning ▸ Job Card: explode order lines into jobs, as the
    legacy Job Card Making does (12 Oct video: Vr 930, order 1680 -> job
    29456). Prod Pcs is how many to make now, Job/Pcs how many pieces go on
    one job card."""

    COLS = (("ord_no", "Ord No"), ("ord_date", "Date"), ("ref_no", "Ref No"),
            ("client", "Client"), ("sku", "SKU"), ("c_ref", "C-Ref"), ("metal", "Metal"),
            ("col", "Col"), ("size", "Size"), ("del_dt", "Del Dt"), ("ord_pcs", "Order Pcs"),
            ("prod_pcs", "Prod Pcs"), ("job_pcs", "Job/Pcs"), ("due", "Prod Due Date"))
    EDITABLE = ("prod_pcs", "job_pcs", "due")

    def __init__(self, user=None, parent=None):
        super().__init__("Job Card", with_picker=False, parent=parent)
        self.user = user
        self.outer.removeWidget(self.header)
        self.header.hide()
        self.vr = QLabel("")
        f = self.vr.font()
        f.setBold(True)
        self.vr.setFont(f)
        self.date = QDateEdit(_qdate(None))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd-MM-yyyy")
        self.edit_job = QLineEdit()
        self.edit_job.setPlaceholderText("Edit Job#")
        self.edit_job.setMaximumWidth(110)
        self.edit_job.returnPressed.connect(self._edit_job)
        for w in (QLabel("Vr No :"), self.vr, QLabel("Date"), self.date,
                  QLabel("Edit Job#"), self.edit_job):
            self.toolbar.addWidget(w)
        self.toolbar.addStretch(1)
        self.button("Show Orders", self._show_orders, primary=True)
        self.b_save = self.button("Save", self._save, primary=True)
        self.button("New", self.refresh)
        self.last = QLabel("")
        self.last.setObjectName("H2")
        self.outer.addWidget(self.last)
        self.grid = _table([l for _k, l in self.COLS])
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                  | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.outer.addWidget(self.grid, 1)
        self.hint = QLabel("Show Orders lists the order lines waiting for their jobs. Pick "
                           "them, set Prod Pcs (made now) and Job/Pcs (pieces per job card), "
                           "Save - the jobs go to Job Mapping.")
        self.hint.setObjectName("Muted")
        self.hint.setWordWrap(True)
        self.outer.addWidget(self.hint)
        self.lines: list[dict[str, Any]] = []
        self.refresh()

    def refresh(self) -> None:
        with SessionLocal() as s:
            self.vr.setText(str(production.next_job_card_vr(s)))
            last = production.last_job_no(s)
        self.last.setText(f"Last Job Card No. : {last or '—'}")
        self.lines = []
        self.edit_job.clear()
        self.b_save.setEnabled(True)
        self._fill()

    def _fill(self, readonly: bool = False) -> None:
        self.grid.setRowCount(0)
        for row in self.lines:
            r = self.grid.rowCount()
            self.grid.insertRow(r)
            for c, (k, _l) in enumerate(self.COLS):
                v = row.get(k)
                editable = not readonly and k in self.EDITABLE
                it = _item(v.strftime("%d-%m-%Y") if k == "due" and v else v,
                           TINT_RECEIVE if editable else None,
                           right=k in ("ord_pcs", "prod_pcs", "job_pcs"))
                flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                if editable:
                    flags |= Qt.ItemFlag.ItemIsEditable
                it.setFlags(flags)
                self.grid.setItem(r, c, it)
        _fit_columns(self.grid, 4)

    def _show_orders(self) -> None:
        with SessionLocal() as s:
            rows = production.pending_for_explode(s)
        taken = {(l["_order_id"], l["_sno"]) for l in self.lines}
        rows = [r for r in rows if (r["_order_id"], r["_sno"]) not in taken]
        dlg = ExplodePickDialog(rows, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        for row in dlg.picked():
            self.lines.append({**row, "prod_pcs": row["pending"], "job_pcs": row["pending"],
                               "due": row["del_dt"]})
        self.b_save.setEnabled(True)
        self._fill()

    def _cell(self, r: int, key: str) -> str:
        it = self.grid.item(r, [k for k, _l in self.COLS].index(key))
        return (it.text() if it else "").strip()

    def _save(self) -> None:
        from datetime import datetime as _dt
        out = []
        for r, row in enumerate(self.lines):
            try:
                prod = int(self._cell(r, "prod_pcs") or 0)
                per = int(self._cell(r, "job_pcs") or 0)
            except ValueError:
                _warn(self, "Job Card", f"Row {r + 1}: Prod Pcs and Job/Pcs are whole pieces.")
                return
            due_txt = self._cell(r, "due")
            try:
                due = _dt.strptime(due_txt, "%d-%m-%Y").date() if due_txt else None
            except ValueError:
                _warn(self, "Job Card", f"Row {r + 1}: Prod Due Date as dd-mm-yyyy.")
                return
            out.append({"order_id": row["_order_id"], "sno": row["_sno"],
                        "prod_pcs": prod, "job_pcs": per, "due": due})
        if not out:
            _info(self, "Job Card", "Show Orders and pick the order lines first.")
            return
        if not confirm_save(self, f"job card for {len(out)} order line(s)"):
            return
        with SessionLocal() as s:
            try:
                vr, jobs = production.explode_orders(s, out, vr_date=_pydate(self.date))
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        _info(self, "Saved", f"Job Card Vr {vr}: job(s) {', '.join(map(str, jobs))} - "
                             "now pending in Job Mapping.")
        self.refresh()

    def _edit_job(self) -> None:
        """Edit Job#: show the Job Card voucher a job was made on."""
        from diagold.db.models import Job as _Job
        try:
            no = int(self.edit_job.text().strip())
        except ValueError:
            return
        with SessionLocal() as s:
            job = s.scalar(select(_Job).where(_Job.job_no == no))
            if job is None:
                _info(self, "Job Card", f"No job {no}.")
                return
            same = [job] if not job.job_card_vr else list(s.scalars(
                select(_Job).where(_Job.job_card_vr == job.job_card_vr).order_by(_Job.job_no)))
            self.vr.setText(str(job.job_card_vr or "— (allotted on the order's save)"))
            self.lines = []
            for j in same:
                o = s.get(Order, j.order_id) if j.order_id else None
                line = next((l for l in o.lines if l.sno == j.line_sno), None) if o else None
                client = s.get(Account, j.account_id) if j.account_id else None
                metal = s.get(Metal, j.metal_id) if j.metal_id else None
                self.lines.append({
                    "ord_no": o.order_no if o else "", "ord_date": o.order_date if o else None,
                    "ref_no": o.ref if o else "", "client": client.name if client else "stock",
                    "sku": j.product_sku.sku_code if j.product_sku else "", "c_ref": j.c_ref,
                    "metal": f"{metal.name} {metal.print_on_tag}".strip() if metal else "",
                    "col": j.colour, "size": (line.size if line else "") or "-",
                    "del_dt": j.prod_del_date, "ord_pcs": line.pcs if line else "",
                    "prod_pcs": j.pcs, "job_pcs": f"job {j.job_no}", "due": j.prod_del_date})
        self.b_save.setEnabled(False)
        self._fill(readonly=True)


# --------------------------------------------------------------------------
# Job Mapping (T-03)
# --------------------------------------------------------------------------
class JobMappingWidget(_Screen):
    """Pending queue as a first-class list (UX4), then the route per job."""

    def __init__(self, user=None, parent=None):
        super().__init__("Job Mapping", with_picker=False, parent=parent, scroll=True)
        self.user = user
        # Edit JobNo (5 Nov T-06): find any job and see whether it is mapped.
        self.job_box = QLineEdit()
        self.job_box.setPlaceholderText("Job No")
        self.job_box.setMaximumWidth(110)
        self.job_box.returnPressed.connect(self._find_job)
        self.toolbar.addWidget(QLabel("Job No"))
        self.toolbar.addWidget(self.job_box)
        self.button("Find", self._find_job)
        self.show_all = QCheckBox("Show Jobs (mapped too)")
        self.show_all.toggled.connect(self.refresh)
        self.toolbar.addWidget(self.show_all)
        self.toolbar.addStretch(1)
        self.button("Refresh", self.refresh)
        self.button("Print", self._print)
        self.found = QLabel("")
        self.found.setWordWrap(True)
        self.outer.addWidget(self.found)

        # One line for the picked job instead of the big header card: the
        # pending list and the whole route fit on one screen (T-06).
        self.outer.removeWidget(self.header)
        self.header.hide()

        self.queue_box = QGroupBox("Pending Jobs For Definition")
        ql = QVBoxLayout(self.queue_box)
        self.queue = _table(["Ord No", "Date", "Ref No", "C-Code", "SKU", "C-Ref", "Metal",
                             "Col", "Job No", "Pcs", "Status", "Image"])
        self.queue.itemSelectionChanged.connect(self._pick_from_queue)
        # At least 8 rows without scrolling inside the list.
        self.queue.setMinimumHeight(ROW_HEIGHT * 8 + 34)
        ql.addWidget(self.queue)
        self.outer.addWidget(self.queue_box)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QGroupBox("Jobs of this order")
        ll = QVBoxLayout(left)
        self.siblings = _table(["SKU", "C-Ref", "Ord Ref", "JobNo", "Pcs", "Prod Date",
                                "Prod Del Date", "Manual", "Status"])
        self.siblings.itemSelectionChanged.connect(self._pick_sibling)
        ll.addWidget(self.siblings)
        split.addWidget(left)

        right = QGroupBox("Process route for the selected job")
        rl = QVBoxLayout(right)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Process Group"))
        self.group = QComboBox()
        bar.addWidget(self.group)
        bar.addWidget(QLabel("Start"))
        self.start = QDateEdit(_qdate(None))
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat("yyyy-MM-dd")
        bar.addWidget(self.start)
        b_apply = QPushButton("Apply Group")
        b_apply.clicked.connect(self._apply_group)
        bar.addWidget(b_apply)
        # Apply Group only fills the steps; the job is mapped when the route is
        # saved - and the Save under the eleven steps sat below a 768-high
        # screen, so jobs stayed "Not mapped" (16 Nov). Save is here too.
        b_save_top = QPushButton("Save Route")
        b_save_top.setObjectName("Primary")
        b_save_top.clicked.connect(self._save)
        bar.addWidget(b_save_top)
        bar.addStretch(1)
        rl.addLayout(bar)
        self.steps = QTableWidget(0, 3)
        self.steps.setHorizontalHeaderLabels(["Sno", "Process", "Prod Due Date"])
        self.steps.verticalHeader().setVisible(False)
        self.steps.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.steps.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.steps.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Every step of a route at once - the Default group has 11.
        self.steps.setMinimumHeight(ROW_HEIGHT * 12 + 34)
        rl.addWidget(self.steps)
        bar2 = QHBoxLayout()
        for label, slot, primary in (("Add Step", self._add_step, False),
                                     ("Remove Step", self._remove_step, False),
                                     ("Save Route", self._save, True),
                                     ("Copy To All", self._copy_all, False)):
            b = QPushButton(label)
            if primary:
                b.setObjectName("Primary")
            b.clicked.connect(slot)
            bar2.addWidget(b)
        bar2.addStretch(1)
        rl.addLayout(bar2)
        split.addWidget(right)
        # List of Process beside the route, as the legacy: double-click adds
        # that process as a step (or puts it on the selected step).
        procs = QGroupBox("List of Process")
        pl = QVBoxLayout(procs)
        self.proc_list = QListWidget()
        self.proc_list.itemDoubleClicked.connect(self._process_picked)
        pl.addWidget(self.proc_list)
        split.addWidget(procs)
        split.setSizes([420, 560, 200])
        self.outer.addWidget(split, 3)

        self._processes: list[tuple[int, str]] = []
        self._queue_ids: list[int] = []
        self._sibling_ids: list[int] = []
        self.refresh()

    # -- data ---------------------------------------------------------
    def refresh(self) -> None:
        with SessionLocal() as s:
            self._processes = [(p.id, p.name) for p in s.scalars(
                select(ManufacturingProcess).where(ManufacturingProcess.is_active == True)
                .order_by(ManufacturingProcess.sequence, ManufacturingProcess.name))]
            self.proc_list.clear()
            for pid, name in self._processes:
                it = QListWidgetItem(name)
                it.setData(Qt.ItemDataRole.UserRole, pid)
                self.proc_list.addItem(it)
            self.group.blockSignals(True)
            self.group.clear()
            self.group.addItems(production.group_names(s))
            self.group.blockSignals(False)
            stmt = select(Job).where(Job.status != "cancelled").order_by(Job.job_no)
            if not self.show_all.isChecked():
                stmt = stmt.where(Job.status == "pending")
            self.queue.setRowCount(0)
            self._queue_ids = []
            for job in s.scalars(stmt):
                order = s.get(Order, job.order_id) if job.order_id else None
                client = s.get(Account, job.account_id) if job.account_id else None
                sku = s.get(ProductSku, job.product_sku_id) if job.product_sku_id else None
                metal = s.get(Metal, job.metal_id) if job.metal_id else None
                image = Path(sku.image_finished or sku.image_design).name if sku and (
                    sku.image_finished or sku.image_design) else ""
                vals = [order.order_no if order else "", order.order_date if order else "",
                        order.ref if order else "", client.code if client else "",
                        sku.sku_code if sku else "", job.c_ref, metal.name if metal else "",
                        job.colour, job.job_no, job.pcs, job.status, image]
                r = self.queue.rowCount()
                self.queue.insertRow(r)
                for c, v in enumerate(vals):
                    self.queue.setItem(r, c, _item(v, right=c in (0, 8, 9)))
                self._queue_ids.append(job.id)
            self.queue.resizeColumnsToContents()
            self.queue_box.setTitle(
                ("Jobs" if self.show_all.isChecked() else "Pending Jobs For Definition")
                + f"  ({len(self._queue_ids)})")
        if self.job_id and self.job_id in self._queue_ids:
            self.queue.selectRow(self._queue_ids.index(self.job_id))
        elif self._queue_ids:
            self.queue.selectRow(0)
        else:
            self.job_id = None
            self._load_job()

    def _pick_from_queue(self) -> None:
        rows = self.queue.selectionModel().selectedRows()
        if not rows:
            return
        self.job_id = self._queue_ids[rows[0].row()]
        self._load_job()

    def _pick_sibling(self) -> None:
        rows = self.siblings.selectionModel().selectedRows()
        if not rows:
            return
        job_id = self._sibling_ids[rows[0].row()]
        if job_id != self.job_id:
            self.job_id = job_id
            self._load_job(keep_siblings=True)

    def _load_job(self, keep_siblings: bool = False) -> None:
        self.steps.setRowCount(0)
        if not keep_siblings:
            self.siblings.setRowCount(0)
            self._sibling_ids = []
        if not self.job_id:
            self.header.clear()
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            self.header.set_job(s, job)
            if not keep_siblings:
                order = s.get(Order, job.order_id) if job.order_id else None
                sibs = list(s.scalars(select(Job).where(Job.order_id == job.order_id,
                                                        Job.status != "cancelled")
                                      .order_by(Job.job_no))) if job.order_id else [job]
                for j in sibs:
                    sku = s.get(ProductSku, j.product_sku_id) if j.product_sku_id else None
                    vals = [sku.sku_code if sku else "", j.c_ref, order.ref if order else "",
                            j.job_no, j.pcs, j.prod_date, j.prod_del_date,
                            "Y" if j.manual else "N", j.status]
                    r = self.siblings.rowCount()
                    self.siblings.insertRow(r)
                    for c, v in enumerate(vals):
                        self.siblings.setItem(r, c, _item(v, right=c in (3, 4)))
                    self._sibling_ids.append(j.id)
                self.siblings.resizeColumnsToContents()
                if self.job_id in self._sibling_ids:
                    self.siblings.blockSignals(True)
                    self.siblings.selectRow(self._sibling_ids.index(self.job_id))
                    self.siblings.blockSignals(False)
            for st in job.steps:
                self._add_step(st.process_id, st.due_date)
            if job.prod_date:
                self.start.setDate(_qdate(job.prod_date))

    def _process_picked(self, item) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        rows = self.steps.selectionModel().selectedRows()
        if rows:
            combo = self.steps.cellWidget(rows[0].row(), 1)
            combo.setCurrentIndex(max(combo.findData(pid), 0))
        else:
            self._add_step(pid)

    def _find_job(self) -> None:
        """Job No box: open the job and say whether it is mapped, and how."""
        text = self.job_box.text().strip()
        if not text.isdigit():
            return
        with SessionLocal() as s:
            job = s.scalar(select(Job).where(Job.job_no == int(text)))
            if job is None:
                self.found.setText(f"<b>Job {text}</b> does not exist.")
                return
            route = production.route_string(s, job)
            mapped = job.status not in ("pending", "cancelled") and bool(route)
            self.found.setText(
                f"<b>Job {job.job_no}</b> — "
                + (f"<span style='color:#0E6B54'><b>Mapped</b></span>: {route}" if mapped
                   else "<span style='color:#B3261E'><b>Not mapped</b></span>"
                   + (" (cancelled)" if job.status == "cancelled" else "")))
            jid, cancelled = job.id, job.status == "cancelled"
        if not cancelled:
            self.show_job(jid)

    def show_job(self, job_id: int) -> None:
        """Land on a given job - from Job History's Update button, or a report."""
        with SessionLocal() as s:
            job = s.get(Job, job_id)
        if job is not None and job.status != "pending" and not self.show_all.isChecked():
            self.show_all.blockSignals(True)
            self.show_all.setChecked(True)
            self.show_all.blockSignals(False)
        self.job_id = job_id
        self.refresh()

    # -- route editor -------------------------------------------------
    def _add_step(self, process_id: int | None = None, due: date | None = None) -> None:
        r = self.steps.rowCount()
        self.steps.insertRow(r)
        self.steps.setRowHeight(r, ROW_HEIGHT)
        self.steps.setItem(r, 0, _item(r + 1, right=True))
        combo = QComboBox()
        for pid, name in self._processes:
            combo.addItem(name, pid)
        if process_id:
            i = combo.findData(process_id)
            combo.setCurrentIndex(max(i, 0))
        from diagold.ui.crud import _type_to_pick
        _type_to_pick(combo)          # type "camm", Enter (5 Nov T-06)
        self.steps.setCellWidget(r, 1, combo)
        d = QDateEdit(_qdate(due))
        d.setCalendarPopup(True)
        d.setDisplayFormat("yyyy-MM-dd")
        self.steps.setCellWidget(r, 2, d)

    def _remove_step(self) -> None:
        rows = self.steps.selectionModel().selectedRows()
        r = rows[0].row() if rows else self.steps.rowCount() - 1
        if r >= 0:
            self.steps.removeRow(r)
            for i in range(self.steps.rowCount()):
                self.steps.setItem(i, 0, _item(i + 1, right=True))

    def _apply_group(self) -> None:
        if not self.job_id:
            return
        from datetime import timedelta
        with SessionLocal() as s:
            procs = production.group_steps(s, self.group.currentText())
        if not procs:
            _warn(self, "Process Group", "That group has no steps - add them under "
                                         "Master > Set Default Process.")
            return
        self.steps.setRowCount(0)
        start = _pydate(self.start)
        for i, p in enumerate(procs, start=1):
            self._add_step(p.id, start + timedelta(days=i))

    def _rows(self) -> list[dict]:
        out = []
        for r in range(self.steps.rowCount()):
            combo = self.steps.cellWidget(r, 1)
            d = self.steps.cellWidget(r, 2)
            out.append({"process_id": combo.currentData(), "due_date": _pydate(d)})
        return out

    def _save(self) -> None:
        if not self.job_id:
            _info(self, "Job Mapping", "Pick a job from the queue first.")
            return
        if not confirm_save(self, "the route"):
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            try:
                production.set_job_steps(s, job, self._rows())
                job.prod_date = _pydate(self.start)
                s.commit()
                n = job.job_no
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        keep = self.job_id
        self.refresh()
        self.job_id = keep
        self._load_job()
        _info(self, "Job Mapping", f"Route saved on job {n}.")

    def _copy_all(self) -> None:
        if not self.job_id:
            return
        if not confirm_save(self, "this route on every job of the order"):
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            try:
                if self.steps.rowCount() and not job.steps:
                    production.set_job_steps(s, job, self._rows())
                n = production.copy_route_to_siblings(s, job)
                s.commit()
                jn = job.job_no
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Copy To All", str(exc))
                return
        keep = self.job_id
        self.refresh()
        self.job_id = keep
        self._load_job()
        _info(self, "Copy To All", f"Route of job {jn} copied to {n} other job(s) of its order.")

    def _print(self) -> None:
        if not self.job_id:
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            tpl = documents.templates_for(s, "blank_front")
            if not tpl:
                return
            path = documents.print_job(s, job, tpl[0], getattr(self.user, "id", None))
            s.commit()
        _info(self, "Print", f"Saved {path}")


# --------------------------------------------------------------------------
# Planning Printing Options (T-04)
# --------------------------------------------------------------------------
class PrintingOptionsWidget(_Screen):
    def __init__(self, user=None, parent=None):
        super().__init__("Planning Printing Options", with_picker=False, parent=parent,
                         scroll=True)
        self.user = user
        self.outer.removeWidget(self.header)
        self.header.setVisible(False)
        self.toolbar.addStretch(1)
        self.button("Templates…", self._templates)
        self.button("Open print folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(documents.PRINT_DIR))))

        form_box = QGroupBox("What to print")
        form = QGridLayout(form_box)
        form.setHorizontalSpacing(12)
        form.addWidget(QLabel("Order No"), 0, 0)
        self.order = QComboBox()
        form.addWidget(self.order, 0, 1)
        self.r_order = QRadioButton("every job of the order")
        self.r_order.setChecked(True)
        form.addWidget(self.r_order, 0, 2)
        form.addWidget(QLabel("Job No"), 1, 0)
        self.job = JobPicker()
        form.addWidget(self.job, 1, 1)
        self.r_job = QRadioButton("this job only")
        form.addWidget(self.r_job, 1, 2)
        self.outer.addWidget(form_box)

        prints_box = QGroupBox("PRINTS")
        pg = QGridLayout(prints_box)
        self.checks: dict[str, tuple[QCheckBox, QComboBox]] = {}
        for i, (kind, label) in enumerate(PrintTemplate.KINDS):
            cb = QCheckBox(label)
            cb.setChecked(kind == "job_sheet")
            combo = QComboBox()
            pg.addWidget(cb, i, 0)
            pg.addWidget(QLabel("Template"), i, 1)
            pg.addWidget(combo, i, 2)
            self.checks[kind] = (cb, combo)
        pg.setColumnStretch(2, 1)
        self.outer.addWidget(prints_box)

        bar = QHBoxLayout()
        b_print = QPushButton("Print")
        b_print.setObjectName("Primary")
        b_print.clicked.connect(self._print)
        bar.addWidget(b_print)
        b_exit = QPushButton("Exit")
        b_exit.clicked.connect(self.close_requested.emit)
        bar.addWidget(b_exit)
        bar.addStretch(1)
        self.outer.addLayout(bar)

        note = QLabel("The job sheet is generated from job data, not re-typed. Every "
                      "seeded layout is a marked PLACEHOLDER until the client's Word "
                      "format arrives (C-02) - then the template is edited to match it, "
                      "with no code change.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.outer.addWidget(note)

        log_box = QGroupBox("Recent prints")
        ll = QVBoxLayout(log_box)
        self.log = _table(["Printed at", "Print", "Job", "By", "File"])
        ll.addWidget(self.log)
        self.outer.addWidget(log_box, 1)
        self.refresh()

    def refresh(self) -> None:
        with SessionLocal() as s:
            self.order.clear()
            for o in s.scalars(select(Order).order_by(Order.order_no.desc())):
                client = s.get(Account, o.account_id) if o.account_id else None
                self.order.addItem(f"{o.order_no} · {client.name if client else 'stock'} · "
                                   f"{_s(o.order_date)}", o.id)
            for kind, (cb, combo) in self.checks.items():
                combo.clear()
                for t in documents.templates_for(s, kind):
                    combo.addItem(t.name, t.id)
                cb.setEnabled(combo.count() > 0)
            self.log.setRowCount(0)
            for pl in s.scalars(select(PrintLog).order_by(PrintLog.id.desc()).limit(50)):
                job = s.get(Job, pl.job_id) if pl.job_id else None
                user = s.get(User, pl.user_id) if pl.user_id else None
                r = self.log.rowCount()
                self.log.insertRow(r)
                for c, v in enumerate([pl.printed_at.strftime("%d-%b-%y %H:%M") if pl.printed_at
                                       else "", pl.kind, job.job_no if job else "",
                                       user.full_name if user else "", pl.file_path]):
                    self.log.setItem(r, c, _item(v))
            self.log.resizeColumnsToContents()

    def _print(self) -> None:
        wanted = [(kind, combo.currentData()) for kind, (cb, combo) in self.checks.items()
                  if cb.isChecked() and combo.currentData()]
        if not wanted:
            _info(self, "Print", "Tick at least one print.")
            return
        paths: list[Path] = []
        with SessionLocal() as s:
            if self.r_job.isChecked():
                jobs = [s.get(Job, self.job.job_id())] if self.job.job_id() else []
            else:
                jobs = list(s.scalars(select(Job).where(Job.order_id == self.order.currentData(),
                                                        Job.status != "cancelled")))
            if not jobs:
                _info(self, "Print", "Nothing to print for that selection.")
                return
            for job in jobs:
                for kind, tid in wanted:
                    tpl = s.get(PrintTemplate, tid)
                    paths.append(documents.print_job(s, job, tpl, getattr(self.user, "id", None)))
            s.commit()
        self.refresh()
        _info(self, "Print", f"{len(paths)} file(s) written to\n{documents.PRINT_DIR}")

    def _templates(self) -> None:
        from diagold.ui.specs import SPECS
        show_in_dialog(self, CrudWidget(SPECS["production_planning.print_templates"]),
                       "Print Templates", (1000, 640))
        self.refresh()


# --------------------------------------------------------------------------
# Order Day Book (T-06)
# --------------------------------------------------------------------------
DAY_BOOK_COLS = [("date", "DATE"), ("ord_no", "ORD NO"), ("vr_type", "VR TYPE"),
                 ("ref_no", "REF NO"), ("particulars", "PARTICULARS"), ("family", "Family"),
                 ("ref", "REF"), ("metal", "METAL"), ("loss_pct", "LOSS %"), ("col", "COL"),
                 ("size", "SIZE"), ("pcs", "PCS"), ("gwt_pcs", "G-WT/PCS"), ("del_dt", "DEL-DT"),
                 ("job_no", "JOB NO"), ("job_pcs", "JOB PCS"), ("prod_dt", "PROD-DT"),
                 ("priority", "PRIORITY"), ("remark", "REMARK"), ("sku", "SKU")]
_GROUPS = {"None": None, "Customer": "particulars", "Metal": "metal", "Date": "date",
           "Priority": "priority"}


def _financial_year() -> tuple[date, date]:
    today = date.today()
    start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
    return start, date(start.year + 1, 3, 31)


class OrderDayBookWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(10)
        h1 = QLabel("Order Day Book")
        h1.setObjectName("H1")
        outer.addWidget(h1)
        bar = QHBoxLayout()
        fy0, fy1 = _financial_year()
        bar.addWidget(QLabel("From"))
        self.d_from = QDateEdit(_qdate(fy0))
        self.d_to = QDateEdit(_qdate(fy1))
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd-MM-yyyy")
        bar.addWidget(self.d_from)
        bar.addWidget(QLabel("To"))
        bar.addWidget(self.d_to)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 1)
        bar.addWidget(QLabel("Group"))
        self.group = QComboBox()
        self.group.addItems(list(_GROUPS))
        bar.addWidget(self.group)
        for label, slot in (("Refresh", self.refresh),
                            ("Export", lambda: _export_csv(self, self.table, "order_day_book.csv")),
                            ("Print", lambda: _print_table(self, "Order Day Book", self.table,
                                                           "order_day_book"))):
            b = QPushButton(label)
            b.clicked.connect(slot)
            bar.addWidget(b)
        outer.addLayout(bar)
        self.table = _table([l for _, l in DAY_BOOK_COLS])
        outer.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        outer.addWidget(self.status)
        self.search.textChanged.connect(self.refresh)
        self.group.currentTextChanged.connect(self.refresh)
        self.d_from.dateChanged.connect(self.refresh)
        self.d_to.dateChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        with SessionLocal() as s:
            rows = production.order_day_book(s, _pydate(self.d_from), _pydate(self.d_to),
                                             self.search.text())
        key = _GROUPS[self.group.currentText()]
        if key:
            rows.sort(key=lambda r: (str(r.get(key) or ""), r["date"], r["ord_no"]))
        self.table.setRowCount(0)
        totals = {"pcs": 0, "gwt_pcs": Decimal("0"), "job_pcs": 0}
        sub = dict(totals)
        current: Any = None
        in_group = False

        def emit_subtotal(label: str) -> None:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, (k, _) in enumerate(DAY_BOOK_COLS):
                v = f"{label} total" if k == "particulars" else sub.get(k, "")
                self.table.setItem(r, c, _item(v, TINT_GROUP, right=k in totals, bold=True))

        for row in rows:
            if key and (not in_group or row.get(key) != current):
                if in_group:
                    emit_subtotal(_s(current))
                current, in_group = row.get(key), True
                sub = {"pcs": 0, "gwt_pcs": Decimal("0"), "job_pcs": 0}
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, (k, _) in enumerate(DAY_BOOK_COLS):
                self.table.setItem(r, c, _item(row.get(k), right=k in
                                               ("ord_no", "loss_pct", "pcs", "gwt_pcs",
                                                "job_no", "job_pcs")))
            for k in totals:
                v = row.get(k) or 0
                totals[k] += v
                sub[k] += v
        if in_group:
            emit_subtotal(_s(current))
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, (k, _) in enumerate(DAY_BOOK_COLS):
            v = "TOTAL" if k == "particulars" else totals.get(k, "")
            self.table.setItem(r, c, _item(v, TINT_GROUP, right=k in totals, bold=True))
        self.table.resizeColumnsToContents()
        self.status.setText(f"{len(rows)} order line(s) · {_s(_pydate(self.d_from))} to "
                            f"{_s(_pydate(self.d_to))}")


# --------------------------------------------------------------------------
# Options (Tools > Option) - the Production-Planning menu switches (T-07)
# --------------------------------------------------------------------------
class OptionsWidget(QWidget):
    """Tools ▸ Option: the legacy settings tree (5 Oct §4.6) and the menu
    switches."""

    nav_changed = Signal()

    def __init__(self, user=None, parent=None):
        super().__init__(parent)
        self.user = user
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(12)
        h1 = QLabel("Options")
        h1.setObjectName("H1")
        outer.addWidget(h1)
        tabs = QTabWidget()
        outer.addWidget(tabs, 1)
        tabs.addTab(self._settings_page(), "Settings")
        page = QWidget()
        pl = QVBoxLayout(page)
        box = QGroupBox("Production Planning menu")
        # The menu switches scroll: the list is taller than a laptop screen.
        page_scroll = QScrollArea()
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_scroll.setWidget(page)
        bl = QVBoxLayout(box)
        note = QLabel("The client said only two of these are used day to day and the rest "
                      "should go - but has not yet named the two (C-01). Until then the "
                      "items demonstrated on the call are on; the rest are off. Tick or "
                      "untick and Save - the menu changes without a code change.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        bl.addWidget(note)
        self.checks: dict[str, QCheckBox] = {}
        group = MENU_BY_KEY["production_planning"]
        with SessionLocal() as s:
            for item in group.items:
                cb = QCheckBox(item.label)
                cb.setChecked(settings.menu_visible(item.key, s))
                self.checks[item.key] = cb
                bl.addWidget(cb)
        pl.addWidget(box)
        hbox = QGroupBox("Other menu items - off unless the client wants them back")
        hl = QVBoxLayout(hbox)
        with SessionLocal() as s:
            for key, label in settings.MENU_DEFAULT_HIDDEN.items():
                cb = QCheckBox(label)
                cb.setChecked(settings.menu_visible(key, s))
                self.checks[key] = cb
                hl.addWidget(cb)
        pl.addWidget(hbox)
        pl.addStretch(1)
        tabs.addTab(page_scroll, "Menu")
        bar = QHBoxLayout()
        b = QPushButton("Save")
        b.setObjectName("Primary")
        b.clicked.connect(self._save)
        bar.addWidget(b)
        bar.addStretch(1)
        outer.addLayout(bar)

    def _settings_page(self) -> QWidget:
        """Sections ▸ Particulars / Value / Description / Changed by."""
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Particulars", "Value", "Description", "Changed by / at"])
        self.tree.setColumnWidth(0, 300)
        self.tree.setColumnWidth(1, 200)
        self.tree.setColumnWidth(2, 420)
        self.editors: dict[str, QWidget] = {}
        from diagold.services import mfg_pricing
        with SessionLocal() as s:
            for section in settings.SECTIONS:
                top = QTreeWidgetItem([section])
                f = top.font(0)
                f.setBold(True)
                top.setFont(0, f)
                self.tree.addTopLevelItem(top)
                items = [st for st in settings.SETTINGS_TREE if st.section == section]
                if not items:
                    QTreeWidgetItem(top, ["(no settings yet)"])
                for st in items:
                    who, at = settings.changed_info(s, st.key)
                    it = QTreeWidgetItem(top, [st.label, "", st.description,
                                               f"{who} {at:%d-%m-%Y %H:%M}" if at else ""])
                    value = settings.get_setting(s, st.key, st.default)
                    if st.kind == "bool":
                        ed = QComboBox()
                        ed.addItem("True", "1")
                        ed.addItem("False", "0")
                        ed.setCurrentIndex(0 if value == "1" else 1)
                    elif st.kind == "choice":
                        ed = QComboBox()
                        choices = st.choices
                        if st.key == mfg_pricing.TAG_DISPLAY_SETTING:
                            choices = tuple((k, lbl) for k, (lbl, _f)
                                            in mfg_pricing.TAG_FORMATTERS.items())
                        for k, lbl in choices:
                            ed.addItem(lbl, k)
                        ed.setCurrentIndex(max(ed.findData(value), 0))
                    else:
                        ed = QLineEdit(value)
                    self.editors[st.key] = ed
                    if st.key == "img.roots":
                        # Check: can this PC read each photo folder (17 Nov T-07).
                        box = QWidget()
                        row = QHBoxLayout(box)
                        row.setContentsMargins(0, 0, 0, 0)
                        row.addWidget(ed, 1)
                        chk = QPushButton("Check")
                        chk.clicked.connect(lambda _c=False, e=ed: self._check_images(e))
                        row.addWidget(chk)
                        self.tree.setItemWidget(it, 1, box)
                        continue
                    self.tree.setItemWidget(it, 1, ed)
                top.setExpanded(True)
        return self.tree

    def _check_images(self, ed: QLineEdit) -> None:
        """Each image folder typed: reachable from this PC, and how many photos."""
        from diagold.services import images
        lines = []
        for folder in [f.strip() for f in ed.text().split(";") if f.strip()]:
            n = images.count_in(folder)
            lines.append(f"{folder}:  " + (f"{n} photo(s)" if n is not None
                                           else "NOT reachable from this PC"))
        QMessageBox.information(self, "Image folders",
                                "\n".join(lines) or "No folder entered.")
        images.refresh()

    def _values(self) -> dict[str, str]:
        out = {}
        for key, ed in self.editors.items():
            out[key] = ed.currentData() if isinstance(ed, QComboBox) else ed.text().strip()
        return out

    def _save(self) -> None:
        if not confirm_save(self, "the options"):
            return
        who = getattr(self.user, "username", "") or ""
        with SessionLocal() as s:
            for key, cb in self.checks.items():
                settings.set_menu_visible(s, key, cb.isChecked())
            for key, value in self._values().items():
                settings.set_setting(s, key, value, who)
            s.commit()
        production._basis_cache = (-1e9, "issued")   # read the new basis at once
        self.nav_changed.emit()
        _info(self, "Options", "Saved. The menu and settings have been updated.")


# --------------------------------------------------------------------------
# Rtn To Inv - Stone, with Show Pending (18 Sept T-05)
# --------------------------------------------------------------------------
class StoneReturnWidget(_Screen):
    """Enter the job number, Show Pending lists what its bag still holds, tick
    the lines and quantities coming back. Returned credits the location the
    stones were picked from; Breakage is recorded separately.

    Metal comes back through the Manufacturing side; mould and finding
    returns are "not used, never needed" (18 Sept D1) - those classes sit
    behind a switch in Tools > Option.
    """

    def __init__(self, user=None, parent=None):
        super().__init__("Rtn To Inv – Stone", parent=parent)
        self.user = user
        self.btn_pending = self.button("Show Pending", self._show_pending, primary=True)
        self.button("Save", self._save)
        # A saved return changed or taken back (19 Nov): pick it below.
        self.button("Edit", self._edit_return, secondary=True)
        self.button("Delete", self._delete_return, secondary=True)
        self.button("Print", self._print, secondary=True)
        self.button("Job Card Bag",
                    lambda: self.open_requested.emit("production_planning.job_card_bag"),
                    secondary=True)
        self._other = self.button("Other classes…", self._other_classes, secondary=True)
        self._other.setVisible(settings.flag("pp.return_other_classes", False))
        self.button("Exit", self.close_requested.emit, secondary=True)

        form = QHBoxLayout()
        form.setSpacing(10)
        form.addWidget(QLabel("Vr No"))
        self.vr_no = QLabel("—")
        self.vr_no.setObjectName("CardValue")
        self.vr_no.setStyleSheet("font-size:16px;")
        form.addWidget(self.vr_no)
        form.addSpacing(12)
        form.addWidget(QLabel("Date"))
        self.date = QDateEdit(_qdate(None))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        form.addWidget(self.date)
        form.addSpacing(12)
        form.addWidget(QLabel("Contact Person"))
        self.contact = QComboBox()
        self.contact.addItem("— none —", None)
        self.contact.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.contact.setMinimumContentsLength(14)
        form.addWidget(self.contact, 1)
        form.addSpacing(12)
        form.addWidget(QLabel("Remark"))
        self.remark = QLineEdit()
        form.addWidget(self.remark, 1)
        self.outer.addLayout(form)

        self.grid = auto_fit(QTableWidget(0, 12))
        self.grid.setHorizontalHeaderLabels(["Location", "Type", "SSKU", "Size", "Bal Pcs",
                                             "Bal Wt", "Return Pcs", "Return Wt", "Unit",
                                             "Amount", "JobNo", "Account"])
        self.grid.verticalHeader().setVisible(False)
        self.grid.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.grid.horizontalHeader().setStretchLastSection(True)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.outer.addWidget(self.grid, 3)
        note = QLabel("Show Pending lists every stone still in the job's bag. Enter the pieces "
                      "coming back (weight follows the bag's average and can be changed). "
                      "Returned → the location's stock goes up; Breakage → leaves the bag only "
                      "(where it goes and how it is valued is open, 18 Sept Q5).")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.outer.addWidget(note)

        hist = QGroupBox("Return vouchers on this job")
        hl = QVBoxLayout(hist)
        self.history = _table(["Vr No", "Date", "Type", "SSKU", "Size", "Pcs", "Weight",
                               "Location", "Amount", "Remark"])
        hl.addWidget(self.history)
        self.outer.addWidget(hist, 2)
        self._rows: list[production.BagRow] = []
        self._pending_for: int | None = None
        self.refresh()

    def refresh(self) -> None:
        with SessionLocal() as s:
            self.vr_no.setText(str(production.next_number(s, InventoryReturn.vr_no)))
            if self.contact.count() <= 1:
                for a in s.scalars(select(Account).order_by(Account.name)):
                    self.contact.addItem(a.name, a.id)
            job = s.get(Job, self.job_id) if self.job_id else None
            self.header.set_job(s, job)
            self.history.setRowCount(0)
            self._hist_ids: list[int] = []
            if job is not None:
                locs = {l.id: l for l in s.scalars(select(Location))}
                for ret in s.scalars(select(InventoryReturn)
                                     .where(InventoryReturn.job_id == job.id,
                                            InventoryReturn.material_class == "stone")
                                     .order_by(InventoryReturn.vr_no.desc())):
                    for l in ret.lines:
                        bag = s.get(JobBagLine, l.bag_line_id) if l.bag_line_id else None
                        sku = s.get(StoneSku, bag.stone_sku_id) if bag and bag.stone_sku_id else None
                        loc = locs.get(l.location_id or ret.location_id)
                        r = self.history.rowCount()
                        self.history.insertRow(r)
                        self._hist_ids.append(ret.id)
                        for c, v in enumerate([ret.vr_no, ret.vr_date, l.rtn_type,
                                               sku.sku_code if sku else l.particulars, l.size,
                                               l.pcs, l.weight, loc.name if loc else "",
                                               l.amount, l.remark]):
                            self.history.setItem(r, c, _item(v, right=c in (0, 5, 6, 8)))
                self.history.resizeColumnsToContents()
        if self._pending_for != self.job_id:
            self.grid.setRowCount(0)
            self._rows = []

    def _show_pending(self) -> None:
        if not self.job_id:
            _info(self, "Show Pending", "Enter the job number first.")
            return
        self.grid.setRowCount(0)
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            self._rows = [b for b in production.bag_ledger(s, job)
                          if b["bal"][0] > 0 or b["bal"][1] > 0]
            locs = [(l.id, l.name) for l in s.scalars(select(Location).order_by(Location.name))]
            # Where the stones came from; a bag filled by an opening entry has
            # no source, and then the main stock (Primary) is the sane default -
            # not whichever location sorts first.
            primary = next((lid for lid, name in locs if name.lower() == "primary"), None)
            client = s.get(Account, job.account_id) if job.account_id else None
            for b in self._rows:
                sku = s.get(StoneSku, b.line.stone_sku_id) if b.line.stone_sku_id else None
                price, unit = production.stone_price(s, b.line.stone_sku_id)
                bal_pcs, bal_wt = b["bal"]
                r = self.grid.rowCount()
                self.grid.insertRow(r)
                loc = QComboBox()
                for lid, name in locs:
                    loc.addItem(name, lid)
                want = b.line.source_location_id or primary
                if want:
                    loc.setCurrentIndex(max(loc.findData(want), 0))
                self.grid.setCellWidget(r, 0, loc)
                typ = QComboBox()
                typ.addItems(list(InventoryReturnLine.RTN_TYPES))
                self.grid.setCellWidget(r, 1, typ)
                self.grid.setItem(r, 2, _item(sku.sku_code if sku else b.line.particulars))
                self.grid.setItem(r, 3, _item(b.line.size))
                self.grid.setItem(r, 4, _item(bal_pcs, right=True))
                self.grid.setItem(r, 5, _item(bal_wt, right=True))
                pcs = QSpinBox()
                pcs.setRange(0, bal_pcs)
                wt = QDoubleSpinBox()
                wt.setDecimals(4)
                wt.setRange(0, float(bal_wt))
                avg = (bal_wt / bal_pcs) if bal_pcs else Decimal("0")
                amount = QTableWidgetItem("0.00")
                amount.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

                def follow(n, wt=wt, avg=avg, amount=amount, price=price, unit=unit, pcs=pcs):
                    wt.blockSignals(True)
                    wt.setValue(float((avg * n).quantize(Decimal("0.0001"))))
                    wt.blockSignals(False)
                    amount.setText(str(production.stone_amount(
                        price, unit, pcs.value(), Decimal(str(wt.value())))))

                def reprice(_v, wt=wt, amount=amount, price=price, unit=unit, pcs=pcs):
                    amount.setText(str(production.stone_amount(
                        price, unit, pcs.value(), Decimal(str(wt.value())))))
                pcs.valueChanged.connect(follow)
                wt.valueChanged.connect(reprice)
                self.grid.setCellWidget(r, 6, pcs)
                self.grid.setCellWidget(r, 7, wt)
                self.grid.setItem(r, 8, _item(unit))
                self.grid.setItem(r, 9, amount)
                self.grid.setItem(r, 10, _item(job.job_no, right=True))
                self.grid.setItem(r, 11, _item(client.name if client else "stock"))
            self._pending_for = self.job_id
        self.grid.resizeColumnsToContents()
        if not self._rows and self.sender() is self.btn_pending:
            _info(self, "Show Pending", "Nothing is lying in this job's bag.")

    def lines(self) -> list[dict]:
        out = []
        for r, b in enumerate(self._rows):
            pcs = self.grid.cellWidget(r, 6).value()
            wt = Decimal(str(self.grid.cellWidget(r, 7).value()))
            if pcs <= 0 and wt <= 0:
                continue
            out.append({"bag_line_id": b.line.id, "pcs": pcs, "weight": wt,
                        "rtn_type": self.grid.cellWidget(r, 1).currentText(),
                        "location_id": self.grid.cellWidget(r, 0).currentData()})
        return out

    def _save(self) -> None:
        if not self.job_id or not self._rows:
            _info(self, "Save", "Show Pending first, then enter what is coming back.")
            return
        lines = self.lines()
        if not confirm_save(self, "this return"):
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            try:
                ret = production.post_stone_return(
                    s, job, lines, vr_date=_pydate(self.date),
                    account_id=self.contact.currentData(),
                    user_id=getattr(self.user, "id", None), remark=self.remark.text().strip())
                s.commit()
                vr = ret.vr_no
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        self._pending_for = None
        self.remark.clear()
        self.refresh()
        self._show_pending()   # what is still in the bag, after this return
        _info(self, "Saved", f"Return voucher {vr} posted. The bag is down and the "
                             "location's stock is up. The list now shows what is still "
                             "in the bag.")

    def _picked_return(self, what: str) -> int | None:
        rows = self.history.selectionModel().selectedRows() if self.history.selectionModel() \
            else []
        r = rows[0].row() if rows else self.history.currentRow()
        if r < 0 or r >= len(getattr(self, "_hist_ids", [])):
            _info(self, what, "Pick the return voucher in 'Return vouchers on this job' first.")
            return None
        return self._hist_ids[r]

    def _edit_return(self) -> None:
        rid = self._picked_return("Edit")
        if rid is None:
            return
        dlg = StoneReturnEditDialog(rid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._pending_for = None
            self.refresh()
            self._show_pending()

    def _delete_return(self) -> None:
        rid = self._picked_return("Delete")
        if rid is None:
            return
        with SessionLocal() as s:
            vr = s.get(InventoryReturn, rid).vr_no
        if QMessageBox.question(self, "Delete", f"Delete return Vr {vr}? Its stones go back "
                                "into the job's bag and off the location.") \
                != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as s:
            try:
                production.delete_stone_return(s, s.get(InventoryReturn, rid),
                                               user_id=getattr(self.user, "id", None))
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot delete", str(exc))
                return
        self._pending_for = None
        self.refresh()
        self._show_pending()

    def _print(self) -> None:
        if not self.job_id:
            return
        with SessionLocal() as s:
            job = s.get(Job, self.job_id)
            title = f"Rtn To Inv – Stone — Job {job.job_no}"
        _print_table(self, title, self.history, f"stone_return_{self.job_id}")

    def _other_classes(self) -> None:
        from diagold.ui.specs import SPECS
        show_in_dialog(self, CrudWidget(SPECS["production_planning.inv_return"]),
                       "Return to Inventory – Metal / Mould / Finding", (1100, 640))

    def show_job(self, job_id: int) -> None:
        super().show_job(job_id)
        self._show_pending()


class StoneReturnEditDialog(QDialog):
    """Edit a saved Rtn To Inv - Stone: per line the pieces, weight, type and
    location; its date and remark. A line set to 0 is taken off."""

    def __init__(self, return_id: int, parent=None):
        super().__init__(parent)
        self.return_id = return_id
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        self.date = QDateEdit()
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.remark = QLineEdit()
        head.addWidget(QLabel("Date"))
        head.addWidget(self.date)
        head.addWidget(QLabel("Remark"))
        head.addWidget(self.remark, 1)
        lay.addLayout(head)
        self.grid = _table(["SSKU", "Size", "Type", "Location", "Pcs", "Weight"])
        lay.addWidget(self.grid, 1)
        self._ids: list[int] = []
        with SessionLocal() as s:
            ret = s.get(InventoryReturn, return_id)
            self.setWindowTitle(f"Edit return Vr {ret.vr_no}")
            self.date.setDate(_qdate(ret.vr_date))
            self.remark.setText(ret.remark or "")
            locs = [(l.id, l.name) for l in s.scalars(select(Location).order_by(Location.name))]
            for l in ret.lines:
                bag = s.get(JobBagLine, l.bag_line_id) if l.bag_line_id else None
                sku = s.get(StoneSku, bag.stone_sku_id) if bag and bag.stone_sku_id else None
                bal_pcs, bal_wt = production.bag_row(bag)["bal"] if bag else (0, Decimal(0))
                r = self.grid.rowCount()
                self.grid.insertRow(r)
                self._ids.append(l.id)
                self.grid.setItem(r, 0, _item(sku.sku_code if sku else l.particulars))
                self.grid.setItem(r, 1, _item(l.size))
                typ = QComboBox()
                typ.addItems(list(InventoryReturnLine.RTN_TYPES))
                typ.setCurrentText(l.rtn_type or "Returned")
                self.grid.setCellWidget(r, 2, typ)
                loc = QComboBox()
                for lid, name in locs:
                    loc.addItem(name, lid)
                loc.setCurrentIndex(max(loc.findData(l.location_id or ret.location_id), 0))
                self.grid.setCellWidget(r, 3, loc)
                pcs = QSpinBox()
                pcs.setRange(0, int(l.pcs or 0) + max(int(bal_pcs), 0))   # what it took + the bag
                pcs.setValue(int(l.pcs or 0))
                self.grid.setCellWidget(r, 4, pcs)
                wt = QDoubleSpinBox()
                wt.setDecimals(4)
                wt.setRange(0, float(Decimal(str(l.weight or 0)) + max(bal_wt, Decimal(0))))
                wt.setValue(float(l.weight or 0))
                self.grid.setCellWidget(r, 5, wt)
        self.grid.resizeColumnsToContents()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(820, 360)

    def _save(self) -> None:
        lines = {}
        for r, lid in enumerate(self._ids):
            lines[lid] = {"rtn_type": self.grid.cellWidget(r, 2).currentText(),
                          "location_id": self.grid.cellWidget(r, 3).currentData(),
                          "pcs": self.grid.cellWidget(r, 4).value(),
                          "weight": Decimal(str(self.grid.cellWidget(r, 5).value()))}
        with SessionLocal() as s:
            try:
                production.update_stone_return(
                    s, s.get(InventoryReturn, self.return_id), lines,
                    vr_date=_pydate(self.date), remark=self.remark.text().strip(),
                    user_id=getattr(getattr(self.parent(), "user", None), "id", None))
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        self.accept()


# --------------------------------------------------------------------------
# Opening stone balances (18 Sept C-03 / T-04)
# --------------------------------------------------------------------------
class OpeningStockWidget(QWidget):
    """Load the opening balance per location - by stone SKU (so the pieces can
    be issued) or by group only (pcs / ct / value, as the client will supply
    it). Each row is one 'opening' movement on the ledger."""

    def __init__(self, user=None, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(10)
        h1 = QLabel("Opening Stone Balances")
        h1.setObjectName("H1")
        outer.addWidget(h1)
        note = QLabel("The legacy Opening column was never filled, which is why its closings go "
                      "negative. Enter the balance each location held at the start of the "
                      "year - per stone SKU where known, otherwise per group. Value fills "
                      "itself from the Stone SKU's cost price (quantity x price per its unit); "
                      "type over it if the client's figure differs. For a group-only line, "
                      "type the value. Ledger reports pick it up at once.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        outer.addWidget(note)
        form = QGridLayout()
        form.setHorizontalSpacing(10)
        self.as_of = QDateEdit(_qdate(_financial_year()[0]))
        self.as_of.setCalendarPopup(True)
        self.as_of.setDisplayFormat("yyyy-MM-dd")
        self.location = QComboBox()
        self.sku = QComboBox()
        self.sku.addItem("— group only —", None)
        self.group = QComboBox()
        self.group.addItems(["DIAMOND", "POLKI", "COLOR STONE", "OTHER"])
        self.pcs = QSpinBox()
        self.pcs.setRange(0, 10_000_000)
        self.weight = QDoubleSpinBox()
        self.weight.setDecimals(3)
        self.weight.setRange(0, 100_000_000)
        self.value = QDoubleSpinBox()
        self.value.setDecimals(2)
        self.value.setRange(0, 10_000_000_000)
        self.value.setGroupSeparatorShown(True)
        with SessionLocal() as s:
            for l in s.scalars(select(Location).order_by(Location.name)):
                self.location.addItem(l.name, l.id)
            for k in s.scalars(select(StoneSku).where(StoneSku.is_active == True)
                               .order_by(StoneSku.sku_code)):
                self.sku.addItem(k.sku_code, k.id)
        for combo in (self.location, self.sku, self.group):
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
        # Two rows of four: one row of eight fields is wider than a laptop.
        for i, (label, w) in enumerate((("As of", self.as_of), ("Location", self.location),
                                        ("Stone SKU", self.sku), ("Group", self.group))):
            form.addWidget(QLabel(label), 0, i)
            form.addWidget(w, 1, i)
        for i, (label, w) in enumerate((("Pcs", self.pcs), ("Weight (ct)", self.weight),
                                        ("Value", self.value))):
            form.addWidget(QLabel(label), 2, i)
            form.addWidget(w, 3, i)
        b = QPushButton("Add opening")
        b.setObjectName("Primary")
        b.clicked.connect(self._add)
        form.addWidget(b, 3, 3)
        for c in range(4):
            form.setColumnStretch(c, 1)
        outer.addLayout(form)
        self.value_hint = QLabel("")
        self.value_hint.setObjectName("Muted")
        outer.addWidget(self.value_hint)
        self._value_typed = False
        self.sku.currentIndexChanged.connect(self._suggest_value)
        self.pcs.valueChanged.connect(self._suggest_value)
        self.weight.valueChanged.connect(self._suggest_value)
        self.value.editingFinished.connect(self._value_edited)
        self.table = _table(["As of", "Location", "Stone SKU / Group", "Size", "Pcs", "Weight",
                             "Value", "Remark"])
        outer.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        from diagold.db.models import StockMovement
        self.table.setRowCount(0)
        with SessionLocal() as s:
            locs = {l.id: l for l in s.scalars(select(Location))}
            for m in s.scalars(select(StockMovement).where(StockMovement.kind == "opening")
                               .order_by(StockMovement.mv_date.desc(), StockMovement.id.desc())
                               .limit(300)):
                sku = s.get(StoneSku, m.ref_id) if m.ref_id else None
                r = self.table.rowCount()
                self.table.insertRow(r)
                for c, v in enumerate([m.mv_date, locs[m.location_id].name if m.location_id in locs
                                       else "", sku.sku_code if sku else m.stone_group, m.size,
                                       m.pcs, m.weight, m.value, m.remark]):
                    self.table.setItem(r, c, _item(v, right=c in (4, 5, 6)))
        self.table.resizeColumnsToContents()

    def _value_edited(self) -> None:
        # Once the user types a value it is theirs; stop overwriting it.
        self._value_typed = self.value.value() > 0

    def _suggest_value(self, *_: Any) -> None:
        """Value = quantity x the Stone SKU's cost price, shown before saving."""
        sku_id = self.sku.currentData()
        if not sku_id:
            self.value_hint.setText("Group-only line: type the value the client gives "
                                    "(pcs / ct / value per group).")
            return
        with SessionLocal() as s:
            amount, how = production.suggested_stone_value(
                s, sku_id, self.pcs.value(), Decimal(str(self.weight.value())))
        self.value_hint.setText(f"Value = {how} → {amount:,.2f}. Type over it if the "
                                "client's figure differs.")
        if not self._value_typed:
            self.value.blockSignals(True)
            self.value.setValue(float(amount))
            self.value.blockSignals(False)

    def _add(self) -> None:
        if self.pcs.value() == 0 and self.weight.value() == 0:
            _info(self, "Opening", "Enter pieces or weight.")
            return
        if not confirm_save(self, "the opening balance"):
            return
        with SessionLocal() as s:
            try:
                production.post_opening_stock(
                    s, self.location.currentData(), self.sku.currentData(), self.pcs.value(),
                    Decimal(str(self.weight.value())), as_of=_pydate(self.as_of),
                    group=self.group.currentText(),
                    value=Decimal(str(self.value.value())) if self.value.value() else None,
                    remark="opening balance")
                s.commit()
            except ProductionError as exc:
                s.rollback()
                _warn(self, "Cannot save", str(exc))
                return
        self.pcs.setValue(0)
        self.weight.setValue(0)
        self.value.setValue(0)
        self._value_typed = False
        self.refresh()
