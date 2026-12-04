"""Pick boxes by keyboard (1 Dec call): type, Up / Down walk the List of ...
beside the box, Enter takes the highlighted name - no mouse.

    python tests/list_keyboard.py
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QVBoxLayout

app = QApplication([])
from diagold.ui import manual_input, side_list
manual_input.install(app)
side_list.install(app)

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


def spin(n=15):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.02)


d = QDialog()
d.resize(700, 400)
lay = QVBoxLayout(d)
box = QComboBox()
for name in ("POLKI 10", "POLKI 12-14", "POLKI 14-16", "DIA. MIX", "EMERALD 6*4"):
    box.addItem(name)
lay.addWidget(box)
other = QLineEdit()
lay.addWidget(other)
d.show()
spin()
box.lineEdit().setFocus()
spin()
le = box.lineEdit()
le.clear()
QTest.keyClicks(le, "polki")
spin()
fl = side_list.floating_for(d, make=False)
check("list shows beside the box", fl is not None and fl.isVisible(), True)
check("three polki listed", fl.list.count() if fl else 0, 3)
# 4 Dec video: typing already highlights the first match ...
check("typing highlights the first match", fl.list.currentRow(), 0)
# ... and Down goes on from it.
QTest.keyClick(le, Qt.Key.Key_Down)
spin()
check("highlight on the 2nd name", fl.list.currentItem().text(), fl.list.item(1).text())
QTest.keyClick(le, Qt.Key.Key_Return)
spin()
check("Enter takes the highlighted name", box.currentText(), fl.list.item(1).text()
      if fl.list.count() > 1 else "?")
picked = box.currentText()
check("not the first one", picked != "POLKI 10", True)

# Typing again starts from the first name; Enter without arrows = first (legacy)
le.clear()
QTest.keyClicks(le, "dia")
spin()
QTest.keyClick(le, Qt.Key.Key_Return)
spin()
check("Enter alone takes the first listed", box.currentText(), "DIA. MIX")

# Up never goes above the first
le.clear()
QTest.keyClicks(le, "e")
spin()
QTest.keyClick(le, Qt.Key.Key_Up)
QTest.keyClick(le, Qt.Key.Key_Up)
spin()
check("Up stops at the top", fl.list.currentRow(), 0)
check("arrows never change the box by themselves", box.currentText().lower(), "e")

# A whole name typed comes first even when shorter names start the same way.
le.clear()
QTest.keyClicks(le, picked)
spin()
check("exact name first", fl.list.item(0).text(), picked)

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}", flush=True)
# The box holds "e" (no entry): closing the window would ask about it - leave
# without tearing the windows down.
os._exit(1 if fails else 0)
