"""E-S4 arm B: single-word anchors (cascade.SINGLE_CAP, the df table `Df`) and the min shared
anchors rule (cascade.MIN_SHARED). Both are off by default, so today's output must not change."""

import pytest

from keepfold import cascade


@pytest.fixture
def arm_b(monkeypatch):
    """Arm B on at c = 0.05; the df table the tests pass in is the one that matters."""
    monkeypatch.setattr(cascade, "SINGLE_CAP", 0.05)


def test_lone_devanagari_word_anchors(arm_b):
    df = cascade.Df({"कमरा": 1}, 100)
    assert cascade.names("कमरा", df) == {"कमरा"}


def test_lone_malayalam_word_anchors(arm_b):
    df = cascade.Df({"മുറി": 2}, 100)
    assert cascade.names("മുറി", df) == {"മുറി"}


def test_lowercase_latin_word_anchors(arm_b):
    df = cascade.Df({"cafe": 1}, 100)
    assert cascade.names("cafe", df) == {"cafe"}


def test_no_anchor_from_any_pack_stopword(arm_b):
    """Every stopword the packs and _STOP hold is no anchor, even when rare in the table."""
    words = sorted(w for w in cascade._NOT_NAME if cascade._TOKEN.fullmatch(w))
    assert len(words) > 20
    df = cascade.Df({}, 100)  # every word unknown: df 1, the rarest
    for w in words:
        assert cascade.names(w, df) == set(), w


def test_df_cap_respected(arm_b):
    df = cascade.Df({"rare": 1, "common": 40}, 100)  # cap = 0.05 x 100 = 5
    assert cascade.names("common", df) == set()
    assert cascade.names("rare", df) == {"rare"}


def test_ties_go_to_the_first_word(arm_b):
    df = cascade.Df({"qwe": 1, "zxc": 1}, 100)
    assert cascade.names("qwe, zxc", df) == {"qwe"}


def test_a_line_with_a_pair_keeps_the_pair_only(arm_b):
    df = cascade.Df({"rare": 1}, 100)
    assert cascade.names("rare dance", df) == {"rare dance"}


def test_default_constant_is_todays_output():
    """SINGLE_CAP None (the default): a df table changes nothing."""
    df = cascade.Df({"कमरा": 1, "cafe": 1}, 100)
    for line in ("कमरा", "cafe", "I work at Finly as a backend engineer", "ab, cd"):
        assert cascade.names(line, df) == cascade.names(line)
    assert cascade.SINGLE_CAP is None and cascade.MIN_SHARED == 1


def test_word_df_counts_pages_once_per_word():
    notes = {
        "a": {"title": "Foo", "body": "bar bar"},
        "b": {"title": "", "body": "bar"},
    }
    df = cascade.word_df(notes)
    assert df.n == 2
    assert df.counts == {"foo": 1, "bar": 2}


def test_min_shared_two_needs_two_names(monkeypatch):
    gone = {"alpha beta", "gamma delta"}
    text_one = "we keep alpha beta here"
    text_two = "alpha beta and gamma delta here"
    assert cascade.shared("x", gone, text_one) == "alpha beta"
    monkeypatch.setattr(cascade, "MIN_SHARED", 2)
    assert cascade.shared("x", gone, text_one) == ""
    assert cascade.shared("x", gone, text_two) in gone  # both shared: a name is returned
