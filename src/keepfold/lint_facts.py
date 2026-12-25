"""Two lint checks on what a note says, kept out of lint.py: a fast-changing fact (a price, a
version, "currently", "latest") with no date beside it, and a `series` field with a gap
(lecture 1 and 3 of 12, no 2). Read-only; pure functions of the note's body and fields."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable

from keepfold.render import plain

# `series: "Operating systems, 3 of 12"`: a name, the number of this note, the total
SERIES_RE = re.compile(r"^(?P<name>[^,\n]{1,60}), (?P<n>\d{1,3}) of (?P<total>\d{1,3})$")
KINDS = ("note", "resource")  # the pages the user writes; both checks read only these

_FAST = re.compile(
    r"\b(?:currently|latest|right now|at the moment)\b|[₹$€£]\s?\d|\bv\d+\.\d+|\bversion\s+v?\d",
    re.IGNORECASE,
)
# any year, an ISO day, a month name with a day or "as of": the fact says when it held
_DATED = re.compile(
    r"\b(?:19|20)\d\d\b|\bas of\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d",
    re.IGNORECASE,
)
_FENCE = re.compile(r"```.*?```", re.DOTALL)


def undated_fact(body: str) -> str | None:
    """The first line of `body` (code fences left out) that holds a number and a fast-changing
    fact but no date, cut to 60 characters; None when every such line says when it held."""
    for line in _FENCE.sub("", body).splitlines():
        if re.search(r"\d", line) and _FAST.search(line) and not _DATED.search(line):
            return plain(line.strip(), 60)
    return None


def series_parts(value) -> tuple[str, int, int] | None:
    """(name, n, total) of a `series` value, None when it is not `<name>, N of M` with
    1 <= N <= M."""
    m = SERIES_RE.match(value) if isinstance(value, str) else None
    if not m or not 1 <= int(m["n"]) <= int(m["total"]):
        return None
    return m["name"].strip(), int(m["n"]), int(m["total"])


def series_gaps(notes: Iterable) -> list[tuple[str, str]]:
    """(page id, detail) for each series with a number missing below its highest held one,
    the page being the first held. A part above the last held number is not a gap yet."""
    held: dict[str, dict[int, str]] = defaultdict(dict)
    names: dict[str, str] = {}
    for n in notes:
        if n.kind in KINDS and (p := series_parts(n.fields.get("series"))):
            key = p[0].casefold()
            names.setdefault(key, p[0])
            held[key].setdefault(p[1], n.id)
    out = []
    for key, parts in held.items():
        missing = [i for i in range(1, max(parts)) if i not in parts]
        if missing:
            first = parts[min(parts)]
            out.append((first, f"{names[key]}: part {', '.join(map(str, missing))} is missing"))
    return out
