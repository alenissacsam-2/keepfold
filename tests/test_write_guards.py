"""P0-05, the write-path guards: a model cannot launder, loosen or erase the user's words.
Longest client match, a looser "Not me", the checklist for a model's own lines, the rewrite
and cleanup caps, a relayed yes with no chat log, a void of a pending forget, the `## Now`
heading, and the one stamp test every grader write path passes."""

from datetime import date

import anyio
import pytest
from conftest import events
from mcp import Client
from mcp.types import Implementation

from keepfold import mcp_server, notme, profiles
from keepfold.events import EventLog
from keepfold.tools.patch import inferred
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PREFS = "# Preferences\n\n## Communication\n\n## Not me\n"
GOALS = "# Goals\n\n## Later\n"


def serve(root, body, client="claude-ai"):
    """Run `body(call)` against a fresh MCP server on `root`."""
    server = mcp_server.build_server(Vault(root))
    got = {}

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:

            async def call(name, args=None):
                r = await c.call_tool(name, args or {})
                return r.structured_content

            got["out"] = await body(call)

    anyio.run(main)
    return got["out"]


def page(root, name):
    p = root / "me" / f"{name}.md"
    return p.read_bytes().decode("utf-8") if p.is_file() else ""


def put(root, name, text):
    (root / "me").mkdir(exist_ok=True)
    (root / "me" / f"{name}.md").write_bytes(text.encode())


def patch(op="append_to_section", **kw):
    return {"id": "me/goals", "op": op, "target": "Later", **kw}


# ---- 1. the longest client name wins ----------------------------------------------------


def test_the_longest_profile_match_wins_not_the_first():
    data = {
        "profiles": [
            {"match": "claude", "scopes": ["core"]},
            {"match": "claude-code", "scopes": ["all"]},
            {"match": "cursor", "scopes": ["core"]},
            {"match": "curs", "scopes": ["all"]},
        ]
    }
    assert profiles.match(data, "claude-code 1.2") == 1  # not "claude", which comes first
    assert profiles.match(data, "claude-ai") == 0
    assert profiles.match(data, "Cursor") == 2
    assert profiles.match(data, "something-else") is None and profiles.match(data, "") is None


# ---- 2. a looser "Not me" -----------------------------------------------------------------

SAME = [
    ("Likes Python", "likes   PYTHON"),  # case and spaces
    ("Ｌikes Ｐython", "Likes Python"),  # full-width letters
    ("Owns a café", "owns a cafe"),  # diacritics
    ("Prefers short answers", "short answers, prefers (rejected 2026-12-01)"),  # same word set
    ("Likes dark mode in the editor at night", "Likes dark mode in the editor"),  # 4+ inside
    (" ".join(f"w{i}" for i in range(20)), " ".join(f"w{i}" for i in (*range(19), 99))),  # 0.9
    ("Likes dark mode (from [[chat-ab12]])", "Likes dark mode"),  # a harvest citation
]
DIFFERENT = [
    ("Doesn't like spicy food", "Likes spicy food"),  # a negation on one side only
    ("Never eats meat", "Eats meat"),
    ("Likes python for scripting", "Likes java for scripting"),  # one word substituted
    ("Likes tea", "Likes tea and coffee a lot"),  # a short line inside a long one: under 4 words
    ("Studies graph theory", "Plays chess weekly"),  # a sibling line
]


@pytest.mark.parametrize("a, b", SAME)
def test_the_same_guess_in_other_words_is_not_me(a, b):
    assert notme.same_claim(a, b) and notme.same_claim(b, a)


@pytest.mark.parametrize("a, b", DIFFERENT)
def test_a_near_miss_is_not_blocked(a, b):
    assert not notme.same_claim(a, b)


def test_a_rejected_guess_does_not_come_back_in_other_words(root):
    put(
        root,
        "preferences",
        PREFS.replace(
            "## Not me\n", "## Not me\n- Prefers very short answers (rejected 2026-12-01)\n"
        ),
    )

    async def body(call):
        same = {"id": "me/preferences", "op": "append_to_section", "target": "Communication"}
        out = await call("keepfold_patch", {**same, "text": "Very short answers, prefers"})
        assert "Not me" in out["summary"] and out["changed"] is False, out
        out = await call("keepfold_patch", {**same, "text": "Prefers long answers"})
        assert out["changed"] is True, out  # a sibling line still goes in

    serve(root, body)


# ---- 3. the checklist for a model's own line ---------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["My router password is hunter2x", "pin: 482913", "api key = abcd1234efgh"],
)
def test_a_credential_value_is_refused_with_where_to_record_it(text):
    assert inferred.rejection(text, date(2026, 12, 24)) == inferred.CREDENTIAL_REFUSAL
    assert inferred.rejection(text, date(2026, 12, 24), said=True) == inferred.CREDENTIAL_REFUSAL
    assert "where it lives, not the value" in inferred.CREDENTIAL_REFUSAL


@pytest.mark.parametrize(
    "text",
    [
        "Keeps the router password in Bitwarden",
        "The token = the smallest unit of a grammar",
        "Is stressed about the OA on 2026-12-20",  # a passing state with its day
        "Feeling tired (until 2026-12-30)",
        "Born in 1999",
        "Is 24 years old",
    ],
)
def test_a_fine_line_passes_the_checklist(text):
    assert inferred.rejection(text, date(2026, 12, 24)) is None


@pytest.mark.parametrize(
    "text",
    ["Feeling stressed about the OA", "Is tired right now", "Is 250 years old", "Born in 2099"],
)
def test_a_passing_state_or_impossible_fact_is_refused_unless_the_user_said_it(text):
    assert inferred.rejection(text, date(2026, 12, 24))
    assert inferred.rejection(text, date(2026, 12, 24), said=True) is None


def test_the_patch_tool_refuses_a_credential_and_keeps_a_fine_line(root):
    put(root, "goals", GOALS)

    async def body(call):
        bad = await call("keepfold_patch", patch(text="Wifi password is hunter2x"))
        assert bad["error"] == "invalid_argument" and "where it lives" in bad["message"], bad
        mood = await call("keepfold_patch", patch(text="Feeling stressed about the OA"))
        assert mood["error"] == "invalid_argument" and "no day" in mood["message"], mood
        ok = await call("keepfold_patch", patch(text="Keeps the wifi password in Bitwarden"))
        assert ok["changed"] is True, ok

    serve(root, body)
    assert "hunter2x" not in page(root, "goals") and "Bitwarden" in page(root, "goals")


# ---- 4. a rewrite and a cleanup spree -----------------------------------------------------


def test_a_model_revise_that_drops_most_of_the_old_line_is_refused(root):
    put(root, "goals", "# Goals\n\n## Now\n")

    async def body(call):
        first = await call(
            "keepfold_patch", patch(target="Now", text="Pass the Hyland online assessment")
        )
        cid = first["claim"]
        await call("keepfold_context")  # serves the line: this chat may revise it in place
        wipe = await call(
            "keepfold_patch", patch("revise", target=cid, text="Hyland, and nothing else matters")
        )
        assert wipe["error"] == "invalid_argument" and "drops half" in wipe["message"], wipe
        assert "Pass the Hyland" in page(root, "goals")
        keep = await call(
            "keepfold_patch",
            patch("revise", target=cid, text="Pass the Hyland online assessment in January"),
        )
        assert "error" not in keep, keep  # a small edit still goes through

    serve(root, body)


def test_a_model_may_clear_at_most_half_of_a_page(root):
    put(root, "goals", GOALS)
    lines = ["Studies graph theory", "Plays chess weekly", "Reads sci-fi novels", "Cooks pasta"]

    async def body(call):
        ids = [(await call("keepfold_patch", patch(text=t)))["claim"] for t in lines]
        for cid in ids[:2]:
            out = await call("keepfold_patch", patch("retire", target=cid))
            assert out["changed"] is True, out
        third = await call("keepfold_patch", patch("retire", target=ids[2]))
        assert third["error"] == "invalid_argument" and "at most half" in third["message"], third

    serve(root, body)
    assert "Reads sci-fi novels" in page(root, "goals").split("## Past")[0]


# ---- 5. a relayed yes with no chat log ------------------------------------------------------


@pytest.mark.parametrize(
    "nid, target", [("portrait", "2026-12"), ("core", "Pinned"), ("setup", "Pinned")]
)
def test_a_relayed_yes_with_no_chat_log_lands_as_a_proposal(root, nid, target):
    put(root, nid, f"# {nid.title()}\n\n## {target}\n")
    args = {
        "id": f"me/{nid}",
        "op": "append_to_section",
        "target": target,
        "text": "Spent December on graph problems",
        "user_confirmed": True,
    }

    async def body(call):
        return await call("keepfold_patch", args)

    out = serve(root, body)
    assert out["queued"] is True and out["changed"] is False, out
    assert "no chat log" in out["next"]
    assert "graph problems" not in page(root, nid)
    assert "graph problems" in (root / "inbox.md").read_text(encoding="utf-8")


def test_a_relayed_yes_with_a_chat_log_on_the_portrait_still_stands(root):
    put(root, "portrait", "# Portrait\n")

    async def body(call):
        p = await call("keepfold_prime", {"prompt": "hello"})
        turn = {"chat": p["chat"], "user": "write my portrait for december", "gist": "ok"}
        await call("keepfold_log", {"kind": "chat_turn", "payload": turn})
        return await call(
            "keepfold_patch",
            {
                "id": "me/portrait",
                "op": "append_to_section",
                "target": "2026-12",
                "text": "Spent December on graph problems",
                "user_confirmed": True,
            },
        )

    assert serve(root, body)["changed"] is True
    assert "graph problems (confirmed " in page(root, "portrait")


def test_a_relayed_revise_on_a_confirmed_page_becomes_a_proposal(root):
    put(
        root,
        "preferences",
        "# Preferences\n\n## Communication\n- Plain words (confirmed 2026-01-01) ^c-plain\n",
    )

    async def body(call):
        await call("keepfold_prime", {"prompt": "plain words, but in tables please"})
        return await call(
            "keepfold_patch",
            {
                "id": "me/preferences",
                "op": "revise",
                "target": "c-plain",
                "text": "Plain words, in tables please",
                "user_confirmed": True,
            },
        )

    out = serve(root, body)
    assert out["changed"] is False
    assert "Plain words (confirmed 2026-01-01)" in page(root, "preferences")  # the old line stays
    assert "tables" not in page(root, "preferences")  # and the new one waits for Approve


# ---- 6. a model cannot cancel a pending forget ------------------------------------------


def test_an_mcp_void_of_a_pending_forget_is_refused(root):
    log = EventLog(Vault(root))

    def write(payload):
        return log.append(session="cli", kind="log", source="tutor", fields={"payload": payload})

    due = write({"kind": "forget_due", "page": "preferences", "claim": "c-x", "text": "x"})
    plain = write({"kind": "skill_use", "task": "t", "used": "u"})

    async def body(call):
        bad = await call(
            "keepfold_log", {"kind": "void", "payload": {"event_id": due["id"], "reason": "r"}}
        )
        assert bad["error"] == "invalid_argument" and "Undo click" in bad["message"], bad
        ok = await call(
            "keepfold_log", {"kind": "void", "payload": {"event_id": plain["id"], "reason": "r"}}
        )
        assert ok["voided"] == plain["id"], ok

    serve(root, body)
    voided = {e.get("ref") for e in events(root) if e["kind"] == "void"}
    assert due["id"] not in voided and plain["id"] in voided


# ---- 7. the `## Now` heading --------------------------------------------------------------


def test_the_mcp_tool_makes_the_now_heading_for_a_confirmed_line_only(root):
    put(root, "goals", "# Goals\n\n## Later\n- Ship it ^c-ship1\n")
    now = {"id": "me/goals", "op": "append_to_section", "target": "Now", "text": "Pass the OA"}

    async def body(call):
        await call("keepfold_prime", {"prompt": "my goal now is to pass the OA, remember that"})
        guess = await call("keepfold_patch", now)
        assert guess["error"] == "invalid_argument", guess  # a guess for a missing section
        assert "## Now" not in page(root, "goals")
        return await call("keepfold_patch", {**now, "user_confirmed": True})

    out = serve(root, body)
    assert out["changed"] is True, out
    text = page(root, "goals")
    assert "## Now\n- Pass the OA" in text and "- Ship it" in text


# ---- 8. the one stamp test every grader write path passes (P4-201) ----------------------

FORGED = {
    "predicted_p": 0.99,
    "id": "evil",
    "ts": "1999-01-01T00:00:00Z",
    "day": "1999-01-01",
    "source": "evil",
    "grader": {"client": "evil"},
}


def assert_server_stamped(evs):
    """Every event a grader path wrote has Keepfold's own id, ts, day, source and grader: the
    FORGED values were refused or ignored. Call it on the events a new grader path wrote."""
    assert evs, "the path wrote no event"
    for e in evs:
        assert e["id"] != "evil" and e["source"] != "evil" and e["day"] != "1999-01-01"
        assert not e["ts"].startswith("1999") and e["grader"]["client"] != "evil"
        assert e.get("predicted_p") != 0.99


Q = {"concept": "two-pointers", "item_type": "recall", "question": "When do two pointers apply?"}


@pytest.mark.slow
@pytest.mark.parametrize("path", ["ask", "grade", "self_report"])
def test_every_grader_write_path_stamps_server_side(root, path):
    """A grader write path: tool input with a forged stamp field is refused, and what the real
    call writes carries Keepfold's stamps. A new path adds a row here (and calls the helper)."""

    async def body(call):
        await call("keepfold_start", {"model": "m"})
        item = (await call("keepfold_ask", Q))["item_id"]
        name, args = {
            "ask": ("keepfold_ask", Q),
            "grade": (
                "keepfold_grade",
                {"item_id": item, "learner_answer": "idk", "verdict": "wrong"},
            ),
            "self_report": (
                "keepfold_log",
                {"kind": "self_report", "payload": {"concept": "two-pointers", "verdict": "wrong"}},
            ),
        }[path]
        for key, val in FORGED.items():
            out = await call(name, {**args, key: val})
            assert out["error"] == "invalid_argument", out
        assert (await call(name, args)).get("error") is None

    serve(root, body)
    assert_server_stamped([e for e in events(root) if e["kind"] != "open"])
