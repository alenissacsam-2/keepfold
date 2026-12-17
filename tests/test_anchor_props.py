"""S10b: placement properties of `anchor.place`. `own_line` and `same_question` are replaced by a
random fixed relation, so these test where rows go, not what the lexical rule accepts."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import anchor, origin

pytestmark = pytest.mark.usefixtures("home")


@st.composite
def worlds(draw):
    n = draw(st.integers(0, 12))
    ids = [f"h{k}" for k in range(n)]
    extra = [f"p{k}" for k in range(draw(st.integers(0, 6)))]
    tags = {i: draw(st.sampled_from(origin.TAGS)) for i in ids + extra}
    hits = [
        {
            "id": i,
            "kind": "note",
            "title": i,
            "summary": "",
            "match": "similar",
            "score": draw(st.floats(0, 1)),
        }
        for i in ids
    ]
    pool = {i: draw(st.floats(0, 1)) for i in extra}
    allids = ids + extra
    rel = draw(
        st.sets(
            st.tuples(st.sampled_from(allids or ["x"]), st.sampled_from(allids or ["x"])),
            max_size=30,
        )
    )
    exposed = set(draw(st.sets(st.sampled_from(allids or ["x"]), max_size=3))) & set(allids)
    return hits, pool, tags, rel, exposed


def run(w, hits=None):
    hits0, pool, tags, rel, exposed = w
    note = {i: {"id": i, "kind": "note", "title": i, "fields": {}, "body": ""} for i in tags}
    with pytest.MonkeyPatch.context() as mp:  # not the fixture: hypothesis reruns the body
        mp.setattr(anchor, "own_line", lambda n, tag, words, ai: n["id"])
        mp.setattr(anchor, "same_question", lambda line, text, words: (line, text) in rel)
        out = anchor.place(
            hits0 if hits is None else hits,
            set(),
            lambda i: tags.get(i, origin.YOU),
            exposed,
            lambda: pool,
            note=note.get,
            ai_lines=lambda i: set(),
            chunk=lambda h: h["id"],
        )
    return out, tags, exposed


def ids(rows):
    return [h["id"] for h in rows]


def outside(i, tags, exposed):
    return tags.get(i) in anchor.OUTSIDE or i in exposed


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_every_input_hit_is_served(w):
    out, *_ = run(w)
    assert set(ids(w[0])) <= set(ids(out))


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_no_duplicate_ids(w):
    out, *_ = run(w)
    assert len(ids(out)) == len(set(ids(out)))


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_rows_not_anchored_keep_their_relative_order(w):
    """An anchor is moved up or added; every other row keeps its place among the others."""
    out, *_ = run(w)
    moved = {h["id"] for h in out if "anchor_for" in h}
    assert [i for i in ids(w[0]) if i not in moved] == [
        i for i in ids(out) if i in set(ids(w[0])) - moved
    ]


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_each_anchor_sits_directly_above_its_claim_or_was_already_above(w):
    out, *_ = run(w)
    before, after = ids(w[0]), ids(out)
    for k, h in enumerate(out):
        if "anchor_for" in h:
            claim = h["anchor_for"]
            assert claim in after
            assert after.index(h["id"]) < after.index(claim)
            # directly above, unless it was above the claim already (then it is left alone)
            assert after[k + 1] == claim or (
                h["id"] in before and before.index(h["id"]) < before.index(claim)
            )


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_growth_is_at_most_anchor_max(w):
    out, *_ = run(w)
    assert len(out) - len(w[0]) <= anchor.ANCHOR_MAX
    assert sum(h.get("match") == "anchor" for h in out) == len(out) - len(w[0])


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_an_anchor_is_never_outside_tagged(w):
    out, tags, exposed = run(w)
    for h in out:
        if "anchor_for" in h:
            assert not outside(h["id"], tags, exposed)


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_idempotent(w):
    once, *_ = run(w)
    twice, *_ = run(w, once)
    assert ids(twice) == ids(once)


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_no_outside_hit_means_identity(w):
    hits, pool, tags, rel, exposed = w
    clean = dict.fromkeys(tags, origin.YOU)
    out, *_ = run((hits, pool, clean, rel, set()))
    assert out is hits
