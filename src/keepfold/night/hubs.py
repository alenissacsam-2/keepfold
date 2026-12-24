"""The night's hub proposals: course tracks and concepts that sit under no topic.

`plan` is pure: for each track or concept page of the index that is filed under no hub, the hub
whose title words it shares most (at least MATCH of the hub's words, a page with no such hub is
left out). `run` makes ONE Review card holding up to ROWS of them as {page: hub} (type
`hub_pages`, night.proposals.make_tidy), each page cited by its title; Create files them with
the same write keepfold_patch op=set_topics does (night.tidy). Nothing is written before the
click, a card the owner dismissed never comes back, and night.tidy.room caps the cards."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from keepfold import topics
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.night import proposals, tidy
from keepfold.textnorm import WORD_RE

KINDS = ("track", "concept")
MATCH = 0.6  # the share of a hub's title words a page's title must hold
ROWS = 30  # pages on one card


def _words(title: str) -> set[str]:
    return {w for w in WORD_RE.findall(title.casefold()) if len(w) > 2}


def plan(idx, t: topics.Tree) -> dict[str, str]:
    """{page: hub} for the unfiled track and concept pages that fit a hub (module docstring)."""
    hubs = {h: w for h in sorted(t.parent) if (w := _words(str(t.title.get(h) or "")))}
    out: dict[str, str] = {}
    for page, n in sorted(idx._notes.items()):
        if n["kind"] not in KINDS or topics.page_hubs(n, t.parent):
            continue
        mine = _words(str(n["title"]))
        fit = [(len(mine & w) / len(w), h) for h, w in hubs.items() if mine & w]
        best = max(fit, key=lambda x: (x[0], x[1]), default=None)
        if best and best[0] >= MATCH:
            out[page] = best[1]
    return out


def run(vault, *, now: datetime | None = None, until: float | None = None, guard=None) -> Counter:
    """One tick: one hub card for the pages `plan` finds, when `tidy.room` allows. Counts
    {unfiled, proposed}."""
    from contextlib import nullcontext

    idx = Index(vault, Catalog.load(vault))
    t = topics.tree(idx)
    rows = dict(list(plan(idx, t).items())[:ROWS])
    out: Counter = Counter(unfiled=len(rows))
    if not rows or tidy.room(vault, now) <= 0:
        return out
    titles = {p: str(idx._notes[p]["title"]) for p in rows}
    with guard or nullcontext():
        made = proposals.make_tidy(
            vault,
            "hub_pages",
            [f"{p}>{h}" for p, h in sorted(rows.items())],
            sources=sorted(rows),
            quotes=[titles[p] for p in sorted(rows)],
            before="; ".join(f"{titles[p]}: no topic" for p in sorted(rows)),
            after="; ".join(f"{titles[p]} under {t.title[h]}" for p, h in sorted(rows.items())),
            why=f"{len(rows)} pages fit a topic by name",
            extra={"rows": rows},
            now=now,
        )
    out["proposed"] = made is not None
    return out
