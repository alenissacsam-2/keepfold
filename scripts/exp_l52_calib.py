"""L52 (X6.9): does a calibration-adjusted predicted_p (and due test) beat the raw model?

Seeded, offline, no model, no vault. Rules and bars: docs/benchmarks/prereg/L52.md.

    uv run python scripts/exp_l52_calib.py
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

from fsrs import Card

from keepfold.levels.rating import _CURVE, _retrievability

N_C, DAYS, CAP, SEEDS, DUE = 20, 90, 3, 100, 0.8
PROBES = range(61, DAYS, 4)
GRID = [i * 0.25 for i in range(-6, 7)]  # ln k
PRIOR_SD = 0.7
_DECAY = -_CURVE.parameters[20]
_FACTOR = 0.9 ** (1 / _DECAY) - 1
_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def real_p(s: float, t: float) -> float:
    """The real FSRS-6 forgetting curve the product's predicted_p reads."""
    return _retrievability(
        _CURVE, Card(card_id=1, stability=s, last_review=_T0), _T0 + timedelta(days=t)
    )


def fast_p(s: float, t: float) -> float:
    """The same curve inline, for the fit grid (tests pin it to real_p)."""
    return (1 + _FACTOR * t / s) ** _DECAY


def generate_student(seed: int) -> dict:
    """All randomness pre-drawn, so both arms live the same student."""
    r = random.Random(seed)
    bias = r.gauss(0, 0.6)
    tbias = [bias + r.gauss(0, 0.4) for _ in range(2)]
    return {
        "type": [r.randrange(2) for _ in range(N_C)],
        "tbias": tbias,
        "s0": [math.exp(math.log(4) + 0.4 * r.gauss(0, 1)) for _ in range(N_C)],
        "learn": [r.randint(0, 14) for _ in range(N_C)],
        "skip": [r.random() < 0.15 for _ in range(DAYS)],
        "u": [[r.random() for _ in range(DAYS)] for _ in range(N_C)],
        "pu": [[r.random() for _ in PROBES] for _ in range(N_C)],
    }


def fit_lnk(obs: list[tuple[float, float, bool]]) -> float:
    """MAP ln k on a grid: log-loss of (t, S_m, ok) plus a Gaussian prior; only past reviews."""
    best, best_l = 0.0, math.inf
    for g in GRID:
        k = math.exp(g)
        loss = g * g / (2 * PRIOR_SD**2)
        for t, s, ok in obs:
            p = min(max(fast_p(k * s, t), 1e-6), 1 - 1e-6)
            loss -= math.log(p if ok else 1 - p)
        if loss < best_l:
            best, best_l = g, loss
    return best


class Sim:
    """One student's 90 days under one arm; the model state is s_m (stability) and last (day)."""

    def __init__(self, fx: dict, arm: str) -> None:
        self.fx, self.arm = fx, arm
        self.s_m: dict[int, float] = {}
        self.last: dict[int, int] = {}
        self.n = dict.fromkeys(range(N_C), 0)
        self.obs: list[list] = [[], []]
        self.scale = [1.0, 1.0]
        self.got: list[tuple[float, bool]] = []

    def true_p(self, c: int, t: float) -> float:
        """True recall of concept c, t days after its last review."""
        return real_p(math.exp(self.fx["tbias"][self.fx["type"][c]]) * self.s_m[c], t)

    def pred(self, c: int, d: int) -> float:
        """The arm's predicted_p for concept c on day d."""
        return real_p(self.scale[self.fx["type"][c]] * self.s_m[c], d - self.last[c])

    def probe(self, d: int) -> None:
        """Record (predicted p, outcome) per learned concept; no state change."""
        i = list(PROBES).index(d)
        for c in self.last:
            p = min(max(self.pred(c, d), 1e-6), 1 - 1e-6)
            self.got.append((p, self.fx["pu"][c][i] < self.true_p(c, d - self.last[c])))

    def review(self, c: int, d: int) -> None:
        """One review: a true-recall outcome, then the model's stability update."""
        t, ty = d - self.last[c], self.fx["type"][c]
        self.n[c] += 1
        ok = self.fx["u"][c][self.n[c]] < self.true_p(c, t)
        self.obs[ty].append((t, self.s_m[c], ok))
        self.s_m[c] = min(400.0, max(0.3, self.s_m[c] * (2.0 if ok else 0.6)))
        self.last[c] = d

    def day(self, d: int) -> None:
        for c in range(N_C):
            if self.fx["learn"][c] == d:
                self.s_m[c], self.last[c] = self.fx["s0"][c], d
        if self.arm == "calib" and d % 7 == 0:
            self.scale = [math.exp(fit_lnk(o)) if o else 1.0 for o in self.obs]
        if d in PROBES:
            self.probe(d)
        if self.fx["skip"][d]:
            return
        for _, c in sorted((self.pred(c, d), c) for c in self.last if self.pred(c, d) < DUE)[:CAP]:
            self.review(c, d)


def run(fx: dict, arm: str) -> dict:
    sim = Sim(fx, arm)
    for d in range(DAYS):
        sim.day(d)
    got = sim.got
    return {
        "brier": sum((p - y) ** 2 for p, y in got) / len(got),
        "logloss": -sum(math.log(p if y else 1 - p) for p, y in got) / len(got),
        "recall": sum(sim.true_p(c, DAYS - sim.last[c]) for c in sim.last) / N_C,
    }


def boot(diffs: list[float]) -> tuple[float, float]:
    """(mean, 2.5th percentile) of the mean over 10,000 seed resamples, seed 0."""
    r, n = random.Random(0), len(diffs)
    means = sorted(sum(diffs[r.randrange(n)] for _ in range(n)) / n for _ in range(10_000))
    return sum(diffs) / n, means[249]


def main() -> None:
    res = {a: [run(generate_student(s), a) for s in range(SEEDS)] for a in ("current", "calib")}
    for a in res:
        print(
            a,
            {
                k: round(sum(x[k] for x in res[a]) / SEEDS, 4)
                for k in ("brier", "logloss", "recall")
            },
        )
    pair = list(zip(res["current"], res["calib"], strict=True))
    bm, blo = boot([a["brier"] - b["brier"] for a, b in pair])
    rm, rlo = boot([b["recall"] - a["recall"] for a, b in pair])
    print(f"Brier A - B: {bm:+.4f} (2.5th pct {blo:+.4f})")
    print(f"recall B - A: {rm:+.4f} (2.5th pct {rlo:+.4f})")
    print("VERDICT:", "PASS" if bm >= 0.005 and blo > 0 and rm >= 0 else "FAIL")


if __name__ == "__main__":
    main()
