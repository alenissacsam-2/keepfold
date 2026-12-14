"""Precision and recall of the deterministic chat-to-card harvest (fact_harvest.tier0, no model)
on tests/fixtures/harvest_precision/harvest_precision.jsonl; the page is docs/benchmarks/harvest.md.
Matching rule: an output card matches a gold card when the kind (about-me page) is equal and the
value has the same content words (review._bag) and polarity. Floors are the measured value rounded
down to 0.05. Pure functions over fixture text: nothing is written."""

import json
from collections import defaultdict
from pathlib import Path

from keepfold import fact_harvest, review

FILE = Path(__file__).parent / "fixtures" / "harvest_precision" / "harvest_precision.jsonl"
ROWS = [json.loads(line) for line in FILE.read_text(encoding="utf-8").splitlines()][1:]
FLOORS = {"precision": 0.75, "recall": 0.70, "lenient_precision": 0.90, "lenient_recall": 0.80}


def _key(kind: str, value: str, strict: bool = True) -> tuple:
    return (kind if strict else "", review._bag(value), review.negated(value))


def score(rows=ROWS, strict: bool = True) -> dict:
    """Overall and per-category counts plus every miss: tp, fp, fn, and the lists."""
    tally = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    fps, fns = [], []
    for r in rows:
        want = {_key(g["kind"], g["value"], strict): g for g in r["gold"]}
        out = fact_harvest.tier0([r["turn"]])
        got = {_key(page, fact, strict): (page, fact) for page, fact, _ in out}
        for k, (page, fact) in got.items():
            hit = k in want
            for t in (tally[r["category"]], tally["ALL"]):
                t["tp" if hit else "fp"] += 1
            if not hit:
                fps.append((r, f"{page}: {fact}"))
        for k, g in want.items():
            if k not in got:
                for t in (tally[r["category"]], tally["ALL"]):
                    t["fn"] += 1
                fns.append((r, f"{g['kind']}: {g['value']}"))
    return {"tally": dict(tally), "fps": fps, "fns": fns}


def rates(t: dict) -> tuple[float, float]:
    p = t["tp"] / (t["tp"] + t["fp"]) if t["tp"] + t["fp"] else 1.0
    r = t["tp"] / (t["tp"] + t["fn"]) if t["tp"] + t["fn"] else 1.0
    return p, r


def test_fixture_shape():
    assert len(ROWS) >= 60 and len({r["id"] for r in ROWS}) == len(ROWS)
    assert {"fact", "question", "hypothetical", "other", "quote", "joke", "assistant", "negation",
            "change", "mixed"} <= {r["category"] for r in ROWS}
    assert any(r["gold"] for r in ROWS) and any(not r["gold"] for r in ROWS)


def test_precision_and_recall_floors():
    p, r = rates(score()["tally"]["ALL"])
    assert p >= FLOORS["precision"], f"precision {p:.3f} fell under the floor"
    assert r >= FLOORS["recall"], f"recall {r:.3f} fell under the floor"


def test_kind_ignored_floors():
    """The same score with the page left out of the match: a wrong page is not a wrong fact."""
    p, r = rates(score(strict=False)["tally"]["ALL"])
    assert p >= FLOORS["lenient_precision"] and r >= FLOORS["lenient_recall"], (p, r)
