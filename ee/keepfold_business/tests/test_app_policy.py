"""R23: an admin turns a tool off for an AI app; that app's call is refused and audited, its
tools/list leaves the tool out, and the app is the one the server recorded (the OAuth client_id of
the token's sign-in), never the `clientInfo` name the app sends."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from uuid import uuid4

import pytest
from gate_kit import Mcp, build_world, sign_in_both
from keepfold_business import audit, hooks, policy
from keepfold_business.store import Store
from webkit import call

A = "/api/team/admin/policy"
X, Y = "https://app-x.example/client.json", "kfc-yyyyyyyyyyyyyyyy"
TOOL, OTHER = "keepfold_find", "keepfold_recall"


class Named(Mcp):
    """gate_kit's client, but it says which app it is in `clientInfo` (it can say anything)."""

    def __init__(self, *a, name: str = "claude-ai", **kw):
        super().__init__(*a, **kw)
        self.name = name

    def init(self):
        out = self.post(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": self.name, "version": "1"},
            },
        )
        self.post("notifications/initialized", notify=True)
        return out


def sign_in_as(st: Store, token_id: str, user_id: str, client_id: str) -> None:
    """What oauth.py leaves in team.db for an app's sign-in: the grant's refresh row, which names
    the token and the client. (The test writes the row; the product code never takes it from
    the client.)"""
    with st.tx() as con:
        con.execute(
            "INSERT INTO oauth_codes (hash, kind, client_id, user_id, token_id, data, "
            "expires_at) VALUES (?, 'refresh', ?, ?, ?, '{}', '2999-01-01T00:00:00Z')",
            (uuid4().hex, client_id, user_id, token_id),
        )


@pytest.fixture
def w(team_root, team_cfg, https_app):
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    sign_in_as(w.store, w.token_ids["a"], w.ids["a"], X)  # a's app is X, b's is Y
    sign_in_as(w.store, w.token_ids["b"], w.ids["b"], Y)
    return w  # the admin's token was made by hand: it has no app


def setp(w, app, tools, who="admin"):
    return call(w, who, "POST", A, {"app": app, "tools": tools})


def run(w, who, tool=TOOL, name="claude-ai"):
    m = Named(w.client, w.tokens[who], instance=f"p-{who}-{hash(name) % 10**6}", name=name)
    out = m.call(tool, query="merger plan")
    msg = _rpc(out)
    assert out.status == 200 and "result" in msg, out.body[:400]
    return json.loads(msg["result"]["content"][0]["text"]), m


def _rpc(out) -> dict:
    for line in out.body.split("\n", 1)[1].splitlines():
        line = line.removeprefix("data:").strip()
        if line.startswith("{"):
            return json.loads(line)
    return {}


def names(m) -> set[str]:
    return {t["name"] for t in _rpc(m.post("tools/list"))["result"]["tools"]}


# ---- refused and audited -------------------------------------------------------------------------


def test_a_disabled_tool_is_refused_for_that_app_and_audited(w):
    assert "error" not in run(w, "a")[0]  # on until the admin turns it off
    assert setp(w, X, [TOOL]).status_code == 200
    got, _ = run(w, "a")  # the open server follows the change at once
    assert got["error"] == "app_policy" and "turned this tool off" in got["message"]
    assert set(got) == {"error", "message", "next"}  # the DENIED shape
    assert "error" not in run(w, "a", OTHER)[0]  # only that tool
    assert "error" not in run(w, "b")[0]  # another app is unaffected
    audit.flush(w.root)
    rows = [
        r
        for r in audit.rows(w.root, {"action": "mcp.read"}, 0, 500)
        if r["meta"].get("error") == "app_policy"
    ]
    assert len(rows) == 1
    assert rows[0]["actor"] == w.ids["a"] and rows[0]["result"] == "error"
    assert rows[0]["meta"] == {"tool": TOOL, "error": "app_policy", "app": policy.app_tag(X)}
    assert "merger" not in json.dumps(rows)  # no query text in the trail


def test_a_write_tool_refusal_is_a_write_record(w):
    setp(w, X, ["keepfold_add"])
    m = Named(w.client, w.tokens["a"], instance="p-add")
    out = _rpc(m.call("keepfold_add", kind="note", title="Plan"))["result"]
    assert json.loads(out["content"][0]["text"])["error"] == "app_policy"
    audit.flush(w.root)
    assert any(
        r["meta"].get("error") == "app_policy"
        for r in audit.rows(w.root, {"action": "mcp.write"}, 0, 50)
    )


# ---- tools/list ----------------------------------------------------------------------------------


def test_tools_list_hides_the_tool_for_that_app_only(w):
    ma, mb = (Named(w.client, w.tokens[u], instance=f"l-{u}") for u in "ab")
    ma.init(), mb.init()
    assert TOOL in names(ma) and TOOL in names(mb)
    setp(w, X, [TOOL])
    assert TOOL not in names(ma) and OTHER in names(ma)
    assert TOOL in names(mb)


# ---- the default rule ----------------------------------------------------------------------------


def test_an_app_with_no_row_follows_default_and_a_row_overrides_it(w):
    assert setp(w, "default", [TOOL]).status_code == 200
    assert run(w, "a")[0]["error"] == "app_policy"  # X has no row: default
    assert run(w, "b")[0]["error"] == "app_policy"
    assert setp(w, Y, []).status_code == 200  # an empty row exempts Y
    assert "error" not in run(w, "b")[0]
    assert run(w, "a")[0]["error"] == "app_policy"
    assert setp(w, Y, None).status_code == 200  # no row again: default
    assert run(w, "b")[0]["error"] == "app_policy"
    assert w.store.app_policy_all() == {"default": [TOOL]}


def test_a_token_made_by_hand_has_no_app_and_follows_default(w):
    setp(w, X, [])  # X is exempt, but the admin's hand-made token is no app
    setp(w, "default", [TOOL])
    got, _ = run(w, "admin")
    assert got["error"] == "app_policy"
    assert (
        policy.app_of(
            w.store, policy.Principal(w.ids["admin"], "mcp", w.token_ids["admin"], "gate-admin")
        )
        is None
    )


# ---- who is the app ------------------------------------------------------------------------------


def test_a_spoofed_client_info_name_does_not_change_the_apps_rule(w):
    w.store.app_policy_set(X, [TOOL], by="kit")
    # a is app X whatever it says; b is app Y whatever it says (even X's address or name)
    for name in ("claude-ai", Y, X, "Beta"):
        assert run(w, "a", name=name)[0]["error"] == "app_policy", name
    for name in ("claude-ai", X, "Alpha", "default"):
        assert "error" not in run(w, "b", name=name)[0], name


def test_a_members_token_label_is_no_app(w):
    st = w.store  # a member can make a token labelled as they like (web_member): it is no app
    from keepfold_business import tokens

    tid, raw = tokens.issue(st, w.ids["b"], "oauth-Claude", 5, by=w.ids["b"])
    st.app_policy_set("oauth-Claude", [TOOL], by="kit")
    assert policy.tools_off(st, policy.Principal(w.ids["b"], "mcp", tid, "oauth-Claude")) == (
        None,
        frozenset(),
    )
    m = Named(w.client, raw, instance="lbl")
    assert "error" not in json.loads(_rpc(m.call(TOOL, query="q"))["result"]["content"][0]["text"])


# ---- fail closed ---------------------------------------------------------------------------------


def hooks_for(w, who="a"):
    p = policy.Principal(w.ids[who], "mcp", w.token_ids[who], f"gate-{who}")
    return hooks.TeamHooks(w.root, w.store, p, policy.view_for(w.root, p), None)


def test_an_unreadable_policy_refuses_the_call_and_hides_the_tools(w, monkeypatch):
    h = hooks_for(w)
    assert h.before(TOOL, {"query": "q"}) is None
    monkeypatch.setattr(
        Store,
        "app_policy_all",
        lambda self: (_ for _ in ()).throw(sqlite3.OperationalError("locked")),
    )
    got = h.before(TOOL, {"query": "q"})
    assert got is not None and got["error"] == "denied"
    audit.flush(w.root)
    assert any(r["meta"].get("error") == "policy" for r in audit.rows(w.root, {}, 0, 500))

    class Ctx:
        method = "tools/list"

    async def nxt(ctx):
        return {"tools": [{"name": TOOL}, {"name": OTHER}]}

    assert asyncio.run(h.tools_list(Ctx(), nxt)) == {"tools": []}


def test_a_row_that_is_not_json_refuses(w):
    with w.store.tx() as con:
        con.execute("INSERT INTO app_policy VALUES (?, 'not json', 'x', 'x')", (X,))
    got = hooks_for(w).before(TOOL, {"query": "q"})
    assert got is not None and got["error"] == "denied"


# ---- the admin API -------------------------------------------------------------------------------


def test_set_needs_the_admin_role_and_is_audited(w):
    assert call(w, None, "POST", A, {"app": X, "tools": [TOOL]}).status_code == 401
    assert call(w, "b", "POST", A, {"app": X, "tools": [TOOL]}).status_code == 403
    assert call(w, "b", "GET", A).status_code == 403
    assert w.store.app_policy_all() == {}
    # no CSRF token: refused
    assert (
        w.client.request(
            "POST",
            A,
            headers={"Origin": "https://team.test", "Content-Type": "application/json"},
            cookies={"kf_session": w.web["admin"]["cookie"]},
            content=json.dumps({"app": X, "tools": [TOOL]}),
        ).status_code
        == 403
    )
    assert w.store.app_policy_all() == {}
    r = setp(w, X, [TOOL, TOOL, OTHER])
    assert r.status_code == 200 and r.json() == {"ok": True}
    got = call(w, "admin", "GET", A).json()
    assert got == {"default": None, "apps": {X: sorted([TOOL, OTHER])}}
    audit.flush(w.root)
    rows = audit.rows(w.root, {"action": "policy.set"}, 0, 50)
    assert len(rows) == 1 and rows[0]["actor"] == w.ids["admin"] and rows[0]["via"] == "web"
    assert rows[0]["meta"] == {"app": policy.app_tag(X), "count": 2, "tools": f"{TOOL},{OTHER}"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"tools": []},
        {"app": "", "tools": []},
        {"app": "a b", "tools": []},
        {"app": 5, "tools": []},
        {"app": "x" * 513, "tools": []},
        {"app": X, "tools": TOOL},
        {"app": X, "tools": [5]},
        {"app": X, "tools": ["Bad Name"]},
        {"app": X, "tools": ["x"] * 65},
        {"app": X, "tools": [TOOL, "../x"]},
    ],
)
def test_a_bad_policy_is_a_400_and_changes_nothing(w, body):
    r = call(w, "admin", "POST", A, body)
    assert r.status_code == 400 and w.store.app_policy_all() == {}


def test_an_unknown_tool_name_is_a_400_with_a_did_you_mean_and_writes_nothing(w):
    typo = "keepfold_fnd-zq9echo"
    r = setp(w, X, [TOOL, typo, "keepfold_rcall"])
    assert r.status_code == 400 and r.json()["error"] == "unknown_tool"
    assert {"keepfold_recall"} <= set(r.json()["did_you_mean"]) <= policy.known_tools()
    assert "zq9echo" not in r.text  # the input is not echoed
    assert "keepfold_find" in setp(w, X, ["keepfold_fnd"]).json()["did_you_mean"]
    assert setp(w, X, ["zzzzzz"]).json()["did_you_mean"] == []
    assert w.store.app_policy_all() == {}
    assert setp(w, X, [TOOL]).status_code == 200  # a known name still works
    assert w.store.app_policy_all() == {X: [TOOL]}


def test_the_known_tools_are_the_ones_the_team_server_lists(w):
    m = Named(w.client, w.tokens["a"], instance="k")
    m.init()
    assert names(m) <= policy.known_tools() and len(names(m)) >= 10
    assert "keepfold_write" in policy.known_tools()  # listed under the "five" profile
    assert not {"keepfold_clip", "keepfold_browse_search"} & policy.known_tools()


def test_the_policy_survives_a_new_process_view_and_bumps_policy_gen(w):
    g = w.store.gen()
    setp(w, X, [TOOL])
    assert w.store.gen() > g
    assert Store(w.root).app_policy_all() == {X: [TOOL]}
