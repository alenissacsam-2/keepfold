"""The persistent index store (`.keepfold/index.db`), part 1: it answers what the in-memory Index
answers, hides private pages, writes incrementally, survives random operations and two
writers, and imports the snapshot without parsing."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import multiprocessing
import os
import random
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

import pytest
from _index_store_helpers import (
    ROOT,
    VOCAB,
    complete,
    match,
    mk,  # noqa: F401  (fixtures, taken as arguments)
    page,
    rowcount,
)
from conftest import FIXTURES, write_snapshot

from keepfold import index_cols, index_store
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.index import PHON_BM25, PHW_BM25, SNAPSHOT, SNIP, Index, fts_query
from keepfold.index_store import IndexStore
from keepfold.vault import Note, Vault

GOLDEN = ROOT / "docs" / "benchmarks" / "ranks"


def same_rows(a, b):
    assert [r[:4] for r in a] == [r[:4] for r in b]
    assert [r[4] for r in a] == pytest.approx([r[4] for r in b], rel=1e-9)


def queries(idx: Index) -> list[str]:
    """MATCH strings: each page's title (any word, and all words) and its first body words."""
    out = []
    for n in list(idx._notes.values()):
        for text in (n["title"], " ".join(n["body"].split()[:3])):
            for any_word in (True, False):
                if q := fts_query(text, any_word):
                    out.append(q)
    return sorted(set(out))


def bench_vault(tmp_path) -> Path:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "bench_search", ROOT / "scripts" / "bench_search.py"
    )
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    idx = b.make_vault(tmp_path / "bench", b.load("docs.jsonl"))
    root = idx.vault.root
    idx._store.release()  # the vault is wanted as pages only: no index.db, no registered store
    for p in (root / ".keepfold").glob("index.db*"):
        p.unlink()
    index_store._REGISTRY.pop(index_store._identity(root), None)
    return root


def aged(root: Path) -> None:
    t = time.time_ns() - 3600 * 10**9
    for p in root.rglob("*.md"):
        os.utime(p, ns=(t, t))


# ---- the spike: external content over a LEFT JOIN view -----------------------------------


def test_fts5_over_a_view_with_secure_delete_and_contentless_delete():
    db = sqlite3.connect(":memory:", isolation_level=None)
    for s in (x for x in (index_store.TABLES + index_store.FTS_TABLES).split(";\n") if x.strip()):
        db.execute(s)
    db.execute(
        "INSERT INTO pages(rowid, id, rel, kind, mtime_ns, size, confirmed, state, title,"
        " aliases, headings, summary, body, flags, gen) VALUES (1, 'a', 'notes/a.md',"
        " 'note', 1, 1, 1, 0, 'Hello', '', '', '', 'the quick brown fox jumps', 0, 1)"
    )
    cols = ", ".join(index_store._VIEW_COLS)
    db.execute(f"INSERT INTO fts({cols}) SELECT {cols} FROM fts_v WHERE rowid = 1")
    db.execute("INSERT INTO phon(rowid, id, names, body, latin) VALUES (1, 'a', 'x', 'y', 'z')")
    got = db.execute(f"SELECT id, {SNIP} FROM fts WHERE fts MATCH 'fox'").fetchall()
    assert got == [("a", "the quick brown \x01fox\x02 jumps")]  # snippet() reads the view
    db.execute("INSERT INTO fts(fts, rank) VALUES('integrity-check', 1)")
    old = db.execute(f"SELECT {cols} FROM fts_v WHERE rowid = 1").fetchone()
    db.execute(f"INSERT INTO fts(fts, {cols}) VALUES ('delete', {', '.join('?' * 10)})", old)
    db.execute("DELETE FROM pages WHERE rowid = 1")
    db.execute("DELETE FROM phon WHERE rowid = 1")  # contentless_delete
    db.execute("INSERT INTO fts(fts, rank) VALUES('integrity-check', 1)")
    assert db.execute("SELECT count(*) FROM fts WHERE fts MATCH 'fox'").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM phon WHERE phon MATCH 'x'").fetchone() == (0,)


# ---- bm25 identity -----------------------------------------------------------------------


def _zip_vault(tmp_path, name: str) -> Path:
    out = tmp_path / name
    with zipfile.ZipFile(FIXTURES / "vaults" / f"{name}.zip") as z:
        z.extractall(out)
    return out


SOURCES = ["mini", "v0.6.1", "v0.7.0", "bench", "sample"]


@pytest.mark.parametrize("src", SOURCES)
def test_bm25_identical_to_memory_index(src, tmp_path, mk):
    if src == "mini":
        root = tmp_path / "mini"
        shutil.copytree(FIXTURES / "vault_mini", root)
    elif src == "bench":
        root = bench_vault(tmp_path)
    elif src == "sample":
        root = tmp_path / "sample"
        shutil.copytree(ROOT / "src" / "keepfold" / "sample_vault", root)
    else:
        root = _zip_vault(tmp_path, src)
        if (inner := next(root.glob("*/concepts"), None)) is not None:
            root = inner.parent
    aged(root)
    v = Vault(root)
    idx = Index(v, Catalog.load(v), save=False)
    _, st, cat = mk(root)
    st.sync(cat)
    assert st.integrity() and st.mode == "disk"
    # the same pages with the same text
    assert {i: (n["kind"], n["title"], n["fields"], n["body"]) for i, n in st.rows().items()} == {
        i: (n["kind"], n["title"], n["fields"], n["body"]) for i, n in idx._notes.items()
    }
    assert set(st.markers()) == idx._private
    assert st.playbook_scopes() == idx.playbook_scopes
    # the same graph
    assert set(st.db.execute("SELECT id, kind, title FROM nodes")) == set(
        idx.db.execute("SELECT id, kind, title FROM nodes")
    )
    assert set(st.db.execute("SELECT src, dst, type FROM edges")) == set(
        idx.db.execute("SELECT src, dst, type FROM edges")
    )
    qs = queries(idx)
    assert qs
    for q in qs:
        same_rows(match(idx.db, q), match(st.db, q))
        same_rows(match(idx.db, q, "concept"), match(st.db, q, "concept"))
        t = f"{{title aliases}} : ({q})"
        same_rows(match(idx.db, t, limit=3), match(st.db, t, limit=3))
        if "hnames" in q:  # Han terms search fts's own columns
            continue
        pq = f"{{names body}} : ({q})"
        a = sorted(idx.phon_match(pq), key=lambda r: (r[1], r[0]))  # phon holds no ids: a view
        b = st.db.execute(
            f"SELECT p.id, {PHON_BM25} FROM phon JOIN pages p ON p.rowid = "
            f"phon.rowid WHERE phon MATCH ? ORDER BY {PHON_BM25}, p.id",
            (pq,),
        ).fetchall()
        assert [r[0] for r in a] == [r[0] for r in b]
        assert [r[1] for r in a] == pytest.approx([r[1] for r in b], rel=1e-9)
        w = idx.phw(q)
        wb = st.db.execute(
            f"SELECT p.id, {PHW_BM25} FROM phw JOIN pages p ON p.rowid = "
            "phw.rowid WHERE phw MATCH ?",
            (q,),
        ).fetchall()
        assert sorted(w) == sorted(wb) or [r[0] for r in sorted(w)] == [r[0] for r in sorted(wb)]


def test_the_golden_rank_questions_rank_the_same(tmp_path, mk):
    """Brief A's goldens: every bm25-mode question, through today's recall SQL, ranks the same
    ids in the store as in the in-memory Index it was built from (all 1018 pages of the bench)."""
    root = bench_vault(tmp_path)
    aged(root)
    v = Vault(root)
    idx = Index(v, Catalog.load(v), save=False)
    _, st, cat = mk(root)
    st.sync(cat)
    qs = [
        json.loads(x)["question"]
        for x in (GOLDEN / "bm25.jsonl").read_text("utf-8").splitlines()
        if x.strip()
    ]
    text = {
        q["id"]: q["q"]
        for f in ("questions", "heldout", "negatives-5dec")
        for line in (FIXTURES / "bench" / f"{f}.jsonl").read_text("utf-8").splitlines()
        if line.strip() and (q := json.loads(line))
    }
    assert len(qs) >= 100
    for qid in qs:
        for any_word in (False, True):
            if q := fts_query(text[qid], any_word):
                same_rows(match(idx.db, q), match(st.db, q))


# ---- hidden pages ------------------------------------------------------------------------


def test_private_parents_hide_their_children_like_the_index(tmp_path, mk):
    root = tmp_path / "m"
    shutil.copytree(FIXTURES / "vault_mini", root)
    aged(root)
    _, st, cat = mk(root)
    st.sync(cat)
    assert "two-pointers" in st.rows() and st.markers().get("secret-diary") == 1
    area = root / "areas" / "dsa.arrays.md"
    text = area.read_text("utf-8")
    area.write_bytes(text.replace("---\n", "---\nprivate: true\n", 1).encode())
    aged(root)
    v = Vault(root)
    cat = Catalog.load(v)
    changed = st.sync(cat)
    idx = Index(v, cat, save=False)
    assert {"two-pointers", "arrays-basics", "dsa.arrays"} <= changed
    assert set(st.rows()) == set(idx._notes) and set(st.markers()) == idx._private
    assert st.markers()["two-pointers"] == 2 and st.markers()["dsa.arrays"] == 1
    assert st.integrity()
    for q in queries(idx):
        same_rows(match(idx.db, q), match(st.db, q))
    area.write_bytes(text.encode())  # lifted: the children come back, read from their files
    aged(root)
    cat = Catalog.load(Vault(root))
    st.sync(cat)
    assert "two-pointers" in st.rows() and "dsa.arrays" in st.rows()
    assert st.markers() == {"secret-diary": 1}
    assert st.integrity()


def test_markers_hold_no_text(tmp_path, mk):
    """A private page and a page hidden by a private parent leave no text in index.db or its WAL."""
    root = tmp_path / "m"
    shutil.copytree(FIXTURES / "vault_mini", root)
    page(root, "notes/own.md", "zebrafinchsecret lives here", private=True, title="Quokkatitle")
    page(
        root,
        "concepts/two-pointers.md",
        "hiddenchildsecret body",
        title="Narwhaltitle",
        summary="gnuSummarySecret",
    )
    area = root / "areas" / "dsa.arrays.md"
    area.write_bytes(area.read_bytes().replace(b"---\n", b"---\nprivate: true\n", 1))
    aged(root)
    _, st, cat = mk(root)
    st.sync(cat)
    assert st.markers()["own"] == 1 and st.markers()["two-pointers"] == 2
    with st.lock:
        st.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
    blobs = b"".join(p.read_bytes() for p in (root / ".keepfold").glob("index.db*")).lower()
    assert blobs
    for needle in (
        "zebrafinchsecret",
        "Quokkatitle",
        "hiddenchildsecret",
        "Narwhaltitle",
        "gnuSummarySecret",
    ):  # lowered: FTS5 keeps its tokens in lower case
        assert needle.lower().encode() not in blobs, needle
    # a page that turns private afterwards: its old text goes from the file, not only the index
    page(root, "notes/later.md", "pangolinsecret words")
    st.sync(cat)
    assert "later" in st.rows()
    page(root, "notes/later.md", "pangolinsecret words", private=True)
    st.sync(cat)
    assert "later" not in st.rows() and st.markers()["later"] == 1
    with st.lock:
        st.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
    blobs = b"".join(p.read_bytes() for p in (root / ".keepfold").glob("index.db*"))
    assert b"pangolinsecret" not in blobs


# ---- incremental writes ------------------------------------------------------------------


def test_sync_follows_adds_edits_and_deletes(tmp_path, mk):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "apples oranges", title="A")
    page(v.root, "notes/b.md", "bananas [[a]]", title="B")
    assert st.sync(cat) == {"a", "b"}
    assert st.sync(cat) == set()  # nothing changed: nothing read
    assert [r[0] for r in match(st.db, '"apples"*')] == ["a"]
    assert set(st.db.execute("SELECT src, dst, type FROM edges")) == {("b", "a", "mentions")}
    p = page(v.root, "notes/a.md", "pears only", title="A2")
    assert st.sync(cat) == {"a"} and match(st.db, '"apples"*') == []
    assert st.rows()["a"]["title"] == "A2" and st.rows()["a"]["body"].startswith("pears")
    p.unlink()
    assert st.sync(cat) == {"a"} and "a" not in st.rows() and st.integrity()
    assert rowcount(st, "SELECT count(*) FROM gone") == 1
    # explicit paths: only those files, read afresh
    page(v.root, "notes/c.md", "cherries", title="C")
    page(v.root, "notes/d.md", "dates", title="D")
    assert st.sync(cat, [v.root / "notes" / "c.md"]) == {"c"} and "d" not in st.rows()
    # the on_track callback
    st.mark_dirty(v.root / "notes" / "d.md")
    assert st.sync(cat, []) == {"d"}


def test_a_page_that_stops_parsing_leaves_the_index(tmp_path, mk, caplog):
    v, st, cat = mk()
    p = page(v.root, "notes/a.md", "fine", title="A")
    st.sync(cat)
    p.write_bytes(b"---\nkey: [unclosed\n---\ntext secretwords\n")
    assert st.sync(cat) == {"a"} and "a" not in st.rows()
    assert "secretwords" not in caplog.text
    assert st.sync(cat) == set()  # not tried again until its stat changes


def test_poll_takes_in_another_connections_commits(mk):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "one", title="A")
    st.sync(cat)
    st.rows()
    other = IndexStore(v)  # another connection to the same file: as another process
    try:
        page(v.root, "notes/b.md", "two", title="B")
        page(v.root, "notes/a.md", "uno", title="A")
        other.sync(Catalog.load(v))
        assert st.poll() == {"a", "b"}
        assert st.rows()["b"]["body"].startswith("two") and st.rows()["a"]["body"].startswith("uno")
        (v.root / "notes" / "b.md").unlink()
        other.sync(Catalog.load(v))
        assert st.poll() == {"b"} and "b" not in st.rows()
        assert st.poll() == set()
    finally:
        other.release()


# ---- racy stat ---------------------------------------------------------------------------


def test_racy_stat_rehash(mk):
    v, st, cat = mk()
    p = page(v.root, "notes/a.md", "alpha word", old=False, title="A")
    st.sync(cat)
    assert rowcount(st, "SELECT confirmed FROM pages WHERE id = 'a'") == 0
    assert rowcount(st, "SELECT length(hash) FROM pages WHERE id = 'a'") == 16
    mt = p.stat().st_mtime_ns  # an editor saves inside the stat granularity: same size and mtime
    p.write_bytes(p.read_bytes().replace(b"alpha", b"omega"))
    os.utime(p, ns=(mt, mt))
    assert p.stat().st_mtime_ns == mt
    assert st.sync(cat) == {"a"}
    assert match(st.db, '"alpha"*') == [] and [r[0] for r in match(st.db, '"omega"*')] == ["a"]
    assert st.rows()["a"]["body"].startswith("omega word")


def test_racy_row_with_the_same_hash_is_confirmed_later(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "alpha", old=False, title="A")
    st.sync(cat)
    calls = []
    real = index_cols.derive
    monkeypatch.setattr(index_cols, "derive", lambda *a: calls.append(1) or real(*a))
    assert st.sync(cat) == set()  # still inside the window: stays unconfirmed
    assert rowcount(st, "SELECT confirmed FROM pages") == 0
    monkeypatch.setattr(index_store, "_now_ns", lambda: time.time_ns() + 10 * 10**9)
    assert st.sync(cat) == set()
    assert rowcount(st, "SELECT confirmed FROM pages") == 1
    assert rowcount(st, "SELECT hash IS NULL FROM pages") == 1 and calls == []  # never re-parsed


def _note(i: int, seed: int) -> Note:
    r = random.Random(seed)
    words = lambda n: " ".join(r.choice(VOCAB) for _ in range(n))  # noqa: E731
    f = {
        "title": words(2) if r.random() < 0.8 else None,
        "aliases": [words(1), words(2)],
        "summary": words(3) if r.random() < 0.5 else None,
        "tags": ["x"],
    }
    if r.random() < 0.3:
        f["related"] = [f"[[p{r.randrange(40)}]]"]
    f = {k: v for k, v in f.items() if v}
    return Note(
        Path(f"notes/p{i}.md"),
        "note",
        f"p{i}",
        f,
        f"# {words(2)}\n\n{words(r.randrange(3, 40))} [[p{r.randrange(40)}]]\n",
    )


def _ops(store: IndexStore, ops) -> dict[int, tuple[int, int]]:
    """Apply (put|drop, page number, state, seed) operations; returns the model: page number
    -> (state, seed) of the live pages."""
    live: dict[int, tuple[int, int]] = {}
    for op, i, state, seed in ops:
        if op == "drop":
            store._drop_page(f"notes/p{i}.md")
            live.pop(i, None)
        else:
            store._put_page(f"notes/p{i}.md", "note", seed, seed % 97, _note(i, seed), state=state)
            live[i] = (state, seed)
    return live


def _gen_ops(n: int, seed: int):
    r = random.Random(seed)
    return [
        (
            r.choice(("put", "put", "put", "drop")),
            r.randrange(40),
            r.choice((0, 0, 0, 1, 2)),
            r.randrange(10**6),
        )
        for _ in range(n)
    ]


def _same_search(a: IndexStore, b: IndexStore):
    for w in VOCAB:
        q = fts_query(w, any_word=True)
        same_rows(match(a.db, q), match(b.db, q))
        if "hnames" in q:  # Han terms search fts's own columns
            continue
        pq = f"{{names body latin}} : ({q})"
        ra = a.db.execute(
            "SELECT p.id FROM phon JOIN pages p ON p.rowid = phon.rowid WHERE "
            "phon MATCH ? ORDER BY p.id",
            (pq,),
        ).fetchall()
        rb = b.db.execute(
            "SELECT p.id FROM phon JOIN pages p ON p.rowid = phon.rowid WHERE "
            "phon MATCH ? ORDER BY p.id",
            (pq,),
        ).fetchall()
        assert ra == rb


def test_integrity_notices_drift(mk):
    _, st, _ = mk()
    _ops(st, _gen_ops(60, 3))
    assert st.integrity()
    with st.lock:  # the FTS index and the rows it indexes disagree
        st.db.execute("UPDATE pages SET body = 'changed behind its back' WHERE state = 0")
    assert not st.integrity()


@pytest.mark.slow
def test_integrity_after_10000_random_operations(mk):
    _, st, _ = mk()
    live = _ops(st, _gen_ops(10_000, 1))
    assert st.integrity()
    _, fresh, _ = mk()  # the same live pages put once: the search tables must agree
    _ops(fresh, [("put", i, state, seed) for i, (state, seed) in sorted(live.items())])
    assert {r[0] for r in st.db.execute("SELECT id FROM pages")} == {
        r[0] for r in fresh.db.execute("SELECT id FROM pages")
    }
    _same_search(st, fresh)
    st.rebuild("folds")  # rebuilt from the stored raw text: still the same
    assert st.integrity()
    _same_search(st, fresh)


def test_external_content_integrity_property():
    hypothesis = pytest.importorskip("hypothesis")
    st_ = pytest.importorskip("hypothesis.strategies")

    op = st_.tuples(
        st_.sampled_from(("put", "put", "put", "drop")),
        st_.integers(0, 12),
        st_.sampled_from((0, 0, 1, 2)),
        st_.integers(0, 10**4),
    )

    @hypothesis.settings(max_examples=40, deadline=None, derandomize=True)
    @hypothesis.given(st_.lists(op, max_size=60))
    def run(ops):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            v = Vault(Path(d))
            st = IndexStore(v)
            try:
                live = _ops(st, ops)
                assert st.integrity()
                n = rowcount(st, "SELECT count(*) FROM pages WHERE state = 0")
                assert n == sum(s == 0 for s, _ in live.values())
                assert {r[0] for r in st.db.execute("SELECT id FROM fts_v")} == {
                    f"p{i}" for i, (s, _) in live.items() if s == 0
                }
            finally:
                st.release()

    run()


# ---- two processes -----------------------------------------------------------------------


def _writer(root: str, tag: str, n: int) -> None:
    v = Vault(Path(root))
    st = IndexStore(v)
    cat = Catalog.load(v)
    for i in range(n):
        p = page(
            Path(root),
            f"notes/{tag}-{i}.md",
            f"{tag} text number {i} zzz{tag}{i}",
            title=f"{tag} {i}",
        )
        st.sync(cat, [p])
    st.release()


def test_two_process_writers(tmp_path, mk):
    root = tmp_path / "shared"
    root.mkdir()
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(str(root), t, 30)) for t in ("aa", "bb")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
        assert p.exitcode == 0
    _, st, cat = mk(root)
    assert rowcount(st, "SELECT count(*) FROM pages") == 60  # no lost row
    assert st.integrity()
    assert st.sync(cat) == set()  # the files and the store agree
    for tag in ("aa", "bb"):
        assert [r[0] for r in match(st.db, f'"zzz{tag}7"*')] == [f"{tag}-7"]


# ---- the snapshot import -----------------------------------------------------------------


def test_import_from_snapshot_no_parse(tmp_path, mk, monkeypatch):
    root = bench_vault(tmp_path)
    aged(root)
    v = Vault(root)
    idx = Index(v, Catalog.load(v), save=False)  # a store of its own: the folder has no index.db
    write_snapshot(v)
    snap = root / SNAPSHOT
    assert snap.is_file()
    want = {i: (n["kind"], n["title"], n["fields"], n["body"]) for i, n in idx._notes.items()}
    boom = AssertionError("a page was parsed")

    def no(*a, **k):
        raise boom

    monkeypatch.setattr(Vault, "_parse", no)
    monkeypatch.setattr(vault_mod, "_load_fm", no)
    _, st, cat = mk(root)
    assert st.sync(cat) == set(want) | set(st.markers())  # every page is new to the store
    assert {
        i: (n["kind"], n["title"], n["fields"], n["body"]) for i, n in st.rows().items()
    } == want
    assert st.integrity() and complete(st) == 1
    assert not snap.exists()  # deleted once the import is complete
    for q in queries(idx)[:60]:
        same_rows(match(idx.db, q), match(st.db, q))


def test_import_skips_pages_whose_stat_moved_and_parses_only_those(tmp_path, mk):
    root = bench_vault(tmp_path)
    aged(root)
    v = Vault(root)
    write_snapshot(v)
    victim = next((root / "notes").glob("*.md"))
    victim.write_bytes(victim.read_bytes() + b"\nnewlyaddedtoken\n")
    t = time.time_ns() - 3000 * 10**9
    os.utime(victim, ns=(t, t))
    _, st, cat = mk(root)
    assert victim.stem in st.sync(cat)
    assert "newlyaddedtoken" in st.rows()[victim.stem]["body"]
