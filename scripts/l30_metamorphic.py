"""L30 fixture: 30 learners (20 understand, 10 memorised one form), old fold vs the probe rule.

Run: `uv run python scripts/l30_metamorphic.py`. Prints the numbers `docs/benchmarks/prereg/L30.md`
holds the bar for. No model, no vault, seed 0."""

from __future__ import annotations

import hashlib
import json
import random

from keepfold.levels import fold
from keepfold.levels.states import state_name

TODAY = "2026-11-12"


def _ev(learner: str, n: int, day: int, verdict: str, *, probe: bool = False) -> dict:
    ev = {
        "id": f"{learner}-{day:02}-{n:02}",
        "ts": f"2026-11-{day:02}T12:{n:02}:00Z",
        "day": f"2026-11-{day:02}",
        "kind": "grade",
        "source": "external",
        "object": f"concept:{learner}",
        "verdict": verdict,
        "item_type": "application",
    }
    if probe:
        ev["variant_of"] = f"ask-{learner}"
    return ev


def learner(i: int, rng: random.Random) -> tuple[list[dict], bool]:
    """(events, understands). Learners 0-19 understand, 20-29 memorised."""
    name = f"l{i:02}"
    evs = []
    for day in (1, 8):
        evs += [_ev(name, n, day, "correct") for n in range(rng.choice((4, 5)))]
    if i < 20:  # correct probe, bundled with day 8 or alone on day 9
        day = 8 if i % 2 else 9
        evs.append(_ev(name, 9, day, "correct", probe=True))
    else:
        k = i - 20
        day = 4 if k < 4 else 8 if k < 7 else 9  # earlier alone, bundled, last day alone
        evs.append(_ev(name, 9, day, "wrong", probe=True))
    return evs, i < 20


def _solid(events: list[dict], concept: str) -> bool:
    st = fold(events, TODAY)[0].get(concept)
    return st is not None and state_name(st) == "solid"


def main() -> None:
    rng = random.Random(0)
    data = [learner(i, rng) for i in range(30)]
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    rows = {}
    for arm in ("old", "new"):
        tp = fp = 0
        for i, (evs, understands) in enumerate(data):
            use = (
                evs
                if arm == "new"
                else [{k: v for k, v in e.items() if k != "variant_of"} for e in evs]
            )
            if _solid(use, f"l{i:02}"):
                tp, fp = tp + understands, fp + (not understands)
        rows[arm] = (tp, fp, tp / (tp + fp) if tp + fp else 0.0, tp / 20)
    print("fixture sha256", digest)
    for arm, (tp, fp, prec, rec) in rows.items():
        line = f"{arm}: understanders Solid {tp}/20, memorisers Solid {fp}/10, "
        print(line + f"precision {prec:.3f}, recall {rec:.3f}")


if __name__ == "__main__":
    main()
