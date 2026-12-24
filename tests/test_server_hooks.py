"""C2 (TEAM-SERVER-DESIGN part 2): build_server's `hooks`, the seam a team server's
TeamHooks plugs into. A fake hooks object refuses, diverts, merges and adds an argument; the
server's threads run in its builder's context; tool bodies run in a worker thread, one call at a
time per core. hooks=None is the personal server unchanged (test_mcp_split holds that)."""

import threading
import time
from importlib.metadata import EntryPoint, EntryPoints

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from keepfold import chats, seams, taint
from keepfold.mcp_server import Keepfold, build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _all_tools(home):
    """A team server's hooks add parameters to keepfold_find: the full set, not the student one."""
    taint.write_config({"mcp": {"tools": "all"}})


REFUSED = {"error": "role_refused", "message": "Not on the team server.", "next": "Do not retry."}


class Fake:
    """Refuses keepfold_reflect, diverts keepfold_find(space=…), merges a team block into every
    keepfold_find, and records each call's thread, caller and overlap."""

    home_reads = False

    def __init__(self):
        self.calls, self.active, self.most = [], 0, 0

    def before(self, name, kwargs):
        self.active += 1
        self.most = max(self.most, self.active)
        self.calls.append(
            (
                name,
                threading.current_thread(),
                seams.caller(),
                {k: v for k, v in kwargs.items() if k != "ctx"},
            )
        )
        time.sleep(0.05)  # two calls at once would overlap here without the core's lock
        self.active -= 1
        if name == "keepfold_reflect":
            return dict(REFUSED)
        if name == "keepfold_find" and kwargs.get("space"):
            return {"proposed": kwargs["space"], "next": "Wait for the steward."}
        return None

    def after(self, name, kwargs, out):
        return {**out, "team": ["@eng/howto"]} if name == "keepfold_find" else out

    def params(self, name):
        return (
            {"space": (str | None, None, "A shared space to search instead.")}
            if name == "keepfold_find"
            else {}
        )

    def instructions(self, client):
        return f"Team server for {client or 'an app'}."


def serve(root, hooks, body, caller="alice"):
    """`body(client)` against build_server(..., hooks=hooks), all of it acting as `caller`."""

    async def main():
        async with Client(
            build_server(Vault(root), hooks=hooks),
            client_info=Implementation(name="team-app", version="1"),
        ) as client:
            await body(client)

    with seams.acting_as(caller):
        anyio.run(main)


def out(r):
    assert not r.is_error, r.content
    return r.structured_content


def test_refuse_divert_merge_and_an_added_parameter(root):
    hooks = Fake()

    async def body(c):
        tools = {t.name: t for t in (await c.list_tools()).tools}
        space = tools["keepfold_find"].input_schema["properties"]["space"]
        assert space == {"type": "string", "description": "A shared space to search instead."}
        assert "space" not in tools["keepfold_read"].input_schema["properties"]
        assert c.instructions.endswith("\n\nTeam server for team-app.")
        assert out(await c.call_tool("keepfold_reflect", {})) == REFUSED
        assert out(await c.call_tool("keepfold_find", {"query": "pointers", "space": "eng"})) == {
            "proposed": "eng",
            "next": "Wait for the steward.",
        }
        got = out(await c.call_tool("keepfold_find", {"query": "pointers"}))
        assert got["team"] == ["@eng/howto"] and "error" not in got and got["next"]

    serve(root, hooks, body)
    assert [(n, a.get("space")) for n, _, _, a in hooks.calls] == [
        ("keepfold_reflect", None),
        ("keepfold_find", "eng"),
        ("keepfold_find", None),
    ]


def test_tool_bodies_run_in_a_worker_as_the_caller_one_at_a_time(root):
    hooks = Fake()

    async def body(c):
        async with anyio.create_task_group() as tg:
            for q in ("pointers", "arrays", "graphs"):
                tg.start_soon(c.call_tool, "keepfold_find", {"query": q})

    serve(root, hooks, body)
    assert len(hooks.calls) == 3 and hooks.most == 1
    assert all(t is not threading.main_thread() and who == "alice" for _, t, who, _ in hooks.calls)


def test_the_index_build_thread_runs_in_the_builder_s_context(root, monkeypatch):
    seen = []
    build = Keepfold._build_index

    def spy(self):
        seen.append((threading.current_thread().name, seams.caller()))
        build(self)

    monkeypatch.setattr(Keepfold, "_build_index", spy)
    with seams.acting_as("alice"):
        team = build_server(Vault(root), hooks=Fake()).keepfold
        plain = build_server(Vault(root)).keepfold
    for core in (team, plain):  # started later, outside acting_as, as the first message does
        core.start_index()
        assert core._ready.wait(60)
    assert seen == [("keepfold-index", "alice"), ("keepfold-index", None)]
    assert plain._lock is None and plain._ctx is None and plain.home_reads


def test_no_home_reads(root, monkeypatch):
    monkeypatch.setattr(chats, "unlearned_count", lambda learned: 7)
    hooks = Fake()

    async def body(c):
        got = out(await c.call_tool("keepfold_chats", {}))
        assert got["error"] == "role_refused" and "keepfold_chats" in got["message"]
        assert out(await c.call_tool("keepfold_start", {"mode": "home"}))["unlearned"] == 0

    serve(root, hooks, body)
    core = build_server(Vault(root), hooks=hooks).keepfold
    core.sessions.client = "claude-ai"
    assert core._chat_log("hello") is None


class Allow:
    api = seams.API

    def allows(self, root, mode, caller):
        return caller == "alice"


def test_a_kept_result_is_not_replayed_once_the_vault_is_marked(root, monkeypatch):
    eps = EntryPoints([EntryPoint("filter", "test_server_hooks:Allow", seams.GROUP)])
    monkeypatch.setattr(
        seams,
        "entry_points",
        lambda group, name=None: eps.select(group=group, **({"name": name} if name else {})),
    )
    seams.filter.cache_clear()
    try:
        c = Keepfold(Vault(root))
        one = {
            "concept": "arrays basics",
            "question": "Q",
            "learner_answer": "a",
            "verdict": "correct",
            "key": "g1",
        }
        first = c._call("keepfold_grade", c.keepfold_grade, dict(one))
        assert "error" not in first, first
        seams.mark(root, {"team": "t-test", "kind": "space"})
        assert c._call("keepfold_grade", c.keepfold_grade, dict(one))["error"] == "not_allowed"
        with seams.acting_as("alice"):
            assert "error" not in c._call("keepfold_grade", c.keepfold_grade, dict(one))
    finally:
        seams.release(root)
        seams.filter.cache_clear()
