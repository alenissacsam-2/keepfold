"""Facts read off a page: its day, its source app, its conversation line, the filing numbers.

Pure functions over a page's fields and body, shared by the file pass, the dashboard's chat ring
and the hub rebuild."""

from __future__ import annotations

import re
from functools import lru_cache

from .consts import CHATS, CODING, DAY_RE, FILING, FLOOR, MARGIN, TL_RE

__all__ = (
    "alias",
    "_timeline",
    "page_date",
    "page_source",
    "chat_app",
    "filing",
    "conv_line",
    "_links",
)


def alias(s: str, n: int = 80) -> str:
    """Link text must not contain [ ] |."""
    return " ".join(str(s).translate(str.maketrans("[]|", "()/")).split())[:n]


@lru_cache(maxsize=1 << 15)  # the app's home asks for the same unchanged bodies on every build
def _timeline(body: str) -> str:
    m = TL_RE.search(body)
    return m.group(0) if m else ""


def page_date(id: str, fields, body: str) -> str:
    """`date`, else `Date:` on the Timeline line, else a day in the id; '' without one. Only a
    real calendar day counts: an id like "ticket-1234-56-78" is undated."""
    from datetime import date

    d = fields.get("date")
    m = re.search(r"Date: (\d{4}-\d{2}-\d{2})", _timeline(body))
    for day in (
        str(d)[:10] if d and DAY_RE.match(str(d)) else "",
        m.group(1) if m else "",
        *DAY_RE.findall(id),
    ):
        try:
            return date.fromisoformat(day).isoformat()
        except ValueError:
            continue
    return ""


def page_source(body: str) -> str:
    """`Source:` on an imported chat page's Timeline line ('' without one)."""
    m = re.search(r"Source: ([^·\r\n]+?)\s*(?:·|$)", _timeline(body))
    return m.group(1) if m else ""


def chat_app(kind: str, body: str) -> str | None:
    """ "coding" for a coding-agent session, "chat" for another chat app's page (CHATS), else
    None: the one rule the file pass and the dashboard's ring share."""
    src = page_source(body).lower() if kind == "resource" else ""
    return "coding" if src in CODING else "chat" if src in CHATS else None


def filing(embed) -> tuple[float, float]:
    """(floor, margin) for head vectors made by `embed` (FILING by its `model`)."""
    return FILING.get(getattr(embed, "model", None), (FLOOR, MARGIN))


def conv_line(id: str, title: str, date: str, source: str) -> str:
    """A hub's conversation line for a page: day, source and a link."""
    return "- " + " · ".join(x for x in (date, source, f"[[{id}|{alias(title)}]]") if x)


def _links(line: str, id: str) -> bool:
    return re.search(r"\[\[" + re.escape(id) + r"[|#^\]]", line) is not None
