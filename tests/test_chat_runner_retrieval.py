"""The local chat, part 1: `localllm.Runner.stream` against fake streaming runners (Ollama
NDJSON, OpenAI-compatible SSE), `chat.when`, retrieval with a date range, the private switch,
history trimming, and storage under .keepfold/browse/chat/. Loopback fakes only; no model."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import http.client
import json
import threading
import time
from datetime import datetime

import pytest
from _chat_helpers import MSGS, SECRET, TODAY, _paths, _secret, _turn, stream, vault  # noqa: F401  (fixtures, taken as arguments)
from conftest import note

from keepfold import ask, chat, localllm, semantic

pytestmark = pytest.mark.usefixtures("home")


# ---- Runner.stream ---------------------------------------------------------------------------


def test_ollama_streams_ndjson_without_thinking(stream):
    s = stream("ollama", ["Hel", "lo", " there"])
    assert list(s.runner().stream(MSGS, max_tokens=50, temperature=0.3)) == ["Hel", "lo", " there"]
    body = s.bodies[0]
    assert body["stream"] is True and body["think"] is False
    assert body["options"] == {"temperature": 0.3, "num_predict": 50}


def test_openai_qwen_trick_and_reasoning_dropped(stream):
    s = stream("openai", ["The answer", " [1]."], think=3)
    seen = []
    got = list(s.runner("qwen3.5-2b").stream(MSGS, on_thinking=lambda: seen.append(1)))
    assert got == ["The answer", " [1]."] and len(seen) == 3
    msgs = s.bodies[0]["messages"]
    assert msgs[1]["content"] == "hi /no_think"  # the last user message
    assert msgs[-1] == {"role": "assistant", "content": "<think>\n\n</think>\n\n"}
    assert s.bodies[0]["stream"] is True and MSGS[1]["content"] == "hi"  # caller's list intact


def test_openai_without_qwen_has_no_trick(stream):
    s = stream("openai", ["ok"])
    list(s.runner("llama-3b").stream(MSGS))
    assert s.bodies[0]["messages"] == MSGS


@pytest.mark.parametrize(
    "pieces",
    [
        ["<think>plan</think>Answer"],
        ["<thi", "nk>pl", "an</th", "ink>Ans", "wer"],
        ["  <THINK>x", "</think>\n\nAnswer"],
        ["<", "think", ">", "a", "<", "/think", ">", "Answer"],
    ],
)
def test_think_tags_are_stripped_across_chunks(stream, pieces):
    s = stream("ollama", pieces)
    assert "".join(s.runner().stream(MSGS)) == "Answer"


def test_a_lone_angle_bracket_still_arrives(stream):
    s = stream("ollama", ["a <", "b and <th", "e end"])
    assert "".join(s.runner().stream(MSGS)) == "a <b and <the end"


def test_cancel_stops_and_closes(stream):
    s = stream("ollama", [f"w{i} " for i in range(40)], delay=0.05)
    cancel = threading.Event()
    got = []
    for piece in s.runner().stream(MSGS, cancel=cancel):
        got.append(piece)
        if len(got) == 2:
            cancel.set()
    assert len(got) == 2
    time.sleep(0.3)
    assert s.sent < 40  # the server saw the connection go


@pytest.mark.parametrize(
    "base",
    ["http://10.0.0.5:11434", "https://api.example.com", "http://127.0.0.1.example.com:1234"],
)
def test_stream_refuses_a_non_loopback_runner(base, monkeypatch):
    monkeypatch.setattr(localllm, "_OPENER", None)  # never reached
    with pytest.raises(ValueError, match="loopback"):
        list(localllm.Runner("openai", base, "m").stream(MSGS))


def test_a_cut_stream_is_an_oserror(monkeypatch):
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            yield b'{"message":{"content":"part"},"done":false}\n'
            raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(localllm._OPENER, "open", lambda req, timeout: Resp())
    it = localllm.Runner("ollama", "http://127.0.0.1:11434", "m").stream(MSGS)
    assert next(it) == "part"
    with pytest.raises(OSError, match="broke off"):
        next(it)


def test_chat_and_probe_survive_http_client_errors(monkeypatch):
    """C8: IncompleteRead/BadStatusLine are not OSError; they must read as no answer."""

    def broken(*a, **k):
        raise http.client.BadStatusLine("x")

    monkeypatch.setattr(localllm, "_request", broken)
    r = localllm.Runner("ollama", "http://127.0.0.1:11434", "m")
    assert r.chat("s", "u") is None
    assert localllm._probe("ollama", "http://127.0.0.1:11434", "/api/tags", None) is None


# ---- choosing a model (C7) and lms only when needed (C15) -------------------------------------


def test_pick_never_takes_an_embedding_model():
    names = [
        "qwen3-embedding:0.6b",
        "embeddinggemma:300m",
        "nomic-embed-text:latest",
        "bge-m3",
        "qwen3.5:2b",
        "llama3:8b",
    ]
    assert localllm._pick(names, None) == "qwen3.5:2b"
    assert localllm._pick(["nomic-embed-text", "llama3:8b"], None) == "llama3:8b"
    assert localllm._pick(["nomic-embed-text"], None) is None


def test_ollama_capabilities_decide(stream, monkeypatch):
    real = localllm._request

    def fake(url, body, timeout):
        if url.endswith("/api/show"):
            return {"capabilities": ["embedding"] if body["model"] == "tiny:1b" else ["completion"]}
        return real(url, body, timeout)

    s = stream("ollama", models=["tiny:1b", "chat:3b"])
    monkeypatch.setattr(localllm, "_request", fake)
    monkeypatch.setattr(localllm, "_PROBES", [("ollama", s.base, "/api/tags")])
    assert localllm.find({}).model == "chat:3b"


def test_lms_is_not_asked_when_ollama_answers(stream, monkeypatch):
    s = stream("ollama", models=["qwen3.5:2b"])
    monkeypatch.setattr(localllm, "_PROBES", [("ollama", s.base, "/api/tags")])
    monkeypatch.setattr(
        localllm, "ensure_lmstudio", lambda *a, **k: pytest.fail("lms asked though Ollama answered")
    )
    assert localllm.find({"localllm": {"enabled": True}}).model == "qwen3.5:2b"


# ---- when ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, lo, hi",
    [
        ("what did I read today", "2026-11-18", "2026-11-18"),
        ("which sites did I visit yesterday?", "2026-11-17", "2026-11-17"),
        ("the day before yesterday", "2026-11-16", "2026-11-16"),
        ("which site about X did I visit 3 days ago?", "2026-11-14", "2026-11-16"),
        ("a few days ago", "2026-11-14", "2026-11-16"),
        ("two weeks ago", "2026-11-01", "2026-11-07"),
        ("a month ago", "2026-10-12", "2026-10-26"),
        ("this week", "2026-11-16", "2026-11-18"),
        ("what did I read last week about exams?", "2026-11-09", "2026-11-15"),
        ("this month", "2026-11-01", "2026-11-18"),
        ("last month", "2026-10-01", "2026-10-31"),
        ("on 12 Nov", "2026-11-12", "2026-11-12"),
        ("Nov 12", "2026-11-12", "2026-11-12"),
        ("on 2026-11-12", "2026-11-12", "2026-11-12"),
        ("12th of November 2025", "2025-11-12", "2025-11-12"),
        ("on 3 Dec", "2025-12-03", "2025-12-03"),  # no year, after today: last year's
        ("in October", "2026-10-01", "2026-10-31"),
        ("in December", "2025-12-01", "2025-12-31"),
        ("since 1 Nov", "2026-11-01", "2026-11-18"),
        ("since 2026-11-10", "2026-11-10", "2026-11-18"),
        ("in the last 3 days", "2026-11-16", "2026-11-18"),  # 3 days, today the third
        ("past week", "2026-11-12", "2026-11-18"),
        ("the last 2 weeks", "2026-11-05", "2026-11-18"),
        ("past 2 to 3 days", "2026-11-16", "2026-11-18"),
        ("last night", "2026-11-17", "2026-11-17"),
        ("what is due tomorrow?", "2026-11-19", "2026-11-19"),
        ("what did I do on Monday?", "2026-11-16", "2026-11-16"),  # TODAY is a Wednesday
        ("last Monday", "2026-11-16", "2026-11-16"),
        ("on Wednesday", "2026-11-18", "2026-11-18"),  # today
        ("last Wednesday", "2026-11-11", "2026-11-11"),  # "last": never today
        ("on friday", "2026-11-13", "2026-11-13"),
        ("this weekend", "2026-11-14", "2026-11-15"),
        ("what did I read over the weekend", "2026-11-14", "2026-11-15"),
        ("Sept 3", "2026-09-03", "2026-09-03"),
        ("on 5 Nov. 2026", "2026-11-05", "2026-11-05"),
        ("my marks 90 on 12 Nov", "2026-11-12", "2026-11-12"),  # a bad first match, then a real one
    ],
)
def test_when(text, lo, hi):
    got = chat.when(text, TODAY)
    assert got and (got[0].isoformat(), got[1].isoformat()) == (lo, hi)


@pytest.mark.parametrize(
    "text",
    [
        "what did I learn about Dijkstra?",
        "31 Feb",
        "",
        "and its running time?",
        "may I ask about heaps",
        # words that start like a month are not months
        "what did I learn in market research?",
        "summarize my 3 decisions",
        "the novel 2 chapters",
        "in decent shape",
        "2 junior roles",
        "4 octaves",
        "8 augments",
        "Cyber Monday deals",
        "the weekend effect in markets",
    ],
)
def test_when_none(text):
    assert chat.when(text, TODAY) is None


def test_topic_drops_the_date_and_generic_words():
    for text, want in (
        ("Which sites did I visit yesterday?", ""),
        ("which website about binary search did I visit 3 days ago?", "binary search"),
    ):
        got = chat._when(text, TODAY)
        assert chat.topic(text, got[2]) == want


def test_a_range_keeps_only_pages_dated_inside_it(vault):
    found = ask._passages(
        vault,
        "car motor 3 days ago",
        8,
        between=("2026-11-14", "2026-11-16"),
        sources=ask.SOURCES,
        topic="car motor",
    )
    assert set(_paths(found)) == {
        "browse/private/browse-private-2026-11-15.md",
        "browse/private/browse-private-2026-11-14.md",
        "notes/kitchen-day.md",
    }
    assert _paths(found)[0] == "browse/private/browse-private-2026-11-15.md"  # by topic
    assert {p["day"] for p in found} <= {"2026-11-14", "2026-11-15", "2026-11-16"}
    # no range: the undated note and the older day come back
    assert {"notes/engines.md", "browse/private/browse-private-2026-11-10.md"} <= set(
        _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    )


def test_an_undated_note_counts_on_the_day_its_file_changed(vault):
    # keepfold_add writes notes without a date; "what did I note on 15 Nov" still finds them
    import os
    from datetime import datetime

    note(
        vault.root,
        "notes/gearbox.md",
        "kind: note\ntitle: Gearbox\n",
        "# Gearbox\n\nCar motor gears.",
    )
    note(
        vault.root,
        "concepts/torque.md",
        "kind: concept\ntitle: Torque\n",
        "# Torque\n\nCar motor torque.",
    )  # concepts stay undated: tools rewrite them
    t = datetime(2026, 11, 15, 12).timestamp()
    for p in ("notes/gearbox.md", "concepts/torque.md", "notes/engines.md"):
        os.utime(vault.root / p, (t, t))
    found = ask._passages(
        vault, "car motor", 8, between=("2026-11-15", "2026-11-15"), topic="car motor"
    )
    assert "notes/gearbox.md" in _paths(found)
    assert "concepts/torque.md" not in _paths(found)
    assert "notes/engines.md" not in _paths(found)  # no kind: not a note page
    assert next(p for p in found if p["path"] == "notes/gearbox.md")["day"] == "2026-11-15"


def test_no_topic_lists_the_days_newest_first(vault):
    found = ask._passages(
        vault,
        "which sites did I visit",
        8,
        between=("2026-11-14", "2026-11-15"),
        sources=ask.SOURCES,
        topic="",
    )
    assert _paths(found) == [
        "browse/private/browse-private-2026-11-15.md",
        "browse/private/browse-private-2026-11-14.md",
    ]


def test_source_switches(vault):
    off = {"private": False}
    assert not any(
        p.startswith("browse/private/")
        for p in _paths(ask._passages(vault, "car motor", 8, sources=off))
    )
    only_private = ask._passages(
        vault,
        "car motor",
        8,
        sources={"notes": False, "chats": False, "browsing": False, "private": True},
    )
    assert only_private and all(p["kind"] == "browse" for p in only_private)


def test_the_private_switch_covers_private_notes(vault, stream):
    _secret(vault)
    found = ask._passages(vault, "car motor", 8, sources=ask.SOURCES)
    hit = next(p for p in found if p["path"] == SECRET)
    assert hit["kind"] == "note" and "zanzibarquux" in hit["text"]
    assert SECRET not in _paths(ask._passages(vault, "car motor", 8, sources={"private": False}))
    # under MIN_COS
    assert SECRET not in _paths(ask._passages(vault, "pasta recipe", 8, sources=ask.SOURCES))
    only = ask._passages(
        vault,
        "car motor",
        8,
        sources={"notes": False, "chats": False, "browsing": False, "private": True},
    )
    assert SECRET in _paths(only)
    s = stream("ollama", ["It is in [1]."])
    _turn(vault, None, "car motor", s.runner())
    assert "zanzibarquux" in s.bodies[-1]["messages"][-1]["content"]  # the local model reads it
    off = dict(chat.get_settings(), sources=dict(ask.SOURCES, private=False))
    _turn(vault, None, "car motor", s.runner(), settings=off)
    assert "zanzibarquux" not in json.dumps(s.bodies[-1])


def test_passages_leave_private_pages_out_unless_asked(vault):
    _secret(vault)
    got = _paths(ask._passages(vault, "car motor", 8))  # a caller that does not say
    assert "notes/engines.md" in got and SECRET not in got
    assert not any(p.startswith("browse/private/") for p in got)


def test_private_vectors_are_kept_while_a_file_is_unchanged(vault, monkeypatch):
    _secret(vault)
    reads = []
    page = ask._page
    monkeypatch.setattr(ask, "_page", lambda v, p, i: reads.append(p) or page(v, p, i))
    embed = semantic._embedder
    assert SECRET in _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    memo = ask._PRIVATE[vault.root]
    assert vault.root / SECRET in memo
    assert all(e[2].base is None for e in memo.values())  # copies: no batch array kept alive
    reads.clear()
    embed.texts.clear()
    assert SECRET in _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    assert reads == [vault.root / SECRET]  # only the hit is read again, for its text
    assert not any("zanzibarquux" in t for t in embed.texts)  # nothing re-embedded
    (vault.root / SECRET).unlink()
    assert SECRET not in _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    assert vault.root / SECRET not in ask._PRIVATE[vault.root]  # a deleted page drops out


def test_the_first_private_pass_keeps_to_its_time_cap(vault, monkeypatch):
    _secret(vault)
    monkeypatch.setattr(semantic, "HEAD_BUDGET", 0)  # no time for chunk 0 this question
    assert SECRET not in _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    assert ask._PRIVATE[vault.root] == {}
    monkeypatch.setattr(semantic, "HEAD_BUDGET", 1.0)  # a later question embeds it
    assert SECRET in _paths(ask._passages(vault, "car motor", 8, sources=ask.SOURCES))
    long = "## Part\n\nCar motor zanzibarquux.\n\n" * 400  # several chunks
    note(vault.root, "notes/secret-long.md", "title: Secret long\nprivate: true\n", long)
    monkeypatch.setattr(semantic, "RECALL_BUDGET", 0)  # chunk 0 only, the rest later
    ask._passages(vault, "car motor", 8, sources=ask.SOURCES)
    _, starts, _, full = ask._PRIVATE[vault.root][vault.root / "notes/secret-long.md"]
    assert starts == [0] and not full
    monkeypatch.setattr(semantic, "RECALL_BUDGET", 1.0)
    ask._passages(vault, "car motor", 8, sources=ask.SOURCES)
    _, starts, _, full = ask._PRIVATE[vault.root][vault.root / "notes/secret-long.md"]
    assert len(starts) > 1 and full


def test_chat_private_notes_never_reach_mcp_or_the_dashboard(vault):
    """The guard: after Chat searched the private note, the shared index, its vector cache,
    the MCP tools and the dashboard still never hold it."""
    from conftest import run

    from keepfold import dashboard

    _secret(vault)
    assert SECRET in _paths(ask._passages(vault, "car motor zanzibarquux", 8, sources=ask.SOURCES))
    marks = ("secret-garage", "Secret garage", "zanzibarquux")
    got = []

    async def body(call):
        q = "car motor garage stash"  # context and prime echo the query: no mark in it
        got.append(await call("keepfold_find", {"query": q}))
        got.append(await call("keepfold_recall", {"query": q}))
        got.append(await call("keepfold_recall", {"query": q, "chats": True}))
        got.append(await call("keepfold_read", {"id": "secret-garage"}))
        got.append(await call("keepfold_prime", {"prompt": q}))
        got.append(await call("keepfold_context", {"topic": q}))

    run(vault.root, body)
    assert got[1]["hits"] or got[0]["hits"]  # the query does find the public car note
    read = got.pop(3)  # its error message echoes the id asked for, nothing else
    assert read["error"] == "unknown_id" and not any(m in json.dumps(read) for m in marks[1:])
    for out in got:
        assert not any(m in json.dumps(out) for m in marks), out
    assert "secret-garage" not in semantic._read(vault.root)  # the shared vector cache
    blob = json.dumps(dashboard.build_data(vault, now=datetime(2026, 11, 18, 12).astimezone()))
    assert not any(m in blob for m in marks)


# ---- history and storage ---------------------------------------------------------------------


def test_history_keeps_the_last_turns_within_budget(monkeypatch):
    msgs = [
        {"role": "user" if i % 2 == 0 else "assistant", "text": f"m{i} " + "x" * 400}
        for i in range(12)
    ]
    got = chat.history(msgs)
    assert len(got) == chat.TURNS and got[0]["role"] == "user"
    assert got[-1]["content"].startswith("m11")
    monkeypatch.setattr(chat, "HISTORY_BUDGET", 1000)
    got = chat.history(msgs)
    assert sum(len(m["content"]) for m in got) <= 1000 and got[-1]["content"].startswith("m11")
    assert got[0]["role"] == "user"  # an assistant message never leads
    two = chat.history([{"role": "user", "text": "a"}, {"role": "user", "text": "b"}])
    assert two == [{"role": "user", "content": "a\n\nb"}]


def test_remembers_marks_the_oldest_message_the_model_still_gets(monkeypatch):
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"m{i}"} for i in range(4)]
    assert chat.remembers([]) == 0 and chat.remembers(msgs) == 0  # all of them: no line
    msgs += [{"role": "user" if i % 2 == 0 else "assistant", "text": f"m{i}"} for i in range(4, 10)]
    assert chat.remembers(msgs) == 10 - chat.TURNS
    assert chat.history(msgs)[0]["content"] == msgs[chat.remembers(msgs)]["text"]
    monkeypatch.setattr(chat, "HISTORY_BUDGET", 3)
    assert chat.remembers(msgs) == 10  # not even the last fits: the line goes below them all
    off = [
        {"role": "user", "text": "q"},
        {"role": "assistant", "text": "a", "switches": {**ask.SOURCES, "private": True}},
        {"role": "user", "text": "q2"},
        {"role": "assistant", "text": "a2", "switches": {**ask.SOURCES, "private": False}},
    ]
    monkeypatch.setattr(chat, "HISTORY_BUDGET", 3000)
    assert chat.remembers(off, {**ask.SOURCES, "private": False}) == 2


def test_the_done_event_says_where_the_memory_starts(vault, stream):
    s = stream("ollama", ["Answer [1]."])
    cid = None
    for q in ("car motor", "car motor torque", "car motor gearbox", "car motor oil"):
        cid, ev = _turn(vault, cid, q, s.runner())
    assert ev[-1]["t"] == "done" and ev[-1]["remembers"] == 8 - chat.TURNS


def test_ids_are_strict_ulids(vault):
    for bad in (
        "../x",
        "..\\..\\config",
        "01ARZ3NDEKTSV4RRFFQ69G5FA",
        "01arz3ndektsv4rrffq69g5fav",
        "01ARZ3NDEKTSV4RRFFQ69G5FAV/../x",
        None,
        5,
        "01ARZ3NDEKTSV4RRFFQ69G5FAU",
    ):
        with pytest.raises(ValueError):
            chat.load(vault, bad)
    assert chat.load(vault, chat.new()) == []


def test_storage_list_delete(vault):
    a, b = chat.new(), chat.new()
    chat._save(
        vault,
        a,
        [
            {"role": "user", "text": "x" * 80 + " tail", "ts": "2026-11-17T10:00:00Z"},
            {"role": "assistant", "text": "y", "ts": "2026-11-17T10:00:05Z"},
        ],
        True,
    )
    chat._save(vault, b, [{"role": "user", "text": "second", "ts": "2026-11-18T09:00:00Z"}], True)
    assert (vault.root / ".keepfold" / "browse" / "chat" / f"{a}.jsonl").is_file()
    rows = chat.list(vault)
    assert [r["id"] for r in rows] == [b, a]
    assert rows[1] == {"id": a, "title": "x" * 60, "updated": "2026-11-17T10:00:05Z", "count": 2}
    assert chat.delete(vault, a) and not chat.delete(vault, a)
    assert chat.delete_all(vault) == 1 and chat.list(vault) == []


def test_settings_validate_and_keep_other_keys(home):
    from keepfold import taint

    taint.write_config({"vault": "x", "chat": {"other": 1}})
    assert chat.get_settings() == chat.DEFAULTS
    for bad in (
        {"length": "huge"},
        {"temperature": 2},
        {"temperature": True},
        {"passages": 3},
        {"passages": 13},
        {"passages": 5.5},
        {"history": "no"},
        {"sources": {"web": True}},
        {"sources": {"notes": 1}},
        {"model": "x"},
        {"passages": float("inf")},
        {"temperature": float("nan")},
    ):
        with pytest.raises(ValueError):
            chat.save_settings(bad)
    got = chat.save_settings({"length": "long", "passages": 4, "sources": {"private": False}})
    assert got["length"] == "long" and got["passages"] == 4
    assert got["sources"] == {"notes": True, "chats": True, "browsing": True, "private": False}
    cfg = taint.config()
    assert cfg["vault"] == "x" and cfg["chat"]["other"] == 1
    taint.write_config({"chat": {"temperature": "hot", "passages": 99}})  # bad on disk: defaults
    assert chat.get_settings()["temperature"] == 0.2 and chat.get_settings()["passages"] == 5
