"""Pending concepts (keepfold.pending): a bare page with no lesson behind it is left out of
prime, learning paths and the dashboard's state counts, and any body, source or lesson lifts it."""

from datetime import UTC, datetime

import pytest
from conftest import events as logged
from conftest import run

from keepfold import pending
from keepfold.events import EventLog
from keepfold.vault import Vault, read_notes

pytestmark = pytest.mark.usefixtures("home")
TITLE = "Heaps"


def ev(kind="taught", source="tutor", obj="concept:heaps", id="e1", **more):
    return {"id": id, "kind": kind, "source": source, "object": obj, **more}


@pytest.mark.parametrize(
    "fields,body,is_bare",
    [
        ({}, "# Heaps\n\n## Notes\n", True),
        ({}, "", True),
        ({}, "# Heaps\n\n## Notes\n- a heap keeps the smallest on top\n", False),
        ({"summary": "A tree."}, "# Heaps\n\n## Notes\n", False),
        ({"source": "[[clrs]]"}, "# Heaps\n\n## Notes\n", False),
        ({"summary": ""}, "# Heaps\n\n## Notes\n", True),
    ],
)
def test_bare_means_no_body_summary_or_source(fields, body, is_bare):
    assert pending.bare(TITLE, fields, body) is is_bare


def test_only_a_person_or_chat_lesson_is_evidence():
    change = {"tool": "concept", "id": "a", "op": "create"}
    assert pending.evidence([ev("grade"), ev("ask", id="e2", obj="concept:b")]) == {"heaps", "b"}
    assert pending.evidence([ev(source="safety_net"), ev(source="imported", id="e2")]) == set()
    assert pending.evidence([ev("log", obj="", payload={"change": change})]) == set()
    moved = {"tool": "concept", "id": "a", "op": "move"}
    assert pending.evidence([ev("change", obj="", payload={"change": moved})]) == {"a"}
    assert pending.evidence([ev(), ev("void", id="e2", obj="", ref="e1")]) == set()


def test_vault_mini_arrays_basics_is_pending_until_it_is_taught(root):
    v = Vault(root)
    notes = list(read_notes(v, "concept"))
    assert "arrays-basics" in pending.pending_ids(notes, [])
    assert "two-pointers" not in pending.pending_ids(notes, [])  # it has a body
    EventLog(v).append(
        session="cli",
        kind="taught",
        source="tutor",
        fields={"object": "concept:arrays-basics"},
        now=datetime.now(UTC),
    )
    assert "arrays-basics" not in pending.pending_ids(notes, EventLog(v).iter_events())


def test_drop_pending_keeps_other_kinds_and_lifted_concepts():
    rows = {
        "heaps": {"title": TITLE, "fields": {}, "body": "# Heaps\n\n## Notes\n"},
        "tries": {"title": "Tries", "fields": {}, "body": "# Tries\n\nA tree of prefixes.\n"},
        "heap-note": {"title": "Heap note", "fields": {}, "body": ""},
    }
    hits = [
        {"id": "heaps", "kind": "concept"},
        {"id": "tries", "kind": "concept"},
        {"id": "heap-note", "kind": "note"},
    ]
    assert [h["id"] for h in pending.drop_pending(hits, rows, [])] == ["tries", "heap-note"]
    assert pending.drop_pending(hits, rows, [ev()]) == hits


def test_prime_leaves_a_pending_concept_out_until_it_is_taught(root):
    texts = []

    async def body(call):
        texts.append(str(await call("keepfold_prime", {"prompt": "array basics"})))
        await call("keepfold_log", {"kind": "taught", "payload": {"concept": "arrays-basics"}})
        texts.append(str(await call("keepfold_prime", {"prompt": "array basics"})))

    run(root, body)
    assert "arrays-basics" not in texts[0] and "arrays-basics" in texts[1]
    assert logged(root)  # the taught event is what lifted it
