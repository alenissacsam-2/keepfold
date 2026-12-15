"""EDGE B7 T1: one learner model for every AI app. App A fails a question; app B sees it in its
prime and in tonight's plan (Today.md); B's grade folds into the same concept level as A's."""

from datetime import UTC, datetime

import anyio
import pytest
from conftest import events
from mcp import Client
from mcp.types import Implementation

from keepfold import levels
from keepfold.events import EventLog, local_day
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = [pytest.mark.usefixtures("home"), pytest.mark.slow]  # ~60 s: two servers start
FORGED = {
    "predicted_p": 0.99,
    "id": "evil",
    "ts": "1999-01-01T00:00:00Z",
    "day": "1999-01-01",
    "source": "evil",
    "grader": {"client": "evil"},
}
Q = {"concept": "two-pointers", "item_type": "recall", "question": "When do two pointers apply?"}


def two_apps(root, body):
    """Two apps = two servers (one per app process) on one vault; body(a, b) gets their calls.
    lmstudio-* names: local model apps, which the default profile gives every scope."""

    def info(name):
        return Implementation(name=name, version="1")

    async def main():
        async with (
            Client(build_server(Vault(root)), client_info=info("lmstudio-a")) as a,
            Client(build_server(Vault(root)), client_info=info("lmstudio-b")) as b,
        ):

            def caller(c):
                async def call(name, args=None):
                    r = await c.call_tool(name, args or {})
                    assert not r.is_error, r.content
                    return r.structured_content

                return call

            await body(caller(a), caller(b))

    anyio.run(main)


def level(root):
    """The concept's level, a pure fold over the vault's events (never a stored number)."""
    states, _ = levels.fold(EventLog(Vault(root)).iter_events(), local_day(datetime.now(UTC)))
    return states["two-pointers"]


def test_app_b_sees_what_app_a_failed_and_grades_into_the_same_level(root):
    async def body(a, b):
        await a("keepfold_start", {"model": "m-a"})
        for key, val in FORGED.items():  # a server-stamped field in tool input is refused
            out = await a("keepfold_ask", {**Q, key: val})
            assert out["error"] == "invalid_argument" and key in out["message"], out
        out = await a(
            "keepfold_grade",
            {
                "item_id": "x",
                "learner_answer": "a",
                "verdict": "wrong",
                "grader": {"client": "evil"},
            },
        )
        assert out["error"] == "invalid_argument" and "grader" in out["message"], out
        assert [e["kind"] for e in events(root)] == ["open"]  # nothing forged was written

        ask = await a("keepfold_ask", Q)
        out = await a(
            "keepfold_grade",
            {"item_id": ask["item_id"], "learner_answer": "idk", "verdict": "wrong"},
        )
        assert out["state_after"] == "learning", out
        after_a = level(root)
        assert after_a.attempts == 1 and after_a.next_due > local_day(datetime.now(UTC))  # due soon

        # app B never saw A's session: its prime knows the concept; tonight's plan lists it
        prime = await b("keepfold_prime", {"prompt": "quiz me on two pointers"})
        assert "[[two-pointers]]" in prime["context"], prime
        await a("keepfold_end", {"summary": "failed a recall"})  # session close rewrites Today.md
        plan = (root / "Today.md").read_text(encoding="utf-8")
        assert "Learning · Drill set A" in plan  # the fixture track's title for two-pointers

        # B grades the same concept: one fold, one level, both apps' evidence
        ask_b = await b("keepfold_ask", Q)
        await b(
            "keepfold_grade",
            {"item_id": ask_b["item_id"], "learner_answer": "left/right", "verdict": "correct"},
        )
        after_b = level(root)
        assert after_b.attempts == 2 and after_b.stability > after_a.stability

    two_apps(root, body)
    evs = events(root)
    asks = [e for e in evs if e["kind"] == "ask"]
    grades = [e for e in evs if e["kind"] == "grade"]
    assert [e["grader"]["client"] for e in asks + grades] == [
        "lmstudio-a",
        "lmstudio-b",
        "lmstudio-a",
        "lmstudio-b",
    ]  # from the session, not input
    for e in asks + grades:
        assert e["id"] != "evil" and e["source"] != "evil" and e["day"] != "1999-01-01"
        assert not e["ts"].startswith("1999") and e["id"] and e["source"]
    assert all(e["predicted_p"] != 0.99 for e in asks) and asks[0]["predicted_p"] == 0.5
