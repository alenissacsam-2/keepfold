"""Sync gaps G3, G5 and G4: a bundle taken out of the folder (or hidden from a device by editing its
unsigned header) before the device applied it is mended by a catch-up; the first copy a device
joined with leaves the folder after its first ack. Temp homes and relay folders only."""

import json

import pytest
from sync_world import commit, edit, event_ids, log_event, pair
from test_sync_round import NOTE, _kid

from keepfold.sync import bundle, relay
from keepfold.vault import Vault


@pytest.fixture
def w(tmp_path, root):
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, NOTE)
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    return world


def _change(w, text: str) -> str:
    """A writes a page edit and an event, then runs a round; returns the event id."""
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + text + "\n")
        ev = log_event(w.vault("a"), text)
    assert w.sync("a").sent >= 1
    return ev["id"]


def _same(w, last: str, *eids: str) -> None:
    """The edited note is the same on both devices and each event is on b once (a's own events
    are not touched by b's bundle). Other pages hold derived status lines that differ."""
    w.sync("a")
    note = [w.vault(x).path_for("note", "zebra").read_text("utf-8") for x in "ab"]
    assert note[0] == note[1] and note[0].endswith(last + "\n")
    ids = event_ids(w.paths["b"])
    assert len(ids) == len(set(ids)) and set(eids) <= set(ids)
    assert len(event_ids(w.paths["a"])) == len(set(event_ids(w.paths["a"])))


def test_a_bundle_deleted_before_it_was_applied_is_mended_by_a_catch_up(w):
    kid_a = _kid(w, "a")
    first = _change(w, "one")
    relay.bundle_path(w.relay, kid_a, 1).unlink()  # a sync tool, a full drive, a person
    second = _change(w, "two")  # its `prev` names the lost bundle
    assert not w.sync("a").problems  # the round that finds the gap writes the catch-up
    r = w.sync("b")
    assert not r.problems and r.waiting == 0
    _same(w, "two", first, second)
    w.sync("a")  # b's ack lets a prune everything
    assert relay.bundle_seqs(w.relay, kid_a) == []


def test_the_only_bundle_lost_is_mended_too(w):
    kid_a = _kid(w, "a")
    first = _change(w, "one")
    relay.bundle_path(w.relay, kid_a, 1).unlink()
    assert w.sync("a").sent == 1  # no later bundle names the gap
    assert not w.sync("b").problems
    _same(w, "one", first)


def test_a_loss_is_mended_once_while_the_device_is_away(w):
    kid_a = _kid(w, "a")
    first = _change(w, "one")
    relay.bundle_path(w.relay, kid_a, 1).unlink()
    assert w.sync("a").sent == 1
    assert w.sync("a").sent == 0 and w.sync("a").sent == 0  # b has not come yet: no more copies
    assert relay.bundle_seqs(w.relay, kid_a) == [2]
    assert not w.sync("b").problems
    _same(w, "one", first)


def test_a_bundle_hidden_by_an_edited_to_hint_is_mended(w):
    kid_a, kid_b = _kid(w, "a"), _kid(w, "b")
    path = relay.bundle_path(w.relay, kid_a, 1)
    first = _change(w, "one")
    head, blob = path.read_bytes().split(b"\n", 1)
    doc = json.loads(head[len(bundle.MAGIC) :])
    doc["to"] = [kid_a]  # b dropped from the unsigned hint: b would skip bundle 1
    path.write_bytes(bundle.MAGIC + json.dumps(doc).encode() + b"\n" + blob)
    second = _change(w, "two")
    assert not w.sync("a").problems
    r = w.sync("b")
    assert not r.problems and r.waiting == 0
    _same(w, "two", first, second)
    assert kid_b not in doc["to"]


def test_a_device_that_joined_has_its_first_copy_removed_after_its_first_ack(w):
    kid_b = _kid(w, "b")
    folder = w.relay / kid_b
    assert (folder / relay.SNAPSHOT).is_file() and (folder / relay.SNAPSHOT_SIG).is_file()
    _change(w, "one")
    w.sync("a")
    assert (folder / relay.SNAPSHOT).is_file()  # b has not acked: the copy stays
    w.sync("b")  # applies and acks
    w.sync("a")
    assert not (folder / relay.SNAPSHOT).exists() and not (folder / relay.SNAPSHOT_SIG).exists()
