"""R58 T2: `_rank` scores the cosines of a candidate set (the best RANK_K x limit pages, every
keyword, phonetic and own-line hit) and widens it when a page outside could still rank. The
result must be exactly the full pass's (`explain` and `rrf` read every page)."""

import zlib

import numpy as np
import pytest
from conftest import note

from keepfold import graph, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta gamma delta eps zeta eta theta".split()
N = 40


def embed(texts):
    """8 axes, one per word, so cosines vary from page to page."""
    out = np.zeros((len(texts), 8), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in t.lower().split():
            w = w.strip(".,#")
            if w in WORDS:
                out[k, WORDS.index(w)] += 1
    return out


@pytest.fixture
def idx(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(N):  # each page: 1 to 5 words by a stable hash, so many cosines and ties
        h = zlib.crc32(str(i).encode())
        words = [WORDS[(h >> (3 * j)) % 8] for j in range(1 + h % 5)]
        note(
            root,
            f"notes/p{i:02d}.md",
            f"title: Page {i:02d}\n",
            f"# Page {i:02d}\n\n{' '.join(words)}",
        )
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.2))
    v = Vault(root)
    return Index(v, Catalog.load(v))


def ranks(idx, q, **kw):
    return semantic.recall(idx, q, embed, **kw)


def full(idx, q, monkeypatch, **kw):
    with monkeypatch.context() as m:
        m.setattr(semantic, "RANK_K", 10**6)
        return ranks(idx, q, **kw)


@pytest.mark.parametrize("q", ["alpha", "beta gamma", "delta eps zeta", "theta", "eta alpha"])
@pytest.mark.parametrize(
    "kw",
    [
        {"limit": 3, "hops": 0},
        {"limit": 5, "hops": 1},
        {"limit": 4, "hops": 1, "near": True, "chats": True},
    ],
)
def test_the_candidate_set_gives_the_full_passs_hits(idx, monkeypatch, q, kw):
    monkeypatch.setattr(semantic, "RANK_K", 1)  # 3 to 5 candidates of 40: it must widen to be right
    got = ranks(idx, q, **kw)
    assert got and got == full(idx, q, monkeypatch, **kw)


def test_a_quiet_boost_widens_the_set(idx, monkeypatch):
    """A page far down the cosines, weighted x20, leads: no top-k of cosines holds it, so the
    bound must send `_rank` round again until it does."""
    monkeypatch.setattr(semantic, "RANK_K", 1)
    seen = []
    real = semantic._w_max
    monkeypatch.setattr(semantic, "_w_max", lambda *a: seen.append(1) or real(*a))
    best = ranks(idx, "alpha", limit=2, hops=0)[0]["id"]
    one = len(seen)
    low = next(h["id"] for h in full(idx, "alpha", monkeypatch, limit=40, hops=0)[-3:])
    assert low != best
    got = ranks(idx, "alpha", limit=2, hops=0, quiet={low: 20.0})
    assert got[0]["id"] == low and len(seen) - one > 1  # more than one pass
    assert got == full(idx, "alpha", monkeypatch, limit=2, hops=0, quiet={low: 20.0})


def test_a_keyword_hit_under_the_top_k_is_scored(idx, monkeypatch):
    """A page named by the query's words is a candidate whatever its cosine."""
    monkeypatch.setattr(semantic, "RANK_K", 1)
    note(idx.vault.root, "notes/zz.md", "title: Qzx wibble\n", "# Qzx wibble\n\nbeta")
    v = Vault(idx.vault.root)
    idx2 = Index(v, Catalog.load(v))
    got = ranks(idx2, "qzx wibble", limit=2, hops=0)
    assert "zz" in [h["id"] for h in got]
    assert got == full(idx2, "qzx wibble", monkeypatch, limit=2, hops=0)


def test_explain_and_rrf_read_every_page(idx, monkeypatch):
    monkeypatch.setattr(semantic, "RANK_K", 1)
    ex = {}
    hits = ranks(idx, "alpha", limit=2, hops=0, explain=ex)
    assert set(ex) >= {
        "cos",
        "kw",
        "ph",
        "cover",
        "ph_cover",
        "at",
        "fused",
        "score",
        "chats",
        "quiet",
        "current",
        "w",
        "w_ph",
        "older",
        "floor",
        "entity",
    }
    assert len(ex["cos"]) == len(ex["at"]) == N  # every page, not the candidate set
    assert hits == full(idx, "alpha", monkeypatch, limit=2, hops=0)
    rrf = ranks(idx, "alpha", limit=2, hops=0, fuse="rrf")
    assert rrf == full(idx, "alpha", monkeypatch, limit=2, hops=0, fuse="rrf")


def test_the_chunk_offset_comes_from_the_array(idx, monkeypatch):
    """`at` (a hit's best chunk) is the same with and without explain."""
    note(
        idx.vault.root,
        "notes/long.md",
        "title: Long\n",
        "# Long\n\n" + "filler words here. " * 400 + "\n\nalpha alpha alpha\n",
    )
    v = Vault(idx.vault.root)
    idx2 = Index(v, Catalog.load(v))
    monkeypatch.setattr(semantic, "RANK_K", 1)
    ex = {}
    a = ranks(idx2, "alpha alpha", limit=12, hops=0)
    b = ranks(idx2, "alpha alpha", limit=12, hops=0, explain=ex)
    assert a == b and next(h for h in a if h["id"] == "long")["at"] == ex["at"]["long"] > 0


def test_w_max_bounds_every_page_weight(idx):
    """The bound the widening trusts is at least `_weight` of any page."""
    quiet = {"p00": 3.0, "p01": 0.4}
    cap = semantic._w_max(quiet, True)
    for i in idx._notes:
        assert semantic._weight(idx, i, False, quiet, True) <= cap


@pytest.fixture
def named(tmp_path, monkeypatch):
    """More pages than graph.INLINE, so a cold first search starts the graph's background fill
    (`graph.ensure`) and serves part of the entity rows: `settled` below waits for it."""
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(graph.INLINE + 20):  # "alpha" only in the Quillon pages of every 18th
        h = zlib.crc32(str(i).encode())
        words = [WORDS[1 + (h >> (3 * j)) % 7] for j in range(1 + h % 5)]
        who = (
            " We met Quillon Marsh there." + " alpha alpha alpha" * (i % 18 == 0)
            if i % 9 == 0
            else ""
        ) + (" Then Ysolde Parrish came." if i % 11 == 0 else "")
        note(
            root,
            f"notes/p{i:02d}.md",
            f"title: Page {i:02d}\n",
            f"# Page {i:02d}\n\n{' '.join(words)}.{who}",
        )
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.2))
    v = Vault(root)
    return Index(v, Catalog.load(v))


def settled(idx):
    """The entity rows all written: a cold search then sees what a later one does."""
    t = graph._FILLS.get(id(idx._store))
    if t is not None:
        t.join()
    graph.fill(idx._store)


def test_a_cold_first_call_serves_what_the_full_pass_serves(named, monkeypatch):
    """R58 T2 review: the first top-k call on a cold Index (no stack row map, no vectors read
    yet) is the full pass's answer, entity bridges included. The graph's own background fill
    (more than INLINE pending pages) changes the first calls of ANY pass, so it settles first."""
    settled(named)
    semantic.release()  # nothing of the stack kept: this call is the cold one
    monkeypatch.setattr(semantic, "RANK_K", 1)
    cold = ranks(named, "alpha", limit=6, hops=1)
    assert any("(entity)" in h.get("via", "") for h in cold)  # the bridges are in play
    assert cold == full(named, "alpha", monkeypatch, limit=6, hops=1)
