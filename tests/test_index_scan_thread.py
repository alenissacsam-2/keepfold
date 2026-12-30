"""F1 (1M profile): above index_store.BG_SCAN_PAGES a thread, not a tool call, scans the page
files for outside edits; below it the call scans as before. Own writes stay visible at once."""

import shutil
import threading
import time
from pathlib import Path

import pytest
from conftest import note

from keepfold import index_store
from keepfold.index_store import IndexStore
from keepfold.mcp_server import Keepfold
from keepfold.tools import engine
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
THREAD = "keepfold-index-scan"


@pytest.fixture
def vault(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    v = Vault(r)
    yield v
    index_store.release_root(r)  # stops the scan thread before the folder goes


@pytest.fixture
def big(monkeypatch):
    """Every vault with a page counts as big."""
    monkeypatch.setattr(index_store, "BG_SCAN_PAGES", 1)


@pytest.fixture
def scans(monkeypatch):
    """The names of the threads that ran a stat scan of the page files."""
    seen: list[str] = []
    real = IndexStore._scan

    def counted(self):
        seen.append(threading.current_thread().name)
        return real(self)

    monkeypatch.setattr(IndexStore, "_scan", counted)
    return seen


def until(check, secs=20.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_above_the_threshold_a_tool_call_never_scans(vault, big, scans):
    core = Keepfold(vault)
    core.index  # noqa: B018  (the build scans: nothing is stored yet)
    assert core.index._store.scanning()
    for _ in range(5):
        core._refresh_index()
        core.index.find("two pointers")
    assert threading.current_thread().name not in scans
    assert until(lambda: THREAD in scans)  # the thread scans, on its own


def test_a_vault_below_the_threshold_still_scans_on_the_call(vault, scans):
    core = Keepfold(vault)
    core.index  # noqa: B018
    assert not core.index._store.scanning()
    core._refresh_index()
    assert threading.current_thread().name in scans and THREAD not in scans


def test_an_outside_edit_shows_after_the_background_scan(vault, big):
    core = Keepfold(vault)
    core.index  # noqa: B018
    path = note(vault.root, "notes/outside.md", "title: Outside\n", "# Outside\n\nzebraword")

    def seen():  # not just the row: `note` creates the file, then writes it, and the thread
        core._refresh_index()  # can stat it in between (an empty page, found by id alone)
        return [h["id"] for h in core.index.find("zebraword")] == ["outside"]

    assert until(seen)
    assert "outside" in core.index._notes
    path.write_text("---\ntitle: Outside\n---\n# Outside\n\nokapiword and more\n", encoding="utf-8")
    assert until(lambda: core._refresh_index() or core.index.find("okapiword"))
    assert not core.index.find("zebraword")
    path.unlink()
    assert until(lambda: core._refresh_index() or "outside" not in core.index._notes)


def test_an_own_write_is_visible_at_once(vault, big, monkeypatch):
    monkeypatch.setattr(engine, "RESCAN_S", 600.0)  # the thread's next scan is far off
    core = Keepfold(vault)
    core.index  # noqa: B018
    assert core.index._store.scanning()
    vault.create_note("note", "inside", {"title": "Inside"}, "# Inside\n\nquokkaword\n")
    core._refresh_index()
    assert [h["id"] for h in core.index.find("quokkaword")] == ["inside"]


def test_a_start_on_a_finished_big_store_answers_before_any_scan(vault, big, scans):
    first = Keepfold(vault)
    first.index  # noqa: B018
    assert until(lambda: THREAD in scans)  # the finished store's first scan
    scans.clear()
    store = first.index._store
    store.stop_scanner(join=True)
    second = Keepfold(vault)
    second.index  # noqa: B018  (its build: no scan on its own thread)
    assert "keepfold-index" not in scans
    assert second.index._notes and second.index._store.scanning()


def test_the_thread_stops_when_the_store_is_released(vault, big):
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    thread = store._scanner[0]
    assert thread.is_alive()
    store.release()
    thread.join(10)
    assert not thread.is_alive() and not store.scanning()


def test_a_still_vault_is_found_level_by_every_scan(vault, big):
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    assert until(lambda: store.scan_gen == 0 and store.scanning())
    for _ in range(3):
        assert store.scan_outside() == 0  # nothing differs, by stat, from what is kept
    assert store.scan_gen == 0


def test_scan_outside_reads_only_what_differs(vault, big, monkeypatch):
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    store.stop_scanner(join=True)
    read = []
    real = IndexStore._read
    monkeypatch.setattr(
        IndexStore, "_read", lambda self, p, k, d: read.append(p.name) or real(self, p, k, d)
    )
    note(vault.root, "notes/a.md", "title: A\n", "# A\n\nfirst")
    assert store.scan_outside() == 1 and read == ["a.md"]
    store.scan_outside()  # the new page's stat is racy: its hash is looked at again, no parse
    assert read == ["a.md"]
    time.sleep(2.2)  # past the racy window: the next look confirms the row
    store.scan_outside()
    read.clear()
    assert store.scan_outside() == 0 and read == []
    (vault.root / "notes" / "a.md").unlink()
    assert store.scan_outside() == 1 and "a" not in core.index._notes


def test_a_released_store_is_not_made_again_by_the_thread(vault, big, monkeypatch, caplog):
    inside, go = threading.Event(), threading.Event()
    real = IndexStore._scan

    def slow(self):  # the thread is in its listing when the file goes
        if threading.current_thread().name == THREAD:
            inside.set()
            go.wait(10)
        return real(self)

    monkeypatch.setattr(IndexStore, "_scan", slow)
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    thread = store._scanner[0]
    assert inside.wait(10)
    db = store.path
    store.release()  # a forget, a rebuild or a quarantine takes the file next
    for ext in ("", "-wal", "-shm"):
        db.with_name(db.name + ext).unlink(missing_ok=True)
    go.set()
    thread.join(10)
    assert not thread.is_alive() and not store.scanning()
    assert not db.exists() and not store.is_open()
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


def test_the_unconfirmed_read_never_creates_the_file_or_opens_a_released_store(vault, big):
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    store.release()
    for ext in ("", "-wal", "-shm"):
        store.path.with_name(store.path.name + ext).unlink(missing_ok=True)
    assert store._unconfirmed() == set()
    assert not store.path.exists() and not store.is_open()
    stopped = threading.Event()
    stopped.set()
    assert store._unconfirmed(stopped) == set() and not store.path.exists()


def test_a_call_does_not_take_the_lock_while_the_thread_runs(vault, big):
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    assert store.scanning()
    taken = threading.Event()
    held = threading.Event()

    def hold():
        with store.lock:
            held.set()
            taken.wait(10)

    th = threading.Thread(target=hold, daemon=True)  # another thread, in the middle of a scan
    th.start()
    held.wait(5)
    start = time.monotonic()
    store.start_scanner(1.0)  # must return at once, not wait for the lock
    assert time.monotonic() - start < 1.0
    taken.set()
    th.join(5)


def test_a_write_between_the_scans_own_steps_is_not_lost(vault, big, monkeypatch):
    """The thread's scan lists the files, then syncs: a page this process writes after the
    listing is marked dirty, and the scan's outside sync (which lists nothing of it) must leave
    the mark for the next sync, not take it and drop it."""
    monkeypatch.setattr(engine, "RESCAN_S", 600.0)
    wrote = threading.Event()
    real = IndexStore.sync

    def sync(self, catalog, paths=None, outside=None):
        out = real(self, catalog, paths, outside)
        if threading.current_thread().name == THREAD and paths is not None and not wrote.is_set():
            # the own-writes step is done, the outside sync is next: its listing is older
            vault.create_note("note", "inside", {"title": "Inside"}, "# Inside\n\nquokkaword\n")
            wrote.set()
        return out

    monkeypatch.setattr(IndexStore, "sync", sync)
    core = Keepfold(vault)
    core.index  # noqa: B018
    assert wrote.wait(20)
    with core.index._store.lock:  # the thread holds it from its first step to its last
        pass
    core._refresh_index()
    assert [h["id"] for h in core.index.find("quokkaword")] == ["inside"]


def test_a_scan_finds_the_edits_without_building_the_path_maps(vault, big):
    """The first scan of a 1M store held the lock for `files()` (three maps of every page's Path,
    8 s at 200,000 pages): the scan reads the table's stat by rel instead."""
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    store.stop_scanner(join=True)  # this test scans by hand
    page = note(vault.root, "notes/outside.md", "title: Outside\n", "# Outside\n\nzebraword")
    assert store.scan_outside() == 1
    page.write_text("---\ntitle: Outside\n---\n# Outside\n\nokapiword and more\n", encoding="utf-8")
    assert store.scan_outside() == 1
    page.unlink()
    assert store.scan_outside() == 1 and store.scan_outside() == 0
    assert store._id_of_path is None  # nothing above asked for the maps
    assert core.index._ids  # a reader that does ask still gets them, level with the table
    assert "outside" not in core.index._notes


def test_a_scan_does_not_hold_the_lock_while_it_reads_the_stats(vault, big, monkeypatch):
    """Every scan reads the table's stat of every page (3 to 5 s at 1,000,000 rows): that read
    runs on a connection of its own, so a tool call is not made to wait for it."""
    core = Keepfold(vault)
    core.index  # noqa: B018
    store = core.index._store
    store.stop_scanner(join=True)  # this test scans by hand
    got: list[bool] = []

    def probe():
        got.append(store.lock.acquire(timeout=2))
        if got[-1]:
            store.lock.release()

    real = IndexStore.stat_by_rel

    def probed(self, rels=None):
        if rels is None:  # the full read: a tool call's `with store.lock` meanwhile
            th = threading.Thread(target=probe)
            th.start()
            th.join()
        return real(self, rels)

    monkeypatch.setattr(IndexStore, "stat_by_rel", probed)
    note(vault.root, "notes/a.md", "title: A\n", "# A\n\nfirst")
    assert store.scan_outside() == 1 and got == [True]
    assert "a" in core.index._notes  # the page made after the read was still found
