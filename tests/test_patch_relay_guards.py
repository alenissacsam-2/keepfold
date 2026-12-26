"""Package A (R4): a model's `user_confirmed=True` with nothing behind it does not open the
rewrite guards (reconsolidation, the stable-line rule, the half-words guard), and the retire cap
counts a page's model retires over 24 hours whatever the session. Evidence of a yes: the user's
click, a //tag, or a logged user turn that says the line."""

from datetime import timedelta

import anyio
import pytest
from conftest import events
from mcp import Client
from mcp.types import ElicitResult, Implementation

from keepfold import claims, mcp_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

GOALS = "# Goals\n\n## Now\n- Pass the OA ^c-goals\n"
NEW = "Pass the OA with a 3/3 score"
REVISE = {
    "id": "me/goals",
    "op": "revise",
    "target": "c-goals",
    "text": NEW,
    "user_confirmed": True,
}
APPEND = {"id": "me/goals", "op": "append_to_section", "target": "Now"}


@pytest.fixture
def root(root_plain):
    (root_plain / "me" / "goals.md").write_bytes(GOALS.encode())
    return root_plain


def serve(root, body, dialog=None):
    """Run `body(call)` on a fresh server (a new session); `dialog` answers elicitation."""
    got = {}

    async def main():
        async with Client(
            mcp_server.build_server(Vault(root)),
            client_info=Implementation(name="claude-ai", version="1"),
            elicitation_callback=dialog,
        ) as c:

            async def call(name, args=None):
                r = await c.call_tool(name, args or {})
                assert not r.is_error, r.content
                return r.structured_content

            got["out"] = await body(call)

    anyio.run(main)
    return got["out"]


def live(root):
    return [
        r["text"].split(" (")[0]
        for r in claims.rows(Vault(root))
        if r["page"] == "goals" and r["status"] == "live"
    ]


def test_a_relayed_yes_with_no_log_is_saved_beside_a_stable_line(root):
    async def body(call):
        await call("keepfold_context")  # serves the line: the window is open, the line is stable
        return await call("keepfold_patch", REVISE)

    out = serve(root, body)
    assert out["held"] == "stable" and out["changed"] is True, out
    assert live(root) == ["Pass the OA", NEW]  # the old line is still live


def test_a_relayed_yes_a_logged_user_turn_says_revises(root):
    async def body(call):
        await call("keepfold_prime", {"prompt": f"My goal changed, it is now: {NEW}"})
        await call("keepfold_context")
        return await call("keepfold_patch", REVISE)

    out = serve(root, body)
    assert "held" not in out and out["claim"], out
    assert live(root) == [NEW]


def test_a_clicked_yes_revises_with_no_log(root):
    """Claude Code's consent dialog (tools/confirm.py) is the user's click: unchanged."""

    async def yes(ctx, params):
        return ElicitResult(action="accept", content={"yes": True})

    async def body(call):
        await call("keepfold_context")
        return await call("keepfold_patch", REVISE)

    out = serve(root, body, dialog=yes)
    assert "held" not in out and live(root) == [NEW], out
    changes = [e["payload"]["change"] for e in events(root) if e["kind"] == "change"]
    assert changes[-1]["confirm"] == "clicked"


def test_a_relayed_yes_with_no_log_cannot_drop_half_the_words(root):
    (root / "me" / "goals.md").write_bytes(b"# Goals\n\n## Now\n")

    async def body(call):
        first = await call(
            "keepfold_patch", {**APPEND, "text": "Pass the Hyland online assessment"}
        )
        await call("keepfold_context")
        return await call(
            "keepfold_patch",
            {**REVISE, "target": first["claim"], "text": "Hyland, and nothing else matters"},
        )

    out = serve(root, body)
    assert out["error"] == "invalid_argument" and "drops half" in out["message"], out
    assert live(root) == ["Pass the Hyland online assessment"]


@pytest.mark.parametrize(
    "hours_later, allowed", [(0, False), (25, True)], ids=["same day", "next day"]
)
def test_the_retire_cap_holds_across_sessions_for_24_hours(root, monkeypatch, hours_later, allowed):
    (root / "me" / "goals.md").write_bytes(b"# Goals\n\n## Now\n")
    lines = ["Studies graph theory", "Plays chess weekly", "Reads sci-fi novels", "Cooks pasta"]
    lines.append("Runs every morning")

    async def first(call):  # 5 lines, 2 retired: 40% of the page
        ids = [(await call("keepfold_patch", {**APPEND, "text": t}))["claim"] for t in lines]
        for cid in ids[:2]:
            assert (await call("keepfold_patch", {**REVISE, "op": "retire", "target": cid}))[
                "changed"
            ]
        return ids[2]

    third = serve(root, first)
    real = mcp_server.Keepfold._now
    monkeypatch.setattr(
        mcp_server.Keepfold, "_now", lambda s: real(s) + timedelta(hours=hours_later)
    )

    async def second(call):  # a new session retires a third of what is left
        return await call("keepfold_patch", {**REVISE, "op": "retire", "target": third})

    out = serve(root, second)
    if allowed:
        assert out["changed"] is True, out
    else:
        assert out["error"] == "invalid_argument" and "at most half" in out["message"], out


MOVED = "Pass the OA on the second try"
SUPERSEDE = {**APPEND, "text": MOVED, "user_confirmed": True, "supersedes": ["c-goals"]}


def test_a_relayed_append_that_supersedes_the_owners_line_with_no_log_is_saved_beside_it(root):
    async def body(call):
        return await call("keepfold_patch", SUPERSEDE)

    out = serve(root, body)
    assert out["held"] == "unsaid" and out["changed"] is True and "supersedes" not in out, out
    assert live(root) == ["Pass the OA", MOVED]  # the owner's line is still live


def test_a_relayed_append_that_supersedes_with_a_logged_turn_saying_it_retires(root):
    async def body(call):
        await call("keepfold_prime", {"prompt": f"My goal changed, it is now: {MOVED}"})
        return await call("keepfold_patch", SUPERSEDE)

    out = serve(root, body)
    assert "held" not in out and out["supersedes"] == ["c-goals"], out
    assert live(root) == [MOVED]


def test_a_relayed_append_that_supersedes_an_ai_line_with_no_log_retires_it(root):
    (root / "me" / "goals.md").write_bytes(b"# Goals\n\n## Now\n")

    async def body(call):
        first = await call("keepfold_patch", {**APPEND, "text": "Pass the OA"})
        return await call("keepfold_patch", {**SUPERSEDE, "supersedes": [first["claim"]]})

    out = serve(root, body)
    assert "held" not in out and out["changed"] is True, out
    assert live(root) == [MOVED]
