"""R20: AI apps sign in to the team server by browser (OAuth 2.1 with PKCE, RFC 9728 and 8414
discovery, RFC 8707 resource binding, RFC 9207 `iss`, client metadata documents, and the optional
deprecated dynamic registration), over the test HTTPS app with a fake browser. The token an app
gets is an ordinary team token: the same /mcp check and access filter, ended by revoke and the
kill switch, and refused anywhere but the /mcp it was bound to."""

from __future__ import annotations

import secrets
import time
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest
from gate_kit import Mcp, plant
from keepfold_business import (
    audit,
    egress,
    local_auth,
    mcp_mount,
    oauth,
    server,
    spaces,
    tokens,
    web_auth,
)
from keepfold_business.config import TeamConfig
from keepfold_business.store import Store, db_path
from kit import space, user
from starlette.testclient import TestClient

PW = "correct horse battery"
ORIGIN = "https://team.test"
CB = "http://127.0.0.1:33418/callback"
DOC = "https://app.example/oauth/client.json"  # a client metadata document (the client id)
HR_WORD = "zebrahrmerger"


@pytest.fixture
def team_cfg():
    """Zero egress off (so client metadata documents are fetched) and registration on."""
    return TeamConfig(hosts=("team.test", "localhost"), zero_egress=False, oauth_dcr=True)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(local_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter())
    monkeypatch.setattr(oauth, "fetches", local_auth.Limiter(limit=1000))
    monkeypatch.setattr(oauth, "registers", local_auth.Limiter(limit=1000))


@pytest.fixture(autouse=True)
def docs(monkeypatch):
    """The network: `egress.fetch` answers from this dict, and records how it was asked."""
    d = {DOC: {"client_id": DOC, "client_name": "Claude Code", "redirect_uris": [CB]}}
    d["seen"] = []

    def fetch(url, **kw):
        d["seen"].append((url, kw))
        if url not in d:
            raise egress.EgressError("URLError")
        return dict(d[url])

    monkeypatch.setattr(egress, "fetch", fetch)
    return d


@pytest.fixture
def team(team_root, team_cfg, https_app):
    st = Store(team_root)
    ids = {"a": user(st, "ann"), "b": user(st, "bob")}
    keys = {
        w: local_auth.enroll(st, ids[w], f"{n}@firm.test", PW)["totp_secret"]
        for w, n in (("a", "ann"), ("b", "bob"))
    }
    hr = spaces.create(team_root, st, "hr", "HR", by=ids["a"])
    space(st, "hr", {ids["a"]: "write"})
    plant(hr, "hr-plan", f"Plan {HR_WORD}", f"The {HR_WORD} plan body", "hr summary")
    for w in ids:
        spaces.ensure_personal(team_root, ids[w])

    class T:
        pass

    t = T()
    t.root, t.st, t.ids, t.keys, t.signins = team_root, st, ids, keys, {}
    routes, jobs = server.collect(team_root, team_cfg)
    t.client = https_app(routes, jobs)
    t.reg = next(r.endpoint.registry for r in routes if getattr(r, "path", "") == "/mcp")
    return t


@contextmanager
def default_app(root):
    """The app with team.yaml's defaults: zero egress on, registration off."""
    cfg = TeamConfig(hosts=("team.test",))
    with TestClient(server.build_app(root, cfg, *server.collect(root, cfg)), base_url=ORIGIN) as c:
        yield c


def authorize(t, client_id=DOC, verifier=None, redirect=CB, **extra):
    q = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "code_challenge": oauth.s256(verifier or secrets.token_urlsafe(48)),
        "code_challenge_method": "S256",
        "state": "st-1",
        "resource": f"{ORIGIN}/mcp",
        **extra,
    }
    return t.client.get(
        "/authorize", params={k: v for k, v in q.items() if v is not None}, follow_redirects=False
    )


def sign_in(t, who, nxt=None):
    """A TOTP step works once (and never an older one after it), so each sign-in of one person
    uses the next of the three steps the server takes: one back, now, one ahead."""
    t.client.cookies.clear()
    n = t.signins[who] = t.signins.get(who, -1) + 1
    name = {"a": "ann", "b": "bob"}[who]
    return t.client.post(
        "/auth/login",
        json={
            "email": f"{name}@firm.test",
            "password": PW,
            "next": nxt,
            "code": local_auth.totp(t.keys[who], time.time() + 30 * (-1, 0, 1)[n]),
        },
        headers={"Origin": ORIGIN},
    )


def rid_of(location: str) -> str:
    return parse_qs(urlsplit(location).query)["id"][0]


def consent(t, rid, allow=True):
    """The consent view's two calls: what is asking, then Allow (or Deny) with the CSRF token."""
    p = t.client.get("/oauth/pending", params={"id": rid})
    assert p.status_code == 200, p.text
    return p.json(), t.client.post(
        "/oauth/approve",
        json={"id": rid, "allow": allow},
        headers={"Origin": ORIGIN, "X-Keepfold-CSRF": p.json()["csrf"]},
    )


def token(t, code, verifier, client_id=DOC, redirect=CB, **extra):
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect,
        "client_id": client_id,
        "code_verifier": verifier,
        **extra,
    }
    return t.client.post("/token", data={k: v for k, v in data.items() if v is not None})


def refresh(t, raw, client_id=DOC):
    return t.client.post(
        "/token", data={"grant_type": "refresh_token", "refresh_token": raw, "client_id": client_id}
    )


def browser_sign_in(t, who="a", client_id=DOC, **extra):
    """/authorize, sign-in, Allow: (verifier, the redirect's query)."""
    verifier = secrets.token_urlsafe(48)
    loc = authorize(t, client_id, verifier, **extra).headers["location"]
    sign_in(t, who, loc)
    _, r = consent(t, rid_of(loc))
    return verifier, parse_qs(urlsplit(r.json()["redirect"]).query)


def app_tokens(t, who="a", client_id=DOC, **extra):
    verifier, q = browser_sign_in(t, who, client_id, **extra)
    got = token(t, q["code"][0], verifier, client_id)
    assert got.status_code == 200, got.text
    return got.json()


def mcp(t, raw) -> tuple[int, str]:
    out = Mcp(t.client, raw, instance=f"o-{raw[-6:]}").call("keepfold_find", query=HR_WORD)
    return out.status, out.blob


def actions(root) -> list[str]:
    audit.flush(root)
    return [r["action"] for r in audit.rows(root, {})]


# ---- the whole flow ------------------------------------------------------------------------------


def test_an_app_signs_in_by_browser_and_calls_a_tool(team, docs):
    t = team
    # 1. /mcp with nothing names its protected resource metadata (RFC 9728)
    r = t.client.post("/mcp", content="{}", headers={"Content-Type": "application/json"})
    assert r.status_code == 401
    prm_url = r.headers["www-authenticate"].split('resource_metadata="')[1].split('"')[0]
    assert prm_url == f"{ORIGIN}/.well-known/oauth-protected-resource/mcp"
    prm = t.client.get(urlsplit(prm_url).path).json()
    assert prm["resource"] == f"{ORIGIN}/mcp" and prm["authorization_servers"] == [ORIGIN]
    # 2. which names this server's metadata (RFC 8414)
    asm = t.client.get("/.well-known/oauth-authorization-server").json()
    assert asm["issuer"] == ORIGIN and asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["client_id_metadata_document_supported"] is True
    assert asm["authorization_response_iss_parameter_supported"] is True
    assert asm["token_endpoint_auth_methods_supported"] == ["none"]
    # 3. /authorize: the client id is a metadata document, fetched with the SSRF guards on
    verifier = secrets.token_urlsafe(48)
    r = authorize(t, DOC, verifier)
    assert r.status_code == 302 and r.headers["location"].startswith("/oauth/consent?id=")
    assert docs["seen"] == [
        (DOC, {"zero_egress": False, "public_only": True, "max_bytes": oauth.DOC_MAX})
    ]
    loc = r.headers["location"]
    page = t.client.get(loc)
    assert page.status_code == 200 and 'id="consent"' in page.text
    # not signed in: the view's first call is refused, so the page goes to the usual sign-in
    assert t.client.get("/oauth/pending", params={"id": rid_of(loc)}).status_code == 401
    # 4. password + TOTP, and back to the consent view
    s = sign_in(t, "a", loc)
    assert s.status_code == 200 and s.json()["next"] == loc
    asked, r = consent(t, rid_of(loc))
    # the app's own name, and the site that serves its document (the part it cannot make up)
    assert asked["client"] == "Claude Code (app.example)"
    assert asked["to"] == "http://127.0.0.1:33418" and asked["warning"] == oauth.LOCAL_WARNING
    to = urlsplit(r.json()["redirect"])
    assert f"{to.scheme}://{to.netloc}{to.path}" == CB
    q = parse_qs(to.query)
    assert q["state"] == ["st-1"] and q["iss"] == [ORIGIN]  # RFC 9207
    # 5. code + verifier → tokens
    got = token(t, q["code"][0], verifier)
    assert got.status_code == 200, got.text
    tok = got.json()
    assert tok["token_type"] == "Bearer" and tok["expires_in"] == oauth.ACCESS_S
    assert tokens.TOKEN_RE.match(tok["access_token"]) and tok["refresh_token"]
    # 6. a tool call as ann, through the same check and access filter as a CLI token
    status, blob = mcp(t, tok["access_token"])
    assert status == 200 and "@hr/hr-plan" in blob
    assert [r["label"] for r in t.st.tokens_list(t.ids["a"])] == ["oauth-Claude-Code"]
    assert "oauth.grant" in actions(t.root)


def test_b_signed_in_by_browser_gets_no_canary(team):
    status, blob = mcp(team, app_tokens(team, "b")["access_token"])
    assert status == 200 and '"@hr/hr-plan"' not in blob and "plan body" not in blob


def test_only_hashes_are_stored(team):
    verifier, q = browser_sign_in(team)
    tok = token(team, q["code"][0], verifier).json()
    db = b"".join(p.read_bytes() for p in db_path(team.root).parent.glob("team.db*"))
    for raw in (tok["access_token"], tok["refresh_token"], q["code"][0]):
        assert raw.encode() not in db
        assert tokens._hash(raw).encode() in db


# ---- refusals ------------------------------------------------------------------------------------


def test_a_wrong_redirect_uri_is_refused(team):
    r = authorize(team, redirect="http://127.0.0.1:9/evil")
    assert r.status_code == 400 and r.json()["error"] == "invalid_request"
    assert "location" not in r.headers  # never sent to a URI the app's document does not list
    r = authorize(team, redirect=CB + "/")  # exact match only
    assert r.status_code == 400
    verifier, q = browser_sign_in(team)  # and at /token: the code is bound to its redirect URI
    r = token(team, q["code"][0], verifier, redirect="http://127.0.0.1:9/evil")
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


def test_a_missing_or_wrong_pkce_verifier_is_refused(team):
    verifier, q = browser_sign_in(team)
    r = token(team, q["code"][0], None)
    assert r.status_code == 400 and r.json()["error"] == "invalid_request"
    r = token(team, q["code"][0], secrets.token_urlsafe(48))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert token(team, q["code"][0], verifier).status_code == 200  # the right one still works
    for extra in (
        {"code_challenge": None},
        {"code_challenge_method": None},
        {"code_challenge_method": "plain"},
    ):
        r = authorize(team, **extra)  # a 400 page: the browser is not sent back to the app
        assert r.status_code == 400 and r.json()["error"] == "invalid_request", extra
        assert "location" not in r.headers


def test_a_reused_code_is_refused_and_ends_the_first_token(team):
    verifier, q = browser_sign_in(team)
    first = token(team, q["code"][0], verifier)
    assert first.status_code == 200
    again = token(team, q["code"][0], verifier)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert mcp(team, first.json()["access_token"])[0] == 401
    assert refresh(team, first.json()["refresh_token"]).status_code == 400
    assert "oauth.reuse" in actions(team.root)


def test_a_consent_request_works_once_and_deny_tells_the_app(team):
    loc = authorize(team).headers["location"]
    sign_in(team, "a", loc)
    _, r = consent(team, rid_of(loc), allow=False)
    q = parse_qs(urlsplit(r.json()["redirect"]).query)
    assert q == {"error": ["access_denied"], "state": ["st-1"], "iss": [ORIGIN]}
    assert team.client.get("/oauth/pending", params={"id": rid_of(loc)}).status_code == 404
    csrf = sign_in(team, "a").json()["csrf"]
    r = team.client.post(
        "/oauth/approve",
        json={"id": rid_of(loc), "allow": True},
        headers={"Origin": ORIGIN, "X-Keepfold-CSRF": csrf},
    )
    assert r.status_code == 404 and team.st.tokens_list() == []
    assert "oauth.deny" in actions(team.root)


def test_approve_needs_the_csrf_token(team):
    loc = authorize(team).headers["location"]
    sign_in(team, "a", loc)
    r = team.client.post(
        "/oauth/approve", json={"id": rid_of(loc), "allow": True}, headers={"Origin": ORIGIN}
    )
    assert r.status_code == 403


def test_a_client_metadata_document_must_name_itself_and_the_redirect(team, docs):
    other = "https://app.example/other.json"
    docs[other] = {"client_id": DOC, "redirect_uris": [CB]}  # claims another id
    assert authorize(team, other).status_code == 400
    docs[other] = {"client_id": other, "redirect_uris": ["javascript:alert(1)"]}
    assert authorize(team, other, redirect="javascript:alert(1)").status_code == 400
    docs[other] = {
        "client_id": other,
        "redirect_uris": [CB],
        "token_endpoint_auth_method": "private_key_jwt",
    }
    assert authorize(team, other).status_code == 400
    assert authorize(team, "https://app.example/missing.json").status_code == 400
    for bad in ("http://app.example/c.json", "https://app.example/", "https://app.example"):
        assert authorize(team, bad).status_code == 400, bad
    assert [u for u, _ in docs["seen"]] == [other] * 3 + ["https://app.example/missing.json"]


def test_document_fetches_are_limited_per_address(team, docs, monkeypatch):
    monkeypatch.setattr(oauth, "fetches", local_auth.Limiter(limit=2))
    assert authorize(team, "").status_code == 400  # every /authorize counts, even a refused one
    assert authorize(team).status_code == 302
    assert authorize(team).status_code == 429
    assert len(docs["seen"]) == 1


def test_at_most_four_documents_are_fetched_at_once(team, monkeypatch):
    import threading

    lock, now_in, peak = threading.Lock(), [0], [0]

    def slow(url, **kw):
        with lock:
            now_in[0] += 1
            peak[0] = max(peak[0], now_in[0])
        time.sleep(0.2)
        with lock:
            now_in[0] -= 1
        return {"client_id": DOC, "redirect_uris": [CB]}

    monkeypatch.setattr(egress, "fetch", slow)
    got: list[int] = []
    threads = [
        threading.Thread(target=lambda: got.append(authorize(team).status_code)) for _ in range(10)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert got == [302] * 10 and 1 < peak[0] <= oauth.FETCH_SLOTS


def test_a_loopback_redirect_matches_on_any_port_only(team, docs):
    port = "http://127.0.0.1:50000/callback"  # the doc names :33418; a native app gets a free port
    verifier, q = browser_sign_in(team, redirect=port)
    assert token(team, q["code"][0], verifier, redirect=port).status_code == 200
    for bad in (
        "http://127.0.0.1:50000/other",
        "http://localhost:50000/callback",
        "https://127.0.0.1:50000/callback",
        "http://127.0.0.1:50000/callback?x=1",
    ):
        assert authorize(team, redirect=bad).status_code == 400, bad


def test_a_non_ascii_client_id_is_refused_before_any_fetch(team, docs):
    r = authorize(team, "https://аpp.example/oauth/client.json")  # a Cyrillic a
    assert r.status_code == 400 and docs["seen"] == []


def test_the_consent_view_shows_a_clean_name_and_a_punycode_host(team, docs):
    assert oauth.clean_name("Good‮ppA​\x07 App") == "GoodppA App"
    other, to = "https://app.example/b.json", "https://bücher.example/cb"
    docs[other] = {"client_id": other, "client_name": "Evil‮", "redirect_uris": [to]}
    loc = authorize(team, other, redirect=to).headers["location"]
    sign_in(team, "a", loc)
    p = team.client.get("/oauth/pending", params={"id": rid_of(loc)}).json()
    assert p["to"] == "https://xn--bcher-kva.example" and p["warning"] == ""
    assert p["client"] == "Evil (app.example)"


def test_registration_limits_uris_and_calls(team, monkeypatch):
    def reg(uris):
        return team.client.post(
            "/register", json={"redirect_uris": uris, "application_type": "native"}
        )

    assert reg([f"https://a.example/{i}" for i in range(oauth.MAX_URIS + 1)]).status_code == 400
    assert reg(["https://a.example/" + "x" * oauth.MAX_URI]).status_code == 400
    monkeypatch.setattr(oauth, "registers", local_auth.Limiter(limit=1))
    assert reg([CB]).status_code == 201
    assert reg([CB]).status_code == 429


def test_the_verifier_cache_starts_over_when_full(team):
    _, raw = tokens.issue(team.st, team.ids["a"], "laptop")
    v = tokens.Verifier(team.st)
    v._hits = {("x", str(i)): (0.0, -1, None) for i in range(tokens.MAX_HITS + 1)}
    v.principal(raw)
    assert len(v._hits) == 1


def test_a_sign_in_ends_after_token_ttl_days_however_often_it_refreshes(team):
    tok = app_tokens(team)
    with team.st.tx() as con:
        con.execute(
            "UPDATE oauth_codes SET data=json_set(data, '$.since', "
            "'2000-01-01T00:00:00+00:00') WHERE kind='refresh'"
        )
    r = refresh(team, tok["refresh_token"])
    assert r.status_code == 400 and "too old" in r.json()["error_description"]


def test_approve_grant_and_failures_are_audited_with_the_address(team):
    verifier, q = browser_sign_in(team)
    for _ in range(2):  # a burst writes one oauth.fail line
        assert token(team, q["code"][0], secrets.token_urlsafe(48)).status_code == 400
    assert token(team, q["code"][0], verifier).status_code == 200
    audit.flush(team.root)
    by = {
        a: audit.rows(team.root, {"action": a})
        for a in ("oauth.approve", "oauth.fail", "oauth.grant")
    }
    assert [len(by[a]) for a in by] == [1, 1, 1]
    assert by["oauth.fail"][0]["meta"]["why"] == "pkce"
    assert all(rows[0]["meta"]["ip"] == "testclient" for rows in by.values())


def test_dynamic_registration_needs_application_type_and_safe_redirects(team):
    def reg(uri, app="native"):
        return team.client.post(
            "/register",
            json={
                "redirect_uris": [uri],
                "client_name": "Old App",
                **({"application_type": app} if app else {}),
            },
        )

    assert reg(CB, None).json()["error"] == "invalid_client_metadata"
    for bad in (
        "javascript:alert(1)",
        "data:text/html,x",
        "http://evil.example/cb",
        "https://ok.example/cb#frag",
    ):
        assert reg(bad).status_code == 400, bad
    assert reg("http://127.0.0.1:5000/cb", "web").status_code == 400  # web: https only
    assert reg("cursor://anysphere.cursor-retrieval/oauth/callback").status_code == 400
    for good in ("https://claude.ai/api/mcp/auth_callback", "http://localhost:5000/cb"):
        assert reg(good).status_code == 201, good
    got = reg(CB, "native").json()
    assert got["token_endpoint_auth_method"] == "none" and "client_secret" not in got
    tok = app_tokens(team, client_id=got["client_id"])
    assert mcp(team, tok["access_token"])[0] == 200
    assert "oauth.register" in actions(team.root)


def test_the_defaults_fetch_nothing_and_register_nothing(team_root, docs):
    with default_app(team_root) as c:
        assert (
            c.post(
                "/register", json={"redirect_uris": [CB], "application_type": "native"}
            ).status_code
            == 404
        )
        asm = c.get("/.well-known/oauth-authorization-server").json()
        assert "registration_endpoint" not in asm
        r = c.get(
            "/authorize",
            params={"client_id": DOC, "redirect_uri": CB, "response_type": "code"},
            follow_redirects=False,
        )
        assert r.status_code == 400 and "zero_egress" in r.json()["error_description"]
    assert docs["seen"] == []  # zero egress: the document is never fetched


@pytest.mark.parametrize("key", ["oauth_dcr", "zero_egress"])
def test_security_switches_must_be_real_booleans(key):
    from keepfold_business import config as cfgmod

    assert getattr(cfgmod.from_dict({key: True}), key) is True
    assert getattr(cfgmod.from_dict({key: False}), key) is False
    for bad in ("fasle", "false", 1, None):
        with pytest.raises(cfgmod.ConfigError, match=key):
            cfgmod.from_dict({key: bad})


def test_a_token_is_bound_to_its_resource(team):
    r = authorize(team, resource="https://other.example/mcp")
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"
    # a token is bound to the exact URL, so the server's other name refuses it too (not a security
    # line: both names reach one team.db; the path is one: /mcp, never the hook relay below)
    tok = app_tokens(team, resource="https://localhost/mcp")
    assert mcp(team, tok["access_token"])[0] == 401
    # and an app's token is no good at the prompt-hook relay, which is not /mcp
    tok = app_tokens(team)
    r = team.client.post(
        mcp_mount.HOOK_PATH,
        content="{}",
        headers={
            "Authorization": f"Bearer {tok['access_token']}",
            "Content-Type": "application/json",
        },
    )
    assert r.status_code == 401
    # a /token request naming another resource than the code's
    verifier, q = browser_sign_in(team)
    r = token(team, q["code"][0], verifier, resource="https://localhost/mcp")
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"


def test_cors_only_where_a_browser_app_needs_it(team):
    pre = {
        "Origin": "https://inspector.example",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    for path in (
        "/token",
        "/revoke",
        "/register",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        r = team.client.options(path, headers=pre)
        assert r.status_code == 200, path
        assert r.headers["access-control-allow-origin"] == "*", path
        assert "access-control-allow-credentials" not in r.headers, path
    r = team.client.post("/token", data={}, headers={"Origin": "https://inspector.example"})
    assert r.headers["access-control-allow-origin"] == "*"
    # the session-bound and navigation routes carry no CORS header, preflight or not
    loc = authorize(team).headers["location"]
    sign_in(team, "a", loc)
    p = team.client.get(
        "/oauth/pending",
        params={"id": rid_of(loc)},
        headers={"Origin": "https://inspector.example"},
    )
    r = team.client.post(
        "/oauth/approve",
        json={"id": rid_of(loc), "allow": True},
        headers={"Origin": ORIGIN, "X-Keepfold-CSRF": p.json()["csrf"]},
    )
    assert r.status_code == 200
    for got in (
        p,
        r,
        authorize(team),
        team.client.options("/oauth/approve", headers=pre),
        team.client.post("/mcp", content="{}", headers={"Origin": "https://x.example"}),
        team.client.get("/login", headers={"Origin": "https://x.example"}),
    ):
        assert "access-control-allow-origin" not in got.headers


def test_next_after_sign_in_is_only_a_consent_view(team):
    for who, bad in (
        ("a", "https://evil.example/"),
        ("a", "//evil.example"),
        ("b", "/oauth/consent?id=x"),
        ("b", "/team/x"),
    ):
        assert sign_in(team, who, bad).json()["next"] == web_auth.HOME


# ---- refresh, revoke, kill switch ----------------------------------------------------------------


def test_refresh_rotates_both_tokens_on_one_row(team):
    tok = app_tokens(team)
    new = refresh(team, tok["refresh_token"])
    assert new.status_code == 200, new.text
    new = new.json()
    assert new["access_token"] != tok["access_token"]
    assert new["refresh_token"] != tok["refresh_token"]
    time.sleep(tokens.Verifier.TTL + 0.1)  # the verifier's 1 s cache of the old token
    assert mcp(team, tok["access_token"])[0] == 401
    assert mcp(team, new["access_token"])[0] == 200
    assert len(team.st.tokens_list(team.ids["a"])) == 1  # one row per app sign-in
    # the spent refresh token comes back: someone else has it, so the sign-in ends
    assert refresh(team, tok["refresh_token"]).status_code == 400
    assert mcp(team, new["access_token"])[0] == 401
    assert refresh(team, new["refresh_token"]).status_code == 400
    assert {"oauth.refresh", "oauth.reuse"} <= set(actions(team.root))


def test_refreshes_keep_one_server_and_revoking_the_sign_in_closes_it(team):
    """The registry is keyed by the token id, which for an app is its sign-in (grant): one
    `tokens` row whose hash a refresh rotates. So a refresh, even after the access token ran
    out, keeps the same server, index and MCP session."""
    tok = app_tokens(team)
    m = Mcp(team.client, tok["access_token"], instance="app")
    assert m.call("keepfold_find", query=HR_WORD).status == 200
    (entry,) = team.reg._entries.values()
    session = m.session
    for _ in range(2):
        with team.st.tx() as con:  # the access token runs out before the app refreshes
            con.execute("UPDATE tokens SET expires_at='2000-01-01T00:00:00Z'")
        team.reg.sweep()
        assert list(team.reg._entries.values()) == [entry]
        tok = refresh(team, tok["refresh_token"]).json()
        m.token = tok["access_token"]
        assert m.call("keepfold_find", query=HR_WORD).status == 200
        assert list(team.reg._entries.values()) == [entry] and m.session == session
    tokens.revoke(team.st, token_id=entry.key[0], by="cli")
    assert len(team.reg) == 0 and entry.closed


def test_revoke_from_the_cli_or_the_app_ends_it(team):
    tok = app_tokens(team)
    tid = team.st.tokens_list(team.ids["a"])[0]["id"]
    tokens.revoke(team.st, token_id=tid, by="cli")
    assert mcp(team, tok["access_token"])[0] == 401
    assert refresh(team, tok["refresh_token"]).status_code == 400
    tok = app_tokens(team)  # RFC 7009 /revoke from the app itself
    assert (
        team.client.post(
            "/revoke", data={"token": tok["access_token"], "client_id": "someone-else"}
        ).status_code
        == 200
    )
    assert mcp(team, tok["access_token"])[0] == 200  # another client cannot revoke it
    assert (
        team.client.post(
            "/revoke", data={"token": tok["refresh_token"], "client_id": DOC}
        ).status_code
        == 200
    )
    assert mcp(team, tok["access_token"])[0] == 401
    assert sorted(r["via"] for r in audit.rows(team.root, {"action": "token.revoke"})) == [
        "cli",
        "oauth",
    ]


def test_the_kill_switch_refuses_the_token_and_its_refresh(team):
    tok = app_tokens(team)
    assert mcp(team, tok["access_token"])[0] == 200
    tokens.kill(team.st, True, by="cli")
    assert mcp(team, tok["access_token"])[0] == 401
    assert refresh(team, tok["refresh_token"]).status_code == 400
    tokens.kill(team.st, False, by="cli")  # as a CLI token: back once access resumes
    assert refresh(team, tok["refresh_token"]).status_code == 200


def test_a_disabled_user_gets_no_token(team):
    verifier, q = browser_sign_in(team)
    team.st.users_set(team.ids["a"], status="disabled")
    r = token(team, q["code"][0], verifier)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


def test_purge_drops_expired_rows_and_idle_clients(team):
    browser_sign_in(team)
    team.client.post("/register", json={"redirect_uris": [CB], "application_type": "native"})
    with team.st.tx() as con:
        con.execute("UPDATE oauth_codes SET expires_at='2000-01-01T00:00:00Z'")
        con.execute("UPDATE oauth_clients SET created_at='2000-01-01T00:00:00Z'")
    oauth.purge(team.root)
    assert team.st._one("SELECT count(*) AS n FROM oauth_codes")["n"] == 0
    assert team.st._one("SELECT count(*) AS n FROM oauth_clients")["n"] == 0


def test_the_audit_never_holds_a_secret(team):
    verifier, q = browser_sign_in(team)
    tok = token(team, q["code"][0], verifier).json()
    refresh(team, tok["refresh_token"])
    audit.flush(team.root)
    text = "".join(p.read_text("utf-8") for p in (team.root / "server" / "audit").glob("*.jsonl"))
    for raw in (tok["access_token"], tok["refresh_token"], q["code"][0], verifier):
        assert raw not in text


def test_an_old_team_db_gets_the_resource_column(tmp_path):
    import sqlite3

    from keepfold_business import store as storemod

    root = tmp_path / "old"
    (root / "server").mkdir(parents=True)
    with sqlite3.connect(db_path(root)) as con:
        con.execute(
            "CREATE TABLE tokens (id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, "
            "user_id TEXT NOT NULL, label TEXT NOT NULL, created_at TEXT NOT NULL, "
            "created_by TEXT NOT NULL, expires_at TEXT NOT NULL, last_used_at TEXT, "
            "revoked_at TEXT, revoked_by TEXT)"
        )
    storemod._READY.discard(db_path(root))
    Store(root).tokens_list()
    with sqlite3.connect(db_path(root)) as con:
        assert "resource" in {r[1] for r in con.execute("PRAGMA table_info(tokens)")}
