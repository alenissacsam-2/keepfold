"""Score Tier 0 over labelled turns (`keepfold eval harvest-facts`).

In: the eval file's items. Out: counts, precision, recall and the false-positive rates `meets`
compares with TARGETS."""

from __future__ import annotations

from keepfold import review

from . import rules

__all__ = (
    "TARGETS",
    "UNREAL",
    "evaluate",
    "meets",
)


TARGETS = {
    "precision": 0.9,
    "hypothetical_fp": 0.02,
    "reaction_fp": 0.02,
    "flips": 0,
}  # the targets `meets` checks
UNREAL = ("hypothetical", "roleplay")  # the eval kinds whose turns state nothing true


def evaluate(items: list[dict]) -> dict:
    """Tier 0 over labelled turns ({kind, turn, expect: [fact], held?}, the eval file's
    `items`). An extracted fact is right when its content words (review._bag) and polarity
    equal an expected one's, a flip when only its polarity differs. Returns counts and
    precision, recall, hypothetical_fp (the share of UNREAL turns with any fact), reaction_fp
    (the same for "reaction" turns: a reaction to the chat's own output), flips and
    held_missed (a promotion's fact not held for the Review)."""

    def key(f: str) -> tuple:
        return review._bag(f), review.negated(f)

    n = {
        "turns": len(items),
        "extracted": 0,
        "right": 0,
        "expected": 0,
        "found": 0,
        "unreal": 0,
        "unreal_hit": 0,
        "reaction": 0,
        "reaction_hit": 0,
        "flips": 0,
        "held_missed": 0,
    }
    for it in items:
        want = {key(f) for f in it.get("expect") or ()}
        got = rules.tier0([it["turn"]])
        keys = {key(f) for _, f, _ in got}
        n["extracted"] += len(got)
        n["right"] += sum(k in want for k in keys)
        n["expected"] += len(want)
        n["found"] += len(want & keys)
        n["flips"] += sum(k not in want and any(k[0] == w[0] for w in want) for k in keys)
        if it.get("kind") in UNREAL:
            n["unreal"] += 1
            n["unreal_hit"] += bool(got)
        if it.get("kind") == "reaction":
            n["reaction"] += 1
            n["reaction_hit"] += bool(got)
        if it.get("held"):
            n["held_missed"] += sum(not held for *_, held in got)
    return {
        **n,
        "precision": n["right"] / n["extracted"] if n["extracted"] else 1.0,
        "recall": n["found"] / n["expected"] if n["expected"] else 1.0,
        "hypothetical_fp": n["unreal_hit"] / n["unreal"] if n["unreal"] else 0.0,
        "reaction_fp": n["reaction_hit"] / n["reaction"] if n["reaction"] else 0.0,
    }


def meets(r: dict) -> bool:
    """Does an `evaluate` report reach TARGETS?"""
    return (
        r["precision"] >= TARGETS["precision"]
        and r["flips"] <= TARGETS["flips"]
        and r["hypothetical_fp"] <= TARGETS["hypothetical_fp"]
        and r["reaction_fp"] <= TARGETS["reaction_fp"]
    )
