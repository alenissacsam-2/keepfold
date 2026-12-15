"""R71 C, R58 T1: the vector store's rows as a mapped float32 file (keepfold.vecmap)."""

import gc
import subprocess
import sys
import textwrap
import time
from contextlib import closing

import numpy as np
import pytest
from conftest import FakeEmbed, note
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from keepfold import _proc, semantic, vecmap, vecstore
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

DIM = 8


def unit(rng, n):
    v = rng.normal(size=(n, DIM)).astype(np.float32)
    return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float16)


def put(db, pages: dict, rng=None):
    """Save {id: chunk count} (random unit rows, starts 0, 10, 20...) into the store at `db`."""
    rng = rng or np.random.default_rng(1)
    with closing(vecstore.connect(db)) as con:
        vecstore.put(
            con,
            {
                i: (f'["{i}.md", 1, 1]', True, np.arange(n, dtype=np.int32) * 10, unit(rng, n))
                for i, n in pages.items()
            },
        )


def cache_of(db):
    with closing(vecstore.connect(db, create=False)) as con:
        return {i: (m, full, s, v) for i, m, full, s, v in vecstore.rows(con, DIM)}


@pytest.fixture
def db(tmp_path):
    return tmp_path / ".keepfold" / "vectors.db"


def best_of(stack, q):
    """{page id: (best cosine, its chunk start)} from a stack, as semantic's recall reads one."""
    ids, page, start, m = stack
    best, where = semantic.best_chunks(page, start, m @ q, len(ids))
    return {i: (float(b), int(w)) for i, b, w in zip(ids, best, where, strict=True)}


def test_matrix_matches_stack(db, monkeypatch):
    monkeypatch.setattr(vecmap, "BLOCK", 7)  # many blocks, the last one short
    put(db, {f"p{k:02}": 1 + k % 5 for k in range(30)})
    q = unit(np.random.default_rng(9), 1)[0].astype(np.float32)
    old = vecstore.stack(cache_of(db), DIM)
    cache = cache_of(db)
    mx = vecmap.Matrix.open(db, DIM)
    assert mx.sync() and not mx.sync()  # the second finds nothing new
    got = mx.stack(cache)
    assert got is not None and got[0] == old[0]  # the same pages in the same order
    assert np.array_equal(got[1], old[1]) and np.array_equal(got[2], old[2])
    assert len(got[3]) == len(old[3]) and got[3].shape == old[3].shape
    assert np.allclose(got[3] @ q, old[3] @ q, atol=1e-6, rtol=0)
    a, b = best_of(got, q), best_of(old, q)
    assert a.keys() == b.keys() and all(
        abs(a[i][0] - b[i][0]) < 1e-6 and a[i][1] == b[i][1] for i in a
    )
    assert np.array_equal(np.asarray(got[3]), old[3])  # float32 held, widened from the float16 rows
    want = sorted(b, key=lambda i: (-b[i][0], i))[:10]
    assert [i for i, _, _ in mx.score(q, 10)] == want
    assert [i for i, _, _ in mx.score(q, 10, alive=lambda i: i != want[0])] == [
        *want[1:],
        sorted(set(b) - set(want), key=lambda i: (-b[i][0], i))[0],
    ]
    assert mx.ids_for(0) == ("p00", 0) and mx.ids_for(2) == ("p01", 1)
    for k in cache:  # each entry is a view of the mapping now
        assert cache[k][3].dtype == np.float32 and not cache[k][3].flags.owndata


def test_equal_scores_rank_by_page_id(db):
    with closing(vecstore.connect(db)) as con:
        v = unit(np.random.default_rng(2), 1)
        vecstore.put(
            con, {i: ('["a", 1, 1]', True, np.zeros(1, np.int32), v) for i in ("b", "c", "a")}
        )
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    got = mx.score(v[0].astype(np.float32), 3)
    assert [i for i, _, _ in got] == ["a", "b", "c"]


def test_append_kill_compact(db, monkeypatch):
    monkeypatch.setattr(vecmap, "COMPACT_MIN", 0)
    rng = np.random.default_rng(3)
    put(db, {f"p{k}": 4 for k in range(8)}, rng)
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    assert (mx.rows, mx.dead) == (32, 0)
    put(db, {"p0": 6}, rng)  # a changed page: appended, its old rows dead (1 of 8 pages)
    assert mx.sync() and (mx.rows, mx.dead) == (38, 4)  # 4 of 38 rows: under a quarter
    with closing(vecstore.connect(db)) as con:
        assert vecstore.delete(con, ["p1", "p2"]) == 2
    assert mx.sync() and mx.dead == 0 and mx.rows == 26  # 12 of 38 dead: compacted
    assert [f.name for f in (db.parent / "vectors").iterdir()] == ["vectors-2.f32"]
    cache = cache_of(db)
    got = mx.stack(cache)
    assert got is not None and sorted(got[0]) == sorted(cache) and len(got[3]) == 26
    old = vecstore.stack(cache_of(db), DIM)
    q = unit(rng, 1)[0].astype(np.float32)
    a, b = best_of(got, q), best_of(old, q)
    assert a.keys() == b.keys() and all(abs(a[i][0] - b[i][0]) < 1e-6 for i in a)
    assert mx.kill("p3") == 4 and mx.dead == 4
    assert mx.stack(cache_of(db)) is None  # p3 is still a vecs row: the caller falls back
    mx.append("p3", unit(rng, 2))  # a direct append (the vecs table stays the truth)
    assert mx.rows == 28 and mx.ids_for(26) == ("p3", 0)
    assert mx.compact() == 4 and (mx.rows, mx.dead) == (24, 0)


def test_the_vecs_table_stays_the_truth(db):
    put(db, {"a": 2, "b": 3})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    mx.append("ghost", unit(np.random.default_rng(4), 2))
    assert mx.rows == 7
    put(db, {"c": 1})  # gen moved: a sync reads the new row, and `ghost` is not a vecs row
    with closing(vecstore.connect(db)) as con:
        vecstore.delete(con, ["b"])
    mx.sync()
    live = {mx.ids_for(r)[0] for r in range(mx.rows)}
    cache = cache_of(db)
    assert set(cache) == {"a", "c"} and mx.stack(cache) is not None
    assert live >= {"a", "c", "ghost"} and "b" not in live  # the delete blanked b's id
    assert mx.dead >= 3  # b's rows are dead, not gone


def test_a_changed_dim_builds_the_file_again(db):
    put(db, {"a": 2})
    vecmap.Matrix.open(db, DIM).sync()
    with closing(vecstore.connect(db)) as con:
        vecstore.delete(con, ["a"])
    with closing(vecstore.connect(db)) as con:
        vecstore.put(
            con, {"a": ('["a", 1, 1]', True, np.zeros(3, np.int32), np.ones((3, 5), np.float16))}
        )
    mx = vecmap.Matrix.open(db, 5)
    mx.sync()
    assert (mx.rows, mx.dim) == (3, 5)
    assert [f.name for f in (db.parent / "vectors").iterdir()] == ["vectors-2.f32"]


def test_zero_overwrites_every_version_of_a_page(db):
    rng = np.random.default_rng(5)
    put(db, {"keep": 2, "gone": 3}, rng)
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    secret = bytes(np.asarray(cache_of(db)["gone"][3], np.float32).tobytes())
    put(db, {"gone": 4}, rng)  # a newer version: the old one is dead, not overwritten
    mx.sync()
    f = db.parent / "vectors" / "vectors-1.f32"
    assert secret in f.read_bytes()
    assert mx.zero(["gone", "nobody"]) == 3 + 4
    assert secret not in f.read_bytes() and mx.dead == 7
    assert not np.asarray(mx._st.arr[2:]).any()  # this process's mapping sees it
    mx.compact()
    assert not any(secret in p.read_bytes() for p in (db.parent / "vectors").iterdir())


CHILD = textwrap.dedent("""
    import sys
    import numpy as np
    from pathlib import Path
    from keepfold import vecmap
    mx = vecmap.Matrix.open(Path(sys.argv[1]), 8)
    mx.sync()
    arr = mx._st.arr
    print("mapped", flush=True)
    sys.stdin.readline()
    print(float(np.abs(arr.astype(np.float32)).sum()), flush=True)
""")


def test_zero_visible_to_other_mapping(db):
    put(db, {"a": 3, "b": 3})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    p = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(db)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        creationflags=_proc.NO_WINDOW,
    )
    try:
        assert p.stdout.readline().strip() == "mapped"
        assert mx.zero(["a"]) == 3  # the child has the file mapped
        p.stdin.write("go\n")
        p.stdin.flush()
        seen = float(p.stdout.readline())
    finally:
        p.stdin.close()
        p.wait(timeout=30)
    arr = np.asarray(mx._st.arr, np.float32)
    assert not arr[:3].any() and arr[3:].any()
    assert seen == pytest.approx(float(np.abs(arr).sum()))


def test_old_generation_unlinked_when_unmapped(db, monkeypatch):
    monkeypatch.setattr(vecmap, "COMPACT_MIN", 0)
    put(db, {f"p{k}": 3 for k in range(4)})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    held = mx.stack(cache_of(db))  # a search still holds the first generation
    one = db.parent / "vectors" / "vectors-1.f32"
    assert one.exists()
    mx.kill("p0")
    assert mx.compact() == 3
    two = db.parent / "vectors" / "vectors-2.f32"
    assert two.exists() and mx.leftovers() in ([], [one])
    del held
    gc.collect()
    mx.close()  # the next start (open) and close try the old generations again
    assert not one.exists() and two.exists() and vecmap.Matrix.open(db, DIM).leftovers() == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps a mapped file")
def test_windows_mapped_unlink_deferred(db, monkeypatch):
    monkeypatch.setattr(vecmap, "COMPACT_MIN", 0)
    put(db, {f"p{k}": 3 for k in range(4)})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    held = mx.stack(cache_of(db))
    one = db.parent / "vectors" / "vectors-1.f32"
    mx.kill("p0")
    mx.compact()
    assert one.exists() and mx.leftovers() == [one]  # mapped: Windows refuses the delete
    assert held[3][0].shape == (DIM,)  # and the held rows still read
    del held
    gc.collect()
    vecmap.Matrix.open(db, DIM).close()
    assert not one.exists()


def test_rows_look_like_the_float32_stack(db):
    put(db, {"a": 2, "b": 3, "c": 1})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    mx.kill("b")
    cache = {k: v for k, v in cache_of(db).items() if k != "b"}  # b left out: rows not whole
    ids, page, start, m = mx.stack(cache)
    assert ids == ["a", "c"] and page.tolist() == [0, 0, 1] and start.tolist() == [0, 10, 0]
    ref = vecstore.stack(dict(cache_of(db)) | {}, DIM)[3]
    assert m.shape == (3, DIM) and len(m) == 3
    assert np.array_equal(m[2], np.asarray(cache["c"][3][0], np.float32))
    assert m[0].dtype == np.float32 and np.asarray(m).dtype == np.float32
    assert np.array_equal(m[[0, 2]], np.asarray(m)[[0, 2]]) and ref.shape[1] == DIM


def test_semantic_keeps_the_rows_mapped(tmp_path, monkeypatch):
    root = tmp_path / "v"
    (root / ".keepfold").mkdir(parents=True)
    note(root, "notes/car.md", "title: Car\n", "# Car\n\nA car is a motor car.")
    note(root, "notes/tree.md", "title: Tree\n", "# Tree\n\nA tree grows.")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    monkeypatch.setattr(semantic, "_MEM", {})
    ids, page, start, m = semantic.vectors(idx, FakeEmbed(), 4)
    assert isinstance(m, vecmap.Rows) and set(ids) == {"car", "tree"}
    assert list((root / ".keepfold" / "vectors").glob("vectors-*.f32"))
    note(root, "notes/car.md", "title: Car\n", "# Car\n\nA car is a motor car and a truck.")
    idx = Index(v, Catalog.load(v))
    ids2, _, _, m2 = semantic.vectors(idx, FakeEmbed(), 4)
    assert isinstance(m2, vecmap.Rows) and set(ids2) == {"car", "tree"}
    mx = vecmap.Matrix.open(root / ".keepfold" / "vectors.db", 4)
    assert mx.dead >= 1  # the old car rows
    note(root, "notes/cat.md", "title: Cat\n", "# Cat\n\nA cat.")
    dry = semantic.vectors(Index(v, Catalog.load(v)), FakeEmbed(), 4, save=False)
    assert not isinstance(dry[3], vecmap.Rows)  # a dry run keeps the float32 stack


def test_vecstore_delete_zeroes_the_mapped_rows(db):
    put(db, {"keep": 2, "gone": 3})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    secret = np.asarray(cache_of(db)["gone"][3], np.float32).tobytes()
    f = db.parent / "vectors" / "vectors-1.f32"
    assert secret in f.read_bytes()
    with closing(vecstore.connect(db)) as con:
        assert vecstore.delete(con, ["gone"]) == 1  # a forget's path; F2 compacts after it
    assert secret not in f.read_bytes() and mx.sync()
    assert mx.stack(cache_of(db)) is not None and mx.dead == 3


def test_blocks_of_any_size_give_one_answer(monkeypatch):
    rng = np.random.default_rng(7)
    arr = unit(rng, 400).astype(np.float32)
    q = unit(rng, 1)[0].astype(np.float32)
    ref = vecmap._sims(arr, q)  # 400 rows, one block
    monkeypatch.setattr(vecmap, "BLOCK", 8)  # 50 blocks
    got = vecmap._sims(arr, q)
    assert np.allclose(got, ref, atol=1e-6, rtol=0) and got.shape == (400,)
    two = vecmap._sims(arr, np.stack([q, -q], 1))  # several queries at once
    assert two.shape == (400, 2) and np.allclose(two[:, 0], got, atol=1e-6, rtol=0)
    assert np.allclose(two[:, 1], -got, atol=1e-6, rtol=0)


@settings(max_examples=60, deadline=None)
@given(
    rows=hnp.arrays(
        np.float16,
        st.tuples(st.integers(1, 40), st.integers(1, 12)),
        elements=st.floats(-1, 1, width=16),
    ),
    block=st.integers(1, 50),
    seed=st.integers(0, 2**32 - 1),
)
def test_f32_scores_equal_the_f16_scan(rows, block, seed):
    """The scan over the widened rows is the one the float16 file gave: `astype(f32) @ q`."""
    q = np.random.default_rng(seed).normal(size=rows.shape[1]).astype(np.float32)
    old = rows.astype(np.float32) @ q
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vecmap, "BLOCK", block)
        new = vecmap._sims(rows.astype(np.float32), q)
    assert np.allclose(new, old, atol=1e-5, rtol=1e-5)
    # the old scan's order is still descending in the new scores, up to a tie
    assert (np.diff(new[np.argsort(-old, kind="stable")]) <= vecmap.TIE * 10).all()


def test_the_file_holds_the_float16_values_widened(db):
    put(db, {"a": 3, "b": 2})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    f = db.parent / "vectors" / "vectors-1.f32"
    want = np.concatenate([np.asarray(cache_of(db)[i][3], np.float16) for i in ("a", "b")])
    assert f.stat().st_size == 5 * DIM * 4
    assert np.array_equal(np.fromfile(f, np.float32).reshape(-1, DIM), want.astype(np.float32))
    assert mx._st.arr.dtype == np.float32 and not mx._st.arr.flags.writeable


def test_an_old_float16_file_is_swept_and_the_store_built_again(db):
    rng = np.random.default_rng(11)
    put(db, {f"p{k}": 3 for k in range(6)}, rng)
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    q = unit(rng, 1)[0].astype(np.float32)
    want = mx.score(q, 6)
    mx.close()
    d = db.parent / "vectors"
    gc.collect()
    # the layout before R58 T1: mat said mgen 1, and its file was vectors-1.f16
    (d / "vectors-1.f32").replace(d / "vectors-1.f16")
    (d / "vectors-0.f16").write_bytes(b"\0" * 8)  # and an older generation
    assert [f.name for f in vecmap.Matrix(db, DIM).leftovers()] == [
        "vectors-0.f16",
        "vectors-1.f16",
    ]
    mx = vecmap.Matrix.open(db, DIM)  # the open sweeps them
    assert not list(d.glob("*.f16"))
    assert mx.sync()  # nothing to read: built whole from vectors.db, a new generation
    assert [f.name for f in d.iterdir()] == ["vectors-2.f32"] and mx.leftovers() == []
    assert mx.score(q, 6) == want  # the same ranks, scores and chunks


def test_a_compact_with_nothing_dead_still_sweeps_old_files(db):
    put(db, {"a": 2})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    stray = db.parent / "vectors" / "vectors-1.f16"
    stray.write_bytes(b"\0")
    assert mx.leftovers() == [stray]
    assert mx.compact() == 0 and not stray.exists() and mx.leftovers() == []


def test_a_stray_float32_file_is_listed(db):
    put(db, {"a": 2})
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    stray = db.parent / "vectors" / "vectors-77.f32"  # a crashed compaction's
    stray.write_bytes(b"\0" * 8)
    other = db.parent / "vectors" / "other-1.f32"  # another store's: not this one's
    other.write_bytes(b"\0")
    assert mx.leftovers() == [stray]


def test_blas_threads_are_capped_for_a_scan_and_put_back():
    api = vecmap._blas()
    if api is None:
        pytest.skip("numpy's OpenBLAS thread count is not reachable here")
    get, put_ = api
    was = get()
    try:
        put_(max(was, 6))  # above the cap whatever the box has
        before = get()
        with vecmap._capped(2):
            assert get() == 2
            with vecmap._capped(2):  # two scans at once: the count is restored by the last
                assert get() == 2
            assert get() == 2
        assert get() == before
        put_(1)  # already under the cap: left alone
        with vecmap._capped(4):
            assert get() == 1
        assert get() == 1
    finally:
        put_(was)


@pytest.mark.perf
def test_vector_part_p95_at_100k_rows(tmp_path):
    """R58 T1 gate: a scan of 100,000 mapped float32 rows (dim 384) takes 15 ms or less, p95."""
    rng = np.random.default_rng(3)
    f = tmp_path / "rows.f32"
    with open(f, "wb") as fh:
        for _ in range(10):
            fh.write(rng.normal(size=(10_000, 384)).astype(np.float32).tobytes())
    arr = np.memmap(f, np.float32, "r", shape=(100_000, 384)).view(np.ndarray)
    q = rng.normal(size=384).astype(np.float32)
    vecmap._sims(arr, q)  # warm: the pages in the OS cache
    ts = []
    for _ in range(60):
        t = time.perf_counter()
        vecmap._sims(arr, q)
        ts.append(time.perf_counter() - t)
    p95 = sorted(ts)[int(0.95 * len(ts)) - 1]
    assert p95 <= 0.015, f"p95 {p95 * 1e3:.1f} ms"
    del arr


def test_a_pass_with_nothing_missing_is_not_walked_again(tmp_path, monkeypatch):
    root = tmp_path / "v"
    (root / ".keepfold").mkdir(parents=True)
    note(root, "notes/car.md", "title: Car\n", "# Car\n\nA car is a motor car.")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    monkeypatch.setattr(semantic, "_MEM", {})
    monkeypatch.setattr(semantic, "_DONE", {})
    first = semantic.vectors(idx, FakeEmbed(), 4)
    out: dict = {}
    walks = []
    real = semantic._pages
    monkeypatch.setattr(semantic, "_pages", lambda i: walks.append(1) or real(i))
    assert semantic.vectors(idx, FakeEmbed(), 4, out=out) is first and not walks
    assert out == {"missing": False}
    note(root, "notes/car.md", "title: Car\n", "# Car\n\nA car and a truck.")
    idx = Index(v, Catalog.load(v))  # the page changed: a pass walks again and embeds it
    fake = FakeEmbed()
    again = semantic.vectors(idx, fake, 4)
    assert again is not first and walks and fake.texts


def test_a_save_writes_its_rows_in_id_order_so_the_file_does_not_follow_the_hash_seed(
    tmp_path, monkeypatch
):
    """`changed` is a set: its order changes with PYTHONHASHSEED, and the file's row order (and
    so the last float32 bit of a BLAS cosine, which depends on a row's place) followed it."""
    ids = [f"page-{k:03d}" for k in range(40)]
    cache = {
        i: ('["x.md", 1, 1]', True, np.zeros(1, np.int32), unit(np.random.default_rng(1), 1))
        for i in ids
    }
    seen = []
    monkeypatch.setattr(vecstore, "put", lambda con, items: seen.append(list(items)))
    semantic._save(None, cache, set(ids), [])
    assert seen == [ids]
