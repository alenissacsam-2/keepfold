"""D8 §3.2-3.3 (N4): a night write is a keyed `log` event in session import with source night,
at most 50 items an event, then the vault write, then the ledger row; a crash between the
steps redoes nothing twice, and a page changed meanwhile is left to its owner."""

import re
from datetime import datetime

import pytest
from conftest import events, note

from keepfold.night import ledger, record
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

NIGHT = datetime(2026, 11, 27, 23, 30).astimezone()  # local time: the Keepfold day 2026-11-27
HUBS = ("hub-a", "hub-b", "hub-c")


def hub(r, id, conv=False):
    body = f"# {id}\n\nHand text.\n"
    if conv:
        body += "\n## Conversations\n- 2026-01-01 · Gemini · [[old-chat|Old chat]]\n"
    note(r, f"notes/{id}.md", f'title: "{id}"\nkind: note\ntags: ["topic"]\nrelated: []\n', body)


def chat(r, id, folder="archive/chats", related=(), covers=()):
    rel = ", ".join(f'"[[{x}]]"' for x in related)
    cov = ", ".join(f'"[[{x}]]"' for x in covers)
    note(
        r,
        f"{folder}/{id}.md",
        f'title: "Chat {id}"\nkind: resource\nresource_type: other\n'
        f'status: reference\ncovers: [{cov}]\nrelated: [{rel}]\ndate: "2026-03-03"\n',
        f"# Chat {id}\n\nTimeline: [[2026-03-01]] · Source: Gemini · Date: 2026-03-03\n\n"
        f"**Me:** words of {id}\n",
    )


def build(r, n=4):
    """Three hubs (hub-c already lists a chat), `n` chats in archive/chats, one resource."""
    for h in HUBS:
        hub(r, h, conv=h == "hub-c")
    for k in range(n):
        chat(r, f"chat-{k}")
    chat(r, "res-0", folder="resources")
    note(r, "concepts/two-pointers.md", 'title: "Two pointers"\nkind: concept\n', "# Two\n")
    (r / ".keepfold").mkdir(exist_ok=True)
    return Vault(r)


def snap(r) -> dict:
    """Every file outside events/ and .keepfold/, as bytes."""
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for p in r.rglob("*")
        if p.is_file() and p.relative_to(r).parts[0] not in ("events", ".keepfold", ".git")
    }


def test_a_night_filing_is_a_keyed_import_event_then_the_write_then_done(tmp_path):
    v = build(tmp_path)
    before = (tmp_path / "archive/chats/chat-0.md").read_bytes()
    n = record.file(
        v, "file", [("chat-0", ["hub-a"]), ("chat-1", ["hub-b", "hub-c"])], ext="t0.1", now=NIGHT
    )
    assert n == {"done": 2}
    [e] = events(tmp_path)
    assert (e["kind"], e["session"], e["source"]) == ("log", "import", "night")
    assert re.fullmatch(r"night:file:[0-9a-f]{16}", e["key"])
    p = e["payload"]
    assert p["kind"] == "filed" and p["ext"] == "t0.1"
    it = p["items"][0]
    assert (it["page"], it["hubs"], it["prev"], it["how"]) == ("chat-0", ["hub-a"], [], "sure")
    assert it["was"] == record.text_hash(before.decode())
    assert it["hash"] == record.page_hash(v, "chat-0")  # the hash it predicted is what it wrote
    assert p["items"][1]["new"] == ["hub-b"]  # hub-c had a conversation list already
    assert p["items"][0]["new"] == ["hub-a"]
    assert "[[chat-0|" in (tmp_path / "notes/hub-a.md").read_text("utf-8")
    led = ledger.Ledger(v)
    assert led.get("file", "chat-0")["state"] == "done"
    assert led.get("file", "chat-0")["hash"] == it["hash"]
    led.close()


def test_a_second_run_adds_no_event_and_no_byte(tmp_path):
    v = build(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT)
    record.link(v, "extract", [("chat-0", ["two-pointers"])], now=NIGHT)
    tree, evs = snap(tmp_path), events(tmp_path)
    # filed already (the page moved on since: nothing to do); the linking's event is found by
    # the page's hash, so only its ledger row is marked again
    assert record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT) == {}
    assert record.link(v, "extract", [("chat-0", ["two-pointers"])], now=NIGHT) == {"done": 1}
    assert snap(tmp_path) == tree and events(tmp_path) == evs


def test_at_most_50_items_an_event(tmp_path, monkeypatch):
    assert record.BATCH == 50
    monkeypatch.setattr(record, "BATCH", 2)  # the same cut, on fewer pages
    v = build(tmp_path, n=5)
    record.file(v, "file", [(f"chat-{k}", ["hub-a"]) for k in range(5)], now=NIGHT)
    assert [len(e["payload"]["items"]) for e in events(tmp_path)] == [2, 2, 1]


def test_a_crash_after_the_event_redoes_only_the_writes(tmp_path, monkeypatch):
    v = build(tmp_path)
    apply, calls = record.APPLY["filed"], []

    def crash(vault, it):
        calls.append(it["page"])
        if it["page"] == "chat-1":
            raise KeyboardInterrupt  # the process dies between step 1 and step 2
        return apply(vault, it)

    monkeypatch.setitem(record.APPLY, "filed", crash)
    todo = [("chat-0", ["hub-a"]), ("chat-1", ["hub-b"])]
    with pytest.raises(KeyboardInterrupt):
        record.file(v, "file", todo, now=NIGHT)
    assert len(events(tmp_path)) == 1  # the event came first
    monkeypatch.setitem(record.APPLY, "filed", apply)
    assert record.file(v, "file", todo, now=NIGHT) == {"done": 2}  # the same event, settled
    assert calls == ["chat-0", "chat-1"]  # chat-0 was not placed again
    evs = events(tmp_path)
    assert len(evs) == 1 and record.page_hash(v, "chat-1") == evs[0]["payload"]["items"][1]["hash"]
    led = ledger.Ledger(v)
    assert {r["item"]: r["state"] for r in led.items("file")} == {
        "chat-0": "done",
        "chat-1": "done",
    }
    led.close()


def test_the_redo_leaves_a_page_changed_meanwhile_to_its_owner(tmp_path):
    v = build(tmp_path)
    with v.lock():
        it = record.filed_item(v, "chat-0", ["hub-a"], "sure")
    ev = record.log_items(v, "file", "filed", [it], now=NIGHT)
    p = tmp_path / "archive/chats/chat-0.md"
    p.write_bytes(p.read_bytes() + b"My own line.\n")  # a hand edit, test only
    edited = p.read_bytes()
    led = ledger.Ledger(v)
    assert record.settle(v, led, "file", ev) == {"changed": 1}
    assert p.read_bytes() == edited and led.get("file", "chat-0")["state"] == "owner"
    led.close()


def test_a_write_that_fails_is_marked_failed_and_the_batch_goes_on(tmp_path):
    v = build(tmp_path)
    with v.lock():
        items = [
            record.filed_item(v, "chat-0", ["hub-b"], "sure"),
            record.filed_item(v, "chat-1", ["hub-a"], "sure"),
        ]
    ev = record.log_items(v, "file", "filed", items, now=NIGHT)
    (tmp_path / "notes/hub-b.md").unlink()  # gone between the event and the write
    led = ledger.Ledger(v)
    assert record.settle(v, led, "file", ev) == {"failed": 1, "done": 1}
    assert (led.get("file", "chat-0")["state"], led.get("file", "chat-0")["why"]) == (
        "failed",
        "VaultError",
    )
    led.close()


def test_linking_adds_concepts_to_covers(tmp_path):
    v = build(tmp_path)
    assert record.link(v, "extract", [("chat-0", ["two-pointers", "arrays"])], now=NIGHT) == {
        "done": 1
    }
    [e] = events(tmp_path)
    assert e["payload"]["kind"] == "linked" and e["key"].startswith("night:extract:")
    assert e["payload"]["items"][0]["add"] == ["two-pointers", "arrays"]
    assert 'covers: ["[[two-pointers]]", "[[arrays]]"]' in (
        tmp_path / "archive/chats/chat-0.md"
    ).read_text("utf-8")


def test_private_pages_and_bad_hubs_log_nothing(tmp_path):
    v = build(tmp_path)
    note(
        tmp_path,
        "archive/chats/secret.md",
        'title: "S"\nkind: resource\nprivate: true\nrelated: []\ncovers: []\n',
        "# S\n",
    )
    for page, hubs in (("secret", ["hub-a"]), ("chat-0", ["chat-1"]), ("hub-a", ["hub-b"])):
        with pytest.raises(VaultError):
            record.file(v, "file", [(page, hubs)], now=NIGHT)
    with pytest.raises(VaultError):
        record.link(v, "extract", [("secret", ["two-pointers"])], now=NIGHT)
    assert events(tmp_path) == []


def test_a_proposal_is_logged_once(tmp_path):
    v = build(tmp_path)
    prop = {
        "pid": "ab12cd34ef56ab78",
        "type": "decision",
        "title": "Use SQLite",
        "before": "",
        "after": "Use SQLite for the cache",
        "sources": ["chat-0"],
        "why": "said twice",
        "ext": "t0.1",
    }
    a = record.propose(v, "extract", prop, now=NIGHT)
    b = record.propose(v, "extract", prop, now=NIGHT)
    assert a == b and len(events(tmp_path)) == 1
    assert (a["source"], a["session"], a["payload"]["kind"]) == ("night", "import", "proposed")


def test_the_ledger_rebuilds_done_from_the_night_events(tmp_path):
    v = build(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT)
    (tmp_path / ledger.PATH).unlink()
    for f in tmp_path.glob(".keepfold/night.sqlite-*"):
        f.unlink()
    led = ledger.Ledger(v)
    assert led.get("file", "chat-0")["state"] == "done"
    led.close()


def test_the_pass_name_is_a_token(tmp_path):
    v = build(tmp_path)
    with pytest.raises(ValueError):
        record.log_items(v, "bad pass", "filed", [], now=NIGHT)
    with pytest.raises(ValueError):
        record.propose(v, "extract", {"pid": ""}, now=NIGHT)
    assert events(tmp_path) == []
