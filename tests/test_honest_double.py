"""v5 PHASE2.md the Honest Double check on keepfold_recall."""

import re

import numpy as np
import pytest
from conftest import run

from keepfold import semantic
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# The fake embedder: words on the same axis mean the same thing; other words count for nothing.
AXES = {"pointer": 0, "pointers": 0, "array": 1, "arrays": 1}


def fake_embed(texts):
    out = np.zeros((len(texts), 3), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in re.findall(r"\w+", t.lower()):
            if w in AXES:
                out[k, AXES[w]] += 1
    return out


@pytest.fixture(autouse=True)
def embed(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", fake_embed)
    monkeypatch.setattr(semantic.presets, "complete", lambda *a, **k: True)  # vectors built


TEXT = (
    "I am strong at two pointers. Arrays are easy for me.\n"
    "- I enjoy cooking. My secret diary is private."
)


def verdicts(out):
    return {c["concept"]: c["verdict"] for c in out["checks"]}


def test_check_gives_a_verdict_per_concept_sentence(root):
    async def body(call):
        await call(
            "keepfold_log",
            {"kind": "self_report", "payload": {"concept": "two-pointers", "verdict": "correct"}},
        )
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        # cooking matches no concept; the private concept is not in the index
        assert [c["sentence"] for c in out["checks"]] == [
            "I am strong at two pointers.",
            "Arrays are easy for me.",
        ]
        assert verdicts(out) == {"two-pointers": "hedge", "arrays-basics": "unverified"}
        assert out["checks"][0]["state"] in ("learning", "needs_refresh")
        assert out["checks"][0]["title"] == "Two pointers"
        assert "hedge Learning" in out["next"] and "hits" in out
        plain = await call("keepfold_recall", {"query": TEXT})
        assert "checks" not in plain

        await call(
            "keepfold_add",
            {
                "kind": "project",
                "title": "Pair finder",
                "fields": {"status": "active", "applies": ["[[two-pointers]]"]},
            },
        )
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        tp = out["checks"][0]
        assert tp["verdict"] == "ok" and tp["applied"] is True

    run(root, body)


def test_a_shipped_project_counts_as_applied(root):
    """Audit F3: `shipped` is a real project status (`done` is not)."""

    async def body(call):
        await call(
            "keepfold_add",
            {
                "kind": "project",
                "title": "Pair finder",
                "fields": {"status": "shipped", "applies": ["[[two-pointers]]"]},
            },
        )
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert verdicts(out)["two-pointers"] == "ok" and out["checks"][0]["applied"] is True

    run(root, body)


def test_an_old_claim_flag_no_longer_dismisses(root):
    """claim_flag was removed on 20 Nov 2026: an old vault's unfair flag is ignored."""
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="tutor",
        fields={
            "payload": {
                "kind": "claim_flag",
                "flagged": "arrays-basics",
                "sentence": "Arrays are easy for me.",
                "fair": False,
            }
        },
    )

    async def body(call):
        check = await call("keepfold_recall", {"query": "Arrays are easy for me.", "check": True})
        assert verdicts(check) == {"arrays-basics": "unverified"}
        assert "claim_check" not in await call("keepfold_reflect")

    run(root, body)


def test_check_limits(root):
    async def body(call):
        for text in ("word. " * 21, "x" * 4001):
            out = await call("keepfold_recall", {"query": text, "check": True})
            assert out["error"] == "invalid_argument"
        ok = await call("keepfold_recall", {"query": "word. " * 20, "check": True})
        assert ok["checks"] == []
        # a keyword-only hit ("technique" in Two pointers' alias, no embedding match) is no
        # claim; not "two": a question word (semantic.QUESTION_WORDS) leaves the keyword cover
        kw = await call("keepfold_recall", {"query": "Technique friends.", "check": True})
        assert kw["hits"] and kw["checks"] == []

    run(root, body)


@pytest.mark.parametrize(("source", "verdict"), [("tutor", "hedge"), ("external", "ok")])
def test_a_solid_concept_only_an_ai_graded_is_hedged(root, source, verdict):
    """Solid on the model's verdicts alone proves nothing to a CV; a checked pass does."""
    from datetime import UTC, datetime, timedelta

    log = EventLog(Vault(root))
    for ago in (12, 4):
        log.append(
            session="cli",
            kind="grade",
            source=source,
            now=datetime.now(UTC) - timedelta(days=ago),
            fields={
                "object": "concept:two-pointers",
                "verdict": "correct",
                "item_type": "application",
                "confidence": 4,
            },
        )

    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        row = out["checks"][0]
        assert row["state"] == "solid" and row["verdict"] == verdict
        assert row.get("graded") == ("AI only" if source == "tutor" else None)

    run(root, body)


def test_a_solid_concept_only_key_checked_is_hedged_and_says_so(root):
    """A match with a key the AI app wrote is not a checked pass: hedge, graded key-checked."""
    from datetime import UTC, datetime, timedelta

    log = EventLog(Vault(root))
    for ago in (12, 4):
        now = datetime.now(UTC) - timedelta(days=ago)
        ask = log.append(
            session="cli",
            kind="ask",
            source="tutor",
            now=now,
            fields={"object": "concept:two-pointers", "question": "q", "answer_key": "B"},
        )
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=now,
            fields={
                "object": "concept:two-pointers",
                "verdict": "correct",
                "item_type": "application",
                "confidence": 4,
                "ref": ask["id"],
                "learner_answer": "B",
            },
        )

    async def body(call):
        row = (await call("keepfold_recall", {"query": TEXT, "check": True}))["checks"][0]
        assert (row["state"], row["verdict"], row["graded"]) == ("solid", "hedge", "key-checked")

    run(root, body)


def test_a_check_with_no_meaning_model_gives_the_setup_guidance(root, monkeypatch):
    """B40: no model means an empty checks list; the notice gives the old setup sentence."""
    monkeypatch.setattr(semantic, "_embedder", None)

    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert out["checks"] == []
        assert out["notice"] == semantic.NOT_SET_UP
        assert "keepfold model download" in out["notice"]

    run(root, body)


def test_a_check_the_model_cannot_judge_says_the_draft_was_not_checked(root, monkeypatch):
    """B40: a model is set up but its cosine does not count for the text: the new notice."""
    from keepfold.tools.hints import CHECK_UNCHECKED

    monkeypatch.setattr(semantic, "cosine_counts", lambda text, embed: False)

    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert out["checks"] == []
        assert out["notice"] == CHECK_UNCHECKED

    run(root, body)


def test_a_check_with_vectors_not_built_yet_says_so(root, monkeypatch):
    """A model set up but its stores not built: the notice says the draft is not checked."""
    from keepfold.tools.hints import CHECK_UNBUILT

    monkeypatch.setattr(semantic.presets, "complete", lambda *a, **k: False)

    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert out["notice"] == CHECK_UNBUILT

    run(root, body)


def test_a_mixed_draft_with_one_unjudgeable_sentence_gets_the_notice(root, monkeypatch):
    """Judged per sentence: one sentence the cosine cannot judge is enough for the notice."""
    from keepfold.tools.hints import CHECK_UNCHECKED

    monkeypatch.setattr(semantic, "cosine_counts", lambda text, embed: "cooking" not in text)

    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert out["notice"] == CHECK_UNCHECKED

    run(root, body)


def test_a_check_the_model_counts_has_no_notice(root):
    async def body(call):
        out = await call("keepfold_recall", {"query": TEXT, "check": True})
        assert "checks" in out and "notice" not in out

    run(root, body)
