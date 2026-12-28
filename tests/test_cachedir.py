"""The rebuildable caches of a vault in a sync client's folder live on this device
(keepfold.cachedir): the resolver, the setting, the move out of the vault (crash-safe), the
forget sweep, the backup, the doctor and two devices with one vault."""

import hashlib
import json
import os
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from conftest import FakeEmbed, git, note
from test_forget import CANARY, cli, hits

from keepfold import backup, cachedir, index_store, quarantine, semantic, sync_copies, taint
from keepfold.catalog import Catalog
from keepfold.doctor import index_checks
from keepfold.index import Index
from keepfold.index_store import IndexStore
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _fresh():
    cachedir.reset()
    yield
    cachedir.reset()


def setting(value):
    taint.write_config({"index": {"local_cache": value}} if value else {})
    cachedir.reset()


def local(root, home):
    h = hashlib.sha256(os.path.normcase(os.path.realpath(root)).encode()).hexdigest()[:16]
    return home / ".keepfold" / "cache" / h


def vectors_db(path, rows=3):
    Path(path).unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t(a)")
        con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
        con.commit()


def count(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT count(*) FROM t").fetchone()[0]


def pages(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*.md")
        if ".keepfold" not in p.parts and ".git" not in p.parts
    }


@pytest.mark.parametrize(
    "rel, yes",
    [
        ("index.db", True),
        ("index.db-wal", True),
        ("index.db-shm", True),
        ("index.db.bad-1700000000", True),
        ("index-snapshot.json", True),
        ("vectors.db", True),
        ("vectors-embeddinggemma-2.db-wal", True),
        ("vectors.db.damaged-20261201T101010Z", True),
        ("vectors/vectors-x.f32", True),
        ("folds/levels.json", True),
        ("folds/levels-latest.json.z", True),
        ("folds/levels-c000095000.json.z", True),
        ("brain-layout.json", True),
        ("brain-blob.json", True),
        ("brain-memo.json", True),
        ("writes", True),
        ("corrections.json", True),
        ("browse/vectors-private.db", True),
        ("browse/vectors-items-x.db-wal", True),
        ("vectors-v3.npz", False),
        ("browse/store.db", False),
        ("chat-import.sqlite", False),
        ("night.sqlite", False),
        ("intent.json", False),
        ("config.yaml", False),
        ("txn/1/journal", False),
        ("redact-ledger", False),
        ("recall-log.jsonl", False),
        ("indexed.db", False),
    ],
)
def test_what_is_a_cache(rel, yes):
    assert cachedir.is_cache(rel) is yes


@pytest.mark.parametrize(
    "value, got",
    [
        (None, "auto"),
        ("on", "on"),
        ("off", "off"),
        ("auto", "auto"),
        ("maybe", "auto"),
        (3, "auto"),
    ],
)
def test_the_setting_reads_three_values_and_defaults_to_auto(value, got):
    setting(value)
    assert cachedir.setting() == got


def test_auto_outside_a_sync_folder_keeps_the_caches_in_the_vault(root, home):
    Vault(root)
    assert cachedir.at(root, ".keepfold/index.db") == root / ".keepfold" / "index.db"
    assert cachedir.where(root) == ("vault", root / ".keepfold")
    assert not local(root, home).exists()


def test_auto_in_a_sync_folder_keeps_them_on_this_device(tmp_path, home):
    synced = tmp_path / "OneDrive" / "vault"
    synced.mkdir(parents=True)
    Vault(synced)
    assert cachedir.at(synced, ".keepfold/index.db") == local(synced, home) / "index.db"
    assert cachedir.where(synced) == ("local", local(synced, home))


def test_the_detector_for_auto_never_walks_the_vault(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_copies, "find", lambda root: pytest.fail("walked the vault"))
    assert sync_copies.placed_in(tmp_path) is None
    assert sync_copies.placed_in(tmp_path / "Dropbox" / "v") == "Dropbox"


def test_off_wins_in_a_sync_folder_and_on_wins_outside_one(tmp_path, home):
    synced = tmp_path / "Dropbox" / "v"
    plain = tmp_path / "plain"
    synced.mkdir(parents=True)
    plain.mkdir()
    setting("off")
    Vault(synced)
    assert cachedir.where(synced)[0] == "vault"
    setting("on")
    Vault(plain)
    assert cachedir.where(plain) == ("local", local(plain, home))


def test_only_caches_move_owner_state_stays_in_the_vault(root, home):
    setting("on")
    Vault(root)
    for rel in ("events/2026/12/x.jsonl", ".keepfold/intent.json", ".keepfold/txn/1/journal"):
        assert cachedir.at(root, rel) == root / rel
    for rel in (".keepfold/vectors.db", ".keepfold/folds/a", ".keepfold/browse/vectors-private.db"):
        assert cachedir.at(root, rel) == local(root, home) / rel.removeprefix(".keepfold/")


def test_the_choice_is_made_once_a_process(root, home, monkeypatch):
    setting("on")
    Vault(root)
    calls = []
    monkeypatch.setattr(cachedir, "setting", lambda: calls.append(1) or "off")
    Vault(root)
    cachedir.at(root, ".keepfold/index.db")
    assert not calls and cachedir.where(root)[0] == "local"


def test_the_marker_answers_before_any_vault_is_opened(root, home):
    setting("on")
    Vault(root)
    cachedir.reset()  # a new process: the prime hook asks without opening a vault
    assert cachedir.at(root, ".keepfold/index.db") == local(root, home) / "index.db"
    assert cachedir.vault_of(local(root, home) / "vectors.db") == root


def test_a_setting_turned_off_takes_the_marker_away(root, home):
    setting("on")
    Vault(root)
    assert (local(root, home) / cachedir.MARKER).is_file()
    setting("off")
    Vault(root)
    assert not (local(root, home) / cachedir.MARKER).exists()
    assert cachedir.at(root, ".keepfold/index.db") == root / ".keepfold" / "index.db"


def test_the_index_store_opens_its_file_on_this_device(root, home):
    setting("on")
    v = Vault(root)
    store = IndexStore.open(v)
    store.sync(Catalog.load(v))
    store.release()
    assert store.path == local(root, home) / "index.db" and store.path.is_file()
    assert not list((root / ".keepfold").glob("index.db*"))
    assert Index(v, Catalog.load(v)).find("two sum")


# ---- the move ---------------------------------------------------------------------------------


def legacy(root):
    kf = root / ".keepfold"
    kf.mkdir(exist_ok=True)
    (kf / "index.db").write_bytes(b"not worth keeping")
    (kf / "index.db-wal").write_bytes(b"x")
    (kf / "index.db.bad-1").write_bytes(b"x")
    (kf / "index-snapshot.json").write_text("{}")
    (kf / "folds").mkdir(exist_ok=True)
    (kf / "folds" / "a.json").write_text("{}")
    (kf / "vectors").mkdir(exist_ok=True)
    (kf / "vectors" / "vectors-x.f32").write_bytes(b"x")
    (kf / "writes").write_bytes(b"12345678")
    (kf / "brain-layout.json").write_text('{"keep": 1}')
    vectors_db(kf / "vectors.db", 5)
    vectors_db(kf / "vectors-gemma.db", 2)
    (kf / "browse").mkdir(exist_ok=True)
    vectors_db(kf / "browse" / "vectors-private.db", 4)
    (kf / "intent.json").write_text('{"owner": 1}')
    (kf / "chat-import.sqlite").write_bytes(b"owner state")
    return kf


def test_the_first_open_moves_the_caches_and_never_the_notes(root, home):
    kf = legacy(root)
    notes = pages(root)
    setting("on")
    Vault(root)
    here = local(root, home)
    assert count(here / "vectors.db") == 5
    assert count(here / "vectors-gemma.db") == 2
    assert count(here / "browse" / "vectors-private.db") == 4
    assert json.loads((here / "brain-layout.json").read_text()) == {"keep": 1}
    # rebuilt from the pages and vectors.db: deleted, not copied
    for gone in ("index.db", "index-snapshot.json", "folds", "vectors", "writes"):
        assert not (here / gone).exists()
    left = sorted(p.name for p in kf.rglob("*") if p.is_file())
    assert left == ["chat-import.sqlite", "intent.json"]
    assert (kf / "intent.json").read_text() == '{"owner": 1}'
    assert pages(root) == notes
    assert not list(here.rglob("*.tmp"))


def test_a_database_moves_with_what_its_wal_holds(root, home):
    kf = root / ".keepfold"
    kf.mkdir(exist_ok=True)
    con = sqlite3.connect(kf / "vectors.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE t(a)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(7)])
    con.commit()
    assert (kf / "vectors.db-wal").stat().st_size > 0  # the rows are in the WAL only
    wal = (kf / "vectors.db-wal").read_bytes()
    con.close()
    (kf / "vectors.db-wal").write_bytes(wal)  # a sync tool copied the pair as it was
    setting("on")
    Vault(root)
    assert count(local(root, home) / "vectors.db") == 7
    assert not list(kf.glob("vectors.db*"))


def test_a_second_open_finds_nothing_to_move_and_keeps_this_devices_copy(root, home):
    kf = legacy(root)
    setting("on")
    Vault(root)
    vectors_db(local(root, home) / "vectors.db", 9)  # this device grew its own
    vectors_db(kf / "vectors.db", 1)  # another device's copy arrives through the sync
    cachedir.reset()
    setting("on")
    Vault(root)
    assert count(local(root, home) / "vectors.db") == 9
    assert not (kf / "vectors.db").exists()


def test_a_move_that_fails_leaves_the_vault_whole_and_finishes_next_time(root, home, monkeypatch):
    kf = legacy(root)
    notes = pages(root)
    before = (kf / "vectors.db").read_bytes()
    real = os.replace

    def boom(src, dst, *a, **k):
        if Path(dst).name == "vectors.db":
            raise OSError("disk full")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(cachedir.os, "replace", boom)
    setting("on")
    Vault(root)  # opens: a move that fails never stops the vault
    here = local(root, home)
    assert (kf / "vectors.db").read_bytes() == before and count(kf / "vectors.db") == 5
    assert not (here / "vectors.db").exists() and not list(here.rglob("*.tmp"))
    assert (here / "brain-layout.json").is_file()  # the rest still moved
    assert pages(root) == notes
    monkeypatch.setattr(cachedir.os, "replace", real)
    cachedir.reset()
    Vault(root)
    assert count(here / "vectors.db") == 5 and not (kf / "vectors.db").exists()


def test_a_file_the_vault_cannot_delete_stays_and_is_taken_next_time(root, home, monkeypatch):
    kf = legacy(root)
    real = Path.unlink

    def held(self, missing_ok=False):
        if self.name == "brain-layout.json" and self.parent == kf:
            raise PermissionError("in use")
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", held)
    setting("on")
    Vault(root)
    assert (kf / "brain-layout.json").is_file()  # copied, the old one held
    assert (local(root, home) / "brain-layout.json").is_file()
    monkeypatch.setattr(Path, "unlink", real)
    cachedir.reset()
    Vault(root)
    assert not (kf / "brain-layout.json").exists()


def test_a_crash_between_the_copy_and_the_delete_is_finished(root, home):
    kf = legacy(root)
    here = local(root, home)
    here.mkdir(parents=True)
    (here / cachedir.MARKER).write_text(str(root))
    vectors_db(here / "vectors.db", 5)  # the copy landed, the delete never ran
    setting("on")
    Vault(root)
    assert not (kf / "vectors.db").exists() and count(here / "vectors.db") == 5


def test_two_devices_with_one_vault_keep_their_own_caches(root, tmp_path, monkeypatch):
    synced = tmp_path / "OneDrive" / "vault"
    shutil.copytree(root, synced)
    homes = []
    for name in ("pc", "laptop"):
        h = tmp_path / name
        h.mkdir()
        homes.append(h)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls, h=h: h))
        cachedir.reset()
        index_store.release_root(synced)  # one process stands for two computers
        v = Vault(synced)
        store = IndexStore.open(v)
        store.sync(Catalog.load(v))
        store.release()
        assert store.path == local(synced, h) / "index.db" and store.path.is_file()
    assert local(synced, homes[0]) != local(synced, homes[1])
    assert not list((synced / ".keepfold").glob("index.db*"))  # nothing a sync client can copy


# ---- the vault's gate ---------------------------------------------------------------------------


def test_a_vault_writes_into_its_cache_folder_and_nowhere_else_outside(root, home, tmp_path):
    setting("on")
    v = Vault(root)
    ok = local(root, home) / "brain-blob.json"
    v.write_text(ok, '{"a": 1}')
    assert ok.read_text() == '{"a": 1}'
    # a cache is not scanned for secrets, as `.keepfold/` is not
    v.write_text(local(root, home) / "brain-memo.json", "AKIAIOSFODNN7EXAMPLE")
    assert v.remove(ok)
    with pytest.raises(VaultError):
        v.write_text(tmp_path / "elsewhere.txt", "x")
    with pytest.raises(VaultError):
        v.write_text(home / ".keepfold" / "cache" / "other" / "x.json", "x")
    assert not v.wrote_since(0) & {ok}  # nothing outside the vault is committed


# ---- forget, backup, doctor, uninstall -----------------------------------------------------------


def test_forget_takes_the_text_out_of_the_caches_on_this_device(root, home, monkeypatch):
    monkeypatch.setattr("keepfold.forget.entry.GRACE_H", 0)
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    setting("on")
    note(root, "notes/zq.md", f"id: zq\nkind: note\ntitle: Zq {CANARY}\n", f"# Zq\n\n{CANARY}\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "zq")
    v = Vault(root)
    store = IndexStore.open(v)
    store.sync(Catalog.load(v))
    idx = Index(v, Catalog.load(v))
    assert semantic.vectors(idx, FakeEmbed(), 4) is not None
    here = local(root, home)
    v.write_text(cachedir.at(root, ".keepfold/brain-blob.json"), json.dumps({"t": CANARY}))
    (root / ".keepfold" / "brain-memo.json").write_text(json.dumps({"t": CANARY}))  # an old copy
    (root / ".keepfold" / "index-snapshot.json").write_text(json.dumps({"t": CANARY}))
    (here / "index.db.bad-1").write_text(CANARY)
    (here / "vectors.db.damaged-20261201T101010Z").write_text(CANARY)
    folds = here / "folds"
    folds.mkdir(exist_ok=True)
    (folds / "x.json").write_text(CANARY)
    before = hits(root, home.parent / "home")
    assert any("/cache/" in h and "/index.db" in h for h in before), before
    assert any(h.endswith("brain-blob.json") for h in before)
    out = cli("forget", "zq", "--vault", root)
    assert "removed the page" in out
    assert hits(root, home / ".keepfold") == []
    assert not list((root / ".keepfold").glob("index*")) and not list(here.glob("index.db.bad-*"))
    assert not (here / "vectors.db.damaged-20261201T101010Z").exists()


def test_backup_plans_the_relocated_stores_and_leaves_the_index_out(root, home):
    kf = root / ".keepfold"
    kf.mkdir(exist_ok=True)
    setting("on")
    Vault(root)
    here = local(root, home)
    vectors_db(here / "vectors.db", 6)
    vectors_db(here / "vectors-gemma.db", 2)
    (here / "index.db").write_bytes(b"index")
    (here / "brain-blob.json").write_text("{}")
    out = backup.backup(root, home / "zips", private=True)
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {".keepfold/vectors.db", ".keepfold/vectors-gemma.db"} <= names
        assert not any("index.db" in n or "brain-blob" in n for n in names)
        got = z.read(".keepfold/vectors.db")
    snap = home / "snap.db"
    snap.write_bytes(got)
    assert count(snap) == 6  # a restore brings it back into the vault; the next open moves it out


def test_the_doctor_names_where_the_caches_live(root, home):
    rows = index_checks.check_index_store(root)
    assert ("PASS", "Cache location", "in the vault's .keepfold folder", "") in rows
    setting("on")
    rows = index_checks.check_index_store(root)
    row = next(r for r in rows if r[1] == "Cache location")
    assert str(local(root, home)) in row[2] and row[0] == "PASS"


def test_the_doctor_warns_of_a_synced_index_only_when_it_is_in_the_vault(root, tmp_path, home):
    synced = tmp_path / "Dropbox" / "vault"
    shutil.copytree(root, synced)
    setting("off")
    v = Vault(synced)
    store = IndexStore.open(v)
    store.sync(Catalog.load(v))
    store.release()
    assert any("sits in Dropbox" in r[2] for r in index_checks.check_index_store(synced))
    setting("auto")
    assert not any("sits in" in r[2] for r in index_checks.check_index_store(synced))


def test_damaged_copies_in_the_cache_folder_are_found_and_healed_for_their_vault(root, home):
    setting("on")
    Vault(root)
    here = local(root, home)
    (root / ".keepfold").mkdir(exist_ok=True)
    (here / "browse").mkdir(parents=True)
    (here / "vectors.db.damaged-20261201T101010Z").write_text("x")
    (here / "browse" / "vectors-private.db.damaged-20261201T101010Z-wal").write_text("x")
    (root / ".keepfold" / "vectors.db.damaged-20261201T101010Z").write_text("x")
    assert len(quarantine.found(root)) == 3
    vectors_db(here / "vectors.db", 1)
    quarantine.move_aside(here / "vectors.db")  # no vault passed: the marker names it
    assert not (here / "vectors.db").exists()


def test_uninstall_removes_the_cache_folder_with_the_other_app_data(root, home):
    from keepfold import appdata

    setting("on")
    Vault(root)
    vectors_db(local(root, home) / "vectors.db")
    say = []
    stayed = appdata.remove(home / ".keepfold", root, say.append, backups=False)
    assert not stayed and not (home / ".keepfold" / "cache").exists()
    assert (root / "problems").is_dir()  # the vault is never touched


def test_a_temp_file_a_crash_left_in_the_cache_folder_is_swept(root, home):
    setting("on")
    v = Vault(root)
    stale = local(root, home) / ".brain-blob.json.abcd1234.tmp"
    stale.write_text("x")
    assert v.tmp_left(older_than=0) >= 1
    v.sweep_tmp(older_than=0)
    assert not stale.exists()
