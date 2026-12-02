"""Software Update (client's list 1 Dec, item 8): version compare and the
swap script - no network.

    python tests/updater_check.py
"""
import sys
from pathlib import PureWindowsPath
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagold.services import updater as U

fails, passes = [], 0


def check(label, got, want):
    global passes
    if got == want:
        passes += 1
        print("  PASS", label, got)
    else:
        fails.append(label)
        print("  FAIL", label, got, f"(want {want})")


check("newer patch", U.is_newer("v0.14.3", "0.14.2"), True)
check("same", U.is_newer("v0.14.2", "0.14.2"), False)
check("0.14.10 > 0.14.9 (not text order)", U.is_newer("v0.14.10", "0.14.9"), True)
check("older", U.is_newer("v0.9.9", "0.14.2"), False)
bat = U.updater_script(Path("/tmp/new"), PureWindowsPath(r"C:\DiaGoldCRM"), 4321)
check("waits for this app to close", 'PID eq 4321' in bat, True)
check("never copies server.ini / backup.bat", "/XF server.ini backup.bat" in bat, True)
check("starts the app again", r'start "" "C:\DiaGoldCRM\DiaGoldCRM.exe"' in bat, True)
check("stops on a copy failure", "if errorlevel 8" in bat, True)
check("Windows line ends", bat.count("\r\n") >= 9, True)
check("not installable from source", U.can_install(), False)

print(f"\nPASSED {passes}  FAILED {len(fails)}: {', '.join(fails) or 'none'}")
sys.exit(1 if fails else 0)
