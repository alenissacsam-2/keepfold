"""`ScaledHits` (E-LAT): the keyword arm's hits kept as the hot postings' arrays, read lazily.

It must be the dict `keyword_arm._scaled` built from `fts_scores` (same ids, same scaled values
bit for bit, the best hits first), and `_rank`, which walks it, must return what it returned with
that dict: `semantic.recall` is compared with the lazy arm and with the arm forced back to the dict
over limits, hops, quiet weights, a `keep` filter, own pages, withheld pages and tied scores. The
10k-page run is the one the experiment's pre-registration names (marked slow).

The experiment first planned an exact MaxScore over the postings; the profile showed hot.py's
numpy scoring is 2-22 ms at 50k and the Python per-hit passes were the cost, so what is tested
here is the lazy read, which keeps FTS5's own scores and needs no rescoring."""

import itertools
import random

import numpy as np
import pytest
from test_hot_postings import NUMPY_PATH, Env, synthetic, truth

from keepfold import hot, semantic
from keepfold.index import Index, fts_query

pytestmark = [pytest.mark.usefixtures("home"), NUMPY_PATH]

WORDS = ["common", "alpha", "beta", "gamma", "delta", "omega", "filler", "tie"]


@pytest.fixture(autouse=True)
def low_threshold(monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 2))
    hot.errors.clear()
    yield
    assert not hot.errors, hot.errors


@pytest.fixture
def env(tmp_path):
    made = []

    def make(pages) -> Env:
        e = Env(tmp_path / f"e{len(made)}")
        for id, (t, b) in pages.items():
            e.write(id, t, b)
        e.sync()
        made.append(e)
        return e

    yield make
    for e in made:
        e.close()


def pages(n: int, seed: int = 1) -> dict[str, tuple[str, str]]:
    """Zipf-ish words, and every ninth page a copy of the one before: equal scores."""
    rng, out = random.Random(seed), {}
    for i in range(n):
        if i % 9 == 8:
            out[f"p{i:05d}"] = (out[f"p{i - 1:05d}"][0], out[f"p{i - 1:05d}"][1])
            continue
        body = " ".join(
            rng.choices(WORDS, weights=[40, 20, 10, 6, 4, 2, 15, 3], k=rng.randint(5, 40))
        )
        out[f"p{i:05d}"] = (f"Page {i} {rng.choice(WORDS)}", body)
    return out


def queries(n: int, seed: int = 2) -> list[str]:
    rng = random.Random(seed)
    return [" ".join(rng.sample(WORDS, rng.randint(1, 5))) for _ in range(n)]


def the_dict(e: Env, match: str) -> dict[str, float]:
    """What `_scaled` made of FTS5's own answer."""
    got = [(i, s) for i, s in truth(e, match) if i not in e.idx._withheld]
    top = max((-b for _, b in got), default=0.0)
    return {i: -b / top for i, b in got} if top > 0 else {}


def check_hits(e: Env, text: str, k: int = 40) -> bool:
    """Equal to the dict, bit for bit; best first; point reads. False when FTS5 answered."""
    match = fts_query(text, any_word=True)
    hits = e.idx.scaled_hits(match)
    if hits is None:
        return False
    want = the_dict(e, match)
    assert bool(hits) == bool(want)
    # point reads first: nothing has asked for the whole dict yet
    for i in itertools.islice(want, 0, None, max(1, len(want) // 7)):
        assert hits[i] == want[i] and i in hits and hits.get(i) == want[i]
    assert "no-such-page" not in hits and hits.get("no-such-page", -1.0) == -1.0
    got = list(itertools.islice(hits.best_first(), k))
    ranked = sorted(want.values(), reverse=True)[:k]
    assert [v for _, v in got] == ranked, text
    assert all(want[i] == v for i, v in got)
    edge = ranked[-1] if len(got) == k else None  # past the edge the tie may be cut either way
    assert {i for i, v in got if v != edge} == {i for i, v in want.items() if v > (edge or -1)}
    assert dict(hits) == want and len(hits) == len(want)  # the full read, last
    return True


def test_the_lazy_hits_are_the_dict_fts5_gives(env):
    e = env(synthetic(80))
    e.warm("common*", "alpha*", "beta*")
    answered = [
        check_hits(e, q) for q in ("common", "common alpha", "alpha beta", "beta common", "nothing")
    ]
    assert any(answered)


def test_a_withheld_page_is_not_a_hit_and_not_the_scale(env):
    e = env(synthetic(80))
    e.warm("common*", "alpha*")
    best = next(iter(e.idx.scaled_hits('"common"* OR "alpha"*').best_first()))[0]
    e.idx.withhold = lambda ix: {best, "p004", "p008"}
    e.idx.refresh()
    assert check_hits(e, "common alpha")
    assert best not in e.idx.scaled_hits('"common"* OR "alpha"*')


def test_no_visible_hit_is_an_empty_mapping(env):
    e = env(synthetic(30))
    e.warm("common*")
    e.idx.withhold = lambda ix: set(e.idx._notes)
    e.idx.refresh()
    hits = e.idx.scaled_hits('"common"*')
    assert hits is not None and not hits and len(hits) == 0 and list(hits.best_first()) == []


def test_a_query_with_no_hot_word_is_the_dicts_answer(env):
    e = env(synthetic(80))  # no entry built: FTS5 answers, scaled_hits steps aside
    assert e.idx.scaled_hits('"common"*') is None


def test_ties_come_best_first_and_a_page_written_since_is_exact(env):
    e = env(pages(120))
    e.warm("common*", "alpha*", "tie*")
    e.write("p00003", "Now", "alpha alpha tie tie common")
    e.write("p00004", "Gone", "nothing here")
    e.sync()
    assert all(check_hits(e, q) for q in ("alpha tie", "common alpha tie", "tie"))


class Hash4:
    """A fake embedder: a text is the counts of its words' hashes over four axes."""

    def __call__(self, texts):
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in t.lower().split():
                out[k, sum(map(ord, w)) % 4] += 1
        return out


def _recall_all(ix: Index, rng: random.Random, monkeypatch, embed=None, n: int = 30) -> list:
    ids, out = sorted(ix._notes), []
    for q in queries(n, seed=3):
        quiet = (
            None
            if rng.random() < 0.5
            else {i: rng.choice([0.0, 0.5, 2.0]) for i in rng.sample(ids, 8)}
        )
        own = set(rng.sample(ids, rng.choice([0, 0, 2])))
        m = rng.randrange(2, 5)
        keep = None if rng.random() < 0.6 else (lambda i, m=m: sum(map(ord, i)) % m != 0)
        monkeypatch.setattr(semantic, "_own_pages", lambda index, query, own=own: own)
        for limit, hops in ((1, 0), (5, 1), (8, 1), (20, 2)):
            out.append(
                (
                    q,
                    limit,
                    hops,
                    semantic.recall(
                        ix,
                        q,
                        embed,
                        limit=limit,
                        hops=hops,
                        chats=rng.random() < 0.3,
                        quiet=quiet,
                        keep=keep,
                    ),
                )
            )
    return out


def test_the_keyword_only_rank_returns_what_it_did_with_the_dict(env, monkeypatch):
    e = env(pages(300))
    e.warm("common*", "alpha*", "beta*", "filler*", "gamma*")
    used = []
    real = Index.scaled_hits
    monkeypatch.setattr(Index, "scaled_hits", lambda self, m: used.append(1) or real(self, m))
    lazy = _recall_all(e.idx, random.Random(5), monkeypatch)
    assert used and any(real(e.idx, fts_query(q, any_word=True)) for q in queries(30, seed=3))
    monkeypatch.setattr(Index, "scaled_hits", lambda self, m: None)  # the old pass: a dict
    assert lazy == _recall_all(e.idx, random.Random(5), monkeypatch)
    assert any(h for _, _, _, h in lazy)


def test_with_an_embedder_the_arm_is_read_whole_and_the_result_is_the_same(env, monkeypatch):
    """The cosine arm's seeding (`keys`, `items`, the cover shares) reads every hit."""
    e = env(pages(300))
    e.warm("common*", "alpha*", "beta*", "filler*")
    lazy = _recall_all(e.idx, random.Random(8), monkeypatch, Hash4(), n=12)
    with monkeypatch.context() as m:
        m.setattr(Index, "scaled_hits", lambda self, match: None)
        assert lazy == _recall_all(e.idx, random.Random(8), monkeypatch, Hash4(), n=12)
        for q in queries(15, seed=4):
            plain = semantic._keyword(e.idx, q)
            m.undo()
            got = semantic._keyword(e.idx, q)
            m.setattr(Index, "scaled_hits", lambda self, match: None)
            assert dict(got) == plain and list(got) == list(plain), q
    assert any(h for _, _, _, h in lazy)


@pytest.mark.slow
def test_ten_thousand_pages_two_hundred_queries(env):
    e = env(pages(10_000, seed=9))
    for w in WORDS:
        e.warm(w + "*")
    n = sum(check_hits(e, q, k=50) for q in queries(200, seed=6))
    assert n > 150  # the hot path answered most of them


def test_a_hot_words_pages_come_from_its_postings_as_fts5_finds_them(env):
    """`fts_ids` (the cover shares, the minus words): the same pages, in rowid order."""
    e = env(pages(150))
    e.warm("common*", "alpha*", "tie*")
    e.write("p00003", "Now", "alpha tie")
    e.write("p00004", "Gone", "nothing here")
    e.idx.withhold = lambda ix: {"p00010", "p00020"}
    e.sync()
    e.idx.refresh()
    for text in ("common", "alpha", "tie alpha", "common tie", "gamma", "nothing"):
        for any_word in (False, True):
            match = fts_query(text, any_word)
            want = [i for i, _ in truth(e, match) if i not in e.idx._withheld]
            assert sorted(e.idx.fts_ids(match)) == sorted(want), (match, any_word)
