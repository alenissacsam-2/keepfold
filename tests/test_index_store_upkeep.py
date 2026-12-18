"""The persistent index store (`.keepfold/index.db`), part 2: crash safety, the WAL and the
background check, rebuilds when the folds or the format change, where the file may live, and
the perf gate."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import os
import random
import sqlite3
import statistics
import threading
import time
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

from keepfold import index_cols, index_store, tombstone
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.index import SNAPSHOT
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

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

    def count_mine(self, con):
        # the patch is on the class: a store a test of this worker left open may run its own check here
        if self.vault.root == v.root:
            calls.append(1)
        return False  # no damage

    monkeypatch.setattr(IndexStore, "_run_check", count_mine)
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

    def ran_mine(self, con):
        # the patch is on the class: a store a test of this worker left open may run its own check here
        if self.vault.root == v.root:
            ran.set()
        return False

    monkeypatch.setattr(IndexStore, "_run_check", ran_mine)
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


# ---- performance (uv run pytest -m perf tests/test_index_store_upkeep.py) ----------------------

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
