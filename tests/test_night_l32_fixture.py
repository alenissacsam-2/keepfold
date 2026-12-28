"""L32: the synthetic chat fixture keeps its planted truth (counts per kind, gold items and
traps, age lines); scripts/exp_night_l32.py scores the night against it."""

import json
from collections import Counter
from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "night_l32" / "l32.json"


def test_the_fixture_has_the_registered_shape():
    d = json.loads(FIX.read_text(encoding="utf-8"))
    kinds = Counter(c["kind"] for c in d["chats"])
    assert kinds == {"clear": 70, "cross": 10, "pets": 8, "random": 4, "thin": 8}
    gold = Counter(g["type"] for c in d["chats"] for g in c["gold"])
    assert gold == {"decision": 8, "project": 8, "commitment": 8}
    assert len({c["id"] for c in d["chats"]}) == 100
    assert sum(r["card"] for r in d["age"]) == 21 and len(d["age"]) == 43
    assert len(d["members"]) == 48
