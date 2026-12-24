"""Silo Diff: the memory lists of two or three AI apps, side by side. Pure: no vault, no model,
no network, no write. Each list is one pasted memory per line (mem_paste); the result names what
only one app knows, what several know, and the pairs that disagree (a negation or a number
differs, `facts`). Merging is not here: `propose` sends the lines only one app knows to Review,
and nothing changes until a click."""

from __future__ import annotations

import itertools

from keepfold import claims, mem_paste

from . import facts, similarity

__all__ = ("LINES_MAX", "diff", "propose")

LINES_MAX = 300  # per list: the lines are compared pair by pair
TEXT_MAX = 300


def _words(text: str) -> frozenset:
    """The line's content words with the numbers, the polarity words and "do" (does not, did
    not) left out."""
    return frozenset(
        w for w in facts._facts(text)[0] - facts._POLE if not w.isdigit() and w != "do"
    )


def _negated(text: str) -> bool:
    return facts._facts(text)[1]


def _relation(a: str, b: str, close: bool) -> str | None:
    """ "same", "disagree" or None for one line of one app and one of another. `close`: the
    similarity of the two reaches its cut."""
    if claims.norm(a) == claims.norm(b):
        return "same"
    if _words(a) == _words(b):  # the same words: polarity or numbers differ
        return "same" if facts.same_facts(a, b) else "disagree"
    return "same" if close else None


def _rows(lists: dict[str, str]) -> tuple[list[tuple[str, str]], list[str]]:
    """([(tool, line)] of every list, the tools whose list was past LINES_MAX lines)."""
    rows: list[tuple[str, str]] = []
    cut: list[str] = []
    for tool, text in lists.items():
        lines = mem_paste.plain_lines(text, tool)
        if len(lines) > LINES_MAX:
            cut.append(tool)
        rows += [(tool, x[:TEXT_MAX]) for x in lines[:LINES_MAX]]
    return rows, cut


def _pairs(rows: list[tuple[str, str]]) -> tuple[list[list[int]], list[tuple[int, int]]]:
    """(groups of row indexes that say the same, the pairs that disagree) across the apps."""
    score, floor = similarity.scorer([r[1] for r in rows])
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    clash: list[tuple[int, int]] = []
    for i, j in itertools.combinations(range(len(rows)), 2):
        if rows[i][0] == rows[j][0]:
            continue
        rel = _relation(rows[i][1], rows[j][1], score(i, j) >= floor)
        if rel == "same":
            parent[root(j)] = root(i)
        elif rel:
            clash.append((i, j))
    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values()), [(i, j) for i, j in clash if root(i) != root(j)]


def diff(lists: dict[str, str]) -> dict:
    """{tools, shared: [{text, tools}], only: {tool: [text]}, disagree: [{a, b, why}], cut} for
    `lists` ({tool: pasted text}); `cut` names the lists past LINES_MAX lines."""
    rows, cut = _rows(lists)
    groups, clash = _pairs(rows)

    def side(i: int) -> dict:
        return {"tool": rows[i][0], "text": rows[i][1]}

    disagree = [
        {
            "a": side(i),
            "b": side(j),
            "why": "opposite" if _negated(rows[i][1]) != _negated(rows[j][1]) else "differs",
        }
        for i, j in clash
    ]
    in_clash = {k for pair in clash for k in pair}
    shared: list[dict] = []
    only: dict[str, list[str]] = {t: [] for t in lists}
    for members in groups:
        tools = list(dict.fromkeys(rows[i][0] for i in members))
        if len(tools) > 1:
            shared.append({"text": rows[members[0]][1], "tools": tools})
        elif not in_clash & set(members):
            only[tools[0]].append(rows[members[0]][1])
    return {"tools": list(lists), "shared": shared, "only": only, "disagree": disagree, "cut": cut}


def propose(vault, lines: list[str]) -> int:
    """Leave each line waiting in Review as an about-me proposal (preferences): no page changes
    until the owner's click. How many went in; a line that holds a phrase the owner forgot is
    left out, and one that holds a secret or an instruction is refused as every proposal is."""
    from keepfold.fact_harvest import saving

    found = [("silo", "preferences", x[:TEXT_MAX], True) for x in lines]
    counts, _ = saving._save(vault, found)
    return counts["review"]
