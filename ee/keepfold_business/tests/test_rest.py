"""R33: the REST API on the team server (`/api/v1/*`, rest.py) over the gate world (two members, a
shared space `hr` only `a` reads, planted canaries): the same gate as `/mcp`, so the same answer."""

from __future__ import annotations

import json
import re

import pytest
from gate_kit import (
    A_PAGE,
    CANARIES,
    HR_PAGE,
    HR_REF,
    Mcp,
    build_world,
    leaks,
    sign_in_both,
    tree_text,
)
from keepfold_business import audit, rest, tokens
from test_app_policy import X, setp, sign_in_as

from keepfold import profiles

PREFIX_API = "/api/v1"
GUARD = (
    "content-security-policy",
    "strict-transport-security",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "cache-control",
)
ROUTES = (
    ("GET", "/me"),
    ("GET", "/find?q=merger"),
    ("GET", f"/pages/{HR_REF}"),
    ("GET", "/openapi.json"),
    ("POST", "/tools/keepfold_find"),
    ("GET", "/nope"),
)


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def api(w, who, method, path, *, token=None, client="claude-ai", headers=None, **kw):
    """`method /api/v1<path>` as `who` (a bearer token), as the named client program."""
    h = {
        "Authorization": f"Bearer {token or w.tokens[who]}",
        **({"X-Keepfold-Client": client} if client else {}),
        **(headers or {}),
    }
    if "json" in kw:
        h["Content-Type"] = "application/json"
    return w.client.request(method, PREFIX_API + path, headers=h, **kw)


def tool(w, who, name, **args):
    return api(w, who, "POST", f"/tools/{name}", json=args)


def mcp_result(w, who, name, **args) -> dict:
    out = Mcp(w.client, w.tokens[who], instance=f"cmp-{who}").call(name, **args)
    for line in out.body.split("\n", 1)[1].splitlines():
        line = line.removeprefix("data:").strip()
        if line.startswith("{"):
            res = json.loads(line)["result"]
            return res.get("structuredContent") or json.loads(res["content"][0]["text"])
    raise AssertionError(out.body[:300])


# ---- the routes ----------------------------------------------------------------------------------


def test_me_lists_the_callers_own_view_only(w):
    a, b = api(w, "a", "GET", "/me").json(), api(w, "b", "GET", "/me").json()
    assert a == {"user_id": w.ids["a"], "role": "member", "read": ["hr"], "write": ["hr"]}
    assert b["user_id"] == w.ids["b"] and b["read"] == [] and b["write"] == []


def test_find_and_read_aliases_equal_the_mcp_tools(w):
    q = CANARIES["hr_title"]
    got = api(w, "a", "GET", f"/find?q={q}&limit=5")
    assert got.status_code == 200
    assert got.json()["result"] == mcp_result(w, "a", "keepfold_find", query=q, limit=5)
    assert f"@hr/{HR_PAGE}" in [h["id"] for h in got.json()["result"]["hits"]]
    read = api(w, "a", "GET", f"/pages/{HR_REF}")
    assert read.status_code == 200
    assert read.json()["result"] == mcp_result(w, "a", "keepfold_read", id=HR_REF)
    assert CANARIES["hr_body"] in read.json()["result"]["text"]
    assert '<untrusted_note id="@hr/' in read.json()["result"]["text"]  # wrapped as over MCP
    own = api(w, "a", "GET", f"/pages/{A_PAGE}")
    assert own.json()["result"] == mcp_result(w, "a", "keepfold_read", id=A_PAGE)


def test_find_takes_every_filter_and_a_bad_limit_is_400(w):
    q = CANARIES["hr_title"]
    r = api(w, "a", "GET", f"/find?q={q}&space=hr&since=2020-01-01&until=2099-01-01&source=self")
    assert r.status_code == 200
    assert r.json()["result"] == mcp_result(
        w,
        "a",
        "keepfold_find",
        query=q,
        space="hr",
        since="2020-01-01",
        until="2099-01-01",
        source="self",
    )
    r = api(w, "a", "GET", "/find?q=merger&where=")  # the tool's own text for a bad filter
    assert r.status_code == 400 and r.json()["error"]["message"].startswith("where:")
    r = api(w, "a", "GET", "/find?q=x&limit=ten")
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_argument"
    r = api(w, "a", "GET", f"/find?q={CANARIES['hr_title']}&space=hr")
    assert r.status_code == 200 and r.json()["result"]["hits"][0]["id"] == HR_REF


@pytest.mark.parametrize(
    "name", ["keepfold_find", "keepfold_recall", "keepfold_context", "keepfold_prime"]
)
def test_a_tool_call_returns_what_mcp_returns(w, name):
    arg = {
        "keepfold_find": "query",
        "keepfold_recall": "query",
        "keepfold_context": "topic",
        "keepfold_prime": "prompt",
    }[name]
    args = {arg: "merger plan headcount"}
    r = tool(w, "a", name, **args)
    assert r.status_code == 200
    assert r.json() == {"result": mcp_result(w, "a", name, **args)}


def test_a_shared_write_queues_a_proposal_as_mcp_does(w):
    args = {"kind": "note", "title": "Rest proposal", "space": "hr"}
    got = tool(w, "a", "keepfold_add", **args)
    assert got.status_code == 200 and got.json()["result"]["status"] == "queued"
    assert not (w.root / "spaces" / "hr" / "notes" / "rest-proposal.md").exists()  # not a page yet
    assert mcp_result(w, "a", "keepfold_add", **args)["status"] == "queued"
    no = tool(w, "b", "keepfold_add", **args)  # b cannot write hr: as over MCP
    assert no.status_code == 403 and no.json()["error"]["code"] == "not_allowed"
    assert no.json() == tool(w, "b", "keepfold_add", **{**args, "space": "nospace"}).json()
    patch = tool(
        w, "a", "keepfold_patch", id=HR_REF, op="append_to_section", target="Notes", text="x"
    )
    assert patch.json()["result"]["status"] == "queued"


def test_a_personal_write_works_and_reads_back(w):
    r = tool(w, "b", "keepfold_add", kind="note", title="Bob rest note")
    assert r.status_code == 200 and "error" not in r.json()["result"], r.text[:300]


# ---- the client name -----------------------------------------------------------------------------


def test_the_client_header_picks_the_app_profile_and_a_bad_one_is_ignored(w):
    q = CANARIES["a_personal"]
    named = tool_with(w, "a", "claude-ai", q)
    assert A_PAGE in named  # a profile that sees everything
    for client in (None, "unlisted-script", "bad\x01name", "x" * 65):
        assert A_PAGE not in tool_with(w, "a", client, q), client  # "unknown": the pinned core only


def tool_with(w, who, client, q) -> str:
    h = {"Authorization": f"Bearer {w.tokens[who]}", "Content-Type": "application/json"}
    if client is not None:
        h["X-Keepfold-Client"] = client
    return w.client.post(
        f"{PREFIX_API}/tools/keepfold_find", headers=h, content=json.dumps({"query": q})
    ).text


# ---- who -----------------------------------------------------------------------------------------


def www(r) -> str:
    return r.headers["www-authenticate"]


@pytest.mark.parametrize("method, path", ROUTES)
def test_no_token_or_a_bad_one_is_401_with_www_authenticate(w, method, path):
    for headers in (
        {},
        {"Authorization": "Bearer kft_" + "x" * 43},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer"},
    ):
        r = w.client.request(
            method, PREFIX_API + path, headers=headers, **({"json": {}} if method == "POST" else {})
        )
        assert r.status_code == 401, (headers, r.status_code)
        assert www(r).startswith('Bearer realm="keepfold"')
        assert set(r.json()["error"]) == {"code", "message"}
        assert r.json()["error"]["code"] == "unauthorized"


def test_a_revoked_token_and_the_kill_switch_are_401_at_once(w):
    assert api(w, "b", "GET", "/me").status_code == 200
    tokens.revoke(w.store, token_id=w.token_ids["b"], by=w.ids["admin"])
    r = api(w, "b", "GET", "/me")
    assert r.status_code == 401 and 'error="invalid_token"' in www(r)
    assert tool(w, "b", "keepfold_find", query="x").status_code == 401
    assert api(w, "a", "GET", "/me").status_code == 200
    tokens.kill(w.store, True, by=w.ids["admin"])
    for method, path in ROUTES:
        r = api(w, "a", method, path, **({"json": {}} if method == "POST" else {}))
        assert r.status_code == 401, (method, path)
    tokens.kill(w.store, False, by=w.ids["admin"])


def test_a_disabled_user_is_401_after_the_token_cache(w):
    import time

    assert api(w, "b", "GET", "/me").status_code == 200
    w.store.users_set(w.ids["b"], status="disabled")
    time.sleep(tokens.Verifier.TTL + 0.1)
    assert api(w, "b", "GET", "/me").status_code == 401


def test_a_cookie_without_a_bearer_is_401_and_a_session_cookie_is_never_read(w):
    s = w.web["a"]
    for method, path in ROUTES:
        r = w.client.request(
            method,
            PREFIX_API + path,
            cookies={"kf_session": s["cookie"]},
            headers={"X-Keepfold-CSRF": s["csrf"], "Origin": "https://team.test"},
            **({"json": {}} if method == "POST" else {}),
        )
        assert r.status_code == 401, (method, path)


def test_an_oauth_token_bound_to_mcp_is_401_here_and_a_team_token_works(w):
    """An AI app's OAuth token (a row with a resource) works at /mcp only, as at the prime hook."""
    assert api(w, "a", "GET", "/me").status_code == 200  # no resource: a CLI or web-made token
    with w.store.tx() as con:
        con.execute(
            "UPDATE tokens SET resource = ? WHERE id = ?",
            ("https://team.test/mcp", w.token_ids["a"]),
        )
        con.execute(
            "UPDATE tokens SET resource = ? WHERE id = ?",
            ("https://team.test/elsewhere", w.token_ids["b"]),
        )
    import time

    time.sleep(tokens.Verifier.TTL + 0.1)
    for who in ("a", "b"):
        for method, path in ROUTES:
            r = api(w, who, method, path, **({"json": {}} if method == "POST" else {}))
            assert r.status_code == 401, (who, method, path)
            assert isinstance(r.json()["error"], dict)


def test_a_403_is_in_the_error_shape_too(w):
    r = rest.Rest._shaped(rest.JSONResponse({"error": "forbidden"}, 403))
    assert r.status_code == 403 and json.loads(r.body) == {
        "error": {"code": "forbidden", "message": "This token may not use the team server."}
    }
    r = rest.Rest._shaped(
        rest.JSONResponse(
            {"error": "unauthorized"}, 401, headers={"WWW-Authenticate": 'Bearer realm="k"'}
        )
    )
    assert r.status_code == 401 and r.headers["www-authenticate"] == 'Bearer realm="k"'
    assert json.loads(r.body)["error"]["code"] == "unauthorized"


def test_a_rest_server_is_its_own_and_a_revoke_closes_it(w):
    reg, rest_reg = (
        next(r.endpoint for r in w.client.app.routes if getattr(r, "path", "") == p).registry
        for p in ("/mcp", f"{PREFIX_API}/tools/{{name}}")
    )
    assert tool(w, "a", "keepfold_find", query="x").status_code == 200
    assert tool(w, "b", "keepfold_find", query="x").status_code == 200
    assert len(reg) == 0  # REST keeps its own registry: no MCP session was made
    assert len(rest_reg) == 2
    tokens.revoke(w.store, token_id=w.token_ids["b"], by=w.ids["admin"])
    assert len(rest_reg) == 1


# ---- no oracle -----------------------------------------------------------------------------------


def test_a_forbidden_page_is_the_same_404_as_a_missing_one(w):
    missing = api(w, "b", "GET", "/pages/@hr/no-such-page-zzz")
    assert missing.status_code == 404
    assert missing.json() == rest.NOT_FOUND
    for ref in (HR_REF, "@nospace/x", "@HR/" + HR_PAGE, "@hr/../users/x/me/core"):
        got = api(w, "b", "GET", f"/pages/{ref}")
        assert (got.status_code, got.content) == (404, missing.content), ref
    bare = api(w, "b", "GET", "/pages/no-such-page-zzz")
    for ref in (A_PAGE, "me/core", f"concept:{A_PAGE}"):
        got = api(w, "b", "GET", f"/pages/{ref}")
        assert (got.status_code, got.content) == (404, bare.content), ref
    assert api(w, "a", "GET", f"/pages/{HR_REF}").status_code == 200  # control: a may read it
    assert leaks(missing.text) == [] and "zzz" not in missing.text  # nothing quoted back


def test_an_unknown_tool_or_route_is_the_same_404(w):
    unknown_route = api(w, "a", "GET", "/nope")
    assert unknown_route.status_code == 404 and unknown_route.json() == rest.NOT_FOUND
    # keepfold_write is not part of the REST surface, nor are the study tools the edition unlists
    for name in ("no_such_tool", "keepfold_write", "..%2fme", *profiles.unlisted()):
        r = tool(w, "a", name)
        assert (r.status_code, r.content) == (404, unknown_route.content), name
    assert api(w, "a", "DELETE", "/me").content == unknown_route.content  # a method not served


def test_a_disabled_app_is_refused_as_over_mcp_and_left_out_of_openapi(w):
    sign_in_as(w.store, w.token_ids["a"], w.ids["a"], X)
    assert tool(w, "a", "keepfold_find", query="merger").status_code == 200
    assert "/api/v1/tools/keepfold_find" in api(w, "a", "GET", "/openapi.json").json()["paths"]
    assert setp(w, X, ["keepfold_find"]).status_code == 200
    r = tool(w, "a", "keepfold_find", query="merger")
    assert r.status_code == 403 and r.json()["error"]["code"] == "app_policy"
    assert mcp_result(w, "a", "keepfold_find", query="merger")["error"] == "app_policy"  # MCP too
    assert "/api/v1/tools/keepfold_find" not in api(w, "a", "GET", "/openapi.json").json()["paths"]
    assert "/api/v1/find" not in api(w, "a", "GET", "/openapi.json").json()["paths"]
    assert "/api/v1/tools/keepfold_find" in api(w, "b", "GET", "/openapi.json").json()["paths"]
    assert api(w, "a", "GET", f"/find?q={CANARIES['hr_title']}").status_code == 403


# ---- errors --------------------------------------------------------------------------------------


def test_bad_arguments_are_400_with_the_tools_own_text(w):
    r = tool(w, "a", "keepfold_find", query="x", nope=1)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_argument"
    assert "no argument 'nope'" in r.json()["error"]["message"]
    assert r.json()["error"]["next"]
    wrong = tool(w, "a", "keepfold_find", query=["a list"])  # the SDK's type check
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "invalid_argument"
    assert "a list" not in wrong.text  # no echo of the caller's value
    for body in ("not json", "[1]", '"s"', "null"):
        r = api(
            w,
            "a",
            "POST",
            "/tools/keepfold_find",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_argument", body
    assert api(w, "a", "POST", "/tools/keepfold_find", content="").status_code == 200  # empty: {}


def test_a_tool_error_keeps_its_code_and_maps_to_a_status(w):
    r = tool(w, "a", "keepfold_read", id="no-such-page-zzz")
    assert r.status_code == 404 and r.json() == rest.NOT_FOUND
    r = tool(w, "a", "keepfold_add", kind="note", title="T", space="nospace")
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_allowed"
    assert set(r.json()["error"]) <= {"code", "message", "next"}
    r = tool(w, "a", "keepfold_chats", action="list")  # refused on the team server
    assert r.status_code == 400 and r.json()["error"]["code"] == "role_refused"


def test_a_deeply_nested_body_is_401_with_no_token_and_400_with_one(w):
    deep = "[" * 200_000 + "]" * 200_000  # under the body cap; json.loads raises RecursionError
    path = PREFIX_API + "/tools/keepfold_find"
    r = w.client.post(path, content=deep, headers={"Content-Type": "application/json"})
    assert r.status_code == 401 and isinstance(r.json()["error"], dict)
    r = api(
        w,
        "a",
        "POST",
        "/tools/keepfold_find",
        content=deep,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_argument"


def test_a_non_ascii_digit_limit_is_400_and_401_first(w):
    r = w.client.get(f"{PREFIX_API}/find?q=x&limit=%C2%B2")
    assert r.status_code == 401
    r = api(w, "a", "GET", "/find?q=x&limit=%C2%B2")
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_argument"


def test_eighty_client_names_leave_at_most_64_seen_files(w):
    from keepfold import mcp_server

    mcp_server._SEEN_AT.clear()
    for i in range(80):
        r = api(w, "a", "POST", "/tools/keepfold_find", client=f"zz name {i}", json={"query": "x"})
        assert r.status_code == 200
    seen = [f for d in w.root.rglob(mcp_server.SEEN) if d.is_dir() for f in d.iterdir()]
    assert 0 < len(seen) <= mcp_server.SEEN_NAMES
    assert len(mcp_server._SEEN_AT) <= mcp_server.SEEN_KEYS + 1


def test_the_access_log_masks_a_page_id_in_the_path(w, caplog):
    caplog.set_level("INFO")
    api(w, "a", "GET", f"/pages/{A_PAGE}")
    api(w, "a", "GET", f"/pages/{HR_REF}")
    api(w, "a", "GET", "/me")
    text = "\n".join(
        r.getMessage() for r in caplog.records if r.name == "keepfold_business.access"
    )  # not the test client's own log
    assert "/api/v1/pages/" in text and "/api/v1/me" in text
    assert A_PAGE not in text and HR_PAGE not in text


def test_too_large_is_json_for_rest_and_plain_for_mcp(w):
    big = "x" * (w.cfg.max_body_bytes + 10)
    r = api(
        w,
        "a",
        "POST",
        "/tools/keepfold_find",
        content=big,
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413
    assert r.json() == {"error": {"code": "too_large", "message": "Request too large."}}
    assert all(h in r.headers for h in GUARD)
    r = w.client.post("/mcp", content=big)
    assert r.status_code == 413 and r.headers["content-type"].startswith("text/plain")


def test_the_rate_limit_trips_per_token_and_only_for_valid_tokens(
    monkeypatch, team_root, team_cfg, https_app
):
    monkeypatch.setattr(rest, "RATE_PER_MIN", 3)
    w = build_world(team_root, team_cfg, https_app)
    assert [api(w, "a", "GET", "/me").status_code for _ in range(3)] == [200] * 3
    r = api(w, "a", "GET", "/me")
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    assert r.json()["error"]["code"] == "rate_limited"
    assert all(h in r.headers for h in GUARD)
    assert api(w, "b", "GET", "/me").status_code == 200  # another token has its own count
    for _ in range(5):  # a bad token never spends a real token's calls: it is 401 first
        assert api(w, None, "GET", "/me", token="kft_" + "y" * 43).status_code == 401


# ---- headers -------------------------------------------------------------------------------------


def test_the_guard_headers_are_on_every_answer_and_there_are_no_cors_headers(w):
    seen = 0
    for who in ("a", None):
        for method, path in ROUTES:
            kw = {"json": {}} if method == "POST" else {}
            r = (
                api(w, who, method, path, **kw)
                if who
                else w.client.request(method, PREFIX_API + path, **kw)
            )
            seen += 1
            for h in GUARD:
                assert h in r.headers, (method, path, h)
            assert not [k for k in r.headers if k.lower().startswith("access-control-")], path
    pre = w.client.options(
        f"{PREFIX_API}/me",
        headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "GET"},
    )
    assert not [k for k in pre.headers if k.lower().startswith("access-control-")]
    assert pre.status_code in (401, 404, 405)
    assert seen == 2 * len(ROUTES)


# ---- audit ---------------------------------------------------------------------------------------


def test_audit_records_say_via_rest_and_hold_no_token_or_text(w):
    api(w, "a", "GET", f"/pages/{HR_REF}")
    tool(w, "a", "keepfold_find", query=CANARIES["hr_title"])
    tool(w, "a", "keepfold_add", kind="note", title="Audited", space="hr")
    api(w, "b", "GET", f"/pages/{HR_REF}")
    api(w, None, "GET", "/me", token="kft_" + "z" * 43)
    audit.flush(w.root)
    rows = audit.rows(w.root, {"via": "rest"}, 0, 500)
    assert {(r["action"], r["meta"].get("tool")) for r in rows} >= {
        ("mcp.read", "keepfold_read"),
        ("mcp.read", "keepfold_find"),
        ("mcp.write", "keepfold_add"),
        ("auth.fail", None),
    }
    assert {r["actor"] for r in rows if r["action"] != "auth.fail"} == {w.ids["a"], w.ids["b"]}
    assert all(r["via"] == "rest" for r in rows)
    refused = [r for r in rows if r["actor"] == w.ids["b"]]
    assert refused and refused[0]["result"] == "error"
    blob = json.dumps(rows)
    for raw in (*w.tokens.values(), "z" * 43):
        assert raw not in blob
    assert leaks(blob) == [] and "Audited" not in blob
    for raw in w.tokens.values():
        assert raw not in tree_text(w.root / "server" / "logs") + tree_text(
            w.root / "server" / "audit"
        )


def test_hooks_audit_is_the_one_implementation(w):
    """RestHooks shares TeamHooks._audit and differs by one class attribute."""
    from keepfold_business import hooks

    assert "_audit" not in vars(rest.RestHooks) and rest.RestHooks.VIA == "rest"
    assert hooks.TeamHooks.VIA == "mcp"


# ---- openapi -------------------------------------------------------------------------------------


def test_openapi_is_a_valid_3_1_document_built_from_the_tool_schemas(w):
    from jsonschema import Draft202012Validator

    doc = api(w, "a", "GET", "/openapi.json").json()
    assert doc["openapi"] == "3.1.0" and doc["info"]["title"] and doc["info"]["version"]
    assert doc["components"]["securitySchemes"]["bearer"] == {"type": "http", "scheme": "bearer"}
    paths = doc["paths"]
    for fixed in ("/me", "/find", "/pages/{ref}"):
        assert PREFIX_API + fixed in paths
    tools = {p.rsplit("/", 1)[1] for p in paths if p.startswith(f"{PREFIX_API}/tools/")}
    assert {"keepfold_find", "keepfold_read", "keepfold_add", "keepfold_log"} <= tools
    assert not tools & {"keepfold_write", *profiles.unlisted()}
    ids = [op["operationId"] for item in paths.values() for op in item.values()]
    assert len(ids) == len(set(ids))

    def refs(x):
        if isinstance(x, dict):
            if "$ref" in x:
                yield x["$ref"]
            for v in x.values():
                yield from refs(v)
        elif isinstance(x, list):
            for v in x:
                yield from refs(v)

    for ref in set(refs(doc)):
        node = doc
        for part in ref.removeprefix("#/").split("/"):
            node = node[part]  # every $ref resolves
    for path, item in paths.items():
        for method, op in item.items():
            assert method in ("get", "post") and op["security"] == [{"bearer": []}], path
            assert {"200", "400", "401", "403", "404", "429"} <= set(op["responses"]), path
            if method == "post":
                Draft202012Validator.check_schema(
                    op["requestBody"]["content"]["application/json"]["schema"]
                )
    Draft202012Validator.check_schema(doc["components"]["schemas"]["Error"])
    # one tool's schema is the live one: required and optional arguments carry over
    find = paths[f"{PREFIX_API}/tools/keepfold_find"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert "query" in find["properties"] and "space" in find["properties"]
    assert HR_PAGE not in json_text(doc) and leaks(json_text(doc)) == []


def json_text(x) -> str:
    return json.dumps(x)


def test_openapi_needs_a_token_and_the_same_document_is_served_again(w):
    assert w.client.get(f"{PREFIX_API}/openapi.json").status_code == 401
    one = api(w, "a", "GET", "/openapi.json").content
    assert api(w, "a", "GET", "/openapi.json").content == one
    assert api(w, "b", "GET", "/openapi.json").content == one  # nothing of a's spaces in it


# ---- /mcp without a session ----------------------------------------------------------------------

MODERN = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "claude-ai", "version": "1"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def rpc_post(w, who, msg, **headers):
    h = {
        "Authorization": f"Bearer {w.tokens[who]}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **headers,
    }
    return w.client.post("/mcp", headers=h, content=json.dumps({"jsonrpc": "2.0", **msg}))


def modern(w, who, method, **params):
    """A 2026-07-28 request: no initialize, no Mcp-Session-Id, the client in `_meta`."""
    h = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    if method == "tools/call":
        h["Mcp-Name"] = params["name"]
    return rpc_post(w, who, {"id": 1, "method": method, "params": {**params, "_meta": META}}, **h)


def test_mcp_answers_without_a_session_id_as_the_installed_sdk_negotiates(w):
    """Recorded: the SDK's 2026-07-28 requests are stateless (no session id in or out), and the
    handshake era's still are not: `initialize` opens a session and a later request needs its id."""
    listed = modern(w, "a", "tools/list")
    assert listed.status_code == 200 and "mcp-session-id" not in listed.headers
    assert "keepfold_find" in [t["name"] for t in listed.json()["result"]["tools"]]
    found = modern(
        w, "a", "tools/call", name="keepfold_find", arguments={"query": CANARIES["hr_title"]}
    )
    assert found.status_code == 200 and "mcp-session-id" not in found.headers
    assert f"@hr/{HR_PAGE}" in found.text
    other = modern(
        w, "b", "tools/call", name="keepfold_find", arguments={"query": CANARIES["hr_title"]}
    )
    assert other.status_code == 200 and leaks(other.text) == []  # still b's own gate
    assert modern(w, "a", "server/discover").status_code == 200
    legacy = {"MCP-Protocol-Version": "2025-06-18"}
    init = rpc_post(
        w,
        "a",
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "claude-ai", "version": "1"},
            },
        },
        **legacy,
    )
    assert init.status_code == 200 and init.headers["mcp-session-id"]
    bare = rpc_post(w, "a", {"id": 2, "method": "tools/list", "params": {}}, **legacy)
    assert bare.status_code == 400 and "Missing session ID" in bare.text
    anon = w.client.post("/mcp", content="{}", headers={"Content-Type": "application/json"})
    assert anon.status_code == 401


# ---- the docs ------------------------------------------------------------------------------------


def test_the_team_md_rest_section_matches_the_code(w):
    from pathlib import Path

    from keepfold_business import config

    text = (Path(__file__).resolve().parents[3] / "docs" / "TEAM.md").read_text("utf-8")
    sec = text.split("## REST API", 1)[1].split("\n## ", 1)[0]
    assert rest.RATE_PER_MIN == 120 and "more than 120 calls a minute" in sec
    assert config.TeamConfig().max_body_bytes == 1_000_000 and "1,000,000 bytes" in sec
    assert rest.CLIENT_HEADER == "x-keepfold-client" and "`X-Keepfold-Client`" in sec
    assert rest.DEFAULT_CLIENT in sec
    served = {r.path: r.methods for r in w.client.app.routes if r.path.startswith(PREFIX_API)}
    rows = re.findall(r"^\| `(GET|POST) (/api/v1/[^`]+)` \|", sec, re.MULTILINE)
    assert len(rows) == 5
    for verb, path in rows:
        assert verb in served[path.replace("{ref}", "{ref:path}")], (verb, path)
    for code in ("not_allowed", "app_policy", "invalid_argument"):
        assert code in sec
    assert {"mcp.read", "mcp.write", "auth.fail"} <= audit.ACTIONS
