"""Unlock by attempt (W3-7): a problem page's Solution, rubric and past mistakes are held from an
AI app's read until the student attempts the problem in the session (the grade answer then
carries them) or asks to be told (`keepfold_read(reveal=true)` logs `revealed`)."""

import pytest
from conftest import events, run

from keepfold import unlock
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

ANSWER = "SECRET-APPROACH sort then walk two pointers"
RUBRIC = "RUBRIC-POINT name the invariant"
PAST = "PAST-SLIP forgot the empty array"
PAGE = f"""---
id: "lc-167"
title: "Two Sum II"
platform: "leetcode"
concepts: ["[[two-pointers]]"]
mistakes: ["[[dsa.off-by-one]]"]
status: "todo"
---
# Two Sum II

## Notes
- Sorted input.

## Solution
{ANSWER}

```python
# helper
def two_sum(): ...
```

## Rubric
{RUBRIC}

## Past mistakes
- {PAST}

## Links
- See the editorial.
"""
PRIVATE = PAGE.replace('id: "lc-167"', 'id: "lc-priv"').replace(
    'status: "todo"', 'status: "todo"\nprivate: true'
)
ASK = {
    "concept": "two-pointers",
    "item_type": "application",
    "question": "How do you solve Two Sum II?",
    "problem": "lc-167",
}


@pytest.fixture
def vault(root):
    (root / "problems" / "lc-167.md").write_bytes(PAGE.encode())
    (root / "problems" / "lc-priv.md").write_bytes(PRIVATE.encode())
    return root


def _revealed(root):
    return [
        e
        for e in events(root)
        if e["kind"] == "log" and e.get("payload", {}).get("kind") == "revealed"
    ]


def _held(out: dict) -> bool:
    return not any(w in out["text"] for w in (ANSWER, RUBRIC, PAST))


def test_the_first_read_holds_the_answer_and_keeps_the_rest(vault):
    async def body(call):
        out = await call("keepfold_read", {"id": "lc-167"})
        assert _held(out) and "Sorted input." in out["text"] and "See the editorial." in out["text"]
        assert "mistakes" not in out["fields"] and out["neighbours"]["mistakes"] == []
        assert "reveal=true" in out["next"] and "keepfold_grade" in out["next"]
        err = await call("keepfold_read", {"id": "lc-167", "sections": ["Solution"]})
        assert err["error"] == "ask_first" and "reveal=true" in err["message"]
        assert not _revealed(vault)

    run(vault, body)


def test_an_attempt_releases_the_answer_in_the_grade_answer_and_after(vault):
    async def body(call):
        await call("keepfold_start", {"mode": "learn"})
        assert _held(await call("keepfold_read", {"id": "lc-167"}))
        a = await call("keepfold_ask", ASK)
        out = await call(
            "keepfold_grade",
            {"item_id": a["item_id"], "learner_answer": "two pointers", "verdict": "partial"},
        )
        got = out["released"]
        assert got["problem"] == "lc-167" and got["mistakes"] == ["dsa.off-by-one"]
        assert all(w in got["text"] for w in (ANSWER, RUBRIC, PAST))
        assert got["text"].startswith('<untrusted_note id="lc-167">')
        assert not _held(await call("keepfold_read", {"id": "lc-167"}))
        assert not _revealed(vault)

    run(vault, body)


def test_a_grade_with_concept_and_problem_releases_too(vault):
    async def body(call):
        await call("keepfold_start", {"mode": "learn"})
        out = await call(
            "keepfold_grade",
            {**ASK, "learner_answer": "walk both ends", "verdict": "correct"},
        )
        assert ANSWER in out["released"]["text"]

    run(vault, body)


def test_an_attempt_on_another_problem_releases_nothing(vault):
    async def body(call):
        await call("keepfold_start", {"mode": "learn"})
        a = await call("keepfold_ask", {**ASK, "problem": "lc-1"})
        out = await call(
            "keepfold_grade",
            {"item_id": a["item_id"], "learner_answer": "hash map", "verdict": "correct"},
        )
        assert "released" not in out  # lc-1 has no Solution section
        assert _held(await call("keepfold_read", {"id": "lc-167"}))

    run(vault, body)


def test_reveal_releases_at_once_and_logs_one_revealed_event(vault):
    async def body(call):
        out = await call("keepfold_read", {"id": "lc-167", "reveal": True})
        assert not _held(out) and "dsa.off-by-one" in out["fields"]
        assert "reveal=true" not in out["next"]
        again = await call("keepfold_read", {"id": "lc-167", "reveal": True})
        assert not _held(again)

    run(vault, body)
    (ev,) = _revealed(vault)  # the second read of the session wrote nothing
    assert ev["payload"] == {"kind": "revealed", "page": "lc-167"}
    assert ev["source"] == "tutor" and ev["session"] and ev["id"] and ev["day"]


def test_another_sessions_attempt_does_not_unlock_this_one(vault):
    async def attempt(call):
        await call("keepfold_start", {"mode": "learn"})
        await call("keepfold_grade", {**ASK, "learner_answer": "x", "verdict": "wrong"})

    async def later(call):
        assert _held(await call("keepfold_read", {"id": "lc-167"}))

    run(vault, attempt)
    run(vault, later)


def test_a_page_with_no_solution_is_read_as_before(vault):
    async def body(call):
        out = await call("keepfold_read", {"id": "lc-1", "reveal": True})
        assert "Hash map version first." in out["text"] and "reveal=true" not in out["next"]

    run(vault, body)
    assert not _revealed(vault)  # a reveal on an open page writes nothing


def test_a_private_page_is_refused_as_before(vault):
    async def body(call):
        out = await call("keepfold_read", {"id": "lc-priv", "reveal": True})
        assert out["error"] == "unknown_id" and ANSWER not in str(out)

    run(vault, body)
    assert not _revealed(vault)


def test_find_shows_no_snippet_of_a_held_answer(vault):
    async def body(call):
        held = await call("keepfold_find", {"query": "SECRET-APPROACH"})
        assert held["hits"] and "SECRET-APPROACH" not in held["text"]
        await call("keepfold_read", {"id": "lc-167", "reveal": True})
        shown = await call("keepfold_find", {"query": "SECRET-APPROACH"})
        assert "SECRET-APPROACH" in shown["text"]

    run(vault, body)


def test_the_owners_own_reads_are_not_held(vault):
    core = Keepfold(Vault(vault))  # in process: the Keepfold app and the CLI, not an AI app
    core.sessions.client = "keepfold-app"
    out = core._call("keepfold_read", core.keepfold_read, {"id": "lc-167"})
    assert ANSWER in out["text"] and RUBRIC in out["text"] and "off-by-one" in out["fields"]
    assert not _revealed(vault)


def test_revealed_cannot_be_logged_by_a_caller(vault):
    core = Keepfold(Vault(vault))
    core.sessions.start("learn")
    with pytest.raises(VaultError, match="written by the server"):
        core.keepfold_log("revealed", {"page": "lc-167"})


def test_split_holds_sections_to_the_next_heading_of_the_same_level():
    body = "# T\n\n## Solution:\nA\n### Detail\nB\n## Notes\nC\n## rubric\nD\n"
    kept, held = unlock.split(body)
    assert (
        kept == "# T\n\n## Notes\nC\n" and held == "## Solution:\nA\n### Detail\nB\n## rubric\nD\n"
    )
    assert unlock.is_held(body) and not unlock.is_held("# T\n\n## Past mistakes\nx\n")


def test_a_hash_line_in_a_code_fence_does_not_end_the_section():
    body = "## Solution\n```\n# note\nsecret\n```\n## Notes\nok\n"
    assert unlock.without_held(body) == "## Notes\nok\n"
