"""A project page's open `## Done when` items as one line for its Related entry.

Part of `keepfold.prime`. The prime hook calls `done_when` too, so this module imports nothing
heavy.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from keepfold.vault import HEADING_RE, UNCHECKED_RE

__all__ = [
    "DONE_HEAD",
    "DONE_MAX",
    "DONE_ITEM",
    "_DONE_LINK",
    "done_when",
]

DONE_HEAD, DONE_MAX, DONE_ITEM = "Done when", 3, 60
_DONE_LINK = re.compile(  # an image goes; a link or wikilink keeps its text
    r"!\[[^\]]*\]\([^)]*\)|!?\[\[([^\]|]*\|)?([^\]]*)\]\]|\[([^\]]*)\]\([^)]*\)"
)


def _item_text(line: str) -> str:
    """An unchecked item as one short line: links and images reduced to their text, cut at
    DONE_ITEM characters. "" when nothing is left."""
    text = _DONE_LINK.sub(lambda k: k.group(2) or k.group(3) or "", UNCHECKED_RE.sub("", line, 1))
    text = " ".join(text.split())
    return text if len(text) <= DONE_ITEM else text[: DONE_ITEM - 1].rstrip() + "…"


def _done_items(body: str) -> Iterator[str]:
    """The unchecked item lines under the body's `## Done when` heading, up to the next heading
    of the same or a higher level."""
    level = 0  # the Done when heading's, 0 until it is found
    for ln in body.splitlines():
        if m := HEADING_RE.match(ln):
            if level and len(m.group(1)) <= level:
                return
            if not level and m.group(2) == DONE_HEAD:
                level = len(m.group(1))
        elif level and UNCHECKED_RE.match(ln):
            yield ln


def done_when(body: str) -> str:
    """A project page's open `## Done when` items as one indented line for its Related entry:
    `  Done when, still open: a; b; c`, at most DONE_MAX items of DONE_ITEM chars (links and
    images reduced to their text, so no item names a page), "; and N more" after them; "" when
    the section has no open item. Note text: the caller serves it inside its untrusted_note."""
    open_ = [text for ln in _done_items(body) if (text := _item_text(ln))]
    if not open_:
        return ""
    more_ = len(open_) - DONE_MAX
    return (
        f"  {DONE_HEAD}, still open: "
        + "; ".join(open_[:DONE_MAX])
        + (f"; and {more_} more" if more_ > 0 else "")
    )
