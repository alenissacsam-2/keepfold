"""O4: incremental sealed sync between two paired devices. Two temp homes, a temp relay folder,
the demo-sized `root` vault: no real ~/.keepfold, no network."""

import json
import re

import pytest
from conftest import has_plain_magic
from sync_world import commit, edit, event_ids, log_event, pages, pair

from keepfold import devicekeys as dk
from keepfold.sync import bundle, engine, relay
from keepfold.vault import VaultError

NOTE = "# Zebra\n\nstripes\n"


@pytest.fixture
def w(tmp_path, root):
    """A and B paired over a vault that holds one page `zebra`, committed on both."""
    from keepfold.vault import Vault

    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, NOTE)
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    return world


def page(w, who, kind="note", page_id="zebra") -> str:
    return w.vault(who).path_for(kind, page_id).read_text("utf-8")


def test_a_new_page_and_an_event_arrive(w):
    with w.on("a"):
        w.vault("a").create_note("note", "lion", {"title": "Lion"}, "# Lion\n\nmane\n")
        ev = log_event(w.vault("a"), "lions")
    assert w.sync("a").sent == 1
    r = w.sync("b")
    assert r.applied == 1 and r.pages == 1 and r.events == 1 and not r.problems
    assert "mane" in page(w, "b", page_id="lion")
    assert ev["id"] in event_ids(w.paths["b"])
    assert event_ids(w.paths["b"]).count(ev["id"]) == 1


def test_edits_to_different_pages_both_arrive(w):
    with w.on("a"):
        w.vault("a").create_note("note", "ant", {"title": "Ant"}, "# Ant\n")
    with w.on("b"):
        w.vault("b").create_note("note", "bee", {"title": "Bee"}, "# Bee\n")
    w.sync("a")
    w.sync("b")
    w.sync("a")
    assert pages(w.paths["a"]) == pages(w.paths["b"])
    assert "Bee" in page(w, "a", page_id="bee") and "Ant" in page(w, "b", page_id="ant")


def test_an_unchanged_vault_sends_nothing_and_a_repeat_changes_nothing(w):
    assert w.sync("a").sent == 0 and w.sync("b").sent == 0
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "more\n")
    assert w.sync("a").sent == 1
    assert w.sync("a").sent == 0
    before = pages(w.paths["b"])
    w.sync("b")
    assert pages(w.paths["b"]) != before
    after = pages(w.paths["b"])
    assert w.sync("b").applied == 0 and pages(w.paths["b"]) == after


def test_an_edit_that_only_adds_lines_on_both_devices_merges(w):
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t.replace("# Zebra\n", "# Zebra\n\nfirst\n"))
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + "\nlast\n")
    w.sync("a")
    r = w.sync("b")
    assert r.conflicts == 1 and r.settled == 1
    w.sync("a")
    merged = page(w, "b")
    assert "first" in merged and "last" in merged and "stripes" in merged
    assert page(w, "a") == merged
    assert not [p for p in pages(w.paths["b"]) if "sync-conflict" in p]


def test_a_real_clash_leaves_both_texts_and_no_markers(w):
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t.replace("stripes", "black and white"))
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t.replace("stripes", "horses"))
    w.sync("a")
    r = w.sync("b")
    assert r.conflicts == 1 and r.settled == 0
    copies = [p for p in pages(w.paths["b"]) if "sync-conflict" in p]
    assert len(copies) == 1
    assert "black and white" in (w.paths["b"] / copies[0]).read_text("utf-8")
    assert "horses" in page(w, "b")  # the page is the person's own, untouched
    for p in pages(w.paths["b"]):
        assert not re.search(
            r"^(<<<<<<<|=======|>>>>>>>)", (w.paths["b"] / p).read_text("utf-8"), re.MULTILINE
        )
    w.sync("a")
    assert "black and white" in page(w, "a") and "horses" in (
        w.paths["a"] / [p for p in pages(w.paths["a"]) if "sync-conflict" in p][0]
    ).read_text("utf-8")


def test_a_replayed_or_old_bundle_is_refused(w):
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "one\n")
    w.sync("a")
    kid_a = w.dev["a"] and _kid(w, "a")
    old = relay.bundle_path(w.relay, kid_a, 1)
    saved = old.read_bytes()
    w.sync("b")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "two\n")
    w.sync("a")
    w.sync("b")
    here = page(w, "b")
    old.write_bytes(saved)  # the first bundle again
    assert w.sync("b").applied == 0 and page(w, "b") == here
    # the old bundle under a new number: the number inside it does not match
    relay.bundle_path(w.relay, kid_a, 9).write_bytes(saved)
    r = w.sync("b")
    assert r.applied == 0 and r.problems and "bundle_damaged" in r.problems[0]
    assert page(w, "b") == here


def _kid(w, who) -> str:
    with w.on(who):
        return dk.my_kid()


def test_a_bundle_from_an_unknown_signer_or_with_a_bad_signature_is_refused(w):
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "x\n")
    w.sync("a")
    kid_a = _kid(w, "a")
    path = relay.bundle_path(w.relay, kid_a, 1)
    raw = path.read_bytes()
    head, blob = raw.split(b"\n", 1)
    doc = json.loads(head[len(bundle.MAGIC) :])
    doc["sig"] = "00" * 64
    path.write_bytes(bundle.MAGIC + json.dumps(doc).encode() + b"\n" + blob)
    r = w.sync("b")
    assert r.applied == 0 and "bundle_signature" in r.problems[0]
    path.write_bytes(raw[:200])  # cut short
    assert "bundle_damaged" in w.sync("b").problems[0]
    path.write_bytes(raw)
    assert w.sync("b").applied == 1  # the real one still applies


def test_a_huge_bundle_file_is_not_read(w):
    kid_a = _kid(w, "a")
    big = relay.bundle_path(w.relay, kid_a, 1)
    big.parent.mkdir(exist_ok=True)
    with open(big, "wb") as f:
        f.truncate(relay.BUNDLE_MAX + 10)
    r = w.sync("b")
    assert r.problems and "relay_file_too_big" in r.problems[0]


def test_the_relay_holds_ciphertext_only_after_a_sync(w):
    canary = "QUOKKA-CANARY-77"
    with w.on("a"):
        w.vault("a").create_note("note", "quokka", {"title": "Quokka"}, f"# Quokka\n\n{canary}\n")
        log_event(w.vault("a"), canary)
    w.sync("a")
    w.sync("b")
    names = sorted(p.relative_to(w.relay).as_posix() for p in w.relay.rglob("*") if p.is_file())
    assert any(n.endswith(".bundle") for n in names)
    secrets = [s for d in ("a", "b") for s in w.dev[d].secrets()]
    for p in w.relay.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert not has_plain_magic(data, canary.encode(), b"Quokka")
            assert not any(s in data or s.hex().encode() in data for s in secrets)
    assert (w.relay / _kid(w, "b") / "acks.json").is_file()


def test_bundles_are_pruned_once_every_live_device_applied_them(w):
    kid_a = _kid(w, "a")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "p\n")
    w.sync("a")
    assert relay.bundle_seqs(w.relay, kid_a) == [1]
    w.sync("b")  # applies and acks
    assert relay.bundle_seqs(w.relay, kid_a) == [1]  # a prunes at its next round
    r = w.sync("a")
    assert r.pruned == 1 and relay.bundle_seqs(w.relay, kid_a) == []
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "q\n")
    w.sync("a")
    assert relay.bundle_seqs(w.relay, kid_a) == [2]  # numbers are not used again
    assert w.sync("b").applied == 1 and "q" in page(w, "b")


def test_a_bundle_that_has_not_arrived_makes_the_next_one_wait(w):
    kid_a = _kid(w, "a")
    for text in ("1\n", "2\n"):
        with w.on("a"):
            edit(w.vault("a"), "note", "zebra", lambda t, text=text: t + text)
        w.sync("a")
    first = relay.bundle_path(w.relay, kid_a, 1)
    held = first.read_bytes()
    first.unlink()  # the sync tool has not delivered it yet
    r = w.sync("b")
    assert r.applied == 0 and r.waiting == 1 and not r.problems
    first.write_bytes(held)
    assert w.sync("b").applied == 2 and page(w, "b").endswith("1\n2\n")


def test_a_second_round_at_the_same_time_is_refused(w):
    with w.on("a"):
        v = w.vault("a")
        with v.job_lock(engine.LOCK, 1.0, "x"):
            other = w.vault("a")
            import threading

            err = []

            def run():
                try:
                    with w.on("a"):
                        engine.sync_now(other, w.relay)
                except VaultError as e:
                    err.append(e.code)

            t = threading.Thread(target=run)
            t.start()
            t.join(10)
    assert err == ["busy"]


def test_many_pages_go_in_several_bundles_and_all_arrive(w, monkeypatch):
    monkeypatch.setattr(bundle, "CHUNK_BYTES", 2000)
    with w.on("a"):
        for i in range(12):
            w.vault("a").create_note("note", f"p{i}", {"title": f"P{i}"}, "x" * 700)
    r = w.sync("a")
    assert r.sent > 3
    w.sync("b")
    assert pages(w.paths["a"]).keys() == pages(w.paths["b"]).keys()


def test_sync_is_a_routine_every_ten_minutes_and_runs_a_round(w):
    from keepfold import routines

    assert routines.parse_trigger("every 10m") == ("every", ("10", "m"))
    with w.on("a"):
        v = w.vault("a")
        engine.schedule(v)
        engine.schedule(v)  # once only
        rules = [r for r in routines.load(v) if r["id"] == "sync"]
        assert len(rules) == 1 and "error" not in rules[0] and "sync" in routines.actions()
        assert routines.parse_trigger(rules[0]["trigger"])[0] == "every"


def test_an_ack_that_is_not_signed_by_the_device_prunes_nothing(w):
    kid_a, kid_b = _kid(w, "a"), _kid(w, "b")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t + "p\n")
    w.sync("a")
    acks = relay.bundle_path(w.relay, kid_b, 1).parent / relay.ACKS
    for doc in ({"v": 1, "acks": {kid_a: 99}}, {"v": 1, "acks": {kid_a: 99}, "sig": "00" * 64}):
        relay.write_json(acks, doc)
        assert w.sync("a").pruned == 0 and relay.bundle_seqs(w.relay, kid_a) == [1]
    w.sync("b")  # the real, signed ack
    assert w.sync("a").pruned == 1
