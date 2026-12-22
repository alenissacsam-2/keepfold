"""W2-8 Step A: a prime that returns a chat id owes a chat_turn log. The next recall, read, find or
context result ends with one reminder line, at most twice per chat, never on a log result, and any
keepfold_log clears it. The X-ray shows per app how many such primes were then logged after."""

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from keepfold import ack_rate, chats, log_owed, xray
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

READS = [
    ("keepfold_recall", {"query": "arrays"}),
    ("keepfold_find", {"query": "arrays"}),
    ("keepfold_read", {"id": "arrays-basics"}),
    ("keepfold_context", {"topic": "arrays"}),
]


def serve(root, body, client="claude-ai"):
    server = build_server(Vault(root), "owner")

    async def main():
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:

            async def call(name, args=None):
                r = await c.call_tool(name, args or {})
                assert not r.is_error, r.content
                return r.structured_content

            await body(call)

    anyio.run(main)


def reminded(out) -> bool:
    return "Log this turn: keepfold_log(" in str(out.get("next", ""))


def log_turn(cid, user="next question"):
    return {"kind": "chat_turn", "payload": {"chat": cid, "user": user, "gist": "ok"}}


def test_the_reminder_comes_twice_per_chat_on_reads_only(root):
    seen = []

    async def body(call):
        prime = await call("keepfold_prime", {"prompt": "Revise arrays for my exam"})
        cid = prime["chat"]
        assert not reminded(prime)
        for name, args in READS * 2:  # eight reads
            seen.append((name, await call(name, args)))
        seen.append(("cid", cid))

    serve(root, body)
    *reads, (_, cid) = seen
    assert [reminded(o) for _, o in reads] == [True, True] + [False] * 6
    line = reads[0][1]["next"].splitlines()[-1]
    assert line.endswith(
        f"payload={{'chat': '{cid}', 'user': <their message>, 'gist': <your last answer>}})."
    )


def test_a_log_clears_it_and_a_log_result_never_carries_it(root):
    outs = []

    async def body(call):
        cid = (await call("keepfold_prime", {"prompt": "Revise arrays for my exam"}))["chat"]
        outs.append(await call("keepfold_recall", {"query": "arrays"}))  # 1st reminder
        outs.append(await call("keepfold_log", log_turn(cid)))
        for name, args in READS:  # the app logs, so nothing is owed
            outs.append(await call(name, args))

    serve(root, body)
    assert reminded(outs[0]) and not any(reminded(o) for o in outs[1:])


def test_any_keepfold_log_clears_it(root):
    outs = []

    async def body(call):
        await call("keepfold_prime", {"prompt": "Revise arrays for my exam"})
        await call("keepfold_log", {"kind": "touch", "payload": {"ids": ["arrays-basics"]}})
        outs.append(await call("keepfold_recall", {"query": "arrays"}))

    serve(root, body)
    assert not reminded(outs[0])


def test_a_new_prime_owes_again_with_its_own_count(root):
    outs = []

    async def body(call):
        await call("keepfold_prime", {"prompt": "Revise arrays for my exam"})
        for _ in range(3):
            outs.append(await call("keepfold_recall", {"query": "arrays"}))
        second = (await call("keepfold_prime", {"prompt": "Now revise graphs for the quiz"}))[
            "chat"
        ]
        outs.append(await call("keepfold_recall", {"query": "arrays"}))
        outs.append(second)

    serve(root, body)
    *got, second = outs
    assert [reminded(o) for o in got] == [True, True, False, True]
    assert second in got[3]["next"]


def test_no_reminder_without_a_chat_id_or_after_off(root):
    outs = []

    async def body(call):
        await call("keepfold_prime", {"prompt": "Revise arrays for my exam"})  # owes a log
        await call("keepfold_prime", {"prompt": "//off\nRevise arrays"})  # a new chat, turned off
        outs.append(await call("keepfold_recall", {"query": "arrays"}))

    serve(root, body)
    assert not reminded(outs[0])
    outs.clear()

    async def code_body(call):  # Claude Code: its transcripts are read, a prime returns no chat
        assert "chat" not in await call("keepfold_prime", {"prompt": "Revise arrays"})
        outs.append(await call("keepfold_recall", {"query": "arrays"}))

    serve(root, code_body, client="claude-code")
    assert not reminded(outs[0])


def test_a_result_without_next_or_with_an_error_is_handled():
    owed = log_owed.LogOwed()
    owed.primed("01CHAT")
    assert owed.remind("keepfold_recall", {"error": "x", "next": "fix"}) == {
        "error": "x",
        "next": "fix",
    }
    got = owed.remind("keepfold_read", {"id": "a"})
    assert got["next"].startswith("Log this turn: keepfold_log(") and got["id"] == "a"
    assert owed.remind("keepfold_log", {"recorded": 1}) == {"recorded": 1}


# ---- the ACK-rate fold ----------------------------------------------------------------


def row(ts, chat=None, tool="keepfold_prime", client="claude-ai"):
    return {"ts": ts, "tool": tool, "client": client, **({"chat": chat} if chat else {})}


def test_ack_rate_counts_chat_turns_and_taught_between_primes():
    rows = [
        row("2026-12-01T10:00:00Z", "A"),  # a chat_turn joined: acked
        row("2026-12-01T11:00:00Z", "B"),  # nothing: not acked
        row("2026-12-01T12:00:00Z", "C"),  # taught before the next prime: acked
        row(
            "2026-12-01T13:00:00Z", "D"
        ),  # taught only after the window closed (next is none): acked
        row("2026-12-01T09:00:00Z"),  # no chat id: owes nothing
        row("2026-12-01T10:30:00Z", tool="keepfold_recall"),  # not a prime
    ]
    turns = {"A": 2, "B": 1, "C": 1, "D": 1}
    taught = ["2026-12-01T12:30:00Z", "2026-12-01T13:05:00Z"]
    assert ack_rate.fold(rows, taught, turns.get) == {"primes": 4, "acked": 3}
    assert ack_rate.fold(rows[:2], [], turns.get) == {"primes": 2, "acked": 1}
    assert ack_rate.fold([row("2026-12-01T09:00:00Z")], [], turns.get) is None


def test_a_taught_log_outside_the_primes_window_does_not_count():
    rows = [row("2026-12-01T10:00:00Z", "A"), row("2026-12-01T11:00:00Z", "B")]
    taught = ["2026-12-01T09:00:00Z", "2026-12-01T11:30:00Z"]
    # only B is acked: 11:30 follows it, and 09:00 is before A
    assert ack_rate.fold(rows, taught, lambda c: 0) == {"primes": 2, "acked": 1}


def test_the_xray_shows_the_rate_per_app(root):
    async def body(call):
        a = (await call("keepfold_prime", {"prompt": "Revise arrays for my exam"}))["chat"]
        await call("keepfold_log", log_turn(a))  # chat 1 logged
        await call("keepfold_prime", {"prompt": "Now revise graphs for the quiz"})  # chat 2 not

    serve(root, body)
    (app,) = [c for c in xray.view(Vault(root))["clients"] if c["name"] == "claude-ai"]
    assert app["ack"] == {"primes": 2, "acked": 1}
    assert chats.user_turns("no-such-chat") == 0
