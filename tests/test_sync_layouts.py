"""O4: a forget reaches a device whose vault has the other folder layout (A legacy, B rooms-1),
both ways, and an older bundle cannot bring the page back. Pages travel as kind and id, and a
forgotten page is named by its legacy path (`vault.logical`), whatever folders hold it."""

import os

import pytest
from sync_world import commit, edit, log_event, pair

from keepfold import forget, vault_format, verify_forgotten
from keepfold.vault import Vault

PHRASE = "Royal Enfield Hunter"
PHRASE2 = "Giant Schnauzer Max"


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)


def to_rooms(v: Vault) -> None:
    """Move every kind folder to its room by hand and stamp the vault rooms-1."""
    for kind, room in Vault.ROOM_DIRS.items():
        src = v.root / Vault.KIND_DIRS[kind]
        if src.is_dir():
            (v.root / room).parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, v.root / room)
    with v.lock():
        vault_format.save(v, vault_format.with_layout(vault_format.state(v.root).stamp, "rooms-1"))


@pytest.fixture
def w(tmp_path, root):
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, f"# Bike\n\nI ride a {PHRASE}.\n")
    v.create_note("note", "dog", {"title": "Dog"}, f"# Dog\n\nMy {PHRASE2}.\n")
    commit(root)
    world = pair(tmp_path / "world", root)
    with world.on("b"):
        to_rooms(world.vault("b"))
    return world


def clean(w, who: str, text: str) -> int:
    return verify_forgotten.verify(w.paths[who], text, home=w.dev[who].home / ".keepfold")["exit"]


def test_the_two_vaults_really_have_different_layouts(w):
    a, b = w.vault("a").path_for("note", "bike"), w.vault("b").path_for("note", "bike")
    assert a.relative_to(w.paths["a"]) != b.relative_to(w.paths["b"]) and b.is_file()


def test_a_new_and_a_changed_page_cross_layouts(w):
    with w.on("a"):
        w.vault("a").create_note("note", "lion", {"title": "Lion"}, "# Lion\n\nmane\n")
        edit(w.vault("a"), "note", "bike", lambda t: t + "more\n")
    w.sync("a")
    assert w.sync("b").pages == 2
    assert "mane" in w.vault("b").path_for("note", "lion").read_text("utf-8")
    assert "more" in w.vault("b").path_for("note", "bike").read_text("utf-8")


def test_a_forget_on_the_legacy_device_deletes_the_page_on_the_rooms_device(w):
    with w.on("a"):
        log_event(w.vault("a"), PHRASE)
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
    w.sync("a")
    w.sync("b")
    assert not w.vault("b").path_for("note", "bike").is_file()
    assert w.vault("b").path_for("note", "dog").is_file()
    assert clean(w, "b", PHRASE) == 0


def test_a_forget_on_the_rooms_device_deletes_the_page_on_the_legacy_device(w):
    with w.on("b"):
        forget.forget(w.vault("b"), "dog", also=(PHRASE2,))
    w.sync("b")
    w.sync("a")
    assert not w.vault("a").path_for("note", "dog").is_file()
    assert clean(w, "a", PHRASE2) == 0


def test_an_older_bundle_cannot_bring_a_forgotten_page_back_across_layouts(w):
    with w.on("a"):
        edit(w.vault("a"), "note", "dog", lambda t: t + "A walk.\n")
    w.sync("a")  # written before B forgets
    with w.on("b"):
        forget.forget(w.vault("b"), "dog", also=(PHRASE2,))
    r = w.sync("b")
    assert r.refused >= 1 and not w.vault("b").path_for("note", "dog").is_file()
    assert clean(w, "b", PHRASE2) == 0
    with w.on("b"):
        edit(w.vault("b"), "note", "bike", lambda t: t + "B ride.\n")
    with w.on("a"):
        edit(w.vault("a"), "note", "bike", lambda t: t + "")  # no change
    w.sync("b")
    w.sync("a")
    assert not w.vault("a").path_for("note", "dog").is_file()
