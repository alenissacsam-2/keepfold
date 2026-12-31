"""Events to evidence: the first step of every levels fold.

In: the event log (any order) and the problem notes' concepts. Out: one `_Item` per event that
counts as evidence, in (ts, id) order, with void, regrade and remap already applied, its concept
found and its verdict read. `sharing()` lets one dashboard rebuild do this once for every pass
that needs it."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from operator import is_
from typing import cast

from keepfold import events as _events
from keepfold.answer_key import key_matches

from .states import APP_CLIENT, EVIDENCE_LOG_KINDS, FOLD_KINDS

__all__ = (
    "_Item",
    "_prefixed",
    "placed",
    "_ASK_KEYS",
    "_ask_fields",
    "verified_grades",
    "_remap_map",
    "_Items",
    "_PLAN",
    "_with_ask_fields",
    "_share",
    "sharing",
    "shared",
    "_stream",
    "_items",
)


@dataclass
class _Item:
    """One normalised event: the concept it lands on and its verdict, if any."""

    ev: dict
    concept: str | None
    verdict: str | None = None
    hints: int = 0
    confidence: int | None = None
    taught: bool = False
    item_type: str | None = None  # recall | application | transfer; None reads as recall
    also: list[str] = field(default_factory=list)  # secondary concepts a correct credits
    credit: bool = False  # an `also` copy on a secondary concept: one Hard review, nothing else
    warm: bool = False  # the concept was already taught or exercised earlier this local day
    primed: bool = False  # ... taught or `also`-credited, not just graded (ends the cold block)
    # False; True (an app click, an external source, a kept spot check); or "key" (the answer key
    # agrees, but the AI app wrote that key at ask time). Truthy either way: the fold math is one.
    verified: bool | str = False
    probe: bool = False  # the same skill asked in a changed form (`variant_of` names the original)


def _prefixed(value, prefix: str) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value if ":" in value else f"{prefix}:{value}"


def placed(events: Iterable[dict]) -> list[dict]:
    """The live events in (ts, id) order, each regrade (a self_report whose payload
    `regrade_of` names a voided grade: a spot-check flip, written by the server) moved to that
    grade's day, ts and place, so a verdict fixed later rates the day it was answered."""
    raw = sorted(events, key=lambda e: (e["ts"], e["id"]))
    voided = {e.get("ref") for e in raw if e.get("kind") == "void"}
    grades = {e["id"]: e for e in raw if e.get("kind") == "grade" and e["id"] in voided}
    out = []
    for e in _events.live(raw):
        pl = e.get("payload")
        r = (
            pl.get("regrade_of")
            if e.get("kind") == "log" and isinstance(pl, dict) and pl.get("kind") == "self_report"
            else None
        )
        o = grades.get(r) if isinstance(r, str) else None
        out.append(
            ((o or e)["ts"], (o or e)["id"], {**e, "day": o["day"], "ts": o["ts"]} if o else e)
        )
    return [e for *_, e in sorted(out, key=lambda t: t[:2])]


_ASK_KEYS = (
    "object",
    "problem",
    "also",
    "targets_mistakes",
    "item_type",
    "answer_key",
    "variant_of",
)


def _ask_fields(ev: dict) -> dict:
    """The fields of an ask that a grade of it reads (`_ASK_KEYS`)."""
    return {k: ev[k] for k in _ASK_KEYS if k in ev}


def _remap_map(events, voided=()) -> dict[str, str]:
    """ref -> object over the remap events not voided, the last one winning."""
    return {
        e["ref"]: e["object"]
        for e in events
        if e.get("kind") == "remap" and e["id"] not in voided and e.get("ref") and e.get("object")
    }


def _spot_agreed(e: dict) -> str | None:
    """The grade a spot_check the owner clicked in the app kept (verdict = what the model gave),
    else None. A relayed one (any MCP client) proves nothing, so it is not read."""
    pl = e.get("payload")
    if (
        e.get("kind") == "log"
        and isinstance(pl, dict)
        and pl.get("kind") == "spot_check"
        and (e.get("grader") or {}).get("client") == APP_CLIENT
        and pl.get("verdict") == pl.get("was")
        and isinstance(pl.get("event"), str)
    ):
        return pl["event"]
    return None


def verified_grades(events: Iterable[dict]) -> set[str]:
    """Ids of the grades the owner kept with a spot_check click in the app, over live events."""
    return {g for e in events if (g := _spot_agreed(e))}


_PLAN = object()  # `_Items._verdict`: a problem still to do, which is not evidence


def _with_ask_fields(ev: dict, ask: dict) -> dict:
    """A grade of a registered ask item: the ask's fields under the grade's own, and the union of
    the mistakes both name."""
    merged = {**_ask_fields(ask), **ev}
    if ask.get("targets_mistakes"):
        merged["targets_mistakes"] = list(
            dict.fromkeys([*ask["targets_mistakes"], *(ev.get("targets_mistakes") or [])])
        )
    return merged


class _Items:
    """What a pass over placed events (live, regrades moved) remembers from one event to the
    next: the remap map, the asks, and the touched, primed, graded and solved sets. `item` turns
    one event into its `_Item`; `_items` runs a whole list through it, the levels accumulator
    one event at a time."""

    def __init__(self, problem_concepts: Mapping[str, str | list[str]] | None = None):
        self.problems = problem_concepts or {}
        self.remap: dict[str, str] = {}  # ref -> object, last one wins
        self.asks: dict[str, dict] = {}  # ask id -> its _ASK_KEYS fields
        self.touched: set[tuple[str | None, str | None]] = set()  # (concept, day) taught/graded
        self.primed: set[tuple[str | None, str | None]] = set()  # (concept, day) taught/credited
        self.solved: dict[str, str] = {}  # problem id -> first day it had a correct item
        self.graded: set[tuple[str | None, str | None]] = set()  # (problem id, day) with a grade
        self.verified: AbstractSet[str] = (
            set()
        )  # grades a spot_check click kept (`verified_grades`)

    def follow(self, obj: str | None) -> str | None:
        """The object after every remap that names it (transitive, cycle-safe)."""
        remap = self.remap
        if obj not in remap:  # nearly every object
            return obj
        seen = set()
        while obj in remap and obj not in seen:  # transitive, cycle-safe
            seen.add(obj)
            obj = remap[obj]
        return obj

    def concept_of(self, obj: str | None) -> str | None:
        """The concept id an object lands on, or None when it is not a concept."""
        obj = self.follow(obj)
        return obj.split(":", 1)[1] if isinstance(obj, str) and obj.startswith("concept:") else None

    def linked(self, pid: str | None) -> list[str]:  # a problem's concepts, primary first
        """A problem's concepts, primary first."""
        cs = self.problems.get(pid.split(":", 1)[1]) if pid else None
        return [cs] if isinstance(cs, str) else list(cs or [])

    def item(self, ev: dict) -> _Item | None:
        """Resolve one event's concept and pull out its verdict; None when it is not evidence."""
        kind = ev.get("kind")
        if kind not in FOLD_KINDS:  # remap, resume, close, open, change and any future kind
            return None
        if kind == "grade" and ev.get("ref") in self.asks:  # grade of a registered ask item
            ev = _with_ask_fields(ev, self.asks[ev["ref"]])
        raw = ev.get("payload")
        payload: dict = raw if isinstance(raw, dict) else {}
        pkind = payload.get("kind") if kind == "log" else None
        if pkind == "unsure":  # the unsure list (planner.unsure) is no evidence and moves no level
            return None
        if pkind not in EVIDENCE_LOG_KINDS:
            pkind = None  # touch, need, journal...: never taught, verdict or problem evidence
        problem = ev.get("problem", payload.get("problem"))
        pid, concept, also = self._locate(ev, payload, problem)
        verdict = self._verdict(ev, payload, pkind, pid)
        if verdict is _PLAN:
            return None
        item = _Item(
            ev,
            concept,
            verdict=verdict if verdict in ("correct", "partial", "wrong") else None,
            taught=kind == "taught" or pkind == "taught",
            also=[a for a in dict.fromkeys(also) if a and a != concept],
        )
        hints = ev.get("hints", payload.get("hints"))
        item.hints = hints if isinstance(hints, int) else 0
        item.confidence = ev.get("confidence", payload.get("confidence"))
        item.item_type = self._item_type(ev, pkind, pid, problem)
        item.verified = self._verified(ev, kind)
        item.probe = bool(ev.get("variant_of")) and kind != "ask"
        if self._disputed(ev, kind, item):
            item.verdict = "partial"  # the key says no: half credit until a click says yes
        if kind != "ask":
            self._remember(item, pid)
        return item

    def _key_match(self, ev: dict) -> bool | None:
        """Does a grade's answer match its ask's answer_key? None when it has no key or answer."""
        key, answer = ev.get("answer_key"), ev.get("learner_answer")
        if not isinstance(key, str) or not isinstance(answer, str):
            return None
        return key_matches(key, answer)

    def _verified(self, ev: dict, kind: str) -> bool | str:
        """Was this settled by something other than the model's own verdict: the owner's click in
        the app (grader.client, server-stamped), an `external` source, a key the verdict agrees
        with (a match, or a wrong on a miss), or a spot_check click that kept it. A model-only
        verdict, a model-logged `problem_status` and a key the verdict went against are not.
        A key alone gives "key": the AI app wrote it, so it is weaker than a click."""
        if (
            ev.get("source") == "external"
            or (ev.get("grader") or {}).get("client") == APP_CLIENT
            or ev.get("id") in self.verified
        ):
            return True
        match = self._key_match(ev) if kind == "grade" else None
        key_agrees = match is True or (match is False and ev.get("verdict") == "wrong")
        return "key" if key_agrees else False

    def _disputed(self, ev: dict, kind: str, item: _Item) -> bool:
        """A grade the model passed that its own answer_key does not match, not yet kept by the
        owner: no full credit, so it cannot lift a concept to Solid."""
        return (
            kind == "grade"
            and item.verdict == "correct"
            and not item.verified
            and self._key_match(ev) is False
        )

    def _locate(self, ev: dict, payload: dict, problem) -> tuple:
        """(problem id, concept, secondary concepts) an event lands on, remaps followed."""
        obj = self.follow(
            ev.get("object")
            or _prefixed(payload.get("concept"), "concept")
            or ev.get("problem")
            or _prefixed(payload.get("problem"), "problem")
        )
        on_problem = isinstance(obj, str) and obj.startswith("problem:")
        pid = obj if on_problem else _prefixed(problem, "problem")
        concept = self.concept_of(
            _prefixed((self.linked(pid) or [None])[0], "concept") if on_problem else obj
        )
        raw = ev.get("also", payload.get("also"))
        raw = raw if isinstance(raw, list) else []
        also = [self.concept_of(_prefixed(a, "concept")) for a in [*raw, *self.linked(pid)[1:]]]
        return pid, concept, also

    def _verdict(self, ev: dict, payload: dict, pkind: str | None, pid: str | None):
        """The raw verdict an event carries, None for none, or `_PLAN` for a problem still to do."""
        day = ev.get("day")
        if ev.get("kind") == "grade" or pkind == "self_report":
            self.graded.add((pid, day))
            return ev.get("verdict", payload.get("verdict"))
        if pkind != "problem_status":
            return None
        status = payload.get("status")
        if status == "solved":
            # after that day's graded answer (a mock code phase) it is bookkeeping (board L2)
            return None if pid and (pid, day) in self.graded else "correct"
        return _PLAN if status == "todo" else None  # a plan is not evidence

    def _item_type(self, ev: dict, pkind: str | None, pid: str | None, problem) -> str | None:
        item_type = ev.get("item_type")
        if item_type is None and (problem or pkind == "problem_status"):
            # solving a problem applies the concept; re-solving one already solved correctly
            # on an earlier day recalls a remembered solution
            day = ev.get("day")
            return (
                "recall" if day and pid in self.solved and self.solved[pid] < day else "application"
            )
        return item_type

    def _remember(self, item: _Item, pid: str | None) -> None:
        """What a graded or taught item leaves for the later events of the same day."""
        day, concept = item.ev.get("day"), item.concept
        item.warm = (concept, day) in self.touched
        item.primed = (concept, day) in self.primed
        if item.taught or item.verdict is not None:
            self.touched.add((concept, day))
        if item.taught:
            self.primed.add((concept, day))
        if item.verdict == "correct":
            self.touched.update((a, day) for a in item.also)
            self.primed.update((a, day) for a in item.also)
            if pid:
                self.solved.setdefault(pid, cast(str, day))  # day: stamped by the server


_share: ContextVar[dict | None] = ContextVar("keepfold_levels_share", default=None)


@contextmanager
def sharing():
    """One rebuild's view of the log. Inside the block, `_items`, `fold` and `mistakes_as_of`
    over the same event objects and problem concepts read one resolved stream (void, regrade,
    remap and each event's concept done once) instead of resolving it again for each pass, and
    `planner.hidden` walks the vault once (it keeps its answer in the dict `shared()` gives).
    Nothing outlives the block; the log and the notes must not change while it is open."""
    token = _share.set({})
    try:
        yield
    finally:
        _share.reset(token)


def shared() -> dict | None:
    """The open `sharing()` block's dict (a pass keeps what it reads once under its own key), or
    None outside one."""
    return _share.get()


def _stream(
    events: Iterable[dict],
    problem_concepts: Mapping[str, str | list[str]] | None,
    share: bool = True,
) -> tuple[list[dict], list[_Item | None], _Items]:
    """The placed events, each one's `_Item` (None when it is not evidence) and the `_Items`
    state after the last one. Shared inside `sharing()` while the events are the same objects."""
    events = events if isinstance(events, list) else list(events)
    pcs = problem_concepts or {}
    cache = _share.get() if share else None
    hit = cache.get("s") if cache is not None else None
    if (
        hit
        and hit[3] == pcs
        and len(hit[0]) == len(events)
        and all(map(is_, hit[0], events, strict=True))
    ):
        return hit[1], hit[2], hit[4]
    evs = placed(events)
    resolver = _Items(pcs)
    resolver.remap = _remap_map(evs)
    resolver.verified = verified_grades(evs)
    resolver.asks = {e["id"]: _ask_fields(e) for e in evs if e.get("kind") == "ask"}
    its = [resolver.item(ev) for ev in evs]
    if cache is not None:
        cache["s"] = (list(events), evs, its, dict(pcs), resolver)  # a list of its own
    return evs, its, resolver


def _items(
    events: Iterable[dict],
    problem_concepts: Mapping[str, str | list[str]] | None,
) -> Iterator[_Item]:
    """Apply void, regrade and remap, resolve each event's concept, and pull out its verdict."""
    return (it for it in _stream(events, problem_concepts)[1] if it is not None)
