"""scripts/abstain_features.py: the score-shape numbers, the entity spans of a question, the window
and skeleton matching of a passage, and the embedding residual, each on a tiny made-up input (no
index, no model)."""

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "abstain_features.py"
CALENDAR = frozenset({"march", "june", "monday"})
FRAME = frozenset({"previous", "conversation"})


def words(query):
    from keepfold.semantic import query_words

    return set(query_words._words(query))


@pytest.fixture(scope="module")
def af():
    spec = importlib.util.spec_from_file_location("abstain_features", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["abstain_features"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_qpp_reads_the_shape_of_the_score_list(af):
    scores = [1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1] + [0.05] * 12
    got = af.qpp(scores, 4)
    top = np.array(scores[:10])
    assert got["nqc_10"] == pytest.approx(top.std() / top.mean())
    assert got["pot_margin"] == pytest.approx(0.1)
    assert got["wig_10"] == pytest.approx((top.mean() - 0.05) / 2)
    assert got["med_mad_z"] > 5  # the top score stands far over a flat pool
    assert got["smv_10"] > 0


def test_qpp_needs_hits_and_scores_over_zero(af):
    assert set(af.qpp([], 3).values()) == {None}
    assert set(af.qpp([0.5], 3).values()) == {None}
    assert set(af.qpp([0.5, 0.0, 0.3], 3).values()) == {None}  # no log of a zero score
    short = af.qpp([0.9, 0.5, 0.4], 3)  # 3 hits: the top-10 numbers exist, the pool's do not
    assert short["nqc_10"] is not None and short["wig_10"] is None and short["med_mad_z"] is None


def test_a_name_a_number_and_a_date_are_spans(af):
    q = "How many trips did I take with my Canon EOS 80D camera in March 2022?"
    spans, names = af.query_spans(q, words(q), FRAME, CALENDAR, ["trips"])
    assert names == [("canon", "eos")]
    assert spans == [("canon", "eos"), ("80d",), ("march",), ("2022",)]


def test_a_sentence_opening_capital_is_no_name(af):
    q = "What did Maria say? Which Monday was it?"
    spans, names = af.query_spans(q, words(q), FRAME, CALENDAR, [])
    assert names == [("maria",)] and ("monday",) in spans and ("what",) not in spans


def test_a_question_with_no_entity_falls_back_to_its_content_words(af):
    q = "my gym locker code"
    spans, names = af.query_spans(q, words(q), FRAME, CALENDAR, ["gym", "locker", "code"])
    assert names == [] and spans == [("gym",), ("locker",), ("code",)]
    q = "no entity at all"
    assert af.query_spans(q, words(q), FRAME, CALENDAR, ["ab", "xyz"])[0] == [("xyz",)]


def test_a_span_counts_only_inside_one_window(af):
    near = "I bought a Canon EOS 80D last week at the store."
    far = "The Canon EOS was nice. " + "x " * 400 + "Later I saw the 80D."
    spans = [("canon", "eos"), ("80d",)]
    assert af.Chunk(near).best_window(spans) == 2
    assert af.Chunk(far).best_window(spans) == 1  # the name and the number are 700 chars apart


def test_a_span_needs_every_token_in_the_window(af):
    c = af.Chunk("Canon makes lenses. " + "pad " * 100 + "The EOS body is light.")
    assert c.holds(("canon", "eos")) and c.best_window([("canon", "eos")]) == 0


def test_a_spelling_variant_matches_by_skeleton(af):
    spans = [("biryani",)]
    got = af.passage_features(spans, [], [], ["we ate biriyani for dinner"])
    assert got["pent_cover"] == 1.0  # not the same letters, the same sound
    assert af.passage_features(spans, [], [], ["we ate rice for dinner"])["pent_cover"] == 0.0


def test_a_romanised_word_meets_its_devanagari_spelling(af):
    got = af.passage_features([("kitab",)], [], [], ["मेरी किताब मेज पर है"])
    assert got["pent_cover"] == 1.0


def test_missing_name_and_rare_cooccurrence(af):
    spans, names = [("zorvex",)], [("zorvex",)]
    texts = ["I work at Acme in the finance team.", "Acme is a nice place."]
    got = af.passage_features(spans, names, ["finance", "acme"], texts)
    assert got["pent_missing_name"] == 1.0 and got["pent_cover"] == 0.0
    assert got["pent_rare"] == 1.0  # both rare words in one window of the first chunk
    held = af.passage_features(spans, names, [], ["Zorvex pays me."])
    assert held["pent_missing_name"] == 0.0 and held["pent_rare"] is None


def test_no_chunk_leaves_everything_missing(af):
    got = af.passage_features([("x",)], [("x",)], ["x"], [])
    assert set(got.values()) == {None}


def test_the_residual_is_zero_inside_the_span_and_one_outside(af):
    chunks = np.eye(4, dtype=np.float32)[:2]
    assert af.v_perp(np.array([0.6, 0.8, 0, 0], np.float32), chunks) == pytest.approx(0, abs=1e-6)
    assert af.v_perp(np.array([0, 0, 0, 1.0], np.float32), chunks) == pytest.approx(1.0)
    dup = np.vstack([chunks, chunks])  # a duplicate chunk adds no direction
    assert af.v_perp(np.array([0, 0, 1.0, 0], np.float32), dup) == pytest.approx(1.0)


def test_eras_is_what_the_missing_words_add(af):
    chunks = np.eye(4, dtype=np.float32)[:2]
    inside = np.array([1.0, 0, 0, 0], np.float32)
    outside = np.array([1.0, 0, 1.0, 0], np.float32) / math.sqrt(2)
    assert af.eras(outside, inside, chunks) == pytest.approx(1 / math.sqrt(2))
    assert af.eras(inside, inside, chunks) == pytest.approx(0, abs=1e-6)
