"""O4: a forget on one device reaches the others, forgotten text never comes back from an older
bundle, and a revoked device's bundles are no longer opened. Two temp homes and a temp relay."""

import pytest
from sync_world import commit, edit, event_ids, log_event, pair

from keepfold import devicekeys as dk
from keepfold import forget, seal, sync_copies, verify_forgotten
from keepfold.events import EventLog
from keepfold.sync import bundle, engine, pairing, relay
from keepfold.vault import Vault, VaultError

PHRASE = "Royal Enfield Hunter"
BIKE = f"# Bike\n\nI ride a {PHRASE}.\n"


@pytest.fixture
def w(tmp_path, root):
    """A and B paired over a vault with the pages `zebra` and `bike`, and both synced."""
    v = Vault(root)
    v.create_note("note", "zebra", {"title": "Zebra"}, "# Zebra\n\nstripes\n")
    v.create_note("note", "bike", {"title": "Bike"}, BIKE)
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    return world


def clean(w, who: str) -> dict:
    """The vault folder and the home of device `who` scanned for the forgotten phrase."""
    return verify_forgotten.verify(w.paths[who], PHRASE, home=w.dev[who].home / ".keepfold")


def test_a_forget_on_a_deletes_the_page_on_b_and_nothing_is_left(w):
    with w.on("a"):
        log_event(w.vault("a"), PHRASE)
    w.sync("a")
    w.sync("b")
    assert (w.vault("b").path_for("note", "bike")).is_file()
    assert clean(w, "b")["exit"] == 1  # the page and the event hold it before the forget
    with w.on("a"):
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
    assert clean(w, "a")["exit"] == 0
    w.sync("a")
    w.sync("b")
    assert not w.vault("b").path_for("note", "bike").is_file()
    with w.on("b"):
        served = [e for e in EventLog(w.vault("b")).iter_events() if "[forgotten]" in str(e)]
    assert served and PHRASE not in str(served)
    assert clean(w, "b")["exit"] == 0, clean(w, "b")["found"]
    w.sync("a")  # and it does not come back through the next round
    assert not w.vault("a").path_for("note", "bike").is_file()
    assert not w.vault("b").path_for("note", "bike").is_file()


def test_an_older_bundle_with_the_forgotten_page_is_refused(w):
    with w.on("b"):
        edit(w.vault("b"), "note", "bike", lambda t: t + "More about the bike.\n")
    w.sync("b")  # a bundle written before B knows of any forget
    with w.on("a"):
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
    r = w.sync("a")
    assert r.applied == 1 and r.refused >= 1 and r.pages == 0
    assert not w.vault("a").path_for("note", "bike").is_file()
    assert clean(w, "a")["exit"] == 0
    w.sync("b")
    assert not w.vault("b").path_for("note", "bike").is_file()
    assert clean(w, "b")["exit"] == 0


def test_a_forgotten_phrase_in_another_page_or_an_event_of_an_old_bundle_does_not_arrive(w):
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + f"My {PHRASE} again.\n")
        log_event(w.vault("b"), f"{PHRASE} again")
    w.sync("b")
    with w.on("a"):
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
    r = w.sync("a")
    assert r.refused >= 1 and r.events == 1
    assert clean(w, "a")["exit"] == 0, clean(w, "a")["found"]
    assert "again" not in w.vault("a").path_for("note", "zebra").read_text("utf-8")


def test_a_device_without_the_forget_key_applies_nothing_of_a_bundle_that_needs_it(w, monkeypatch):
    with w.on("a"):
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
        log_event(w.vault("a"), "after the forget")
    w.sync("a")
    monkeypatch.setattr(bundle, "open_keys", lambda *a: [])  # the keys never reach B
    r = w.sync("b")
    assert r.applied == 0 and r.problems and "key_missing" in r.problems[0]
    assert w.vault("b").path_for("note", "bike").is_file()  # nothing was applied half way


def test_a_revoked_device_gets_no_new_bundle_and_its_unapplied_ones_are_refused(w):
    w.add("c", "Tablet")
    kid_a, kid_b, kid_c = _kid(w, "a"), _kid(w, "b"), _kid(w, "c")
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + "from b\n")
    w.sync("b")  # written before the revoke, not yet applied by A or C
    with w.on("a"):
        pairing.revoke(w.vault("a"), w.relay, kid_b)
        edit(w.vault("a"), "note", "zebra", lambda t: t + "after the revoke\n")
    r = w.sync("a")
    assert r.applied == 0 and "from b" not in page_text(w, "a")
    assert relay.bundle_seqs(w.relay, kid_b) == []  # a revoked device's bundles are removed
    assert r.sent == 1
    assert sorted(bundle.addressed_to(w.relay, kid_a, 1)) == sorted([kid_a, kid_c])  # not B
    r = w.sync("c")
    assert r.applied == 1 and "after the revoke" in page_text(w, "c")
    with w.on("b"):  # B cannot open it, and its own round is refused
        blob = relay.bundle_path(w.relay, kid_a, 1).read_bytes().split(b"\n", 1)[1]
        with pytest.raises(VaultError):
            seal.open_bytes(blob, [dk.my_identity()])
        with pytest.raises(VaultError) as e:
            engine.sync_now(w.vault("b"), w.relay)
        assert e.value.code == "device_not_enrolled"


def test_a_revoked_device_that_missed_the_revoke_cannot_get_a_bundle_in(w, monkeypatch):
    """B never pulls the new list, so it still writes (to a stale list); A and C refuse it."""
    w.add("c", "Tablet")
    kid_b, kid_c = _kid(w, "b"), _kid(w, "c")
    w.sync("b")  # B learns of C
    with w.on("a"):
        pairing.revoke(w.vault("a"), w.relay, kid_b)
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + "late from b\n")
        monkeypatch.setattr(pairing, "sync_list", lambda v, f: dk.devices(v))  # no list pull
        assert engine.sync_now(w.vault("b"), w.relay).sent == 1
        monkeypatch.undo()
    assert relay.bundle_seqs(w.relay, kid_b) == [1]
    with w.on("c"):
        pairing.sync_list(w.vault("c"), w.relay)  # every round starts by pulling the list
        with pytest.raises(VaultError) as e:
            bundle.open_bundle(w.vault("c"), w.relay, kid_b, 1, kid_c)
        assert e.value.code == "bundle_signer"
    for who in ("a", "c"):
        r = w.sync(who)
        assert r.applied == 0 and "late from b" not in page_text(w, who)
    assert relay.bundle_seqs(w.relay, kid_b) == []  # a live device removed it


def test_a_bundle_signed_by_a_revoked_device_is_not_opened(w):
    w.add("c", "Tablet")
    kid_a, kid_b = _kid(w, "a"), _kid(w, "b")
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + "b\n")
    w.sync("b")
    with w.on("a"):
        pairing.revoke(w.vault("a"), w.relay, kid_b)
        with pytest.raises(VaultError) as e:
            bundle.open_bundle(w.vault("a"), w.relay, kid_b, 1, kid_a)
    assert e.value.code == "bundle_signer"


def page_text(w, who) -> str:
    return w.vault(who).path_for("note", "zebra").read_text("utf-8")


def _kid(w, who) -> str:
    with w.on(who):
        return dk.my_kid()


def test_event_files_hold_each_event_once_after_a_forget_round_trip(w):
    with w.on("a"):
        log_event(w.vault("a"), "plain")
        forget.forget(w.vault("a"), "bike", also=(PHRASE,))
    for who in ("a", "b", "a", "b"):
        w.sync(who)
    for who in ("a", "b"):
        ids = event_ids(w.paths[who])
        assert len(ids) == len(set(ids))


def test_a_forget_on_a_renames_the_slug_id_page_on_b_to_the_same_new_id(tmp_path, root):
    """A page whose id holds the forgotten words (`royal-enfield-hunter-service`) is renamed by
    the forget on A to a neutral id; B applying the ledger renames its copy to the same id (a
    hash of the old one), so the two agree and the old id is nowhere on B."""
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, BIKE)
    v.create_note(
        "note", "royal-enfield-hunter-service", {"title": "Service"}, "# Service\n\nOil.\n"
    )
    v.create_note(
        "note", "zebra", {"title": "Zebra"}, "# Zebra\n\nSee [[royal-enfield-hunter-service]].\n"
    )
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    old = "royal-enfield-hunter-service"
    with world.on("a"):
        forget.forget(world.vault("a"), "bike", also=(PHRASE,))
    (new,) = [p.stem for p in (world.paths["a"] / "notes").glob("page-*.md")]
    world.sync("a")
    world.sync("b")
    b = world.paths["b"]
    assert sorted(p.stem for p in (b / "notes").glob("*.md")) == sorted(["zebra", new])
    assert f"[[{new}]]" in (b / "notes" / "zebra.md").read_text("utf-8")
    assert clean(world, "b")["exit"] == 0, clean(world, "b")["found"]
    raw = b"".join(
        p.read_bytes() for p in b.rglob("*") if p.is_file() and ".git" not in p.relative_to(b).parts
    )
    assert old.encode() not in raw
    world.sync("a")  # and a later round brings neither id back on either device
    for who in "ab":
        assert sorted(p.stem for p in (world.paths[who] / "notes").glob("*.md")) == sorted(
            ["zebra", new]
        )


def test_a_page_b_edited_meanwhile_is_kept_as_a_conflict_copy_of_the_new_id(tmp_path, root):
    """B edited the slug-id page before it applied the forget. A's deletion of the old id does
    not apply there, so the ledger's apply gives it the new id, which A's copy already holds:
    B's edit is kept beside it as a conflict copy (scrubbed, no old id), nothing is overwritten,
    and neither the old id nor the forgotten words are left on B or go back to A."""
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, BIKE)
    v.create_note("note", "royal-enfield-hunter-service", {"title": "S"}, "# Service\n\nOil.\n")
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    with world.on("b"):
        edit(
            world.vault("b"),
            "note",
            "royal-enfield-hunter-service",
            lambda t: t + f"More oil for my {PHRASE}.\n",
        )
    with world.on("a"):
        forget.forget(world.vault("a"), "bike", also=(PHRASE,))
    (new,) = [p.stem for p in (world.paths["a"] / "notes").glob("page-*.md")]
    for who in "abab":
        world.sync(who)
    a, b = (world.paths[x] / "notes" for x in "ab")
    assert [p.stem for p in a.glob("*.md")] == [new]
    assert (b / f"{new}.md").read_text("utf-8") == (a / f"{new}.md").read_text("utf-8")
    (copy,) = [p for p in b.glob("*.md") if p.stem != new]  # B's edit, kept apart
    assert copy.name.startswith(f"{new}.sync-conflict-")
    kept = copy.read_text("utf-8")
    assert "More oil for my [forgotten]." in kept and PHRASE not in kept
    assert sync_copies.original(copy.name) == f"{new}.md"
    for who in "ab":
        assert clean(world, who)["exit"] == 0, (who, clean(world, who)["found"])


def test_identical_content_under_the_new_id_just_drops_the_old_file(tmp_path, root):
    """The first test above, with B not having edited the page: one file, no copy."""
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, BIKE)
    v.create_note("note", "royal-enfield-hunter-service", {"title": "S"}, "# Service\n\nOil.\n")
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    with world.on("a"):
        forget.forget(world.vault("a"), "bike", also=(PHRASE,))
    for who in "abab":
        world.sync(who)
    assert len(list((world.paths["b"] / "notes").glob("*.md"))) == 1
