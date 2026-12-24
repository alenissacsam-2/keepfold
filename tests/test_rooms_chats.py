"""The chat archive and the generators (rollups, catalog signature, prime attempt, the forget
sweep's own pages, gen_vault) work in both layouts: the legacy folders, and the room folders of a
vault stamped rooms-1. Each test builds its vault; the rooms ones move the folders by hand."""

import pytest
from conftest import git, note
from rooms_util import move_to_rooms

from keepfold import catalog, chat_archive, doctor, rollups, session, vault_format
from keepfold.forget import sweep
from keepfold.prime import attempt
from keepfold.vault import CHAT_ARCHIVE, Vault

pytestmark = pytest.mark.usefixtures("home")

CHATS = {"legacy": CHAT_ARCHIVE, "rooms": Vault.ROOM_CHATS}
RESOURCES = {"legacy": "resources", "rooms": "8-episodes/resources"}


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)


def _chat(root, id):
    note(
        root,
        f"resources/{id}.md",
        f'title: "{id}"\nkind: "resource"\n',
        f"# {id}\n\nTimeline: · Source: Claude · Date: 2026-11-10\n\n**Me:** pointers\n",
    )


@pytest.fixture(params=["legacy", "rooms"])
def layout(request):
    return request.param


@pytest.fixture
def chats(root_committed, layout):
    """Two chat pages, a book and a note, committed; in the room folders for `rooms`."""
    r = root_committed
    vault_format.write_stamp(Vault(r), created=True)
    _chat(r, "chat-cars")
    _chat(r, "chat-trip")
    note(r, "resources/book.md", 'title: "Book"\nkind: "resource"\n', "# Book\n")
    note(r, "notes/trip.md", 'title: "Trip"\nkind: "note"\n', "# Trip\n\nSee [[chat-cars]].\n")
    if layout == "rooms":
        move_to_rooms(Vault(r))
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "pages")
    return r


# --- the chat archive ------------------------------------------------------------------------


def test_the_archive_moves_chats_to_the_layouts_chat_folder_and_back(chats, layout):
    v = Vault(chats)
    chat_dir, main = CHATS[layout], RESOURCES[layout]
    assert v.chat_home() == chat_dir and chat_archive.folder(v) == chat_dir
    assert chat_archive.move(v, dry_run=True)["ids"] == ["chat-cars", "chat-trip"]

    r = chat_archive.move(v)
    assert r["ids"] == ["chat-cars", "chat-trip"] and r["kept"] == []
    assert "git rm --cached" in r["git"] and "2 pages" in r["git"]
    assert sorted(p.stem for p in (chats / chat_dir).glob("*.md")) == ["chat-cars", "chat-trip"]
    assert (chats / main / "book.md").is_file()  # not a chat: stays
    assert chat_dir + "/" in (chats / ".gitignore").read_text("utf-8").splitlines()
    tracked = git(chats, "ls-files").splitlines()
    assert f"{main}/book.md" in tracked and not any("chat-" in t for t in tracked)
    assert chat_dir in git(chats, "log", "-1", "--format=%s")
    assert v.path_for("resource", "chat-cars") == chats / chat_dir / "chat-cars.md"
    assert chat_archive.last_move(v)["folder"] == chat_dir + "/"

    r = chat_archive.move(v, undo=True)
    assert r["ids"] == ["chat-cars", "chat-trip"] and "committed them back" in r["git"]
    assert not list((chats / chat_dir).glob("*.md"))
    assert {f"{main}/chat-cars.md", f"{main}/chat-trip.md"} <= set(
        git(chats, "ls-files").splitlines()
    )


def test_a_new_chat_page_goes_to_the_layouts_chat_folder(chats, layout):
    v = Vault(chats)
    path = v.create_note(
        "resource", "chat-new", {"title": "New"}, "# New", folder=chat_archive.folder(v)
    )
    assert path.parent == chats / CHATS[layout]


@pytest.mark.parametrize("layout", ["rooms"])
def test_a_half_moved_vault_moves_chats_from_both_resource_folders(chats):
    """A sync straggler: a chat page in the legacy folder of a rooms vault moves like the rest."""
    _chat(chats, "chat-late")  # in resources/, where a legacy device wrote it
    assert chat_archive.move(Vault(chats))["ids"] == ["chat-cars", "chat-late", "chat-trip"]
    assert (chats / Vault.ROOM_CHATS / "chat-late.md").is_file()


def test_the_commit_never_adds_a_chat_file_even_with_the_ignore_line_missing(chats, layout):
    (chats / ".gitignore").write_bytes(b".keepfold/*\n")
    v = Vault(chats)
    v.create_note("resource", "chat-n", {"title": "N"}, "# N", folder=CHATS[layout])
    v.create_note("note", "plain", {"title": "Plain", "kind": "note"}, "# Plain")
    assert session._commit(v, "keepfold: test", v.wrote_since(0))
    tracked = git(chats, "ls-files").splitlines()
    assert any(t.endswith("/plain.md") for t in tracked)
    assert not any("chat-n.md" in t for t in tracked)


def test_doctor_checks_the_layouts_chat_folder(chats, layout):
    assert doctor.check_chat_archive_git(chats)[0] == "WARN"  # not ignored yet
    chat_archive.ensure_ignored(Vault(chats))
    status, _, detail, _ = doctor.check_chat_archive_git(chats)
    assert status == "PASS" and CHATS[layout] in detail
    git(chats, "add", "-f", "-A")  # a chat page tracked anyway
    git(chats, "commit", "-q", "-m", "oops")
    v = Vault(chats)
    v.create_note("resource", "chat-x", {"title": "X"}, "# X", folder=CHATS[layout])
    git(chats, "add", "-f", CHATS[layout])
    assert doctor.check_chat_archive_git(chats)[0] == "WARN"


# --- the generators --------------------------------------------------------------------------


def test_rollups_are_written_to_the_layouts_folder(root, layout):
    v = Vault(root)
    vault_format.write_stamp(v, created=True)
    note(root, "notes/helm.md", "title: Helm\ndate: 2026-11-17\n", "# Helm\n\nkubernetes.")
    if layout == "rooms":
        move_to_rooms(v)
    out = rollups.run(v)
    assert out["written"] > 0
    here = "9-machine/rollups" if layout == "rooms" else "rollups"
    assert (root / here / "rollup-2026-11.md").is_file()
    assert not (root / ("rollups" if layout == "rooms" else "9-machine")).exists()
    assert rollups.run(v) is None  # nothing changed: no rewrite


def test_the_catalog_signature_sees_a_concept_page_in_the_room_folder(root, layout):
    v = Vault(root)
    vault_format.write_stamp(v, created=True)
    if layout == "rooms":
        move_to_rooms(v)
    before = catalog._signature(v)
    note(root, f"{v.home('concept')}/zz-new.md", "title: Z\n", "# Z")
    assert catalog._signature(v) != before


def test_the_prime_hook_finds_a_problem_page_in_either_layout(root, layout):
    v = Vault(root)
    vault_format.write_stamp(v, created=True)
    if layout == "rooms":
        move_to_rooms(v)
    got = attempt._best_problem(v, "i am stuck on lc-1 two sum")
    assert got == "lc-1"


def test_the_forget_sweep_covers_the_own_pages_of_both_layouts():
    assert {"sessions", "rollups", "4-knowledge/sessions", "9-machine/rollups"} <= set(
        sweep.OWN_DIRS
    )
    assert set(sweep.CHAT_DIRS) == {"archive/chats", "8-episodes/chats"}
