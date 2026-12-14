"""Held-out check of fact_harvest.tier0 on tests/fixtures/harvest_holdout.json (214 turns of a
made-up Thrissur placement-prep student, written blind to the finder; never tune against it: tune
on harvest_eval.json and only re-measure here).
Measured: English (194 turns) precision 95.8%, recall 81.2% (69 of 85), hypothetical FP 0%,
reaction FP 0%, flips 0, TARGETS met (before the L8 rules: 97.9% / 54.1%). Code-mixed (20 turns,
hi-Latn and ml-Latn): precision 71.4% (5 of 7), recall 38.5% (5 of 13), no hypothetical or
reaction FP (before: nothing extracted, 0 of 13). All 214: precision 93.7%, recall 75.5%."""

import json
from pathlib import Path

from keepfold import fact_harvest

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "harvest_holdout.json")
                   .read_text(encoding="utf-8"))["items"]
ENGLISH = [i for i in ITEMS if "lang" not in i]
MIXED = [i for i in ITEMS if "lang" in i]
ENGLISH_RECALL, MIXED_RECALL = 0.79, 0.365  # the measured value minus 2 points


def test_set_shape():
    assert len(ITEMS) >= 150 and len(MIXED) >= 15
    assert {i["lang"] for i in MIXED} == {"hi-Latn", "ml-Latn"}


def test_english_holdout_meets_targets():
    r = fact_harvest.evaluate(ENGLISH)
    assert fact_harvest.meets(r), r


def test_english_holdout_recall_floor():
    r = fact_harvest.evaluate(ENGLISH)
    assert r["recall"] >= ENGLISH_RECALL, (
        f"held-out English recall {r['recall']:.1%} fell under the floor: raise when the "
        f"finder improves; never lower")


def test_code_mixed_holdout_is_safe():
    r = fact_harvest.evaluate(MIXED)
    assert r["flips"] == 0
    assert r["hypothetical_fp"] <= 0.02
    assert r["reaction_fp"] <= 0.02


def test_code_mixed_holdout_recall_floor():
    r = fact_harvest.evaluate(MIXED)
    assert r["recall"] >= MIXED_RECALL, (
        f"held-out code-mixed recall {r['recall']:.1%} fell under the floor: raise when the "
        f"finder improves; never lower")
