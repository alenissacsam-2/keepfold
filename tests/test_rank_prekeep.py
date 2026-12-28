"""A query whose cosine counts drops the pages `keep` refuses right after the keyword and phonetic
arms are read (semantic._PRE_KEEP), before the per-hit loops. It must return what the old order
returns: the same ids, scores (bit for bit), match labels and order, with `keep` rejecting none,
half, most or all of the hits, with a -word, quiet weights, chats and `near`; and the E-RARE and
E-S18 pins, which already ask `usable`, must give the same pages."""

import zlib

import numpy as np
import pytest
from conftest import note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import rank
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta gamma delta eps zeta eta theta".split()
N = 120
TL = "Timeline: [[2026-05-01]] · Source: Gemini · Date: 2026-05-0{d}\n\n"


def embed(texts):
    """8 axes, one per word, so cosines vary from page to page."""
    out = np.zeros((len(texts), 8), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in t.lower().split():
            w = w.strip(".,#?")
            if w in WORDS:
                out[k, WORDS.index(w)] += 1
    return out


@pytest.fixture
def idx(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(N):  # each page: 1 to 6 words by a stable hash, so many cosines and ties
        h = zlib.crc32(str(i).encode())
        words = [WORDS[(h >> (3 * j)) % 8] for j in range(1 + h % 6)]
        body = f"# Page {i:03d}\n\n{' '.join(words)}"
        if i % 4 == 1:
            note(
                root, f"resources/c{i:03d}.md", f"title: Chat {i:03d}\n", TL.format(d=i % 9) + body
            )
        elif i % 4 == 2:
            note(root, f"journal/2026-04-{1 + i % 28:02d}-{i}.md", f"title: Day {i}\n", body)
        else:
            note(
                root,
                f"notes/p{i:03d}.md",
                f"title: Page {i:03d}\nrelated: ['[[p{i - 1:03d}]]']\n",
                body,
            )
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.35))
    v = Vault(root)
    return Index(v, Catalog.load(v))


def _crc(share):
    """A keep that passes about `share` of the pages, by a stable hash of the id."""
    return lambda i: zlib.crc32(i.encode()) % 100 < share * 100


def both(idx, monkeypatch, q, **kw):
    """The hits with the pre-filter off (the old order) and on, with the arms' hit counts."""
    out = {}
    for on in (False, True):
        monkeypatch.setattr(rank, "_PRE_KEEP", on)
        out[on] = semantic.recall(idx, q, embed, **kw)
    return out[False], out[True]


@pytest.mark.parametrize("q", ["alpha", "beta gamma", "delta eps zeta theta", "eta alpha -zeta"])
@pytest.mark.parametrize("share", [1.0, 0.5, 0.1, 0.0])
@pytest.mark.parametrize(
    "kw", [{"limit": 4, "hops": 0}, {"limit": 8, "hops": 1}, {"limit": 5, "chats": True}]
)
def test_dropping_refused_hits_first_changes_nothing(idx, monkeypatch, q, share, kw):
    old, new = both(idx, monkeypatch, q, keep=_crc(share), **kw)
    assert new == old  # ids, order, float scores, match, via
    if share == 0.0:
        assert new == []
    assert all(_crc(share)(h["id"]) for h in new)


def test_a_keep_that_refuses_most_hits_leaves_the_same_few(idx, monkeypatch):
    old, new = both(idx, monkeypatch, "alpha beta", keep=_crc(0.05), limit=8, hops=1)
    assert new == old and 0 < len(new) < 8


@pytest.mark.parametrize("arm", ["B", "C"])
@pytest.mark.parametrize("pair", ["top", "entity"])
def test_the_pins_pick_the_same_pages(idx, monkeypatch, arm, pair):
    monkeypatch.setattr(rank, "RARE_ARM", arm)
    monkeypatch.setattr(rank, "PAIR_ARM", pair)
    for q in ("alpha gamma", "theta eps zeta delta"):
        old, new = both(idx, monkeypatch, q, keep=_crc(0.3), limit=6, hops=1)
        assert new == old


@pytest.mark.parametrize("share", [0.02, 0.05, 0.1, 0.3])
@pytest.mark.parametrize("limit", [2, 3, 8])
@pytest.mark.parametrize("q", ["alpha beta", "gamma", "theta eps zeta"])
def test_near_keeps_the_whole_arms(idx, monkeypatch, q, limit, share):
    """`near` fills from each arm's best hits, the refused pages in that pool."""
    old, new = both(idx, monkeypatch, q, keep=_crc(share), limit=limit, near=True, chats=True)
    assert new == old


def test_explain_lists_every_hit(idx, monkeypatch):
    got = {}
    for on in (False, True):
        monkeypatch.setattr(rank, "_PRE_KEEP", on)
        ex: dict = {}
        semantic.recall(idx, "alpha beta", embed, keep=_crc(0.2), explain=ex)
        got[on] = (dict(ex["kw"]), dict(ex["ph"]), ex["cover"])
    assert got[True] == got[False] and len(got[True][0]) > 0


def test_the_shared_keyword_arm_is_not_changed(idx, monkeypatch):
    """The keyword arm is memoised per index generation: a later search of the same terms with no
    keep must see every hit."""
    monkeypatch.setattr(rank, "_PRE_KEEP", True)
    full = len(semantic.keyword_arm._keyword(idx, "alpha"))
    semantic.recall(idx, "alpha", embed, keep=_crc(0.1))
    assert len(semantic.keyword_arm._keyword(idx, "alpha")) == full
