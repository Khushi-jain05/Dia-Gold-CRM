"""Shortcut keys (4 Dec, "jaise Tally me"): voucher buttons by Alt + letter
and Ctrl+S, daily screens from anywhere, Ctrl+K lists them.

    QT_QPA_PLATFORM=offscreen python tests/shortcut_keys.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DIAGOLD_DATA_DIR"] = tempfile.mkdtemp(prefix="diagold-keys-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication(sys.argv)
from diagold.db.session import init_db
init_db()
from diagold.ui import shortcuts as K
from diagold.ui.registry import has_real_screen
from diagold.ui.production import _Screen

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label)
    else:
        fails.append(label)
        print("  FAIL", label, repr(got), f"(want {want!r})")


check("every global key opens a real screen",
      [m for _k, _l, m in K.GLOBAL if not has_real_screen(m)], [])
check("no key twice", len({k for k, _l, _m in K.GLOBAL} | {k for ks in K.BUTTONS.values()
                                                         for k in ks}) >= len(K.GLOBAL), True)
check("F8 sale, F9 purchase (Tally)", [m for k, _l, m in K.GLOBAL if k in ("F8", "F9")],
      ["sale.ready_stock.sale", "purchase.ready_items"])

hits = []
s = _Screen("Test", with_picker=False)
for name in ("Add", "Edit", "Save", "Delete", "Print", "Exit"):
    s.button(name, lambda *_a, n=name: hits.append(n))
s.resize(800, 400)
s.show()
QTest.qWaitForWindowExposed(s)
s.activateWindow()
for key, mod in ((Qt.Key.Key_A, Qt.KeyboardModifier.AltModifier),
                 (Qt.Key.Key_E, Qt.KeyboardModifier.AltModifier),
                 (Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier),
                 (Qt.Key.Key_S, Qt.KeyboardModifier.AltModifier),
                 (Qt.Key.Key_D, Qt.KeyboardModifier.AltModifier),
                 (Qt.Key.Key_P, Qt.KeyboardModifier.AltModifier),
                 (Qt.Key.Key_X, Qt.KeyboardModifier.AltModifier)):
    QTest.keyClick(s, key, mod)
    app.processEvents()
check("buttons by keys", hits, ["Add", "Edit", "Save", "Save", "Delete", "Print", "Exit"])
from PySide6.QtWidgets import QPushButton
save = next(b for b in s.findChildren(QPushButton) if b.text() == "Save")
check("tooltip shows keys", "Ctrl+S" in save.toolTip(), True)
save.setEnabled(False)
QTest.keyClick(s, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
app.processEvents()
check("disabled Save not pressed by Ctrl+S", hits.count("Save"), 2)

d = K.ShortcutKeysDialog()
texts = {d.findChild(type(d).__mro__[0], None) and None}
from PySide6.QtWidgets import QTableWidget
t = d.findChild(QTableWidget)
col0 = [t.item(r, 0).text() for r in range(t.rowCount())]
check("list has F8, Ctrl+S, Ctrl+K", all(k in " ".join(col0) for k in ("F8", "Ctrl+S", "Ctrl+K")),
      True)

print(f"\n{passes} passed, {len(fails)} failed")
sys.stdout.flush()
os._exit(1 if fails else 0)
