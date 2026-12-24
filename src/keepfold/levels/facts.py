"""What the whole log says about its own events, read once per view.

A void, a remap and a regrade change what earlier events fold to, so a fold of the log in order
needs them before the events they touch. `_facts` collects them; their digest rides in the
fold's `inputs`, so a change of any starts the fold over."""

from __future__ import annotations

import hashlib
import json

from .items import _remap_map, verified_grades
from .states import EVIDENCE_LOG_KINDS

__all__ = (
    "_Facts",
    "_BACK_KINDS",
    "_FACT_KINDS",
    "_FACTS",
    "_facts",
    "_matters",
)


class _Facts:
    """What the whole log says about the events in it, read once per view: the ids a void
    names, the remap map, and each regrade (a self_report whose `regrade_of` names a voided
    grade) as `placed` moves it, under that grade's id. A fold of a log in order needs these
    before the events they change, so they ride in the slot's `inputs`: when one changes the
    fold starts over."""

    __slots__ = ("voided", "remap", "at", "moved", "verified", "digest")

    def __init__(self, voided, remap, at, ooo=(), verified=frozenset()):
        self.voided, self.remap, self.at, self.verified = voided, remap, at, verified
        self.moved = {r["id"] for rs in at.values() for r in rs}
        self.digest = hashlib.blake2b(
            json.dumps(
                [
                    sorted(v for v in voided if isinstance(v, str)),
                    sorted(remap.items()),
                    sorted(at.items()),
                    list(ooo),
                    sorted(verified),
                ],
                sort_keys=True,
                default=str,
            ).encode(),
            digest_size=16,
        ).hexdigest()


# The kinds whose events change what earlier events fold to (a void, a remap, a regrade: a
# self_report with `regrade_of`): `_facts` reads them, and a disk slot is not resumed over a tail
# that holds one (`cold_ok`). One set, so the two cannot drift; grade and ask are read by
# `_facts` too (`ooo`) but only append.
_BACK_KINDS = frozenset({"void", "remap", "log:self_report", "log:spot_check"})
_FACT_KINDS = _BACK_KINDS | {"grade", "ask"}
_FACTS: dict[str, tuple] = {}


def _facts(view) -> _Facts:
    key = (view.token.uid, view.gen, view.ledger, view.kinds(_FACT_KINDS))
    hit = _FACTS.get("last")
    if hit is not None and hit[0] == key:
        return hit[1]
    voided = {e.get("ref") for e in view.of_kinds(("void",))}
    remap = _remap_map(view.of_kinds(("remap",)), voided)
    regrades = [
        e
        for e in view.of_kinds(("log:self_report",))
        if e["id"] not in voided
        and isinstance(e.get("payload"), dict)
        and isinstance(e["payload"].get("regrade_of"), str)
    ]
    at: dict[str, list[dict]] = {}
    all_grades = view.of_kinds(("grade",))
    if regrades:
        targets = {e["payload"]["regrade_of"] for e in regrades}
        grades = {e["id"]: e for e in all_grades if e["id"] in voided and e["id"] in targets}
        for e in regrades:
            if (o := grades.get(e["payload"]["regrade_of"])) is not None:
                at.setdefault(o["id"], []).append({**e, "day": o["day"], "ts": o["ts"]})
    # asks a live grade names from before them (a clock behind): `start` folds those grades with
    # the ask, so the ask ids ride in the digest and a change of them starts the fold over
    asked = {e["id"]: (e["ts"], e["id"]) for e in view.of_kinds(("ask",)) if e["id"] not in voided}
    ooo = sorted(
        {
            r
            for g in all_grades
            if g["id"] not in voided
            and isinstance(r := g.get("ref"), str)
            and r in asked
            and asked[r] > (g["ts"], g["id"])
        }
    )
    kept = verified_grades(e for e in view.of_kinds(("log:spot_check",)) if e["id"] not in voided)
    facts = _Facts(voided, remap, at, ooo, kept)
    _FACTS["last"] = (key, facts)
    return facts


def _matters(ev: dict) -> bool:
    """False for a `log` event `_Items.item` can do nothing with: no evidence kind and no
    object, problem, concept or also to land on (a touch, a chat_saved...)."""
    p = ev.get("payload")
    if not isinstance(p, dict):
        p = {}
    if p.get("kind") in EVIDENCE_LOG_KINDS:
        return True
    return bool(
        ev.get("object")
        or ev.get("problem")
        or ev.get("also")
        or p.get("concept")
        or p.get("problem")
        or p.get("also")
    )
