"""R58 T4: the `ann` seam. Exact is the only built tier; above EXACT_LIMIT_ROWS the seam asks for
an approximate one, falls back to exact when there is none (or its file is stale), and never lets
a page that is not live in the matrix come back from any tier."""

import zlib

import numpy as np
import pytest
from conftest import note
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from keepfold import ann, doctor, forget, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta gamma delta eps zeta eta theta".split()
N = 40


class FakeTier:
    """An approximate tier that returns the page ids it is given (stale ones too)."""

    def __init__(self, ids=(), ready=True):
        self.ids, self.is_ready, self.dropped, self.asked = list(ids), ready, [], []

    def ready(self, path, stamp):
        self.asked.append(path.name)
        return self.is_ready

    def candidates(self, q, k):
        return self.ids

    def drop(self, root):
        self.dropped.append(root)


@pytest.fixture(autouse=True)
def no_tiers(monkeypatch):
    monkeypatch.setattr(ann, "_TIERS", {})
    monkeypatch.setattr(ann, "_WHY", {})
    monkeypatch.setattr(ann, "_AUTO", False)  # no USearch tier from an installed package


def embed(texts):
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
    for i in range(N):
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
    return semantic.recall(idx, q, embed, limit=3, hops=0, **kw)


# ---- the choice -------------------------------------------------------------------------------


def test_the_limit_is_a_constant_in_the_probed_range():
    assert 200_000 <= ann.EXACT_LIMIT_ROWS <= 400_000


def test_exact_at_and_under_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 10)
    tier = FakeTier()
    ann.register(ann.APPROX, tier)
    assert ann.choose(10, tmp_path / "v") == ann.Choice(None)
    assert tier.asked == [] and ann.why(tmp_path / "v") == ""


def test_above_the_limit_with_no_tier_installed_runs_exact_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 10)
    c = ann.choose(11, tmp_path / "v")
    assert c.tier is None and c.why == ann.NOT_INSTALLED
    assert ann.why(tmp_path / "v") == ann.NOT_INSTALLED
    assert ann.choose(5, tmp_path / "v").why == "" and ann.why(tmp_path / "v") == ""


def test_a_missing_or_stale_index_runs_exact(tmp_path, monkeypatch):
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 10)
    tier = FakeTier(ready=False)
    ann.register(ann.APPROX, tier)
    c = ann.choose(11, tmp_path / "vectors-x", ("t", 1, 2))
    assert c.tier is None and c.why == ann.MISSING
    assert tier.asked == [f"vectors-x-{ann.APPROX}{ann.SUFFIX}"]  # the file lives with the vectors
    tier.is_ready = True
    assert ann.choose(11, tmp_path / "vectors-x").tier is tier


def test_index_files_sit_under_the_vectors_folder(tmp_path):
    assert ann.base(tmp_path / ".keepfold" / "vectors-gemma-2.db") == (
        tmp_path / ".keepfold" / "vectors" / "vectors-gemma-2"
    )


# ---- exact results are the old top-k ----------------------------------------------------------


def old_top(best, k, extra):
    """`_rank`'s candidate pick before the seam."""
    n = len(best)
    t = np.partition(best, n - k)[n - k]
    return np.union1d(np.flatnonzero(best >= t), extra), t


@settings(max_examples=200, deadline=None)
@given(st.data())
def test_exact_top_rows_equal_the_old_top_k(data):
    n = data.draw(st.integers(2, 60))
    best = data.draw(hnp.arrays(np.float32, n, elements=st.floats(-1, 1, width=32)))
    k = data.draw(st.integers(1, n - 1))
    extra = np.array(sorted(data.draw(st.sets(st.integers(0, n - 1), max_size=5))), np.intp)
    rows, t = ann.top_rows(best, k, extra, ann.Choice(None), np.zeros(1), {})
    want, wt = old_top(best, k, extra)
    assert np.array_equal(rows, want) and t == wt
    assert (best >= t).sum() >= k and set(np.argsort(-best)[:k]) <= set(rows)


# ---- an approximate tier -----------------------------------------------------------------------


def test_a_tiers_candidates_are_rescored_from_the_exact_array_and_ghosts_are_dropped():
    best = np.array([0.9, 0.1, 0.8, 0.2, 0.7, 0.3], np.float32)
    rowof = {f"p{i}": i for i in range(6)}
    tier = FakeTier(["p0", "p2", "gone", "p4", "p0"])  # a forgotten id, a repeat
    rows, t = ann.top_rows(best, 2, np.array([5], np.intp), ann.Choice(tier), np.zeros(1), rowof)
    assert rows.tolist() == [0, 2, 4, 5] and t == np.float32(0.8)  # the 2nd best of its own


def test_too_few_live_candidates_fall_back_to_exact():
    best = np.array([0.9, 0.1, 0.8, 0.2], np.float32)
    rowof = {f"p{i}": i for i in range(4)}
    rows, t = ann.top_rows(
        best, 2, np.zeros(0, np.intp), ann.Choice(FakeTier(["p3", "gone"])), np.zeros(1), rowof
    )
    assert rows.tolist() == [0, 2] and t == np.float32(0.8)


def test_a_failing_tier_falls_back_to_exact():
    class Broken(FakeTier):
        def candidates(self, q, k):
            raise OSError("file gone")

    best = np.array([0.9, 0.1, 0.8, 0.2], np.float32)
    rows, _ = ann.top_rows(
        best,
        2,
        np.zeros(0, np.intp),
        ann.Choice(Broken()),
        np.zeros(1),
        {f"p{i}": i for i in range(4)},
    )
    assert rows.tolist() == [0, 2]


@pytest.mark.parametrize("q", ["alpha", "beta gamma", "delta eps zeta"])
def test_the_ranking_through_a_complete_tier_is_the_exact_ranking(idx, monkeypatch, q):
    want = ranks(idx, q)
    ids = [f"p{i:02d}" for i in range(N)]
    got_ids = ids[::-1] + ["nowhere"]
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 0)
    tier = FakeTier(got_ids)
    ann.register(ann.APPROX, tier)
    assert ann.choose(1, ann.base(idx.vault.root / semantic.CACHE)).tier is tier
    assert ranks(idx, q) == want
    assert tier.asked  # `_rank` did ask the seam


# ---- forget ------------------------------------------------------------------------------------


def test_a_forget_deletes_the_index_files_and_tells_the_tiers(root):
    d = root / ".keepfold" / "vectors"
    d.mkdir(parents=True, exist_ok=True)
    f, keep = d / f"vectors-{ann.APPROX}{ann.SUFFIX}", d / "other.txt"
    f.write_bytes(b"page vectors")
    keep.write_bytes(b"x")
    tier = FakeTier()
    ann.register(ann.APPROX, tier)
    assert f in forget.cache_files(root)  # the registry lists it, so the byte checks cover it
    note(root, "notes/zz-gone.md", "id: zz-gone\ntitle: Gone\n", "# Gone\n\nbody")
    forget.forget(Vault(root), "zz-gone")
    assert not f.exists() and keep.exists()
    assert tier.dropped == [root, root]  # before the scrub and again after the prune


def test_a_forgotten_page_never_returns_from_a_tier(root, monkeypatch):
    from conftest import FakeEmbed

    for i in range(12):
        note(
            root,
            f"notes/f{i:02d}.md",
            f"id: f{i:02d}\ntitle: Fox {i}\n",
            f"# Fox {i}\n\nthe quick brown fox number {i}",
        )
    v = Vault(root)
    e = FakeEmbed()
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, e, 4)
    ids = [p for p in idx._notes if p.startswith("f")]
    stale = FakeTier(ids)  # a tier built before the forget: it still lists every page
    ann.register(ann.APPROX, stale)
    forget.forget(v, "f03")  # `stale` still lists f03: the file a forget could not delete
    idx = Index(Vault(root), Catalog.load(Vault(root)))
    semantic.vectors(idx, e, 4)
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 0)
    hits = semantic.recall(idx, "quick brown fox", e, limit=2, hops=0)
    assert stale.asked  # the seam was reached: 4 x limit is under the page count
    assert hits and "f03" not in {h["id"] for h in hits}
    assert "f03" not in {h["id"] for h in semantic.recall(idx, "fox number 3", e, limit=20, hops=0)}


# ---- doctor ------------------------------------------------------------------------------------


def rows_of(root):
    return [r for r in doctor.check_index_store(root) if r[1] == "Fast vector index"]


def test_doctor_says_when_a_big_store_runs_exact(idx, monkeypatch):
    semantic.vectors(idx, embed, 8)
    root = idx.vault.root
    assert rows_of(root) == []  # under the limit: exact is right, no line
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 0)
    (row,) = rows_of(root)
    assert row[0] == "WARN" and "using exact search" in row[2]
    tier = FakeTier(ready=False)
    ann.register(ann.APPROX, tier)
    assert rows_of(root)[0][2] == ann.MISSING
    tier.is_ready = True
    assert rows_of(root) == []


# ---- a failing tier does not stop a forget -----------------------------------------------------


def test_every_drop_runs_then_the_first_error_is_raised(root):
    d = root / ".keepfold" / "vectors"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"vectors-{ann.APPROX}{ann.SUFFIX}"
    f.write_bytes(b"page vectors")

    class Boom(FakeTier):
        def drop(self, root):
            super().drop(root)
            raise RuntimeError(self.name)

    a, b, c = Boom(), Boom(), FakeTier()
    a.name, b.name = "first", "second"
    ann._TIERS.update(a=a, b=b, c=c)
    with pytest.raises(RuntimeError, match="first"):
        ann.drop(root)
    assert a.dropped == b.dropped == c.dropped == [root] and not f.exists()


def test_a_forget_finishes_when_a_tier_fails_then_raises(root, monkeypatch):
    """Every step of the forget runs (fold caches, store scrub, vector prune), then the tier's
    error comes out."""
    import sqlite3
    from contextlib import closing

    from conftest import FakeEmbed

    from keepfold import foldcache

    for i in range(6):
        note(root, f"notes/f{i}.md", f"id: f{i}\ntitle: Fox {i}\n", f"# Fox {i}\n\nfox {i}")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, FakeEmbed(), 4)

    def stored():
        (db,) = semantic.stores(root)
        with closing(sqlite3.connect(db)) as con:
            return {r[0] for r in con.execute("SELECT id FROM vecs")}

    assert "f3" in stored()

    class Boom(FakeTier):
        def drop(self, root):
            raise RuntimeError("tier")

    ann.register(ann.APPROX, Boom())
    ran = []
    monkeypatch.setattr(foldcache, "drop", lambda v: ran.append(v))
    with pytest.raises(RuntimeError, match="tier"):
        forget.forget(Vault(root), "f3")
    assert ran  # the fold checkpoints were still dropped
    assert "f3" not in stored() and not (root / "notes" / "f3.md").exists()  # and the rest ran


def test_a_forget_drops_the_index_files_again_after_the_prune(root, monkeypatch):
    """The prune is what changes the matrix stamp: a build that finished between the first drop
    and the prune kept a file with the forgotten vector, so the forget drops again after it."""
    from conftest import FakeEmbed

    for i in range(3):
        note(root, f"notes/f{i}.md", f"id: f{i}\ntitle: Fox {i}\n", f"# Fox {i}\n\nfox {i}")
    v = Vault(root)
    semantic.vectors(Index(v, Catalog.load(v)), FakeEmbed(), 4)
    calls, prune, drop = [], semantic.prune, ann.drop
    monkeypatch.setattr(semantic, "prune", lambda vault: calls.append("prune") or prune(vault))
    monkeypatch.setattr(ann, "drop", lambda r: calls.append("drop") or drop(r))
    forget.forget(Vault(root), "f1")
    assert "prune" in calls and "drop" in calls[calls.index("prune") :]


def test_without_the_package_the_add_on_is_not_registered(monkeypatch):
    import importlib.util

    monkeypatch.setattr(ann, "_AUTO", True)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None)
    assert ann._tier() is None and ann.APPROX not in ann._TIERS


def test_model_download_ann_installs_the_pin_then_builds(home, monkeypatch):
    """`keepfold model download --ann` is the one path that installs usearch (uv pip, pinned,
    into this Python); faked here. A missing uv is a plain sentence, not a traceback."""
    import sys

    from typer.testing import CliRunner

    from keepfold import ann_usearch, update
    from keepfold.cli import app

    ran, built = [], []
    monkeypatch.setattr(ann_usearch, "available", lambda: False)
    monkeypatch.setattr(update, "install_dir", lambda: None)
    monkeypatch.setattr(ann_usearch.shutil, "which", lambda name: "uv")
    monkeypatch.setattr(ann_usearch.subprocess, "run", lambda cmd, **k: ran.append(cmd))
    monkeypatch.setattr(ann_usearch, "build_all", lambda root, say=print: built.append(root) or 1)
    r = CliRunner().invoke(app, ["model", "download", "--ann", "--vault", str(home)])
    assert r.exit_code == 0, r.output
    assert ran == [["uv", "pip", "install", "--python", sys.executable, ann_usearch.PIN]]
    assert built
    monkeypatch.setattr(ann_usearch.shutil, "which", lambda name: None)
    r = CliRunner().invoke(app, ["model", "download", "--ann", "--vault", str(home)])
    assert r.exit_code == 1 and "uv is not on PATH" in r.output
