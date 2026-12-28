"""X6.8: does a fitted first-review prior (k+5)/(n+10) beat the shipped constant 0.5?

Pre-registration: docs/benchmarks/prereg/X6-8.md. Run: uv run python scripts/bench_first_review.py
Pure arithmetic on (day, pass) pairs; no vault, no model, no owner data."""

import json
import random
import statistics
from pathlib import Path

from keepfold import levels
from keepfold.learning_eval import _headline

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "events"
SEEDS, N, DAYS, RATE = 20, 400, 90, 0.27


def prior(k: int, n: int) -> float:
    return (k + 5) / (n + 10)


def skills(passes: list[int]) -> tuple[float, float, float]:
    """(skill of 0.5, of the fitted prior, the prior) on the later half; fit on the earlier."""
    half = len(passes) // 2
    q = prior(sum(passes[:half]), half)
    test = passes[half:]
    skill = lambda f: _headline([(f, y, float(y)) for y in test])["skill"]  # noqa: E731
    return skill(0.5), skill(q), q


def synthetic(seed: int, drift: bool) -> list[int]:
    rng = random.Random(seed)
    days = sorted(rng.randrange(DAYS) for _ in range(N))
    return [int(rng.random() < (RATE + 0.13 * d / DAYS if drift else RATE)) for d in days]


def fixture_passes() -> list[int]:
    """First graded primary item per concept in each committed event log, in log order."""
    out = []
    for f in sorted(FIXTURES.glob("*.jsonl")):
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        # the fixtures hold `at` and `fields`; the fold wants the stamped event
        evs = [
            {
                "id": f"e{i:05d}",
                "ts": r["at"],
                "day": r["at"][:10],
                "source": "tutor",
                **r.pop("fields"),
                **r,
            }
            for i, r in enumerate(rows)
        ]
        seen = set()
        for it in levels._items(evs, None):
            if it.verdict is None or it.concept is None or it.ev.get("kind") == "ask":
                continue
            if it.concept not in seen:
                out.append(int(it.verdict == "correct" and it.hints <= 1))
            seen.add(it.concept)
            if it.verdict == "correct":
                seen.update(it.also)
    return out


def main() -> None:
    for name, drift in (("stationary 0.27", False), ("drift 0.27 -> 0.40", True)):
        rows = [skills(synthetic(s, drift)) for s in range(SEEDS)]
        now, fit = (statistics.mean(r[i] for r in rows) for i in (0, 1))
        print(
            f"{name}: skill now {now:+.4f}  prior {fit:+.4f}  "
            f"mean q {statistics.mean(r[2] for r in rows):.3f}"
        )
    fx = fixture_passes()
    print(
        f"fixture first reviews: {len(fx)} (pass rate {sum(fx) / max(1, len(fx)):.2f}); "
        + ("under 30: INFO only" if len(fx) < 30 else str(skills(fx)))
    )


if __name__ == "__main__":
    main()
