"""Lite bisection (X6.2, flag `study.bisect`): a failed item rests on several concepts; probe
halves of the set to find the one that is weak. A pure state machine: the caller asks `probe`
for the concepts to test next, feeds back each probe's pass/fail with `record`, and reads
`culprit` once one concept is left. A half is clean only when all `probes` probes on it pass
(a failing probe settles it early); a clean left half means the culprit is on the right.
Synthetic accuracy (tests/test_bisect.py, one probe per half; two probes add about 1 point for
one culprit and lose a little for two): 100% noise-free, 83% / 93% (1 / 2 culprits) at slip .05
and guess .10, 68% / 86% at .10 / .20."""

from __future__ import annotations


class Bisect:
    def __init__(self, concepts: list[str], probes: int = 1):
        self.left = list(dict.fromkeys(concepts))  # the candidates, in item order
        self.need = probes
        self.passed = 0  # clean probes so far on the current half

    @property
    def half(self) -> list[str]:
        return self.left[: len(self.left) // 2]

    @property
    def probe(self) -> list[str] | None:
        """The concepts the next probe question should cover, None when the culprit is found."""
        return self.half if len(self.left) > 1 else None

    @property
    def culprit(self) -> str | None:
        return self.left[0] if len(self.left) == 1 else None

    def record(self, passed: bool) -> None:
        """Feed the verdict of a probe on `probe`."""
        if len(self.left) < 2:
            return
        h = len(self.left) // 2
        if not passed:
            self.left, self.passed = self.left[:h], 0
        else:
            self.passed += 1
            if self.passed >= self.need:
                self.left, self.passed = self.left[h:], 0
