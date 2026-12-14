"""Held-out check of fact_harvest.tier0 on tests/fixtures/harvest_holdout.json (214 turns of a
made-up Thrissur placement-prep student, written blind to the finder; never tune against it).
Measured: English (194 turns) precision 97.9%, recall 54.1%, hypothetical FP 0%, reaction FP 0%,
flips 0, TARGETS met. Code-mixed (20 turns, hi-Latn and ml-Latn): precision 100% (nothing
extracted), recall 0% (0 of 13). All 214: precision 97.9%, recall 46.9%."""

import json
from pathlib import Path

from keepfold import fact_harvest

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "harvest_holdout.json")
                   .read_text(encoding="utf-8"))["items"]
ENGLISH = [i for i in ITEMS if "lang" not in i]
MIXED = [i for i in ITEMS if "lang" in i]


def test_set_shape():
    assert len(ITEMS) >= 150 and len(MIXED) >= 15
    assert {i["lang"] for i in MIXED} == {"hi-Latn", "ml-Latn"}


def test_english_holdout_meets_targets():
    r = fact_harvest.evaluate(ENGLISH)
    assert fact_harvest.meets(r), r


def test_code_mixed_holdout_is_safe():
    """Reported, not a target: precision 100% (nothing extracted), recall 0% (0 of 13)."""
    r = fact_harvest.evaluate(MIXED)
    assert r["flips"] == 0
    assert r["hypothetical_fp"] <= 0.02
