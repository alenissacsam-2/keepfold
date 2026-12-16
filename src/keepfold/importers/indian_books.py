"""What the Tally and GST importers share: GSTIN validation, and exact amounts as Decimals
(never floats) shown with Indian digit grouping.
"""

from __future__ import annotations

import re
from decimal import Decimal

__all__ = [
    "_GSTIN",
    "_B36",
    "valid_gstin",
    "_inr",
    "_dec",
    "_num",
]


_GSTIN = re.compile(r"(?:0[1-9]|[12]\d|3[0-8]|97|99)[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]")


_B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def valid_gstin(s: str) -> bool:
    """15 characters: state code (01-38, 97, 99), a PAN-shaped middle, entity, Z, and the
    check character (GSTN's base-36 weighted sum)."""
    if not isinstance(s, str) or not _GSTIN.fullmatch(s):
        return False
    tot = 0
    for i, c in enumerate(s[:14]):
        v = _B36.index(c) * (1 + i % 2)
        tot += v // 36 + v % 36
    return _B36[(36 - tot % 36) % 36] == s[14]


def _inr(d) -> str:
    """A Decimal with two places and Indian digit grouping (12,34,567.80); sign kept."""
    d = Decimal(d).quantize(Decimal("0.01"))
    whole, frac = f"{abs(d):.2f}".split(".")
    if len(whole) > 3:
        head = whole[:-3]
        head = ",".join(reversed([head[max(i - 2, 0) : i] for i in range(len(head), 0, -2)]))
        whole = f"{head},{whole[-3:]}"
    return f"{'-' if d < 0 else ''}{whole}.{frac}"


def _dec(v) -> Decimal | None:
    """A Decimal from an export value (never a float); None if it is not a number. Tally writes
    `-1,200.50 Dr` in some reports: grouping commas and a Dr/Cr word are read, not trusted."""
    s = re.sub(r"[ ,]|(?:Dr|Cr)$", "", str(v).strip(), flags=re.IGNORECASE)
    return Decimal(s) if re.fullmatch(r"[+-]?\d{1,18}(?:\.\d{1,6})?", s) else None  # no 1e999999


def _num(v) -> Decimal:
    return _dec(v) or Decimal(0) if v is not None else Decimal(0)
