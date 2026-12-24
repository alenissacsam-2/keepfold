"""The rooms layout in the vault handle: `Vault.ROOM_DIRS`, `dirs`, `home`, `logical`, the format
stamp's `layout` and format 2. Legacy stays the default; a rooms-stamped and a half-moved vault
read and write every kind. No files are moved by Keepfold here: the tests move folders by hand."""

import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

from keepfold import migrations, rooms, vault_format
from keepfold.backup import checks
from keepfold.vault import Vault, VaultError, logical

pytestmark = pytest.mark.usefixtures("home")

KINDS = list(Vault.KIND_DIRS)
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)


@pytest.fixture
def v(tmp_path):
    """An empty, legacy-stamped vault."""
    root = tmp_path / "vault"
    root.mkdir()
    vault = Vault(root)
    vault_format.write_stamp(vault, created=True)
    return vault


def to_rooms(v) -> None:
    with v.lock():
        vault_format.save(v, vault_format.with_layout(vault_format.state(v.root).stamp, "rooms-1"))


def stamp_of(v) -> dict:
    return json.loads((v.root / vault_format.STAMP).read_text(encoding="utf-8"))


def add_every_kind(v) -> dict[str, Path]:
    """One page of each kind through create_note; kind -> its file."""
    return {k: v.create_note(k, f"x-{k}", {"title": f"X {k}"}, "body\n") for k in KINDS}


def rel(v, p) -> str:
    return p.relative_to(v.root).as_posix()


# --- the map ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "folder"),
    [
        ("me", "1-me"),
        ("loop", "2-wants/loops"),
        ("application", "2-wants/applications"),
        ("decision", "3-projects/decisions"),
        ("concept", "4-knowledge/concepts"),
        ("session", "4-knowledge/sessions"),
        ("person", "7-people"),
        ("journal", "8-episodes/journal"),
        ("resource", "8-episodes/resources"),
        ("rollup", "9-machine/rollups"),
    ],
)
def test_room_dirs_follow_the_design(kind, folder):
    assert Vault.ROOM_DIRS[kind] == folder


def test_room_dirs_cover_every_kind_but_browse_once_and_pass_the_stamp_pattern():
    assert set(Vault.ROOM_DIRS) == set(KINDS) - {"browse"}
    assert len(set(Vault.ROOM_DIRS.values())) == len(Vault.ROOM_DIRS)
    for folder in (*Vault.ROOM_DIRS.values(), Vault.ROOM_CHATS):
        assert vault_format.DIR_RE.fullmatch(folder), folder
    assert Vault.ROOM_CHATS == "8-episodes/chats"
    assert rooms.ROOM_DIR["me"] == "1-me" and rooms.ROOM_DIR["machine"] == "9-machine"


def test_every_room_folder_is_under_its_kinds_room():
    for kind, folder in Vault.ROOM_DIRS.items():
        assert folder.split("/")[0] == rooms.ROOM_DIR[rooms.ROOM_OF_KIND[kind]]


def test_dirs_lists_room_then_legacy_then_extra():
    assert Vault.dirs("concept") == ("4-knowledge/concepts", "concepts")
    assert Vault.dirs("browse") == ("browse",)
    assert Vault.dirs("resource") == (
        "8-episodes/resources",
        "resources",
        "archive/chats",
        "8-episodes/chats",
    )


def test_logical_maps_room_prefixes_back_and_keeps_every_other_path():
    assert logical("4-knowledge/concepts/x.md") == "concepts/x.md"
    assert logical("1-me/core.md") == "me/core.md"
    assert logical("7-people/ann.md") == "people/ann.md"
    assert logical("8-episodes/chats/c.md") == "archive/chats/c.md"
    assert logical("1-me") == "me"
    for same in (
        "concepts/x.md",
        "me/core.md",
        "events/a.jsonl",
        "browse/private/x.md",
        "1-meat/x.md",
    ):
        assert logical(same) == same
    for kind, folder in Vault.ROOM_DIRS.items():  # every room folder maps to its legacy one
        assert logical(f"{folder}/p.md") == f"{Vault.KIND_DIRS[kind]}/p.md"


# --- legacy stays the default ------------------------------------------------------------------


def test_a_legacy_vault_writes_the_kind_folders_and_stays_format_1(v):
    assert stamp_of(v)["format"] == vault_format.LEGACY_FORMAT == 1
    assert vault_format.CODE_FORMAT == 2 and vault_format.layout(v.root) is None
    for kind, path in add_every_kind(v).items():
        assert rel(v, path) == f"{Vault.KIND_DIRS[kind]}/x-{kind}.md"
        assert v.home(kind) == Vault.KIND_DIRS[kind]
    assert stamp_of(v)["format"] == 1 and "layout" not in stamp_of(v)


def test_a_vault_with_no_stamp_is_legacy(tmp_path):
    vault = Vault(tmp_path)
    assert vault.home("concept") == "concepts"
    assert rel(vault, vault.path_for("concept", "x")) == "concepts/x.md"


def test_an_upgrade_of_a_legacy_vault_keeps_format_1(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    vault = Vault(root)
    assert migrations.ensure(vault).status == "current"
    assert stamp_of(vault)["format"] == 1


# --- a rooms vault -----------------------------------------------------------------------------


def test_with_layout_sets_rooms_and_undoes_to_legacy(v):
    old = stamp_of(v)
    old["dirs"]["future_kind"] = ["wishes"]  # a newer Keepfold's folder is kept both ways
    rooms_stamp = vault_format.with_layout(old, "rooms-1")
    assert rooms_stamp["layout"] == "rooms-1" and rooms_stamp["format"] == 2
    assert rooms_stamp["dirs"]["concept"] == ["4-knowledge/concepts"]
    assert rooms_stamp["dirs"]["browse"] == ["browse"]
    assert rooms_stamp["dirs"]["resource"] == ["8-episodes/resources", "8-episodes/chats"]
    assert rooms_stamp["dirs"]["future_kind"] == ["wishes"]
    assert rooms_stamp["vault_id"] == old["vault_id"] and "layout" not in old
    assert vault_format.with_layout(rooms_stamp, None) == old
    with pytest.raises(ValueError):
        vault_format.with_layout(old, "rooms-9")


def test_a_rooms_vault_writes_room_folders_and_reads_every_kind(v):
    to_rooms(v)
    assert vault_format.layout(v.root) == "rooms-1" and stamp_of(v)["format"] == 2
    assert vault_format.state(v.root).status == "current"
    made = add_every_kind(v)
    for kind, path in made.items():
        folder = Vault.ROOM_DIRS.get(kind, Vault.KIND_DIRS[kind])
        assert rel(v, path) == f"{folder}/x-{kind}.md"
        assert v.home(kind) == folder
        assert v.path_for(kind, f"x-{kind}") == path
        assert v.read(kind, f"x-{kind}").fields["title"] == f"X {kind}"
        assert [n.id for n in v.iter_notes(kind)] == [f"x-{kind}"]
        assert v.read_path(path).kind == kind
    assert not (v.root / "concepts").exists() and not (v.root / "me").exists()
    assert len(list(v.iter_notes())) == len(KINDS)


def test_a_rooms_vault_reads_a_chat_page_in_either_chat_folder_and_writes_neither_by_default(v):
    to_rooms(v)
    for folder, id in (("archive/chats", "old-chat"), ("8-episodes/chats", "new-chat")):
        v.create_note("resource", id, {"title": id}, "t\n", folder=folder)
    assert {n.id for n in v.iter_notes("resource")} == {"old-chat", "new-chat"}
    assert v.home("resource") == "8-episodes/resources"
    assert rel(v, v.path_for("resource", "new-chat")) == "8-episodes/chats/new-chat.md"
    assert rel(v, v.path_for("resource", "old-chat")) == "archive/chats/old-chat.md"
    assert v.read_path(v.root / "8-episodes/chats/new-chat.md").kind == "resource"


def test_ids_stay_unique_across_both_layouts(v):
    v.create_note("concept", "same", {"title": "Same"}, "x\n")  # legacy folder
    to_rooms(v)
    with pytest.raises(VaultError) as e:
        v.create_note("problem", "same", {"title": "Same"}, "x\n")
    assert e.value.code == "invalid_id"
    with pytest.raises(VaultError):
        v.create_note("concept", "same", {"title": "Same"}, "x\n")


def test_read_path_finds_a_page_by_the_other_layouts_path(v):
    to_rooms(v)
    path = v.create_note("concept", "moved", {"title": "M"}, "x\n")
    old = v.root / "concepts" / "moved.md"  # the path an AI app remembered
    assert not old.exists() and v.read_path(old).id == "moved"
    assert v.read_path(old).kind == "concept"
    with pytest.raises(VaultError):
        v.read_path(v.root / "concepts" / "nope.md")
    assert path.is_file()


def test_read_path_still_reads_a_root_file_and_an_unknown_folder_as_a_file(v):
    (v.root / "BRIEF.md").write_text("hello\n", encoding="utf-8")
    (v.root / "views").mkdir()
    (v.root / "views" / "x.md").write_text("hi\n", encoding="utf-8")
    assert v.read_path(v.root / "BRIEF.md").kind == "file"
    assert v.read_path(v.root / "views" / "x.md").kind == "file"


# --- a half-moved vault --------------------------------------------------------------------------


def test_a_half_moved_vault_reads_every_page_and_finds_each_by_kind_and_id(v):
    made = add_every_kind(v)  # legacy layout
    moved = [k for k in KINDS if k in Vault.ROOM_DIRS][::2]  # every other kind moves to its room
    for kind in moved:
        dest = v.root / Vault.ROOM_DIRS[kind]
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(v.root / Vault.KIND_DIRS[kind], dest)
    assert moved and any(k not in moved for k in KINDS)
    assert len(list(v.iter_notes())) == len(KINDS)
    for kind in KINDS:
        assert v.read(kind, f"x-{kind}").fields["title"] == f"X {kind}"
        assert (v.path_for(kind, f"x-{kind}")).is_file()
        assert [n.id for n in v.iter_notes(kind)] == [f"x-{kind}"]
        assert [e.name for e in v.note_entries(kind)] == [f"x-{kind}.md"]
    for kind in moved:  # a kind moved with the stamp still legacy: a new page goes legacy
        assert v.home(kind) == Vault.KIND_DIRS[kind]
    assert made  # the pages existed before the move


def test_a_straggler_in_the_legacy_folder_of_a_moved_kind_is_still_read(v):
    to_rooms(v)
    v.create_note("concept", "in-room", {"title": "R"}, "x\n")
    legacy = v.root / "concepts"
    legacy.mkdir()
    (legacy / "straggler.md").write_text("---\nid: straggler\ntitle: S\n---\nb\n", encoding="utf-8")
    assert {n.id for n in v.iter_notes("concept")} == {"in-room", "straggler"}
    assert v.read("concept", "straggler").fields["title"] == "S"


# --- risk 7: an older Keepfold and a rooms vault -------------------------------------------------


def test_an_older_keepfold_sees_a_rooms_vault_as_too_new_and_will_not_write_it(v, monkeypatch):
    to_rooms(v)
    v.create_note("concept", "before", {"title": "B"}, "x\n")
    monkeypatch.setattr(vault_format, "CODE_FORMAT", 1)  # the code before rooms
    vault_format._CACHE.clear()  # a State cached under the old limit
    st = vault_format.state(v.root)
    assert st.status == "too_new" and st.vault_format == 2
    assert not vault_format.writable(v.root)
    with pytest.raises(VaultError) as e:
        v.create_note("concept", "after", {"title": "A"}, "x\n")
    assert e.value.code == "vault_too_new"
    assert v.read("concept", "before").id == "before"  # it still reads
    assert migrations.ensure(v).status == "too_new"


def test_an_older_keepfold_refuses_to_restore_a_rooms_backup(v, tmp_path, monkeypatch):
    to_rooms(v)
    zpath = tmp_path / "b.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr(vault_format.STAMP, (v.root / vault_format.STAMP).read_text(encoding="utf-8"))
    with zipfile.ZipFile(zpath) as z:
        assert checks._zip_stamp(z)["format"] == 2  # this code (format 2) takes it
        monkeypatch.setattr(vault_format, "CODE_FORMAT", 1)
        with pytest.raises(Exception, match="newer Keepfold"):
            checks._zip_stamp(z)
