"""The goal evidence board: for each live `## Now` line of me/goals.md, what moved it in the last
two weeks. A pure fold at read time over the events and the pages the line links to
(`[[id]]`); nothing is stored, nothing is scored (no percentage, no verdict). A goal that links
no page says so rather than guessing."""

from __future__ import annotations

import re
from datetime import date, timedelta

from keepfold import claims
from keepfold.render import plain

WINDOW_DAYS = 14
LINK = re.compile(r"\[\[([^\]|#^]+)")


def _ids(e: dict, p: dict) -> list[str]:
    """The page ids an event names: a touch's `ids`, else its object (or concept)."""
    if isinstance(p.get("ids"), list):
        return [i for i in p["ids"] if isinstance(i, str)]
    o = e.get("object")
    one = o.split(":", 1)[1] if isinstance(o, str) and ":" in o else p.get("concept")
    return [one] if isinstance(one, str) and one else []


def _kind(e: dict, p: dict) -> str | None:
    """What a live event counts as: touched, taught, passed (a correct answer) or step (a plan
    step ticked), else None."""
    k = e.get("kind")
    if k == "log" and p.get("kind") == "touch":
        return "touched"
    if k == "taught":
        return "taught"
    if k == "grade" and e.get("verdict") == "correct":
        return "passed"
    c = p.get("change")
    if k == "change" and isinstance(c, dict) and c.get("op") == "check_item":
        return "step"
    return None


def moves(events) -> list[tuple[str, str, str]]:
    """[(day, kind, page id)] for the events that count as study or progress on a page. The
    caller passes live events (voided ones out)."""
    out = []
    for e in events:
        p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        kind, day = _kind(e, p), str(e.get("day") or "")
        if kind and day:
            ci = p.get("change", {}).get("id") if kind == "step" else None
            out += [(day, kind, i) for i in ([ci] if ci else _ids(e, p))]
    return out


def since(today: str, days: int = WINDOW_DAYS) -> str:
    """The first day of the window of `days` days ending `today`."""
    return (date.fromisoformat(today) - timedelta(days=days - 1)).isoformat()


def board(goals_text: str, events, today: str) -> list[dict]:
    """[{id, text, links, notes: [{id, n}], kinds: {kind: n}, last}] per live `## Now` line:
    `notes` and `kinds` count the window's moves on its linked pages, `last` is the newest
    day of any move on them (None: never). `events` are live events."""
    seen, start = moves(events), since(today)
    out = []
    for r in claims.parse("goals", goals_text):
        if (
            r["section"].lower() != "now"
            or r["status"] != "live"
            or claims.expired(r["text"], today)
        ):
            continue
        links = list(dict.fromkeys(m.strip() for m in LINK.findall(r["text"])))
        mine = [m for m in seen if m[2] in links]
        win = [m for m in mine if start <= m[0] <= today]
        notes, kinds = {}, {}
        for _, kind, i in win:
            notes[i] = notes.get(i, 0) + 1
            kinds[kind] = kinds.get(kind, 0) + 1
        out.append(
            {
                "id": r["id"],
                "text": plain(r["text"], 160),
                "links": links,
                "notes": [{"id": i, "n": n} for i, n in sorted(notes.items(), key=lambda x: -x[1])],
                "kinds": kinds,
                "last": max((m[0] for m in mine), default=None),
            }
        )
    return out
