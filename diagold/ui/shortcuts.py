"""Shortcut keys (4 Dec: "software use ke shortcut keys bhi bana dena, jaise
Tally me hote hai").

Two kinds:

* On every voucher screen, the buttons by their underlined letter, as in the
  old software (Add, Edit, Save, Delete, Print, Exit) - Alt + the letter;
  Save is Ctrl+S as well.
* Anywhere in the app, the daily screens - F8 Sale and F9 Purchase as in
  Tally, the rest Ctrl+Shift + a letter (plain Ctrl + letter is already
  used inside screens, e.g. the SKU master).

Ctrl+K (or Tools > Shortcut Keys) lists them all.
"""
from __future__ import annotations

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QDialog, QHeaderView, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

# Button text -> keys (first one is shown on the button's tooltip).
BUTTONS: dict[str, tuple[str, ...]] = {
    "Add": ("Alt+A",), "+ New": ("Alt+A",),
    "Edit": ("Alt+E",),
    "Save": ("Ctrl+S", "Alt+S"),
    "Delete": ("Alt+D",),
    "Print": ("Alt+P",),
    "Tag Print": ("Alt+T",),
    "Remove Line": ("Alt+R",),
    "Exit": ("Alt+X",),
}

# Keys, what, menu key - anywhere in the main window.
GLOBAL: tuple[tuple[str, str, str], ...] = (
    ("F8", "Sale (Ready Stock)", "sale.ready_stock.sale"),
    ("F9", "Purchase - Ready Items", "purchase.ready_items"),
    ("Ctrl+Shift+O", "Order", "production_planning.order"),
    ("Ctrl+Shift+J", "Job Card", "production_planning.job_card"),
    ("Ctrl+Shift+S", "Stone Issue On Job Card", "inventory.stone._jobcard"),
    ("Ctrl+Shift+I", "Manufacturing Issue", "manufacturing.issue"),
    ("Ctrl+Shift+R", "Manufacturing Received", "manufacturing.received"),
    ("Ctrl+Shift+T", "MFG Transfer", "manufacturing.mfg_transfer"),
    ("Ctrl+Shift+A", "Approval (Ready Stock)", "sale.ready_stock.approval"),
    ("Ctrl+Shift+L", "Account Ledger", "account.ledger"),
)

# Already in the app (kept as they were) - shown in the list.
EXISTING: tuple[tuple[str, str], ...] = (
    ("Ctrl+I", "Item Search"),
    ("F11", "Job History"),
    ("F12", "All reports (More…)"),
    ("Ctrl+F", "Search the menu"),
    ("Ctrl+K", "This list of shortcut keys"),
    ("Enter", "In a name box: take the highlighted name and go on"),
    ("Up / Down", "In a name box: move in the List of …"),
    ("Esc", "Close a pop-up window"),
)


def bind(button: QAbstractButton, label: str | None = None) -> None:
    """Give a screen button its keys (by its text) and say so on its tooltip."""
    keys = BUTTONS.get((label or button.text()).replace("&", "").strip())
    if not keys:
        return
    # A QShortcut per key (a button's own setShortcut misses Alt+letter on
    # the Mac); a hidden or disabled button is never pressed.
    for extra in keys:
        QShortcut(QKeySequence(extra), button,
                  activated=lambda b=button: b.click() if b.isEnabled() and b.isVisible()
                  else None)
    tip = button.toolTip()
    shown = " / ".join(keys)
    button.setToolTip(f"{tip}  ({shown})" if tip else shown)


def install_global(window, open_by_key) -> None:
    """The F8 / F9 / Ctrl+Shift keys and Ctrl+K on the main window."""
    for keys, _label, menu_key in GLOBAL:
        QShortcut(QKeySequence(keys), window, activated=lambda k=menu_key: open_by_key(k))
    QShortcut(QKeySequence("Ctrl+K"), window, activated=lambda: ShortcutKeysDialog(window).exec())


class ShortcutKeysDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Shortcut Keys")
        self.resize(520, 620)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Shortcut keys</b> — as in Tally: the daily screens from "
                             "anywhere, and the buttons on every voucher screen."))
        rows: list[tuple[str, str]] = [("", "OPEN A SCREEN (from anywhere)")]
        rows += [(k, label) for k, label, _m in GLOBAL]
        rows += [("", ""), ("", "ON A VOUCHER SCREEN")]
        seen = set()
        for text, keys in BUTTONS.items():
            if text == "+ New":
                continue
            if keys not in seen or text:
                rows.append((" / ".join(keys), text))
            seen.add(keys)
        rows += [("", ""), ("", "EVERYWHERE")]
        rows += list(EXISTING)
        t = QTableWidget(len(rows), 2)
        t.setHorizontalHeaderLabels(["Keys", "Does"])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for r, (k, label) in enumerate(rows):
            a, b = QTableWidgetItem(k), QTableWidgetItem(label)
            if not k and label:
                f = b.font()
                f.setBold(True)
                b.setFont(f)
            t.setItem(r, 0, a)
            t.setItem(r, 1, b)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(t, 1)
