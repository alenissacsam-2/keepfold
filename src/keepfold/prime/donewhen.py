"""A project page's open `## Done when` items as one line."""

from __future__ import annotations

import re

from keepfold.vault import (
    HEADING_RE,
    UNCHECKED_RE,
)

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


def done_when(body: str) -> str:
    """A project page's open `## Done when` items as one indented line for its Related entry
    (DONEW): `  Done when, still open: a; b; c`, at most DONE_MAX items of DONE_ITEM chars (links
    and images reduced to their text, so no item names a page), "; and N more" after them; ""
    when the section has no open item. Note text: the caller serves it inside its untrusted_note.
    The hook calls this too, so it imports nothing heavy."""
    open_, level = [], 0  # level: the Done when heading's, 0 until it is found
    for ln in body.splitlines():
        if m := HEADING_RE.match(ln):
            if level and len(m.group(1)) <= level:
                break
            if not level and m.group(2) == DONE_HEAD:
                level = len(m.group(1))
        elif level and UNCHECKED_RE.match(ln):
            text = _DONE_LINK.sub(
                lambda k: k.group(2) or k.group(3) or "", UNCHECKED_RE.sub("", ln, 1)
            )
            if text := " ".join(text.split()):
                open_.append(
                    text if len(text) <= DONE_ITEM else text[: DONE_ITEM - 1].rstrip() + "…"
                )
    if not open_:
        return ""
    more_ = len(open_) - DONE_MAX
    return (
        f"  {DONE_HEAD}, still open: "
        + "; ".join(open_[:DONE_MAX])
        + (f"; and {more_} more" if more_ > 0 else "")
    )
