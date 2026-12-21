"""The brain's prefetch and result cache (keepfold.prefetch). A cached selection is the same
bytes a miss gives, is served only while nothing it read has changed (a write by another Vault or
another process, a forget), never crosses callers, keeps every side effect of a miss, and a
prefetch never delays the hook's answer or breaks anything."""

import json
import subprocess
import sys
import threading
from collections import deque

import anyio
import pytest
from conftest import FakeEmbed, note

from keepfold import brain_host, forget, prefetch, semantic, xray
from keepfold.mcp_server import Keepfold
from keepfold.tools.prime import PrimeTools
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
PROMPT = "what do I know about zebra herd migration"
PAGE = ("title: Zebra herd notes\nsummary: zebra herd migration routes\n", "zebra herd migration")


@pytest.fixture(autouse=True)
def _fake_model(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


@pytest.fixture
def cache(monkeypatch):
    """A cache that is also the process's (`prefetch.CACHE`, what a forget clears)."""
    mine = prefetch.Cache()
    monkeypatch.setattr(prefetch, "CACHE", mine)
    return mine


@pytest.fixture
def computes(monkeypatch, zebra):
    """The selections computed (cache misses), counted."""
    seen: list[str] = []
    real = PrimeTools._prime_select

    def counted(self, prompt, *a, **k):
        seen.append(prompt)
        return real(self, prompt, *a, **k)

    monkeypatch.setattr(PrimeTools, "_prime_select", counted)
    return seen


def core(root, cache=None, client="claude-code", role="owner"):
    """A core as a brain connection's is: over MCP, a client name, the cache."""
    c = Keepfold(Vault(root), role)
    c.over_mcp, c.sessions.client, c.cache = True, client, cache
    return c


def prime(c, prompt=PROMPT, related_only=True):
    return c.keepfold_prime(prompt, related_only=related_only)


@pytest.fixture
def zebra(root):
    """A vault with a zebra page and its vector store already made: the first search makes the
    store, which moves the marker (stamp) while it runs, so that call is not kept."""
    note(root, "notes/zebra.md", *PAGE)
    prime(core(root))
    return root


# -- hit equals miss --------------------------------------------------------------------------


@pytest.mark.parametrize("related_only", [True, False])
def test_a_hit_is_what_a_miss_gives_byte_for_byte(
    zebra, cache, computes, related_only, monkeypatch
):
    # a test asked about is not asked about again for 3 days: leave that out, the cache is the point
    monkeypatch.setattr(PrimeTools, "_asked_lately", lambda self: set())
    plain = json.dumps(prime(core(zebra), related_only=related_only), sort_keys=True)
    c = core(zebra, cache)
    miss = json.dumps(prime(c, related_only=related_only), sort_keys=True)
    hit = json.dumps(prime(c, related_only=related_only), sort_keys=True)
    assert "zebra" in plain and plain == miss == hit
    assert len(computes) == 2  # the plain core's and the first cached call's; the hit made none
    other = json.dumps(prime(core(zebra, cache), related_only=related_only), sort_keys=True)
    assert other == plain and len(computes) == 2  # another connection of the same caller too


def test_the_arguments_are_in_the_key(zebra, cache, computes):
    c = core(zebra, cache)
    prime(c)
    prime(c, related_only=False)
    prime(c, "what do I know about zebras")
    assert len(computes) == 3 and len(cache) == 3


# -- validity ---------------------------------------------------------------------------------


def _file(root):
    note(root, "notes/giraffe.md", "title: Giraffe\nsummary: zebra giraffe herd\n", "zebra herd")


def _other_vault(root):
    v = Vault(root)
    v.write_text(
        v.root / "notes" / "giraffe.md",
        "---\ntitle: Giraffe\nsummary: zebra giraffe herd\n---\nzebra herd\n",
    )


def _event(root):
    other = core(root)
    other._call(
        "keepfold_log", other.keepfold_log, {"kind": "touch", "payload": {"ids": ["zebra"]}}
    )


def _edit_me(root):
    (root / "me" / "profile.md").write_text(
        (root / "me" / "profile.md").read_text("utf-8") + "\n- zebra keeper\n", encoding="utf-8"
    )


def _setting(root):
    (root / xray.SETTINGS).parent.mkdir(exist_ok=True)
    (root / xray.SETTINGS).write_text(json.dumps({"pin": ["zebra"], "mute": []}), encoding="utf-8")


@pytest.mark.parametrize("write", [_other_vault, _event, _edit_me, _setting])
def test_a_write_between_the_prefetch_and_the_lookup_is_a_miss(zebra, cache, computes, write):
    c = core(zebra, cache)
    prime(c)
    prime(c)
    assert len(computes) == 1
    write(zebra)
    prime(c)
    assert len(computes) == 2


def test_an_outside_editors_page_waits_for_a_scan(zebra, cache, computes):
    """The shortcut (prefetch.marker): a hit scans no page files, so a page a program outside
    Keepfold wrote shows at the next call that scans (here a miss, another prompt)."""
    c = core(zebra, cache)
    prime(c)
    _file(zebra)
    assert "giraffe" not in json.dumps(prime(c)) and len(computes) == 1  # a hit
    assert "giraffe" in json.dumps(prime(c, "what do I know about zebra giraffe herd"))


def test_the_calls_own_writes_leave_the_entry_valid(zebra, cache, computes):
    """`_call` writes the client's seen mark and the X-ray row before and after the selection;
    neither is a page, so neither may cost the next call its hit."""
    c = core(zebra, cache)
    args = {"prompt": PROMPT, "related_only": True}
    first = c._call("keepfold_prime", c.keepfold_prime, dict(args))
    second = c._call("keepfold_prime", c.keepfold_prime, dict(args))
    third = c._call("keepfold_prime", c.keepfold_prime, dict(args))
    assert len(computes) == 1 and first == second == third


def test_a_page_write_changes_the_write_token(zebra):
    before = prefetch._written(zebra)
    _other_vault(zebra)
    assert len(prefetch._written(zebra)) == 8 and prefetch._written(zebra) != before
    inside = prefetch._written(zebra)
    Vault(zebra).write_text(zebra / ".keepfold" / "x.txt", "x")  # not a page
    assert prefetch._written(zebra) == inside


def test_a_write_by_another_process_is_a_miss(zebra, cache, computes):
    c = core(zebra, cache)
    prime(c)
    code = (
        "import sys\nfrom pathlib import Path\nfrom keepfold.vault import Vault\n"
        "v = Vault(Path(sys.argv[1]))\n"
        "v.write_text(v.root / 'notes' / 'giraffe.md', '---\\ntitle: Giraffe\\n"
        "summary: zebra giraffe herd\\n---\\nzebra herd\\n')\n"
    )
    subprocess.run([sys.executable, "-c", code, str(zebra)], check=True, timeout=120)
    out = prime(c)
    assert len(computes) == 2 and "giraffe" in json.dumps(out)


def test_an_entry_expires(zebra, computes):
    now = [0.0]
    cache = prefetch.Cache(ttl=10, clock=lambda: now[0])
    c = core(zebra, cache)
    prime(c)
    now[0] = 9
    prime(c)
    assert len(computes) == 1
    now[0] = 10
    prime(c)
    assert len(computes) == 2


def test_the_cache_keeps_the_newest_entries():
    cache = prefetch.Cache(max_entries=2)
    cache.put(("a", "r"), (1,), "A")
    cache.put(("b", "r"), (1,), "B")
    cache.get(("a", "r"), (1,))  # a is the newest now
    cache.put(("c", "r"), (1,), "C")
    assert cache.get(("b", "r"), (1,)) is None and cache.get(("a", "r"), (1,)) == "A"
    assert cache.get(("c", "r"), (2,)) is None and len(cache) == 1  # a marker moved: gone


def test_a_value_is_a_copy(cache):
    cache.put(("a", "r"), (1,), {"x": [1]})
    cache.get(("a", "r"), (1,))["x"].append(2)
    assert cache.get(("a", "r"), (1,)) == {"x": [1]}


# -- forget -----------------------------------------------------------------------------------


def test_a_forgotten_page_never_comes_back_from_the_cache(zebra, cache, computes):
    c = core(zebra, cache)
    assert "zebra" in json.dumps(prime(c))
    assert len(cache) == 1
    forget.page(Vault(zebra), "zebra")
    assert len(cache) == 0  # cleared, not just invalid
    out = json.dumps(prime(c))
    assert "Zebra herd notes" not in out and len(computes) == 2


def test_a_forget_clears_before_it_writes(zebra, cache, monkeypatch):
    seen = []
    monkeypatch.setattr(prefetch, "clear", lambda root=None: seen.append(str(root)))
    forget.page(Vault(zebra), "zebra")
    assert len(seen) >= 2 and set(seen) == {str(Vault(zebra).root)}  # its start, its end


# -- callers do not share ---------------------------------------------------------------------


def test_the_key_holds_every_input_of_the_caller(zebra, monkeypatch):
    def key(**kw):
        c = core(zebra)
        for k, v in kw.items():
            setattr(c, k, v)
        return prefetch.key(c, "keepfold_prime", (PROMPT, True))

    base = key()
    others = [
        key(role="reader"),
        key(excluded="work"),
        key(private=True),
        key(app_clicks=True),
        key(home_reads=False),
        key(over_mcp=False),
        key(touched={"zebra"}),
        prefetch.key(core(zebra, client="codex-mcp-client"), "keepfold_prime", (PROMPT, True)),
        prefetch.key(core(zebra), "keepfold_prime", (PROMPT, False)),
        prefetch.key(core(zebra), "keepfold_recall", (PROMPT, True)),
    ]
    monkeypatch.setenv("KEEPFOLD_X_TEST", "1")
    others.append(key())
    assert base not in others and len(set(others)) == len(others)


def test_a_connection_env_is_in_the_key(zebra):
    from keepfold import brain_mcp

    c = core(zebra)
    base = prefetch.key(c, "keepfold_prime", ())
    token = brain_mcp.CONTEXT.set(
        brain_mcp.Preamble("d", "p", {"KEEPFOLD_CHATS_DIR": "x"}, "owner", None, 1, "v", "c")
    )
    try:
        assert prefetch.key(c, "keepfold_prime", ()) != base
    finally:
        brain_mcp.CONTEXT.reset(token)


def test_another_client_or_role_never_gets_an_entry(zebra, cache, computes):
    prime(core(zebra, cache))
    for kw in ({"client": "codex-mcp-client"}, {"role": "reader"}):
        before = len(computes)
        prime(core(zebra, cache, **kw))
        assert len(computes) == before + 1, kw


# -- side effects of a hit --------------------------------------------------------------------


def test_a_hit_writes_the_xray_row_a_miss_writes(zebra, cache):
    c = core(zebra, cache)
    prime(c)
    prime(c)
    from keepfold import logwriter

    logwriter.flush(Vault(zebra))
    rows = [r for r in xray.rows(Vault(zebra)) if r["tool"] == "keepfold_prime"]
    assert len(rows) == 3 and rows[1]["served"] == rows[2]["served"]  # the fixture's, then two


def test_a_hit_exposes_the_session_as_a_miss_does(root, cache):
    note(
        root,
        "resources/web.md",
        "title: Zebra web page\nsummary: zebra herd migration\nsource: https://example.com/zebra\n",
        "zebra herd migration",
    )
    prime(core(root))  # makes the vector store
    first = core(root, cache)
    prime(first)
    assert first.sessions._exposed_at is not None  # a miss: outside text was served
    second = core(root, cache)
    assert second.sessions._exposed_at is None
    prime(second)  # a hit
    assert second.sessions._exposed_at is not None


def test_visits_served_expose_on_a_hit(zebra, cache, monkeypatch):
    monkeypatch.setattr(Keepfold, "_visits", lambda self, *a, **k: ["- a video watched"])
    first = core(zebra, cache)
    prime(first)
    second = core(zebra, cache)
    prime(second)
    assert first.sessions._exposed_at is not None and second.sessions._exposed_at is not None


def test_a_hit_logs_its_chat_as_a_miss_does(zebra, cache, computes):
    from keepfold import chats

    c = core(zebra, cache, client="claude-ai")
    first = prime(c, related_only=False)
    second = prime(c, related_only=False)  # a hit: its chat's log is still written
    assert len(computes) == 1 and first["chat"] != second["chat"]
    live = chats.export_root() / chats.LIVE
    for chat in (first["chat"], second["chat"]):
        assert PROMPT in (live / f"{chat}.jsonl").read_text("utf-8")


def test_a_handoff_note_is_served_once_never_from_the_cache(zebra, cache):
    other = core(zebra, None, client="chatgpt")
    other._call(
        "keepfold_add", other.keepfold_add, {"kind": "handoff", "title": "Remember the quokka"}
    )
    c = core(zebra, cache)
    first = prime(c)
    assert "quokka" in first["context"] and len(cache) == 0  # not stored
    second = prime(c)
    third = prime(c)
    assert "quokka" not in second["context"] and second == third and len(cache) == 1


def test_the_morning_letter_is_served_once_never_from_the_cache(zebra, cache, monkeypatch):
    from keepfold import prime as prime_mod

    letter = [True]  # until a prime has served it
    monkeypatch.setattr(
        prime_mod, "letter_lines", lambda *a: ["- the night read your week"] if letter[0] else []
    )
    c = core(zebra, cache)
    first = prime(c, related_only=False)
    assert "the night read your week" in first["context"] and len(cache) == 0  # not stored
    letter[0] = False
    second = prime(c, related_only=False)
    assert "the night read" not in second["context"] and len(cache) == 1


def test_a_session_touch_changes_the_key(zebra, cache, computes):
    c = core(zebra, cache)
    prime(c)
    c.touched.add("zebra")
    prime(c)
    assert len(computes) == 2


# -- the prefetch -----------------------------------------------------------------------------


def hook_answer(text):
    return {
        "ok": True,
        "out": json.dumps(
            {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
        ),
    }


def hook_req(prompt=PROMPT, client="claude-code"):
    return {
        "op": "prime",
        "client": client,
        "raw": json.dumps(
            {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": prompt}
        ),
    }


def test_the_plan_is_the_call_the_hook_tells_the_ai_to_make():
    from keepfold import prime_hook as ph

    assert prefetch.plan(hook_req(), hook_answer(f"{ph.HEAD}\n\nctx\n\n{ph.NEXT}")) == (
        "claude-code",
        PROMPT,
        True,
    )
    assert prefetch.plan(hook_req(), hook_answer(f"{ph.HEAD}\n\nctx\n\n{ph.NEXT_FIVE}")) == (
        "claude-code",
        PROMPT,
        True,
    )
    assert prefetch.plan(hook_req(client="codex"), hook_answer(ph.NUDGE)) == (
        "codex-mcp-client",
        PROMPT,
        False,
    )
    assert prefetch.plan(hook_req(), hook_answer("later prompt lines")) is None  # nothing asked
    assert prefetch.plan(hook_req("//off now"), hook_answer(ph.NEXT)) is None
    assert prefetch.plan(hook_req(), {"ok": True, "out": ""}) is None
    assert prefetch.plan(hook_req(), {"ok": False, "why": "hook"}) is None


def test_the_prefetch_fills_what_the_tool_call_then_hits(zebra, monkeypatch, computes):
    from keepfold import mcp_server  # noqa: F401  (schedule waits for a loaded SDK)

    mine = prefetch.Cache()
    monkeypatch.setattr(prefetch, "CACHE", mine)
    monkeypatch.setattr(prefetch, "SETTLE_S", 0)
    plain = json.dumps(prime(core(zebra)), sort_keys=True)
    del computes[:]
    assert prefetch._BUSY.acquire(blocking=False)
    prefetch._run(zebra, "claude-code", PROMPT, True)  # releases _BUSY
    assert len(mine) == 1 and len(computes) >= 1
    n = len(computes)
    got = json.dumps(prime(core(zebra, mine)), sort_keys=True)  # the AI's call
    assert got == plain and len(computes) == n  # a hit
    assert prefetch._CORES
    prefetch.clear(zebra)
    assert not prefetch._CORES and len(mine) == 0


def test_a_prefetch_does_not_take_a_handoff_note(zebra, monkeypatch):
    mine = prefetch.Cache()
    monkeypatch.setattr(prefetch, "CACHE", mine)
    monkeypatch.setattr(prefetch, "SETTLE_S", 0)
    other = core(zebra, None, client="chatgpt")
    other._call(
        "keepfold_add", other.keepfold_add, {"kind": "handoff", "title": "Remember the quokka"}
    )
    assert prefetch._BUSY.acquire(blocking=False)
    prefetch._run(zebra, "claude-code", PROMPT, True)
    assert len(mine) == 0
    assert "quokka" in prime(core(zebra, mine))["context"]  # still there for the AI's call


class FakeConn:
    def __init__(self, events):
        self.events = events

    async def send(self, obj):
        self.events.append("sent")


def test_the_prefetch_starts_after_the_answer_is_sent(tmp_path, monkeypatch):
    events: list[str] = []
    answer = hook_answer("x")
    monkeypatch.setattr(prefetch, "schedule", lambda *a: events.append("prefetch"))

    handler = brain_host.prime_op(
        lambda: tmp_path,
        deque(),
        run=lambda: lambda r, q: (answer, {"c": "warm", "ms": 1}),
        keeper=lambda: lambda r, row: events.append("row"),
    )
    anyio.run(handler, FakeConn(events), {"op": "prime"})
    assert events[:2] == ["sent", "prefetch"]


def test_a_prefetch_that_fails_breaks_nothing(tmp_path, monkeypatch):
    events: list[str] = []

    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(prefetch, "plan", boom)
    monkeypatch.setattr(prefetch, "_warn", lambda e: events.append(type(e).__name__))
    from keepfold import mcp_server  # noqa: F401

    handler = brain_host.prime_op(
        lambda: tmp_path,
        deque(),
        run=lambda: lambda r, q: (hook_answer("x"), {"c": "warm", "ms": 1}),
        keeper=lambda: lambda r, row: events.append("row"),
    )
    anyio.run(handler, FakeConn(events), {"op": "prime"})
    assert events == ["sent", "RuntimeError", "row"]  # the answer and its row, as without it


def test_a_core_that_cannot_be_built_frees_the_lane(zebra, monkeypatch):
    monkeypatch.setattr(prefetch, "SETTLE_S", 0)
    monkeypatch.setattr(prefetch, "_core", lambda *a: (_ for _ in ()).throw(OSError("no")))
    seen = []
    monkeypatch.setattr(prefetch, "_warn", lambda e: seen.append(type(e).__name__))
    assert prefetch._BUSY.acquire(blocking=False)
    prefetch._run(zebra, "claude-code", PROMPT, True)
    assert seen == ["OSError"] and prefetch._BUSY.acquire(blocking=False)
    prefetch._BUSY.release()


def test_one_prefetch_runs_at_a_time(zebra, monkeypatch):
    from keepfold import mcp_server  # noqa: F401
    from keepfold import prime_hook as ph

    started = []
    monkeypatch.setattr(prefetch, "_run", lambda *a: started.append(a))
    got = hook_answer(ph.NEXT)
    assert prefetch._BUSY.acquire(blocking=False)
    try:
        prefetch.schedule(zebra, hook_req(), got)
        assert started == []  # a prefetch is running: this one is dropped
    finally:
        prefetch._BUSY.release()
    prefetch.schedule(zebra, hook_req(), got)
    for _ in range(100):  # the thread starts after SETTLE_S
        if started:
            break
        threading.Event().wait(0.05)
    assert len(started) == 1 and started[0][1:] == ("claude-code", PROMPT, True)
    prefetch._BUSY.release()  # the patched _run does not


def test_a_cache_that_fails_is_a_miss(zebra, computes):
    class Broken(prefetch.Cache):
        def get(self, *a):
            raise OSError("no")

        def put(self, *a):
            raise OSError("no")

    plain = json.dumps(prime(core(zebra)), sort_keys=True)
    got = json.dumps(prime(core(zebra, Broken())), sort_keys=True)
    assert got == plain


def test_an_entry_serving_a_page_this_view_lacks_is_a_miss(zebra, cache, computes):
    c = core(zebra, cache)
    first = json.dumps(prime(c), sort_keys=True)
    ((k, (m, t, (parts, xr, hits, seen))),) = cache._d.items()
    xr["served"]["related"] = [*xr["served"]["related"], "notes/no-such-page"]
    cache._d[k] = (m, t, (parts, xr, hits, seen))
    n = len(computes)
    assert json.dumps(prime(c), sort_keys=True) == first and len(computes) == n + 1


def test_a_marker_that_fails_is_a_miss(zebra, cache, monkeypatch):
    plain = json.dumps(prime(core(zebra)), sort_keys=True)
    monkeypatch.setattr(prefetch, "marker", lambda c: (_ for _ in ()).throw(OSError("no")))
    assert json.dumps(prime(core(zebra, cache)), sort_keys=True) == plain and len(cache) == 0


def test_no_cache_outside_a_brain(zebra):
    assert Keepfold(Vault(zebra)).cache is None
    from keepfold import mcp_server

    brain = mcp_server.build_server(Vault(zebra), "owner", None, call_lock=threading.Lock())
    assert brain.keepfold.cache is prefetch.CACHE
    assert mcp_server.build_server(Vault(zebra), "owner").keepfold.cache is None
