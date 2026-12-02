"""Software update from the cloud (client's list, 1 Dec 2026, item 8 "Cloud
update").

Every release is on GitHub with its Windows zip. The app asks GitHub for the
latest release and, when it is newer than this one, an administrator updates
from inside the app - no browser, no WinRAR, no "Yes to All":

1. a backup of the database is taken first (as the manual steps did);
2. the zip is downloaded and unpacked in a temporary folder;
3. a small batch file waits for the app to close, copies the new files over
   the app folder - never server.ini or backup.bat - and starts the app again.

Each PC updates its own folder; the database changes (new columns) happen the
first time the new version opens. Windows packaged app only - on the Mac or
from source it only reports what is available.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from diagold import __version__

REPO = "Khushi-jain05/Dia-Gold-CRM"
ASSET = "DiaGoldCRM-Windows-x64.zip"
KEEP = ("server.ini", "backup.bat")      # the PC's own files, never replaced


@dataclass
class Release:
    tag: str
    name: str
    notes: str
    zip_url: str

    @property
    def version(self) -> str:
        return self.tag.lstrip("vV")


def _ver(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text or "")[:4]) or (0,)


def is_newer(tag: str, current: str = __version__) -> bool:
    return _ver(tag) > _ver(current)


def _ssl():
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def latest(timeout: int = 15) -> Release:
    """The latest release, read from where github.com/<repo>/releases/latest
    leads (…/releases/tag/v0.14.3) - not the API, which allows an office only
    60 questions an hour."""
    req = urllib.request.Request(f"https://github.com/{REPO}/releases/latest", method="HEAD",
                                 headers={"User-Agent": "DiaGoldCRM-updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl()) as r:
            final = r.geturl()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(f"Could not check for updates (internet?): {exc}") from exc
    m = re.search(r"/releases/tag/([^/?#]+)", final)
    if not m:
        raise ConnectionError(f"Could not read the latest version from {final}")
    tag = urllib.parse.unquote(m.group(1))
    return Release(tag, tag, f"https://github.com/{REPO}/releases/tag/{tag}",
                   f"https://github.com/{REPO}/releases/download/{tag}/{ASSET}")


def can_install() -> bool:
    """Only the packaged Windows app replaces itself."""
    return bool(getattr(sys, "frozen", False)) and os.name == "nt"


def app_dir() -> Path:
    return Path(sys.executable).parent


def download(rel: Release, progress=None, timeout: int = 60) -> Path:
    """The release zip, unpacked in a new temporary folder; returns that folder."""
    if not rel.zip_url:
        raise RuntimeError(f"{rel.tag} has no {ASSET}.")
    work = Path(tempfile.mkdtemp(prefix="diagold-update-"))
    zpath = work / ASSET
    req = urllib.request.Request(rel.zip_url, headers={"User-Agent": "DiaGoldCRM-updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl()) as r, \
                open(zpath, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(f"Download stopped (internet?): {exc}") from exc
    new = work / "new"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(new)
    # The zip holds the app folder's contents; a zip with one folder inside is
    # accepted too.
    if not (new / "DiaGoldCRM.exe").exists():
        inner = [p for p in new.iterdir() if p.is_dir() and (p / "DiaGoldCRM.exe").exists()]
        if not inner:
            raise RuntimeError("The downloaded zip has no DiaGoldCRM.exe.")
        new = inner[0]
    for k in KEEP:
        (new / k).unlink(missing_ok=True)
    return new


def updater_script(new: Path, target: Path, pid: int) -> str:
    """The batch file that swaps the files once the app has closed."""
    keep = " ".join(KEEP)
    return "\r\n".join([
        "@echo off",
        "title Dia Gold CRM - updating",
        "echo Updating Dia Gold CRM, please wait...",
        ":wait",
        f'tasklist /FI "PID eq {pid}" | find "{pid}" >nul',
        "if not errorlevel 1 (timeout /t 1 /nobreak >nul & goto wait)",
        f'robocopy "{new}" "{target}" /E /XF {keep} /R:5 /W:2 /NFL /NDL /NJH /NJS >nul',
        "if errorlevel 8 (echo Update failed - files could not be copied. & pause & exit /b 1)",
        f'start "" "{target / "DiaGoldCRM.exe"}"',
        "exit /b 0",
    ]) + "\r\n"


def install(new: Path) -> None:
    """Start the swap and leave - the caller quits the app right after."""
    import subprocess
    bat = new.parent / "update.bat"
    bat.write_text(updater_script(new, app_dir(), os.getpid()), encoding="ascii")
    subprocess.Popen(["cmd", "/c", str(bat)],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
