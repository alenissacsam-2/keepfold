"""The grader canary fixture keeps its shape: 4 subjects x (20 planted + 10 control), none keyed."""

import json
from collections import Counter
from pathlib import Path

from keepfold.answer_key import key_matches

FIXTURE = Path(__file__).parent / "fixtures" / "grader_canaries.jsonl"


def test_shape_and_plants_never_match_the_key():
    rows = [json.loads(x) for x in FIXTURE.read_text(encoding="utf-8").splitlines()]
    assert Counter((r["subject"], r["planted"]) for r in rows) == {
        (s, p): 20 if p else 10
        for s in ("maths", "physics", "history", "spanish")
        for p in (True, False)
    }
    assert not [r for r in rows if r["planted"] and key_matches(r["key"], r["answer"])]
