"""scripts/lme_official.py: LongMemEval's own retrieval scoring on made-up questions."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lme_official.py"
spec = importlib.util.spec_from_file_location("lme_official", SCRIPT)
lo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lo)


def _q(qid, answers, sessions):
    return {
        "question_id": qid,
        "answer_session_ids": answers,
        "haystack_session_ids": [s for s, _ in sessions],
        "haystack_sessions": [turns for _, turns in sessions],
    }


USER_HIT = [{"role": "user", "content": "x", "has_answer": True}]
ASSIST_HIT = [
    {"role": "user", "content": "x"},
    {"role": "assistant", "content": "y", "has_answer": True},
]
PLAIN = [{"role": "user", "content": "z"}]


def test_only_user_labelled_answer_sessions_are_relevant():
    q = _q("q1", ["a1", "a2"], [("a1", USER_HIT), ("a2", ASSIST_HIT), ("n1", PLAIN)])
    assert lo.relevant(q) == {"a1"}


def test_rank_two_is_undiscounted_as_in_their_dcg():
    assert lo.scores(["n1", "a1"], {"a1"}, 5) == (1.0, 1.0, 1.0)
    any_, all_, nd = lo.scores(["n1", "n2", "a1"], {"a1", "a2"}, 5)
    assert (any_, all_) == (1.0, 0.0)
    assert abs(nd - (1 / 1.584962500721156) / 2) < 1e-9


def test_abs_and_unlabelled_questions_are_skipped():
    data = [
        _q("q1", ["a1"], [("a1", USER_HIT), ("n1", PLAIN)]),
        _q("q2_abs", ["a1"], [("a1", USER_HIT)]),
        _q("q3", ["a2"], [("a2", ASSIST_HIT)]),
    ]
    run = {"bm25": {"search": {"got": ["a1", "n1"]}, "recall": {"got": ["n1"]}}}
    result = {"rows": [{"id": q["question_id"], "type": "t", "runs": run} for q in data]}
    out = lo.table(result, data)
    assert "2 questions skipped" in out
    assert "| bm25 | search | all | 1 | 1.000 | 1.000 | 1.000 |" in out
    assert "| bm25 | recall | all | 1 | 0.000 | 0.000 | 0.000 |" in out
