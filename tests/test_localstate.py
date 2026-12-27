"""This computer's own state (keepfold.localstate): the resolver, the pointer, the one SQLite
opener, the copy lists forget and doctor use, and the places that open the five stores."""

import hashlib
import json
import os
import sqlite3
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest

from keepfold import localstate
from keepfold.vault import VaultError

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

    def recover(r):  # the real one rolls back; B's tests cover it
        calls.append(r)
        localstate.write_ptr(r, loc="vault", why="rolled back")

    fake = types.SimpleNamespace(recover=recover)
    monkeypatch.setitem(sys.modules, "keepfold.localstate_move", fake)
    monkeypatch.setattr(localstate.time, "sleep", lambda s: None)
    with closing(localstate.connect(root, REL)) as con:
        con.execute("CREATE TABLE t(a)")
    assert calls == [root]
    assert localstate.read_ptr(root)["loc"] == "vault"
    assert (root / REL).is_file()  # the old path


def test_connect_dead_mover_that_cannot_be_recovered_ends_busy(root, monkeypatch):
    monkeypatch.setattr(localstate, "WAIT_S", 0.2)
    localstate.write_ptr(root, loc="migrating", dir="V1-abc", mover_pid=2**31 - 5)
    calls = []
    fake = types.SimpleNamespace(recover=lambda r: calls.append(r))  # a live mover holds the lock
    monkeypatch.setitem(sys.modules, "keepfold.localstate_move", fake)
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
