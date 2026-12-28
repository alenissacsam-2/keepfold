"""above LAZY_ABOVE pages a changed `index_cols.FOLDS` re-derives in batches from the scan
thread while the old tables serve; the new tables are swapped in by one short transaction. A change
to `FOLDS_BLOCKING` (a privacy fix) and a small store keep the one-transaction rebuild."""

import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from conftest import FIXTURES

from keepfold import index_cols, index_store
from keepfold.catalog import Catalog
from keepfold.index import BM25, SNIP
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NEW = "new-fold-code"
EDITS = ('"zzedit10"', "n00010"), ('"zzedit2000"', "n02000"), ('"zznew99999"', "n99999")
N = 2500


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """A synced 2,500-page vault, built once; each test works on a copy."""
    root = tmp_path_factory.mktemp("base") / "v"
    with pytest.MonkeyPatch.context() as mp:  # the `home` fixture's, for a module scope
        h = tmp_path_factory.mktemp("home")
        for var in ("HOME", "USERPROFILE"):
            mp.setenv(var, str(h))
        mp.setattr(Path, "home", classmethod(lambda cls: h))
        v = Vault(synth(root))
        st = IndexStore(v)
        st.sync(Catalog.load(v))
        st.release()
    return root


def copy_of(base: Path, tmp_path: Path) -> Path:
    shutil.copytree(base, tmp_path / "s")
    return tmp_path / "s"


@pytest.fixture
def mk(tmp_path):
    made: list[IndexStore] = []

    def make(root: Path):
        v = Vault(root)
        st = IndexStore(v)
        made.append(st)
        return v, st, Catalog.load(v)

    yield make
    for st in made:
        st.release()


def synth(root: Path, n: int = N) -> Path:
    """n page files of three words each from a small vocabulary, plus one unique word per page."""
    t = time.time_ns() - 3600 * 10**9
    d = root / "notes"
    d.mkdir(parents=True)
    for i in range(n):
        p = d / f"n{i:05d}.md"
        p.write_bytes(
            f"---\ntitle: Page {i} café\n---\nalpha{i % 7} beta{i % 11} uniq{i} 数据库\n".encode()
        )
        os.utime(p, ns=(t, t))
    return root


def meta(st: IndexStore, k: str):
    with st.lock:  # the scan thread shares the connection
        r = st.db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return r[0] if r else None


def tables(st: IndexStore) -> set[str]:
    return {r[0] for r in st.db.execute("SELECT name FROM sqlite_master")}


def dump(st: IndexStore) -> dict:
    """What the search tables hold, logically: every term's instances (rowid, column, offset) and
    every doc size, for fts, phon and phw, plus derived, nodes and edges."""
    db, out = st.db, {}
    for t in ("fts", "phon", "phw"):
        db.execute(f"DROP TABLE IF EXISTS temp.v_{t}")
        db.execute(f"CREATE VIRTUAL TABLE temp.v_{t} USING fts5vocab(main, {t}, instance)")
        out[t] = db.execute(
            f"SELECT term, doc, col, offset FROM temp.v_{t} ORDER BY term, doc, col, offset"
        ).fetchall()
        out[t + "_sz"] = db.execute(f"SELECT id, sz FROM {t}_docsize ORDER BY id").fetchall()
        db.execute(f"DROP TABLE temp.v_{t}")
    out["derived"] = db.execute("SELECT * FROM derived ORDER BY rowid").fetchall()
    out["nodes"] = db.execute("SELECT * FROM nodes ORDER BY id").fetchall()
    out["edges"] = db.execute("SELECT * FROM edges ORDER BY src, dst, type").fetchall()
    return out


def match(st: IndexStore, q: str):
    return st.db.execute(
        f"SELECT id, {SNIP} FROM fts WHERE fts MATCH ? ORDER BY {BM25}, id", (q,)
    ).fetchall()


def drain(st: IndexStore) -> None:
    while st._fold_step(threading.Event(), 60.0):
        pass


def batches(st: IndexStore, n: int) -> None:
    for _ in range(n):
        assert st._fold_batch()


@pytest.fixture
def stale(mk, tmp_path, monkeypatch):
    """open(root) -> (vault, store, catalog): a synced store whose stamp is then changed, opened
    again under the batched path (LAZY_ABOVE 10, batches of 100)."""
    monkeypatch.setattr(index_store, "BATCH", 100)

    def open_(root: Path, batched: bool = True):
        v, st, cat = mk(root)
        st.sync(cat)
        st.release()
        monkeypatch.setattr(index_cols, "FOLDS", NEW)
        monkeypatch.setattr(index_store, "LAZY_ABOVE", 10 if batched else 10**9)
        return v, st, cat

    return open_


def fixture_root(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURES / "vault_mini", tmp_path / "mini")
    return tmp_path / "mini"


@pytest.mark.parametrize("which", ["fixture", "synthetic"])
def test_the_batched_result_is_the_blocking_result(stale, base, tmp_path, which):
    root = fixture_root(tmp_path) if which == "fixture" else copy_of(base, tmp_path)
    v, st, cat = stale(root)
    st.db  # noqa: B018  (the open sees the new stamp)
    assert meta(st, "folds") != NEW and meta(st, "folds_next") == NEW
    assert {"fts_new", "phon_new", "phw_new", "derived_new"} <= tables(st)
    drain(st)
    assert meta(st, "folds") == NEW and meta(st, "folds_next") is None
    assert not {t for t in tables(st) if t.endswith("_new") or t.startswith("fts_new")}
    assert st.integrity()
    got = dump(st)
    assert got["fts"] and got["phon"]
    st.rebuild("folds")  # today's one-transaction path, over the same pages
    assert dump(st) == got


def test_a_kill_after_three_batches_resumes_and_gives_the_same_result(
    base, stale, tmp_path, monkeypatch
):
    v, st, cat = stale(copy_of(base, tmp_path))
    st.db  # noqa: B018
    batches(st, 3)
    assert meta(st, "folds_last_rowid") == "300"
    st.release()  # the process ends here
    calls = []
    real = index_cols.derive
    monkeypatch.setattr(index_cols, "derive", lambda *a: calls.append(1) or real(*a))
    st2 = IndexStore(v)
    st2.db  # noqa: B018
    assert meta(st2, "folds_last_rowid") == "300"  # resumed, not begun again
    drain(st2)
    assert len(calls) == N - 300 and meta(st2, "folds") == NEW
    got = dump(st2)
    st2.rebuild("folds")
    assert dump(st2) == got
    st2.release()


def test_a_page_written_mid_rebuild_is_in_the_result(base, stale, tmp_path):
    root = copy_of(base, tmp_path)
    v, st, cat = stale(root)
    st.db  # noqa: B018
    batches(st, 3)  # rowids 1..300 are done
    for name, body in (("n00010", "zzedit10 rewritten"), ("n02000", "zzedit2000 rewritten")):
        (root / "notes" / f"{name}.md").write_bytes(
            f"---\ntitle: Edited {name}\n---\n{body}\n".encode()
        )
    (root / "notes" / "n99999.md").write_bytes(b"---\ntitle: Brand new\n---\nzznew99999 fresh\n")
    st.sync(cat)
    for q, who in EDITS:
        assert [r[0] for r in match(st, q)] == [who]  # the old tables serve the write at once
    drain(st)
    for q, who in EDITS:
        assert [r[0] for r in match(st, q)] == [who]
    assert not match(st, '"uniq10"')  # the old text of the rewritten page is gone
    assert st.integrity()
    got = dump(st)
    st.rebuild("folds")
    assert dump(st) == got


def test_find_answers_during_the_rebuild(base, stale, tmp_path):
    v, st, cat = stale(copy_of(base, tmp_path))
    st.db  # noqa: B018
    before = {q: match(st, q) for q in ('"uniq7"', '"alpha3"*', '"cafe"*', '"数据"*')}
    assert all(before.values())
    batches(st, 5)
    assert meta(st, "folds") != NEW  # still the old tables
    assert {q: match(st, q) for q in before} == before and st.integrity()
    from keepfold.index import Index

    idx = Index(v, cat, save=False)
    assert "n00007" in [h["id"] for h in idx.find("uniq7")]
    idx.close()


def test_a_forget_mid_rebuild_leaves_the_page_in_neither_set(base, stale, tmp_path):
    root = copy_of(base, tmp_path)
    v, st, cat = stale(root)
    st.db  # noqa: B018
    batches(st, 3)
    for name in ("n00010", "n02000"):  # one done by the rebuild, one not yet
        rel = f"notes/{name}.md"
        (root / rel).unlink()
        rowid = st.db.execute("SELECT rowid FROM pages WHERE rel = ?", (rel,)).fetchone()[0]
        assert st._drop_page(rel) == name
        for t in ("fts", "phon", "fts_new", "phon_new", "phw_new"):
            assert not st.db.execute(
                f"SELECT 1 FROM {t}_docsize WHERE id = ?", (rowid,)
            ).fetchone(), t
        assert not st.db.execute("SELECT 1 FROM derived_new WHERE rowid = ?", (rowid,)).fetchone()
    st.scrub()
    assert not match(st, '"uniq10"') and not match(st, '"uniq2000"')
    drain(st)
    for term in ("uniq10", "uniq2000"):
        for t in ("fts", "phon", "phw"):
            st.db.execute(f"CREATE VIRTUAL TABLE temp.v USING fts5vocab(main, {t}, row)")
            assert not st.db.execute("SELECT 1 FROM temp.v WHERE term = ?", (term,)).fetchone()
            st.db.execute("DROP TABLE temp.v")
    assert st.integrity()
    got = dump(st)
    st.rebuild("folds")
    assert dump(st) == got


def test_a_change_to_folds_blocking_still_blocks(base, stale, tmp_path, monkeypatch):
    v, st, cat = stale(copy_of(base, tmp_path))
    monkeypatch.setattr(index_cols, "FOLDS_BLOCKING", "2")
    st.db  # noqa: B018
    assert meta(st, "folds") == NEW and meta(st, "folds_blocking") == "2"  # nothing old served
    assert meta(st, "folds_next") is None and "fts_new" not in tables(st)
    assert st.integrity() and match(st, '"uniq7"')


def test_a_small_store_keeps_the_one_transaction_rebuild(stale, tmp_path):
    v, st, cat = stale(synth(tmp_path / "s", 30), batched=False)
    st.db  # noqa: B018
    assert meta(st, "folds") == NEW and "fts_new" not in tables(st)


def test_release_during_a_rebuild_stops_the_thread_and_the_next_open_resumes(
    base, stale, tmp_path, monkeypatch
):
    v, st, cat = stale(copy_of(base, tmp_path))
    real = IndexStore._fold_batch

    def slow(self):
        r = real(self)
        time.sleep(0.02)
        return r

    monkeypatch.setattr(IndexStore, "_fold_batch", slow)
    st.catalog = cat
    st.db  # noqa: B018
    st.start_scanner(0.0)
    end = time.monotonic() + 20
    while time.monotonic() < end and int(meta(st, "folds_last_rowid") or 0) < 200:
        time.sleep(0.01)
    st.release()
    end = time.monotonic() + 10
    while st.scanning() and time.monotonic() < end:
        time.sleep(0.01)
    assert not st.scanning()
    st.db  # noqa: B018
    last = int(meta(st, "folds_last_rowid"))
    assert 200 <= last < N and meta(st, "folds") != NEW  # resumed from the stamped rowid
    monkeypatch.setattr(IndexStore, "_fold_batch", real)
    st.start_scanner(0.0)
    end = time.monotonic() + 30
    while time.monotonic() < end and meta(st, "folds") != NEW:
        time.sleep(0.02)
    assert meta(st, "folds") == NEW
    st.stop_scanner(join=True)
    got = dump(st)
    st.rebuild("folds")
    assert dump(st) == got


def test_a_new_set_that_does_not_match_the_pages_is_not_swapped_in(stale, tmp_path):
    v, st, cat = stale(synth(tmp_path / "s", 250))
    st.db  # noqa: B018
    batches(st, 3)
    st.db.execute("DELETE FROM phon_new WHERE rowid = 5")  # another version's write missed a row
    assert not st._fold_batch()  # the last batch finds no more pages and checks before it swaps
    assert meta(st, "folds") == NEW and meta(st, "folds_next") is None
    assert st.integrity() and "fts_new" not in tables(st)


def test_a_forgotten_page_leaves_no_text_in_the_file_after_the_swap(base, stale, tmp_path):
    """The swap drops the old tables with secure_delete off (the WAL would hold them all); a page
    forgotten meanwhile must be gone from them already, and the setting is back on after."""
    root = copy_of(base, tmp_path)
    secrets = {"n00000": b"zqxjvkfirstsecret", "n02499": b"zqxjvklastsecret"}
    for name, word in secrets.items():
        (root / "notes" / f"{name}.md").write_bytes(b"---\ntitle: S\n---\n" + word + b" x\n")
    v, st, cat = stale(root)
    st.db  # noqa: B018
    batches(st, 3)
    rowids = {
        n: st.db.execute("SELECT rowid FROM pages WHERE id = ?", (n,)).fetchone()[0]
        for n in secrets
    }
    assert rowids["n00000"] <= 300 < rowids["n02499"]  # one folded already, one not yet
    for name, word in secrets.items():
        assert (
            word.decode()
            in st.db.execute("SELECT body FROM pages WHERE id = ?", (name,)).fetchone()[0]
        )  # it was indexed
        (root / "notes" / f"{name}.md").unlink()
        st._drop_page(f"notes/{name}.md")
    drain(st)
    assert st.db.execute("PRAGMA secure_delete").fetchone()[0] == 1
    st.scrub()
    st.release()
    for f in st.path.parent.glob("index.db*"):
        assert not any(w in f.read_bytes() for w in secrets.values()), f.name


def test_a_changed_table_shape_is_rebuilt_blocking_and_find_answers(
    base, stale, tmp_path, monkeypatch
):
    """The old tables serve only while their columns are the ones the queries select: a changed
    column of `derived` (here a rename) takes today's blocking rebuild, which makes the table
    again. A tokenizer change alone stays batched (the other tests)."""
    v, st, cat = stale(copy_of(base, tmp_path))
    real = index_store._derived_sql
    monkeypatch.setattr(
        index_store,
        "_derived_sql",
        lambda s="": real(s).replace("hbody TEXT)", "hbody2 TEXT)").replace("d.hbody", "d.hbody2"),
    )
    st.db  # noqa: B018
    assert meta(st, "folds") == NEW and meta(st, "folds_next") is None
    assert "fts_new" not in tables(st)
    assert "hbody2" in [r[1] for r in st.db.execute("PRAGMA table_info(derived)")]
    assert match(st, '"uniq7"') and st.integrity()
    st.release()
    st.db  # noqa: B018
    assert meta(st, "folds_next") is None and match(st, '"uniq7"')  # the next open: nothing to do


@pytest.mark.parametrize("half_built", [False, True])
def test_a_store_stamped_by_an_equivalent_older_code_is_adopted_without_a_rebuild(
    base, stale, tmp_path, monkeypatch, half_built
):
    """A formatter moved the hash of `index_cols`, not the rows (FOLDS_SAME lists the old hash):
    the older version's store is current, so no batch runs and a find never waits for one. A
    walk this code began before it knew the stamp (`half_built`) is dropped, not resumed."""
    old = index_cols.FOLDS
    v, st, cat = stale(copy_of(base, tmp_path))
    if half_built:
        st.db  # noqa: B018  (the open sees the new stamp, which is not in FOLDS_SAME yet)
        batches(st, 3)
        assert meta(st, "folds_next") == NEW
        st.release()
    monkeypatch.setattr(index_store, "FOLDS_SAME", frozenset({old}))
    calls = []
    real = index_cols.derive
    monkeypatch.setattr(index_cols, "derive", lambda *a: calls.append(1) or real(*a))
    st2 = IndexStore(v)
    st2.db  # noqa: B018
    assert meta(st2, "folds") == NEW
    assert meta(st2, "folds_next") is None and not st2._fold_on
    assert not {t for t in tables(st2) if t.endswith("_new")} and calls == []
    assert st2.integrity() and match(st2, '"uniq7"')
    st2.release()


def test_a_fold_stamp_without_a_next_code_starts_over_not_asserts(tmp_path, mk):
    """SECREV7 L7: `folds_last_rowid` without `folds_next` (a damaged index.db) made the swap
    raise AssertionError."""
    v, st, _ = mk(synth(tmp_path / "v", 5))
    st._fold_begin(NEW)
    with st.lock, st._tx():
        st.db.execute("DELETE FROM meta WHERE k = 'folds_next'")
        st._fold_swap()
    assert meta(st, "folds_last_rowid") is None
