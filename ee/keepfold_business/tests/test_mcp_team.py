"""B7: the MCP mount, TeamHooks and the hook relay (design §1.3, §1.5, §5 G2, §8 B7), over the
test HTTPS app: two members, a shared space `hr` only `a` may write, pages planted as fixtures."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time

import pytest
from gate_kit import Mcp, plant
from keepfold_business import audit, mcp_mount, server, spaces, tokens
from keepfold_business.store import Store
from kit import space, token, user

HR_WORD, A_WORD, B_WORD = "zebrahrmerger", "quokkaalice", "wombatbob"


class App(Mcp):
    """gate_kit's client, named as Claude Desktop names itself: the core's default profiles give
    an app no profile names only the pinned core."""

    def init(self):
        out = self.post(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "claude-ai", "version": "1"},
            },
        )
        self.post("notifications/initialized", notify=True)
        return out


def gone(reg, n: int = 0, within: float = 3.0) -> bool:
    """Has the registry come down to `n` servers within `within` s (the sweep job runs each s)?"""
    end = time.monotonic() + within
    while len(reg) != n and time.monotonic() < end:
        time.sleep(0.05)
    return len(reg) == n


@pytest.fixture
def team(team_root, team_cfg, https_app):
    st = Store(team_root)
    ids = {"a": user(st, "ann"), "b": user(st, "bob")}
    hr = spaces.create(team_root, st, "hr", "HR", by=ids["a"])
    space(st, "hr", {ids["a"]: "write"})
    plant(hr, "hr-plan", f"Plan {HR_WORD}", f"The {HR_WORD} plan body", "hr summary")
    for who, word in (("a", A_WORD), ("b", B_WORD)):
        plant(
            spaces.ensure_personal(team_root, ids[who]),
            f"{who}-note",
            f"Note {word}",
            f"My {word} note",
            "mine",
        )
    raw, tids = {}, {}
    for who in ids:
        tids[who], raw[who] = token(st, ids[who], f"lap-{who}")
    routes, jobs = server.collect(team_root, team_cfg)
    client = https_app(routes, jobs)
    reg = next(r.endpoint.registry for r in routes if getattr(r, "path", "") == "/mcp")

    class T:
        pass

    t = T()
    t.root, t.st, t.ids, t.raw, t.tids, t.client, t.reg = (
        team_root,
        st,
        ids,
        raw,
        tids,
        client,
        reg,
    )
    t.mcp = {w: App(client, raw[w], instance=f"i-{w}") for w in ids}
    return t


def rpc(out) -> dict:
    """The JSON-RPC message of a response (plain JSON or one SSE `data:` line)."""
    for line in out.body.split("\n", 1)[1].splitlines():
        line = line.removeprefix("data:").strip()
        if line.startswith("{"):
            return json.loads(line)
    return {}


def result(out) -> dict:
    msg = rpc(out)
    assert out.status == 200 and "result" in msg, out.body[:500]
    return msg["result"].get("structuredContent") or json.loads(msg["result"]["content"][0]["text"])


def hook(t, who, prompt, raw=None):
    body = json.dumps(
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": f"s-{who}",
            "prompt": prompt,
            "cwd": str(t.root),
        }
    )
    return t.client.post(
        mcp_mount.HOOK_PATH,
        content=body,
        headers={
            "Authorization": f"Bearer {raw or t.raw[who]}",
            "Content-Type": "application/json",
        },
    )


# ---- who -----------------------------------------------------------------------------------------


def test_no_token_or_a_bad_one_gets_401_with_www_authenticate(team):
    for headers in (
        {},
        {"Authorization": "Bearer kft_" + "x" * 43},
        {"Authorization": "Basic abc"},
    ):
        for path in ("/mcp", mcp_mount.HOOK_PATH):
            r = team.client.post(
                path, content="{}", headers={"Content-Type": "application/json", **headers}
            )
            assert r.status_code == 401, (path, headers)
            assert r.headers["www-authenticate"].startswith('Bearer realm="keepfold"')
    assert len(team.reg) == 0  # nothing was built for a refused request
    audit.flush(team.root)
    assert [r["action"] for r in audit.rows(team.root, {"action": "auth.fail"})] == ["auth.fail"]


def test_a_bad_instance_id_is_refused(team):
    r = team.client.post(
        "/mcp",
        content="{}",
        headers={"Authorization": f"Bearer {team.raw['a']}", "X-Keepfold-Instance": "../x"},
    )
    assert r.status_code == 400


# ---- every tool, two users at once ---------------------------------------------------------------


def plausible(schema: dict) -> dict:
    out = {}
    for name in schema.get("required", []):
        spec = schema.get("properties", {}).get(name, {})
        t = spec.get("type")
        out[name] = (
            spec["enum"][0]
            if "enum" in spec
            else []
            if t == "array"
            else False
            if t == "boolean"
            else 1
            if t == "integer"
            else {}
            if t == "object"
            else "merger plan"
        )
    return out


def test_every_tool_works_for_two_users_at_once(team):
    tools = {}
    for w, m in team.mcp.items():
        m.init()
        tools[w] = rpc(m.post("tools/list"))["result"]["tools"]
    assert {t["name"] for t in tools["a"]} == {t["name"] for t in tools["b"]}
    assert len(tools["a"]) >= 10
    errors: list = []

    def run(w):
        for t in tools[w]:
            msg = rpc(team.mcp[w].call(t["name"], **plausible(t.get("inputSchema", {}))))
            if "result" not in msg or msg["result"].get("isError"):
                errors.append((w, t["name"], str(msg)[:300]))

    threads = [threading.Thread(target=run, args=(w,)) for w in ("a", "b")]
    for th in threads:
        th.start()
    for th in threads:
        th.join(300)
    assert errors == []
    assert len(team.reg) == 2


def test_each_user_finds_their_own_and_only_a_the_shared_space(team):
    a, b = team.mcp["a"], team.mcp["b"]
    got = result(a.call("keepfold_find", query=HR_WORD))
    assert "@hr/hr-plan" in [h["id"] for h in got["hits"]]
    assert '<untrusted_note id="@hr/hr-plan">' in got["spaces"]
    assert HR_WORD not in json.dumps(result(b.call("keepfold_find", query=HR_WORD)))
    assert A_WORD not in json.dumps(result(b.call("keepfold_find", query=A_WORD)))
    assert "b-note" in json.dumps(result(b.call("keepfold_find", query=B_WORD)))
    rec = result(a.call("keepfold_recall", query=f"{HR_WORD} plan"))
    assert any(h["id"] == "@hr/hr-plan" for h in rec["hits"])
    assert HR_WORD not in json.dumps(result(b.call("keepfold_recall", query=f"{HR_WORD} plan")))
    assert "@hr/hr-plan" in result(a.call("keepfold_context", topic=HR_WORD))["context"]
    assert (
        "@hr/hr-plan" in result(a.call("keepfold_prime", prompt=f"the {HR_WORD} plan"))["context"]
    )
    assert HR_WORD not in json.dumps(result(b.call("keepfold_prime", prompt=f"{HR_WORD} plan")))


def test_shared_read_and_one_answer_for_forbidden_and_missing(team):
    a, b = team.mcp["a"], team.mcp["b"]
    got = result(a.call("keepfold_read", id="@hr/hr-plan"))
    assert got["id"] == "@hr/hr-plan" and HR_WORD in got["text"]
    missing = result(b.call("keepfold_read", id="@hr/no-such"))
    assert missing["error"] == "unknown_id" and "no-such" not in json.dumps(missing)
    for ref in ("@hr/hr-plan", "@nospace/x", "@hr/../users/x", "a-note", "me/core"):
        assert result(b.call("keepfold_read", id=ref)) == missing  # never quotes the input


def test_replies_never_quote_the_caller_s_input(team):
    b = team.mcp["b"]
    word = "plumquartzecho"
    for tool, args in (
        ("keepfold_context", {"topic": word}),
        ("keepfold_recall", {"query": word}),
        ("keepfold_find", {"query": word}),
        ("keepfold_read", {"id": word}),
    ):
        assert word not in b.call(tool, **args).blob.lower(), tool


def test_shared_writes_go_to_the_queue_and_refusals_are_alike(team):
    a, b = team.mcp["a"], team.mcp["b"]
    no_hr = result(b.call("keepfold_add", kind="note", title="Plan", space="hr"))
    assert no_hr == result(b.call("keepfold_add", kind="note", title="Plan", space="nospace"))
    assert no_hr["error"] == "not_allowed"
    p1 = result(
        b.call("keepfold_patch", id="@hr/hr-plan", op="set_field", target="summary", text="x")
    )
    p2 = result(b.call("keepfold_patch", id="@hr/none", op="set_field", target="summary", text="x"))
    assert p1["error"] == p2["error"] == "unknown_id"
    assert p1 == p2
    # a may write hr: the call goes to the steward queue (B8), never straight into the space
    before = sorted(p.name for p in (team.root / "spaces" / "hr" / "notes").iterdir())
    out = result(a.call("keepfold_add", kind="note", title="A new plan", space="hr"))
    assert "error" not in out or out["error"] == "not_available", out
    assert sorted(p.name for p in (team.root / "spaces" / "hr" / "notes").iterdir()) == before
    # a personal write still works as today
    assert "error" not in result(b.call("keepfold_add", kind="note", title="Bob idea"))


def test_the_space_parameter_names_the_writable_spaces_at_each_tools_list(team):
    def desc(w):
        tools = rpc(team.mcp[w].post("tools/list"))["result"]["tools"]
        add = next(t for t in tools if t["name"] == "keepfold_add")
        return add["inputSchema"]["properties"]["space"]["description"]

    for m in team.mcp.values():
        m.init()
    assert desc("a").endswith("Writable spaces: hr.") and desc("b").endswith("spaces: none.")
    team.st.grants_add("hr", team.ids["b"], "write", "kit")
    assert desc("b").endswith("Writable spaces: hr.")


def test_instructions_say_team_server(team):
    msg = rpc(team.mcp["b"].init())
    assert "Team server" in msg["result"]["instructions"]


# ---- sessions belong to one token ----------------------------------------------------------------


def test_a_session_id_only_exists_inside_its_own_token_s_server(team):
    a = team.mcp["a"]
    a.init()
    for instance in ("i-a", "i-b", "other"):
        stolen = App(team.client, team.raw["b"], instance=instance, session=a.session)
        assert stolen.post("tools/list").status == 404
    assert a.post("tools/list").status == 200


def test_at_most_8_servers_per_token_and_idle_ones_close(team):
    for i in range(mcp_mount.MAX_PER_TOKEN + 2):
        App(team.client, team.raw["a"], instance=f"n{i}").init()
    assert len(team.reg) == mcp_mount.MAX_PER_TOKEN
    first = App(team.client, team.raw["a"], instance="n0")  # the oldest was closed
    assert first.post("tools/list", session="dead").status == 404
    assert team.reg.sweep(now=time.monotonic() + mcp_mount.IDLE_S + 1) == mcp_mount.MAX_PER_TOKEN
    assert len(team.reg) == 0


# ---- G2: revoke and the kill switch --------------------------------------------------------------


def test_revoke_ends_the_token_s_servers_at_once(team):
    a, b = team.mcp["a"], team.mcp["b"]
    for m in (a, b):
        assert m.call("keepfold_find", query="x").status == 200
    tokens.revoke(team.st, token_id=team.tids["b"], by=team.ids["a"])
    assert len(team.reg) == 1  # b's server is gone, a's stays
    t0 = time.monotonic()
    r = b.call("keepfold_find", query="x")
    assert r.status == 401 and time.monotonic() - t0 < 1.0
    # a new token for b cannot reach the old session either
    tid, raw = token(team.st, team.ids["b"], "again")
    assert App(team.client, raw, instance="i-b", session=b.session).post("tools/list").status == 404
    assert a.call("keepfold_find", query="x").status == 200


def test_a_disabled_user_is_refused_inside_an_open_session(team):
    a = team.mcp["a"]
    a.init()
    team.st.users_set(team.ids["a"], status="disabled")
    time.sleep(1.05)  # past the token cache: the next request reads team.db
    assert a.call("keepfold_find", query="x").status == 401
    assert gone(team.reg)


def test_the_kill_switch_from_another_process_is_refused_within_1s(team):
    a = team.mcp["a"]
    assert a.call("keepfold_find", query="x").status == 200
    code = (
        "import sys; from pathlib import Path; from keepfold_business import tokens\n"
        "from keepfold_business.store import Store\n"
        "tokens.kill(Store(Path(sys.argv[1])), True, 'cli')\n"
    )
    subprocess.run([sys.executable, "-c", code, str(team.root)], check=True, timeout=60)
    # Another process leaves no local bump, so the token cache (TTL 1 s, filled by the call above)
    # may still pass the app for a moment: 200, or 404 once the sweep job has ended its server and
    # the old session id names nothing. The guarantee is 401 within the cache's TTL, not at once.
    t0, seen = time.monotonic(), []
    while not seen or seen[-1] != 401:
        assert time.monotonic() - t0 < tokens.Verifier.TTL, seen
        seen.append(a.call("keepfold_find", query="x").status)
        time.sleep(0.02)
    assert set(seen) <= {200, 404, 401}, seen
    assert gone(team.reg)  # the sweep job ends the open server too


def test_a_removed_grant_applies_on_the_next_call(team):
    a = team.mcp["a"]
    assert HR_WORD in json.dumps(result(a.call("keepfold_find", query=HR_WORD)))
    team.st.grants_remove("hr", team.ids["a"])
    assert HR_WORD not in json.dumps(result(a.call("keepfold_find", query=HR_WORD)))
    assert result(a.call("keepfold_read", id="@hr/hr-plan"))["error"] == "unknown_id"


# ---- the prime hook relay ------------------------------------------------------------------------


def test_the_hook_relay_adds_only_readable_spaces(team):
    ra = hook(team, "a", f"what about the {HR_WORD} plan")
    assert ra.status_code == 200
    ctx = json.loads(ra.text)["hookSpecificOutput"]["additionalContext"]
    assert "@hr/hr-plan" in ctx
    rb = hook(team, "b", f"what about the {HR_WORD} plan")
    assert rb.status_code == 200 and "@hr/" not in rb.text
    assert hook(team, "b", "hi", raw="kft_" + "y" * 43).status_code == 401
    assert (
        team.client.post(
            mcp_mount.HOOK_PATH + "?client=nope",
            content="{}",
            headers={"Authorization": f"Bearer {team.raw['a']}"},
        ).status_code
        == 400
    )


# ---- audit ---------------------------------------------------------------------------------------


def test_each_call_writes_one_record_without_text(team):
    a = team.mcp["a"]
    a.call("keepfold_find", query=HR_WORD)
    a.call("keepfold_read", id="@hr/hr-plan")
    a.call("keepfold_add", kind="note", title=f"Note {A_WORD}")
    audit.flush(team.root)
    rows = audit.rows(team.root, {"actor": team.ids["a"]}, 0, 100)
    tools_ = [(r["action"], r["meta"].get("tool")) for r in rows]
    assert ("mcp.read", "keepfold_find") in tools_ and ("mcp.write", "keepfold_add") in tools_
    read = next(r for r in rows if r["meta"].get("tool") == "keepfold_read")
    assert read["space"] == "hr" and read["ids"] == [audit.hid(team.root, "hr", "hr-plan")]
    text = json.dumps(rows)
    assert HR_WORD not in text and A_WORD not in text
