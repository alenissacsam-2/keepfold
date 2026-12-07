"""R71 C: the vector store's rows as a mapped float16 file (keepfold.vecmap)."""

import gc
import subprocess
import sys
import textwrap
from contextlib import closing

import numpy as np
import pytest
from conftest import FakeEmbed, note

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
        vecstore.put(con, {i: (f'["{i}.md", 1, 1]', True, np.arange(n, dtype=np.int32) * 10,
                               unit(rng, n)) for i, n in pages.items()})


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
    assert a.keys() == b.keys() and all(abs(a[i][0] - b[i][0]) < 1e-6 and a[i][1] == b[i][1]
                                        for i in a)
    assert np.array_equal(np.asarray(got[3]), old[3])  # float16 stored, float32 held
    want = sorted(b, key=lambda i: (-b[i][0], i))[:10]
    assert [i for i, _, _ in mx.score(q, 10)] == want
    assert [i for i, _, _ in mx.score(q, 10, alive=lambda i: i != want[0])] == [
        *want[1:], sorted(set(b) - set(want), key=lambda i: (-b[i][0], i))[0]]
    assert mx.ids_for(0) == ("p00", 0) and mx.ids_for(2) == ("p01", 1)
    for k in cache:  # each entry is a view of the mapping now
        assert cache[k][3].dtype == np.float16 and not cache[k][3].flags.owndata


def test_equal_scores_rank_by_page_id(db):
    with closing(vecstore.connect(db)) as con:
        v = unit(np.random.default_rng(2), 1)
        vecstore.put(con, {i: ('["a", 1, 1]', True, np.zeros(1, np.int32), v)
                           for i in ("b", "c", "a")})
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
    assert [f.name for f in (db.parent / "vectors").iterdir()] == ["vectors-2.f16"]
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
        vecstore.put(con, {"a": ('["a", 1, 1]', True, np.zeros(3, np.int32),
                                 np.ones((3, 5), np.float16))})
    mx = vecmap.Matrix.open(db, 5)
    mx.sync()
    assert (mx.rows, mx.dim) == (3, 5)
    assert [f.name for f in (db.parent / "vectors").iterdir()] == ["vectors-2.f16"]


def test_zero_overwrites_every_version_of_a_page(db):
    rng = np.random.default_rng(5)
    put(db, {"keep": 2, "gone": 3}, rng)
    mx = vecmap.Matrix.open(db, DIM)
    mx.sync()
    secret = bytes(np.asarray(cache_of(db)["gone"][3], np.float16).tobytes())
    put(db, {"gone": 4}, rng)  # a newer version: the old one is dead, not overwritten
    mx.sync()
    f = db.parent / "vectors" / "vectors-1.f16"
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
    p = subprocess.Popen([sys.executable, "-c", CHILD, str(db)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, creationflags=_proc.NO_WINDOW)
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
    one = db.parent / "vectors" / "vectors-1.f16"
    assert one.exists()
    mx.kill("p0")
    assert mx.compact() == 3
    two = db.parent / "vectors" / "vectors-2.f16"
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
    one = db.parent / "vectors" / "vectors-1.f16"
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
    assert list((root / ".keepfold" / "vectors").glob("vectors-*.f16"))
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
    secret = np.asarray(cache_of(db)["gone"][3], np.float16).tobytes()
    f = db.parent / "vectors" / "vectors-1.f16"
    assert secret in f.read_bytes()
    with closing(vecstore.connect(db)) as con:
        assert vecstore.delete(con, ["gone"]) == 1  # a forget's path; F2 compacts after it
    assert secret not in f.read_bytes() and mx.sync()
    assert mx.stack(cache_of(db)) is not None and mx.dead == 3


def test_a_big_scan_on_threads_equals_the_inline_one(monkeypatch):
    rng = np.random.default_rng(7)
    arr = unit(rng, 400)
    q = unit(rng, 1)[0].astype(np.float32)
    ref = vecmap._sims(arr, q)  # 400 rows, 1,024-row blocks: inline
    monkeypatch.setattr(vecmap, "BLOCK", 8)  # 50 blocks, more than the pool has threads
    got = vecmap._sims(arr, q)
    assert vecmap._BUFS and vecmap._BUFS[0].shape == (8, DIM)
    assert np.allclose(got, ref, atol=1e-6, rtol=0) and got.shape == (400,)
    two = vecmap._sims(arr, np.stack([q, -q], 1))  # several queries at once
    assert two.shape == (400, 2) and np.allclose(two[:, 0], got, atol=1e-6, rtol=0)
    assert np.allclose(two[:, 1], -got, atol=1e-6, rtol=0)
    monkeypatch.setattr(vecmap, "WORKERS", 1)  # no threads: the same answer
    assert np.allclose(vecmap._sims(arr, q), ref, atol=1e-6, rtol=0)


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
