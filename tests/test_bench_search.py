"""scripts/bench_search.py runs end to end on the fixture corpus with the fake embedder (no
model, no download), so the search benchmark stays working."""

import importlib.util
import json
from pathlib import Path

import pytest
from conftest import FakeEmbed

from keepfold import semantic

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_search.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "bench"


def _bench():
    spec = importlib.util.spec_from_file_location("bench_search", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_fixture_is_whole():
    docs = [json.loads(x) for x in (FIXTURE / "docs.jsonl").read_text("utf-8").splitlines()]
    qs = [json.loads(x) for x in (FIXTURE / "questions.jsonl").read_text("utf-8").splitlines()]
    ids = {d["id"] for d in docs}
    assert len(ids) == len(docs) == 312 and len({q["id"] for q in qs}) == len(qs) == 116
    assert all(r in ids and g in (1, 2) for q in qs for r, g in q["rel"].items())
    # every question has an answer, but the zero-hit ones
    assert sum(2 not in q["rel"].values() for q in qs) == sum(not q["rel"] for q in qs) == 4
    assert {q["lang"] for q in qs} == {"en", "hi", "ml", "ar"}
    assert {q["script"] for q in qs} == {"latin", "deva", "roman", "mlym", "arab"}


def test_the_harness_runs_ten_questions_end_to_end(tmp_path):
    b = _bench()
    qs = b.load("questions.jsonl")[:9] + [q for q in b.load("questions.jsonl")
                                          if q["id"] == "q-adv-04"]  # quantum embroidery
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    assert len(idx._notes) == 312
    assert semantic.is_chat(idx._notes["c-en-001"]) and idx._notes["v-hs-001"]["kind"] == "browse"
    before = dict(semantic.FUSION)
    with b.patched("test/other-model", 0.3):  # a model's fusion, its floor under test
        assert semantic.fusion() == semantic.DEFAULT_FUSION._replace(floor=0.3)
    rows = b.run(idx, qs, b.prefixed(FakeEmbed()), name=semantic.MODEL)
    assert semantic.FUSION == before and semantic.fusion() == before[semantic.MODEL]  # restored
    assert [r["id"] for r in rows] == [q["id"] for q in qs]
    assert all(len(r["got"]) <= b.LIMIT and r["ms"] >= 0 for r in rows)
    got = {r["id"]: r["got"] for r in rows}
    assert "n-en-011" in got["q-en-04"][:2]  # an exact title, by keyword alone
    s = b.summarise(rows, qs)
    assert s["all"]["n"] == 10 and 0 < s["all"]["nDCG@10"] <= 1
    assert {"lang en", "script en-latin", "type title", "latency"} <= set(s)
    assert got["q-adv-04"] == [] and s["type adversarial"] == {"n": 1, "Empty": 1.0}
    md = b.report([{"model": "fake", "name": "fake", "dim": 4, "index_s": 0.1, "disk_mb": 0,
                    "ram_mb": 1, "base_mb": 1, "per_1k_s": 0.3, "chunks": 0,
                    "runs": [{"rerank": "none", "mode": "weighted@0.62", "summary": s}]}], 10)
    assert "| fake | weighted@0.62 | none |" in md and "| type title | 1 |" in md
    assert "| type adversarial | 1 | - | - | - | - | 1.000 |" in md


def test_metrics_and_prefixes():
    b = _bench()
    s = b.scores(["x", "a", "y", "b"], {"a": 2, "b": 1, "c": 1})
    assert s["R@5"] == pytest.approx(2 / 3) and s["MRR@10"] == 0.5
    assert 0 < s["nDCG@10"] < 1
    assert b.scores(["a"], {"a": 2})["nDCG@10"] == 1.0
    seen = []
    f = b.prefixed(lambda t: seen.extend(t) or t, "query: ", "passage: ")
    f([semantic.QUERY_PREFIX + "dp", "a page"])
    assert seen == ["query: dp", "passage: a page"]
