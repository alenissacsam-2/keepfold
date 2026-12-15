"""The generator's random source and its date helpers.

`R` is the only source of randomness: a seeded `random.Random` used through `random()` alone,
so a stdlib change to sample, choice or shuffle can never change the dataset. Used by `World`
and its stratum mixins; nothing here reads a clock or a locale.
"""

import random
from datetime import date, timedelta


class R:
    """The few random operations the generator needs, on top of `random()` alone, so a change
    in the stdlib's sample/choice/shuffle algorithms can never change the dataset."""

    def __init__(self, key: str):
        self.r = random.Random(key)

    def below(self, n: int) -> int:
        return int(self.r.random() * n)

    def between(self, a: int, b: int) -> int:
        return a + self.below(b - a + 1)

    def pick(self, seq):
        return seq[self.below(len(seq))]

    def sample(self, seq, k: int) -> list:
        pool, out = list(seq), []
        for _ in range(k):
            out.append(pool.pop(self.below(len(pool))))
        return out

    def chance(self, p: float) -> bool:
        return self.r.random() < p


def iso(d: date) -> str:
    return d.isoformat()


def next_wd(base: date, wd: int) -> date:
    """First date strictly after base that falls on weekday wd (Monday is 0)."""
    d = base + timedelta(days=1)
    while d.weekday() != wd:
        d += timedelta(days=1)
    return d


def last_wd(base: date, wd: int) -> date:
    """Latest date strictly before base that falls on weekday wd."""
    d = base - timedelta(days=1)
    while d.weekday() != wd:
        d -= timedelta(days=1)
    return d
