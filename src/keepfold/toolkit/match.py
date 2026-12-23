"""Which of the owner's skills fit a task: the ranking behind the prime block and the direct ask.

`match(snap, query, ...)` finds the skills for a prompt or a question ("skills for motion
design", "design a landing page"). A skill is a candidate through three doors:
  1. its kinds (`kinds.tag`, or the owner's `tags`) meet the kinds the query names (the rules);
  2. the query shares words with its name or description (needs no model);
  3. with an embedding model, the meaning of the query is near the skill's name and description.
Candidates through door 1 come first. Within a tier the order is the owner's habit (runs of
`skill_use` for this kind of task, then all runs in the last WINDOW_DAYS), then the relevance
(the rules' tag score plus the meaning score), then the name.

A kind the query names that no installed skill serves is returned in `gaps`: the answer is then
"nothing installed for this", never a near miss. When every kind named is a gap, nothing else is
returned either; a model's guess is not allowed to fill the hole. A skill the owner declined for
a kind the query names (`declined`) is never a candidate.
"""

from __future__ import annotations

import functools
import statistics
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from keepfold._lazynp import lazy_np
from keepfold.prime import matching
from keepfold.procedures import WINDOW_DAYS, Run
from keepfold.toolkit import kinds, store

np = lazy_np(globals())  # numpy loads on first use

MIN_TAG_SCORE = 1.5  # the weighted tag score that makes a skill a candidate by kind
# the least cosine for a meaning-only candidate, when the rules know the kinds and when not
# (bge-small on the fixture: unrelated prompts reach 0.61, real matches start at 0.68)
SEM_FREE, SEM_ASKED = 0.65, 0.75
SEM_MARGIN = 0.12  # and it must clear the median skill's cosine by this much, whatever the model
SEM_WEIGHT = 8.0  # the meaning score's weight against the rules' tag score
WORDS_MIN = 2  # word stems a query must share with a skill, when the rules know no kind


@dataclass(frozen=True)
class Pick:
    """One skill (or MCP server) the query fits."""

    name: str
    type: str  # "skill" or "mcp"
    source: str
    desc: str
    kinds: tuple[str, ...]
    uses: int  # runs in the window that used it for this kind of task
    total: int  # runs in the window that used it at all
    relevance: float
    tier: int  # 0 by kind, 1 by words or meaning only
    covers: int = 0  # how many of the asked kinds the skill serves
    flags: tuple[str, ...] = ()  # risky habits of its description (keepfold.toolkit.clean)


@dataclass(frozen=True)
class Result:
    asked: tuple[str, ...]  # the kinds the query names
    picks: tuple[Pick, ...]
    gaps: tuple[str, ...]  # asked kinds no installed skill serves
    declined: tuple[str, ...] = field(default=())  # skills left out because the owner said no


def _leaf(name: str) -> str:
    """A skill's name without its plugin prefix: `superpowers:brainstorming` -> `brainstorming`."""
    return name.rpartition(":")[2]


def use_counts(runs: Iterable[Run], today: str, asked: tuple[str, ...]) -> tuple[Counter, Counter]:
    """(for the asked kinds, total): {skill leaf name: runs in the last WINDOW_DAYS that used it}.
    A run counts "for the kinds" when its task names one of them."""
    here, every = Counter(), Counter()
    for r in runs:
        try:
            if (date.fromisoformat(today) - date.fromisoformat(r.day)).days > WINDOW_DAYS:
                continue
        except ValueError:
            continue
        for_kind = bool(asked) and bool(set(kinds.kinds_of(r.task)) & set(asked))
        for n in {_leaf(x) for x in r.used if x.startswith("skill:")}:
            every[n] += 1
            here[n] += for_kind
    return here, every


@functools.lru_cache(maxsize=1024)
def _stems(text: str) -> frozenset[str]:
    return matching.stems(text)


def _words(skill: dict) -> tuple[frozenset[str], frozenset[str]]:
    return _stems(skill["name"].replace("-", " ")), _stems(skill["desc"])


def _stem_hits(skill: dict, want: frozenset[str]) -> bool:
    """Does the query share at least WORDS_MIN word stems with the skill's name and description?"""
    name, desc = _words(skill)
    return len(want & (name | desc)) >= WORDS_MIN


def _meaning(snap: dict, query: str, embed, vecs: dict) -> dict[str, float]:
    """{skill name: cosine of the query and the skill's vector}, for the skills that have one."""
    if embed is None or not vecs:
        return {}
    from keepfold.semantic import presets, vector_fill

    q = vector_fill.query_vector(embed, presets.QUERY_PREFIX + query)
    q = q / (float(np.linalg.norm(q)) or 1.0)
    return {n: float(v @ q) for n, v in vecs.items()}


def match(
    snap: dict,
    query: str,
    *,
    runs: Iterable[Run] = (),
    today: str = "",
    embed=None,
    vecs: dict | None = None,
    declined: dict[str, set[str]] | None = None,
    limit: int = 5,
) -> Result:
    """The skills of `snap` that fit `query`, best first, at most `limit`, with the kinds it
    named that nothing serves. `embed` and `vecs` (keepfold.toolkit.vectors.load) add the
    meaning door; with none, the rules and the words decide."""
    asked = kinds.kinds_of(query)
    if not asked and kinds.vetoed(query):  # "motion to dismiss": the words mean something else
        return Result((), (), ())
    w = kinds.weights(asked)
    skills = snap["skills"]
    by_kind = {k: [s for s in skills if k in store.kinds_of(snap, s)] for k in asked}
    gaps = tuple(k for k in asked if not by_kind[k] and not _mcp_for(snap, k))
    if asked and len(gaps) == len(asked):
        return Result(asked, (), gaps)
    ctx = _Ctx(
        w,
        matching.stems(query),
        _meaning(snap, query, embed, vecs or {}),
        use_counts(runs, today, asked) if today else (Counter(), Counter()),
    )
    ctx = ctx._replace(median=statistics.median(ctx.cos.values()) if ctx.cos else 0.0)
    no = declined or {}
    left = [s["name"] for s in skills if asked and no.get(s["name"], set()) & set(asked)]
    picks = [
        p for s in skills if s["name"] not in left and (p := _pick(snap, s, asked, ctx)) is not None
    ]
    picks.sort(key=lambda p: (p.tier, -p.uses, -p.total, -p.covers, -p.relevance, p.name))
    return Result(asked, tuple(picks[:limit]), gaps, tuple(left))


class _Ctx(NamedTuple):
    """What every skill of one match is scored against."""

    weights: dict[str, float]  # the asked kinds' weights
    want: frozenset[str]  # the query's word stems
    cos: dict[str, float]  # skill name -> cosine of the query and its vector
    uses: tuple[Counter, Counter]  # (runs for the asked kinds, all runs) by skill
    median: float = 0.0  # the median cosine over all skills


def _pick(snap: dict, s: dict, asked: tuple[str, ...], ctx: _Ctx) -> Pick | None:
    """`s` as a Pick when a door opens for it (`_door`), else None."""
    own = store.kinds_of(snap, s)
    tag = sum(ctx.weights[k] * own.get(k, 0) for k in asked)
    sem = ctx.cos.get(s["name"])
    near = sem if sem is not None and sem - ctx.median >= SEM_MARGIN else None
    tier = _door(tag, near, asked, _stem_hits(s, ctx.want))
    if tier is None:
        return None
    leaf = _leaf(s["name"])
    return Pick(
        s["name"],
        "skill",
        s["source"],
        s["desc"],
        tuple(own),
        ctx.uses[0][leaf],
        ctx.uses[1][leaf],
        tag + SEM_WEIGHT * (sem or 0.0),
        tier,
        sum(bool(own.get(k)) for k in asked),
        tuple(s.get("flags") or ()),
    )


def _door(tag: float, sem: float | None, asked: tuple[str, ...], words: bool) -> int | None:
    """0 for a skill the kinds name, 1 for one found by meaning or words alone, None for no door.
    When the rules know the kinds the query names, only a near-certain meaning match opens door 1
    (a model's near miss must not fill a field the owner has a rule for); when they do not, words
    or a likely meaning match do."""
    if tag >= MIN_TAG_SCORE:
        return 0
    if sem is not None and sem >= (SEM_ASKED if asked else SEM_FREE):
        return 1
    return 1 if words and not asked else None


def _mcp_for(snap: dict, kind: str) -> list[str]:
    """The MCP servers whose name says they serve `kind`."""
    return [m["name"] for m in snap["mcp"] if kind in kinds.kinds_of(m["name"])]


def mcp_picks(snap: dict, asked: tuple[str, ...]) -> list[str]:
    """MCP server names that serve any of the asked kinds, sorted."""
    return sorted({n for k in asked for n in _mcp_for(snap, k)})
