"""Review fixes for sync: hostile relay files never crash a round, the header's `to` is only a
hint (never prunes), a skipped bundle is reported, peer events are type-checked."""

import json
import zlib

import pytest
from sync_world import edit, pair
from test_sync_round import NOTE, _kid

from keepfold.sync import apply, bundle, relay
from keepfold.vault import Vault, VaultError

DEEP = b"[" * 100000


@pytest.fixture
def w(tmp_path, root):
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, NOTE)
    from sync_world import commit

    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    return world


def _own_bundle(w, who="a", seq=1, pages=(), events=(), prev=None):
    """A validly signed bundle from `who` to both devices, with the given parts."""
    kids = sorted([_kid(w, "a"), _kid(w, "b")])
    me = _kid(w, who)
    with w.on(who):
        out = bundle.Bundle(
            me, seq, kids, prev or dict.fromkeys(kids, 0), "2026-12-24T10:00:00Z", None,
            list(events), list(pages),
        )  # fmt: skip
        return bundle.write(w.vault(who), w.relay, out)


def test_deeply_nested_json_is_damaged_not_a_crash(w):
    with pytest.raises(VaultError) as e:
        bundle._unzip(zlib.compress(DEEP), "x")  # an opened bundle's text
    assert e.value.code == "bundle_damaged"
    ack = w.relay / _kid(w, "a") / relay.ACKS
    relay.write_bytes(ack, b"[" * 16000)  # a relay file (cap 16 KiB)
    with pytest.raises(VaultError) as e:
        relay.read_json(ack, relay.SMALL_MAX)
    assert e.value.code == "relay_file_damaged"


def test_a_list_kind_page_is_refused_and_a_crashing_bundle_is_a_problem(w, monkeypatch):
    _own_bundle(w, pages=[{"kind": ["note"], "id": "x", "text": "t"}, {"kind": {}, "id": "y"}])
    r = w.sync("b")
    assert r.applied == 1 and r.refused == 2 and not r.problems
    _own_bundle(w, seq=2, prev={_kid(w, "a"): 1, _kid(w, "b"): 1})

    def boom(*a, **k):
        raise TypeError("hostile")

    monkeypatch.setattr(apply, "apply_bundle", boom)
    r = w.sync("b")  # no raise; the problem is named
    assert r.applied == 0 and "unexpected_error" in r.problems[0]


def test_a_bundle_header_to_alone_never_prunes(w):
    kid_a = _kid(w, "a")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "p\n")
    w.sync("a")
    path = relay.bundle_path(w.relay, kid_a, 1)
    head, blob = path.read_bytes().split(b"\n", 1)
    doc = json.loads(head[len(bundle.MAGIC) :])
    doc["to"] = []  # not signed: the hint can be rewritten by anyone with the folder
    path.write_bytes(bundle.MAGIC + json.dumps(doc).encode() + b"\n" + blob)
    r = w.sync("a")  # the edited bundle is mended by a catch-up (bundle 2), never pruned
    assert r.pruned == 0 and r.sent == 1 and relay.bundle_seqs(w.relay, kid_a) == [1, 2]


def test_a_bundle_hidden_by_the_header_hint_is_mended_not_stuck(w):
    kid_a = _kid(w, "a")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "p\n")
    w.sync("a")
    path = relay.bundle_path(w.relay, kid_a, 1)
    head, blob = path.read_bytes().split(b"\n", 1)
    doc = json.loads(head[len(bundle.MAGIC) :])
    doc["to"] = [kid_a]  # b dropped from the unsigned hint: b skips bundle 1
    path.write_bytes(bundle.MAGIC + json.dumps(doc).encode() + b"\n" + blob)
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "q\n")
    w.sync("a")  # sees the edit and sends b a catch-up that chains from what b applied
    r = w.sync("b")
    assert r.applied >= 1 and not r.problems and r.waiting == 0


@pytest.mark.parametrize("bad", [True, 1.0])
def test_v_and_seq_must_be_real_ints(bad):
    kid = "k" * 8
    good = {
        "v": 1, "signer": kid, "seq": 1, "to": [], "prev": {}, "t": "x", "events": [], "pages": [],
    }  # fmt: skip
    for key in ("v", "seq"):
        with pytest.raises(VaultError):
            bundle._checked({**good, key: bad}, kid, 1, [], "n")


@pytest.mark.parametrize(
    "extra", [{"source": 5}, {"predicted_p": 7}, {"predicted_p": True}, {"grader": []},
              {"grader": {"client": 3}}, {"grader": {"x": "y"}}, {"mode": ["a"]}],
)  # fmt: skip
def test_peer_events_with_wrong_typed_server_fields_are_refused(extra):
    ev = {
        "id": "01J0000000000000000000000A", "ts": "2026-12-24T10:00:00Z", "day": "2026-12-24",
        "session": "cli", "kind": "log", "source": "self",
    }  # fmt: skip
    assert apply._valid_event(ev)
    assert apply._valid_event({**ev, "predicted_p": 0.5, "grader": {"client": "a", "model": None}})
    assert not apply._valid_event({**ev, **extra})
