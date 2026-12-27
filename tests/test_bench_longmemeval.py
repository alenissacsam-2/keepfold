"""scripts/bench_longmemeval.py on two made-up questions with the fake embedder (no model, no
download, no dataset): the haystack is imported as real chat pages and scored per session."""

import importlib.util
import json
from pathlib import Path

import pytest
from conftest import FakeEmbed

from keepfold import semantic

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_longmemeval.py"
pytestmark = pytest.mark.usefixtures("home")

OTHER = [
    {"role": "user", "content": "Give me a pasta recipe for my kitchen."},
    {"role": "assistant", "content": "Boil the pasta, then add the sauce."},
]
QS = [
    {
        "question_id": "q1",
        "question_type": "single-session-user",
        "question": "Which vehicle did I buy?",
        "question_date": "2023/05/30 (Tue) 23:40",
        "answer": "a red car",
        "answer_session_ids": ["answer_q1_1"],
        "haystack_session_ids": ["sharegpt_x_0", "answer_q1_1"],
        "haystack_dates": ["2023/05/01 (Mon) 10:00", "2023/05/20 (Sat) 02:21"],
        "haystack_sessions": [
            OTHER,
            [
                {"role": "user", "content": "I just bought a red car, my first vehicle!"},
                {"role": "assistant", "content": "Congratulations on the new automobile."},
            ],
        ],
    },
    {
        "question_id": "q2_abs",
        "question_type": "single-session-user",
        "question": "Quantum embroidery?",
        "question_date": "2023/06/02 (Fri) 08:00",
        "answer": "unanswerable",
        "answer_session_ids": ["answer_q2_abs"],
        "haystack_session_ids": ["sharegpt_x_0"],
        "haystack_dates": ["2023/05/01 (Mon) 10:00"],
        "haystack_sessions": [OTHER],
    },
]


def _bench():
    spec = importlib.util.spec_from_file_location("bench_longmemeval", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_session_on_a_sensitive_topic_is_still_indexed(tmp_path):
    """Under the default settings the import writes a health or sexuality session private and
    out of the index; the bench pins every category cloud."""
    b = _bench()
    q = {
        **QS[0],
        "haystack_sessions": [
            OTHER,
            [
                {
                    "role": "user",
                    "content": "I just bought a red car, my first vehicle. The vet wrote down "
                    "her symptoms. Porn and nsfw sites were blocked.",
                },
                {"role": "assistant", "content": "Congratulations on the new automobile."},
            ],
        ],
    }
    row = b.run_question(q, [("bm25", None, None)], tmp_path / "q")
    page = next((tmp_path / "q" / "vault").rglob("chat-2023-05-19-*.md")).read_text("utf-8")
    assert "symptoms" in page and "nsfw" in page and "private: true" not in page
    assert row["runs"]["bm25"]["search"]["got"][0] == "answer_q1_1"


def test_two_questions_end_to_end(tmp_path):
    b = _bench()
    fake = b.Cached(FakeEmbed())
    models = [("bm25", None, None), ("fake", semantic.MODEL, fake)]
    rows = [b.run_question(q, models, tmp_path / q["question_id"]) for q in QS]
    r1, r2 = rows
    assert r1["pages"] == 2 and r1["counts"] == {"saved": 2}
    # a page as a real imported chat: the export's app, dated by its haystack date (02:21 is
    # still the day before: a day rolls over at 04:00), my turns
    page = next((tmp_path / "q1" / "vault").rglob("chat-2023-05-19-*.md")).read_text("utf-8")
    assert "Source: ChatGPT · Date: 2023-05-19" in page and "red car" in page
    assert "Congratulations" not in page  # user turns only, as shipped
    for key in ("bm25", "fake"):
        for s in b.SURFACES:
            assert r1["runs"][key][s]["got"][0] == "answer_q1_1", (key, s)
            assert r2["runs"][key][s]["got"] == [], (key, s)
    assert fake.hits > 0 and fake.misses > 0  # the shared session embedded once
    by_id = {q["question_id"]: q for q in QS}
    s = b.summarise(rows, by_id, "fake", "recall")
    assert s["answerable"]["R_all@5"] == s["answerable"]["nDCG@10"] == 1.0
    assert s["abstention (_abs)"] == {"n": 1, "Empty": 1.0, "Abstain": 1.0} and s["all"]["n"] == 2
    res = {
        "when": "now",
        "n": 2,
        "sampled": False,
        "seed": 0,
        "types": [],
        "commit": "abc",
        "platform": "test",
        "counts": {"saved": 3},
        "cache": {"fake": {"hits": 1, "misses": 1, "hit_rate": 0.5}},
        "timings": {
            "total_s": 1,
            "per_question_s": 0.5,
            "import_s_mean": 0.1,
            "index_s_mean": {"bm25": 0.0, "fake": 0.1},
        },
        "results": [{"model": "fake", "surface": "recall", "summary": s}],
    }
    md = b.report(res)
    assert b.NOTE in md and "| fake | recall | 1.000 |" in md


def test_the_dated_noans_slice_runs_on_its_source_haystack(tmp_path):
    """--noans: each item is asked of its source question's haystack, dated as that question,
    with no gold, and counts as an abstention."""
    b = _bench()
    items = [
        {
            "id": "dna-001",
            "q": "Which vehicle did I buy in February 2023?",
            "as_of": QS[0]["question_date"],
            "type": "single-session-user",
            "source_question_id": "q1",
        },
        {
            "id": "dna-002",
            "q": "Quantum embroidery in June 2023?",
            "as_of": QS[1]["question_date"],
            "type": "single-session-user",
            "source_question_id": "q2_abs",
        },
    ]
    path = tmp_path / "dated_noans.jsonl"
    path.write_text("\n".join(json.dumps(i) for i in items), encoding="utf-8")
    qs = b.noans(QS, path)
    assert [q["question_id"] for q in qs] == ["dna-001_abs", "dna-002_abs"]
    assert qs[0]["question_date"] == QS[0]["question_date"] and qs[0]["answer_session_ids"] == []
    assert qs[0]["haystack_session_ids"] == QS[0]["haystack_session_ids"]
    fake = b.Cached(FakeEmbed())
    rows = [
        b.run_question(q, [("fake", semantic.MODEL, fake)], tmp_path / q["question_id"]) for q in qs
    ]
    s = b.summarise(rows, {q["question_id"]: q for q in qs}, "fake", "recall")
    assert s["abstention (_abs)"]["n"] == 2 and s["all"]["n"] == 2
    with pytest.raises(SystemExit):
        b.noans([QS[0]], path)  # dna-002's source question is not in --data


def test_scores_and_the_stratified_sample():
    b = _bench()
    s = b.scores(["a", "x", "b"], ["a", "b"], False)
    assert s["R_any@5"] == s["R_all@5"] == 1.0 and 0 < s["nDCG@10"] < 1
    assert b.scores(["x"], ["a", "b"], False)["R_any@10"] == 0.0
    assert b.scores([], ["a"], True)["Empty"] == 1.0
    qs = [{"question_id": f"{t}{i}", "question_type": t} for t in "abc" for i in range(5)]
    got = b.sample(qs, 6, 1, None)
    assert got == b.sample(qs, 6, 1, None)  # fixed by the seed
    assert sorted(q["question_type"] for q in got) == ["a", "a", "b", "b", "c", "c"]
    assert [q["question_type"] for q in b.sample(qs, 0, 1, ["b"])] == ["b"] * 5
    mixed = [
        {"question_id": "x1", "question_type": "a"},
        {"question_id": "x2_abs", "question_type": "a"},
    ]
    assert [q["question_id"] for q in b.sample(mixed, 0, 1, None, "only")] == ["x2_abs"]
    assert [q["question_id"] for q in b.sample(mixed, 0, 1, None, "none")] == ["x1"]
    assert len(b.sample(mixed, 0, 1, None)) == 2
    assert b.when("2023/05/30 (Tue) 23:40").isoformat() == "2023-05-30T23:40:00"


def test_abs_abstain_counts_a_weak_result():
    b = _bench()
    assert b.scores([], [], True, False)["Abstain"] == 1.0  # no hits
    assert b.scores(["x"], [], True, True)["Abstain"] == 1.0  # hits, but flagged searched
    s = b.scores(["x"], [], True, False)
    assert s["Abstain"] == 0.0 and s["Empty"] == 0.0


def test_answerable_flag_and_effective_recall():
    b = _bench()
    s = b.scores(["a", "x"], ["a"], False, False)
    assert s["Flag"] == 0.0 and s["R_any@10 eff"] == 1.0
    s = b.scores(["a", "x"], ["a"], False, True)  # a gold hit, but the answer is flagged
    assert s["Flag"] == 1.0 and s["R_any@10"] == 1.0 and s["R_any@10 eff"] == 0.0
    s = b.scores([], ["a"], False, False)  # no hits is a flag too
    assert s["Flag"] == 1.0 and s["R_any@10 eff"] == 0.0
