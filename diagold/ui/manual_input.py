"""Every input typed by hand (16 Nov, client): no drop-down lists anywhere.

Each QComboBox in the app becomes a plain text box - no arrow, no list, no
suggestions while typing, and the wheel / arrow keys do not change it. When
the box is left, what was typed must name an entry exactly (any case): the
whole entry, or one part of it - "25007" for "25007 · NS-2740 · A B JEWELS",
"SONU JI" or "SONUJI" for "SONUJI - SONU JI". Anything else turns the box
red and says so, and :func:`check` (run by every Save) refuses to save.
Dates are typed too: no calendar pop-up.

Number and date boxes (17 Nov T-04): on the client's Windows PC every box
without spin arrows showed EMPTY - date, Pcs, Weight, Price - and a price
typed in front of the hidden "0.00" read 133590 (Metal Purchase payable ten
times too much). Their text field is kept the box's full width, and clicking
or tabbing into one selects what is in it, so typing replaces it.

Beside the box being typed in, the legacy "List of ..." panel shows the
entries - those starting with what is typed first (ui/side_list.py, 18 Nov).

Installed once on the QApplication (main.py); screens need no change.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QDateEdit,
                               QDialog, QMessageBox, QWidget)

MANUAL = "_manual_input"
BAD = "manualBad"
_ENTERING = "_spin_entering"           # dynamic property the style sheet colours red
_SEPARATORS = (" · ", " - ", " — ")

QSS = """
QComboBox[_manual_input="true"]::drop-down { width: 0px; border: 0px; }
QComboBox[_manual_input="true"]::down-arrow { image: none; width: 0px; height: 0px; }
QComboBox[manualBad="true"] { border: 1px solid #C0392B; background: #FDECEA; }
"""

_BLOCK_KEYS = {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
               Qt.Key.Key_F4}


def _parts(text: str) -> list[str]:
    parts = [text]
    for sep in _SEPARATORS:
        if sep in text:
            parts += [p for p in text.split(sep) if p.strip()]
    return [p.strip().lower() for p in parts]


def match(w: QComboBox, typed: str) -> list[int]:
    """Indexes of the entries ``typed`` names exactly (whole text first)."""
    t = typed.strip().lower()
    whole = [i for i in range(w.count()) if w.itemText(i).strip().lower() == t]
    if whole:
        return whole[:1]
    return [i for i in range(w.count()) if t in _parts(w.itemText(i))[1:]]


def _is_blank(text: str) -> bool:
    t = text.strip()
    return not t or t.startswith("—") or t.lower() in ("(all)", "none")


def _blank_index(w: QComboBox) -> int:
    for i in range(w.count()):
        if _is_blank(w.itemText(i)):
            return i
    return -1


def _clear_if_blank(w: QComboBox) -> None:
    """'— none —' shows as an empty box, ready to type into."""
    if w.currentIndex() >= 0 and _is_blank(w.itemText(w.currentIndex())) \
            and w.currentText():
        w.lineEdit().blockSignals(True)
        w.setEditText("")
        w.lineEdit().blockSignals(False)


def _mark(w: QComboBox, bad: bool) -> None:
    if bool(w.property(BAD)) != bad:
        w.setProperty(BAD, bad)
        w.style().unpolish(w)
        w.style().polish(w)


def settle(w: QComboBox, warn: bool = True) -> bool:
    """Make the typed text the entry it names; False (and red) if it names none."""
    if not w.isEditable():
        return True
    typed = w.currentText().strip()
    if not typed or _is_blank(typed):
        i = _blank_index(w)
        if i >= 0 and w.currentIndex() != i:
            w.setCurrentIndex(i)
        _clear_if_blank(w)
        _mark(w, False)
        return True
    hits = match(w, typed)
    if len(hits) == 1:
        if w.currentIndex() != hits[0]:
            w.setCurrentIndex(hits[0])
        w.setEditText(w.itemText(hits[0]))
        _mark(w, False)
        return True
    _mark(w, True)
    if warn and w.isEnabled() and w.isVisible() and not w.property("_warning"):
        w.setProperty("_warning", True)
        why = (f'"{typed}" matches more than one entry - type the full name.' if hits
               else f'"{typed}" is not in the list - type the full name exactly.')
        QMessageBox.warning(w.window(), "Check the entry", why)
        w.setProperty("_warning", False)
        QTimer.singleShot(0, w.setFocus)
    return False


def check(root: QWidget | None) -> bool:
    """Run by every Save: True when each typed entry under ``root`` names one."""
    if root is None:
        return True
    win = root.window()
    for w in win.findChildren(QComboBox):
        if w.property(MANUAL) and w.isVisible() and w.isEnabled() and not settle(w, warn=False):
            QMessageBox.warning(win, "Check the entry",
                                f'"{w.currentText().strip()}" is not in the list - type the '
                                "full name exactly (the box in red).")
            w.setFocus()
            return False
    return True


def make_manual(w: QComboBox) -> None:
    if w.property(MANUAL):
        return
    w.setEditable(True)
    w.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    _orig_set_completer(w, None)
    w.setProperty(MANUAL, True)
    w.lineEdit().editingFinished.connect(lambda: settle(w))
    w.lineEdit().textEdited.connect(lambda _t: _mark(w, False))
    w.currentIndexChanged.connect(lambda _i: _clear_if_blank(w))
    # A long entry in a narrow box shows from its start, not its end (16 Nov:
    # "PRIMARY - Primary" read "MARY - Primary").
    w.currentIndexChanged.connect(lambda _i: w.lineEdit().setCursorPosition(0))
    w.lineEdit().editingFinished.connect(lambda: w.lineEdit().setCursorPosition(0))
    w.lineEdit().setCursorPosition(0)
    _clear_if_blank(w)
    w.style().unpolish(w)
    w.style().polish(w)
    _fit_box(w)
    w.model().rowsInserted.connect(lambda *_a: _fit_box(w))   # entries loaded later


def _in_grid(w: QWidget) -> bool:
    from PySide6.QtWidgets import QAbstractItemView
    p = w.parent()
    return p is not None and isinstance(p.parent(), QAbstractItemView)


def _fit_box(w: QComboBox) -> None:
    """A box on a form is wide enough for its longest entry (up to 18
    letters), so "Default" does not read "efault" (16 Nov). A box in a grid
    cell is sized by its column instead."""
    if _in_grid(w) or w.count() == 0:
        return
    longest = max(len(w.itemText(i)) for i in range(w.count()))
    w.setMinimumContentsLength(min(max(longest, 4), 18))
    w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)


_orig_set_completer = QComboBox.setCompleter


def _set_completer(self: QComboBox, completer) -> None:
    """Screens that add a completer later (the job picker) get none."""
    _orig_set_completer(self, None if self.property(MANUAL) else completer)


_orig_set_current_text = QComboBox.setCurrentText


def _set_current_text(self: QComboBox, text: str) -> None:
    """A list box picked its entry by text; a typed box only showed the text -
    so a screen's setCurrentText still selects the entry it names."""
    _orig_set_current_text(self, text)
    if self.property(MANUAL):
        hits = match(self, text) if str(text).strip() else []
        if len(hits) == 1 and self.currentIndex() != hits[0]:
            self.setCurrentIndex(hits[0])
        _mark(self, False)


_orig_accept = QDialog.accept


def _accept(self: QDialog) -> None:
    """OK / Save on any dialog: every typed entry must name one first."""
    if check(self):
        _orig_accept(self)


def _fit_edit(sb: QAbstractSpinBox) -> None:
    """The spin box's text field spans the box (it collapsed to a sliver)."""
    try:
        le = sb.lineEdit()
    except RuntimeError:          # the box is gone
        return
    if le is None or sb.width() < 8:
        return
    want = sb.width() - 8
    if le.width() < want * 0.6 or le.height() < 8:
        le.setGeometry(4, 1, want, max(sb.height() - 2, 12))


class _Filter(QObject):
    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt name
        et = ev.type()
        if et in (QEvent.Type.Resize, QEvent.Type.Show) and isinstance(obj, QAbstractSpinBox):
            QTimer.singleShot(0, lambda sb=obj: _fit_edit(sb))
            return False
        if et == QEvent.Type.Wheel and (isinstance(obj, QAbstractSpinBox)
                                        or isinstance(obj.parent(), QAbstractSpinBox)):
            # The wheel never changes a number / date (14 Nov: "data change
            # hota hai har bar scroll karne par"); the page scrolls instead.
            ev.ignore()
            return True
        if et == QEvent.Type.FocusIn and isinstance(obj, QAbstractSpinBox) \
                and not obj.isReadOnly():
            # Tab selects at once; a click selects when the button comes up
            # (the press itself would put the cursor where it landed).
            obj.setProperty(_ENTERING, ev.reason() == Qt.FocusReason.MouseFocusReason)
            QTimer.singleShot(0, obj.selectAll)
            return False
        if et == QEvent.Type.MouseButtonRelease and isinstance(obj.parent(), QAbstractSpinBox) \
                and obj.parent().property(_ENTERING):
            obj.parent().setProperty(_ENTERING, False)
            QTimer.singleShot(0, obj.parent().selectAll)
            return False
        if et == QEvent.Type.Polish:
            if isinstance(obj, QComboBox):
                make_manual(obj)
            elif isinstance(obj, QDateEdit) and obj.calendarPopup():
                obj.setCalendarPopup(False)
                obj.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            return False
        combo = obj if isinstance(obj, QComboBox) else (
            obj.parent() if isinstance(obj.parent(), QComboBox) else None)
        if combo is None or not combo.property(MANUAL):
            return False
        if et == QEvent.Type.Show and obj is not combo and obj.isWindow():
            # The box's own drop-down never opens (the Mac opened it over the
            # box on a click and typing stopped, 25 Nov): back to typing, with
            # the List of ... beside the box instead.
            QTimer.singleShot(0, lambda c=combo: _back_to_typing(c))
            return False
        if et == QEvent.Type.Wheel:
            ev.ignore()
            return True
        if et == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # A form with a "List of ..." panel: Enter takes the first name
            # it shows before the entry is checked (17 Nov T-04).
            from diagold.ui.side_list import owner_side_list
            side = owner_side_list(combo)
            if side is not None:
                side.take_first()
            else:
                from diagold.ui.side_list import take_first
                take_first(combo)
            return False
        if et == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) \
                and not ev.modifiers() & Qt.KeyboardModifier.AltModifier:
            # Up / Down walk the List of ... beside the box (1 Dec call); the
            # box's own entries never change with them.
            from diagold.ui.side_list import move
            move(combo, -1 if ev.key() == Qt.Key.Key_Up else 1)
            return True
        if et == QEvent.Type.KeyPress and (ev.key() in _BLOCK_KEYS or (
                ev.key() == Qt.Key.Key_Down
                and ev.modifiers() & Qt.KeyboardModifier.AltModifier)):
            return True
        if et in (QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress) \
                and obj is combo.lineEdit():
            # A click or a key in the box: its List of ... beside it, whatever
            # the focus did (25 Nov, the Mac: "list hi side m show nhi ho rhi").
            from diagold.ui.side_list import owner_side_list, show_list
            if owner_side_list(combo) is None:
                QTimer.singleShot(0, lambda c=combo: show_list(c))
        if et in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) \
                and obj is combo:
            # The arrow area (zero wide now) would open the list.
            combo.lineEdit().setFocus()
            return True
        return False


def _back_to_typing(combo: QComboBox) -> None:
    try:
        combo.hidePopup()
        if combo.lineEdit() is not None and combo.isVisible():
            combo.lineEdit().setFocus()
    except RuntimeError:          # the box is gone
        pass


_installed: _Filter | None = None


def install(app: QApplication) -> None:
    global _installed
    if _installed is not None:
        return
    QComboBox.setCompleter = _set_completer
    QComboBox.setCurrentText = _set_current_text
    QDialog.accept = _accept
    _installed = _Filter(app)
    app.installEventFilter(_installed)
    # The "List of ..." beside every pick box (18 Nov).
    from diagold.ui import side_list
    side_list.install(app)
