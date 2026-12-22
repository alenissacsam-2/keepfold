"""The dispatch table: which skills, tools and agents this owner usually uses for a kind of task.

A pure fold over the live `skill_use` log events and the confirmed procedures (playbook pages
with a `## Tools` list); nothing derived is stored. `runs` reads the events (kept by
`cached_runs`, a foldcache memo like lesson_health's), `fold` turns runs and procedures into one
`Kind` per kind of task. A tool's rate is (uses + 3) / (runs + 6) when a confirmed procedure
names it (the procedure counts as 3 pseudo-runs), else uses / runs; its cost is -ln rate. A tool
a confirmed procedure names is the owner's choice: it is always served, in the order the owner
wrote, whatever its rate. A tool learned from the runs alone is served at rate 0.5 or more. A
kind is served at 3 runs or with a confirmed procedure, else nothing: silence beats a confident
wrong list. An unconfirmed (agent-written) procedure is never passed in, so its `## Tools` lines
count for nothing. Only the last 90 days count, and a run the owner judged `hurt` does not (an
outcome-weighted table, as `lesson_health` weighs a playbook).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from keepfold import foldcache, lessons
from keepfold.events import kind_key, live
from keepfold.prime import matching
from keepfold.skill_use import NAME_RE, is_plumbing

KIND = "skill_use"
WINDOW_DAYS, MIN_RUNS, MIN_RATE, PRIOR = 90, 3, 0.5, 3
SEQUENCE_RUNS, CUE_SHARED = 10, 2  # runs for a whole-sequence count; cue stems a task must share
UNFILED = "unfiled:"  # a kind with no procedure: its id is this plus the task's two main stems
SPEC = foldcache.Spec(
    "procedures.runs",
    ("keepfold.procedures",),
    frozenset({f"log:{KIND}", "void"}),
    "none",
    False,
)
_TOOL_LINE = re.compile(r"\s*[-*]\s*(skill|mcp|agent|slash)\s*:\s*(\S+)(?:\s+[-\u2013\u2014]\s.*)?")


@dataclass(frozen=True, order=True)
class Run:
    """One `skill_use` event: the names an AI app used on one task."""

    day: str
    task: str
    used: tuple[str, ...]  # in the order used, repeats merged
    playbook: str  # the procedure followed, or ""
    verdict: str  # a lesson verdict, or ""
    id: str = ""  # the event's id, so a proposal can cite it


@dataclass(frozen=True)
class Procedure:
    """A confirmed procedure: its page id, `## Cue` text and `## Tools` names in page order."""

    id: str
    cue: str
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Tool:
    name: str  # as the host calls it (the commonest spelling in the runs)
    uses: int  # runs that used it
    runs: int  # runs of the kind
    rate: float  # 0..1, smoothed with the procedure's prior
    cost: float  # -ln rate
    position: int | None  # median place in the runs that used it; None: only the prior names it
    named: bool = False  # a confirmed procedure's `## Tools` lines name it


@dataclass(frozen=True)
class Kind:
    id: str  # a procedure id, or UNFILED + the task's main stems
    runs: int
    confirmed: bool  # a confirmed procedure names this kind
    tools: tuple[Tool, ...]  # served: the procedure's named tools in its order, then log-only
    #                         tools at rate 0.5 or more in usual order
    seen: tuple[Tool, ...]  # every tool the runs used, most used first; empty under MIN_RUNS runs
    usual: tuple[tuple[str, ...], int] = ((), 0)  # commonest whole sequence and its runs; 10+ runs
    members: tuple[Run, ...] = ()  # the runs counted (a `hurt` one left out), in canonical order
    task: str = ""  # the newest run's task text: what a kind with no procedure is called

    def top(self, n: int) -> tuple[Tool, ...]:
        """At most `n` served tools: the named ones first, in written order, then the
        highest-rate others in usual order."""
        named = [t for t in self.tools if t.named][:n]
        rest = [t for t in self.tools if not t.named]
        best = sorted(range(len(rest)), key=lambda i: (-rest[i].rate, i))[: n - len(named)]
        return (*named, *(rest[i] for i in sorted(best)))


# ---- reading the events and the pages ------------------------------------------------


def runs(events: Iterable[dict]) -> tuple[Run, ...]:
    """The live `skill_use` events (a voided one is gone) as Runs, in a canonical order. A name
    that fails the `skill_use` rules (a hand-edited log) is dropped."""
    out: list[Run] = []
    for e in live(events):
        p = e.get("payload")
        if (
            kind_key(e) != f"log:{KIND}"
            or not isinstance(p, dict)
            or not isinstance(e.get("day"), str)
        ):
            continue
        used = p.get("used")
        names = (
            [n for n in used if isinstance(n, str) and NAME_RE.fullmatch(n)]
            if isinstance(used, list)
            else []
        )
        names = tuple(dict.fromkeys(n for n in names if not is_plumbing(n)))
        if names:
            fields = (p.get("task"), p.get("playbook"), p.get("verdict"))
            task, playbook, verdict = (x if isinstance(x, str) else "" for x in fields)
            out.append(Run(e["day"], task, names, playbook, verdict, str(e.get("id") or "")))
    return tuple(sorted(out))


foldcache.memo(SPEC, lambda evs, ctx: runs(evs))


def cached_runs(view) -> tuple[Run, ...]:
    """`runs` over a log View: a memo of the skill_use and void events; never mutate it."""
    return foldcache.get(view, SPEC, None)


def parse_tools(body: str) -> tuple[str, ...]:
    """The names a procedure's `## Tools` section lists (`- skill: impeccable - use for: polish`),
    as `skill:impeccable`; a line that is not a valid name, or is plumbing, is skipped."""
    names = (tool_name(ln) for ln in lessons.sections(body).get("Tools", "").splitlines())
    return tuple(dict.fromkeys(n for n in names if n))


def tool_name(line: str) -> str | None:
    """The name one `## Tools` line holds (`- skill: impeccable - use for: polish` gives
    `skill:impeccable`), or None for a line that is not a valid name or is plumbing."""
    if m := _TOOL_LINE.fullmatch(line):
        name = f"{m[1]}:{m[2]}"
        if NAME_RE.fullmatch(name) and not is_plumbing(name):
            return name
    return None


def procedure(page_id: str, body: str) -> Procedure:
    """The Procedure a confirmed playbook page's `body` describes."""
    return Procedure(page_id, lessons.sections(body).get("Cue", ""), parse_tools(body))


# ---- the fold ---------------------------------------------------------------------------


def _key(name: str) -> str:
    """A name without its plugin prefix, so `skill:superpowers:brainstorming` and
    `skill:brainstorming` are one tool (names differ by host)."""
    prefix, _, rest = name.partition(":")
    return f"{prefix}:{rest.rpartition(':')[2]}"


def _recent(run: Run, today: str) -> bool:
    try:
        return (date.fromisoformat(today) - date.fromisoformat(run.day)).days <= WINDOW_DAYS
    except ValueError:
        return False


def _unfiled_keys(tasks: list[str]) -> list[str]:
    """The kind id of each task with no procedure: its two stems the most tasks share (ties
    alphabetical), sorted; "" for a task with no content word."""
    stems = [matching.stems(t) for t in tasks]
    freq = Counter(s for ss in stems for s in ss)
    return [" ".join(sorted(sorted(ss, key=lambda s: (-freq[s], s))[:2])) for ss in stems]


def _group(all_runs: list[Run], procedures: list[Procedure]) -> dict[str, list[Run]]:
    """{kind id: runs}: by the run's own playbook id, else the procedure whose `## Cue` shares
    CUE_SHARED stems with its task (most shared, then id), else the unfiled kind of its task."""
    cues = {p.id: matching.stems(p.cue) for p in procedures}
    rest, kinds = [], {}
    for r in all_runs:
        mine = matching.stems(r.task)
        match = min(
            ((-len(mine & c), i) for i, c in cues.items() if len(mine & c) >= CUE_SHARED),
            default=None,
        )
        kinds[r] = r.playbook or (match[1] if match else "")
        if not kinds[r]:
            rest.append(r)
    keys = dict(zip(rest, _unfiled_keys([r.task for r in rest]), strict=True))
    out: dict[str, list[Run]] = {}
    for r in all_runs:
        kid = kinds[r] or (UNFILED + keys[r] if keys[r] else "")
        if kid:
            out.setdefault(kid, []).append(r)
    return out


def _tools(rs: list[Run], prior: dict[str, str]) -> list[Tool]:
    """Every tool the runs `rs` used or the prior names, with its smoothed rate, in usual order
    (median position, then the procedure's own order, then rate and name)."""
    hits: dict[str, list[tuple[int, str]]] = {}
    for r in rs:
        first: dict[str, tuple[int, str]] = {}
        for at, name in enumerate(r.used):
            first.setdefault(_key(name), (at, name))
        for k, hit in first.items():
            hits.setdefault(k, []).append(hit)
    order = {k: i for i, k in enumerate(prior)}
    tools = []
    for k in hits.keys() | prior.keys():
        got = hits.get(k, [])
        rate = (len(got) + PRIOR) / (len(rs) + 2 * PRIOR) if k in prior else len(got) / len(rs)
        spelled = Counter(n for _, n in got)
        name = prior[k] if k in prior else min(spelled, key=lambda n: (-spelled[n], len(n), n))
        at = sorted(a for a, _ in got)
        median = at[(len(at) - 1) // 2] if at else None
        tools.append(
            (
                median is None,
                median or 0,
                order.get(k, 0),
                Tool(name, len(got), len(rs), rate, -math.log(rate) + 0.0, median, k in prior),
            )
        )
    tools.sort(key=lambda x: (*x[:3], -x[3].rate, x[3].name))
    return [t for *_, t in tools]


def _kind(kid: str, rs: list[Run], proc: Procedure | None) -> Kind | None:
    """The Kind of `rs` (a `hurt` run left out), or None when it is not served: under MIN_RUNS
    runs with no confirmed procedure, or nothing to say."""
    rs = [r for r in rs if r.verdict != "hurt"]
    if len(rs) < MIN_RUNS and not proc:
        return None
    prior = {_key(n): n for n in (proc.tools if proc else ())}
    order = {k: i for i, k in enumerate(prior)}
    tools = _tools(rs, prior)
    named = sorted((t for t in tools if t.named), key=lambda t: order[_key(t.name)])
    served = (*named, *(t for t in tools if not t.named and t.rate >= MIN_RATE))
    seen = tuple(sorted((t for t in tools if t.uses), key=lambda t: (-t.uses, t.name)))
    seen = seen if len(rs) >= MIN_RUNS else ()
    if not (served or seen):
        return None
    task = next((r.task for r in reversed(rs) if r.task), "")
    return Kind(kid, len(rs), proc is not None, served, seen, _usual(rs), tuple(rs), task)


def _usual(rs: list[Run]) -> tuple[tuple[str, ...], int]:
    """The commonest whole sequence of the runs and its count, when there are SEQUENCE_RUNS or
    more runs and it repeats; else ((), 0). Sparse below that: most sequences occur once."""
    if len(rs) < SEQUENCE_RUNS:
        return (), 0
    seqs = Counter(r.used for r in rs)
    seq, n = min(seqs.items(), key=lambda kv: (-kv[1], kv[0]))
    return (seq, n) if n > 1 else ((), 0)


def fold(all_runs: Iterable[Run], procedures: Iterable[Procedure], today: str) -> dict[str, Kind]:
    """{kind id: Kind} of the kinds worth serving, over the runs of the last WINDOW_DAYS before
    `today` (an ISO day) and the confirmed `procedures`. Deterministic: the order of the
    inputs never changes the result."""
    procs = sorted(set(procedures), key=lambda p: p.id)
    by_id = {p.id: p for p in procs}
    groups = _group(sorted(r for r in all_runs if _recent(r, today)), procs)
    out = {}
    for kid in sorted(set(groups) | set(by_id)):
        if kind := _kind(kid, groups.get(kid, []), by_id.get(kid)):
            out[kid] = kind
    return out


def dispatch(
    events: Iterable[dict], procedures: Iterable[Procedure], today: str
) -> dict[str, Kind]:
    """`fold` over the live `skill_use` events in `events`."""
    return fold(runs(events), procedures, today)
