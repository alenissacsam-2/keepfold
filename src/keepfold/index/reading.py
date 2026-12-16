"""Small text helpers for hits and reads: previews, offsets, the cut-off tail."""

from __future__ import annotations

import re
import unicodedata

from keepfold.vault import HEADING_RE, VaultError

from . import consts
from .consts import SNIP_MARK


def _preview(body: str) -> str:
    return " ".join(ln for ln in body.splitlines() if not HEADING_RE.match(ln))


def _offset(body: str, at) -> int:
    """RR-12: where `at` starts in a note body: an offset (an int or digits, moved back to
    its line start when that is under WINDOW_MIN back) or a heading's text (with or without #s,
    any case)."""
    if isinstance(at, int) or str(at).strip().isdigit():
        off = max(0, min(len(body), int(at)))
        start = body.rfind("\n", 0, off) + 1
        # a next_at cut mid-line is at least a window past its line start: snapping back
        # to it would re-read the same text forever (audit 21 Nov C5)
        return start if off - start < consts.WINDOW_MIN else off
    want = str(at).lstrip("#").strip().casefold()
    pos = 0
    for line in body.splitlines(keepends=True):
        m = HEADING_RE.match(line.rstrip("\r\n"))
        if m and m.group(2).casefold() == want:
            return pos
        pos += len(line)
    raise VaultError(
        "invalid_argument",
        f"Heading '{str(at)[:80]}' is not in the note; pass an existing heading or an offset.",
    )


def _rest(body: str, cut: int) -> str:
    """RR-12: the end of a read cut at `cut`: how much is left and the rest's headings."""
    heads = [ln.strip() for ln in body[cut:].splitlines() if HEADING_RE.match(ln)]
    more = len(body.rstrip()) - cut
    return f"\n[truncated: {more:,} more characters" + (
        "; the rest's headings:]\n"
        + "\n".join(heads[: consts.OUTLINE])
        + (
            f"\n(+{len(heads) - consts.OUTLINE} more headings)"
            if len(heads) > consts.OUTLINE
            else ""
        )
        if heads
        else "]"
    )


def _shown(snippet: str, summary, query: str) -> str:
    """A raw `SNIP` as a hit shows it. A snippet with no marked word is a body cut with no match:
    when the summary holds a query word (the page was found by it), show the summary instead."""
    if (
        snippet
        and SNIP_MARK not in snippet
        and summary
        and any(w.casefold() in str(summary).casefold() for w in re.findall(r"\w+", query))
    ):
        snippet = str(summary)
    return snippet.replace(SNIP_MARK, "").replace("\x02", "")


def _one_line(text: str, n: int = consts.SNIPPET) -> str:
    s = " ".join(text.split())
    if len(s) <= n:
        return s
    k = n - 1  # never inside a letter: dropping a vowel sign or a virama's partner shows another
    while k and (
        unicodedata.category(s[k])[0] == "M"
        or unicodedata.combining(s[k - 1]) == 9
        or "‌" <= s[k] <= "‍"
        or "‌" <= s[k - 1] <= "‍"
    ):
        k -= 1
    return s[:k] + "…"


__all__ = (
    "_preview",
    "_offset",
    "_rest",
    "_shown",
    "_one_line",
)
