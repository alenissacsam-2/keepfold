"""L36 (X8.11): does the planner's `_risk_boost` cut expected recall loss on a fixture student?

Seeded, offline, no model, no vault. Rules and bars: docs/benchmarks/prereg/L36.md.

    uv run python scripts/exp_l36_student.py
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from keepfold.planner import daily

N_CONCEPTS, DAYS, CAP, SEEDS = 30, 80, 3, 200
DUE_BELOW = 0.7  # the planner calls a concept due when its estimated recall is under this
DUE_AT = -math.log(DUE_BELOW)  # ... that is, t > DUE_AT * S_est
START = date(2026, 1, 1)


def generate_student(seed: int) -> dict:
    """The fixture: all randomness pre-drawn, so every arm lives the same student."""
    r = random.Random(seed)
    ids = [f"c{i:02d}" for i in range(N_CONCEPTS)]
    tests = {c: float(r.choice((1, 2, 3))) for c in r.sample(ids, 10)}
    return {
        "ids": ids,
        "s0": {c: math.exp(math.log(6) + 0.5 * r.gauss(0, 1)) for c in ids},
        "learn": {c: r.randint(0, 15) for c in ids},
        "skip": [r.random() < 0.25 for _ in range(DAYS)],
        "u": {c: [r.random() for _ in range(DAYS)] for c in ids},
        "noise": {c: [math.exp(0.4 * r.gauss(0, 1)) for _ in range(DAYS)] for c in ids},
        "tests": tests,
        "weak": r.sample(ids, 3),
    }


def _arm_order(arm, day, last, s_est, *, boost, plan):
    due = [c for c in last if day - last[c] > DUE_AT * s_est[c]]
    if arm == "overdue":
        return sorted(due, key=lambda c: (-((day - last[c]) - DUE_AT * s_est[c]), c))
    b = boost if arm == "current" else {}
    return sorted(due, key=lambda c: (-daily._risk(plan, c, b), c))


def run(fx: dict, arm: str) -> tuple[float, float]:
    """(exam-weighted recall, unweighted mean recall) at the exam day under the true model."""
    exam = lambda vault: [{"id": "ex", "tests": fx["tests"]}]  # noqa: E731  # the one fixture exam
    # patched only for the run: left set, it broke test_planner's boost test on whichever xdist
    # worker ran this one first (it read no assessment page, so the boost came back empty)
    with mock.patch.object(daily, "assessments", exam):
        return _run(fx, arm)


def _run(fx: dict, arm: str) -> tuple[float, float]:
    ids = fx["ids"]
    catalog = SimpleNamespace(entries={c: SimpleNamespace(kind="concept") for c in ids})
    events = [
        {
            "id": "w",
            "day": (START + timedelta(days=66)).isoformat(),
            "payload": {"kind": "assessment_result", "outcome": "pass", "felt_weak": fx["weak"]},
        }
    ]
    s_true, last, s_est, n = {}, {}, {}, dict.fromkeys(ids, 0)
    for d in range(DAYS):
        today = START + timedelta(days=d)
        for c in ids:
            if fx["learn"][c] == d:
                s_true[c], last[c] = fx["s0"][c], d
                s_est[c] = s_true[c] * fx["noise"][c][0]
        if fx["skip"][d]:
            continue
        upcoming = [
            {"days": DAYS - d, "private": False, "company": "", "id": "ex", "tests": fx["tests"]}
        ]
        clock = daily._exam_clock(catalog, upcoming)
        boost = daily._risk_boost(None, catalog, events, today, clock)
        states = {
            c: SimpleNamespace(retrievability=math.exp((last[c] - d) / s_est[c])) for c in last
        }
        plan = SimpleNamespace(states=states, day=today)
        for c in _arm_order(arm, d, last, s_est, boost=boost, plan=plan)[:CAP]:
            n[c] += 1
            ok = fx["u"][c][n[c]] < math.exp((last[c] - d) / s_true[c])
            s_true[c] = max(1.0, s_true[c] * (2.0 if ok else 0.6))
            s_est[c] = s_true[c] * fx["noise"][c][n[c]]
            last[c] = d
    rec = {c: math.exp((last[c] - DAYS) / s_true[c]) for c in ids}
    w = fx["tests"]
    return sum(w[c] * rec[c] for c in w) / sum(w.values()), sum(rec.values()) / len(ids)


def boot(diffs: list[float]) -> tuple[float, float]:
    """(mean, 2.5th percentile) of the mean over 10,000 seed resamples, seed 0."""
    r, n = random.Random(0), len(diffs)
    means = sorted(sum(diffs[r.randrange(n)] for _ in range(n)) / n for _ in range(10_000))
    return sum(diffs) / n, means[249]


def main() -> None:
    res = {
        a: [run(generate_student(s), a) for s in range(SEEDS)]
        for a in ("current", "none", "overdue")
    }
    for k, name in ((0, "exam-weighted"), (1, "unweighted")):
        for a in res:
            print(f"{name} {a}: mean {sum(x[k] for x in res[a]) / SEEDS:.4f}")
        for a, b in (("current", "none"), ("current", "overdue")):
            m, lo = boot([x[k] - y[k] for x, y in zip(res[a], res[b], strict=True)])
            print(f"{name} {a} - {b}: {m:+.4f}  (2.5th pct {lo:+.4f})")
    m, lo = boot([x[0] - y[0] for x, y in zip(res["current"], res["none"], strict=True)])
    print("VERDICT:", "PASS" if m >= 0.01 and lo > 0 else "FAIL")


if __name__ == "__main__":
    main()
