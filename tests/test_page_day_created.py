"""An undated note or resource keeps the day keepfold_add created it (the `add` change event the log
syncs and restores), not the day its file was last written: a sync to a second computer, a restore
or an editor rewrites the file, and the page must not look new. A page Keepfold did not add
(typed in Obsidian) falls back to its file's day. Made-up vaults only."""

import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import git, note
from sync_world import commit, pair
from test_sync_transports import Pair

from keepfold import ask, backup, created, taint
from keepfold.cli import app
from keepfold.events import local_day
from keepfold.mcp_server import Keepfold
from keepfold.session import manager
from keepfold.session.git_run import git_exe
from keepfold.sync import drives
from keepfold.tools.read import page_day
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ADDED = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
ADDED_DAY = local_day(ADDED)
LATER = ADDED + timedelta(days=18)
LATER_DAY = local_day(LATER)


@pytest.fixture
def clock(monkeypatch):
    """Keepfold's session clock, which stamps the event's `day`, at ADDED."""
    monkeypatch.setattr(manager.SessionManager, "_now", lambda self: ADDED)


def add(vault: Vault, kind="note", title="Quokka rehearsal", **fields) -> str:
    c = Keepfold(vault)
    out = c._call("keepfold_add", c.keepfold_add, {"kind": kind, "title": title, "fields": fields})
    assert "error" not in out, out
    return out["id"]


def day_of(vault: Vault, id: str) -> str:
    idx = Keepfold(vault).index
    path = {i: p for p, i in idx._ids.items()}[id]
    return page_day(idx, id, idx._notes[id], path)


def touch(path: Path, when: datetime) -> None:
    os.utime(path, (when.timestamp(), when.timestamp()))


def test_a_later_file_write_leaves_the_creation_day(root, clock):
    nid = add(Vault(root))
    touch(Vault(root).path_for("note", nid), ADDED)  # what a real clock leaves
    assert day_of(Vault(root), nid) == ADDED_DAY
    touch(Vault(root).path_for("note", nid), LATER)
    assert day_of(Vault(root), nid) == ADDED_DAY
    idx = Keepfold(Vault(root)).index  # Chat dates the page the same way
    path = {i: p for p, i in idx._ids.items()}[nid]
    assert ask._note_day(Vault(root), nid, idx._notes[nid], path) == ADDED_DAY


def test_the_first_add_event_not_cancelled_by_a_void_gives_the_day():
    def add_ev(id, ev_id, day):
        change = {"tool": "add", "op": "create", "id": id}
        return {"id": ev_id, "kind": "change", "day": day, "payload": {"change": change}}

    evs = [
        add_ev("a", "e1", "2026-12-01"),
        add_ev("b", "e2", "2026-12-02"),
        {"id": "e3", "kind": "void", "ref": "e1", "day": "2026-12-03"},
        add_ev("a", "e4", "2026-12-04"),  # the page came back after an undo
        add_ev("b", "e5", "2026-12-05"),
        {"id": "e6", "kind": "change", "day": "2026-12-06", "payload": {"change": {"id": "c"}}},
    ]
    assert created._days(evs, None) == {"a": "2026-12-04", "b": "2026-12-02"}


def test_a_date_window_search_follows_the_creation_day(root, clock):
    nid = add(Vault(root))
    touch(Vault(root).path_for("note", nid), LATER)
    c = Keepfold(Vault(root))
    ids = lambda **kw: [h["id"] for h in c.keepfold_find(query="Quokka", **kw)["hits"]]  # noqa: E731
    assert ids(until=ADDED_DAY) == [nid]
    assert ids(since=LATER_DAY) == []


def test_a_day_the_page_names_beats_the_event(root, clock):
    nid = add(Vault(root), "resource", "Quokka paper 2026-11-02")  # the day in the id
    assert nid.endswith("2026-11-02") and day_of(Vault(root), nid) == "2026-11-02"


def test_a_page_keepfold_did_not_add_is_dated_by_its_file(root):
    note(root, "notes/typed.md", 'id: "typed"\ntitle: "Typed in Obsidian"\nkind: note\n', "text")
    touch(root / "notes/typed.md", LATER)
    assert day_of(Vault(root), "typed") == LATER_DAY


# ---- the paths that write a page's file again ----------------------------------------------------


@pytest.fixture
def world(tmp_path, root, clock):
    w = pair(tmp_path / "world", root)
    commit(w.paths["b"])
    return w


def _add_on_a(w) -> str:
    """A note keepfold_add made on a at ADDED, its file dated then too (as a real clock does)."""
    with w.on("a"):
        nid = add(w.vault("a"))
        touch(w.vault("a").path_for("note", nid), ADDED)
        assert day_of(w.vault("a"), nid) == ADDED_DAY
    return nid


def _check_arrival(w, nid: str) -> None:
    """On b the page's file is new (its day would be today's), yet its day is the creation day."""
    path = w.vault("b").path_for("note", nid)
    assert path.is_file()
    assert datetime.fromtimestamp(path.stat().st_mtime, UTC) > LATER
    with w.on("b"):
        assert day_of(w.vault("b"), nid) == ADDED_DAY


def test_a_folder_sync_keeps_the_creation_day_on_the_second_computer(world):
    nid = _add_on_a(world)
    world.sync("a")
    world.sync("b")
    _check_arrival(world, nid)


def test_a_usb_sync_keeps_the_creation_day(tmp_path, world, monkeypatch):
    duo = Pair(world, tmp_path)
    monkeypatch.setattr(drives, "candidate_roots", lambda env=None: [duo.usb])
    drives.setup_drive(duo.usb, duo.family())
    nid = _add_on_a(world)
    duo.all("a")
    duo.all("b")
    _check_arrival(world, nid)


@pytest.mark.skipif(git_exe() is None, reason="git is not installed")
def test_a_git_remote_sync_keeps_the_creation_day(tmp_path, world):
    duo = Pair(world, tmp_path)
    remote = tmp_path / "remote.git"
    subprocess.run(
        [git_exe(), "init", "--bare", "-q", "--initial-branch=main", str(remote)], check=True
    )
    for who in ("a", "b"):
        with world.on(who):
            taint.write_config(
                lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": remote.as_uri()}}}
            )
    nid = _add_on_a(world)
    duo.all("a")
    duo.all("b")
    _check_arrival(world, nid)


def test_a_restored_backup_keeps_the_creation_day(tmp_path, root, clock):
    nid = add(Vault(root))
    touch(Vault(root).path_for("note", nid), ADDED)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "note")
    zp = backup.backup(root)
    touch(Vault(root).path_for("note", nid), LATER)
    dest = tmp_path / "restored"
    shutil.rmtree(dest, ignore_errors=True)
    from typer.testing import CliRunner

    r = CliRunner().invoke(app, ["restore", str(zp), str(dest)])
    assert r.exit_code == 0, r.output
    restored = dest / Vault(root).path_for("note", nid).relative_to(root)
    assert datetime.fromtimestamp(restored.stat().st_mtime, UTC) > LATER
    assert day_of(Vault(dest), nid) == ADDED_DAY
