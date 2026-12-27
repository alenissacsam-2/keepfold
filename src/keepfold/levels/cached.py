"""The cached whole-log fold: what the rest of Keepfold calls.

`replay` folds a vault's log through foldcache (a few new events or a new day cost little) and
`last_questions` reads the last question per concept from the same fold. `SPEC` names every
module of this package, because foldcache hashes their source into its disk memos.
`problem_concepts` reads the problem notes' concepts, once per change of those files."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from keepfold import events as _events
from keepfold import foldcache, trust
from keepfold.events import EventLog

from .accumulator import _Acc
from .facts import _BACK_KINDS, _facts
from .folds import fold, fold_last_questions
from .items import _ask_fields
from .states import ConceptState, MistakeState

__all__ = (
    "_LAST",
    "_AnyLog",
    "SOURCES",
    "SPEC",
    "_Ctx",
    "_Levels",
    "_folded",
    "last_questions",
    "replay",
    "_own",
    "problem_concepts",
)


# F1, in memory only, one vault at a time (a server has one; tests make hundreds), the slot
# replaced whole by one assignment:
# "problems": ((the vault root, its problem files' (path, mtime_ns, size)), problem_concepts)
_LAST: dict[str, tuple] = {}


class _AnyLog(frozenset):
    """The kind keys the levels fold reads: its own and every `log:<payload kind>`, because a
    log of any payload kind that names an object lands on a concept."""

    def __contains__(self, key) -> bool:
        return frozenset.__contains__(self, key) or (
            isinstance(key, str) and key.startswith("log:")
        )


# foldcache hashes one file per module name, and a package's name is only its __init__.py, so every
# submodule is named: a change to any of them changes the code hash that keys the stored states
SOURCES = (
    "keepfold.levels",
    *(f"keepfold.levels.{p.stem}" for p in sorted(Path(__file__).parent.glob("[a-z]*.py"))),
)

SPEC = foldcache.Spec(
    "levels",
    (*SOURCES, "keepfold.events", "keepfold.foldcache"),
    _AnyLog({"ask", "grade", "taught", "void", "remap"}),
    "none",
    False,
)


class _Ctx:
    """What a levels `get` is given besides the view: the problem notes' concepts and the
    concepts of an exam soon."""

    __slots__ = ("view", "pcs", "high")

    def __init__(self, view, pcs, high):
        self.view, self.pcs, self.high = view, pcs or {}, frozenset(high or ())


class _Levels:
    """foldcache's Resumable for the levels fold. `today` is a day, then "|" and a digest of
    the exam concepts when there are some, or None for the last questions alone."""

    def start(self, ctx):
        """A fresh accumulator with the log's facts and every live ask bound."""
        s = _Acc(ctx.pcs)
        s.bind(_facts(ctx.view))
        # every live ask up front, as `fold` has them: a grade that sorts before its ask
        # still takes the ask's fields
        s.resolver.asks = {
            e["id"]: _ask_fields(e) for e in ctx.view.of_kinds(("ask",)) if e["id"] not in s.voided
        }
        return s

    def feed(self, s, ev):
        """Give the accumulator one event."""
        s.feed(ev)

    def back_ref(self, s, ev):
        """Does this event change something already folded?"""
        return s.back_ref(ev)

    def finish(self, s, ctx, today):
        """The states as of the day in `today`, or only the last questions when it is None."""
        if today is None:
            return {}, {}, dict(s.last_q)
        day, _, _ = today.partition("|")
        return (*s.result(day, ctx.high), dict(s.last_q))

    def dump(self, s):
        """The accumulator as JSON-safe data."""
        return s.dump()

    def load(self, d):
        """The accumulator `dump` wrote."""
        return _Acc.load(d)

    def carry(self, old, new):
        """An older dump with the newer one's schedule memo: a memo entry is exact for any log
        (its key names the items), and a checkpoint slot would otherwise fold every concept's
        schedule again."""
        return {**old, "memo": {**old["memo"], **new["memo"]}}

    def inputs(self, ctx):
        """The problem notes' concepts, the facts of the log and the chain of views: a change
        of any starts the fold over."""
        return hashlib.blake2b(
            json.dumps(
                [ctx.pcs, _facts(ctx.view).digest, ctx.view.token.uid], sort_keys=True
            ).encode(),
            digest_size=16,
        ).hexdigest()

    def disk_inputs(self, ctx):
        """`inputs` for a disk slot, from the problem notes' concepts alone: a new process has
        no view to read the facts of the log from."""
        return hashlib.blake2b(
            json.dumps(ctx.pcs, sort_keys=True).encode(), digest_size=16
        ).hexdigest()

    def cold_ok(self, tail):
        """A tail a loaded state can take: no void, remap or regrade, whose effect reaches back
        over the events the state folded."""
        return not any(
            _events.kind_key(e) in _BACK_KINDS
            and (
                e.get("kind") != "log"
                or "regrade_of" in e["payload"]
                or e["payload"].get("kind") == "spot_check"
            )
            for e in tail
        )


foldcache.register(SPEC, _Levels())


def _folded(vault, today: str | None, high: Iterable[str] | None = None):
    """The cached fold of the vault's whole log: (concepts, mistakes, last questions)."""
    high = frozenset(high or ())
    token = (
        None
        if today is None
        else (
            today
            if not high
            else f"{today}|"
            + hashlib.blake2b("\n".join(sorted(high)).encode(), digest_size=8).hexdigest()
        )
    )
    pcs = problem_concepts(vault)
    if trust.load(vault):
        # shortcut: while an app is untrusted the fold runs over the log minus its events, from
        # scratch each time and kept nowhere (the caches hold the whole log); upgrade to a
        # cache keyed on the untrusted names if a vault lives long with one
        evs = trust.counted(vault, list(EventLog(vault).iter_events()))
        return fold_last_questions(evs, today or _events.local_day(datetime.now(UTC)), pcs, high)
    if (hit := foldcache.cold(vault, SPEC, _Ctx(None, pcs, high), token)) is not None:
        return hit  # a disk slot and the event files' tails: no view built
    view = EventLog(vault).view()
    return foldcache.get(view, SPEC, _Ctx(view, pcs, high), token, vault)


def last_questions(vault) -> dict[str, str]:
    """concept -> the last question asked on it (ask or grade events), raw untrusted text."""
    return dict(_folded(vault, None)[2])


def replay(
    vault,
    today: str | None = None,
    events: Iterable[dict] | None = None,
    high_retention: set[str] | None = None,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
    """Fold the vault's event log (or `events`); problem primaries come from problems/*.md.
    The log goes through foldcache: a day or exam change, or a few new events, costs little."""
    today = today or _events.local_day(datetime.now(UTC))
    if events is not None:
        return fold(events, today, problem_concepts(vault), high_retention)
    states, mistakes, _ = _folded(vault, today, high_retention)
    return _own(states), _own(mistakes)


def _own(states: dict) -> dict:
    """A copy the caller may change (new state objects, their own lists, dicts and sets): the
    cache keeps its states as folded. A fraction of deepcopy's cost; the field types are pinned
    by tests/test_replay_cache.py so a new mutable kind cannot slip past."""
    out = {}
    for k, st in states.items():
        st = out[k] = copy.copy(st)
        for name, v in vars(st).items():
            if isinstance(v, (list, dict, set)):
                setattr(st, name, copy.copy(v))
    return out


def problem_concepts(vault) -> dict[str, list[str]]:
    """problem id -> its concept ids, primary first (the rest earn `also` credit)."""
    from keepfold.index import _edge_targets  # index imports levels

    files = []
    for e in vault.note_entries("problem"):  # the listing's data, as Index._scan reads it
        try:
            st = e.stat()  # before the parse: a change after it misses next time
        except OSError:
            continue
        files.append((e.path, st.st_mtime_ns, st.st_size))
    sig = (vault.root, files)
    hit = _LAST.get("problems")
    if hit is None or hit[0] != sig:
        hit = _LAST["problems"] = (
            sig,
            {
                note.id: cs
                for note in vault.iter_notes("problem")
                if (cs := _edge_targets(note.fields.get("concepts") or []))
            },
        )
    return {k: list(v) for k, v in hit[1].items()}  # the caller's own copy
