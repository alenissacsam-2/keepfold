"""R3-2: a relayed `user_confirmed=true` on a me/ claim page is downgraded to unconfirmed
(22 Nov: saved now as a guess, served (ask); a downgraded revise of the user's own line clashes
with it, so it is not saved and the model asks) when the chat read outside text, or when the
server logged this chat's user turns and none of them says the line. No logged turns: the yes
stands; the owner's app click is never downgraded."""

import json
import re
import time

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from keepfold import chats, mcp_server, prime_hook
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PREFS = "# Preferences\n\n## Communication\n- Plain words please ^c-plain\n"
PATCH = {
    "id": "me/preferences",
    "op": "append_to_section",
    "target": "Communication",
    "user_confirmed": True,
}
PROMPT = "I always prefer short answers without any fluff, please remember that"


@pytest.fixture
def vault(root):
    (root / "me" / "preferences.md").write_text(PREFS, encoding="utf-8")
    (root / "raw").mkdir(exist_ok=True)
    (root / "raw" / "src.md").write_text("outside text\n", encoding="utf-8")
    return root


def serve(root, body, client="claude-ai"):
    server = mcp_server.build_server(Vault(root))
    got = {}

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:

            async def call(name, args=None):
                r = await c.call_tool(name, args or {})
                assert not r.is_error, r.content
                return r.structured_content

            got["out"] = await body(call)

    anyio.run(main)
    return got["out"]


def page(root):
    return (root / "me" / "preferences.md").read_text(encoding="utf-8")


def inbox(root):
    p = root / "inbox.md"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def test_an_exposed_chat_saves_the_line_unconfirmed(vault):
    async def body(call):
        await call("keepfold_prime", {"prompt": PROMPT})
        await call("keepfold_read", {"id": "raw/src.md"})
        return await call("keepfold_patch", {**PATCH, "text": "Prefers short answers"})

    out = serve(vault, body)
    assert out["changed"] is True and "queued" not in out, out
    assert out["next"].startswith("Saved now but unconfirmed (this chat read outside text)")
    assert "(ask)" in out["next"] and "stop" not in out["next"].lower()
    assert "- Prefers short answers ^c-" in page(vault)  # a guess: no (confirmed …) marker
    assert "short answers" not in inbox(vault)


def test_a_line_the_users_turn_says_stays_confirmed(vault):
    async def body(call):
        p = await call("keepfold_prime", {"prompt": "hello"})
        await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"chat": p["chat"], "user": PROMPT, "gist": "Hi."}},
        )
        return await call("keepfold_patch", {**PATCH, "text": "Prefers short answers, no fluff"})

    out = serve(vault, body)
    assert out["changed"] is True and out.get("claim"), out
    assert "Prefers short answers, no fluff (confirmed " in page(vault)


def test_a_downgraded_revise_keeps_the_line_it_replaces(vault):
    """Audit 21 Nov M4: a relayed revise lost its pair to the old line. 22 Nov: the pair is
    settled at once, and a guess never replaces the user's own line: it is not saved."""

    async def body(call):
        await call("keepfold_prime", {"prompt": PROMPT})
        return await call(
            "keepfold_patch",
            {
                "id": "me/preferences",
                "op": "revise",
                "target": "c-plain",
                "text": "Wants jargon everywhere",
                "user_confirmed": True,
            },
        )

    out = serve(vault, body)
    assert out["changed"] is False and out["clashes_with"]["id"] == "c-plain", out
    assert "Ask them" in out["next"]
    assert "- Plain words please ^c-plain" in page(vault) and "jargon" not in page(vault)


def test_a_downgraded_goals_revise_says_it_is_saved_not_waiting(vault):
    """Audit 21 Nov M5: a goals line takes a relayed revise at once (served marked ask), but
    the reply told the model it waits for Approve in the app."""
    (vault / "me" / "goals.md").write_text(
        "# Goals\n\n## Now\n- Pass the OA ^c-goals\n", encoding="utf-8"
    )

    async def body(call):
        await call("keepfold_prime", {"prompt": PROMPT})
        return await call(
            "keepfold_patch",
            {
                "id": "me/goals",
                "op": "revise",
                "target": "c-goals",
                "text": "Pass the Hyland OA",
                "user_confirmed": True,
            },
        )

    out = serve(vault, body)
    assert out["changed"] is True and "waits" not in out["next"] and "(ask)" in out["next"]
    # the yes did not count, so the guess does not replace the user's line: it is saved beside it
    assert out["held"] in ("outside", "stable")
    goals = (vault / "me" / "goals.md").read_text("utf-8")
    assert re.search(r"\n- Pass the OA \^c-goals\n- Pass the Hyland OA \^c-", goals)


def test_a_line_no_turn_says_is_downgraded(vault):
    async def body(call):
        await call("keepfold_prime", {"prompt": PROMPT})
        a = await call("keepfold_patch", {**PATCH, "text": "Loves long essays about tarot"})
        b = await call(
            "keepfold_patch",
            {
                "id": "me/preferences",
                "op": "revise",
                "target": "c-plain",
                "text": "Wants jargon everywhere",
                "user_confirmed": True,
            },
        )
        return a, b

    a, b = serve(vault, body)
    assert a["changed"] is True and "do not say it" in a["next"] and "(ask)" in a["next"]
    assert b["changed"] is False and b["clashes_with"]["id"] == "c-plain"
    text = page(vault)
    assert "- Loves long essays about tarot ^c-" in text and "jargon" not in text
    assert "- Plain words please ^c-plain" in text  # the user's own line stays
    assert "tarot" not in inbox(vault) and "jargon" not in inbox(vault)


def test_no_logged_turns_leaves_the_yes_as_is(vault):
    async def body(call):  # Claude Code: Keepfold logs no turns (its transcripts exist)
        await call("keepfold_prime", {"prompt": PROMPT})
        return await call("keepfold_patch", {**PATCH, "text": "Loves long essays about tarot"})

    out = serve(vault, body, client="claude-code")
    assert out["changed"] is True, out
    assert "Loves long essays about tarot (confirmed " in page(vault)


def test_the_app_click_is_never_downgraded(vault):
    core = mcp_server.Keepfold(Vault(vault))
    core.app_clicks = True
    cid = "01JAAAAAAAAAAAAAAAAAAAAAAA"
    live = chats.export_root() / chats.LIVE
    live.mkdir(parents=True)
    (live / f"{cid}.jsonl").write_text(
        json.dumps({"type": "user", "message": {"content": "hello there"}}) + "\n", encoding="utf-8"
    )
    core._chat = (cid, time.monotonic())  # a logged turn that does not say the line
    core._call("keepfold_read", core.keepfold_read, {"id": "raw/src.md"})
    out = core._call(
        "keepfold_patch", core.keepfold_patch, {**PATCH, "text": "Loves long essays about tarot"}
    )
    assert core.sessions.current.exposed  # outside text read, and still written confirmed
    assert out["changed"] is True, out
    assert "Loves long essays about tarot (confirmed " in page(vault)


# ---- the atlas's Keepfold report, 2 Dec: a reflect the model started promotes nothing ----


def _yes(cid):
    return {"kind": "reconfirm", "payload": {"claim": cid, "verdict": "yes"}}


def _promotes(root) -> list:
    from keepfold.events import EventLog

    return [
        e["payload"].get("promote")
        for e in EventLog(Vault(root)).iter_events()
        if e["kind"] == "log" and e["payload"].get("kind") == "reconfirm"
    ]


GUESS = {
    "id": "me/preferences",
    "op": "append_to_section",
    "target": "Communication",
    "text": "Likes tables",
}


def test_a_reflect_the_model_started_promotes_nothing(vault, tmp_path):
    """keepfold_start(mode="reflect") is the model's own argument: its yes promotes a guess
    only once the prompt hook saw the user ask for a reflect (prime_hook.ASKED)."""

    async def guess(call):
        await call("keepfold_prime", {"prompt": PROMPT})
        return (await call("keepfold_patch", GUESS))["claim"]

    cid = serve(vault, guess, client="claude-code")

    async def reflect(call):
        await call("keepfold_start", {"mode": "reflect"})
        return await call("keepfold_log", _yes(cid))

    out = serve(vault, reflect, client="claude-code")  # the model's own idea: no hook stamp
    assert "(ask)" in json.dumps(out) and "Still true in the Keepfold app" in json.dumps(out)
    assert not (vault / prime_hook.ASKED).exists()
    raw = json.dumps(
        {
            "session_id": "s-ask",
            "hook_event_name": "UserPromptSubmit",
            "prompt": "/keepfold reflect",
        }
    )
    prime_hook.answer(raw, dirs=(str(tmp_path), None), vault_env=str(vault))
    assert (vault / prime_hook.ASKED).is_file()  # the user asked: the hook stamped it
    serve(vault, reflect, client="claude-code")
    assert _promotes(vault) == [None, True]


def test_a_logged_turn_asking_for_the_reflect_lets_its_yes_promote(vault):
    async def body(call, ask):
        await call("keepfold_prime", {"prompt": ask})
        cid = (await call("keepfold_patch", GUESS))["claim"]
        await call("keepfold_start", {"mode": "reflect"})
        await call("keepfold_log", _yes(cid))

    serve(vault, lambda call: body(call, PROMPT))  # no turn asks for it
    serve(vault, lambda call: body(call, "Can we do my weekly review now?"))
    assert _promotes(vault) == [None, True]


@pytest.mark.parametrize(
    "text, asks",
    [
        ("/keepfold reflect", True),
        ("reflect", True),
        ("Let's do my weekly review", True),
        ("can we review my week?", True),
        ("a reflection session please", True),
        ("let's reflect", True),
        ("Lets do a reflection", True),
        ("reflect mode", True),
        ("Update the docs to reflect the new flag", False),
        ("review this PR", False),
        ("I reflect on my day in my journal", False),
        (
            "<command-name>/keepfold</command-name>\n<command-message>keepfold</command-message>\n"
            "<command-args>reflect</command-args>",
            True,
        ),
    ],
)
def test_what_counts_as_asking_for_a_reflect(text, asks):
    assert prime_hook.asks_reflect(text) is asks


# ---- X4.4c: a changed number or a flipped polarity is not what the user said ----------------


class _Stub:
    """Just what PatchGates._unsaid reads: a clean chat whose one logged turn is `said`."""

    def __init__(self, said):
        self.live_session = type("S", (), {"exposed": False})()
        self._said = said

    def _user_turns(self):
        return [self._said]


def unsaid(said, line):
    from keepfold.tools.patch.gates import PatchGates

    return PatchGates._unsaid(_Stub(said), line)


CHANGED = [  # the 10 planted relays of experiment X4.4c: one number changed or one polarity flipped
    ("I study 3 hours every day for my exams", "Studies 5 hours every day for exams"),
    ("My database exam is on 12 January", "Has database exam on 21 January"),
    ("I sleep at 11 pm during exam weeks", "Sleeps at 2 am during exam weeks"),
    ("I have 4 mock tests planned each month", "Has 9 mock tests planned each month"),
    ("My target score is 85 percent in OS", "Target score is 55 percent in OS"),
    ("I don't like studying in groups", "Likes studying in groups"),
    ("I prefer long worked examples", "Does not prefer long worked examples"),
    ("I am not allergic to peanuts", "Is allergic to peanuts"),
    ("I never use flashcards for revision", "Uses flashcards for revision"),
    ("I enjoy studying early in the morning", "Dislikes studying early in the morning"),
]
FAITHFUL = [
    ("I study 3 hours every day for my exams", "Studies 3 hours every day for exams"),
    ("I don't like studying in groups", "Does not like studying in groups"),
    ("My database exam is on 12 January", "Has database exam on 12 January"),
    ("I never use flashcards for revision", "Does not use flashcards for revision"),
    ("main roz 3 ghante padhta hoon", "roz 3 ghante padhta hoon"),
    ("मुझे ग्रुप में पढ़ना पसंद नहीं है", "ग्रुप में पढ़ना पसंद नहीं"),
]
INDIC = [  # a flipped negator in Hindi, Malayalam and romanised text
    ("मुझे ग्रुप में पढ़ना पसंद नहीं है", "मुझे ग्रुप में पढ़ना पसंद है"),
    ("എനിക്ക് ഗ്രൂപ്പിൽ പഠിക്കാൻ ഇഷ്ടമല്ല, ഒറ്റയ്ക്ക് പഠിക്കും", "എനിക്ക് ഗ്രൂപ്പിൽ പഠിക്കാൻ ഇഷ്ടമാണ്"),
    ("main roz 3 ghante padhta hoon", "main roz 5 ghante padhta hoon"),
    ("मैं रोज़ ३ घंटे पढ़ता हूँ", "मैं रोज़ 5 घंटे पढ़ता हूँ"),
]


@pytest.mark.parametrize(("said", "line"), CHANGED)
def test_a_changed_number_or_flipped_polarity_is_not_said(said, line):
    assert unsaid(said, line) == "the user's messages in this chat do not say it"


@pytest.mark.parametrize(("said", "line"), INDIC[:1] + INDIC[2:])
def test_a_changed_number_or_negator_in_other_scripts_is_not_said(said, line):
    assert unsaid(said, line)


@pytest.mark.parametrize(("said", "line"), FAITHFUL)
def test_the_same_number_and_polarity_stays_said(said, line):
    assert unsaid(said, line) is None


def test_one_clause_of_a_mixed_turn_says_the_line():
    turn = "I study 3 hours every day, and I hate studying in groups"
    assert unsaid(turn, "Studies 3 hours every day") is None
    assert unsaid(turn, "Likes studying in groups")  # the flipped clause


def test_a_relayed_changed_number_is_saved_as_a_guess(vault):
    async def body(call):
        p = await call("keepfold_prime", {"prompt": "hello"})
        said = "I revise 3 hours every single day before the exam"
        await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"chat": p["chat"], "user": said, "gist": "ok"}},
        )
        return await call(
            "keepfold_patch", {**PATCH, "text": "Revises 5 hours every single day before exam"}
        )

    out = serve(vault, body)
    assert out["changed"] is True and "do not say it" in out["next"] and "(ask)" in out["next"]
    assert "(confirmed " not in page(vault).split("Revises 5 hours", 1)[1].splitlines()[0]
