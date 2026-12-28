"""A lint check on dated statements: do the dates a person's notes give fit together?

Dated statements ("X is on 2026-03-10", "Y is 2 weeks after X", "Z is before X") become a Simple
Temporal Network: one node per event plus a day-zero node, and an edge u -> v of weight w for
`day(v) - day(u) <= w`. The network is consistent unless it holds a negative cycle (Bellman-Ford),
and the cycle's edges name the notes that disagree. Read-only; pure functions of note bodies.

Only English offsets and orderings are read; an absolute date is read in any language
`keepfold.dates` reads. A date counts only if it reads to one day and the same under two different
"today" values (a bare "Friday" or a year-less "12 Nov" does not), unless the note states its own
day with `Written on <date>.`, which then anchors "tomorrow" and the like.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from keepfold.dates import _when

log = logging.getLogger(__name__)

# Bounds on what a note body can cost (it is untrusted text): a clause longer than MAX_CLAUSE
# characters is no statement, a page gives its first MAX_EDGES edges, and a group of more than
# MAX_NODES nodes or MAX_GROUP_EDGES edges is not searched for a cycle (V rounds over E edges).
MAX_CLAUSE = 300
MAX_EDGES = 200
MAX_NODES = 1000
MAX_GROUP_EDGES = 20_000  # edges of one group: V rounds over E, and E sums over every page

_SENT = re.compile(r"(?<=\.)\s+|[\n;]+")
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_UNIT = {"day": (1, 1), "week": (7, 7), "month": (28, 31), "year": (365, 366)}
_REL = re.compile(
    r"^(?P<b>.+?)\s+(?:is|was|will be)\s+(?P<n>\d+|[a-z]+)\s+(?P<u>day|week|month|year)s?\s+"
    r"(?P<d>after|before)\s+(?P<a>.+)$",
    re.IGNORECASE,
)
_SAME = re.compile(
    r"^(?P<b>.+?)\s+(?:is|was|will be)\s+(?:on\s+)?the same day as\s+(?P<a>.+)$", re.IGNORECASE
)
_ORD = re.compile(
    r"^(?P<b>.+?)\s+(?:is|was|will be)\s+(?P<d>after|before)\s+(?P<a>.+)$", re.IGNORECASE
)
_ANCHOR = re.compile(r"^(?:written|dated)(?:\s+on)?\s+(?P<d>.+)$", re.IGNORECASE)
_LABEL_NOISE = re.compile(
    r"\b(?:is|was|will be|falls|due|on|at)\b|[:,.\-\u2013()]|^the\b|\bthe$", re.IGNORECASE
)
_PROBES = (
    date(2001, 6, 15),
    date(2031, 1, 2),
)  # two "todays": a real date reads the same under both
_ZERO = "@0"  # the day-zero node: day(v) - day(_ZERO) is v's day number


def _one_day(text: str, today: date) -> date | None:
    got = _when(text, today)
    return got[0] if got and got[0] == got[1] else None


def _stable_day(text: str) -> tuple[date, tuple[int, int]] | None:
    """(day, span) `text` names whatever "today" is, else None."""
    got = _when(text, _PROBES[0])
    if got and got[0] == got[1] and all(_one_day(text, p) == got[0] for p in _PROBES[1:]):
        return got[0], got[2]
    return None


def _day(text: str, anchor: date | None) -> tuple[date, tuple[int, int]] | None:
    """(day, span) of a date in `text`: a stable one, else one read from the note's own `anchor`."""
    if not anchor and not any(c.isdigit() for c in text):
        return None  # shortcut: a date written all in words ("fifth of March") is not read
    if got := _stable_day(text):
        return got
    got = _when(text, anchor) if anchor else None
    return (got[0], got[2]) if got and got[0] == got[1] else None


_HINT = re.compile(
    r"\d|\b(?:after|before|same)\b", re.IGNORECASE
)  # a clause with none holds no statement
_COPULA = re.compile(r"\b(?:is|was|will be|falls)\b", re.IGNORECASE)


def _label(text: str) -> str:
    """The event a clause is about: what comes before its verb, after any "heading:"."""
    text = _COPULA.split(text, maxsplit=1)[0].rsplit(":", 1)[-1].strip()
    return " ".join(_LABEL_NOISE.sub(" ", text.lower()).split())


def _node(text: str, page: str, edges: list, anchor: date | None) -> str | None:
    """The node `text` names: an event label, or a fixed day (`@<ordinal>`)."""
    if day := _day(text, anchor):
        k = day[0].toordinal()
        edges += [(_ZERO, f"@{k}", k, page), (f"@{k}", _ZERO, -k, page)]
        return f"@{k}"
    return _label(text) or None


def _between(s: str):
    """(a, b, lo, hi) for a clause "b is ... a": day(b) - day(a) lies in [lo, hi] (None: open
    ended), with `a` and `b` still as text; None when `s` is not an offset, same-day or order."""
    if m := _REL.match(s):
        n = _WORDS.get(m["n"].lower()) or (int(m["n"]) if m["n"].isdigit() else 0)
        lo, hi = (n * x for x in _UNIT[m["u"].lower()])
        return (m["a"], m["b"], lo, hi) if m["d"].lower() == "after" else (m["a"], m["b"], -hi, -lo)
    if m := _SAME.match(s):
        return m["a"], m["b"], 0, 0
    if m := _ORD.match(s):
        return (
            (m["a"], m["b"], 1, None) if m["d"].lower() == "after" else (m["a"], m["b"], None, -1)
        )
    return None


def _edges_of(s: str, page: str, anchor: date | None) -> list[tuple]:
    """The edges one clause gives (none when it is no date statement)."""
    edges: list[tuple] = []
    if rel := _between(s):
        a, b = _node(rel[0], page, edges, anchor), _node(rel[1], page, edges, anchor)
        if a and b and a != b:
            if rel[3] is not None:
                edges.append((a, b, rel[3], page))
            if rel[2] is not None:
                edges.append((b, a, -rel[2], page))
    elif (d := _day(s, anchor)) and (lab := _label(s[: d[1][0]] + " " + s[d[1][1] :])):
        k = d[0].toordinal()
        edges += [(_ZERO, lab, k, page), (lab, _ZERO, -k, page)]
    return edges


def statements(page: str, body: str) -> list[tuple]:
    """The edges `(u, v, w, page)` one note's body gives: `day(v) - day(u) <= w`."""
    if not _HINT.search(body):
        return []
    sents = [c for s in _SENT.split(body) if (c := " ".join(s.split()))]  # one space per run
    anchors = [d[0] for s in sents if (m := _ANCHOR.match(s)) and (d := _stable_day(m["d"]))]
    anchor = anchors[-1] if anchors else None
    out: list[tuple] = []
    for s in sents:
        if len(s) <= MAX_CLAUSE and not _ANCHOR.match(s) and (anchor or _HINT.search(s)):
            out += _edges_of(s, page, anchor)
            if len(out) >= MAX_EDGES:
                return out[:MAX_EDGES]
    return out


def _cycle(edges: list[tuple]) -> list[tuple] | None:
    """One negative cycle of `edges` (Bellman-Ford from a virtual source), or None."""
    nodes = {x for e in edges for x in e[:2]}
    if len(nodes) > MAX_NODES or len(edges) > MAX_GROUP_EDGES:
        log.info("lint_dates: a group of %d dated events is too big to check", len(nodes))
        return None
    dist = dict.fromkeys(nodes, 0)
    pred: dict[str, tuple] = {}
    last = None
    for _ in range(len(nodes)):
        last = None
        for e in edges:
            u, v, w = e[:3]
            if dist[u] + w < dist[v]:
                dist[v], pred[v], last = dist[u] + w, e, v
        if last is None:
            return None
    for _ in range(len(nodes)):  # step back into the cycle itself
        last = pred[last][0]
    cyc, v = [], last
    while True:
        e = pred[v]
        cyc.append(e)
        v = e[0]
        if v == last:
            return cyc


def conflicts(notes: Iterable[tuple[str, str]]) -> list[list[str]]:
    """Sorted page-id lists, one per conflict among the dated statements of `notes`
    (`(id, body)` pairs). A conflict is a negative cycle; one edge of each is dropped to look
    for the next, so one bad page does not hide a second."""
    edges = [e for pid, body in notes for e in statements(pid, body)]
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:  # the day-zero node joins nothing: a day is a constraint, not a link
        if _ZERO not in e[:2]:
            parent[find(e[0])] = find(e[1])
    groups: dict[str, list[tuple]] = defaultdict(list)
    for e in edges:
        groups[find(e[1] if e[0] == _ZERO else e[0])].append(e)
    out: list[list[str]] = []
    for group in groups.values():
        for _ in range(5):  # shortcut: five conflicts per connected component, then stop looking
            cyc = _cycle(group)
            if not cyc:
                break
            out.append(sorted({e[3] for e in cyc}))
            group = [e for e in group if e is not cyc[0]]
    return sorted({tuple(c) for c in out})


def test_a_group_with_too_many_edges_is_not_searched():
    """SECREV7 L4: edges per group were unbounded (V rounds x E, summed over every page)."""
    from keepfold import lint_dates

    cycle = [("a", "b", -1, "p"), ("b", "a", 0, "p")]
    assert lint_dates._cycle(cycle) is not None
    many = cycle + [("a", "b", 5, "p")] * lint_dates.MAX_GROUP_EDGES
    assert lint_dates._cycle(many) is None
