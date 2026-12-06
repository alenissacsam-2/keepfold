"""Web sessions (B4, design §1.4, G8, threat 8): the session cookie and its flags, rotation at
sign-in, CSRF on every state-changing request, `require(request, need)`, disabling a user ends
their sessions, the single-use bootstrap page, per-IP limits, and the page's own code."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta

import kit
import pytest
from keepfold_business import audit, local_auth, web_auth
from keepfold_business.store import db_path
from starlette.responses import JSONResponse
from starlette.routing import Route

PW = "correct horse battery"
ORIGIN = "https://team.test"
JSON = {"Content-Type": "application/json", "Origin": ORIGIN}


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(local_auth, "SCRYPT_N", 2 ** 10)
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter())


def _probe(request):
    p, view = web_auth.require(request, request.query_params.get("need", "signed_in"))
    return JSONResponse({"user": p.user_id, "via": p.via, "role": view.role})


PROBE = [Route("/api/team/probe", _probe, methods=["GET", "POST"])]


@pytest.fixture
def web(https_app, team_root):
    st = kit.store(team_root)
    uid = kit.user(st, "ann")
    secret = local_auth.enroll(st, uid, "ann@firm.test", PW)["totp_secret"]
    client = https_app([web_auth.routes(), PROBE])
    return client, st, uid, secret


def sign_in(client, secret, email="ann@firm.test", step=0):
    """A code works once, so a second sign-in in one test uses the next time step (step=1, within
    the one step of drift the server allows)."""
    code = local_auth.totp(secret, time.time() + 30 * step)
    return client.post("/auth/login", json={"email": email, "password": PW, "code": code},
                       headers={"Origin": ORIGIN})


def test_sign_in_sets_a_strict_secure_cookie_and_returns_csrf(web, team_root):
    client, st, uid, secret = web
    r = sign_in(client, secret)
    assert r.status_code == 200 and r.json()["next"] == web_auth.HOME
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("kf_session=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert flag.lower() in cookie.lower(), flag
    raw = re.match(r"kf_session=([^;]+)", cookie).group(1)
    assert len(raw) >= 43  # 256 bits
    who = client.get("/auth/session").json()
    assert who["user_id"] == uid and who["csrf"] == r.json()["csrf"]
    # only the hash of the session id is stored, and the server's access log names the user
    blob = b"".join(p.read_bytes() for p in db_path(team_root).parent.glob("team.db*"))
    assert raw.encode() not in blob
    audit.flush(team_root)
    assert "auth.signin" in [x["action"] for x in audit.rows(team_root, {}, 0, 100)]


def test_session_rotates_at_sign_in(web, team_root):
    client, st, uid, secret = web
    first = sign_in(client, secret)
    old = client.cookies.get("kf_session")
    r = sign_in(client, secret, step=1)
    assert r.status_code == 200
    new = client.cookies.get("kf_session")
    assert new and new != old and r.json()["csrf"] != first.json()["csrf"]
    client.cookies.clear()
    client.cookies.set("kf_session", old, domain="team.test")
    assert client.get("/auth/session").status_code == 401  # the one the browser brought is gone
    client.cookies.set("kf_session", new, domain="team.test")
    assert client.get("/auth/session").status_code == 200


def test_a_planted_session_id_is_not_adopted(web):
    client, st, uid, secret = web
    planted = "attacker-chosen-session-id"
    client.cookies.set("kf_session", planted, domain="team.test")
    assert sign_in(client, secret).status_code == 200
    assert client.cookies.get("kf_session") != planted


def test_csrf_on_every_state_changing_request(web):
    client, st, uid, secret = web
    csrf = sign_in(client, secret).json()["csrf"]
    good = {**JSON, "X-Keepfold-CSRF": csrf}
    for bad, status in (({"X-Keepfold-CSRF": ""}, 403), ({"X-Keepfold-CSRF": "wrong"}, 403),
                        ({"Origin": "https://evil.test"}, 403), ({"Origin": ""}, 403),
                        ({"Content-Type": "text/plain"}, 415),
                        ({"Content-Type": "application/x-www-form-urlencoded"}, 415)):
        r = client.post("/api/team/probe", headers={**good, **bad}, content="{}")
        assert r.status_code == status, bad
    assert client.post("/api/team/probe", headers=good, content="{}").status_code == 200
    # the sign-in post itself needs JSON from this origin (login CSRF)
    for h, status in (({"Origin": "https://evil.test"}, 403), ({}, 403)):
        r = client.post("/auth/login", json={"email": "x"}, headers=h)
        assert r.status_code == status
    r = client.post("/auth/login", data={"email": "x"}, headers={"Origin": ORIGIN})
    assert r.status_code == 415


def test_require_needs(web, team_root):
    client, st, uid, secret = web
    assert client.get("/api/team/probe").status_code == 401  # not signed in
    sign_in(client, secret)
    ok = client.get("/api/team/probe")
    assert ok.status_code == 200 and ok.json() == {"user": uid, "via": "web", "role": "member"}
    for need in ("admin", "steward:hr", "nonsense", ""):
        assert client.get(f"/api/team/probe?need={need}").status_code == 403, need
    kit.space(st, "hr", {uid: "steward"})
    assert client.get("/api/team/probe?need=steward:hr").status_code == 200
    assert client.get("/api/team/probe?need=steward:ops").status_code == 403
    st.users_set(uid, role="admin")
    assert client.get("/api/team/probe?need=admin").status_code == 200


def test_disabling_a_user_ends_their_sessions(web):
    client, st, uid, secret = web
    sign_in(client, secret)
    assert client.get("/auth/session").status_code == 200
    st.users_set(uid, status="disabled")
    assert client.get("/auth/session").status_code == 401
    assert st._all("SELECT * FROM web_sessions WHERE user_id=?", uid) == []
    st.users_set(uid, status="active")  # enabling again does not bring the session back
    assert client.get("/auth/session").status_code == 401


def test_idle_and_absolute_expiry(web, team_root):
    client, st, uid, secret = web
    sign_in(client, secret)
    old = (datetime.now(UTC) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with st.tx() as con:
        con.execute("UPDATE web_sessions SET last_seen=?", (old,))
    assert client.get("/auth/session").status_code == 401
    assert sign_in(client, secret, step=1).status_code == 200
    with st.tx() as con:
        con.execute("UPDATE web_sessions SET expires=?", (old,))
    assert client.get("/auth/session").status_code == 401
    assert web_auth.purge(team_root, client.app.state.cfg) == 0  # already removed on sight


def test_purge_removes_expired_sessions(team_root, team_cfg):
    st = kit.store(team_root)
    uid = kit.user(st, "ann")
    web_auth.new_session(st, uid, cfg=team_cfg)
    web_auth.new_session(st, uid, cfg=team_cfg)
    with st.tx() as con:
        con.execute("UPDATE web_sessions SET expires='2000-01-01T00:00:00Z' WHERE rowid = 1")
    assert web_auth.purge(team_root, team_cfg) == 1


def test_sign_out(web, team_root):
    client, st, uid, secret = web
    csrf = sign_in(client, secret).json()["csrf"]
    assert client.post("/auth/logout", headers=JSON, content="{}").status_code == 403  # no csrf
    r = client.post("/auth/logout", headers={**JSON, "X-Keepfold-CSRF": csrf}, content="{}")
    assert r.status_code == 200
    assert client.get("/auth/session").status_code == 401
    audit.flush(team_root)
    assert "auth.signout" in [x["action"] for x in audit.rows(team_root, {}, 0, 100)]


def test_wrong_sign_ins_read_the_same(web):
    client, st, uid, secret = web
    bodies = set()
    for body in ({"email": "ann@firm.test", "password": "wrong password!", "code": "123456"},
                 {"email": "nobody@firm.test", "password": PW, "code": "123456"},
                 {"email": 5, "password": [], "code": None}):
        r = client.post("/auth/login", json=body, headers={"Origin": ORIGIN})
        assert r.status_code == 401
        bodies.add(r.text)
    assert len(bodies) == 1


def test_per_ip_limit(web, monkeypatch):
    client, st, uid, secret = web
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=2, window=60))
    for _ in range(2):
        client.post("/auth/login", json={}, headers={"Origin": ORIGIN})
    r = client.post("/auth/login", json={}, headers={"Origin": ORIGIN})
    assert r.status_code == 429


def test_bootstrap_makes_the_first_admin_once(https_app, team_root):
    client = https_app([web_auth.routes(), PROBE])
    code = web_auth.bootstrap_code(team_root)
    page = client.get("/auth/bootstrap")
    assert page.status_code == 200 and 'src="/auth/login.js"' in page.text
    # a weak password is refused before the code is spent
    r = client.post("/auth/bootstrap", json={"code": code, "email": "boss@firm.test",
                                             "password": "short"}, headers={"Origin": ORIGIN})
    assert r.status_code == 400
    r = client.post("/auth/bootstrap", json={"code": code, "email": "Boss@firm.test",
                                             "name": "Boss", "password": PW},
                    headers={"Origin": ORIGIN})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["otpauth"].startswith("otpauth://totp/") and len(got["totp_secret"]) == 32
    again = client.post("/auth/bootstrap", json={"code": code, "email": "eve@firm.test",
                                                 "password": PW}, headers={"Origin": ORIGIN})
    assert again.status_code == 401
    st = kit.store(team_root)
    boss = st.users_by_email("boss@firm.test")
    assert boss["role"] == "admin" and boss["status"] == "active"
    assert st.users_by_email("eve@firm.test") is None
    r = sign_in(client, got["totp_secret"], "boss@firm.test")
    assert r.status_code == 200
    assert client.get("/api/team/probe?need=admin").status_code == 200
    audit.flush(team_root)
    acts = [x["action"] for x in audit.rows(team_root, {}, 0, 100)]
    assert "auth.bootstrap" in acts and "auth.fail" in acts


def test_bootstrap_code_expires_and_a_new_one_replaces_the_old(team_root):
    st = kit.store(team_root)
    first = web_auth.bootstrap_code(team_root)
    second = web_auth.bootstrap_code(team_root)
    with pytest.raises(web_auth.Denied):
        web_auth.use_bootstrap(st, first, "a@firm.test")
    st.set("bootstrap_expires", "2000-01-01T00:00:00Z")
    with pytest.raises(web_auth.Denied):
        web_auth.use_bootstrap(st, second, "a@firm.test")
    third = web_auth.bootstrap_code(team_root)
    uid = web_auth.use_bootstrap(st, third, "a@firm.test")  # no password: they will use OIDC
    assert st.users_get(uid)["role"] == "admin" and st.creds_get(uid) is None


def test_the_page_builds_no_html_from_text_and_has_no_inline_code(web):
    client = web[0]
    page = client.get("/login")
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert re.findall(r"<script(?![^>]*\bsrc=)", page.text) == []  # no inline script
    assert "style=" not in page.text and "<style" not in page.text
    js = client.get("/auth/login.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                "new Function"):
        assert bad not in js.text, bad
    assert re.findall(r"\son[a-z]+=", page.text) == []


# ---- sign-in links (an admin's new person, or a reset) -------------------------------------------

def _invite(client, code, password=PW):
    return client.post("/auth/invite", json={"code": code, "password": password},
                       headers={"Origin": ORIGIN})


@pytest.fixture
def invited(https_app, team_root):
    st = kit.store(team_root)
    boss = kit.user(st, "boss", role="admin")
    uid = kit.user(st, "cy", status="invited")
    client = https_app([web_auth.routes(), PROBE])
    return client, st, boss, uid


def test_a_sign_in_link_works_once_and_the_seat_is_taken_at_first_sign_in(invited, team_root):
    client, st, boss, uid = invited
    code = web_auth.invite_code(st, uid, by=boss)
    assert len(code) >= 22  # at least 128 bits
    page = client.get("/auth/invite")
    assert page.status_code == 200 and 'id="invite"' in page.text
    assert _invite(client, code, "short").status_code == 400  # refused before the code is spent
    seats = st.active_count()
    r = _invite(client, code)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["otpauth"].startswith("otpauth://totp/") and len(got["totp_secret"]) == 32
    assert st.users_get(uid)["status"] == "invited" and st.active_count() == seats
    again = _invite(client, code)
    assert again.status_code == 401
    assert sign_in(client, got["totp_secret"], "cy@firm.test").status_code == 200
    assert st.users_get(uid)["status"] == "active" and st.active_count() == seats + 1
    audit.flush(team_root)
    rows = audit.rows(team_root, {}, 0, 100)
    assert {"auth.invite", "auth.enroll", "auth.signin"} <= {x["action"] for x in rows}
    inv = next(x for x in rows if x["action"] == "auth.invite")
    assert inv["actor"] == boss and inv["meta"]["user"] == uid and inv["meta"]["reset"] is False
    assert any(x["action"] == "auth.fail" and x["meta"].get("method") == "invite" for x in rows)


def test_wrong_used_and_expired_links_read_the_same(invited):
    client, st, boss, uid = invited
    used = web_auth.invite_code(st, uid, by=boss)
    assert _invite(client, used).status_code == 200
    expired = web_auth.invite_code(st, uid, by=boss)
    h, _, _ = st.get(web_auth.INVITE + uid).partition(" ")
    st.set(web_auth.INVITE + uid, f"{h} 2000-01-01T00:00:00Z")
    bodies = set()
    for code in (used, expired, "x" * 32, "", None, 7):
        r = _invite(client, code)
        assert r.status_code == 401, code
        bodies.add(r.text)
    assert len(bodies) == 1 and web_auth.INVITE_FAILED in bodies.pop()
    assert st.get(web_auth.INVITE + uid) is None  # the expired row is gone too


def test_a_new_link_voids_the_old_one(invited):
    client, st, boss, uid = invited
    first = web_auth.invite_code(st, uid, by=boss)
    second = web_auth.invite_code(st, uid, by=boss)
    assert _invite(client, first).status_code == 401
    assert _invite(client, second).status_code == 200


def test_a_disabled_persons_link_is_refused(invited):
    client, st, boss, uid = invited
    code = web_auth.invite_code(st, uid, by=boss)
    st.users_set(uid, status="disabled")
    assert _invite(client, code).status_code == 401
    assert st.creds_get(uid) is None


def test_no_seat_left_refuses_the_first_sign_in(invited, team_root, monkeypatch):
    client, st, boss, uid = invited
    secret = _invite(client, web_auth.invite_code(st, uid, by=boss)).json()["totp_secret"]
    from keepfold_business import license
    monkeypatch.setattr(license, "can_activate", lambda root, n: False)
    r = sign_in(client, secret, "cy@firm.test")
    assert r.status_code == 401 and r.json()["error"] == "Sign-in failed."
    assert st.users_get(uid)["status"] == "invited"
    audit.flush(team_root)
    assert any(x["action"] == "auth.fail" and x["meta"].get("reason") == "no_seat"
               for x in audit.rows(team_root, {}, 0, 100))


def test_the_invite_post_has_the_bootstrap_checks_and_a_per_ip_limit(invited, monkeypatch):
    client = invited[0]
    assert client.post("/auth/invite", json={}, headers={"Origin": "https://evil.test"}
                       ).status_code == 403
    assert client.post("/auth/invite", data={"code": "x"}, headers={"Origin": ORIGIN}
                       ).status_code == 415
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=2, window=60))
    for _ in range(2):
        _invite(client, "x" * 32)
    assert _invite(client, "x" * 32).status_code == 429


def test_the_code_and_password_never_reach_the_audit_db_or_logs(invited, team_root, caplog):
    client, st, boss, uid = invited
    caplog.set_level("INFO", logger="keepfold_business")
    code = web_auth.invite_code(st, uid, by=boss)
    assert _invite(client, code).status_code == 200
    _invite(client, code)  # a refused reuse is logged and audited too
    audit.flush(team_root)
    trail = b"".join(p.read_bytes() for p in (team_root / "server" / "audit").rglob("*")
                     if p.is_file())
    db = b"".join(p.read_bytes() for p in db_path(team_root).parent.glob("team.db*"))
    # controls: each scan reads something real
    assert b"auth.enroll" in trail and b"/auth/invite" in caplog.text.encode()
    assert web_auth._h(code).encode() not in db  # spent: even its hash is gone
    for blob in (trail, db, caplog.text.encode()):
        assert code.encode() not in blob and PW.encode() not in blob
