"""scripts/bench_locomo.py on a two-conversation fixture with the fake embedder (no model, no
download, no dataset). tests/fixtures/locomo_tiny.json is made up in LoCoMo's shape; none of it
comes from the real dataset."""

import importlib.util
import json
from pathlib import Path

import pytest
from conftest import FakeEmbed

from keepfold import semantic

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT.parent / "scripts" / "bench_locomo.py"
pytestmark = pytest.mark.usefixtures("home")


def _bench():
    spec = importlib.util.spec_from_file_location("bench_locomo", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_two_conversations_scored_per_session(tmp_path):
    b = _bench()
    convs = json.loads((ROOT / "fixtures" / "locomo_tiny.json").read_text("utf-8"))
    models = [("bm25", None, None), ("fake", semantic.MODEL, b.lme.Cached(FakeEmbed()))]
    rows = [b.run_conversation(c, models, tmp_path / c["sample_id"]) for c in convs]
    a, c = rows
    assert (a["sessions"], a["pages"], c["sessions"]) == (2, 2, 2)  # the empty session: none
    # both speakers' turns are on the page, as the user's, with names and the photo caption
    page = next((tmp_path / "conv-a" / "vault").rglob("chat-2023-05-20-*.md")).read_text("utf-8")
    assert "Ben: I finally finished the marathon" in page and "Asha: Congratulations" in page
    assert "shares a photo: a runner crossing" in page
    qs = a["questions"]
    assert [q["gold"] for q in qs] == [["conv-a_s1"], ["conv-a_s2"], ["conv-a_s1", "conv-a_s2"], []]
    for key in ("bm25", "fake"):
        for s in ("search", "recall"):
            assert qs[0]["runs"][key][s]["got"][0] == "conv-a_s1", (key, s)
            assert qs[1]["runs"][key][s]["got"][0] == "conv-a_s2", (key, s)
            assert c["questions"][0]["runs"][key][s]["got"][0] == "conv-b_s2", (key, s)
    s = b.summarise(rows, "bm25", "recall")
    assert s["no_evidence"] == 1  # the adversarial question with no evidence is left out
    assert s[b.HEADLINE]["n"] == 4 and s["4 single-hop"] == {
        "n": 2,
        "R@5": 1.0,
        "R@10": 1.0,
        "R_all@5": 1.0,
        "R_all@10": 1.0,
    }
    assert "5 adversarial" not in s and s["all"]["n"] == 4
    res = {
        "when": "now",
        "conversations": 2,
        "questions": 5,
        "commit": "abc",
        "platform": "test",
        "timings": {"total_s": 1, "import_s": 0.5, "index_s": {}},
        "results": [{"model": "bm25", "surface": "recall", "summary": s}],
    }
    md = b.report(res)
    assert b.NOTE in md and "| 2 temporal | 1 | 1.000 |" in md


def test_a_session_on_a_sensitive_topic_is_still_indexed(tmp_path):
    """Under the default settings the import writes a health or sexuality session private and
    out of the index (35 of LoCoMo's 272); the bench pins every category cloud."""
    b = _bench()
    conv = json.loads((ROOT / "fixtures" / "locomo_tiny.json").read_text("utf-8"))[0]
    conv["conversation"]["session_1"][0]["text"] += " The vet wrote down her symptoms."
    row = b.run_conversation(conv, [("bm25", None, None)], tmp_path / "c")
    page = next((tmp_path / "c" / "vault").rglob("chat-2023-05-08-*.md")).read_text("utf-8")
    assert "symptoms" in page and "private: true" not in page
    assert row["questions"][0]["runs"]["bm25"]["search"]["got"][0] == "conv-a_s1"


def test_scores_and_evidence_parsing():
    b = _bench()
    assert b.scores(["x", "a"], ["a", "b"]) == {
        "R@5": 0.5,
        "R_all@5": 0.0,
        "R@10": 0.5,
        "R_all@10": 0.0,
    }
    conv = {"sample_id": "c"}
    # LoCoMo's own malformed strings: two ids in one, a bare "D", a stray colon
    qa = {"evidence": ["D8:6; D9:17", "D", "D:11:26", "D1:2"]}
    assert b.gold(conv, qa, {"c_s1", "c_s8", "c_s9"}) == ["c_s8", "c_s9", "c_s1"]
