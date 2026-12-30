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
    assert len(ids) == len(docs) == 1018 and len({q["id"] for q in qs}) == len(qs) == 692
    assert all(r in ids and g in (1, 2) for q in qs for r, g in q["rel"].items())
    # every question has an answer, but the zero-hit ones
    assert sum(2 not in q["rel"].values() for q in qs) == sum(not q["rel"] for q in qs) == 5
    langs = {"en", "hi", "ml", "ar", "zh", "bn", "ur", "mr", "te", "ta", "ne"}
    langs |= {"sw", "id", "vi", "th", "my", "km", "gu", "kn", "or", "pa", "si", "fa", "as", "bho"}
    langs |= {"mai", "kok", "mni", "sat", "sd", "ks", "doi", "brx", "sa"}
    assert {q["lang"] for q in qs} == langs
    scripts = {"latin", "deva", "roman", "mlym", "arab", "hani", "beng", "telu", "taml"}
    scripts |= {"latn", "notone", "abbr", "thai", "mymr", "khmr"}
    scripts |= {
        "gujr",
        "knda",
        "orya",
        "guru",
        "sinh",
        "zwnj",
        "arabkb",
        "arabizi",
        "finglish",
        "mtei",
        "olck",
    }
    assert {q["script"] for q in qs} == scripts


def test_the_harness_runs_ten_questions_end_to_end(tmp_path):
    b = _bench()
    qs = b.load("questions.jsonl")[:9] + [
        q for q in b.load("questions.jsonl") if q["id"] == "q-adv-04"
    ]  # quantum embroidery
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    assert len(idx._notes) == 1018
    assert semantic.is_chat(idx._notes["c-en-001"]) and idx._notes["v-hs-001"]["kind"] == "browse"
    before = dict(semantic.FUSION)
    with b.patched("test/other-model", 0.3):  # a model's fusion, its floor under test
        assert semantic.fusion() == semantic.DEFAULT_FUSION._replace(floor=0.3)
    rows = b.run(idx, qs, b.prefixed(FakeEmbed()), name=semantic.MODEL)
    assert before == semantic.FUSION and semantic.fusion() == before[semantic.MODEL]  # restored
    assert [r["id"] for r in rows] == [q["id"] for q in qs]
    assert all(len(r["got"]) <= b.LIMIT and r["ms"] >= 0 for r in rows)
    got = {r["id"]: r["got"] for r in rows}
    assert "n-en-011" in got["q-en-04"][:2]  # an exact title, by keyword alone
    s = b.summarise(rows, qs)
    assert s["all"]["n"] == 10 and 0 < s["all"]["nDCG@10"] <= 1
    assert {"lang en", "script en-latin", "type title", "latency"} <= set(s)
    assert got["q-adv-04"] == [] and s["type adversarial"] == {"n": 1, "Empty": 1.0}
    md = b.report(
        [
            {
                "model": "fake",
                "name": "fake",
                "dim": 4,
                "index_s": 0.1,
                "disk_mb": 0,
                "ram_mb": 1,
                "base_mb": 1,
                "per_1k_s": 0.3,
                "chunks": 0,
                "runs": [{"mode": "weighted@0.62", "summary": s}],
            }
        ],
        10,
    )
    assert "| fake | weighted@0.62 |" in md and "| type title | 1 |" in md
    assert "| type adversarial | 1 | - | - | - | - | 1.000 |" in md


def test_the_heldout_split_is_whole_and_apart():
    b = _bench()
    ids = {d["id"] for d in b.load("docs.jsonl")}
    held, qs = b.load("heldout.jsonl"), b.load("questions.jsonl")
    assert 30 <= len(held) <= 220 and len({q["id"] for q in held}) == len(held)
    assert all(q["id"].startswith(b.HELD) for q in held)
    assert not {q["id"] for q in held} & {q["id"] for q in qs}  # never mixed into the 116
    assert not {q["q"].lower() for q in held} & {q["q"].lower() for q in qs}
    assert all(r in ids and g in (1, 2) for q in held for r, g in q["rel"].items())
    assert sum(not q["rel"] for q in held) >= 2  # a few zero-hit questions
    assert all(2 in q["rel"].values() for q in held if q["rel"])
    assert {(q["lang"], q["script"]) for q in held} >= {
        ("en", "latin"),
        ("hi", "deva"),
        ("hi", "roman"),
        ("ml", "mlym"),
        ("ml", "roman"),
    }
    assert {q["type"] for q in held} >= {"topic", "adversarial", *b.PATH_TYPES}
    # its provenance is stated: read once, for 0.9.0's word list (2 Dec 2026)
    assert "not used to choose a setting until 0.9.0" in (FIXTURE / "README.md").read_text("utf-8")
    s = b.summarise([{"id": q["id"], "got": [], "ms": 1.0} for q in held], held)
    assert s["all"]["n"] == len(held) and not any(g.startswith(("fit", "held out")) for g in s)


def test_the_no_answer_set_is_whole_and_apart():
    b = _bench()
    negs, others = (
        b.load("negatives-5dec.jsonl"),
        b.load("questions.jsonl") + b.load("heldout.jsonl"),
    )
    assert len({q["id"] for q in negs}) == len(negs) == 170
    assert all(q["id"].startswith(b.NEG) and q["rel"] == {} for q in negs)
    assert {lang: sum(q["lang"] == lang for q in negs) for lang in ("en", "hi", "ml", "zh")} == {
        "en": 8,
        "hi": 8,
        "ml": 8,
        "zh": 8,
    }
    assert not {q["q"].lower() for q in negs} & {q["q"].lower() for q in others}
    s = b.summarise([{"id": q["id"], "got": [], "ms": 1.0} for q in negs], negs)
    assert s["all"] == {"n": 170, "Empty": 1.0}  # scored only in Empty, in no fit half
    assert not any(g.startswith(("fit", "held out")) for g in s)
    md = b.report(
        [
            {
                "model": "fake",
                "name": "fake",
                "dim": 4,
                "index_s": 0.1,
                "disk_mb": 0,
                "ram_mb": 1,
                "base_mb": 1,
                "per_1k_s": 0.3,
                "chunks": 0,
                "runs": [{"mode": "weighted", "summary": s, "negatives": {"summary": s}}],
            }
        ],
        170,
    )
    assert "## No-answer set (170 questions): Empty per slice, weighted" in md
    assert "| lang zh | 8 | 1.000 |" in md


def test_the_end_to_end_paths_run(tmp_path, monkeypatch):
    from keepfold import chat

    # Chat's history is off here, so its chats stay in chat._live: keep them out of later tests
    monkeypatch.setattr(chat, "_live", {})
    b = _bench()
    # a title, a watch, a first time, a date, a held-out one
    want = ("q-en-04", "q-p-01", "q-p-03", "q-p-06", "h-08")
    qs = [q for q in b.load("questions.jsonl") + b.load("heldout.jsonl") if q["id"] in want]
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    search = b.summarise(b.run(idx, qs, b.prefixed(FakeEmbed()), name=semantic.MODEL), qs)
    before, lookup = dict(semantic.FUSION), semantic.load_embedder
    got = b.run_paths(tmp_path / "vault", qs, b.prefixed(FakeEmbed()), semantic.MODEL)
    assert before == semantic.FUSION and semantic.load_embedder is lookup  # restored
    assert set(got) == set(b.PATHS)
    for rows in got.values():
        assert [r["id"] for r in rows] == [q["id"] for q in qs] and all(r["ms"] >= 0 for r in rows)
    ids = {p: {r["id"]: r["got"] for r in rows} for p, rows in got.items()}
    assert "n-en-011" in ids["recall"]["q-en-04"][:2] and "n-en-058" in ids["recall"]["h-08"]
    assert all(len(g) <= 3 for g in ids["prime"].values())  # Related's slice
    assert all(len(g) <= b.LIMIT for g in ids["recall"].values())
    # "cooking videos I watched in November 2026": November's pages first; recall may follow
    # with other days, each marked outside
    day = {d["id"]: d["day"] for d in b.load("docs.jsonl")}
    p06 = ids["recall"]["q-p-06"]
    marked = next(r["outside"] for r in got["recall"] if r["id"] == "q-p-06")
    inside = [day[i] >= "2026-11-01" for i in p06]
    assert p06 and inside[0] and inside == sorted(inside, reverse=True), p06
    assert {i for i, k in zip(p06, inside, strict=True) if not k} <= set(marked), p06
    assert [r["watch"] for r in got["chat"]] == [False, True, False, False, False]
    # answered by code from the browsing store: scored by the items the answer names
    assert sorted(ids["chat"]["q-p-01"]) == ["v-hs-001", "v-hs-002", "v-hs-003", "v-hs-004"]
    assert ids["chat"]["q-p-03"] == ["v-yt-014"]  # the first visit about it, 13 Jul 2025
    # no embedder: keyword search for the MCP paths, and no Chat (it needs the search model)
    assert set(b.run_paths(tmp_path / "vault", qs[:1], None)) == {"recall", "prime"}
    s = {p: b.summarise(rows, qs) for p, rows in got.items()}
    run = {"mode": "weighted", "summary": search, "heldout": {"summary": s["recall"]}}
    md = b.report(
        [
            {
                "model": "fake",
                "name": "fake",
                "dim": 4,
                "index_s": 0.1,
                "disk_mb": 0,
                "ram_mb": 1,
                "base_mb": 1,
                "per_1k_s": 0.3,
                "chunks": 0,
                "runs": [run],
                "paths": [
                    {"path": p, "summary": x, "heldout": x, "watch": 1} for p, x in s.items()
                ],
            }
        ],
        len(qs),
    )
    assert "| slice | n | fake search | fake recall | fake prime | fake chat |" in md
    assert "## End to end: Gold per slice" in md and "(fake: 1)" in md
    assert "## Held-out split (5 questions): nDCG@10 per slice, weighted" in md


def test_metrics_and_prefixes():
    b = _bench()
    s = b.scores(["x", "a", "y", "b"], {"a": 2, "b": 1, "c": 1})
    assert s["R@5"] == pytest.approx(2 / 3) and s["MRR@10"] == 0.5
    assert 0 < s["nDCG@10"] < 1
    assert b.scores(["a"], {"a": 2})["nDCG@10"] == 1.0
    assert s["Gold"] == 1.0 and b.scores(["c", "x"], {"a": 2, "c": 1})["Gold"] == 0.0
    seen = []
    f = b.prefixed(lambda t: seen.extend(t) or t, "query: ", "passage: ")
    f([semantic.QUERY_PREFIX + "dp", "a page"])
    assert seen == ["query: dp", "passage: a page"]


def test_bench_dump_stable(tmp_path):
    """--dump: two runs over the fake embedder write the same bytes, 50 deep at most."""
    b = _bench()
    qs = b.load("questions.jsonl")[:6]
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    outs = []
    for n in (1, 2):
        p = tmp_path / f"dump{n}.jsonl"
        with p.open("w", encoding="utf-8", newline="\n") as f:
            b.run(idx, qs, b.fake_embed, name="fake-hash", dump=f, key="fake", mode="weighted")
            b.run(idx, qs, None, dump=f, key="bm25", mode="weighted")
        outs.append(p.read_bytes())
    assert outs[0] == outs[1] and outs[0]
    rows = [json.loads(x) for x in outs[0].decode().splitlines()]
    assert len(rows) == 12 and {r["model"] for r in rows} == {"fake", "bm25"}
    assert all(len(r["ids"]) == len(r["scores"]) <= 50 for r in rows) and any(
        len(r["ids"]) > 10 for r in rows
    )  # deeper than recall's limit of 10


def test_bench_dump_pins_blas_and_is_byte_stable_across_processes(tmp_path):
    """--dump sets every BLAS to one thread for its children, and a child started by hand
    without that refuses; two whole runs of the fake embedder write the same bytes."""
    import os
    import subprocess
    import sys

    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        base.pop(v, None)
    base |= {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    args = [sys.executable, str(SCRIPT), "--modes", "weighted", "--questions", "6"]
    bare = subprocess.run(
        [*args, "--one", "fake", "--dump", str(tmp_path / "x.jsonl")],
        env=base,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert bare.returncode and "OPENBLAS_NUM_THREADS" in bare.stderr
    outs = []
    for n in (1, 2):
        p = tmp_path / f"d{n}.jsonl"
        r = subprocess.run(
            [*args, "--models", "fake", "--dump", str(p)],
            env=base,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert r.returncode == 0, r.stderr
        outs.append(p.read_bytes())
    assert outs[0] == outs[1] and outs[0]


def test_bench_dump_goes_through_recall_query_expansion(tmp_path):
    """--dump rows come from `semantic.recall`, so the abbreviation "OS" reaches the page about
    an operating system (a bare `_rank` on the raw query finds nothing for it)."""
    b = _bench()
    docs = [
        {
            "id": "d-os",
            "kind": "note",
            "day": "2026-01-01",
            "title": "Operating system notes",
            "text": "Kernel scheduling and memory.",
        },
        {"id": "d-x", "kind": "note", "day": "2026-01-02", "title": "Gardening", "text": "Roses."},
    ]
    idx = b.make_vault(tmp_path / "vault", docs)
    p = tmp_path / "d.jsonl"
    with p.open("w", encoding="utf-8", newline="\n") as f:
        b.run(idx, [{"id": "q1", "q": "OS"}], None, dump=f, key="bm25", mode="weighted")
    row = json.loads(p.read_text("utf-8").splitlines()[0])
    assert row["ids"] and "d-os" in row["ids"][0]
