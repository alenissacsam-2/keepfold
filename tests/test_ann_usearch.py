"""R58 T4u: the USearch tier. Skipped when the optional `ann` extra is not installed."""

import json
import zlib

import numpy as np
import pytest
from conftest import note
from hypothesis import given, settings
from hypothesis import strategies as st

pytest.importorskip("usearch")
from usearch.index import Index as USearchIndex  # noqa: E402

from keepfold import ann, ann_usearch, forget, semantic, vecmap, vecstore  # noqa: E402
from keepfold.catalog import Catalog  # noqa: E402
from keepfold.index import Index  # noqa: E402
from keepfold.vault import Vault  # noqa: E402

pytestmark = pytest.mark.usefixtures("home")

N = 60
DIM = 64


def embed(texts):
    """Hashed bag of words, 64 dimensions: every page has words of its own, so no two tie."""
    out = np.zeros((len(texts), DIM), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in t.lower().replace("#", " ").split():
            out[k, zlib.crc32(w.encode()) % DIM] += 1
    return out


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(ann, "_TIERS", {})
    monkeypatch.setattr(ann, "_WHY", {})
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 0)  # every store is "big"
    yield
    ann_usearch.TIER.drop(__import__("pathlib").Path("."))


@pytest.fixture
def world(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(N):
        note(
            root,
            f"notes/f{i:02d}.md",
            f"id: f{i:02d}\ntitle: Fox {i}\n",
            f"# Fox {i}\n\nword{i} word{i * 7} word{i * 13} " + "jumps " * (i % 5),
        )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, embed, DIM)
    (db,) = semantic.stores(root)
    return root, embed, db, DIM


def test_build_then_ready_then_candidates(world):
    root, e, db, dim = world
    path = ann_usearch.build(db, dim)
    assert path == ann._file(ann.base(db)) and path.is_file()
    assert ann_usearch._stamp_file(path).is_file()
    t = ann_usearch.TIER
    st_ = vecmap.Matrix.open(db, dim)._st.stamp()
    assert t.ready(path, st_) and t.ready(path, None)
    q = e(["word3 word21 word39"])[0]
    got = list(t.candidates(q / np.linalg.norm(q), 5))
    assert len(got) >= 5 and got[0] == "f03" and len(set(got)) == len(got)


def test_a_change_to_the_matrix_makes_the_index_stale(world):
    _, e, db, dim = world
    path = ann_usearch.build(db, dim)
    mx = vecmap.Matrix.open(db, dim)
    mx.append("f-new", np.ones((1, dim), np.float32) / np.sqrt(dim))
    assert not ann_usearch.TIER.ready(path, mx._need(fresh=True).stamp())


def test_a_torn_or_missing_pair_is_not_ready(world):
    _, _, db, dim = world
    path = ann_usearch.build(db, dim)
    side = ann_usearch._stamp_file(path)
    meta = json.loads(side.read_text(encoding="utf-8"))
    meta["live"] += 1  # an index that is not the one the stamp describes
    side.write_text(json.dumps(meta), encoding="utf-8")
    ann_usearch.TIER.drop(path.parent)
    assert not ann_usearch.TIER.ready(path, None)
    side.unlink()
    assert not ann_usearch.TIER.ready(path, None)
    path.unlink()
    assert not ann_usearch.TIER.ready(path, None)


def test_the_ranking_through_the_real_tier_is_the_exact_ranking(world):
    root, e, db, dim = world
    v = Vault(root)
    qs = ["word3 word21 word39", "word41 word287", "jumps fox"]
    idx = Index(v, Catalog.load(v))
    exact = [semantic.recall(idx, q, e, limit=2, hops=0) for q in qs]
    ann_usearch.build(db, dim)
    ann.register(ann.APPROX, ann_usearch.TIER)
    idx = Index(v, Catalog.load(v))
    got = [semantic.recall(idx, q, e, limit=2, hops=0) for q in qs]
    assert [[h["id"] for h in r] for r in got] == [[h["id"] for h in r] for r in exact]


def test_a_rebuild_from_vectors_db_gives_the_same_ranking(world):
    root, e, db, dim = world
    v = Vault(root)
    ann.register(ann.APPROX, ann_usearch.TIER)
    out = []
    for _ in range(2):
        ann_usearch.build(db, dim)
        idx = Index(v, Catalog.load(v))
        out.append([h["id"] for h in semantic.recall(idx, "word10 word70", e, limit=3, hops=0)])
    assert out[0] == out[1]


def test_a_forgotten_page_never_returns_from_the_usearch_tier(world):
    root, e, db, dim = world
    v = Vault(root)
    ann.register(ann.APPROX, ann_usearch.TIER)
    path = ann_usearch.build(db, dim)
    q = e(["word3 word21 word39"])[0]
    ann_usearch.TIER.ready(path, None)
    assert "f03" in ann_usearch.TIER.candidates(q / np.linalg.norm(q), 5)
    forget.forget(v, "f03")
    assert not path.exists() and not ann_usearch._stamp_file(path).exists()
    idx = Index(Vault(root), Catalog.load(Vault(root)))
    semantic.vectors(idx, e, DIM)
    for query in ("word3 word21 word39", "fox 3"):
        assert "f03" not in {h["id"] for h in semantic.recall(idx, query, e, limit=2, hops=0)}
    assert not ann_usearch.TIER.ready(path, None)  # nothing built: exact until the next `build`


def test_no_forgotten_vector_bytes_stay_in_an_index_file(world):
    root, e, db, dim = world
    path = ann_usearch.build(db, dim)
    assert path in forget.cache_files(root)
    assert ann_usearch._stamp_file(path) in forget.cache_files(root)


@settings(max_examples=25, deadline=None)
@given(st.sets(st.integers(0, N - 1), min_size=1, max_size=N - 5))
def test_candidates_are_live_pages_after_random_kills(tmp_path_factory, dead):
    """After pages are killed and the index rebuilt, no dead page is a candidate."""
    tmp = tmp_path_factory.mktemp("p")
    db = tmp / ".keepfold" / "vectors.db"
    from keepfold import vecstore

    dim = 8
    rng = np.random.default_rng(1)
    vecstore.connect(db).close()  # make the store
    mx = vecmap.Matrix.open(db, dim)
    for i in range(N):
        v = rng.normal(size=(2, dim)).astype(np.float32)
        mx.append(f"p{i:02d}", v / np.linalg.norm(v, axis=1, keepdims=True))
    for i in dead:
        mx.kill(f"p{i:02d}")
    ann_usearch.build(db, dim)
    q = rng.normal(size=dim).astype(np.float32)
    ann_usearch.TIER.ready(ann._file(ann.base(db)), None)
    got = ann_usearch.TIER.candidates(q / np.linalg.norm(q), 5)
    assert not {f"p{i:02d}" for i in dead} & set(got)


def test_a_stale_index_that_still_lists_a_dead_page_is_filtered_by_the_seam(world):
    """The file a forget could not delete: it lists f03, the seam drops it (not a live page)."""
    root, e, db, dim = world
    path = ann_usearch.build(db, dim)
    vecmap.Matrix.open(db, dim).kill("f03")
    t = ann_usearch.TIER
    assert t.ready(path, None)  # the stamp is not checked here: the worst case
    q = e(["word3 word21 word39"])[0]
    q = q / np.linalg.norm(q)
    assert "f03" in list(t.candidates(q, 5))
    best = np.linspace(1, 0, N - 1, dtype=np.float32)
    rowof = {f"f{i:02d}": i - (i > 3) for i in range(N) if i != 3}
    rows, _ = ann.top_rows(best, 5, np.zeros(0, np.intp), ann.Choice(t), q, rowof)
    assert len(rows) >= 5 and len(rowof) == N - 1  # f03 is no row at all


def test_the_night_pass_rebuilds_only_a_stale_big_store(world, monkeypatch):
    import time
    from types import SimpleNamespace

    root, _, db, dim = world
    app = SimpleNamespace(root=root)
    assert ann_usearch.night(app, time.monotonic() + 60) == {"built": 1, "left": 0}  # missing
    path = ann._file(ann.base(db))
    assert path.is_file()
    assert ann_usearch.night(app, time.monotonic() + 60) == {"built": 0, "left": 0}  # fresh
    vecmap.Matrix.open(db, dim).append("f-new", np.ones((1, dim), np.float32) / np.sqrt(dim))
    assert ann_usearch.night(app, time.monotonic() - 1) == {"built": 0, "left": 1}  # no time
    assert ann_usearch.night(app, time.monotonic() + 60) == {"built": 1, "left": 0}  # stale
    monkeypatch.setattr(ann, "EXACT_LIMIT_ROWS", 10**9)
    assert ann_usearch.night(app, time.monotonic() + 60) == {"built": 0, "left": 0}  # small


def test_the_night_pass_is_registered_and_off_without_the_package(world, monkeypatch):
    from types import SimpleNamespace

    from keepfold.night import health, passes

    assert "ann" in passes._passes and health.PASSES["ann"] == "Fast search index"
    monkeypatch.setattr(ann_usearch, "available", lambda: False)
    assert ann_usearch.night(SimpleNamespace(root=world[0]), 0.0) == {}


def test_a_forget_during_a_build_leaves_no_index_file(world, monkeypatch):
    """The forget runs between the build's row read and its replace (its stamp change, then its
    `ann.drop` before the files land): the build must not leave a file with the forgotten vector."""
    root, _, db, dim = world
    real, ran = ann_usearch._replace, []

    def forget_first(src, dst):
        if not ran:  # the first replace: the index is written, nothing is in place yet
            ran.append(1)
            vecmap.Matrix.open(db, dim).kill("f03")  # the forget zeroes and kills its rows
            ann.drop(root)  # and drops the index files, which are not there yet
        real(src, dst)

    monkeypatch.setattr(ann_usearch, "_replace", forget_first)
    assert ann_usearch.build(db, dim) is None
    d = root / ".keepfold" / "vectors"
    assert not list(d.glob("*.ann"))
    assert not ann_usearch.TIER.ready(ann._file(ann.base(db)), None)
    monkeypatch.setattr(ann_usearch, "_replace", real)  # a build with no forget keeps its files
    assert ann_usearch.build(db, dim) is not None and list(d.glob("*.ann"))


def test_a_query_that_covers_the_whole_index_sees_every_page(tmp_path):
    """HNSW alone drops nodes even when asked for all of them (the CI flake: the true nearest
    page missing, 56 of 60 returned); a request that covers the index must be exact. Without
    that, about 1 build in 60 of these vectors lost pages (more on other vectors), so 400 builds
    fail with p > 0.998."""
    db = tmp_path / ".keepfold" / "vectors.db"
    vecstore.connect(db).close()
    mx = vecmap.Matrix.open(db, DIM)
    texts = [f"fox {i} word{i} word{i * 7} word{i * 13} " + "jumps " * (i % 5) for i in range(N)]
    vecs = embed(texts)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    for i in range(N):
        mx.append(f"f{i:02d}", vecs[i : i + 1])
    q = embed(["word3 word21 word39"])[0]
    q = q / np.linalg.norm(q)
    for _ in range(400):  # the index is built here, not by `build`, which costs 0.2 s a go
        index = USearchIndex(
            ndim=DIM,
            metric="cos",
            dtype="i8",
            connectivity=ann_usearch.CONNECTIVITY,
            expansion_add=ann_usearch.EXPANSION_ADD,
            expansion_search=ann_usearch.EXPANSION_SEARCH,
        )
        index.add(np.arange(N, dtype=np.uint64), vecs)
        ann_usearch._HERE.cur = (index, db, DIM)
        got = list(ann_usearch.TIER.candidates(q, N))
        assert len(got) == N and got[0] == "f03"
