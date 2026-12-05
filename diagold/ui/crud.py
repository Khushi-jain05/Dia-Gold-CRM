"""A reusable master-data CRUD screen driven by a declarative field spec.

Every Master and SKU screen is just a :class:`CrudSpec` describing the model and
its editable fields; :class:`CrudWidget` turns that into a searchable list with
add / edit / delete and an auto-generated form dialog.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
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
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
# Number boxes are text boxes (23 Nov: spin boxes showed nothing on the client's
# Windows PC); same names, same API - see diagold/ui/numbox.py.
from diagold.ui.numbox import DoubleSpinBox as QDoubleSpinBox  # noqa: E402,F811
from diagold.ui.numbox import SpinBox as QSpinBox  # noqa: E402,F811
from sqlalchemy import String, Text, func, inspect, or_, select
from sqlalchemy.exc import IntegrityError

from diagold.db.session import SessionLocal
from diagold.services.production import ProductionError
from diagold.ui.confirm import confirm_save
from diagold.services.rights import (
    PermissionDenied,
    master_for_menu_key as rights_master_for,
    require,
)

# Tall enough for a styled combo / spin box sitting inside a table cell.
ROW_HEIGHT = 38
# Line grids (16 Nov): a compact cell font so a whole line fits the form.
GRID_CELL_PX, GRID_HEAD_PX = 12, 11
def grid_qss(px: int = GRID_CELL_PX) -> str:
    return f"""
QHeaderView::section {{ font-size: {min(px, GRID_HEAD_PX)}px; padding: 2px 3px; }}
QTableWidget::item {{ padding: 0px; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QDateEdit {{
    font-size: {px}px; padding: 1px 3px; margin: 1px;
    border-radius: 4px; min-height: 0px; }}
QCheckBox {{ font-size: {px}px; }}
"""


GRID_QSS = grid_qss()
# A cell's box needs its text plus this much (padding, border, margin).
GRID_BOX_EXTRA = 16


def singular(title: str) -> str:
    """"Currencies" -> "Currency", "Users" -> "User", "Stone Info" -> unchanged.

    Screen titles are plural; the messages ("Delete this ...?") need one
    record. Chopping a trailing "s" gave "currencie" and "processe", so the
    usual English endings are handled, on the last word only - a title like
    "Parts / Moulds" keeps its first half.
    """
    head, sep, word = title.rpartition(" ")
    if not word:
        return title
    low = word.lower()
    if low.endswith("ies") and len(word) > 3:
        word = word[:-3] + "y"
    elif low.endswith(("sses", "ches", "shes", "xes")):
        word = word[:-2]
    elif low.endswith("s") and not low.endswith("ss") and not (
            low.endswith(("us", "is")) and word[-2:].islower()):
        # "SKUs" is a plural; "status" is not.
        word = word[:-1]
    return head + sep + word

FieldType = str  # "str" | "text" | "int" | "float" | "bool" | "date"
                 # | "choice" | "fk" | "password" | "child"


@dataclass
class Field:
    name: str
    label: str
    type: FieldType = "str"
    required: bool = False
    choices: list[str] = field(default_factory=list)
    fk_model: Any = None
    fk_label: Callable[[Any], str] | None = None
    default: Any = None
    in_list: bool = True
    decimals: int = 2
    help_text: str = ""
    child: "ChildSpec | None" = None  # only for type="child"
    # Derived values: shown, never typed. The legacy screen distinguishes
    # computed money from entered money by colour; this keeps that.
    readonly: bool = False
    # Fires whenever this field's editor changes, as (dialog, new_value) -
    # new_value is the fk id for "fk" fields, else the raw text/choice. Lets a
    # spec keep a couple of related fields in sync (e.g. auto-filling Family
    # once an Item is picked) without any bespoke screen code.
    on_change: Callable[["FormDialog", Any], None] | None = None
    # Height of a "text" editor in lines (a print layout needs room).
    rows: int = 0
    # Lower bound for "int" / "float". Every number typed in this app is a
    # count, a weight, a rate, a price or a percentage, so nothing goes below
    # zero unless a spec says so - a minus sign on Pcs was reaching the save
    # and being read as "no pieces at all".
    minimum: float = 0


@dataclass
class Shortcut:
    """One keyboard shortcut, shown on the screen and actually bound.

    The client works this screen by reflex, so the shortcuts are listed where
    they can be seen rather than hidden in a menu.
    """

    keys: str                       # "Ctrl+S"
    label: str                      # "Stone Info"
    target: str | None = None       # field to jump to, if it exists yet
    action: str = ""                # "image_attach" | "image_remove" | "details"
    note: str = ""                  # shown when the panel it opens is not built


@dataclass
class ChildSpec:
    """A grid of rows belonging to the record being edited.

    Used for one-to-many detail tables such as a metal head's Mining Metal
    Ratio rows, and later a mould's modification log or a process's QC
    check points.
    """

    model: Any
    fk_attr: str                       # e.g. "metal_id"
    fields: list[Field]
    order_by: str | None = None
    summary: Callable[[list[dict]], str] | None = None
    row_template: dict[str, Any] = field(default_factory=dict)
    # Cells a new row takes from the row above (5 Dec video: the karigar's
    # Location typed once, not on every stone line).
    carry: tuple[str, ...] = ()
    default_rows: list[dict] = field(default_factory=list)
    # An append-only log: rows already saved are shown read-only and are
    # never rewritten, only added to.
    append_only: bool = False
    height: int = 150
    # Rows other records point at (a stone's size rows): saved in place by
    # id - changed rows updated, new ones added, removed ones deleted only if
    # ``row_delete_guard(row, session)`` returns None (else that sentence is
    # the refusal). Never the wholesale replace.
    keep_ids: bool = False
    row_delete_guard: Callable[[Any, Any], str | None] | None = None


@dataclass
class CrudSpec:
    key: str
    title: str
    model: Any
    fields: list[Field]
    order_by: str | None = None
    search_hint: str = "Search…"
    # Cross-field check run before save. Returns an error message, or None.
    validate: Callable[[dict, dict[str, list[dict]]], str | None] | None = None
    # Some records are never deleted, only deactivated, so that historic
    # references keep resolving (users, for example).
    deletable: bool = True
    # Recomputes derived fields from the typed values and the child rows,
    # just before the write. Mutates `values` in place.
    before_save: Callable[[dict, dict[str, list[dict]], Any], None] | None = None
    # Keyboard shortcuts to bind and display on the form.
    shortcuts: list[Shortcut] = field(default_factory=list)
    # Read-only summary panels shown beneath the list, as (title, field names).
    # The legacy screens put the selected record's details right below the
    # list rather than making you open the form to read them.
    detail_panels: list[tuple[str, list[str]]] = field(default_factory=list)
    # "Make A Copy" - clone the selected record and open it for editing.
    copyable: bool = False
    # One record's name for messages, when chopping the title's plural would
    # read oddly ("Families / Categories").
    singular_title: str = ""
    # Runs before a delete: return a sentence to refuse it, or None to allow.
    delete_guard: Callable[[Any, Any], str | None] | None = None
    # Runs after the record and its child rows are written, before commit -
    # for effects that need the saved row: allotting jobs to an order's lines,
    # posting a voucher's stock movements. Raise ValueError to refuse the save
    # with a message; the whole write is rolled back.
    after_save: Callable[[Any, dict[str, list[dict]], Any], None] | None = None
    # Vouchers are posted once and never edited. Edit becomes View.
    editable: bool = True
    # Runs inside the delete transaction, before the row itself goes: remove
    # what the record allotted (an order's jobs), or raise ValueError /
    # ProductionError with the reason it must stay. The message is shown
    # as-is and nothing is deleted.
    before_delete: Callable[[Any, Any], None] | None = None
    # Extra actions on the list toolbar, as (label, callback(widget, selected)).
    extra_buttons: list[tuple[str, Callable[["CrudWidget", Any], None]]] = field(
        default_factory=list)
    # A wide detail grid (an order's 15-column lines) needs a wider form.
    form_width: int = 0
    # Open the form over the whole screen (5 Nov T-05: the order's lines were
    # squeezed in a dialog).
    form_maximized: bool = False
    # The legacy "List of ..." panel beside the form (17 Nov T-04) - on every
    # New / Edit form, as on the Inventory vouchers (18 Nov).
    side_list: bool = True
    # A box over the line grid: type a code, Enter adds the line(s) it names
    # (Quotation's Barcode / SKU box, 19 Nov) - (placeholder, fn(dialog, text)
    # -> rows, raising ValueError / ProductionError with the reason).
    quick_add: tuple[str, Callable[..., list[dict]]] | None = None
    # Buttons over the line grid, as (label, fn(dialog, line editor)) - Stone
    # Sale Return's Sold Stones (23 Nov).
    form_buttons: list[tuple[str, Callable[..., None]]] = field(default_factory=list)
    # Lay the fields out in this many side-by-side columns (5 Nov T-11: the
    # Product SKU form took several scrolls in one long column). Sections
    # start a new group box: {"field name that starts it": "Title"}.
    form_columns: int = 1
    form_sections: dict[str, str] = field(default_factory=dict)
    # A date column to filter the list by From/To - the legacy "Edit List"
    # lookup staff rely on for orders and vouchers (UX5). Defaults to the
    # current financial year.
    date_field: str = ""
    # Several screens over one table (Metal Purchase / Issue / Receipt are all
    # Inventory vouchers): the list shows only rows with these values, and a
    # save writes them.
    fixed: dict[str, Any] = field(default_factory=dict)
    # A soft rule: return a sentence and the user is asked whether to save
    # anyway (a location going below zero, 28 Sept Q6), or None.
    warn: Callable[[dict, dict[str, list[dict]], Any], str | None] | None = None
    # Runs on the list after a form is saved and closed, as (widget, saved id)
    # - for a follow-up question ("Print Order Sheet?").
    after_accept: Callable[["CrudWidget", int], None] | None = None


class ImageSlot(QWidget):
    """One image on a record: a thumbnail, an Attach and a Clear.

    Holds a path, not the bytes - images live on disk with only a reference on
    the record. An empty slot renders as a placeholder, never as a broken
    image, because most records will carry only the finished photograph for a
    long time.
    """

    FORMATS = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)"
    THUMB = 104

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self._path = ""
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self.thumb = QLabel()
        self.thumb.setObjectName("ImageSlot")
        self.thumb.setFixedSize(self.THUMB, self.THUMB)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.thumb.mousePressEvent = lambda _e: self.show_full_size()
        outer.addWidget(self.thumb)

        caption = QLabel(label)
        caption.setObjectName("Muted")
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(caption)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.btn_attach = QPushButton("Attach")
        self.btn_clear = QPushButton("Clear")
        for b in (self.btn_attach, self.btn_clear):
            b.setFixedHeight(24)
            bar.addWidget(b)
        self.btn_attach.clicked.connect(self.attach)
        self.btn_clear.clicked.connect(self.clear)
        outer.addLayout(bar)

        self._render()

    # -- value -----------------------------------------------------------
    def path(self) -> str:
        return self._path

    def set_path(self, value: str | None) -> None:
        self._path = (value or "").strip()
        self._render()

    def _render(self) -> None:
        if self._path:
            pix = QPixmap(self._path)
            if not pix.isNull():
                self.thumb.setPixmap(pix.scaled(
                    self.THUMB, self.THUMB,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
                self.thumb.setToolTip(self._path)
                self.btn_clear.setEnabled(True)
                return
            # A path that no longer resolves is reported, never shown broken.
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("file\nmissing")
            self.thumb.setToolTip(f"Not found:\n{self._path}")
            self.btn_clear.setEnabled(True)
            return
        self.thumb.setPixmap(QPixmap())
        self.thumb.setText("—")
        self.thumb.setToolTip("No image. Ctrl+I to attach.")
        self.btn_clear.setEnabled(False)

    # -- actions ----------------------------------------------------------
    def attach(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose an image", "", self.FORMATS)
        if path:
            self.set_path(path)

    def clear(self) -> None:
        self.set_path("")

    def show_full_size(self) -> None:
        if not self._path:
            return
        pix = QPixmap(self._path)
        if pix.isNull():
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(self._path)
        lay = QVBoxLayout(dlg)
        label = QLabel()
        label.setPixmap(pix.scaled(900, 700, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(label)
        dlg.exec()


def _wide_popup(w: QComboBox) -> None:
    """The open list as wide as its longest entry, nothing cut to "M.TOUR...N
    CABS" in a narrow grid cell (16 Nov)."""
    view = w.view()
    view.setTextElideMode(Qt.TextElideMode.ElideNone)
    fm = w.fontMetrics()
    longest = max((fm.horizontalAdvance(w.itemText(i)) for i in range(w.count())), default=0)
    view.setMinimumWidth(longest + 48)
    c = w.completer()      # the typed-search list too
    pop = c.popup() if c is not None else None
    if pop is not None:
        pop.setTextElideMode(Qt.TextElideMode.ElideNone)
        pop.setMinimumWidth(longest + 48)


def _type_to_pick(w: QComboBox) -> None:
    """A typed box (16 Nov: every input manual, no lists or suggestions).
    What was typed must name an entry exactly - checked when the box is left
    and on Save (diagold.ui.manual_input); nothing is guessed from part of a
    name any more (was: "camm" + Enter took CAMMING)."""
    from diagold.ui.manual_input import make_manual
    make_manual(w)


class NumberCell(QLineEdit):
    """A number in a line grid, as a plain text box (19 Nov): the spin boxes
    there showed nothing on the client's Windows PC - Metal Purchase Weight,
    Price, Amount typed but not seen - while plain text boxes always show.
    Speaks the spin box's value() / setValue() / valueChanged, so the grid's
    code and the screens' on_change hooks are unchanged; the whole value is
    selected on entering it, and the wheel never touches it."""

    valueChanged = Signal(float)

    def __init__(self, decimals: int = 0, minimum: float = 0.0,
                 maximum: float = 1_000_000_000, parent=None):
        super().__init__(parent)
        self._decimals, self._min, self._max = decimals, minimum, maximum
        self._value = 0.0
        self._entering = False
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.textEdited.connect(self._typed)
        self.editingFinished.connect(self._tidy)
        self._show()

    # the spin box's API, as far as the grids use it
    def value(self):
        return int(round(self._value)) if self._decimals == 0 else self._value

    def setValue(self, value) -> None:
        try:
            v = float(value or 0)
        except (TypeError, ValueError):
            v = 0.0
        v = min(max(v, self._min), self._max)
        changed = v != self._value
        self._value = v
        self._show()
        if changed:
            self.valueChanged.emit(v)

    def decimals(self) -> int:
        return self._decimals

    def setDecimals(self, n: int) -> None:
        self._decimals = n
        self._show()

    def setRange(self, lo, hi) -> None:
        self._min, self._max = float(lo), float(hi)

    def minimum(self) -> float:
        return self._min

    def maximum(self) -> float:
        return self._max

    def setButtonSymbols(self, _symbols) -> None:      # nothing to hide
        pass

    def _show(self) -> None:
        self.setText(f"{self._value:.{self._decimals}f}")

    def _typed(self, text: str) -> None:
        t = text.replace(",", "").strip()
        try:
            v = float(t) if t not in ("", "-", ".", "-.") else 0.0
        except ValueError:
            return
        if self._decimals == 0:
            v = float(int(v))
        v = min(max(v, self._min), self._max)
        if v != self._value:
            self._value = v
            self.valueChanged.emit(v)

    def _tidy(self) -> None:
        self._show()

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().focusInEvent(event)
        self._entering = event.reason() == Qt.FocusReason.MouseFocusReason
        QTimer.singleShot(0, self.selectAll)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().mouseReleaseEvent(event)
        if self._entering:                 # a click into it: the whole value, to type over
            self._entering = False
            QTimer.singleShot(0, self.selectAll)


class ChildTableEditor(QWidget):
    """An editable grid of child rows, with Add / Remove and a live summary.

    Values round-trip as a list of plain dicts so the owning dialog can validate
    them before anything touches the database.
    """

    def __init__(self, spec: "ChildSpec", parent=None):
        super().__init__(parent)
        self.spec = spec
        self._locked = 0
        self._fk_cache: dict[str, list[tuple[Any, str]]] = {}
        self._row_ids: list[Any] = []     # keep_ids: the saved row behind each grid row

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self.table = QTableWidget(0, len(spec.fields))
        self.table.setHorizontalHeaderLabels([f.label for f in spec.fields])
        self.table.verticalHeader().setVisible(False)
        # Each column as wide as what it holds (6 Nov: on Stone Issue on
        # Job-Card the Job / Location / SSKU pickers were cut to "288", "PRI",
        # "POL" when every column got an equal share). The grid scrolls
        # sideways when the columns are wider than the form.
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(False)
        # 16 Nov: every column on screen without scrolling sideways - a
        # smaller font in the cells, no spin arrows, and the columns share
        # the grid's width (each keeps at least what its kind needs; only a
        # form too narrow even for those scrolls).
        self.table.setStyleSheet(GRID_QSS)
        widths = {"fk": 210, "choice": 90, "int": 72, "float": 96, "date": 120,
                  "bool": 60, "text": 160, "stone_sku": 170, "stone_size": 110}
        least = {"fk": 104, "choice": 62, "int": 44, "float": 62, "date": 92,
                 "bool": 34, "text": 70, "stone_sku": 118, "stone_size": 56}
        from PySide6.QtGui import QFont, QFontMetrics
        hf = QFont(self.table.font())
        hf.setPixelSize(GRID_HEAD_PX)
        hfm = QFontMetrics(hf)
        cf = QFont(self.table.font())
        cf.setPixelSize(GRID_CELL_PX)
        cfm = QFontMetrics(cf)
        self._base_w: list[int] = []
        self._min_w: list[int] = []
        for c, f in enumerate(spec.fields):
            label_w = hfm.horizontalAdvance(f.label) + 14
            need = least.get(f.type, 70)
            if f.type == "choice" and f.choices:
                # "Actual" was cut to ":tual": a pick-list is as wide as its
                # longest choice plus the arrow.
                need = max(need, max(cfm.horizontalAdvance(str(x)) for x in f.choices) + 56)
            self._base_w.append(max(widths.get(f.type, 130), label_w, need))
            self._min_w.append(max(need, label_w))
            self.table.setColumnWidth(c, self._base_w[-1])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(spec.height)
        # A styled QComboBox/QDoubleSpinBox is ~32px tall; the default row is
        # shorter than that, which clipped the cell contents.
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        outer.addWidget(self.table)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.summary = QLabel("")
        self.summary.setStyleSheet("color: gray;")
        bar.addWidget(self.summary, 1)
        self.btn_add = QPushButton("Add row")
        self.btn_remove = QPushButton("Remove row")
        self.btn_add.clicked.connect(lambda: self.add_row(self._new_row_values()))
        self.btn_remove.clicked.connect(self._remove_row)
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_remove)
        outer.addLayout(bar)

    # -- rows ------------------------------------------------------------
    def _new_row_values(self) -> dict:
        """A new row: the template, and the carried cells of the last row."""
        values = dict(self.spec.row_template)
        last = self.table.rowCount() - 1
        for name in self.spec.carry:
            v = self.cell_value(last, name) if last >= 0 else None
            if v not in (None, ""):
                values[name] = v
        return values

    def add_row(self, values: dict | None = None) -> None:
        values = values or {}
        r = self.table.rowCount()
        self.table.insertRow(r)
        self._row_ids.insert(r, values.get("id"))
        self.table.setRowHeight(r, ROW_HEIGHT)
        for c, f in enumerate(self.spec.fields):
            value = values.get(f.name)
            if value in (None, "") and f.default is not None:
                # A new row starts on the field's default, exactly as the form
                # above does - a line that says "Pcs 0" is nobody's intention.
                value = f.default() if callable(f.default) else f.default
            widget = self._cell(f, value)
            if f.on_change is not None and f.type != "stone_sku":
                self._wire_cell_change(f, widget, r)
            self.table.setCellWidget(r, c, widget)
        self._link_stone_cells(r, values)
        self._refresh_summary()

    # -- columns share the grid's width (16 Nov) --------------------------
    def _content_w(self, c: int) -> int:
        """The widest value in column ``c`` as typed / shown (16 Nov: '120'
        read '12(', 'PRIMARY - Primary' read 'MARY - Primary')."""
        from PySide6.QtGui import QFont, QFontMetrics
        f = QFont(self.table.font())
        f.setPixelSize(getattr(self, "_cell_px", GRID_CELL_PX))
        fm = QFontMetrics(f)
        widest = 0
        for r in range(self.table.rowCount()):
            w = self.table.cellWidget(r, c)
            if isinstance(w, QComboBox):
                text = w.currentText()
            elif isinstance(w, (QLineEdit, QSpinBox, QDoubleSpinBox, QDateEdit)):
                text = w.text()
            else:
                continue
            widest = max(widest, fm.horizontalAdvance(text))
        return widest + GRID_BOX_EXTRA if widest else 0

    def _fit_columns(self) -> None:
        avail = self.table.viewport().width()
        if avail <= 0 or not self._base_w:
            return
        # Smaller text before any sideways scroll: 12 -> 11 -> 10 px (16 Nov).
        for px in (GRID_CELL_PX, 11, 10):
            if getattr(self, "_cell_px", GRID_CELL_PX) != px:
                self._cell_px = px
                self.table.setStyleSheet(grid_qss(px))
            content = [self._content_w(c) for c in range(len(self._base_w))]
            least = [max(m, cw) for m, cw in zip(self._min_w, content)]
            if sum(least) <= avail:
                break
        base = [max(b, m) for b, m in zip(self._base_w, least)]
        tb, tm = sum(base), sum(least)
        if tb <= avail:          # room to spare: everyone grows alike
            k = avail / tb
            ws = [int(w * k) for w in base]
        elif tm < avail:         # squeeze each toward its least width
            k = (avail - tm) / (tb - tm)
            ws = [int(m + (w - m) * k) for w, m in zip(base, least)]
        else:                    # a very narrow form: least widths, scroll
            ws = list(least)
        if sum(ws) <= avail:
            ws[-1] += avail - sum(ws)
        for c, w in enumerate(ws):
            self.table.setColumnWidth(c, w)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        self._fit_columns()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_columns)

    # -- stone name + size pickers (6 Nov) --------------------------------
    # SSKU lists each stone once (POLKI, EMERALD PEAR ...) and Size lists that
    # stone's sizes; the pair is the Stone SKU the line stores.
    def _stone_index(self) -> dict[str, list[tuple[str, int]]]:
        if "__stones__" not in self._fk_cache:
            from diagold.db.models import StoneMaster
            from diagold.services.stone_master import group_stone_skus, size_label
            idx: dict[str, list[tuple[str, int]]] = {}
            real: dict[int, str] = {}
            with SessionLocal() as session:
                if group_stone_skus(session):   # a size made elsewhere since start-up
                    session.commit()
                for m in session.scalars(select(StoneMaster).where(
                        StoneMaster.is_active == True).order_by(StoneMaster.name)):
                    for k in m.sizes:
                        if not k.is_active:
                            continue
                        idx.setdefault(m.name, []).append((size_label(k), k.id))
                        real[k.id] = (k.size or "").strip()
            self._fk_cache["__stones__"] = idx
            self._fk_cache["__stone_size__"] = real
        return self._fk_cache["__stones__"]

    def _stone_cols(self) -> tuple[int, int] | None:
        sc = next((c for c, f in enumerate(self.spec.fields) if f.type == "stone_sku"), None)
        zc = next((c for c, f in enumerate(self.spec.fields) if f.type == "stone_size"), None)
        return (sc, zc) if sc is not None and zc is not None else None

    def _sku_name_size(self, sku_id: Any) -> tuple[str, str]:
        for name, items in self._stone_index().items():
            for size, kid in items:
                if kid == sku_id:
                    return name, size
        return "", ""

    def _resolve_stone(self, row: int) -> Any:
        cols = self._stone_cols()
        if cols is None:
            return None
        name = self.table.cellWidget(row, cols[0]).currentText().strip()
        size = self.table.cellWidget(row, cols[1]).currentText().strip()
        items = self._stone_index().get(name, [])
        hit = [kid for sz, kid in items if sz.lower() == size.lower()]
        if hit:
            return hit[0]
        return items[0][1] if len(items) == 1 and not size else None

    def _link_stone_cells(self, r: int, values: dict) -> None:
        cols = self._stone_cols()
        if cols is None:
            return
        sc, zc = cols
        name_w, size_w = self.table.cellWidget(r, sc), self.table.cellWidget(r, zc)
        f_sku = self.spec.fields[sc]
        name, size = self._sku_name_size(values.get(f_sku.name))
        size = (values.get(self.spec.fields[zc].name) or size or "").strip()

        def fill_sizes(_t: str = "", fire: bool = True) -> None:
            keep = size_w.currentText()
            size_w.blockSignals(True)
            size_w.clear()
            size_w.addItems([sz for sz, _k in self._stone_index().get(name_w.currentText(), [])])
            size_w.setCurrentText(keep if size_w.findText(keep) >= 0 else
                                  (size_w.itemText(0) if size_w.count() == 1 else ""))
            size_w.blockSignals(False)
            if fire:
                changed()

        def changed(_t: str = "") -> None:
            if f_sku.on_change is not None:
                f_sku.on_change(self, r, self._resolve_stone(r))
            self._refresh_summary()
        name_w.blockSignals(True)
        name_w.setCurrentIndex(max(name_w.findText(name), 0))
        name_w.blockSignals(False)
        fill_sizes(fire=False)     # loading a saved line changes nothing on it
        size_w.blockSignals(True)
        size_w.setCurrentText(size)
        size_w.blockSignals(False)
        # A chosen stone, not every keystroke of the typed search.
        name_w.currentIndexChanged.connect(lambda _i: fill_sizes())
        size_w.currentTextChanged.connect(changed)

    def _wire_cell_change(self, f: Field, widget: QWidget, row: int) -> None:
        """Let a grid cell react to its own change, e.g. to fill sibling cells."""
        callback = f.on_change
        if f.type == "fk":
            widget.currentIndexChanged.connect(
                lambda _=None, w=widget, r=row: callback(self, r, w.currentData())
            )
        elif f.type == "choice":
            widget.currentTextChanged.connect(lambda t, r=row: callback(self, r, t))
        elif f.type in ("float", "int"):
            widget.valueChanged.connect(lambda v, r=row: callback(self, r, v))
        else:
            widget.textChanged.connect(lambda t, r=row: callback(self, r, t))

    def cell_value(self, row: int, name: str) -> Any:
        """Read one cell of a row by field name."""
        for c, f in enumerate(self.spec.fields):
            if f.name == name:
                return self._cell_value(row, c, f)
        return None

    def set_cell_value(self, row: int, name: str, value: Any) -> None:
        """Write one cell of a row by field name."""
        for c, f in enumerate(self.spec.fields):
            if f.name != name:
                continue
            w = self.table.cellWidget(row, c)
            if w is None:
                return
            if f.type in ("float", "int"):
                w.setValue(float(value or 0))
            elif f.type == "choice":
                w.setCurrentText("" if value is None else str(value))
            elif f.type == "fk":
                idx = w.findData(value)
                if idx >= 0:
                    w.setCurrentIndex(idx)
            elif f.type == "stone_sku":
                name, size = self._sku_name_size(value)
                w.setCurrentIndex(max(w.findText(name), 0))
                cols = self._stone_cols()
                if cols and size:
                    self.table.cellWidget(row, cols[1]).setCurrentText(size)
            elif f.type == "stone_size":
                # The picked size is the choice; a blank (a stone whose master
                # has no size) must not wipe it.
                if value not in (None, ""):
                    w.setCurrentText(str(value))
            else:
                w.setText("" if value is None else str(value))
            return

    def _cell(self, f: Field, value: Any) -> QWidget:
        if f.type in ("float", "int"):
            w = NumberCell(f.decimals if f.type == "float" else 0, f.minimum)
            w.setValue(value if value not in (None, "") else 0)
            w.valueChanged.connect(self._refresh_summary)
            return w
        if f.type == "choice":
            w = QComboBox()
            w.setEditable(True)  # users add their own values (R2)
            w.addItems(f.choices)
            w.setCurrentText("" if value is None else str(value))
            w.currentTextChanged.connect(self._refresh_summary)
            return w
        if f.type == "date":
            w = QDateEdit()
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd")
            w.setDate(value if isinstance(value, date) else date.today())
            return w
        if f.type == "stone_sku":
            w = QComboBox()
            w.addItem("")
            w.addItems(sorted(self._stone_index(), key=str.lower))
            _type_to_pick(w)
            _wide_popup(w)
            return w
        if f.type == "stone_size":
            w = QComboBox()
            w.setEditable(True)
            return w
        if f.type == "fk":
            w = QComboBox()
            w.addItem("— none —", None)
            for obj_id, text in self._fk_options(f):
                w.addItem(text, obj_id)
            idx = w.findData(value)
            w.setCurrentIndex(idx if idx >= 0 else 0)
            _type_to_pick(w)
            _wide_popup(w)
            return w
        w = QLineEdit("" if value is None else str(value))
        w.setCursorPosition(0)
        w.editingFinished.connect(lambda: w.setCursorPosition(0))
        w.textChanged.connect(self._refresh_summary)
        return w

    def _fk_options(self, f: Field) -> list[tuple[Any, str]]:
        """Look up a child grid's FK choices once, then cache for this editor."""
        if f.name not in self._fk_cache:
            with SessionLocal() as session:
                rows = session.scalars(select(f.fk_model)).all()
                label = f.fk_label or (lambda o: str(o))
                self._fk_cache[f.name] = sorted(
                    ((r.id, label(r)) for r in rows), key=lambda t: t[1].lower()
                )
        return self._fk_cache[f.name]

    def _cell_value(self, row: int, col: int, f: Field) -> Any:
        w = self.table.cellWidget(row, col)
        if f.type == "float":
            return Decimal(str(w.value()))
        if f.type == "int":
            return w.value()
        if f.type == "choice":
            return w.currentText().strip()
        if f.type == "date":
            qd = w.date()
            return date(qd.year(), qd.month(), qd.day())
        if f.type == "fk":
            return w.currentData()
        if f.type == "stone_sku":
            return self._resolve_stone(row)
        if f.type == "stone_size":
            # The master's own size is what is stored (a list label like "U"
            # for POLKI U is only for picking - stock is kept by real size).
            sku_id = self._resolve_stone(row)
            if sku_id is not None:
                return self._fk_cache.get("__stone_size__", {}).get(sku_id, "")
            return w.currentText().strip()
        return w.text().strip()

    def _remove_row(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        r = rows[0].row() if rows else self.table.rowCount() - 1
        if self.spec.append_only and r < self._locked:
            return  # saved history is never removed
        if r >= 0:
            self.table.removeRow(r)
            if r < len(self._row_ids):
                self._row_ids.pop(r)
            self._refresh_summary()

    def set_rows(self, rows: list[dict]) -> None:
        self.table.setRowCount(0)
        self._row_ids = []
        for row in rows:
            self.add_row(row)
        if self.spec.append_only:
            # Everything loaded from the database is history - lock it.
            self._locked = self.table.rowCount()
            for r in range(self._locked):
                for c in range(self.table.columnCount()):
                    w = self.table.cellWidget(r, c)
                    if w is not None:
                        w.setEnabled(False)
        self._refresh_summary()

    def saved_row_count(self) -> int:
        """How many rows came from the database (append-only grids)."""
        return getattr(self, "_locked", 0)

    def rows(self) -> list[dict]:
        out: list[dict] = []
        for r in range(self.table.rowCount()):
            row = {f.name: self._cell_value(r, c, f) for c, f in enumerate(self.spec.fields)}
            if self.spec.keep_ids:
                row["id"] = self._row_ids[r] if r < len(self._row_ids) else None
            out.append(row)
        return out

    def _refresh_summary(self, *_) -> None:
        # A value changed: the columns follow what they now hold (16 Nov).
        if not hasattr(self, "_refit"):
            self._refit = QTimer(self)
            self._refit.setSingleShot(True)
            self._refit.setInterval(150)
            self._refit.timeout.connect(self._fit_columns)
        self._refit.start()
        if self.spec.summary is None:
            return
        try:
            self.summary.setText(self.spec.summary(self.rows()))
        except Exception:  # noqa: BLE001 - a half-typed row must not raise
            self.summary.setText("")


def friendly_db_error(exc: Exception, spec: "CrudSpec", values: dict | None = None) -> str:
    """Turn a database constraint failure into a sentence a person can act on.

    SQLite reports these as e.g. "UNIQUE constraint failed: product_skus.sku_code"
    followed by the whole INSERT statement - useless to whoever typed the value.
    """
    raw = str(getattr(exc, "orig", exc))
    labels = {f.name: f.label for f in spec.fields}
    values = values or {}

    one = (spec.singular_title or singular(spec.title)).lower()

    def label_for(column: str) -> str:
        return labels.get(column, column.replace("_", " ").title())

    if "UNIQUE constraint failed" in raw:
        col = raw.split("UNIQUE constraint failed:")[1].split("\n")[0].strip()
        col = col.split(".")[-1].split(",")[0].strip()
        val = values.get(col)
        shown = f" '{val}'" if val not in (None, "") else ""
        return (f"{label_for(col)}{shown} is already in use.\n\n"
                f"Each {one} needs its own {label_for(col).lower()} - "
                f"choose a different one, or edit the existing record instead.")
    if "NOT NULL constraint failed" in raw:
        col = raw.split("NOT NULL constraint failed:")[1].split("\n")[0].strip()
        col = col.split(".")[-1].strip()
        return f"{label_for(col)} is required."
    if "FOREIGN KEY constraint failed" in raw:
        return ("One of the linked records no longer exists.\n\n"
                "Re-select the item from the list and try again.")
    if "CHECK constraint failed" in raw:
        return "One of the values is outside what this field allows."
    # Anything else: first line only, without the SQL that follows.
    return raw.split("[SQL:")[0].strip()


class FormDialog(QDialog):
    def __init__(self, spec: CrudSpec, instance: Any | None, session, parent=None,
                 rights: Any = None, readonly: bool = False,
                 initial: dict[str, Any] | None = None):
        super().__init__(parent)
        self.spec = spec
        self.instance = instance
        self.session = session
        self.rights = rights
        self.readonly = readonly
        self.master = rights_master_for(spec.key) if rights is not None else None
        self.editors: dict[str, QWidget] = {}
        self.child_editors: dict[str, ChildTableEditor] = {}
        self._fk_cache: dict[str, list[tuple[Any, str]]] = {}
        self.saved_id: int | None = None

        self.setWindowTitle(
            f"{'View' if readonly else 'Edit' if instance else 'New'} "
            f"{spec.singular_title or singular(spec.title)}"
        )
        self.setMinimumWidth(460)

        # On Windows with the OS dark theme on, a plain QWidget's stylesheet
        # background can fail to actually paint, letting the dark OS palette
        # show through and swallowing dark form-label text. Forcing this
        # attribute keeps the dialog the same light card colour regardless of
        # the user's Windows theme.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # A long master (Metal has 18 fields plus two child grids) can easily
        # exceed the screen, so the body scrolls and the buttons stay put.
        body = QWidget()
        body.setObjectName("FormBody")
        body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 16, 18, 8)
        body_layout.setSpacing(10)

        def new_form() -> QFormLayout:
            fl = QFormLayout()
            fl.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            fl.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            fl.setHorizontalSpacing(14)
            fl.setVerticalSpacing(8 if spec.form_columns == 1 else 5)
            return fl

        plain = [f for f in spec.fields if f.type not in ("child", "image")]
        cols = max(1, spec.form_columns)
        if cols == 1 and not spec.form_sections:
            form = new_form()
            body_layout.addLayout(form)
            forms = {f.name: form for f in plain}
        else:
            # Sections in boxes, the boxes flowing down `cols` columns.
            sections: list[tuple[str, list]] = []
            for f in plain:
                if not sections or f.name in spec.form_sections:
                    sections.append((spec.form_sections.get(f.name, ""), []))
                sections[-1][1].append(f)
            row = QHBoxLayout()
            row.setSpacing(12)
            columns = []
            for _c in range(cols):
                v = QVBoxLayout()
                v.setSpacing(8)
                row.addLayout(v, 1)
                columns.append(v)
            heights = [0] * cols
            forms = {}
            for title, fields_ in sections:
                c = heights.index(min(heights))
                box = QGroupBox(title.replace("&", "&&")) if title else QWidget()
                fl = new_form()
                box.setLayout(fl)
                columns[c].addWidget(box)
                heights[c] += max(1, len(fields_)) + 1
                for f in fields_:
                    forms[f.name] = fl
            for v in columns:
                v.addStretch(1)
            body_layout.addLayout(row)

        for f in plain:
            form = forms[f.name]
            editor = self._build_editor(f)
            if f.readonly:
                editor.setEnabled(False)
                editor.setToolTip("Calculated — not entered by hand.")
            if f.on_change is not None:
                self._wire_on_change(f, editor)
            self.editors[f.name] = editor
            label = f.label + (" *" if f.required else "")
            form.addRow(label, editor)
            if f.help_text:
                hint = QLabel(f.help_text)
                hint.setStyleSheet("color: gray; font-size: 11px;")
                hint.setWordWrap(True)  # long guidance must not clip
                form.addRow("", hint)

        # Images sit together in a row of slots, above the child grids.
        self.image_slots: dict[str, ImageSlot] = {}
        image_fields = [f for f in spec.fields if f.type == "image"]
        if image_fields:
            box = QGroupBox("Images")
            grid = QGridLayout(box)
            grid.setSpacing(10)
            for col, f in enumerate(image_fields):
                slot = ImageSlot(f.label)
                self.image_slots[f.name] = slot
                grid.addWidget(slot, 0, col)
            grid.setColumnStretch(len(image_fields), 1)
            body_layout.addWidget(box)
            self.setMinimumWidth(760)

        for f in spec.fields:
            if f.type != "child" or f.child is None:
                continue
            editor = ChildTableEditor(f.child)
            self.child_editors[f.name] = editor
            box = QGroupBox(f.label)
            box_layout = QVBoxLayout(box)
            if spec.quick_add is not None and not getattr(self, "quick_box", None):
                self.quick_box = QLineEdit()
                self.quick_box.setPlaceholderText(spec.quick_add[0])
                self.quick_box.returnPressed.connect(
                    lambda ed=editor: self._quick_add(ed))
                box_layout.addWidget(self.quick_box)
            if spec.form_buttons and not getattr(self, "_form_bar", None):
                self._form_bar = QHBoxLayout()
                for label, fn in spec.form_buttons:
                    b = QPushButton(label)
                    b.clicked.connect(lambda _c=False, fn=fn, ed=editor: fn(self, ed))
                    self._form_bar.addWidget(b)
                self._form_bar.addStretch(1)
                box_layout.addLayout(self._form_bar)
            if f.help_text:
                hint = QLabel(f.help_text)
                hint.setStyleSheet("color: gray; font-size: 11px;")
                hint.setWordWrap(True)
                box_layout.addWidget(hint)
            box_layout.addWidget(editor)
            body_layout.addWidget(box)
            self.setMinimumWidth(660)

        if spec.shortcuts:
            self._build_shortcut_panel(body_layout)

        body_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("FormScroll")
        scroll.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if spec.side_list:
            from diagold.ui.side_list import SideList
            row = QHBoxLayout()
            row.setSpacing(0)
            row.addWidget(scroll, 1)
            fields = {f.name: f for f in spec.fields}
            self.side_list = SideList(self, {w: fields[n].label for n, w in self.editors.items()
                                             if isinstance(w, QComboBox)})
            row.addWidget(self.side_list)
            layout.addLayout(row, 1)
        else:
            layout.addWidget(scroll, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.setContentsMargins(18, 6, 18, 14)
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load_values()
        # A new record may start filled in - Show Pending opens Stone Issue on
        # the job it picked, with the stones that job still needs.
        for name, value in (initial or {}).items():
            if name in self.child_editors:
                self.child_editors[name].set_rows([dict(r) for r in value])
            elif name in self.editors:
                f = next(f for f in spec.fields if f.name == name)
                self._set_editor_value(f, self.editors[name], value)
        if readonly:
            # A posted voucher is looked at, never changed.
            for w in list(self.editors.values()) + list(self.child_editors.values()) \
                    + list(self.image_slots.values()):
                w.setEnabled(False)
            buttons.button(QDialogButtonBox.StandardButton.Save).setVisible(False)
            buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Close")
        from diagold.ui.declutter import declutter
        declutter(self)          # field notes off, shortcut keys kept (6 Nov)
        self._fit_to_screen(body)
        if spec.form_maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _quick_add(self, editor: "ChildTableEditor") -> None:
        text = self.quick_box.text().strip()
        if not text:
            return
        try:
            rows = self.spec.quick_add[1](self, text)
        except Exception as exc:  # noqa: BLE001 - the reason is the user's to read
            QMessageBox.warning(self, "Add", str(exc))
            return
        for r in rows:
            editor.add_row(r)
        self.quick_box.clear()
        self.quick_box.setFocus()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt name
        """Enter moves to the next box, as in the legacy screens (17 Nov T-04:
        typing a supplier's full name + Enter fired Save and the form closed)."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            w = QApplication.focusWidget()
            if not isinstance(w, (QPushButton, QPlainTextEdit)):
                side = getattr(self, "side_list", None)
                if side is not None:
                    side.take_first()
                self.focusNextChild()
                event.accept()
                return
        super().keyPressEvent(event)

    def _build_shortcut_panel(self, body_layout) -> None:
        """List the shortcuts on the screen and bind every one of them."""
        box = QGroupBox("Keyboard")
        grid = QGridLayout(box)
        grid.setSpacing(6)
        per_row = 4
        for i, sc in enumerate(self.spec.shortcuts):
            chip = QLabel(f"<b>{sc.keys}</b>&nbsp; {sc.label}")
            chip.setObjectName("Muted")
            if sc.note:
                chip.setToolTip(sc.note)
            grid.addWidget(chip, i // per_row, i % per_row)
            QShortcut(QKeySequence(sc.keys), self,
                      activated=lambda s=sc: self._run_shortcut(s))
        body_layout.addWidget(box)

    def _focused_image_slot(self) -> "ImageSlot | None":
        """The image slot with focus, else the first one."""
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(widget, ImageSlot):
                return widget
            widget = widget.parentWidget()
        return next(iter(self.image_slots.values()), None)

    def _run_shortcut(self, sc: "Shortcut") -> None:
        if sc.action == "image_attach":
            slot = self._focused_image_slot()
            if slot is not None:
                slot.attach()
            return
        if sc.action == "image_remove":
            slot = self._focused_image_slot()
            if slot is not None:
                slot.clear()
            return
        if sc.target:
            widget = self.editors.get(sc.target)
            if widget is None and sc.target in self.child_editors:
                widget = self.child_editors[sc.target]
            if widget is not None:
                widget.setFocus(Qt.FocusReason.ShortcutFocusReason)
                scroll = self.findChild(QScrollArea)
                if scroll is not None:
                    scroll.ensureWidgetVisible(widget, 0, 60)
                return
        # The panel this opens belongs to a module that is not built yet.
        QMessageBox.information(
            self, sc.label,
            sc.note or f"{sc.label} is not part of this build yet.")

    def _fit_to_screen(self, body: QWidget) -> None:
        """Size to the content, but never taller than the available screen."""
        body.adjustSize()
        wanted = body.sizeHint().height() + 72  # + button bar
        screen = self.screen() or QApplication.primaryScreen()
        cap = int(screen.availableGeometry().height() * 0.88) if screen else 900
        width = max(self.minimumWidth(), 700, self.spec.form_width)
        if screen:
            width = min(width, int(screen.availableGeometry().width() * 0.95))
        self.resize(width, min(wanted, cap))

    # -- editor construction -------------------------------------------------
    def _build_editor(self, f: Field) -> QWidget:
        if f.type == "text":
            w = QPlainTextEdit()
            w.setMaximumHeight(max(80, f.rows * 18))
            if f.rows:
                w.setMinimumHeight(f.rows * 18)
            return w
        if f.type == "bool":
            return QCheckBox()
        if f.type == "int":
            w = QSpinBox()
            w.setRange(int(f.minimum), 1_000_000_000)
            return w
        if f.type == "float":
            w = QDoubleSpinBox()
            w.setDecimals(f.decimals)
            w.setRange(f.minimum, 1_000_000_000)
            w.setGroupSeparatorShown(True)
            return w
        if f.type == "date":
            w = QDateEdit()
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd")
            w.setDate(date.today())
            return w
        if f.type == "choice":
            w = QComboBox()
            w.addItems(f.choices)
            return w
        if f.type == "password":
            w = QLineEdit()
            w.setEchoMode(QLineEdit.EchoMode.Password)
            w.setPlaceholderText("leave blank to keep unchanged" if self.instance else "")
            return w
        if f.type == "fk":
            w = QComboBox()
            options = self._fk_options(f)
            w.addItem("— none —", None)
            for obj_id, text in options:
                w.addItem(text, obj_id)
            _type_to_pick(w)
            return w
        return QLineEdit()

    def _wire_on_change(self, f: Field, editor: QWidget) -> None:
        """Connect an editor's change signal to its Field.on_change callback."""
        callback = f.on_change
        if f.type == "fk":
            editor.currentIndexChanged.connect(
                lambda _=None, e=editor: callback(self, e.currentData())
            )
        elif f.type == "choice":
            editor.currentTextChanged.connect(lambda text: callback(self, text))
        elif f.type == "bool":
            editor.toggled.connect(lambda checked: callback(self, checked))
        else:
            editor.textChanged.connect(lambda text: callback(self, text))

    def _fk_options(self, f: Field) -> list[tuple[Any, str]]:
        if f.name in self._fk_cache:
            return self._fk_cache[f.name]
        rows = self.session.scalars(select(f.fk_model)).all()
        label = f.fk_label or (lambda o: str(o))
        opts = sorted(((r.id, label(r)) for r in rows), key=lambda t: t[1].lower())
        self._fk_cache[f.name] = opts
        return opts

    # -- value <-> editor ---------------------------------------------------
    def _load_values(self) -> None:
        for f in self.spec.fields:
            if f.type == "child":
                self._load_child(f)
                continue
            if f.type == "image":
                self.image_slots[f.name].set_path(
                    getattr(self.instance, f.name, "") if self.instance else "")
                continue
            editor = self.editors[f.name]
            if f.type == "password":
                continue
            if self.instance is not None:
                value = getattr(self.instance, f.name, None)
            else:
                value = f.default
            self._set_editor_value(f, editor, value)

    def _load_child(self, f: Field) -> None:
        editor = self.child_editors[f.name]
        child = f.child
        if self.instance is None:
            editor.set_rows([dict(r) for r in child.default_rows])
            return
        stmt = select(child.model).where(
            getattr(child.model, child.fk_attr) == self.instance.id
        )
        if child.order_by:
            stmt = stmt.order_by(getattr(child.model, child.order_by))
        editor.set_rows([
            {cf.name: getattr(row, cf.name, None) for cf in child.fields}
            | ({"id": row.id} if child.keep_ids else {})
            for row in self.session.scalars(stmt)
        ])

    def _set_editor_value(self, f: Field, editor: QWidget, value: Any) -> None:
        if f.type == "text":
            editor.setPlainText("" if value is None else str(value))
        elif f.type == "bool":
            editor.setChecked(bool(value) if value is not None else bool(f.default))
        elif f.type == "int":
            editor.setValue(int(value) if value not in (None, "") else 0)
        elif f.type == "float":
            editor.setValue(float(value) if value not in (None, "") else 0.0)
        elif f.type == "date":
            if isinstance(value, (date, datetime)):
                editor.setDate(value if isinstance(value, date) else value.date())
        elif f.type == "choice":
            if value is not None:
                idx = editor.findText(str(value))
                if idx < 0 and str(value).strip():
                    # A stored value that is no longer in the list (a legacy
                    # account group, say). Keep it as an option rather than
                    # silently rewriting the record to the first choice on save.
                    editor.addItem(str(value))
                    idx = editor.findText(str(value))
                editor.setCurrentIndex(idx if idx >= 0 else 0)
        elif f.type == "fk":
            idx = editor.findData(value)
            editor.setCurrentIndex(idx if idx >= 0 else 0)
        elif f.type == "password":
            editor.clear()
        else:
            editor.setText("" if value is None else str(value))

    def _editor_value(self, f: Field) -> Any:
        editor = self.editors[f.name]
        if f.type == "text":
            return editor.toPlainText().strip()
        if f.type == "bool":
            return editor.isChecked()
        if f.type == "int":
            return editor.value()
        if f.type == "float":
            return Decimal(str(editor.value()))
        if f.type == "date":
            qd = editor.date()
            return date(qd.year(), qd.month(), qd.day())
        if f.type == "choice":
            return editor.currentText()
        if f.type == "fk":
            return editor.currentData()
        if f.type == "password":
            return editor.text()
        return editor.text().strip()

    def _on_save(self) -> None:
        if not confirm_save(self):
            return
        # Rights are checked here as well as on the button, so a caller that
        # constructs this dialog directly is refused too.
        if self.rights is not None and self.master is not None:
            try:
                require(self.rights, self.master,
                        "edit" if self.instance is not None else "add")
            except PermissionDenied as exc:
                QMessageBox.warning(self, "Not permitted", str(exc))
                return

        values: dict[str, Any] = {}
        secrets: dict[str, str] = {}
        for f in self.spec.fields:
            if f.type == "child":
                continue
            if f.type == "image":
                values[f.name] = self.image_slots[f.name].path()
                continue
            val = self._editor_value(f)
            if f.type == "password":
                secrets[f.name] = val
                continue
            if f.required and (val is None or val == ""):
                QMessageBox.warning(self, "Required", f"'{f.label}' is required.")
                return
            values[f.name] = val

        password = secrets.get("password") or None
        if "password" in secrets:
            if password is None and self.instance is None:
                QMessageBox.warning(self, "Required",
                                    "A password is required for a new user.")
                return
            if "password_confirm" in secrets:
                if (secrets.get("password_confirm") or None) != password:
                    QMessageBox.warning(self, "Passwords do not match",
                                        "The password and its confirmation differ.")
                    return

        children = {name: ed.rows() for name, ed in self.child_editors.items()}

        # Cross-field rules (e.g. metal ratio rows must total 100.00) run
        # before anything is written.
        if self.spec.validate is not None:
            error = self.spec.validate(values, children)
            if error:
                QMessageBox.warning(self, "Cannot save", error)
                return

        values.update(self.spec.fixed)
        # Derived fields are recalculated here, never typed.
        if self.spec.before_save is not None:
            try:
                self.spec.before_save(values, children, self.session)
            except Exception as exc:  # noqa: BLE001 - surface, do not crash
                QMessageBox.critical(self, "Could not calculate", str(exc))
                return

        if self.spec.warn is not None:
            message = self.spec.warn(values, children, self.session)
            if message and QMessageBox.question(
                    self, "Check before saving", f"{message}\n\nSave anyway?"
            ) != QMessageBox.StandardButton.Yes:
                return

        # Catch a duplicate key before the database does, so the message can
        # name the field and put the cursor back in it.
        for col in inspect(self.spec.model).columns:
            if not col.unique or col.name not in values or values[col.name] in (None, ""):
                continue
            stmt = select(self.spec.model).where(
                getattr(self.spec.model, col.name) == values[col.name]
            )
            if self.instance is not None:
                stmt = stmt.where(self.spec.model.id != self.instance.id)
            if self.session.scalar(stmt) is not None:
                f = next((f for f in self.spec.fields if f.name == col.name), None)
                label = f.label if f else col.name
                QMessageBox.warning(
                    self, "Already exists",
                    f"{label} '{values[col.name]}' is already in use.\n\n"
                    f"Each {(self.spec.singular_title or singular(self.spec.title)).lower()} "
                    f"needs its own {label.lower()} - choose a different one, or "
                    f"edit the existing record instead.",
                )
                if f and f.name in self.editors:
                    self.editors[f.name].setFocus()
                return

        try:
            if self.instance is None:
                obj = self.spec.model(**values)
                if password is not None and hasattr(obj, "set_password"):
                    obj.set_password(password)
                self.session.add(obj)
            else:
                obj = self.instance
                for k, v in values.items():
                    setattr(obj, k, v)
                if password and hasattr(obj, "set_password"):
                    obj.set_password(password)
            self.session.flush()  # obj.id is needed by the child rows
            self._save_children(obj, children)
            if self.spec.after_save is not None:
                self.session.flush()
                self.session.refresh(obj)
                self.spec.after_save(obj, children, self.session)
            self.session.commit()
            self.saved_id = obj.id
        except IntegrityError as exc:
            self.session.rollback()
            QMessageBox.warning(self, "Could not save",
                                friendly_db_error(exc, self.spec, values))
            return
        except ValueError as exc:
            # A business rule said no (see CrudSpec.after_save). Nothing was
            # written; the message is the rule in plain words.
            self.session.rollback()
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - surface DB errors to the user
            self.session.rollback()
            QMessageBox.critical(self, "Could not save",
                                 friendly_db_error(exc, self.spec, values))
            return
        self.accept()

    def _save_children_in_place(self, obj: Any, child: "ChildSpec", fk, rows) -> None:
        existing = {r.id: r for r in self.session.scalars(
            select(child.model).where(fk == obj.id))}
        kept: set[Any] = set()
        for row in rows:
            row = dict(row)
            rid = row.pop("id", None)
            if not any(str(v).strip() for v in row.values() if v is not None):
                continue
            if rid in existing:
                for k, v in row.items():
                    setattr(existing[rid], k, v)
                kept.add(rid)
            else:
                self.session.add(child.model(**{child.fk_attr: obj.id}, **row))
        for rid, stale in existing.items():
            if rid in kept:
                continue
            if child.row_delete_guard is not None:
                why = child.row_delete_guard(stale, self.session)
                if why:
                    raise ValueError(why)
            self.session.delete(stale)
        self.session.flush()

    def _save_children(self, obj: Any, children: dict[str, list[dict]]) -> None:
        """Replace each child grid's rows wholesale - simple and correct."""
        for f in self.spec.fields:
            if f.type != "child" or f.child is None:
                continue
            child = f.child
            fk = getattr(child.model, child.fk_attr)
            rows = children.get(f.name, [])
            if child.keep_ids:
                self._save_children_in_place(obj, child, fk, rows)
                continue
            if child.append_only:
                # Never touch what is already saved; only add what is new.
                editor = self.child_editors.get(f.name)
                rows = rows[editor.saved_row_count():] if editor else []
            else:
                for stale in self.session.scalars(
                    select(child.model).where(fk == obj.id)
                ):
                    self.session.delete(stale)
                self.session.flush()
            for row in rows:
                if not any(str(v).strip() for v in row.values() if v is not None):
                    continue  # skip a blank row the user left behind
                self.session.add(child.model(**{child.fk_attr: obj.id}, **row))


_NUMERIC = __import__("re").compile(r"^[-+(]?[\d,]*\.?\d*\)?%?$")
FIT_MIN_TEXT = 72          # a name / remark column never narrower than this
FIT_SMALLEST_PX = 10       # the font steps down to this before scrolling


def _header_text(table, c: int) -> str:
    v = table.model().headerData(c, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
    return "" if v is None else str(v)


def _is_numeric_column(table, c: int, sample: int = 40) -> bool:
    m = table.model()
    seen = 0
    for r in range(min(m.rowCount(), 400)):
        v = m.data(m.index(r, c), Qt.ItemDataRole.DisplayRole)
        t = "" if v is None else str(v).strip()
        if not t:
            continue
        if not _NUMERIC.match(t):
            return False
        seen += 1
        if seen >= sample:
            break
    return seen > 0


def _set_table_px(table, px: int | None) -> None:
    """Step a grid's text down (the style sheet holds every font at 13 px, so
    this goes through the fitPx property its rules key on - style.py)."""
    want = "" if px is None else str(px)
    if (table.property("fitPx") or "") != want:
        table.setProperty("fitPx", want or None)
        for w in (table, table.horizontalHeader()):
            w.style().unpolish(w)
            w.style().polish(w)


def fill_width(table, max_width: int | None = None) -> None:
    """Fit every column into the grid's width (16 Nov: the whole row on one
    screen at the client's 1366 px, whatever the resolution).

    Each column wants its content and its header on one line. When they do
    not all fit: headers wrap onto two or three lines (a column need only be
    as wide as its longest header word), the grid's text steps down to
    FIT_SMALLEST_PX, and only then do name / remark columns give way down to
    FIT_MIN_TEXT ("…" for the rest - numbers are never cut). Only a grid
    still too wide after all that scrolls sideways. Spare width is shared, so a list always
    spans its box. ``max_width`` caps a text column before the sharing."""
    if table.model() is None:
        return
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    count = table.model().columnCount()
    cols = [c for c in range(count) if not table.isColumnHidden(c)]
    avail = table.viewport().width()
    if not cols or avail <= 0:
        return
    if not table.property("_fit_wrap"):
        table.setProperty("_fit_wrap", True)
        header.setDefaultAlignment(header.defaultAlignment() | Qt.TextFlag.TextWordWrap)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
    numeric = {c: _is_numeric_column(table, c) for c in cols}

    pad = {"v": 26}             # header side padding: the sheet's, until tightened

    def measure(cut_text: bool = False) -> tuple[dict, dict]:
        fm = header.fontMetrics()
        want, least = {}, {}
        for c in cols:
            cell = table.sizeHintForColumn(c)
            head = header.sectionSizeHint(c)
            words = [w for w in _header_text(table, c).replace("·", " ").split() if w]
            head_least = max((fm.horizontalAdvance(w) for w in words), default=0) + pad["v"]
            w = max(cell, head)
            if max_width and not numeric[c]:
                w = min(w, max(max_width, head_least))
            want[c] = w
            keep = cell if numeric[c] or not cut_text else min(cell, FIT_MIN_TEXT)
            least[c] = max(keep, head_least)
        return want, least

    # Steps: as is; tighter cell padding (13 = same font); then 12, 11, 10 px.
    steps = [None, 13] + list(range(12, FIT_SMALLEST_PX - 1, -1))
    # Smaller text first; names / remarks are cut ("…") only when even the
    # smallest text does not fit whole (SKU "BANG-577" read "BANG-…").
    for px in steps:
        _set_table_px(table, px)
        pad["v"] = 26 if px is None else 10
        want, least = measure()
        if sum(least.values()) <= avail:
            break
    else:
        want, least = measure(cut_text=True)

    tw, tl = sum(want.values()), sum(least.values())
    if tw <= avail:                        # room to spare: everyone grows alike
        k = avail / tw if tw else 1
        widths = {c: int(want[c] * k) for c in cols}
    elif tl < avail:                       # squeeze each toward its least
        k = (avail - tl) / (tw - tl)
        widths = {c: int(least[c] + (want[c] - least[c]) * k) for c in cols}
    else:                                  # nothing left to give: scroll
        widths = dict(least)
    if sum(widths.values()) < avail:
        widths[cols[-1]] += avail - sum(widths.values())
    for c in cols:
        table.setColumnWidth(c, widths[c])
    # Headers that wrapped need the room for their lines.
    lines = 1
    fm = header.fontMetrics()
    for c in cols:
        text = _header_text(table, c)
        need = fm.boundingRect(0, 0, max(widths[c] - 10, 10), 1000,
                               int(Qt.TextFlag.TextWordWrap), text).height()
        lines = max(lines, -(-need // max(fm.lineSpacing(), 1)))
    header.setMinimumHeight(min(lines, 3) * fm.lineSpacing() + 12)


class _AutoFit(QObject):
    """Keeps a grid spanning its box: re-runs :func:`fill_width` when the grid
    is shown or resized and when rows come or go, batched to one pass after
    the event loop settles so a bulk fill is fitted once, not per row."""

    def __init__(self, table, max_width: int | None = None):
        super().__init__(table)
        self.table = table
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(0)
        self.timer.timeout.connect(lambda: self._fit(max_width))
        table.installEventFilter(self)
        m = table.model()
        for sig in (m.rowsInserted, m.rowsRemoved, m.modelReset,
                    m.columnsInserted, m.columnsRemoved, m.layoutChanged):
            sig.connect(self.timer.start)

    def _fit(self, max_width) -> None:
        import shiboken6
        t = self.table
        # A screen closed while the pass was queued: nothing left to fit.
        if not shiboken6.isValid(t) or t.model() is None or not shiboken6.isValid(t.model()):
            return
        fill_width(t, max_width)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.timer.start()
        return False


def auto_fit(table, max_width: int | None = None):
    """Make ``table`` always fill its width (see :class:`_AutoFit`)."""
    if not table.findChild(_AutoFit):
        _AutoFit(table, max_width)
    return table

class CrudWidget(QWidget):
    def __init__(self, spec: CrudSpec, can_edit: bool = True, parent=None,
                 rights: Any = None):
        super().__init__(parent)
        self.spec = spec
        self.can_edit = can_edit
        # The acting user's rights. Held so every write is checked here, in the
        # data layer - greying out a button is not enforcement.
        self.rights = rights
        self.master = rights_master_for(spec.key) if rights is not None else None
        self._rows: list[Any] = []

        self.setWindowTitle(spec.title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        heading = QLabel(spec.title)
        heading.setObjectName("H1")
        layout.addWidget(heading)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(spec.search_hint)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        bar.addWidget(self.search, 1)

        self.date_from = self.date_to = None
        if spec.date_field:
            today = date.today()
            fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
            fy_end = date(fy_start.year + 1, 3, 31)
            self.date_from, self.date_to = QDateEdit(), QDateEdit()
            for w, d in ((self.date_from, fy_start), (self.date_to, fy_end)):
                w.setCalendarPopup(True)
                w.setDisplayFormat("dd-MM-yyyy")
                w.setDate(d)
                w.dateChanged.connect(self.reload)
            lab = QLabel("From")
            lab.setObjectName("Muted")
            bar.addWidget(lab)
            bar.addWidget(self.date_from)
            lab2 = QLabel("To")
            lab2.setObjectName("Muted")
            bar.addWidget(lab2)
            bar.addWidget(self.date_to)

        self.btn_new = QPushButton("+ New")
        self.btn_new.setObjectName("Primary")
        self.btn_edit = QPushButton("Edit")
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setObjectName("Danger")
        self.btn_copy = QPushButton("Make A Copy")
        self.btn_refresh = QPushButton("Refresh")
        from diagold.ui.shortcuts import bind
        for _b in (self.btn_new, self.btn_edit, self.btn_delete):
            bind(_b)
        buttons = [self.btn_new, self.btn_edit]
        if spec.copyable:
            buttons.append(self.btn_copy)
        else:
            self.btn_copy.setVisible(False)
        buttons += [self.btn_delete, self.btn_refresh]
        if not spec.editable:
            self.btn_edit.setText("View")
        for b in buttons:
            bar.addWidget(b)
        layout.addLayout(bar)
        # Screen-specific actions (Requirement Sheet, Day Book...) go on their
        # own row: search + dates + five buttons already fill a laptop's width,
        # and a row wider than the window makes Qt clip the whole screen.
        if spec.extra_buttons:
            extra = QHBoxLayout()
            extra.setSpacing(8)
            extra.addStretch(1)
            for label, callback in spec.extra_buttons:
                b = QPushButton(label)
                b.clicked.connect(lambda _=False, cb=callback: cb(self, self._selected()))
                extra.addWidget(b)
            layout.addLayout(extra)

        self.list_fields = [f for f in spec.fields if f.in_list]
        self.table = QTableWidget(0, len(self.list_fields) + 1)
        self.table.setHorizontalHeaderLabels(["ID"] + [f.label for f in self.list_fields])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnHidden(0, True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(lambda *_: self._edit())
        self.table.itemSelectionChanged.connect(self._refresh_details)
        layout.addWidget(self.table)

        self.detail_widgets: dict[str, QLabel] = {}
        if spec.detail_panels:
            panels = QHBoxLayout()
            panels.setSpacing(14)
            for title, names in spec.detail_panels:
                box = QGroupBox(title)
                grid = QGridLayout(box)
                grid.setColumnStretch(1, 1)
                grid.setVerticalSpacing(5)
                for row, name in enumerate(names):
                    f = next((f for f in spec.fields if f.name == name), None)
                    if f is None:
                        continue
                    key = QLabel(f"{f.label}:")
                    key.setObjectName("Muted")
                    key.setAlignment(Qt.AlignmentFlag.AlignRight
                                     | Qt.AlignmentFlag.AlignVCenter)
                    val = QLabel("—")
                    val.setTextInteractionFlags(
                        Qt.TextInteractionFlag.TextSelectableByMouse)
                    self.detail_widgets[name] = val
                    grid.addWidget(key, row, 0)
                    grid.addWidget(val, row, 1)
                grid.setRowStretch(len(names), 1)
                panels.addWidget(box, 1)
            layout.addLayout(panels)

        self.status = QLabel("")
        self.status.setStyleSheet("color: gray;")
        layout.addWidget(self.status)

        self.btn_new.clicked.connect(self._new)
        self.btn_edit.clicked.connect(self._edit)
        self.btn_delete.clicked.connect(self._delete)
        self.btn_copy.clicked.connect(self._make_copy)
        self.btn_refresh.clicked.connect(self.reload)

        if not spec.deletable:
            self.btn_delete.setVisible(False)

        if not can_edit:
            for b in (self.btn_new, self.btn_edit, self.btn_delete):
                b.setEnabled(False)
                b.setToolTip("You have view-only access to this screen.")
            if not spec.editable:
                self.btn_edit.setEnabled(True)
                self.btn_edit.setToolTip("")
        elif self.rights is not None and self.master is not None:
            for b, action in ((self.btn_new, "add"), (self.btn_edit, "edit"),
                              (self.btn_delete, "delete")):
                if not self.rights.allows(self.master, action):
                    b.setEnabled(False)
                    b.setToolTip(
                        f"You do not have permission to {action} on {self.master}."
                    )

        self.reload()

    # -- data -------------------------------------------------------------
    def reload(self) -> None:
        term = self.search.text().strip()
        with SessionLocal() as session:
            stmt = select(self.spec.model)
            for name, value in self.spec.fixed.items():
                stmt = stmt.where(getattr(self.spec.model, name) == value)
            if term:
                cols = [
                    c for c in inspect(self.spec.model).columns
                    if isinstance(c.type, (String, Text))
                ]
                if cols:
                    like = f"%{term}%"
                    stmt = stmt.where(or_(*[c.ilike(like) for c in cols]))
            if self.spec.date_field and self.date_from is not None:
                dcol = getattr(self.spec.model, self.spec.date_field)
                f, t = self.date_from.date(), self.date_to.date()
                stmt = stmt.where(dcol >= date(f.year(), f.month(), f.day()),
                                  dcol <= date(t.year(), t.month(), t.day()))
            if self.spec.order_by:
                col = getattr(self.spec.model, self.spec.order_by.lstrip("-"))
                stmt = stmt.order_by(col.desc() if self.spec.order_by.startswith("-")
                                     else col)
            self._rows = list(session.scalars(stmt).all())
            self._fill_table(session)

    def _display(self, obj: Any, f: Field, session) -> str:
        value = getattr(obj, f.name)
        if f.type == "fk":
            if value is None:
                return ""
            related = getattr(self, "_fk_rows", {}).get((f.fk_model, value)) or session.get(f.fk_model, value)
            if related is None:
                return str(value)
            return (f.fk_label or str)(related)
        if f.type == "bool":
            return "Yes" if value else "No"
        if f.type == "child":
            # a list of ORM objects would print as "<OrderLine object at 0x…>"
            counts = getattr(self, "_child_counts", {}).get(f.name)
            n = counts.get(obj.id, 0) if counts is not None else len(value or [])
            return f"{n} line{'s' if n != 1 else ''}"
        if value is None:
            return ""
        return str(value)

    def _preload(self, session) -> None:
        """What the list shows of other tables, read in a few queries.

        One row at a time it was a query per linked master and per child list
        - 62,000 for the 10,517 legacy SKUs, minutes on the office server.
        Linked rows land in the session, so _display finds them there.
        """
        self._child_counts: dict[str, dict[int, int]] = {}
        # Held here: the session only keeps weak references, so rows read and
        # not kept would be read again one by one.
        self._fk_rows: dict[tuple[Any, int], Any] = {}
        if not self._rows:
            return
        for f in self.list_fields:
            if f.type == "fk" and f.fk_model is not None:
                ids = sorted({getattr(o, f.name) for o in self._rows} - {None})
                for i in range(0, len(ids), 1000):   # SQL Server: 2,100 parameters at most
                    for row in session.scalars(select(f.fk_model).where(
                            f.fk_model.id.in_(ids[i:i + 1000]))):
                        self._fk_rows[(f.fk_model, row.id)] = row
            elif f.type == "child":
                rel = inspect(self.spec.model).relationships.get(f.name)
                if rel is None or len(rel.remote_side) != 1:
                    continue
                fk = next(iter(rel.remote_side))
                self._child_counts[f.name] = dict(session.execute(
                    select(fk, func.count()).group_by(fk)).all())

    def _fill_table(self, session) -> None:
        self.table.setRowCount(0)
        self._preload(session)
        for obj in self._rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            id_item = QTableWidgetItem(str(obj.id))
            self.table.setItem(r, 0, id_item)
            for c, f in enumerate(self.list_fields, start=1):
                item = QTableWidgetItem(self._display(obj, f, session))
                if f.type in ("int", "float"):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        fill_width(self.table)
        self.status.setText(f"{len(self._rows)} record(s)")
        if self._rows and self.spec.detail_panels:
            self.table.selectRow(0)
        self._refresh_details()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        # A list filled before it was first shown (a hub builds it off screen)
        # was sized with the default font; size it again with the real one.
        super().showEvent(event)
        fill_width(self.table)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        fill_width(self.table)

    def _selected(self) -> Any | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        obj_id = int(self.table.item(rows[0].row(), 0).text())
        for obj in self._rows:
            if obj.id == obj_id:
                return obj
        return None

    # -- actions --------------------------------------------------------
    def _require(self, action: str) -> bool:
        """Check rights here, not only where the button lives."""
        if self.rights is None or self.master is None:
            return True
        try:
            require(self.rights, self.master, action)
        except PermissionDenied as exc:
            QMessageBox.warning(self, "Not permitted", str(exc))
            return False
        return True

    def _new(self) -> None:
        if not self._require("add"):
            return
        with SessionLocal() as session:
            dlg = FormDialog(self.spec, None, session, self, rights=self.rights)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.reload()
                self._after_accept(dlg)

    def new_with(self, initial: dict[str, Any]) -> None:
        """Open a new record already filled in with ``initial``."""
        if not self._require("add"):
            return
        with SessionLocal() as session:
            dlg = FormDialog(self.spec, None, session, self, rights=self.rights,
                             initial=initial)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.reload()
                self._after_accept(dlg)

    def _edit(self) -> None:
        current = self._selected()
        if current is None:
            QMessageBox.information(self, "Edit", "Select a row first.")
            return
        if not self.spec.editable:
            # Posted vouchers open read-only: the record is history.
            with SessionLocal() as session:
                fresh = session.get(self.spec.model, current.id)
                FormDialog(self.spec, fresh, session, self, rights=self.rights,
                           readonly=True).exec()
            return
        if not self._require("edit"):
            return
        with SessionLocal() as session:
            fresh = session.get(self.spec.model, current.id)
            dlg = FormDialog(self.spec, fresh, session, self, rights=self.rights)
            if not self.can_edit:
                return
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.reload()
                self._after_accept(dlg)

    def _after_accept(self, dlg: "FormDialog") -> None:
        if self.spec.after_accept is not None and dlg.saved_id is not None:
            self.spec.after_accept(self, dlg.saved_id)

    def _refresh_details(self) -> None:
        """Show the selected record in the panels beneath the list."""
        if not self.detail_widgets:
            return
        current = self._selected()
        with SessionLocal() as session:
            for name, label in self.detail_widgets.items():
                if current is None:
                    label.setText("—")
                    continue
                f = next((f for f in self.spec.fields if f.name == name), None)
                text_value = self._display(current, f, session) if f else ""
                label.setText(text_value or "—")

    def _make_copy(self) -> None:
        """Clone the selected record and open the copy for editing.

        The client relies on this to add a stone that is nearly the same as one
        already on file. Unique keys get a " (copy)" suffix so the clone saves
        without clashing; everything else comes across as it is.
        """
        if not self._require("add"):
            return
        current = self._selected()
        if current is None:
            QMessageBox.information(self, "Make A Copy", "Select a row first.")
            return
        with SessionLocal() as session:
            source = session.get(self.spec.model, current.id)
            if source is None:
                return
            values: dict[str, Any] = {}
            for f in self.spec.fields:
                if f.type in ("child", "password"):
                    continue
                values[f.name] = getattr(source, f.name, None)
            for col in inspect(self.spec.model).columns:
                if col.unique and col.name in values and values[col.name]:
                    values[col.name] = f"{values[col.name]} (copy)"

            clone = self.spec.model(**values)
            session.add(clone)
            try:
                session.flush()
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                QMessageBox.critical(self, "Could not copy", str(exc))
                return
            # Child rows come across too, so a copy is a real duplicate.
            for f in self.spec.fields:
                if f.type != "child" or f.child is None:
                    continue
                child = f.child
                fk = getattr(child.model, child.fk_attr)
                uniq = [c.name for c in inspect(child.model).columns
                        if c.unique and c.name not in (child.fk_attr, "id")]
                for row in session.scalars(select(child.model).where(fk == source.id)):
                    data = {cf.name: getattr(row, cf.name) for cf in child.fields}
                    for u in uniq:      # a size row's own code must not clash
                        data[u] = f"{getattr(row, u)} (copy)"
                    session.add(child.model(**{child.fk_attr: clone.id}, **data))
            if self.spec.after_save is not None:
                session.flush()
                session.refresh(clone)
                self.spec.after_save(clone, {}, session)
            session.commit()
            fresh = session.get(self.spec.model, clone.id)
            dlg = FormDialog(self.spec, fresh, session, self, rights=self.rights)
            dlg.exec()
        self.reload()

    def _delete(self) -> None:
        if not self.spec.deletable:
            QMessageBox.information(
                self, "Not deleted",
                f"{self.spec.title} are never deleted — clear the Active flag "
                "instead so historic records keep resolving.",
            )
            return
        if not self._require("delete"):
            return
        current = self._selected()
        if current is None:
            QMessageBox.information(self, "Delete", "Select a row first.")
            return
        one = (self.spec.singular_title or singular(self.spec.title)).lower()
        if self.spec.delete_guard is not None:
            with SessionLocal() as session:
                refusal = self.spec.delete_guard(session.get(self.spec.model, current.id),
                                                 session)
            if refusal:
                QMessageBox.warning(self, "Cannot delete", refusal)
                return
        if QMessageBox.question(
            self, "Delete", f"Delete this {one}?"
        ) != QMessageBox.StandardButton.Yes:
            return
        with SessionLocal() as session:
            obj = session.get(self.spec.model, current.id)
            if obj is not None:
                try:
                    if self.spec.before_delete is not None:
                        self.spec.before_delete(obj, session)
                    session.delete(obj)
                    session.commit()
                except (ValueError, ProductionError) as exc:
                    session.rollback()
                    QMessageBox.warning(self, "Could not delete", str(exc))
                    return
                except Exception:  # noqa: BLE001 - a foreign key holds it
                    session.rollback()
                    retire = ("\n\nClear its Active flag instead to retire it."
                              if hasattr(self.spec.model, "is_active") else
                              "\n\nRemove or cancel those records first.")
                    QMessageBox.warning(
                        self, "Could not delete",
                        f"This {one} is used by other records, so it cannot be "
                        "deleted." + retire,
                    )
                    return
        self.reload()
