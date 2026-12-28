"""X5.5 fix (CONTRAFIX): the contradiction pass reads only the owner's own statements, so the
tallies and counters the app writes into the journal never flag. The fixture is
tests/fixtures/contra/machine_lines.json (invented names; made by gen_machine.py): 13 real
contradictions the owner wrote must all flag, and 44 machine-written lines must flag nothing."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import events, note
from test_night_nli import FAR, NOW, TODAY, tick

from keepfold.events import EventLog
from keepfold.night import nli
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIX = json.loads(
    (Path(__file__).parent / "fixtures" / "contra" / "machine_lines.json").read_text("utf-8")
)


def build(root, cases):
    """Write every page of `cases`; a page marked `ai` also gets the change event an AI app's
    journal write leaves."""
    for c in cases:
        for p in c["pages"]:
            note(
                root,
                f"{p['folder']}/{p['id']}.md",
                f'id: "{p["id"]}"\ntitle: "{p["id"]}"\n',
                p["body"],
            )
            if p["ai"]:
                change = {"tool": "journal", "page": p["id"], "kind": "journal", "op": "append"}
                EventLog(Vault(root)).append(
                    session="cli",
                    kind="change",
                    source="tutor",
                    fields={"payload": {"change": change}},
                )


def run_all(root, monkeypatch):
    """Tick to the end with the daily caps lifted, so every pair is compared."""
    monkeypatch.setattr(nli, "MAX_NEW", 10**6)
    monkeypatch.setattr(nli, "MAX_OPEN", 10**6)
    monkeypatch.setattr(nli, "MAX_READ", 10**6)
    monkeypatch.setattr(nli, "MAX_PER_PAGE", 10**6)
    for _ in range(20):
        if tick(root, until=FAR)["left"] <= 0:
            break
    return nli.pending(Vault(root), TODAY)


def test_every_real_contradiction_the_owner_wrote_still_flags(root_plain, monkeypatch):
    build(root_plain, FIX["true"])
    got = {frozenset((f["a"]["page"], f["b"]["page"])) for f in run_all(root_plain, monkeypatch)}
    missed = [c["id"] for c in FIX["true"] if frozenset(p["id"] for p in c["pages"]) not in got]
    assert len(FIX["true"]) >= 10 and not missed


def test_machine_written_lines_flag_nothing(root_plain, monkeypatch):
    build(root_plain, FIX["machine"])
    assert sum(len(c["pages"]) for c in FIX["machine"]) >= 30
    assert run_all(root_plain, monkeypatch) == []
    assert not [
        e for e in events(root_plain) if (e.get("payload") or {}).get("kind") == "contradiction"
    ]


def test_only_the_journal_lines_the_app_writes_are_skipped(root_plain):
    body = (
        "## Log\n"
        "- 09:00 Browsing: spent 12 min on Rust this week (3 days)\n"
        "- 10:00 session ambient: 4 changes, 1 graded\n"
        "- 11:00 Safety net: from 2 chats, 1 new concept, 1 taught, 3 touches\n"
        "- 12:00 Saved chat: Resume review (5 pages)\n"
        "- 13:00 I spent 5 hours on Rust this week.\n"
    )
    n = {"kind": "journal", "title": "t", "fields": {}, "body": body}
    got = nli.statements(n, "t", frozenset(), lambda i: set())
    assert [s.text for s in got] == ["13:00 I spent 5 hours on Rust this week."]
    n["kind"] = "note"  # the same words in a note are the owner's
    assert len(nli.statements(n, "t", frozenset(), lambda i: set())) == 5
