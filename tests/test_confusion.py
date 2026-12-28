import sys
from pathlib import Path

from keepfold.confusion import confused_with, contrast_hint

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import bench_l31


def _ev(n, kind, concept, **kw):
    return {
        "id": f"{n:04d}",
        "ts": f"2026-01-01T00:00:{n:02d}Z",
        "day": "2026-01-01",
        "kind": kind,
        "object": f"concept:{concept}",
        **kw,
    }


def _pair(wrong_answers):
    evs = [_ev(1, "ask", "dfs", answer_key="stack"), _ev(2, "ask", "bfs", answer_key="queue")]
    for n, a in enumerate(wrong_answers, 3):
        evs.append(_ev(n, "grade", "bfs", answer_key="queue", verdict="wrong", learner_answer=a))
    return evs


def test_two_wrong_answers_giving_the_sibling_key_make_a_pair():
    assert confused_with(_pair(["stack", "it is a stack"])) == {"bfs": [("dfs", 2)]}


def test_one_slip_is_not_a_pair():
    assert confused_with(_pair(["stack", "no idea"])) == {}


def test_short_keys_are_never_read():
    evs = [_ev(1, "ask", "a", answer_key="b"), _ev(2, "ask", "c", answer_key="d")]
    for n in (3, 4):
        evs.append(_ev(n, "grade", "c", answer_key="d", verdict="wrong", learner_answer="b"))
    assert confused_with(evs) == {}


def test_bench_fixture_clears_the_bar():
    evs, planted = bench_l31.build()
    got = {(a, b) for a, bs in confused_with(evs).items() for b, _ in bs}
    assert len(planted & got) >= 17 and len(got - planted) <= 2


def test_hint_is_one_short_line():
    assert "\n" not in contrast_hint("DFS\n" + "x" * 200)
    assert len(contrast_hint("x" * 200)) < 120
