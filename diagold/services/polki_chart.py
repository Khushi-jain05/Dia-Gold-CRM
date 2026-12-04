"""Dia Gold's polki weight chart (their POLKI WEIGHT.xlsx, 4 Dec 2026): the
standard weight of one polki of each chalni (sieve) size, in carats.

The Polki Avg Weight Chart report puts the weight per piece actually bought /
issued beside it. A Stone SKU's own Wt/Pcs, when filled in, still wins.

The chart is kept in Tools > Option (Stone: Polki weight chart) as
"size=weight; size=weight; ..."; a weight may be a range (0.45-0.49) or open
(1.50+). Blank there = the chart below.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

SETTING = "stone.polki_chart"

# As in their Excel, in its order.
DEFAULT_TEXT = (
    "6-8=0.03; 8-10=0.04; 10-12=0.06; 12-14=0.07; 14-16=0.08; 16-18=0.09; 18-20=0.10; "
    "20-22=0.13; 22-24=0.16; 24-26=0.19; 26-28=0.22; 28-30=0.25; 30-32=0.27; 32-34=0.30; "
    "34-36=0.32; 36-38=0.34; 38-40=0.38; 40-45=0.40; 45-50=0.45-0.49; 50-55=0.50-0.55; "
    "KILWAS (0.70)=0.65-0.70; KILWAS (0.80)=0.80; KILWAS (0.90)=0.90; KILWAS (1.0)=1.00; "
    "KILWAS (1.10)=1.10; KILWAS (1.20)=1.20; KILWAS (1.30)=1.30; KILWAS (1.40)=1.40; "
    "KILWAS (1.50)=1.50; KILWAS (1.50)+=1.50+"
)


@dataclass(frozen=True)
class Standard:
    size: str                  # as the chart writes it
    lo: Decimal
    hi: Decimal | None         # None: open ("1.50+"); == lo: one weight
    order: int

    @property
    def text(self) -> str:
        if self.hi is None:
            return f"{self.lo:.2f}+"
        return f"{self.lo:.2f}" if self.hi == self.lo else f"{self.lo:.2f}-{self.hi:.2f}"

    def diff_pct(self, avg: Decimal | None) -> Decimal | None:
        """How far an average is outside the chart, in % (0 inside a range)."""
        if avg is None or not self.lo:
            return None
        if avg < self.lo:
            ref = self.lo
        elif self.hi is not None and avg > self.hi:
            ref = self.hi
        else:
            return Decimal("0.00")
        return ((avg - ref) / ref * 100).quantize(Decimal("0.01"))


def key(text: str) -> str | None:
    """A size, an SKU code or a chart row reduced to one form, so 'POLKI 10-12',
    '10 - 12', 'KILWAS (1.0)' and 'POLKI KILWAS (1.00)' meet their chart row."""
    t = (text or "").upper()
    m = re.search(r"KILWAS\s*\(\s*(\d*\.?\d+)\s*\)\s*(\+?)", t)
    if m:
        return f"KILWAS {Decimal(m.group(1)):.2f}{m.group(2)}"
    if "KILWAS" in t or re.search(r"\bLB\b", t):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", t)
    if m:
        return f"{Decimal(m.group(1)).normalize()}-{Decimal(m.group(2)).normalize()}"
    return None


def _weight(text: str) -> tuple[Decimal, Decimal | None]:
    t = text.strip()
    try:
        if t.endswith("+"):
            return Decimal(t[:-1]), None
        if "-" in t:
            a, b = t.split("-", 1)
            return Decimal(a), Decimal(b)
        v = Decimal(t)
        return v, v
    except InvalidOperation as exc:
        raise ValueError(f"'{text}' is not a weight") from exc


def parse(text: str) -> dict[str, Standard]:
    out: dict[str, Standard] = {}
    for n, part in enumerate(p for p in re.split(r"[;\n]+", text or "") if p.strip()):
        if "=" not in part:
            raise ValueError(f"'{part.strip()}' needs size=weight")
        size, wt = part.rsplit("=", 1)
        k = key(size)
        if k is None:
            raise ValueError(f"'{size.strip()}' is not a chalni size or KILWAS (x)")
        lo, hi = _weight(wt)
        out[k] = Standard(size.strip(), lo, hi, n)
    return out


def chart(session=None) -> dict[str, Standard]:
    """The chart in use: Tools > Option, else their Excel's."""
    from diagold.services import settings
    text = (settings.opt(SETTING, session) or "").strip()
    if text:
        try:
            return parse(text)
        except ValueError:
            pass                      # a broken setting never stops the report
    return parse(DEFAULT_TEXT)


def standard_for(chart_: dict[str, Standard], *names: str) -> Standard | None:
    for n in names:
        k = key(n)
        if k and k in chart_:
            return chart_[k]
    return None
