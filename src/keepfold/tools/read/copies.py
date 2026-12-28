"""Near copies in a result list: pages that say the same thing (an import and its re-import, a
chat saved twice) show once, the newest, with a "+N copies" count. Used by keepfold_recall and
prime's Related."""

from __future__ import annotations

from collections.abc import Mapping

from keepfold.textnorm import WORD_RE
from keepfold.topics import page_date

SAME = 0.8  # word overlap that makes two pages one: Jaccard of title + first BODY_CHARS
BODY_CHARS = 200


def _opening(body: str) -> str:
    """The first BODY_CHARS of the body without its headings and `Timeline:` line: the header an
    import puts on every chat would make all chats look alike."""
    text = "\n".join(ln for ln in body.splitlines() if not ln.startswith(("#", "Timeline:")))
    return text.strip()[:BODY_CHARS]


def _words(n: dict) -> frozenset[str]:
    return frozenset(WORD_RE.findall(f"{n['title']} {_opening(n['body'])}".lower()))


def _same(a: dict, b: dict, wa: frozenset[str], wb: frozenset[str]) -> bool:
    """Same kind, and the same whole body or a title plus opening that share SAME of their words."""
    if a["kind"] != b["kind"]:
        return False
    if a["body"] == b["body"]:
        return True
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= SAME


def _day(h: dict, notes: Mapping[str, dict]) -> str:
    n = notes[h["id"]]
    return page_date(h["id"], n["fields"], n["body"])


def note(h: dict) -> str:
    """` (+1 copy)` for a hit that stands for others, else ''."""
    n = h.get("copies", 0)
    return f" (+{n} cop{'y' if n == 1 else 'ies'})" if n else ""


def _groups(hits: list[dict], notes: Mapping[str, dict]) -> list[list[dict]]:
    """`hits` in rank order, grouped: a hit joins the first group whose first page it copies. A
    hit of a page the index lacks, or a me/ page (a fact line the user wrote), stands alone."""
    groups: list[list[dict]] = []
    firsts: list[tuple[dict, frozenset[str]] | None] = []  # a group's first page and its words
    for h in hits:
        n = notes.get(h["id"])
        w = _words(n) if n and n["kind"] != "me" else None
        at = next(
            (
                k
                for k, f in enumerate(firsts)
                if f and n and w is not None and _same(f[0], n, f[1], w)
            ),
            None,
        )
        if at is None:
            groups.append([h])
            firsts.append((n, w) if n and w is not None else None)
        else:
            groups[at].append(h)
    return groups


def _newest(group: list[dict], notes: Mapping[str, dict], tag: bool) -> dict:
    """The newest page of a group (the best-ranked of equals), with its `copies` count."""
    top = {**max(group, key=lambda h: _day(h, notes)), "copies": len(group) - 1}
    if tag:
        top["summary"] = (top.get("summary") or top["title"]) + note(top)
    return top


def collapse(hits: list[dict], notes: Mapping[str, dict], tag: bool = False) -> list[dict]:
    """`hits` with each near-copy group cut to its newest page, at the place of the group's
    best-ranked page. The kept hit gets `copies`, the number cut; with `tag` its summary (else its
    title) also ends in that count, for a caller that prints only that."""
    return [g[0] if len(g) == 1 else _newest(g, notes, tag) for g in _groups(hits, notes)]
