"""This computer's own state (keepfold.localstate): the resolver, the pointer, the one SQLite
opener, the copy lists forget and doctor use, and the places that open the five stores."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from conftest import _vault, git, note

from keepfold import localstate, localstate_move
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

REL = ".keepfold/night.sqlite"
CHAT = ".keepfold/browse/chat/01ABC.jsonl"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    (r / ".keepfold").mkdir(parents=True)
    return r


def go_local(root, name="V1-abc"):
    """A hand-made `local` pointer and its folder (what the mover will leave)."""
    d = localstate.base() / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "owner.json").write_text(
        json.dumps({"v": 1, "root": str(root), "vault_id": "V1"}), encoding="utf-8"
    )
    localstate.write_ptr(root, loc="local", dir=name)
    return d


def test_is_state():
    for rel in (
        "browse/store.db",
        "browse/store.db-wal",
        "chat-import.sqlite-shm",
        "night.sqlite.damaged-20260101T000000Z",
        "recall-log.jsonl",
        "browse/chat",
        "browse/chat/01ABC.jsonl",
    ):
        assert localstate.is_state(rel), rel
    for rel in (
        "index.db",
        "xray.jsonl",
        "browse/state.json",
        "browse/lock",
        "chat-import.lock",
        "browse/vectors-x.db",
    ):
        assert not localstate.is_state(rel), rel


def test_root_hash_is_cachedirs_expression(root):
    key = os.path.normcase(os.path.realpath(root))
    assert localstate.root_hash(root) == hashlib.sha256(key.encode()).hexdigest()[:12]
    assert localstate.ptr_path(root) == (
        Path.home() / ".keepfold" / "state-ptr" / f"{localstate.root_hash(root)}.json"
    )


def test_at_without_pointer_is_vault_path(root, home):
    for rel in (
        REL,
        ".keepfold/browse/store.db",
        ".keepfold/chat-import.sqlite",
        ".keepfold/recall-log.jsonl",
        CHAT,
        ".keepfold/xray.jsonl",
        "notes/a.md",
    ):
        assert localstate.at(root, rel) == root / rel
    assert localstate.state_dir(root) is None
    assert localstate.where(root) == ("vault", root / ".keepfold")
    assert not (home / ".keepfold").exists()  # at() has no side effects


def test_at_local_mirrors_layout(root):
    d = go_local(root)
    assert localstate.state_dir(root) == d
    assert localstate.at(root, CHAT) == d / "browse" / "chat" / "01ABC.jsonl"
    assert localstate.at(root, REL) == d / "night.sqlite"
    assert localstate.at(root, ".keepfold/browse/chat") == d / "browse" / "chat"
    # what is not this device's own state stays where it was
    assert localstate.at(root, ".keepfold/xray.jsonl") == root / ".keepfold" / "xray.jsonl"
    assert localstate.at(root, ".keepfold/browse/lock") == root / ".keepfold" / "browse" / "lock"
    assert localstate.at(root, ".keepfold/index.db") == root / ".keepfold" / "index.db"
    assert localstate.where(root) == ("local", d)


def test_at_migrating_reads_old_path(root):
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=os.getpid())
    assert localstate.at(root, REL) == root / REL
    assert localstate.state_dir(root) is None
    assert localstate.where(root)[0] == "migrating"


def test_a_pointer_dir_that_is_not_one_name_is_ignored(root, tmp_path):
    for bad in ("../elsewhere", "a/b", "..", "", "a\\b", 7):
        localstate.write_ptr(root, loc="local", dir=bad)
        assert localstate.at(root, REL) == root / REL, bad


def test_write_ptr_bumps_gen_and_starts_from_scratch(root):
    first = localstate.write_ptr(root, loc="migrating", dir="D", mover_pid=5, why="x")
    assert first["gen"] == 1 and first["v"] == 1
    assert first["root"] == os.path.realpath(root)
    second = localstate.write_ptr(root, loc="vault", gen=99)
    assert second["gen"] == 2 and second["dir"] is None and second["why"] is None
    assert localstate.read_ptr(root) == second


def test_unreadable_pointer_means_none(root):
    p = localstate.ptr_path(root)
    p.parent.mkdir(parents=True)
    p.write_text("{not json", encoding="utf-8")
    assert localstate.read_ptr(root) is None
    p.write_text("[1]", encoding="utf-8")
    assert localstate.read_ptr(root) is None
    assert localstate.at(root, REL) == root / REL


def test_pointer_cache_sees_rewrite(root):
    """A rewrite of the same size (atomic.replace: a new inode) is seen on the next ask."""
    go_local(root, "V1-aaa")
    a = localstate.at(root, REL)
    p = localstate.ptr_path(root)
    size = p.stat().st_size
    localstate.write_ptr(root, loc="local", dir="V1-bbb")
    assert p.stat().st_size == size
    assert localstate.at(root, REL) != a
    p.unlink()
    assert localstate.read_ptr(root) is None
    assert localstate.at(root, REL) == root / REL


def test_pointer_read_parses_only_after_a_change(root, monkeypatch):
    go_local(root)
    localstate.read_ptr(root)
    calls = []
    real = json.loads
    monkeypatch.setattr(json, "loads", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(5):
        localstate.read_ptr(root)
    assert calls == []


def test_connect_opens_the_vault_path_without_a_pointer(root):
    with closing(localstate.connect(root, REL)) as con:
        con.execute("CREATE TABLE t(a)")
        con.commit()
    assert (root / REL).is_file()


def test_connect_opens_in_the_local_dir(root):
    d = go_local(root)
    with closing(localstate.connect(root, ".keepfold/browse/store.db", timeout=5)) as con:
        con.execute("CREATE TABLE t(a)")
        con.commit()
    assert (d / "browse" / "store.db").is_file()
    assert not (root / ".keepfold" / "browse").exists()


def test_connect_waits_then_busy(root, monkeypatch):
    monkeypatch.setattr(localstate, "WAIT_S", 0.2)
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=os.getpid())
    with pytest.raises(VaultError) as e:
        localstate.connect(root, REL)
    assert e.value.code == "busy"
    assert not (root / REL).exists()  # it never opened anything


def test_connect_goes_on_when_the_move_ends(root, monkeypatch):
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=os.getpid())
    seen = []

    def flip(s):  # the mover's flip, during the first wait
        seen.append(s)
        go_local(root)

    monkeypatch.setattr(localstate.time, "sleep", flip)
    with closing(localstate.connect(root, REL)):
        pass
    assert len(seen) == 1 and (localstate.base() / "V1-abc" / "night.sqlite").is_file()
    assert not (root / REL).exists()


def test_connect_dead_mover_recovers(root, monkeypatch):
    dead = 2**31 - 5  # no such process
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=dead)
    calls = []

    def recover(r):  # the real one rolls back
        calls.append(r)
        localstate.write_ptr(r, loc="vault", why="rolled back")

    monkeypatch.setattr(localstate_move, "recover", recover)  # the mover's own tests cover it
    monkeypatch.setattr(localstate.time, "sleep", lambda s: None)
    with closing(localstate.connect(root, REL)) as con:
        con.execute("CREATE TABLE t(a)")
    assert calls == [root]
    assert localstate.read_ptr(root)["loc"] == "vault"
    assert (root / REL).is_file()  # the old path


def test_connect_recovers_whatever_the_pid_says(root, monkeypatch):
    """A reused pid looks alive: after RECOVER_AFTER_S `recover` is tried anyway."""
    monkeypatch.setattr(localstate, "RECOVER_AFTER_S", 0.1)
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=os.getpid())
    calls = []

    def recover(r):
        calls.append(r)
        localstate.write_ptr(r, loc="vault", why="rolled back")

    monkeypatch.setattr(localstate_move, "recover", recover)
    with closing(localstate.connect(root, REL)):
        pass
    assert calls == [root] and localstate.read_ptr(root)["loc"] == "vault"


def test_connect_dead_mover_that_cannot_be_recovered_ends_busy(root, monkeypatch):
    monkeypatch.setattr(localstate, "WAIT_S", 0.2)
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=2**31 - 5)
    calls = []
    # a live mover holds the lock: `recover` does nothing
    monkeypatch.setattr(localstate_move, "recover", lambda r: calls.append(r))
    with pytest.raises(VaultError) as e:
        localstate.connect(root, REL)
    assert e.value.code == "busy" and len(calls) == 1


def test_connect_revalidates_gen(root, monkeypatch):
    """The pointer changes after the open, before the check: the first connection is closed
    and the second is opened at the new path."""
    d = go_local(root, "V1-new")
    localstate.ptr_path(root).unlink()  # no pointer yet: the first open is at the old path
    opened = []
    real = sqlite3.connect

    def racing(p, **k):
        con = real(p, **k)
        opened.append(Path(p))
        if len(opened) == 1:
            localstate.write_ptr(root, loc="local", dir=d.name)  # the mover flips as we open
        return con

    monkeypatch.setattr(sqlite3, "connect", racing)
    with closing(localstate.connect(root, REL)) as con:
        con.execute("CREATE TABLE t(a)")
    assert opened == [root / REL, d / "night.sqlite"]


def test_dirs_all_at_and_vault_of(root, tmp_path):
    assert localstate.dirs(root) == [] and localstate.all_at(root, REL) == []
    mine = go_local(root, "V1-mine")
    orphan = localstate.base() / "V1-gone"  # same vault_id, another root: a restored copy
    stranger = localstate.base() / "V9-else"
    by_root = localstate.base() / "V2-byroot"
    for d, o in (
        (orphan, {"root": str(tmp_path / "old"), "vault_id": "V1"}),
        (stranger, {"root": str(tmp_path / "other"), "vault_id": "V9"}),
        (by_root, {"root": str(root), "vault_id": "V2"}),
    ):
        d.mkdir()
        (d / "owner.json").write_text(json.dumps(o), encoding="utf-8")
    (localstate.base() / "live").mkdir()  # the announce registry holds no owner.json
    # the stamp names the vault id, so `orphan` belongs to it too
    (root / ".keepfold" / "format.json").write_text(
        json.dumps({"format": 2, "vault_id": "V1"}), encoding="utf-8"
    )
    assert localstate.dirs(root) == [mine, orphan, by_root]
    # every copy of a store that exists: where it is now, the old path, the orphans'
    for p in (
        mine / "night.sqlite",
        root / REL,
        orphan / "night.sqlite",
        stranger / "night.sqlite",
    ):
        p.write_text("x", encoding="utf-8")
    assert localstate.all_at(root, REL) == [
        mine / "night.sqlite",
        root / REL,
        orphan / "night.sqlite",
    ]
    assert localstate.vault_of(mine / "night.sqlite") == root
    assert localstate.vault_of(root / REL) is None
    assert localstate.vault_of(tmp_path / "nowhere" / "a") is None


def test_never_real_home(root, home):
    """Every path the module returns is under the patched home, never the real one."""
    d = go_local(root)
    out = [
        localstate.ptr_path(root),
        localstate.base(),
        localstate.state_dir(root),
        localstate.at(root, REL),
        localstate.at(root, CHAT),
        *localstate.dirs(root),
        localstate.where(root)[1],
    ]
    assert d in out
    for p in out:
        assert home in p.parents or p == home, p


# ---- the places that open the five stores ------------------------------------------------------

CANARY = "zqcanary9x"
ULIDS = ("01ARZ3NDEKTSV4RRFFQ69G5FAV", "01BX5ZZKBKACTAV9WEVGEMMVRZ")


@pytest.fixture
def vroot(tmp_path):
    """The vault_mini vault of the other tests (`root` here is a bare folder)."""
    return _vault(tmp_path, commit=True, contract=True)


def make_stores(root, text="hello"):
    """Every one of the five stores, through the code that opens them: what is written where
    the pointer says. Returns the chat id."""
    from keepfold import logwriter, recall_log
    from keepfold.browse.store import database
    from keepfold.chat import storage
    from keepfold.chat_import.transcripts import State
    from keepfold.night.ledger import Ledger

    v = Vault(root)
    with closing(database.connect(v)) as con:
        con.execute("INSERT INTO meta VALUES ('t', ?)", (text,))
        con.commit()
    with closing(State(v)) as st:
        st.db.execute("INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": text}),))
        st.db.commit()
    with closing(Ledger(v)) as led:
        led.put("extract", "some-page", "done")
    recall_log.log_recall(v, "keepfold_recall", text, ["some-page"])
    assert logwriter.flush(v)
    cid = ULIDS[0]
    storage._save(v, cid, [{"role": "user", "text": text}], True)
    return cid


def test_vault_contained_allows_state_dir(vroot, tmp_path):
    d = go_local(vroot)
    v = Vault(vroot)
    f = d / "recall-log.jsonl"
    v.write_text(f, "AKIAIOSFODNN7EXAMPLE\n")  # no secret scan there, as in `.keepfold/`
    assert f.read_text(encoding="utf-8") == "AKIAIOSFODNN7EXAMPLE\n"
    assert v.state_folder() == d.resolve()
    assert v.remove(f)
    with pytest.raises(VaultError):
        v.write_text(tmp_path / "elsewhere.txt", "x")
    with pytest.raises(VaultError):  # another folder of local-state is not this vault's
        v.write_text(localstate.base() / "V9-other" / "x.json", "x")
    assert not v.wrote_since(0) & {f}  # nothing outside the vault is committed
    # a stale temp file in it is swept with the others
    stale = d / ".recall-log.jsonl.abcd1234.tmp"
    stale.write_text("x", encoding="utf-8")
    os.utime(stale, (1, 1))
    assert v.tmp_left() == 1 and v.sweep_tmp() >= 1 and not stale.exists()


def test_no_pointer_no_state_folder(vroot):
    v = Vault(vroot)
    assert v.state_folder() is None
    with pytest.raises(VaultError):
        v.write_text(localstate.base() / "V1-abc" / "x.json", "x")


def test_openers_use_local_dir(vroot):
    d = go_local(vroot)
    cid = make_stores(vroot)
    from keepfold.chat import storage

    v = Vault(vroot)
    assert {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()} >= {
        "browse/store.db",
        "chat-import.sqlite",
        "night.sqlite",
        "recall-log.jsonl",
        f"browse/chat/{cid}.jsonl",
        "owner.json",
    }
    kf = vroot / ".keepfold"
    left = [
        p.name
        for p in kf.rglob("*")
        if p.is_file() and localstate.is_state(p.relative_to(kf).as_posix())
    ]
    assert left == []  # nothing of the five at the old place
    from keepfold import recall_log

    assert [r["query"] for r in recall_log.rows(v)] == ["hello"]
    assert [c["id"] for c in storage.list(v)] == [cid]
    assert storage.load(v, cid)[0]["text"] == "hello"
    assert storage.delete(v, cid) and storage.list(v) == []
    storage._save(v, cid, [{"role": "user", "text": "again"}], True)
    assert storage.delete_all(v) == 1 and not (d / "browse" / "chat" / f"{cid}.jsonl").exists()


def test_openers_without_a_pointer_use_the_vault(vroot, home):
    cid = make_stores(vroot)
    kf = vroot / ".keepfold"
    for rel in (
        "browse/store.db",
        "chat-import.sqlite",
        "night.sqlite",
        "recall-log.jsonl",
        f"browse/chat/{cid}.jsonl",
    ):
        assert (kf / rel).is_file(), rel
    assert not (home / ".keepfold").exists()


def test_logwriter_resolves_under_lock(vroot, monkeypatch):
    """Rows queued while the vault refuses the write land in the new place after the flip."""
    import threading

    from keepfold import logwriter, recall_log

    monkeypatch.setattr(logwriter, "RETRY_S", (0.01, 0.02))
    gate, real = threading.Event(), Vault.write_text

    def write(self, path, text):
        if Path(path).as_posix().endswith(recall_log.FILE) and not gate.is_set():
            raise VaultError("busy", "held for the test")
        return real(self, path, text)

    monkeypatch.setattr(Vault, "write_text", write)
    v = Vault(vroot)
    recall_log.log_recall(v, "keepfold_recall", "queued before", ["a"])
    assert not logwriter.flush(v, timeout=5)  # queued: the writer keeps failing
    d = go_local(vroot)  # the flip
    gate.set()
    logwriter.at_exit()
    assert "queued before" in (d / "recall-log.jsonl").read_text(encoding="utf-8")
    assert not (vroot / ".keepfold" / "recall-log.jsonl").exists()


def test_quarantine_in_state_dir(vroot):
    from keepfold import forget, quarantine
    from keepfold.night.ledger import Ledger

    d = go_local(vroot)
    (d / "night.sqlite").write_bytes(b"not a database" * 200)
    v = Vault(vroot)
    with closing(Ledger(v)) as led:  # damaged: moved aside, started again
        assert led.items("extract") == []
    (damaged,) = d.glob("night.sqlite.damaged-*")
    assert (d / "night.sqlite").is_file()
    assert quarantine.found(vroot) == [damaged]
    assert not list((vroot / ".keepfold").glob("night.sqlite*"))
    # `move_aside` with no vault named finds it from the folder's owner.json
    (d / "chat-import.sqlite").write_bytes(b"x")
    moved = quarantine.move_aside(d / "chat-import.sqlite")
    assert moved.parent == d and moved in quarantine.found(vroot)
    note(vroot, "notes/zq.md", f"id: zq\nkind: note\ntitle: Zq {CANARY}\n", f"# Zq\n\n{CANARY}\n")
    git(vroot, "add", "-A")
    git(vroot, "commit", "-qm", "zq")
    forget.forget(v, "zq")  # deletes the damaged copies: they may hold what was forgotten
    assert quarantine.found(vroot) == []


def test_forget_scrubs_state_dir(vroot, home):
    """A forgotten page's text leaves the raw bytes of every copy of the five stores: the local
    ones, a leftover at the old path and the folder of an orphan."""
    import shutil

    from keepfold import forget, logwriter, recall_log
    from keepfold.chat import storage
    from keepfold.chat_import.transcripts import State
    from keepfold.night.ledger import Ledger

    pid = f"{CANARY}-note"
    note(vroot, f"notes/{pid}.md", f"title: Note {CANARY}\n", f"# Note {CANARY}\n\nA car.")
    git(vroot, "add", "-A")
    git(vroot, "commit", "-qm", "note")
    v = Vault(vroot)
    with closing(State(v)) as st:  # the old place first: this will be the leftover
        st.db.execute(
            "INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": f"Note {CANARY}"}),)
        )
        st.db.commit()
    with closing(Ledger(v)) as led:
        led.put("extract", pid, "done")
    d = go_local(vroot)
    orphan = localstate.base() / "V1-old"
    shutil.copytree(vroot / ".keepfold", orphan)
    (orphan / "owner.json").write_text(
        json.dumps({"v": 1, "root": str(vroot), "vault_id": "V1"}), encoding="utf-8"
    )
    with closing(State(v)) as st:  # and the local one
        st.db.execute(
            "INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": f"Note {CANARY}"}),)
        )
        st.db.commit()
    with closing(Ledger(v)) as led:
        led.put("extract", pid, "done")
    recall_log.log_recall(v, "keepfold_recall", f"{CANARY} car", [pid])
    assert logwriter.flush(v)
    storage._save(v, ULIDS[0], [{"role": "user", "text": f"Note {CANARY}"}], True)
    assert CANARY.encode() in (d / "recall-log.jsonl").read_bytes()
    assert CANARY.encode() in (d / "browse" / "chat" / f"{ULIDS[0]}.jsonl").read_bytes()

    def holding(folder):
        return sorted(
            p.relative_to(folder).as_posix()
            for p in folder.rglob("*")
            if p.is_file() and CANARY.encode() in p.read_bytes()
        )

    for folder in (d, orphan, vroot / ".keepfold"):  # every copy holds it before
        assert "chat-import.sqlite" in holding(folder)

    forget.forget(v, pid)

    assert holding(d) == [] and holding(orphan) == []
    assert holding(vroot / ".keepfold") == []
    for p in (vroot / ".keepfold" / "night.sqlite", d / "night.sqlite", orphan / "night.sqlite"):
        with closing(sqlite3.connect(p)) as con:
            assert con.execute("SELECT count(*) FROM items WHERE item = ?", (pid,)).fetchone() == (
                0,
            )


def test_backup_includes_state_dir(vroot, home):
    import zipfile

    from keepfold import backup

    d = go_local(vroot)
    cid = make_stores(vroot, "local text")
    kf = vroot / ".keepfold"  # leftovers at the old place: a log and the same chat
    (kf / "browse" / "chat").mkdir(parents=True, exist_ok=True)
    (kf / "recall-log.jsonl").write_text('{"query": "stale"}\n', encoding="utf-8")
    (kf / "browse" / "chat" / f"{cid}.jsonl").write_text('{"text": "stale"}\n', encoding="utf-8")
    (kf / "browse" / "chat" / f"{ULIDS[1]}.jsonl").write_text(
        '{"text": "left"}\n', encoding="utf-8"
    )
    out = backup.backup(vroot, home / "zips", private=True, with_chats=True)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == len(set(names))
        for n in (
            ".keepfold/browse/store.db",
            ".keepfold/chat-import.sqlite",
            ".keepfold/night.sqlite",
            ".keepfold/recall-log.jsonl",
        ):
            assert n in names, n
        assert b"local text" in z.read(".keepfold/recall-log.jsonl")
        assert b"stale" not in z.read(".keepfold/recall-log.jsonl")
        chats = {n for n in names if n.startswith(".keepfold-extra/chats/")}
        assert chats == {f".keepfold-extra/chats/{c}.jsonl" for c in ULIDS}
        assert b"local text" in z.read(f".keepfold-extra/chats/{cid}.jsonl")  # the local copy wins
        snap = home / "snap.db"
        snap.write_bytes(z.read(".keepfold/night.sqlite"))
    with closing(sqlite3.connect(snap)) as con:
        assert con.execute("SELECT count(*) FROM items").fetchone() == (1,)
    assert (d / "night.sqlite").is_file()


def test_backup_without_a_pointer_is_what_it_was(vroot, home):
    import zipfile

    from keepfold import backup

    cid = make_stores(vroot)
    out = backup.backup(vroot, home / "zips", private=True, with_chats=True)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    for n in (
        ".keepfold/browse/store.db",
        ".keepfold/chat-import.sqlite",
        ".keepfold/night.sqlite",
        ".keepfold/recall-log.jsonl",
        f".keepfold-extra/chats/{cid}.jsonl",
    ):
        assert names.count(n) == 1, n


def test_doctor_device_data_rows(vroot, monkeypatch):
    from keepfold import sync_copies
    from keepfold.doctor import index_checks

    def rows():
        return [r for r in index_checks.check_index_store(vroot) if r[1] == "Device data location"]

    monkeypatch.setattr(sync_copies, "sync_service", lambda root: None)
    assert rows() == []  # in the vault, not synced: as before
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: "OneDrive")
    (row,) = rows()
    assert row[0] == "WARN" and "OneDrive" in row[2] and "keepfold migrate" in row[3]
    localstate.write_ptr(vroot, loc="vault", why="an older Keepfold is running (pid 7)")
    assert "an older Keepfold is running" in rows()[0][2]
    localstate.write_ptr(vroot, loc="migrating", dir="V1-abc", mover_pid=2**31 - 5)
    (row,) = rows()
    assert row[0] == "WARN" and "stopped part way" in row[2]
    localstate.write_ptr(vroot, loc="migrating", dir="V1-abc", mover_pid=os.getpid())
    assert [r[0] for r in rows()] == ["PASS"]
    d = go_local(vroot)
    (row,) = rows()
    assert row[0] == "PASS" and str(d) in row[2]
    (vroot / ".keepfold").mkdir(exist_ok=True)
    (vroot / ".keepfold" / "night.sqlite").write_bytes(b"")  # an old-path leftover
    left = rows()[1]
    assert left[0] == "WARN" and "night.sqlite" in left[2] and "next start" in left[3]
    (vroot / ".keepfold" / "night.sqlite").unlink()
    orphan = localstate.base() / "V1-gone"
    orphan.mkdir()
    (orphan / "owner.json").write_text(
        json.dumps({"root": str(vroot), "vault_id": "V1"}), encoding="utf-8"
    )
    got = rows()
    assert [r[0] for r in got] == ["PASS", "WARN"] and "V1-gone" in got[1][2]


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks a rename on Windows only")
def test_no_handle_outlives_a_tool_call(vroot):
    """G18: after a recall, a chat-facts question and an undo no state file is held open, so a
    move never waits on an idle Claude Desktop. (A cached connection would fail this.)"""
    from test_chat_log import serve

    from keepfold import chat_facts, logwriter, undo

    d = go_local(vroot)
    make_stores(vroot)

    def held() -> list[str]:
        out = []
        for p in d.rglob("*"):
            if p.is_file() and p.name != "owner.json":
                tmp = p.with_name(p.name + ".probe")
                try:
                    os.replace(p, tmp)
                except OSError:
                    out.append(p.name)
                else:
                    os.replace(tmp, p)
        return out

    async def body(call):
        await call("keepfold_recall", {"query": "something"})

    serve(vroot, body)
    v = Vault(vroot)
    chat_facts._visit_groups(v, "2026-01-01", "2026-01-02", [], lambda h: True, last=False)
    undo.undo_night(v)
    # the recall row is written by logwriter's thread after the call answers; wait out its temp file
    assert logwriter.flush(v)
    assert held() == []
    con = localstate.connect(vroot, ".keepfold/night.sqlite")  # the probe sees a real handle
    try:
        assert "night.sqlite" in held()
    finally:
        con.close()


def test_appdata_keeps_local_state(vroot, home):
    """An uninstall keeps this computer's own data and its pointers, as it keeps backups/."""
    from keepfold import appdata

    d = go_local(vroot)
    (d / "night.sqlite").write_bytes(b"x")
    (home / ".keepfold" / "models").mkdir(parents=True, exist_ok=True)
    (home / ".keepfold" / "models" / "m.bin").write_bytes(b"x")
    say = []
    stayed = appdata.remove(home / ".keepfold", vroot, say.append, backups=False)
    assert not stayed and (d / "night.sqlite").is_file() and localstate.ptr_path(vroot).is_file()
    assert not (home / ".keepfold" / "models").exists()
    assert any("kept" in m and "local-state" in m for m in say)
    appdata.remove(home / ".keepfold", vroot, say.append, backups=True)  # even with the backups
    assert (d / "night.sqlite").is_file()
