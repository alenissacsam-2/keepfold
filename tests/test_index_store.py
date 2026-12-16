"""R71 brief B: the persistent index store (`.keepfold/index.db`) answers what the in-memory
Index answers, never keeps old or private text, survives damage, cut-off builds, racy stats and
two writers, and imports the snapshot without parsing."""

import json
import multiprocessing
import os
import random
import shutil
import sqlite3
import statistics
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import pytest
from conftest import FIXTURES, write_snapshot

from keepfold import index_cols, index_store, tombstone
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.index import BM25, PHON_BM25, PHW_BM25, SNAPSHOT, SNIP, Index, fts_query
from keepfold.index_store import IndexStore
from keepfold.vault import Note, Vault

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "docs" / "benchmarks" / "ranks"


# ---- helpers ---------------------------------------------------------------------------


@pytest.fixture
def mk(tmp_path):
    """make(root=None) -> (vault, store, catalog): a store of its own (not the registry's)."""
    made: list[IndexStore] = []

    def make(root: Path | None = None):
        root = root or tmp_path / f"v{len(made)}"
        root.mkdir(parents=True, exist_ok=True)
        v = Vault(root)
        st = IndexStore(v)
        made.append(st)
        return v, st, Catalog.load(v)

    yield make
    for st in made:
        st.release()


def page(root: Path, rel: str, body: str = "", old: bool = True, **fm) -> Path:
    """A page file (LF, UTF-8); `old`: its mtime far in the past, so it is not racy."""
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    head = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fm.items())
    p.write_bytes(f"---\n{head}---\n{body}\n".encode())
    if old:
        t = time.time_ns() - 3600 * 10**9
        os.utime(p, ns=(t, t))
    return p


def rowcount(st: IndexStore, sql: str, *a) -> int:
    return st.db.execute(sql, a).fetchone()[0]


def complete(st: IndexStore) -> int:
    return rowcount(st, "SELECT CAST(v AS INTEGER) FROM meta WHERE k = 'complete'")


def match(db, q: str, kind: str | None = None, limit: int = 50):
    return db.execute(
        f"SELECT id, kind, title, {SNIP}, {BM25} FROM fts WHERE fts MATCH ?"
        + (" AND kind = ?" if kind else "")
        + f" ORDER BY {BM25}, id LIMIT ?",
        (q, *([kind] if kind else []), limit),
    ).fetchall()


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
    ids in the store as in the in-memory Index it was built from (all 343 pages of the bench)."""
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


# ---- integrity under random operations ----------------------------------------------------

VOCAB = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "fox",
    "golf",
    "hotel",
    "café",
    "naïve",
    "भारत",
    "नमस्ते",
    "മലയാളം",
    "தமிழ்",
    "数据库",
    "關係型",
    "كتاب",
    "résumé",
    "kernel",
    "index",
    "page",
    "graph",
    "ledger",
    "orchid",
]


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


# ---- crash safety ------------------------------------------------------------------------


def test_a_cut_off_build_resumes(tmp_path, mk, monkeypatch):
    root = tmp_path / "v"
    for i in range(40):
        page(root, f"notes/n{i:02}.md", f"body {i}", title=f"N{i}")
    monkeypatch.setattr(index_store, "BATCH", 10)
    _, st, cat = mk(root)
    real, me = index_cols.derive, threading.get_ident()
    n = []

    def cut(note, entry=None):
        if threading.get_ident() == me:  # this build's derives only, see below
            n.append(1)
            if len(n) == 25:
                raise KeyboardInterrupt  # the process dies mid-build
        return real(note, entry)

    monkeypatch.setattr(index_cols, "derive", cut)
    # a sync left running by an earlier test of this worker derives too (Linux CI): not this build
    note = Vault(root).read("note", "n00")
    other = threading.Thread(target=lambda: [index_cols.derive(note) for _ in range(10)])
    other.start()
    other.join()
    with pytest.raises(KeyboardInterrupt):
        st.sync(cat)
    st.release()
    got = rowcount(st, "SELECT count(*) FROM pages")
    assert got == 20 and complete(st) == 0
    parsed = []

    def count(note, entry=None):
        if threading.get_ident() == me:
            parsed.append(1)
        return real(note, entry)

    monkeypatch.setattr(index_cols, "derive", count)
    st.release()
    st2 = IndexStore(Vault(root))
    try:
        assert len(st2.sync(cat)) == 20  # only the missing pages
        assert len(parsed) == 20
        assert rowcount(st2, "SELECT count(*) FROM pages") == 40 and st2.integrity()
        assert complete(st2) == 1
    finally:
        st2.release()


def test_a_failed_background_check_quarantines_at_the_next_sync(mk, monkeypatch):
    v, st, cat = mk()
    for i in range(300):
        page(v.root, f"notes/n{i}.md", f"word{i} lorem ipsum " * 200, title=f"T{i}", id=f"n{i}")
    st.sync(cat)
    st.release()  # before the default delay: this store never checked, so no stamp
    monkeypatch.setattr(index_store, "CHECK_DELAY_S", 0)
    with open(st.path, "r+b") as f:  # a page in the middle of the file: only quick_check sees it
        f.seek(4096 * (st.path.stat().st_size // 4096 // 2))
        f.write(os.urandom(4096))
    st2 = IndexStore(v)
    try:
        st2.db  # noqa: B018  (opens at once: the check runs beside it)
        assert st2._check_thread is not None
        st2._check_thread.join(30)
        assert st2._bad_check
        assert len(st2.sync(cat)) == 300  # quarantined, rebuilt from the pages
        assert not st2._bad_check and st2.integrity()
    finally:
        st2.release()


# ---- F4: no checkpoint on the write path, a check that never holds a writer --------------


def wal_size(st: IndexStore) -> int:
    w = st.path.with_name(st.path.name + "-wal")
    return w.stat().st_size if w.exists() else 0


def scanner_on(st: IndexStore, monkeypatch) -> None:
    """A scan thread that is alive and does nothing, as a big store's has (`release` ends it)."""
    monkeypatch.setattr(IndexStore, "_scan_loop", lambda self, stop, min_s: stop.wait())
    st.start_scanner(3600)
    assert st.scanning()


def rewritten(mk, monkeypatch, n: int = 3):
    """A synced store with a scan thread whose page `p0` was then changed: `_rewrote` is set,
    the WAL holds frames (a store without one truncates in `sync`)."""
    v, st, cat = mk()
    for i in range(n):
        page(v.root, f"notes/p{i}.md", f"alpha{i} lorem ipsum " * 50, title=f"P{i}")
    st.sync(cat)
    st.release()  # closes clean: the next open starts with an empty WAL
    scanner_on(st, monkeypatch)
    page(v.root, "notes/p0.md", "changed words here", title="P0b")
    st.sync(cat)
    return v, st, cat


def wal_bytes(st: IndexStore) -> bytes:
    w = st.path.with_name(st.path.name + "-wal")
    return w.read_bytes() if w.exists() else b""


def rewrite_with_token(mk, monkeypatch, scanner: bool):
    """A page with a unique word, synced, then rewritten without it; the sync's store."""
    v, st, cat = mk()
    page(v.root, "notes/t.md", "quokkawombattoken lorem ipsum " * 40, title="T")
    st.sync(cat)
    st.release()
    st.sync(cat)  # opens again, empty WAL
    if scanner:
        scanner_on(st, monkeypatch)
    page(v.root, "notes/t.md", "plain words instead " * 40, title="T2")
    page(v.root, "notes/t2.md", "quokkawombattoken again", title="U")  # the token is in the WAL
    st.sync(cat)
    return v, st, cat


def test_a_store_without_a_scan_thread_truncates_a_rewrite_in_sync(mk, monkeypatch):
    v, st, cat = rewrite_with_token(mk, monkeypatch, scanner=False)
    assert not st.scanning()
    assert wal_size(st) == 0 and b"quokkawombattoken" not in wal_bytes(st)
    assert not st._rewrote  # the no-wait truncate finished


def test_a_store_with_a_scan_thread_leaves_it_to_the_idle_step(mk, monkeypatch):
    v, st, cat = rewrite_with_token(mk, monkeypatch, scanner=True)
    assert st.scanning() and st._rewrote
    assert wal_size(st) > 0 and b"quokkawombattoken" in wal_bytes(st)  # not on the write path
    st._idle_checkpoint()
    assert wal_size(st) == 0 and b"quokkawombattoken" not in wal_bytes(st)


def test_sync_without_a_scan_thread_keeps_the_flag_when_the_truncate_is_busy(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/t.md", "first words " * 40, title="T")
    st.sync(cat)
    pin = sqlite3.connect(st.path)  # a reader pinning a frame
    try:
        pin.execute("BEGIN")
        pin.execute("SELECT count(*) FROM pages").fetchone()
        page(v.root, "notes/t.md", "second words " * 40, title="T2")
        t = time.perf_counter()
        st.sync(cat)
        assert time.perf_counter() - t < 1.0
        assert st._rewrote  # busy: tried again at the next sync
    finally:
        pin.close()
    page(v.root, "notes/t.md", "third words " * 40, title="T3")
    st.sync(cat)
    assert not st._rewrote and wal_size(st) == 0


def test_a_write_during_a_slow_check_does_not_wait(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "apples", title="A")
    st.sync(cat)
    st.release()
    started = threading.Event()

    def slow(self, con):  # a quick_check that sits in a read transaction for a while
        con.execute("BEGIN")
        con.execute("SELECT count(*) FROM pages").fetchone()
        started.set()
        time.sleep(4)
        con.execute("ROLLBACK")
        return False  # no damage

    monkeypatch.setattr(index_store, "CHECK_DELAY_S", 0)
    monkeypatch.setattr(IndexStore, "_run_check", slow)
    st.db  # noqa: B018  (opens: the check starts)
    assert started.wait(5)
    page(v.root, "notes/a.md", "pears", title="A2")
    t = time.perf_counter()
    assert st.sync(cat) == {"a"}
    assert time.perf_counter() - t < 1.0
    assert st._check_thread.is_alive()  # the check was still running while it wrote


def test_the_check_waits_a_minute_and_runs_once_a_day(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "apples", title="A")
    st.sync(cat)
    st.release()
    calls: list[int] = []
    monkeypatch.setattr(
        IndexStore, "_run_check", lambda self, con: calls.append(1) or False
    )  # False: no damage
    st.db  # noqa: B018  (the default delay: 60 s)
    time.sleep(0.3)
    assert not calls
    st.release()  # ends the waiting check at once
    assert not st._check_thread
    monkeypatch.setattr(index_store, "CHECK_DELAY_S", 0)
    st.db  # noqa: B018
    st._check_thread.join(10)
    assert calls == [1]
    st.release()
    st3 = IndexStore(v)  # a new process the same day: stamped, not due
    try:
        st3.db  # noqa: B018
        st3._check_thread.join(10)
        assert calls == [1]
    finally:
        st3.release()
    with st.lock:  # a stamp older than a day: due again
        st.db.execute("UPDATE meta SET v = '0' WHERE k = 'checked'")
    st.release()
    st2 = IndexStore(v)  # a new process: its first open asks again
    try:
        st2.db  # noqa: B018
        st2._check_thread.join(10)
        assert calls == [1, 1]
    finally:
        st2.release()


def test_a_check_that_finds_the_lock_held_stamps_once_it_is_free(mk, monkeypatch):
    """CI 49555871456 (ubuntu): the check ended while the opener still held the lock, skipped
    its stamp, and a second store the same day checked again. The stamp now waits for the lock,
    and a release that holds it still ends the waiting check at once."""
    v, st, cat = mk()
    page(v.root, "notes/a.md", "apples", title="A")
    st.sync(cat)
    st.release()
    ran = threading.Event()
    monkeypatch.setattr(IndexStore, "_run_check", lambda self, con: ran.set() or False)
    monkeypatch.setattr(index_store, "CHECK_DELAY_S", 0)
    with st.lock:  # the opener's hold, made long
        st.db  # noqa: B018
        assert ran.wait(10)
        st._check_thread.join(0.3)
        assert st._check_thread.is_alive()  # waiting for the lock, not given up
    st._check_thread.join(10)
    assert not st._check_thread.is_alive()
    assert st.db.execute("SELECT v FROM meta WHERE k = 'checked'").fetchone() is not None
    with st.lock:
        st.db.execute("DELETE FROM meta WHERE k = 'checked'")
    st.release()
    ran.clear()
    st2 = IndexStore(v)  # a new process: the check is due again
    try:
        with st2.lock:  # a release while the check waits for the lock
            st2.db  # noqa: B018
            assert ran.wait(10)
            t = time.perf_counter()
            st2.release()
            assert time.perf_counter() - t < 1.0
        assert st2.db.execute("SELECT v FROM meta WHERE k = 'checked'").fetchone() is None
    finally:
        st2.release()


def test_a_rewrite_leaves_its_frames_in_the_wal_and_a_crash_loses_nothing(
    mk, monkeypatch, tmp_path
):
    v, st, cat = rewritten(mk, monkeypatch)
    assert wal_size(st) > 0  # sync did not checkpoint
    crash = tmp_path / "crash"  # what a killed process leaves: the db and its WAL, no -shm
    crash.mkdir()
    for ext in ("", "-wal"):
        src = st.path.with_name(st.path.name + ext)
        (crash / src.name).write_bytes(src.read_bytes())
    con = sqlite3.connect(crash / st.path.name)
    try:
        assert con.execute("SELECT title FROM pages WHERE id = 'p0'").fetchone() == ("P0b",)
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        con.close()


def test_the_idle_step_truncates_a_rewrite_or_a_wal_over_the_cap(mk, monkeypatch):
    v, st, cat = rewritten(mk, monkeypatch)
    assert wal_size(st) > 0
    st._idle_checkpoint()  # a page was rewritten: its old frames go
    assert wal_size(st) == 0 and not st._rewrote
    page(v.root, "notes/new.md", "fresh page", title="N")
    st.sync(cat)
    assert wal_size(st) > 0 and not st._rewrote
    st._idle_checkpoint()  # nothing rewritten, small WAL: passive, the file stays
    assert wal_size(st) > 0
    monkeypatch.setattr(index_store, "WAL_CAP", 1)
    st._idle_checkpoint()  # over the cap
    assert wal_size(st) == 0


def test_a_busy_checkpoint_does_not_wait_and_is_tried_again(mk, monkeypatch):
    v, st, cat = rewritten(mk, monkeypatch)
    pin = sqlite3.connect(st.path)  # a reader pinning a frame
    try:
        pin.execute("BEGIN")
        pin.execute("SELECT count(*) FROM pages").fetchone()
        page(v.root, "notes/p1.md", "again changed", title="P1b")
        st.sync(cat)
        t = time.perf_counter()
        st._idle_checkpoint()
        assert time.perf_counter() - t < 1.0
        assert st._rewrote and wal_size(st) > 0
    finally:
        pin.close()
    st._idle_checkpoint()
    assert not st._rewrote and wal_size(st) == 0


def test_the_wal_is_truncated_at_release(mk, monkeypatch):
    v, st, cat = rewritten(mk, monkeypatch)
    assert wal_size(st) > 0
    st.release()
    assert wal_size(st) == 0


def test_warm_is_a_speed_up_only(monkeypatch):
    """An atexit flush cannot start threads ("cannot schedule new futures after interpreter
    shutdown"); the files are then read by the parse itself."""
    import concurrent.futures as cf

    class Gone(cf.ThreadPoolExecutor):
        def submit(self, *a, **k):
            raise RuntimeError("cannot schedule new futures after interpreter shutdown")

    monkeypatch.setattr(cf, "ThreadPoolExecutor", Gone)
    vault_mod.warm([ROOT / "pyproject.toml"] * 3)


def test_quarantine_and_rebuild(tmp_path, mk):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "quarantinedtext", title="A")
    st.sync(cat)
    assert st.mode == "disk"
    st.release()
    db = st.path
    db.write_bytes(b"this is not a database" * 500)  # damaged
    for ext in ("-wal", "-shm"):
        db.with_name(db.name + ext).unlink(missing_ok=True)
    assert st.sync(cat) == {"a"}  # quarantined, rebuilt from the page
    assert st.integrity() and "a" in st.rows()
    bad = list(db.parent.glob("index.db.bad-*"))
    assert len(bad) == 1
    st.release()  # the next start deletes the copy: it holds note text
    st.db  # noqa: B018
    assert not list(db.parent.glob("index.db.bad-*"))
    # a quarantine on request
    st.quarantine("test")
    assert st.sync(cat) == {"a"} and st.integrity()
    st.rebuild("full")  # an empty file again, no copy left behind
    assert rowcount(st, "SELECT count(*) FROM pages") == 0
    assert not list(db.parent.glob("index.db.bad-*"))
    assert st.sync(cat) == {"a"}


def test_a_changed_folds_hash_rebuilds_without_reading_a_page(tmp_path, mk, monkeypatch):
    v, st, cat = mk()
    for i in range(12):
        page(v.root, f"notes/n{i}.md", f"café body {i} 数据库", title=f"N{i}")
    page(v.root, "notes/priv.md", "private words", private=True)
    st.sync(cat)
    before = {q: match(st.db, q) for q in ('"body"*', '"cafe"*', '"数据"*')}
    assert all(before.values())
    st.release()
    monkeypatch.setattr(index_cols, "FOLDS", "a-new-fold")
    calls = []
    real = index_cols.derive
    monkeypatch.setattr(index_cols, "derive", lambda *a: calls.append(1) or real(*a))

    def no(*a, **k):
        raise AssertionError("a page file was read")

    monkeypatch.setattr(Vault, "_parse", no)
    monkeypatch.setattr(vault_mod, "_load_fm", no)
    orig = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: no() if self.suffix == ".md" else orig(self)
    )
    st.db  # noqa: B018  (the open sees the new stamp)
    assert len(calls) == 12 and rowcount(st, "SELECT v FROM meta WHERE k = 'folds'") == "a-new-fold"
    assert st.integrity() and {q: match(st.db, q) for q in before} == before
    st.release()
    st.db  # noqa: B018
    assert len(calls) == 12  # a second open finds the stamp current


def test_the_redaction_ledger_is_not_in_the_folds_hash(mk, monkeypatch):
    """`derive` reads one page's text, never the ledger, so a redact event derives no row again
    (it reaches the rows through the pages forget rewrites; tests/test_forget_scale.py)."""
    v, st, cat = mk()
    for i in range(6):
        page(v.root, f"notes/n{i}.md", f"body {i}", title=f"N{i}")
    st.sync(cat)
    first = rowcount(st, "SELECT v FROM meta WHERE k = 'folds'")
    assert first == index_cols.FOLDS
    st.release()
    calls = []
    real = index_cols.derive
    monkeypatch.setattr(index_cols, "derive", lambda *a: calls.append(1) or real(*a))
    tombstone.add(v, tombstone.phrases(["Some Forgotten Phrase"], []))
    st.release()
    st.db  # noqa: B018
    assert calls == [] and rowcount(st, "SELECT v FROM meta WHERE k = 'folds'") == first
    tombstone.add(v, tombstone.phrases(["Another Phrase Entirely"], []))
    st.sync(cat)  # a long-lived store, too
    assert calls == [] and st.integrity()
    assert "tombstone" not in (Path(index_cols.__file__).read_text(encoding="utf-8"))


def test_a_new_sqlite_version_rebuilds_the_fts_index(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "needle", title="A")
    st.sync(cat)
    st.release()
    st.db.execute("UPDATE meta SET v = '3.0.0' WHERE k = 'sqlite'")
    st.release()
    st.db  # noqa: B018
    assert (
        rowcount(st, "SELECT v FROM meta WHERE k = 'sqlite'")
        == __import__("sqlite3").sqlite_version
    )
    assert [r[0] for r in match(st.db, '"needle"*')] == ["a"] and st.integrity()


def test_a_format_change_quarantines_and_rebuilds(mk):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "needle", title="A")
    st.sync(cat)
    st.db.execute("UPDATE meta SET v = '0' WHERE k = 'format'")
    st.release()
    assert st.sync(cat) == {"a"}
    fmt = rowcount(st, "SELECT CAST(v AS INTEGER) FROM meta WHERE k = 'format'")
    assert fmt == index_store.FORMAT


# ---- where the file may live ---------------------------------------------------------------


def test_memory_mode_on_old_sqlite(tmp_path, monkeypatch):
    monkeypatch.setattr(index_store.sqlite3, "sqlite_version", "3.42.0")
    v = Vault(tmp_path / "v")
    page(v.root, "notes/a.md", "needle", title="A")
    st = IndexStore(v)
    try:
        assert st.mode == "memory" and st.path is None and "too old" in st.why_memory
        assert st.sync(Catalog.load(v)) == {"a"} and st.integrity()
        assert [r[0] for r in match(st.db, '"needle"*')] == ["a"]
        assert not (v.root / ".keepfold" / "index.db").exists()
    finally:
        st.release()


def test_memory_mode_by_env_and_on_a_network_folder(tmp_path, monkeypatch):
    v = Vault(tmp_path / "v")
    monkeypatch.setenv("KEEPFOLD_INDEX", "memory")
    st = IndexStore(v)
    assert st.mode == "memory" and "KEEPFOLD_INDEX" in st.why_memory
    monkeypatch.delenv("KEEPFOLD_INDEX")
    monkeypatch.setattr(index_store, "network_reason", lambda root: "a cifs mount")
    st = IndexStore(v)
    assert st.mode == "memory" and "cifs" in st.why_memory
    monkeypatch.setattr(index_store, "network_reason", lambda root: None)
    st = IndexStore(v)
    try:
        assert st.mode == "disk" and st.why_memory is None
    finally:
        st.release()


def test_network_file_systems_are_told_from_local_ones():
    proc = (
        "/dev/sda1 / ext4 rw 0 0\nserver:/export /mnt/nas nfs4 rw 0 0\n"
        "//h/share /mnt/win cifs rw 0 0\n/dev/sdb1 /mnt/usb fuseblk rw 0 0\n"
        "x /home/u/cloud fuse.rclone rw 0 0\n"
    )
    assert index_store.remote_fs(proc, "/home/u/vault") is None
    assert index_store.remote_fs(proc, "/mnt/nas/vault") == "nfs4"
    assert index_store.remote_fs(proc, "/mnt/win") == "cifs"
    assert index_store.remote_fs(proc, "/mnt/usb/vault") is None  # fuseblk: a local disk
    assert index_store.remote_fs(proc, "/home/u/cloud/v") == "fuse.rclone"
    mac = "//u@h/share on /Volumes/share (smbfs, nodev, nosuid)\n/dev/disk1 on / (apfs, local)\n"
    assert index_store.remote_fs(mac, "/Volumes/share/v", "mount") == "smbfs"
    assert index_store.remote_fs(mac, "/Users/u/v", "mount") is None


def test_the_registry_gives_one_store_per_folder(tmp_path):
    root = tmp_path / "v"
    root.mkdir()
    a, b = IndexStore.open(Vault(root)), IndexStore.open(Vault(root))
    try:
        assert a is b
    finally:
        a.release()
        index_store._REGISTRY.clear()


# ---- performance (python -m pytest -m perf tests/test_index_store.py) ----------------------

N = int(os.environ.get("KEEPFOLD_STORE_N", 10_000))


def _synthetic_vault(root: Path, n: int) -> None:
    """`n` pages and an index snapshot of them (as `Index._snapshot_data` writes it)."""
    r = random.Random(7)
    files, old = {}, time.time_ns() - 3600 * 10**9
    for i in range(n):
        # mostly English words, one in ten from the multilingual VOCAB (Han, Indic, Arabic)
        body = "\n".join(
            " ".join(
                r.choice(VOCAB) if r.random() < 0.1 else f"word{r.randrange(3000)}"
                for _ in range(14)
            )
            for _ in range(r.randrange(2, 9))
        )
        body = f"# Heading {i}\n\n{body}\n[[n{r.randrange(n)}]]\n"
        fields = {"title": f"Page {i} {r.choice(VOCAB)}", "summary": f"summary {i}"}
        p = root / "notes" / f"n{i}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        head = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fields.items())
        data = f"---\n{head}---\n{body}".encode()
        p.write_bytes(data)
        os.utime(p, ns=(old, old))
        files[f"notes/n{i}.md"] = [old, len(data), "note", f"n{i}", fields, body]
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / SNAPSHOT).write_bytes(
        json.dumps({"schema": 1, "files": files}, ensure_ascii=False).encode()
    )


@pytest.mark.perf
def test_store_bench_gates(tmp_path, capsys):
    root = tmp_path / "big"
    _synthetic_vault(root, N)
    v = Vault(root)
    cat = Catalog.load(v)
    st = IndexStore(v)
    t = time.perf_counter()
    st.sync(cat)  # the import: every row from the snapshot, no parse
    imp = time.perf_counter() - t
    assert st.integrity() and rowcount(st, "SELECT count(*) FROM pages") == N
    st.release()
    t = time.perf_counter()  # reopen: connect, row map, first query, poll
    st = IndexStore(v)
    st.rows()
    match(st.db, '"heading"*', limit=10)
    st.poll()
    reopen = time.perf_counter() - t
    times = []
    for i in range(7):
        p = page(root, f"notes/n{i}.md", f"fresh text {i} marker{i}", old=False, title=f"New {i}")
        t = time.perf_counter()
        st.sync(cat, [p])
        times.append(time.perf_counter() - t)
    one = statistics.median(times)
    st.release()
    with capsys.disabled():
        print(
            f"\nstore bench N={N}: import {imp:.1f} s, reopen {reopen:.2f} s, "
            f"one-page sync median {one * 1000:.1f} ms (max {max(times) * 1000:.1f})"
        )
    assert imp < 60 * N / 50_000 + 2 and reopen < 3 and one < 0.05
