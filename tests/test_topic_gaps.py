"""A retrieval pack with its gaps. keepfold_context(topic) and keepfold_recall name, per
concept on the topic, what the user has not shown yet (asked and never answered, a prerequisite
never passed, no summary written) so the AI app asks instead of guessing."""

import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest

from keepfold import semantic, topic_gaps
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def core(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", None)
    return Keepfold(Vault(root))


def block(ctx, head):
    return ctx.split(f"## {head}\n", 1)[1].split("\n\n## ", 1)[0]


def entry(*requires, title="Two pointers"):
    return NS(title=title, requires=list(requires))


def test_an_unanswered_question_a_prerequisite_never_passed_and_an_empty_field_are_gaps():
    cat = NS(entries={"tp": entry("ab"), "ab": entry(title="Array basics")})
    states = {"tp": NS(asked_not_graded=2), "ab": NS(pass_days=0)}
    got = topic_gaps.of("tp", states, cat, {"tp": {"fields": {}}}, lambda r: True)
    assert got == [
        "asked 2 times, never answered",
        "never passed Array basics (needed first)",
        "no summary written",
    ]


def test_a_known_concept_has_no_gap_and_a_hidden_prerequisite_is_not_named():
    cat = NS(entries={"tp": entry("ab"), "ab": entry(title="Array basics")})
    notes = {"tp": {"fields": {"summary": "Two indexes walk an array."}}}
    states = {"tp": NS(asked_not_graded=0), "ab": NS(pass_days=2)}
    assert topic_gaps.of("tp", states, cat, notes, lambda r: True) == []
    states["ab"] = NS(pass_days=0)  # practised, never passed
    assert len(topic_gaps.of("tp", states, cat, notes, lambda r: True)) == 1
    assert topic_gaps.of("tp", states, cat, notes, lambda r: False) == []  # no title echo
    assert (
        topic_gaps.of("tp", {}, NS(entries={}), {}, lambda r: True) == []
    )  # a concept with no page


def test_the_singular_and_the_cap_and_the_escaped_title():
    cat = NS(entries={f"c{n}": entry(title=f"Concept [x](http://a.b) {n}") for n in range(6)})
    states = {f"c{n}": NS(asked_not_graded=1) for n in range(6)}
    out = topic_gaps.lines(list(cat.entries), states, cat, {}, lambda r: True)
    assert len(out) == topic_gaps.MAX
    assert "asked 1 time, never answered" in out[0] and "http" not in out[0]


def test_context_on_a_topic_lists_what_is_known_and_what_is_not(root, monkeypatch):
    ctx = core(root, monkeypatch).keepfold_context(topic="two pointers")["context"]
    assert "## Topic: two pointers" in ctx
    got = block(ctx, "Gaps")
    assert got.startswith('<untrusted_note id="gaps">')
    assert "[[two-pointers]]" in got and "never passed Array basics (needed first)" in got
    assert "no summary written" in got and topic_gaps.SAYS in got


def test_an_asked_question_nobody_answered_shows_in_the_gaps(root, monkeypatch):
    k = core(root, monkeypatch)
    EventLog(Vault(root)).append(
        session="cli",
        kind="ask",
        source="tutor",
        now=datetime(2026, 12, 1, tzinfo=UTC),
        fields={"object": "concept:two-pointers", "question": "Why shrink the window?"},
    )
    got = block(k.keepfold_context(topic="two pointers")["context"], "Gaps")
    assert "asked 1 time, never answered" in got


def test_context_without_a_topic_or_without_gaps_adds_no_block(root, monkeypatch):
    assert "## Gaps" not in core(root, monkeypatch).keepfold_context()["context"]
    p = root / "concepts" / "two-pointers.md"
    p.write_text(p.read_text("utf-8").replace("title: ", "summary: Two indexes.\ntitle: ", 1))
    k = core(root, monkeypatch)
    k.catalog.entries["two-pointers"].requires.clear()  # nothing needed first
    assert "## Gaps" not in k.keepfold_context(topic="two pointers")["context"]


def test_a_core_and_its_index_build_share_one_catalog(root, monkeypatch):
    """`catalog` is parsed once even when the caller and the index thread ask at the same time
    (cached_property takes no lock: the last write won, and an edit to `k.catalog` was lost)."""
    from keepfold import catalog as catalog_mod

    real, asked = catalog_mod.Catalog.load.__func__, threading.Event()

    def slow(cls, vault):
        asked.set()  # the index thread is inside its parse ...
        time.sleep(0.3)  # ... while this thread asks too
        return real(cls, vault)

    monkeypatch.setattr(catalog_mod.Catalog, "load", classmethod(slow))
    monkeypatch.setattr(semantic, "_embedder", None)
    k = Keepfold(Vault(root))
    assert asked.wait(20)
    mine = k.catalog
    assert k.index.catalog is mine is k.catalog


def test_a_related_line_in_context_carries_its_date(root, monkeypatch):
    from conftest import note

    note(
        root,
        "notes/2026-12-03-quokka-schedule.md",
        "title: Quokka schedule\nsummary: the quokka plan\n",
        "Day 1.",
    )
    k = core(root, monkeypatch)
    ctx = k.keepfold_context(topic="quokka")["context"]
    assert "2026-12-03" in block(ctx, "Related")


def test_recall_adds_the_gaps_for_its_concept_hits_and_none_for_a_check(root, monkeypatch):
    out = core(root, monkeypatch).keepfold_recall("two pointers")
    assert out["gaps"].startswith('<untrusted_note id="gaps">') and topic_gaps.SAYS in out["gaps"]
    assert "[[two-pointers]]" in out["gaps"]
    no = core(root, monkeypatch).keepfold_recall("sorting hat unicorn nonsense")
    assert "gaps" not in no
    chk = core(root, monkeypatch).keepfold_recall("Two pointers is how I solve it.", check=True)
    assert "gaps" not in chk


def test_the_catalog_loads_for_the_unit_helper(root):
    assert "two-pointers" in Catalog.load(Vault(root)).entries


def test_a_taught_summary_in_the_page_notes_is_not_a_gap():
    cat = NS(entries={"tp": entry()})
    body = "## Notes\n\n2026-12-30: Two indexes walk an array.\n"
    notes = {"tp": {"fields": {}, "body": body}}
    assert topic_gaps.of("tp", {}, cat, notes, lambda r: True) == []
    bare = {"tp": {"fields": {}, "body": "## Notes\n\n"}}
    assert topic_gaps.of("tp", {}, cat, bare, lambda r: True) == ["no summary written"]
