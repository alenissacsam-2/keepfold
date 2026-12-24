"""`keepfold vault move-to-rooms` (keepfold.layout): the move of a legacy vault into the room
folders. Dry run by default; a backup first; ids, events and folds unchanged; links and Obsidian
files rewritten; git sees renames and never a chat page; a stopped run (a crash after any step, a
folder held open) leaves a vault that reads whole and a rerun finishes it exactly like a clean run;
`--undo` brings the old tree back. Fixture vaults only."""

import contextlib
import hashlib
import json
import shutil
import zipfile

import pytest
from conftest import git, note
from typer.testing import CliRunner

from keepfold import backup, chat_import, claims, layout, relink, vault_format
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)
    monkeypatch.setattr(layout, "BACKOFF", 0)


@pytest.fixture
def vault(root_committed):
    """The mini vault as a git repo with a person, a note linking her by path, a journal day, a
    chat page (git-ignored), a base, Obsidian files and a workspace file."""
    from keepfold.cli.vault_layout import COLOR_GROUPS

    r = root_committed
    v = Vault(r)
    vault_format.write_stamp(v, created=True)
    note(r, "people/alex-kim.md", 'title: "Alex Kim"\nprivate: false\n', "# Alex\n")
    note(
        r, "notes/reading.md", 'title: "Reading"\nkind: "note"\n', "See [[people/alex-kim|Alex]].\n"
    )
    note(r, "journal/2026-12-20.md", 'title: "Day"\nkind: "journal"\n', "## Log\n- 09:00 x\n")
    (r / ".gitignore").write_bytes(b".keepfold/*\n!.keepfold/format.json\narchive/chats/\n")
    note(
        r,
        "archive/chats/chat-1.md",
        'title: "Chat"\nkind: "resource"\n',
        "Timeline: · Source: Claude · Date: 2026-11-10\n",
    )
    (r / "views").mkdir()
    (r / "views" / "Due.base").write_bytes(b'filters:\n  and:\n    - file.inFolder("concepts")\n')
    ob = r / ".obsidian"
    ob.mkdir()
    (ob / "app.json").write_text('{"newFileFolderPath": "notes", "x": 1}', encoding="utf-8")
    (ob / "workspace.json").write_text('{"last": "notes/reading.md"}', encoding="utf-8")
    groups = [{"query": q, "color": {"a": 1, "rgb": int(h, 16)}} for q, h in COLOR_GROUPS]
    (ob / "graph.json").write_text(json.dumps({"colorGroups": groups}), encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "more pages")
    return v


def tree(root, skip=(".git", ".keepfold", "index.md", "events")) -> dict[str, str]:
    """relative path -> sha256 of every file outside `skip` (top-level names)."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.relative_to(root).parts[0] not in skip
    }


def ids(v) -> set[str]:
    return {n.id for n in v.iter_notes()}


def lines_of_events(v) -> list[str]:
    return sorted(
        ln for p in (v.root / "events").rglob("*.jsonl") for ln in p.read_text("utf-8").splitlines()
    )


def to_room(rel: str) -> str:
    return layout._map_folder(rel, True)


# --- the dry run ------------------------------------------------------------------------------


def test_a_dry_run_lists_the_move_and_changes_nothing(vault):
    before = tree(vault.root)
    out = layout.run(vault)
    assert out["dry_run"] is True
    assert {"from": "concepts", "to": "4-knowledge/concepts", "pages": 3} in out["renames"]
    assert {"from": "archive/chats", "to": "8-episodes/chats", "pages": 1} in out["renames"]
    assert "views/Due.base" in out["bases"] and ".obsidian/app.json" in out["settings"]
    assert ".obsidian/workspace.json" not in out["settings"]
    assert out["pages_with_path_links"] == 1 and out["in_both_folders"] == []
    assert tree(vault.root) == before and not (vault.root / layout.JOURNAL).exists()


def test_the_command_is_a_dry_run_unless_apply_is_given(vault):
    res = CliRunner().invoke(app, ["vault", "move-to-rooms", "--vault", str(vault.root)])
    assert res.exit_code == 0, res.output
    assert "concepts/ -> 4-knowledge/concepts/  (3 pages)" in res.output
    assert "Dry run: nothing changed" in res.output
    assert (vault.root / "concepts").is_dir()


# --- the move ---------------------------------------------------------------------------------


def test_the_move_keeps_ids_events_folds_and_links_and_commits_renames(vault):
    r = vault.root
    ids_before, events_before = ids(vault), lines_of_events(vault)
    rows_before = claims.rows(vault)
    unresolved = {u["target"] for u in relink.run(vault)["unresolved"]}

    out = layout.run(vault, apply=True)

    assert not any((r / d).exists() for d in ("concepts", "me", "people", "views", "archive"))
    assert (r / "4-knowledge/concepts/two-pointers.md").is_file()
    assert (r / "8-episodes/chats/chat-1.md").is_file() and (r / "1-me/profile.md").is_file()
    stamp = json.loads((r / ".keepfold/format.json").read_text("utf-8"))
    assert stamp["layout"] == "rooms-1" and stamp["format"] == 2 and "migrating" not in stamp
    assert zipfile.is_zipfile(backup.folder(r) / out["backup"])  # made before anything moved
    assert ids(Vault(r)) == ids_before
    assert set(events_before) <= set(lines_of_events(vault))  # old events untouched, one added
    assert claims.rows(Vault(r)) == rows_before
    assert {u["target"] for u in relink.run(Vault(r))["unresolved"]} == unresolved
    assert "[[alex-kim|Alex]]" in (r / "8-episodes/notes/reading.md").read_text("utf-8")
    assert 'inFolder("4-knowledge/concepts")' in (r / "4-knowledge/Due.base").read_text("utf-8")
    assert json.loads((r / ".obsidian/app.json").read_text("utf-8"))["newFileFolderPath"] == (
        "8-episodes/notes"
    )
    assert (r / ".obsidian/workspace.json").read_text("utf-8") == '{"last": "notes/reading.md"}'
    queries = [
        g["query"]
        for g in json.loads((r / ".obsidian/graph.json").read_text("utf-8"))["colorGroups"]
    ]
    assert 'path:"3-projects/decisions/"' in queries
    assert (r / "index.md").is_file()
    idx = Index(Vault(r), Catalog.load(Vault(r)))
    assert [h["id"] for h in idx.find("two pointers")][0] == "two-pointers"

    assert git(r, "log", "-1", "--format=%s").strip() == layout.MESSAGE
    assert (
        git(r, "ls-files", "8-episodes/chats", "archive").strip() == ""
    )  # a chat never enters git
    assert "R" in git(r, "show", "--name-status", "-M", "--format=", "HEAD")
    assert git(r, "status", "--porcelain", "--untracked-files=all").strip() == ""


def test_a_vault_that_is_moved_cannot_be_moved_again(vault):
    layout.run(vault, apply=True)
    with pytest.raises(VaultError, match="already"):
        layout.run(Vault(vault.root), apply=True)


def test_the_move_refuses_while_a_chat_import_runs(vault, monkeypatch):
    @contextlib.contextmanager
    def busy(*a, **k):
        raise VaultError("busy", chat_import.BUSY)
        yield

    monkeypatch.setattr(Vault, "job_lock", busy)
    with pytest.raises(VaultError) as e:
        layout.run(vault, apply=True)
    assert e.value.code == "busy" and (vault.root / "concepts").is_dir()


def test_a_folder_held_open_stops_the_run_cleanly_and_a_rerun_finishes(vault, monkeypatch):
    real = layout.os.replace

    def held(old, new):
        if str(old).endswith("notes"):
            raise PermissionError("in use")
        return real(old, new)

    monkeypatch.setattr(layout.os, "replace", held)
    with pytest.raises(VaultError) as e:
        layout.run(vault, apply=True)
    assert e.value.code == "blocked" and "Close Obsidian" in str(e.value)
    # a valid half state: moved folders and the held one are all read, the stamp is still legacy
    assert (vault.root / "4-knowledge/concepts").is_dir() and (vault.root / "notes").is_dir()
    half = Vault(vault.root)
    assert vault_format.layout(vault.root) is None and "reading" in ids(half)
    assert "migrating" not in vault_format.state(vault.root).stamp
    monkeypatch.setattr(layout.os, "replace", real)
    layout.run(Vault(vault.root), apply=True)  # the rerun resumes
    assert (vault.root / "8-episodes/notes/reading.md").is_file()
    assert vault_format.layout(vault.root) == "rooms-1"


def test_a_page_in_both_folders_is_merged_and_a_clash_stays_in_place(vault):
    r = vault.root
    note(r, "4-knowledge/concepts/from-sync.md", 'title: "S"\n', "synced\n")
    note(r, "4-knowledge/concepts/two-pointers.md", 'title: "Other"\n', "different bytes\n")
    out = layout.run(vault, apply=True)
    assert out["kept"] == ["concepts/two-pointers.md"]
    assert (r / "concepts/two-pointers.md").is_file()  # left, reported, not overwritten
    assert (r / "4-knowledge/concepts/arrays-basics.md").is_file()
    assert "different bytes" in (r / "4-knowledge/concepts/two-pointers.md").read_text("utf-8")


# --- undo -------------------------------------------------------------------------------------


def test_undo_brings_back_the_old_tree(vault):
    r = vault.root
    before = tree(r)
    layout.run(vault, apply=True)
    out = layout.run(Vault(r), apply=True, undo=True)
    assert out["kept"] == []
    after = tree(r)
    # every file is as it was, but the page whose path link became a bare one (it resolves by
    # name in both layouts) and .gitignore, which keeps its line for the chat folder
    assert {k for k in before if before[k] != after.get(k)} == {"notes/reading.md", ".gitignore"}
    assert set(after) == set(before)
    assert vault_format.layout(r) is None and vault_format.state(r).vault_format == 1
    assert not (r / layout.JOURNAL).exists()
    assert (
        r / "views" / "Due.base"
    ).read_bytes() == b'filters:\n  and:\n    - file.inFolder("concepts")\n'


# --- the crash matrix -------------------------------------------------------------------------


class Boom(BaseException):
    """A stand-in for a killed process: nothing after the step it follows runs."""


def finish(v: Vault) -> dict[str, str]:
    layout.run(Vault(v.root), apply=True)
    return tree(v.root)


@pytest.mark.parametrize("k", range(1, len(layout.PAIRS) + 5))
def test_a_run_stopped_after_any_step_reads_whole_and_a_rerun_matches_a_clean_run(
    k, vault, monkeypatch, tmp_path
):
    twin = tmp_path / "twin"
    shutil.copytree(vault.root, twin)
    ids_before = ids(vault)

    seen = []

    def crash(n):
        seen.append(n)
        if n == k:
            raise Boom

    monkeypatch.setattr(layout, "_crash", crash)
    with pytest.raises(Boom):
        layout.run(vault, apply=True)
    half = Vault(vault.root)
    assert ids(half) == ids_before  # every page reads, wherever it is
    assert vault_format.layout(vault.root) is None  # the stamp flips last
    monkeypatch.setattr(layout, "_crash", lambda n: None)
    got = finish(vault)

    clean = Vault(twin)
    layout.run(clean, apply=True)
    assert set(got) == set(tree(twin))
    assert {p: h for p, h in got.items() if not p.startswith(".obsidian")} == {
        p: h for p, h in tree(twin).items() if not p.startswith(".obsidian")
    }
    assert vault_format.layout(vault.root) == "rooms-1"
    assert git(vault.root, "ls-files", "8-episodes/chats").strip() == ""


def test_a_killed_process_leaves_a_vault_a_second_run_finishes(vault, home):
    """The real thing, not a stand-in: the process ends (exit 86) after step 6 of the move."""
    import os
    import subprocess
    import sys

    cmd = [sys.executable, "-m", "keepfold", "vault", "move-to-rooms", "--apply"]
    cmd += ["--vault", str(vault.root)]
    env = {**os.environ, layout.CRASH_ENV: "6", "HOME": str(home), "USERPROFILE": str(home)}
    killed = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    assert killed.returncode == 86 and "CRASHPOINT" in killed.stderr
    assert vault_format.layout(vault.root) is None  # the stamp flips last
    assert ids(Vault(vault.root)) == ids(vault)  # a half-moved vault reads whole
    env.pop(layout.CRASH_ENV)
    done = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert vault_format.layout(vault.root) == "rooms-1"
    assert not (vault.root / "concepts").exists() and (vault.root / "1-me/profile.md").is_file()


def test_doctor_hints_at_the_move_then_flags_pages_left_in_old_folders(vault):
    from keepfold import doctor

    status, _, detail, _ = doctor.check_layout(vault.root)
    assert status == "PASS" and "move-to-rooms" in detail  # never moved: a hint, not a warning
    layout.run(vault, apply=True)
    assert doctor.check_layout(vault.root)[0] == "PASS"
    note(
        vault.root, "concepts/late.md", 'title: "Late"\nkind: "concept"\n', "x\n"
    )  # a synced device
    status, _, detail, fix = doctor.check_layout(vault.root)
    assert status == "WARN" and detail == "1 pages still in old folders" and "move-to-rooms" in fix


def test_a_second_run_takes_in_pages_left_in_old_folders(vault):
    layout.run(vault, apply=True)
    note(vault.root, "concepts/late.md", 'title: "Late"\nkind: "concept"\n', "x\n")
    out = layout.run(Vault(vault.root), apply=True)
    assert out["kept"] == [] and layout.leftover(Vault(vault.root)) == 0
    assert (vault.root / "4-knowledge" / "concepts" / "late.md").is_file()
    assert not (vault.root / "concepts").exists()
