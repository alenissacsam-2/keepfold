"""(F6b): find, `fts_top` and prime's OR arm score the hot words from stored postings with
numpy, exactly as FTS5's `bm25` does (bit for bit, ties by (score, id)), and answer through FTS5
for everything else. The property test builds random small vaults (a low `hot_df` makes entries
exist), builds entries at random points, then writes, changes, forgets and privatises pages, folds
the log in and compares every AND / OR query with FTS5 `ORDER BY bm25, id`."""

import json
import math
import os
import platform
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from conftest import FIXTURES
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from keepfold import hot, index_cols, index_store, verify_forgotten
from keepfold.catalog import Catalog
from keepfold.index import BM25, Index, fts_query
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# A machine whose SQLite fuses a multiply and an add in bm25 (clang on arm64: macOS, arm64
# Linux and Windows) fails exact_here(), so the numpy path stays off and no entry is built there;
# FTS5 answers every query. These tests need the path on.
NUMPY_PATH = pytest.mark.skipif(
    not hot.exact_here(), reason="bm25 is not the numpy formula bit for bit here; the path is off"
)

VOCAB = [
    "alpha",
    "beta",
    "gamma",
    "delta",
    "café",
    "cafe",
    "naïve",
    "go",
    "x",
    "a1",
    "omega",
    "നമസ്കാരം",
    "മലയാളം",
    "हिंदी",
    "भारत",
    "तेज़",
    "Straße",
]
PREFIXES = ["alp", "be", "ga", "caf", "na", "മല", "हि", "भा", "str", "om"]
QWORDS = VOCAB + PREFIXES
EXAMPLES = int(os.environ.get("HOT_EXAMPLES", "40"))


@pytest.fixture(autouse=True)
def low_threshold(monkeypatch):
    """Entries from 2 pages on; `hot.settings` is YAML-backed in production."""
    monkeypatch.setattr(hot, "settings", lambda: (True, 2))
    hot.errors.clear()
    yield
    assert not hot.errors, hot.errors  # the numpy path never failed: it answered or took FTS5


@pytest.fixture
def used(monkeypatch):
    """How often the numpy path answered (`hit`) and declined (`none`)."""
    seen = {"hit": 0, "none": 0}
    real = hot.Hot.scores

    def spy(self, parsed, mode):
        got = real(self, parsed, mode)
        seen["hit" if got is not None else "none"] += 1
        return got

    monkeypatch.setattr(hot.Hot, "scores", spy)
    return seen


# ---- a vault of pages and its index --------------------------------------------------------------


class Env:
    """A vault folder with `write` / `drop` and an Index over it; pages are notes."""

    def __init__(self, base: Path):
        self.root = base / "v"
        (self.root / "notes").mkdir(parents=True)
        self.n = 0
        self.vault = Vault(self.root)
        self.idx = Index(self.vault, Catalog.load(self.vault))
        self.store: IndexStore = self.idx._store
        self.hot = self.store.hot

    def path(self, id: str) -> Path:
        return self.root / "notes" / f"{id}.md"

    def write(self, id: str, title: str, body: str, private: bool = False) -> None:
        p = self.path(id)
        head = f"title: {json.dumps(title or id, ensure_ascii=False)}\n" + (
            "private: true\n" if private else ""
        )
        p.write_bytes(f"---\n{head}---\n{body}\n".encode())
        self.n += 1
        t = time.time_ns() - 3600 * 10**9 + self.n * 1000  # not racy, and never the same stat twice
        os.utime(p, ns=(t, t))

    def drop(self, id: str) -> None:
        self.path(id).unlink()

    def sync(self) -> None:
        self.idx.refresh()

    def warm(self, *keys: str) -> None:
        for k in keys:
            while self.hot.build(k) == "dl":
                pass

    def close(self) -> None:
        self.idx.close()
        index_store.release_root(self.root)


@pytest.fixture
def env(tmp_path):
    made = []

    def make(pages: dict[str, tuple[str, str]] | None = None) -> Env:
        e = Env(tmp_path / f"e{len(made)}")
        for id, (t, b) in (pages or {}).items():
            e.write(id, t, b)
        e.sync()
        made.append(e)
        return e

    yield make
    for e in made:
        e.close()


def truth(e: Env, match: str) -> list[tuple[str, float]]:
    """FTS5's own answer: (id, bm25) in `ORDER BY bm25, id`."""
    with e.store.lock:
        return e.store.db.execute(
            f"SELECT id, {BM25} FROM fts WHERE fts MATCH ? ORDER BY {BM25}, id", (match,)
        ).fetchall()


def same_as_fts5(e: Env, text: str, any_word: bool) -> None:
    match = fts_query(text, any_word)
    if not match:
        return
    want = truth(e, match)
    got = e.idx.fts_scores(match)
    assert dict(got) == dict(want), (match, got[:3], want[:3])  # every score bit for bit
    assert len(got) == len(want)
    ids = [h["id"] for h in e.idx.find(text, None, 8, any_word=any_word)]
    assert ids == [i for i, _ in want[:8]], (match, ids, [i for i, _ in want[:8]])
    assert e.idx.fts_top(match, 8) == [i for i, _ in want[:8]], match


def synthetic(n: int = 60) -> dict[str, tuple[str, str]]:
    """`common` in every page, `alpha` in every other, `beta` in every third, a word of its own."""
    return {
        f"p{i:03d}": (
            f"Page {i}" + (" alpha" if i % 4 == 0 else ""),
            "common "
            + ("alpha " * (1 + i % 3) if i % 2 == 0 else "")
            + ("beta " if i % 3 == 0 else "")
            + f"unique{i} "
            + "filler " * (i % 9),
        )
        for i in range(n)
    }


# ---- the parts -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "match,want",
    [
        ('"alpha"* "beta"*', ("and", [("alpha", True), ("beta", True)])),
        ('"alpha"* AND "beta"', ("and", [("alpha", True), ("beta", False)])),
        ('("a"* OR "bb")', ("or", [("a", True), ("bb", False)])),
        ("alpha AND beta", ("and", [("alpha", False), ("beta", False)])),
        ('"alpha"*', ("and", [("alpha", True)])),
        ('"a b"*', None),
        ('"a" -"b"', None),
        ('title : "a"*', None),
        ('{title body} : "a"', None),
        ('("a" OR "b") AND "c"', None),
        ('"a" OR "b" "c"', None),
        ('"a" NOT "b"', None),
        ("a NEAR b", None),
        ('"a"* OR', None),
        ("OR a", None),
        ("", None),
        ('"a""b"', None),
        ('"a*"', None),
        ("a-b", None),
        ('"a" AND AND "b"', None),
    ],
)
def test_parse_takes_plain_words_only(match, want):
    assert hot.parse(match) == want


def test_the_weights_are_the_bm25_of_index():
    assert hot.bm25_sql("fts") == BM25


def test_the_formula_is_bit_exact_on_this_machine():
    if platform.machine().lower() in ("arm64", "aarch64"):
        pytest.skip("clang on arm64 may fuse bm25's multiply-adds; the path may be off there")
    assert hot.exact_here()


def test_a_fused_multiply_add_in_sqlite_makes_the_scores_inexact():
    """What keeps an arm64 Mac exact: an FTS5 built with `f + k1 * inner` fused into one rounding
    gives scores the numpy formula does not reproduce, and invert refuses them, so exact_here()
    is False there and FTS5 answers."""
    rows = np.arange(1, 201, dtype=np.int64)
    f = (rows % 37 + 1).astype(np.float64)
    d = (rows * 7 % 113 + 3).astype(np.float64)
    avgdl, nrows = 41.3, 5000
    idf = hot.idf_of(nrows, len(rows))
    plain, fused = [], []
    for x, y in zip(f, 1 - hot.B + hot.B * d / avgdl, strict=True):
        plain.append(-idf * ((x * (hot.K1 + 1.0)) / (x + hot.K1 * y)))
        fused.append(-idf * ((x * (hot.K1 + 1.0)) / math.fma(hot.K1, y, x)))
    assert plain != fused  # the data reaches a case the fusion rounds differently
    hot.invert(rows, plain, nrows, avgdl, d)  # the unfused scores invert
    with pytest.raises(hot.Inexact):
        hot.invert(rows, fused, nrows, avgdl, d)


def test_the_tokens_are_the_index_terms():
    assert hot.tokens("Café_bar") == ("bar", "cafe")
    assert hot.tokens("***") == ()


# ---- exactness -----------------------------------------------------------------------------------


@NUMPY_PATH
def test_hot_words_score_as_fts5_and_the_numpy_path_answers(env, used):
    e = env(synthetic())
    e.warm("common*", "alpha*", "beta*")
    for text in (
        "common",
        "alpha",
        "alpha beta",
        "common alpha beta",
        "beta unique6",
        "unique9",
        "alpha gamma",
        "alp",
    ):
        for any_word in (False, True):
            same_as_fts5(e, text, any_word)
    assert used["hit"] >= 10  # not through FTS5 by accident


@NUMPY_PATH
def test_exact_words_and_barewords_score_too(env, used):
    e = env(synthetic())
    e.warm("alpha", "common*")
    for match in ('("alpha" OR "common"*)', 'alpha AND "common"*', '"alpha" "common"*'):
        want = truth(e, match)
        assert dict(e.idx.fts_scores(match)) == dict(want)
        assert e.idx.fts_top(match, 8) == [i for i, _ in want[:8]]
    assert used["hit"] >= 3


def test_a_tie_is_broken_by_id_as_order_by_does(env):
    e = env({f"t{i:02d}": ("Same", "common alpha same words") for i in range(30)})
    e.warm("common*", "alpha*")
    want = truth(e, '"common"* "alpha"*')
    assert len({s for _, s in want}) == 1  # one tied group
    assert [h["id"] for h in e.idx.find("common alpha", None, 8)] == [i for i, _ in want[:8]]
    assert e.idx.fts_top('"common"* "alpha"*', 5) == [i for i, _ in want[:5]]


@NUMPY_PATH
def test_a_withheld_page_counts_in_the_idf_and_leaves_the_result(env, used):
    e = env(synthetic())
    e.warm("common*", "alpha*")
    held = {"p000", "p004", "p008"}
    e.idx.withhold = lambda ix: held
    e.idx.refresh()
    match = '"common"* "alpha"*'
    want = [(i, s) for i, s in truth(e, match) if i not in held]
    assert dict(e.idx.fts_scores(match)) == dict(want)
    assert [h["id"] for h in e.idx.find("common alpha", None, 8)] == [i for i, _ in want[:8]]
    assert used["hit"]


@NUMPY_PATH
def test_a_changed_forgotten_and_private_page_is_exact_before_any_compaction(env, used):
    e = env(synthetic())
    e.warm("common*", "alpha*", "beta*")
    e.write("p001", "Now alpha", "alpha alpha alpha beta common")  # changed
    e.write("p002", "Private", "alpha beta common", private=True)  # turned private
    e.drop("p003")  # forgotten
    e.write("p900", "New", "common alpha alpha")  # new
    e.sync()
    for text in ("common", "alpha", "common alpha", "beta alpha", "alpha common beta"):
        for any_word in (False, True):
            same_as_fts5(e, text, any_word)
    assert used["hit"]
    e.hot.compact()
    for text in ("common", "alpha", "common alpha", "beta alpha"):
        same_as_fts5(e, text, True)
        same_as_fts5(e, text, False)


def test_the_hot_path_off_by_config_takes_fts5(env, monkeypatch, used):
    e = env(synthetic())
    e.warm("common*")
    monkeypatch.setattr(hot, "settings", lambda: (False, 2))
    same_as_fts5(e, "common", False)
    assert used["hit"] == 0


# ---- fallbacks: FTS5 answers, the same -----------------------------------------------------------


def _fts5_calls(monkeypatch, e: Env) -> list:
    calls = []
    real = e.idx._win

    def spy(*a, **k):
        calls.append(a[0])
        return real(*a, **k)

    monkeypatch.setattr(e.idx, "_win", spy)
    return calls


@NUMPY_PATH
def test_every_fallback_takes_the_fts5_path(env, monkeypatch, used):
    e = env(synthetic())
    e.warm("common*", "alpha*")
    calls = _fts5_calls(monkeypatch, e)
    # a word with no entry that is big (queued), a phrase, a -word, a column filter
    for text in ("beta common", '"common alpha"', "common -alpha"):
        before = len(calls)
        got = [h["id"] for h in e.idx.find(text, None, 8, syntax=True)]
        assert len(calls) == before + 1, text
        assert got == [i for i, _ in truth(e, fts_query(text, False, True))[:8]]
    # a kind filter and a keep filter
    n = len(calls)
    assert e.idx.find("common alpha", "note", 8)
    assert e.idx.find("common alpha", None, 8, keep=lambda i: True)
    assert len(calls) == n + 1  # keep has its own SQL, the kind filter took _win
    # a title-only query, which has a column filter in it
    assert e.idx.title_matches("Page", None)
    assert "beta*" in e.hot._want  # the big word a query met was queued, never built by the call
    assert e.hot._entry(e.store.db, "beta*") is None


@NUMPY_PATH
def test_a_word_that_cannot_be_an_entry_takes_fts5(env, monkeypatch, used):
    monkeypatch.setattr(hot, "F_MAX", 3)
    e = env({f"w{i}": ("T", "word " * 5) for i in range(10)})
    e.warm("word*")
    assert "word*" in e.hot._never
    assert e.hot._entry(e.store.db, "word*") is None
    same_as_fts5(e, "word", False)
    assert used["hit"] == 0


def test_an_error_in_the_numpy_path_takes_fts5_and_is_noted(env, monkeypatch):
    e = env(synthetic())
    e.warm("common*", "alpha*")

    def boom(self, parsed, mode):
        raise RuntimeError("boom")

    monkeypatch.setattr(hot.Hot, "scores", boom)
    same_as_fts5(e, "common alpha", False)
    assert hot.errors and set(hot.errors) == {"RuntimeError"}
    hot.errors.clear()


def test_a_writer_that_does_not_log_makes_the_entries_decline(env, used):
    e = env(synthetic())
    e.warm("common*", "alpha*")
    with e.store.lock:
        e.store.db.execute("UPDATE meta SET v = '0' WHERE k = 'hot_on'")  # an older Keepfold writes
    e.write("p001", "Changed", "alpha alpha common")
    e.sync()
    with e.store.lock:
        e.store.db.execute("UPDATE meta SET v = '1' WHERE k = 'hot_on'")
    e.hot.drop_caches()
    hits = used["hit"]
    same_as_fts5(e, "common alpha", False)  # the log is short of a write: FTS5
    assert used["hit"] == hits


def test_the_probe_failing_turns_the_path_off(env, monkeypatch, used):
    e = env(synthetic())
    e.warm("common*")
    monkeypatch.setattr(hot, "exact_here", lambda: False)
    same_as_fts5(e, "common", False)
    assert used["hit"] == 0


def test_a_small_vault_never_makes_an_entry_or_logs(env, monkeypatch):
    monkeypatch.undo()  # the real threshold: 5,000 pages
    e = env(synthetic(30))
    for text in ("common", "alpha beta"):
        e.idx.find(text, None, 8)
    assert e.hot._want == {}
    with e.store.lock:
        db = e.store.db
        assert db.execute("SELECT count(*) FROM hot").fetchone()[0] == 0
        assert db.execute("SELECT v FROM meta WHERE k = 'hot_on'").fetchone() is None
    e.write("p001", "x", "changed words")
    e.sync()
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0


# ---- the background step -------------------------------------------------------------------------


@NUMPY_PATH
def test_a_query_queues_and_the_step_builds_one_word(env):
    e = env(synthetic())
    e.idx.find("common alpha", None, 8)
    assert "common*" in e.hot._want
    stop = threading.Event()
    assert e.hot.step(stop)  # the doc lengths first, the same word again
    assert e.hot.step(stop)
    with e.store.lock:
        assert e.store.db.execute("SELECT word FROM hot").fetchall() == [("common*",)]
    e.idx.find("common alpha", None, 8)  # "alpha*" is queued now
    while e.hot.step(stop):
        pass
    with e.store.lock:
        assert {r[0] for r in e.store.db.execute("SELECT word FROM hot")} == {"common*", "alpha*"}


@NUMPY_PATH
def test_the_scan_thread_builds_what_a_query_queued_and_then_the_path_answers(env, used):
    e = env(synthetic())
    e.store.start_scanner(0.05)
    try:
        e.idx.find("common alpha", None, 8)
        end = time.monotonic() + 30
        while time.monotonic() < end:
            with e.store.lock:
                have = {r[0] for r in e.store.db.execute("SELECT word FROM hot")}
            if {"common*", "alpha*"} <= have:
                break
            e.idx.find("common alpha", None, 8)
            time.sleep(0.05)
        assert {"common*", "alpha*"} <= have
        same_as_fts5(e, "common alpha", False)
        assert used["hit"]
    finally:
        e.store.stop_scanner(join=True)


@NUMPY_PATH
def test_below_the_threshold_a_build_learns_and_skips(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    assert e.hot.build("beta*") == "dl"
    assert e.hot.build("beta*") == "done"  # 20 pages hold it
    assert e.hot.build("unique3*") == "skip" and "unique3*" in e.hot._skip
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot").fetchone()[0] == 1


@NUMPY_PATH
def test_the_build_takes_the_lock_for_the_final_write_only(env, monkeypatch):
    e = env(synthetic())
    reads = []
    real = hot.Hot._ro

    def ro(self):
        con = real(self)
        reads.append(e.store.lock.acquire(blocking=False))  # free while the build reads
        if reads[-1]:
            e.store.lock.release()
        return con

    monkeypatch.setattr(hot.Hot, "_ro", ro)
    e.warm("common*")
    assert reads and all(reads)


def test_a_build_of_a_cleared_epoch_writes_nothing(env):
    e = env(synthetic())
    e.warm("common*")
    real = e.hot.load_state

    def clear_then(con, keep=True):  # the tables are cleared between the snapshot and the write
        st = real(con, keep)
        with e.store.lock, e.store._tx():
            e.hot.clear()
        return st

    e.hot.load_state = clear_then
    e.hot.build("alpha*")
    e.hot.load_state = real
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot").fetchone()[0] == 0


# ---- compaction and the storage bound ------------------------------------------------------------


@NUMPY_PATH
def test_compaction_folds_the_log_and_empties_recent(env):
    e = env(synthetic())
    e.warm("common*", "alpha*")
    for i in range(5):
        e.write(f"p{i:03d}", "T", "alpha common changed")
    e.write("p950", "New", "alpha")
    e.drop("p010")
    e.sync()
    db = e.store.db
    assert db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] >= 7
    assert db.execute("SELECT count(*) FROM recent_docsize").fetchone()[0] >= 6
    e.hot.compact()
    assert db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM recent_docsize").fetchone()[0] == 0
    gens = {g for (g,) in db.execute("SELECT gen FROM hot")} | {
        g for (g,) in db.execute("SELECT gen FROM hot_dl")
    }
    assert gens == {e.store.gen}
    for text in ("common", "alpha", "common alpha"):
        same_as_fts5(e, text, False)
        same_as_fts5(e, text, True)


@NUMPY_PATH
def test_the_step_folds_a_log_past_recent_max(env, monkeypatch):
    monkeypatch.setattr(hot, "RECENT_MAX", 3)
    e = env(synthetic())
    e.warm("common*")
    for i in range(4):
        e.write(f"p{i:03d}", "T", "common again")
    e.sync()
    stop = threading.Event()
    assert e.hot.compact_due()
    while e.hot.step(stop):
        pass
    assert not e.hot.compact_due()
    assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0
    same_as_fts5(e, "common again", False)


@NUMPY_PATH
def test_a_quiet_store_folds_a_short_log(env, monkeypatch):
    monkeypatch.setattr(hot, "HOT_IDLE_S", 0.0)
    e = env(synthetic())
    e.warm("common*")
    e.write("p001", "T", "common once")
    e.sync()
    assert e.hot.compact_due() or e.hot.compact_due()  # the first look sees the new generation
    stop = threading.Event()
    while e.hot.step(stop):
        pass
    assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0


@NUMPY_PATH
def test_a_log_far_past_recent_max_drops_the_tables_instead(env, monkeypatch):
    monkeypatch.setattr(hot, "LOG_FALLBACK", 2)
    e = env(synthetic())
    e.warm("common*")
    for i in range(30):
        e.write(f"p{i:03d}", "T", "common again")
    e.sync()
    e.hot.compact_one()
    with e.store.lock:
        db = e.store.db
        assert db.execute("SELECT count(*) FROM hot").fetchone()[0] == 0
        assert db.execute("SELECT v FROM meta WHERE k = 'hot_on'").fetchone()[0] == "0"
    same_as_fts5(e, "common", False)


def test_a_store_left_with_no_text_still_empties_the_log(env):
    """Every page forgotten: no state to fold the log into, so the tables go (CI 49591393457
    ubuntu, a Hypothesis case: three empty pages, `alpha` warm, all three forgotten)."""
    e = env({"p000": ("T", "alpha common"), "p001": ("", ""), "p002": ("T", "common")})
    e.warm("alpha*")
    for i in ("p000", "p001", "p002"):
        e.drop(i)
        e.sync()
    e.hot.compact()
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0
    assert not e.hot.compact_due()
    same_as_fts5(e, "alpha", False)


@NUMPY_PATH
def test_the_cap_drops_the_least_recently_used_entry(env, monkeypatch):
    e = env(synthetic())
    e.warm("common*", "alpha*", "beta*")
    e.idx.find("alpha", None, 8)  # alpha used last, common and beta before
    e.hot._used = {"common*": 1.0, "beta*": 2.0, "alpha*": 3.0}
    with e.store.lock:
        sizes = dict(e.store.db.execute("SELECT word, length(r) + length(f) FROM hot"))
    monkeypatch.setattr(hot, "CAP_BYTES", sizes["alpha*"] + sizes["beta*"])
    e.hot.housekeeping()
    with e.store.lock:
        assert {r[0] for r in e.store.db.execute("SELECT word FROM hot")} == {"alpha*", "beta*"}


# ---- privacy -------------------------------------------------------------------------------------


def blob_rows(e: Env) -> set[int]:
    out = set()
    with e.store.lock:
        for (r,) in e.store.db.execute("SELECT r FROM hot"):
            out |= set(np.frombuffer(r, np.int32).tolist())
    return out


def in_recent(db, rowid: int) -> int:
    return db.execute("SELECT count(*) FROM recent_docsize WHERE id = ?", (rowid,)).fetchone()[0]


def n_entries(e: Env, key: str) -> int:
    return e.store.db.execute("SELECT count(*) FROM hot WHERE word = ?", (key,)).fetchone()[0]


def rowid_of(e: Env, id: str) -> int:
    with e.store.lock:
        return e.store.db.execute("SELECT rowid FROM pages WHERE id = ?", (id,)).fetchone()[0]


@pytest.mark.parametrize("how", ["drop", "private"])
@NUMPY_PATH
def test_a_forgotten_or_private_page_leaves_recent_at_once_and_every_blob_at_compaction(env, how):
    e = env(synthetic())
    e.write("p010", "T", "common alpha changed")  # in recent now
    e.sync()
    e.warm("common*", "alpha*")
    e.write("p011", "T", "common alpha changed again")
    e.sync()
    rid = rowid_of(e, "p011")
    with e.store.lock:
        db = e.store.db
        assert in_recent(db, rid) == 1
    assert rid in blob_rows(e)
    if how == "drop":
        e.drop("p011")
    else:
        e.write("p011", "T", "common alpha", private=True)
    e.sync()
    with e.store.lock:
        assert in_recent(db, rid) == 0
        assert db.execute("SELECT count(*) FROM recent_data").fetchone()[0] >= 0
    e.hot.compact()
    assert rid not in blob_rows(e)
    same_as_fts5(e, "common alpha", False)
    same_as_fts5(e, "common alpha", True)


@pytest.mark.parametrize("how", ["drop", "private"])
@NUMPY_PATH
def test_scrub_rewrites_the_entries_that_hold_the_rowid_before_the_checkpoint(env, how):
    e = env(synthetic())
    e.warm("common*", "alpha*")
    rid = rowid_of(e, "p004")
    assert rid in blob_rows(e)
    if how == "drop":
        e.drop("p004")
    else:
        e.write("p004", "T", "common", private=True)
    e.sync()  # a page turned private scrubs in its own sync; a drop is scrubbed by forget
    e.store.scrub()
    assert rid not in blob_rows(e)  # no compaction ran
    with e.store.lock:
        d = np.frombuffer(e.store.db.execute("SELECT d FROM hot_dl").fetchone()[0], np.uint32)
    assert rid >= len(d) or d[rid] == 0
    same_as_fts5(e, "common alpha", False)
    same_as_fts5(e, "alpha", True)


@NUMPY_PATH
def test_scrub_leaves_no_trace_of_a_dropped_page_in_the_file_or_its_wal(env):
    e = env(
        {
            **synthetic(),
            "px1": ("Secret", "zebrafish zebrafish quokka"),
            "px2": ("Secret", "zebrafish quokka"),
            "px3": ("Secret", "zebrafish"),
        }
    )
    e.warm("zebrafish*")
    with e.store.lock:
        assert n_entries(e, "zebrafish*") == 1
    for i in ("px1", "px2", "px3"):
        e.drop(i)
    e.sync()
    e.store.scrub()
    with e.store.lock:
        assert n_entries(e, "zebrafish*") == 0
    e.store.release()
    for f in (e.root / ".keepfold").glob("index.db*"):
        assert b"zebrafish" not in f.read_bytes(), f.name


@NUMPY_PATH
def test_verify_forgotten_reports_the_hot_and_recent_tables(env, tmp_path):
    e = env({**synthetic(), "px1": ("T", "zebrafish quokka"), "px2": ("T", "zebrafish quokka")})
    e.warm("zebrafish*")
    e.write("px3", "T", "zebrafish quokka")  # a change after arming: in recent
    e.sync()
    e.store.release()  # the file is free to copy
    home = tmp_path / "vhome"
    home.mkdir()
    rep = verify_forgotten.verify(e.root, "zebrafish", home)
    tables = {t["table"] for t in rep["index_terms"]}
    assert {"hot", "recent", "fts"} <= tables, tables
    assert rep["exit"] == 1


# ---- the folds rebuild ---------------------------------------------------------------------------

NEW = "new-fold-code"


@pytest.fixture
def folds(env, monkeypatch):
    """A synced 40-page vault with entries, its folds stamp then changed and the store opened under
    the batched path (LAZY_ABOVE 10, batches of 7): `_fold_on`, old tables serving."""
    e = env(synthetic(40))
    e.warm("common*", "alpha*")
    e.store.release()
    monkeypatch.setattr(index_store, "BATCH", 7)
    monkeypatch.setattr(index_cols, "FOLDS", NEW)
    monkeypatch.setattr(index_store, "LAZY_ABOVE", 10)
    e.store.db  # noqa: B018  (the open sees the new stamp)
    assert e.store._fold_on
    return e


def test_while_a_batched_rebuild_runs_the_old_tables_serve_exactly(folds):
    e = folds
    for text in ("common", "alpha", "common alpha"):
        same_as_fts5(e, text, False)
    e.write("p001", "T", "alpha alpha common during")  # written to both sets, logged for the old
    e.write("p950", "New", "alpha common during")
    e.sync()
    assert e.store._fold_batch()  # one batch of the walk: the old tables still serve
    for text in ("common", "alpha", "common alpha", "during"):
        same_as_fts5(e, text, False)
        same_as_fts5(e, text, True)


def test_the_swap_leaves_no_stale_entry_and_the_log_disarmed(folds):
    e = folds
    e.write("p001", "T", "alpha alpha common during")
    e.sync()
    while e.store._fold_step(threading.Event(), 60.0):
        pass
    with e.store.lock:
        db = e.store.db
        assert db.execute("SELECT v FROM meta WHERE k = 'folds'").fetchone()[0] == NEW
        for t in ("hot", "hot_dl", "hot_chg"):
            assert db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0, t
        assert db.execute("SELECT count(*) FROM recent_docsize").fetchone()[0] == 0
        assert db.execute("SELECT v FROM meta WHERE k = 'hot_on'").fetchone()[0] == "0"
    e.write("p002", "T", "again common")  # not logged: the tables are disarmed
    e.sync()
    assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0
    for text in ("common", "alpha", "common alpha"):
        same_as_fts5(e, text, False)


def test_a_build_does_not_start_while_a_batched_rebuild_runs(folds):
    e = folds
    assert e.hot.build("beta*") == "skip"


def test_the_blocking_rebuilds_clear_the_hot_tables(env):
    e = env(synthetic())
    e.warm("common*")
    e.store.rebuild("folds")
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot").fetchone()[0] == 0
    e.warm("common*")
    e.store.rebuild("fts")
    with e.store.lock:
        assert e.store.db.execute("SELECT count(*) FROM hot").fetchone()[0] == 0
    same_as_fts5(e, "common", False)


# ---- a file made before the tables ---------------------------------------------------------------


def test_a_store_made_before_the_tables_gets_them_at_open(tmp_path):
    root = tmp_path / "old"
    shutil.copytree(FIXTURES / "vault_mini", root)
    v = Vault(root)
    st = IndexStore(v)
    st.sync(Catalog.load(v))
    st.release()
    con = sqlite3.connect(root / ".keepfold" / "index.db")
    for t in ("hot", "hot_dl", "hot_chg", "recent"):
        con.execute(f"DROP TABLE {t}")
    con.execute("DELETE FROM meta WHERE k = 'hot'")
    con.commit()
    con.close()
    st = IndexStore(v)
    assert {"hot", "hot_dl", "hot_chg", "recent"} <= {
        r[0] for r in st.db.execute("SELECT name FROM sqlite_master")
    }
    st.release()


# ---- the property: random vaults, random histories, random queries -------------------------------

TEXT = st.lists(st.sampled_from(VOCAB), max_size=24).map(" ".join)
OPS = st.one_of(
    st.tuples(st.just("add"), TEXT, TEXT),
    st.tuples(st.just("change"), st.integers(0, 60), TEXT, TEXT),
    st.tuples(st.just("forget"), st.integers(0, 60)),
    st.tuples(st.just("private"), st.integers(0, 60)),
    st.tuples(st.just("warm"), st.sampled_from(QWORDS), st.sampled_from([True, True, False])),
    st.tuples(st.just("compact")),
    st.tuples(st.just("scrub")),
    st.tuples(
        st.just("query"), st.lists(st.sampled_from(QWORDS), min_size=1, max_size=4), st.booleans()
    ),
)


@settings(
    max_examples=EXAMPLES, deadline=None, derandomize=False, suppress_health_check=list(HealthCheck)
)
@given(
    initial=st.lists(st.tuples(TEXT, TEXT), min_size=3, max_size=25),
    warm=st.lists(st.sampled_from(VOCAB[:6] + PREFIXES[:3]), max_size=4),
    ops=st.lists(OPS, max_size=16),
)
def test_exact_against_fts5_through_random_histories(initial, warm, ops, used):
    hits = used["hit"]
    base = Path(tempfile.mkdtemp(prefix="hotprop-", dir=os.environ.get("TMP")))
    e = Env(base)
    try:
        live: list[str] = []
        nxt = 0

        def new_id() -> str:
            nonlocal nxt
            nxt += 1
            return f"q{nxt:03d}"

        for t, b in initial:
            i = new_id()
            e.write(i, t, b)
            live.append(i)
        e.sync()
        e.warm(*(hot.key_of(w, True) for w in warm))  # entries before the history, as well as in it
        for op in ops:
            kind = op[0]
            if kind == "add":
                i = new_id()
                e.write(i, op[1], op[2])
                live.append(i)
            elif kind == "change" and live:
                e.write(live[op[1] % len(live)], op[2], op[3])
            elif kind == "forget" and live:
                e.drop(live.pop(op[1] % len(live)))
            elif kind == "private" and live:
                e.write(live.pop(op[1] % len(live)), "hidden", "alpha common", private=True)
            elif kind == "warm":
                e.warm(hot.key_of(op[1], op[2]))
            elif kind == "compact":
                e.sync()
                e.hot.compact()
            elif kind == "scrub":
                e.sync()
                e.store.scrub()
                gone = {
                    r
                    for (r,) in e.store.db.execute(
                        "SELECT DISTINCT pid FROM hot_chg h WHERE NOT EXISTS (SELECT 1 FROM pages "
                        "p "
                        "WHERE p.rowid = h.pid AND p.state = 0)"
                    )
                }
                assert not gone & blob_rows(e)
            elif kind == "query":
                e.sync()
                same_as_fts5(e, " ".join(op[1]), op[2])
            if kind in ("add", "change", "forget", "private"):
                e.sync()
                if kind in ("forget", "private"):  # at once: no row of it in `recent`
                    with e.store.lock:
                        n = e.store.db.execute(
                            "SELECT count(*) FROM recent_docsize WHERE id NOT IN "
                            "(SELECT rowid FROM pages WHERE state = 0)"
                        ).fetchone()[0]
                    assert n == 0
        for w in (*VOCAB[:6], "alp", "മല", "हि"):
            same_as_fts5(e, w, False)
            same_as_fts5(e, w + " beta", False)
            same_as_fts5(e, f"{w} gamma", True)
        e.hot.compact()
        with e.store.lock:
            assert e.store.db.execute("SELECT count(*) FROM hot_chg").fetchone()[0] == 0
            gone = {r for (r,) in e.store.db.execute("SELECT rowid FROM pages WHERE state <> 0")}
        assert not gone & blob_rows(e)
        for w in (*VOCAB[:6], "alp"):
            same_as_fts5(e, w, False)
            same_as_fts5(e, f"{w} omega", True)
        event(f"numpy answered {min(used['hit'] - hits, 9)} queries")
    finally:
        e.close()
        shutil.rmtree(base, ignore_errors=True)


# ---- a query no hot word can answer costs no snapshot or vocabulary walk ------------------------


@pytest.fixture
def counted(monkeypatch):
    """How often `scores` opened a snapshot and asked the vocabulary for a word's page count."""
    seen = {"snapshots": 0, "est_df": 0}
    real_snap, real_est = hot.Hot._snapshot, hot.est_df

    def snap(self):
        seen["snapshots"] += 1
        return real_snap(self)

    def est(con, word, prefix):
        seen["est_df"] += 1
        return real_est(con, word, prefix)

    monkeypatch.setattr(hot.Hot, "_snapshot", snap)
    monkeypatch.setattr(hot, "est_df", est)
    return seen


@NUMPY_PATH
def test_a_miss_on_small_words_pays_the_vocabulary_once(env, monkeypatch, counted):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))  # unique3* and unique1*: 11 pages
    e = env(synthetic())
    for _ in range(5):
        same_as_fts5(e, "unique3 unique1", False)
    first = dict(counted)
    for _ in range(5):
        same_as_fts5(e, "unique3 unique1", False)
    assert counted == first and counted["est_df"] == 2, counted
    e.write("p001", "Changed", "unique3 unique1")  # a write is one generation: still small
    e.sync()
    same_as_fts5(e, "unique3 unique1", False)
    assert counted["est_df"] == 2 and counted == first, counted


@NUMPY_PATH
def test_a_small_word_that_grows_past_the_threshold_is_still_queued(env, monkeypatch, counted):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    same_as_fts5(e, "unique3 unique1", False)
    assert e.hot._want == {}
    for i in range(10):  # 11 + 10 pages: the memo's growth bound reaches the threshold
        e.write(f"q{i:03d}", "New", f"unique3{i} words")
        e.sync()
    same_as_fts5(e, "unique3 unique1", False)
    assert "unique3*" in e.hot._want and e.hot._want["unique3*"] >= 20, e.hot._want


@NUMPY_PATH
def test_a_word_that_cannot_be_an_entry_asks_for_no_snapshot(env, monkeypatch, counted):
    monkeypatch.setattr(hot, "F_MAX", 3)
    e = env({f"w{i}": ("T", "word " * 5) for i in range(10)})
    e.warm("word*")
    assert "word*" in e.hot._never
    same_as_fts5(e, "word", False)
    n = dict(counted)
    same_as_fts5(e, "word", False)
    assert counted == n


# ---- seeds: the frequent words are built before a query asks --------------------------------


def built(e: Env) -> set[str]:
    with e.store.lock:
        return {r[0] for r in e.store.db.execute("SELECT word FROM hot")}


@NUMPY_PATH
def test_the_idle_step_builds_the_frequent_words_before_a_query_asks(env, monkeypatch, used):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    stop = threading.Event()
    assert not e.hot.step(stop) and built(e) == set()  # a step takes no seed unless it is asked to
    while e.hot.step(stop, seed=True):
        pass
    have = built(e)
    assert {"common*", "alpha*", "beta*"} <= have
    assert not any(k.startswith("unique") for k in have)  # under the threshold: no entry
    assert e.hot._want == {}  # nothing was queued by a query
    same_as_fts5(e, "common alpha", False)
    assert used["hit"] and not used["none"]  # the first query already took the numpy path
    assert e.hot._want == {}


@NUMPY_PATH
def test_a_seed_pass_runs_once_and_skips_the_words_that_have_an_entry(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    e.warm("common*")
    stop = threading.Event()
    e.hot.step(stop, seed=True)
    assert "common*" not in e.hot._seeds and e.hot._seeded
    while e.hot.step(stop, seed=True):
        pass
    before = built(e)
    assert not e.hot.step(stop, seed=True) and built(e) == before and e.hot._seeds == []


@NUMPY_PATH
def test_the_seed_words_and_bytes_are_bounded(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    monkeypatch.setattr(hot, "SEED_WORDS", 1)
    assert len(e.hot._plan_seeds()) == 1
    monkeypatch.setattr(hot, "SEED_WORDS", 512)
    monkeypatch.setattr(hot, "SEED_BYTES", 6 * 60 * 2)  # room for two words of 60 pages
    assert len(e.hot._plan_seeds()) == 2


@NUMPY_PATH
def test_a_cleared_store_plans_its_seeds_again(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    e.hot.step(threading.Event(), seed=True)
    assert e.hot._seeded
    with e.store.lock, e.store._tx():
        e.hot.clear()
    assert not e.hot._seeded and e.hot._seeds == []


@NUMPY_PATH
def test_a_step_before_the_rows_are_loaded_keeps_the_seed_pass_for_later(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    stop = threading.Event()
    e.store.rows()
    e.store._rows = None  # the scan thread's first step after a first build: no query loaded them
    e.hot.step(stop, seed=True)
    assert not e.hot._seeded and e.hot._seeds == []
    e.store.rows()
    while e.hot.step(stop, seed=True):
        pass
    assert e.hot._seeded and {"common*", "alpha*"} <= built(e)


@NUMPY_PATH
def test_a_clear_during_a_seed_build_does_not_break_the_step(env, monkeypatch):
    monkeypatch.setattr(hot, "settings", lambda: (True, 20))
    e = env(synthetic())
    e.store.rows()

    def build_then_clear(self, key, stop=None):
        with e.store.lock, e.store._tx():
            self.clear()  # a folds rebuild on a tool-call thread, mid-build
        return "done"

    monkeypatch.setattr(hot.Hot, "build", build_then_clear)
    assert e.hot.step(threading.Event(), seed=True)  # was: IndexError from pop(0) on []
    assert e.hot._seeds == [] and not e.hot._seeded
