"""Bar-code tags on the Zebra label printer (client's list 1 Dec, item 6 "Tag
printer"; their video of 3 Dec).

The old software prints a tag the moment a piece comes into ready stock (MFG
Ready Stock Transfer: Save -> Tag List) or later from Item Search -> Tag
Print, picking the printer in the Tag List - Dia Gold's are Zebra ZD421s
shared from two PCs (\\\\Yash\\ZD421, \\\\rohit\\ZD4212). It sends the printer
ZPL, the Zebra's own language, not a printed page - so the CRM does the same.

The tag is their old one (photo of 4 Dec, 100 x 13 mm label): SKU, GR / G
weights, bar code, metal and PR on the left, CS / DIA / POL carats in the
middle, a QR and the Stock No on the right. A ZPL template of its own can be
set in Tools > Option ("Tag: ZPL layout") with {fields} filled per piece, so
the layout can change without a new version.

Sending: Windows' print spooler in RAW mode (winspool, no extra package), the
printer by its Windows name (a shared one as \\\\PC\\Printer). Elsewhere (Mac
testing) the ZPL is saved to a file instead.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

TEMPLATE = "tag.zpl_template"
MODE = "tag.mode"
PRINTER = "opt.printer_name"

DPI = "tag.dpi"

# Dia Gold's tag as the old software prints it (their photo, 4 Dec): a 100 x
# 13 mm rat-tail label, the print on the 48 mm flap -
#   NS-2495                    CS   208.08   [QR]
#   GR: 85.901  G: 41.599      DIA    4.40   [QR]
#   ||||||||||||               POL    9.03   [QR]
#   14KT590    PR 0                           46230
# Positions in mm from the label's top-left, measured on the photo; made into
# printer dots for the printer's dpi (ZD421: 203 or 300).
_LAYOUT_MM = {
    "sku": (3.8, 2.1), "wt": (3.8, 4.1), "bar": (3.8, 6.1), "metal": (3.8, 8.9),
    "pr": (12.8, 8.9), "st_name": 27.2, "st_wt": 33.6, "st_y": (2.1, 4.1, 6.0),
    "qr": (40.3, 1.9), "no": (40.7, 8.9),
}


def default_template(dpi: int = 300) -> str:
    """The standard Dia Gold tag in ZPL for a printer of this dpi."""
    k = (dpi or 300) / 25.4

    def d(mm: float) -> int:
        return round(mm * k)

    L = _LAYOUT_MM
    fo = lambda xy: f"^FO{d(xy[0])},{d(xy[1])}"  # noqa: E731
    font = f"^CF0,{d(1.65)},{d(1.45)}"
    stones = "".join(
        f"^FO{d(L['st_name'])},{d(y)}^FD{{st{i}_name}}^FS^FO{d(L['st_wt'])},{d(y)}^FD{{st{i}_wt}}^FS"
        for i, y in enumerate(L["st_y"], start=1))
    return ("^XA^CI28^LH0,0" + font
            + fo(L["sku"]) + "^FD{sku}^FS"
            + fo(L["wt"]) + "^FDGR: {gross}  G: {net}^FS"
            + fo(L["bar"]) + f"^BY1^BCN,{d(2.1)},N,N,N^FD{{stock_no}}^FS"
            + fo(L["metal"]) + "^FD{metal}^FS"
            + fo(L["pr"]) + "^FDPR {pr}^FS"
            + stones
            + fo(L["qr"]) + f"^BQN,2,{3 if dpi >= 300 else 2}^FDQA,{{stock_no}}^FS"
            + fo(L["no"]) + "^FD{stock_no}^FS"
            + "^PQ{copies}^XZ")


DEFAULT_TEMPLATE = default_template(300)

FIELDS = ("stock_no", "sku", "job_no", "c_ref", "pcs", "gross", "net", "dia", "polki",
          "cs", "stones", "st1_name", "st1_wt", "st2_name", "st2_wt", "st3_name", "st3_wt",
          "price", "price_line", "pr", "tag", "metal", "size", "huid", "copies")
STONE_ROWS = (("CS", "cs"), ("DIA", "dia"), ("POL", "polki"))   # the tag's order


@dataclass
class Tag:
    stock_no: int
    sku: str = ""
    job_no: str = ""
    c_ref: str = ""
    pcs: int = 1
    gross: Any = 0
    net: Any = 0
    price: Any = 0
    tag: str = ""
    metal: str = ""
    size: str = ""
    huid: str = ""
    groups: dict[str, Decimal] = field(default_factory=dict)   # stone group -> carats

    def stone(self, kind: str) -> Decimal:
        """Carats of diamond ("dia"), polki ("polki") or colour stone ("cs")."""
        out = Decimal("0")
        for g, w in self.groups.items():
            u = g.upper()
            k = "polki" if "POL" in u else "dia" if "DIA" in u else "cs"
            if k == kind:
                out += Decimal(str(w or 0))
        return out


def _clean(v: Any) -> str:
    """A value safe inside ^FD: ZPL reads ^ and ~ as commands."""
    return re.sub(r"[\^~\r\n]+", " ", str(v if v is not None else "")).strip()


def _wt(v: Any) -> str:
    return f"{Decimal(str(v or 0)):.3f}"


def _ct(v: Decimal) -> str:
    return f"{v:.2f}"


def fields(tag: Tag, *, price: bool = False, detail: bool = True, copies: int = 1) -> dict:
    dia, polki, cs = tag.stone("dia"), tag.stone("polki"), tag.stone("cs")
    stones = " ".join(f"{n}:{_ct(w)}" for n, w in (("DIA", dia), ("PK", polki), ("CS", cs))
                      if w) if detail else ""
    amount = Decimal(str(tag.price or 0))
    price_txt = f"{amount:,.0f}" if price and amount else ""
    vals = {
        "stock_no": tag.stock_no, "sku": tag.sku, "job_no": tag.job_no, "c_ref": tag.c_ref,
        "pcs": tag.pcs, "gross": _wt(tag.gross), "net": _wt(tag.net),
        "dia": _ct(dia) if dia else "", "polki": _ct(polki) if polki else "",
        "cs": _ct(cs) if cs else "", "stones": stones,
        "price": price_txt, "price_line": f"Tag: {price_txt}" if price_txt else "",
        "tag": tag.tag if price else "", "metal": tag.metal, "size": tag.size,
        "huid": tag.huid, "copies": max(int(copies or 1), 1),
        # PR on the old tag: the tag price when printed, else 0 (their photo).
        "pr": f"{amount:.0f}" if price else "0",
    }
    # The stone rows, only the ones the piece has, one under the other.
    rows = [(n, w) for n, key in STONE_ROWS
            for w in [{"cs": cs, "dia": dia, "polki": polki}[key]] if w] if detail else []
    for i in range(1, 4):
        n, w = rows[i - 1] if i <= len(rows) else ("", None)
        vals[f"st{i}_name"], vals[f"st{i}_wt"] = n, _ct(w) if w is not None else ""
    return {k: _clean(v) for k, v in vals.items()}


class _Blank(dict):
    def __missing__(self, key: str) -> str:        # an unknown {field} prints empty
        return ""


def render(tag: Tag, template: str = "", dpi: int = 300, **opts) -> str:
    """One tag's ZPL (the standard Dia Gold tag when no template is set)."""
    tpl = (template or "").strip() or default_template(dpi)
    # {x} are fields; a literal brace is not ZPL, so a stray one is dropped.
    out = re.sub(r"\{(\w+)\}", lambda m: "\0" + m.group(1) + "\1", tpl)
    out = out.replace("{", "").replace("}", "")
    vals = _Blank(fields(tag, **opts))
    out = re.sub("\0(\\w+)\1", lambda m: str(vals[m.group(1)]), out)
    # Empty text fields would still take their place; drop them.
    return re.sub(r"\^FO\d+,\d+(?:\^(?!F[DSO])[A-Z][A-Z0-9]*[^\^]*)*\^FD\s*\^FS", "", out)


def render_all(tags: list[Tag], template: str = "", dpi: int = 300, **opts) -> str:
    return "\n".join(render(t, template, dpi, **opts) for t in tags)


def can_send() -> bool:
    return os.name == "nt"


def send_raw(printer: str, data: str, job: str = "Dia Gold tags") -> None:
    """The ZPL to a Windows printer, unchanged (the spooler's RAW type)."""
    if not can_send():
        raise OSError("Sending to a printer works on Windows; use Save ZPL here.")
    import ctypes
    from ctypes import wintypes

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR),
                    ("pDatatype", wintypes.LPWSTR)]

    ws = ctypes.WinDLL("winspool.drv", use_last_error=True)
    h = wintypes.HANDLE()
    if not ws.OpenPrinterW(printer, ctypes.byref(h), None):
        raise OSError(f"Printer '{printer}' not found on this PC (Windows error "
                      f"{ctypes.get_last_error()}). Is it added in Windows Printers?")
    try:
        doc = DOC_INFO_1(job, None, "RAW")
        if not ws.StartDocPrinterW(h, 1, ctypes.byref(doc)):
            raise OSError(f"Printer '{printer}' refused the job ({ctypes.get_last_error()}).")
        try:
            ws.StartPagePrinter(h)
            buf = data.encode("utf-8")
            written = wintypes.DWORD()
            ok = ws.WritePrinter(h, buf, len(buf), ctypes.byref(written))
            ws.EndPagePrinter(h)
            if not ok or written.value != len(buf):
                raise OSError(f"Printer '{printer}' took {written.value} of {len(buf)} bytes.")
        finally:
            ws.EndDocPrinter(h)
    finally:
        ws.ClosePrinter(h)


def save(data: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"tags_{datetime.now():%Y%m%d-%H%M%S}.zpl"
    path.write_text(data, encoding="utf-8")
    return path


def printers() -> list[str]:
    """The printers Windows knows on this PC (empty elsewhere)."""
    try:
        from PySide6.QtPrintSupport import QPrinterInfo
        return list(QPrinterInfo.availablePrinterNames())
    except Exception:  # noqa: BLE001 - no Qt print support: type the name
        return []
