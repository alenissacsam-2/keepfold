"""P1-02 Silo Diff and first-run trust: pasted memory lists of two or three AI apps give
only-A, only-B, shared and "they disagree"; merging goes to Review as proposals; the Welcome note
is a normal page `sample remove` deletes; a first prime toasts within 2 s; every import card has
its two Source Dial lines; Status counts the index against the notes.
Fixture vaults only."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from test_app import app as app
from test_app import call
from test_app import vault as vault

from keepfold import i18n, sample, source_dial, xray
from keepfold.app import actions
from keepfold.app.status import board, facts
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.review import silo
from keepfold.vault import Vault, is_private

pytestmark = pytest.mark.usefixtures("home")

CHATGPT = """- Lives in Pune
- Prefers dark mode
- Studies 3 hours a day
- Allergic to peanuts
"""
CLAUDE = """1. Lives in Pune.
2. Does not prefer dark mode
3. Studies 5 hours a day
4. Plays the violin
"""
GEMINI = "Allergic to peanuts\nPlays the violin\nTrains for a marathon\n"


def test_three_lists_give_shared_only_and_disagree():
    out = silo.diff({"chatgpt": CHATGPT, "claude": CLAUDE, "gemini": GEMINI})
    shared = {s["text"]: set(s["tools"]) for s in out["shared"]}
    assert shared["Lives in Pune"] == {"chatgpt", "claude"}
    assert shared["Allergic to peanuts"] == {"chatgpt", "gemini"}
    assert shared["Plays the violin"] == {"claude", "gemini"}
    assert out["only"] == {"chatgpt": [], "claude": [], "gemini": ["Trains for a marathon"]}
    pairs = {(d["a"]["text"], d["b"]["text"]): d["why"] for d in out["disagree"]}
    assert pairs["Prefers dark mode", "Does not prefer dark mode"] == "opposite"
    assert pairs["Studies 3 hours a day", "Studies 5 hours a day"] == "differs"
    assert not out["cut"]


def test_a_line_in_a_disagreement_is_in_no_only_bucket_and_a_long_list_is_cut():
    out = silo.diff({"chatgpt": "Prefers dark mode", "claude": "Does not prefer dark mode"})
    assert out["only"] == {"chatgpt": [], "claude": []} and len(out["disagree"]) == 1
    many = "\n".join(f"fact number {i} word{i}" for i in range(silo.LINES_MAX + 5))
    assert silo.diff({"chatgpt": many, "claude": "x"})["cut"] == ["chatgpt"]


def test_the_route_checks_its_input_and_writes_nothing(app, vault):
    lists = {"chatgpt": CHATGPT, "claude": CLAUDE}
    before = EventLog(Vault(vault)).signature()
    st, got, *_ = call(app, "POST", "/api/silo", {"lists": lists})
    assert st == 200 and got["shared"] and got["disagree"]
    assert call(app, "POST", "/api/silo", {"lists": {"chatgpt": CHATGPT}})[0] == 400  # one list
    assert call(app, "POST", "/api/silo", {"lists": {"nope": "a", "claude": "b"}})[0] == 400
    assert call(app, "POST", "/api/silo", {})[0] == 400
    assert EventLog(Vault(vault)).signature() == before


def test_merge_waits_in_review_until_a_click(app, vault):
    line = "Trains for a marathon"
    pages = (
        {p: p.read_bytes() for p in (vault / "me").glob("*.md")} if (vault / "me").is_dir() else {}
    )
    st, got, *_ = call(app, "POST", "/api/silo/merge", {"lines": [line]})
    assert st == 200 and got["proposed"] == 1
    assert {p: p.read_bytes() for p in pages} == pages  # no about-me page changed
    review = call(app, "GET", "/api/review")[1]
    assert line in str(review)
    assert call(app, "POST", "/api/silo/merge", {"lines": []})[0] == 400
    assert call(app, "POST", "/api/silo/merge", {"lines": [3]})[0] == 400


def test_the_welcome_note_is_not_private_and_sample_remove_takes_it_away(tmp_path):
    v = Vault(tmp_path / "v")
    v.root.mkdir()
    assert sample.seed_welcome(v) is True and sample.seed_welcome(v) is False
    note = v.read("note", sample.WELCOME_ID)
    assert not is_private(note) and note.fields["sample"] is True
    for word in ("offline", "resume", "Link an AI app"):
        assert word.casefold() in note.body.casefold()
    removed, _ = sample.remove(v)
    assert any(r.endswith(f"{sample.WELCOME_ID}.md") for r in removed)
    assert not v.path_for("note", sample.WELCOME_ID).exists()


def test_a_first_prime_toasts_within_two_seconds_and_only_once(app, vault):
    v = Vault(vault)
    since = "2000-01-01T00:00:00Z"
    assert call(app, "GET", f"/api/receipts/asks?since={since}")[1] == {"asks": []}
    t0 = time.monotonic()
    xray.record(v, "keepfold_prime", "claude-ai", {"hub": ["a", "b"], "me": ["me/profile"]}, {}, 90)
    xray.record(v, "keepfold_prime", "claude-ai", {"hub": ["c"]}, {}, 30)  # not its first
    xray.record(v, "keepfold_prime", "keepfold-app", {"hub": ["c"]}, {}, 30)  # not an AI app
    deadline = t0 + 2
    got = []
    while time.monotonic() < deadline and not got:
        got = call(app, "GET", f"/api/receipts/asks?since={since}")[1]["asks"]
        time.sleep(0.05)
    assert time.monotonic() < deadline
    assert [(a["client"], a["lines"]) for a in got] == [("Claude Desktop", 3)]
    later = (datetime.now(UTC) + timedelta(seconds=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert call(app, "GET", f"/api/receipts/asks?since={later}")[1]["asks"] == []
    assert call(app, "GET", "/api/receipts/asks?since=yesterday")[0] == 400


def test_every_import_card_has_its_two_lines_and_none_names_a_private_item():
    dial = source_dial.dial()
    assert set(dial) >= set(actions.TIERED)  # every tiered source...
    assert {"claude", "chatgpt", "gemini", "perplexity", "google-activity"} <= set(
        dial
    )  # ...and chats
    with i18n.english():
        for source, pair in source_dial.dial().items():
            assert set(pair) == {"enters", "stays_out"}, source
            for text in pair.values():
                assert 0 < len(text) <= source_dial.LINE_MAX, (source, text)
                assert not any(
                    w in text.lower() for w in ("browse/private", ".keepfold", "private page")
                )


def test_the_dial_route_serves_every_import_source(app):
    from keepfold.app.routes._common import IMPORTS

    dial = call(app, "GET", "/api/silo/dial")[1]["dial"]
    assert set(IMPORTS) <= set(dial)


def test_status_counts_the_index_against_the_notes(vault):
    v = Vault(vault)
    assert facts.coverage(vault) is None or facts.coverage(vault)["indexed"] == 0
    idx = Index(v, Catalog.load(v))
    idx.sync() if hasattr(idx, "sync") else None
    idx.close()
    c = facts.coverage(vault)
    assert c and c["indexed"] > 0
    assert c["notes"] == facts.notes(vault) and c["failed"] == c["notes"] - c["indexed"]
    row = board._vault_detail({"ok": True, "last_index": "today", "coverage": c}, False)
    assert f"{c['indexed']:,} of {c['notes']:,} notes indexed" in row
    broken = {"notes": 12431, "indexed": 12400, "failed": 31}
    row = board._vault_detail({"ok": True, "last_index": "today", "coverage": broken}, False)
    assert "12,400 of 12,431 notes indexed, 31 failed." in row and "Not finding a note" in row
