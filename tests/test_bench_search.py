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
    assert len(ids) == len(docs) == 300 and len({q["id"] for q in qs}) == len(qs) == 100
    assert all(r in ids and g in (1, 2) for q in qs for r, g in q["rel"].items())
    assert all(2 in q["rel"].values() for q in qs)  # every question has an answer
    assert {q["lang"] for q in qs} == {"en", "hi", "ml"}
    assert {q["script"] for q in qs} == {"latin", "deva", "roman", "mlym"}


def test_the_harness_runs_ten_questions_end_to_end(tmp_path):
    b = _bench()
    qs = b.load("questions.jsonl")[:10]
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    assert len(idx._notes) == 300
    assert semantic.is_chat(idx._notes["c-en-001"]) and idx._notes["v-hs-001"]["kind"] == "browse"
    floor = semantic.MIN_COS
    rows = b.run(idx, qs, b.prefixed(FakeEmbed()))
    assert semantic.MIN_COS == floor  # restored
    assert [r["id"] for r in rows] == [q["id"] for q in qs]
    assert all(len(r["got"]) <= b.LIMIT and r["ms"] >= 0 for r in rows)
    got = {r["id"]: r["got"] for r in rows}
    assert "n-en-011" in got["q-en-04"][:2]  # an exact title, by keyword alone
    s = b.summarise(rows, qs)
    assert s["all"]["n"] == 10 and 0 < s["all"]["nDCG@10"] <= 1
    assert {"lang en", "script en-latin", "type title", "latency"} <= set(s)
    md = b.report([{"model": "fake", "name": "fake", "dim": 4, "index_s": 0.1, "disk_mb": 0,
                    "ram_mb": 1, "base_mb": 1,
                    "runs": [{"rerank": "none", "mode": "weighted@0.62", "summary": s}]}], 10)
    assert "| fake | weighted@0.62 | none |" in md and "| type title |" in md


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
