"""The team web pages, admin side (B9): every route needs the admin role, what each page does, the
kill switch from the page (G2), and that nothing here shows page text or repeats the input."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gate_kit import CANARIES, HR_REF, build_world, leaks, sign_in_both, web_login
from keepfold_business import audit, license, policy, tokens, web_auth
from keepfold_business.store import Store
from webkit import call

from keepfold import fde

A = "/api/team/admin/"
ECHO = "zq9echo-marker"


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


GETS = [
    "users",
    "spaces",
    "tokens",
    "audit",
    "audit/verify",
    "exports",
    "license",
    "settings",
    "status",
]
POSTS = [
    "users",
    "users/role",
    "users/status",
    "users/remove",
    "users/link",
    "spaces",
    "spaces/retention",
    "grants",
    "grants/remove",
    "tokens/revoke",
    "kill",
    "audit/export",
    "forget",
    "license",
]


@pytest.mark.parametrize("path", GETS)
def test_a_get_route_refuses_the_anonymous_and_a_member(w, path):
    assert call(w, None, "GET", A + path).status_code == 401
    assert call(w, "b", "GET", A + path).status_code == 403
    assert call(w, "admin", "GET", A + path).status_code == 200


@pytest.mark.parametrize("path", POSTS)
def test_a_post_route_refuses_the_anonymous_and_a_member(w, path):
    assert call(w, None, "POST", A + path).status_code == 401
    assert call(w, "b", "POST", A + path, {"id": w.ids["a"]}).status_code == 403


# ---- people --------------------------------------------------------------------------------------


def test_people_add_change_disable_and_remove(w):
    st = Store(w.root)
    users = call(w, "admin", "GET", A + "users").json()
    assert {u["email"] for u in users["users"]} == {"a@firm.test", "b@firm.test", "root@firm.test"}
    assert next(u for u in users["users"] if u["id"] == w.ids["a"])["tokens"] == 1
    added = call(
        w, "admin", "POST", A + "users", {"email": "c@firm.test", "name": "Cy", "role": "viewer"}
    )
    assert added.status_code == 200
    cid = added.json()["id"]
    # no sign-in provider: invited (no seat yet) with a one-time link, the code in the fragment
    assert st.users_get(cid)["role"] == "viewer" and st.users_get(cid)["status"] == "invited"
    assert added.json()["link"].startswith("/auth/invite#") and len(added.json()["link"]) > 35
    call(w, "admin", "POST", A + "users/status", {"id": cid, "status": "active"})
    assert call(w, "admin", "POST", A + "users", {"email": "c@firm.test"}).status_code == 400
    assert (
        call(w, "admin", "POST", A + "users", {"email": f"x@{ECHO}.test", "role": ECHO}).status_code
        == 400
    )
    assert (
        call(w, "admin", "POST", A + "users/role", {"id": cid, "role": "member"}).status_code == 200
    )
    assert st.users_get(cid)["role"] == "member"
    # you cannot change your own access
    for path, body in (
        ("users/role", {"id": w.ids["admin"], "role": "member"}),
        ("users/status", {"id": w.ids["admin"], "status": "disabled"}),
        ("users/remove", {"id": w.ids["admin"], "email": "root@firm.test"}),
    ):
        r = call(w, "admin", "POST", A + path, body)
        assert r.status_code == 400 and r.json()["error"] == "yourself"
    # remove: not while active, only with their email typed, then the account is gone
    body = {"id": cid, "email": "c@firm.test"}
    assert call(w, "admin", "POST", A + "users/remove", body).status_code == 400
    assert (
        call(w, "admin", "POST", A + "users/status", {"id": cid, "status": "disabled"}).status_code
        == 200
    )
    wrong = call(w, "admin", "POST", A + "users/remove", {"id": cid, "email": ECHO})
    assert (
        wrong.status_code == 400
        and wrong.json()["error"] == "email_mismatch"
        and ECHO not in wrong.text
    )
    assert call(w, "admin", "POST", A + "users/remove", body).status_code == 200
    assert st.users_get(cid)["status"] == "deleted"
    assert cid not in {u["id"] for u in call(w, "admin", "GET", A + "users").json()["users"]}


def test_a_new_link_resets_an_active_person_but_keeps_their_tokens(w):
    st = Store(w.root)
    b = w.ids["b"]
    st.creds_set(b, pw="scrypt$x", totp_secret="v1$x", totp_on=1)  # b signs in locally
    assert call(w, "b", "GET", "/api/team/me").status_code == 200
    r = call(w, "admin", "POST", A + "users/link", {"id": b})
    assert r.status_code == 200 and r.json()["link"].startswith("/auth/invite#")
    assert call(w, "b", "GET", "/api/team/me").status_code == 401  # signed out
    assert st.creds_get(b) is None  # password and TOTP gone
    assert [t["id"] for t in st.tokens_list(b, live=True)] == [w.token_ids["b"]]  # tokens kept
    assert st.users_get(b)["status"] == "active"
    code = r.json()["link"].split("#", 1)[1]
    assert web_auth.use_invite(st, code, "a long new password")["otpauth"]
    audit.flush(w.root)
    rows = audit.rows(w.root, {"action": "auth.invite"}, 0, 50)
    assert any(x["meta"] == {"user": b, "reset": True} for x in rows)
    assert all(code not in str(x) for x in audit.rows(w.root, {}, 0, 500))


def test_a_new_link_for_an_invited_person_voids_the_old_one(w):
    st = Store(w.root)
    cid = call(w, "admin", "POST", A + "users", {"email": "c@firm.test"}).json()["id"]
    users = {u["id"]: u for u in call(w, "admin", "GET", A + "users").json()["users"]}
    assert users[cid]["link"] is True and users[w.ids["admin"]]["link"] is True
    old = Store(w.root).get(web_auth.INVITE + cid)
    r = call(w, "admin", "POST", A + "users/link", {"id": cid})
    assert r.status_code == 200 and st.get(web_auth.INVITE + cid) != old
    assert st.users_get(cid)["status"] == "invited"


def test_who_cannot_get_a_new_link(w, monkeypatch):
    st = Store(w.root)
    me = call(w, "admin", "POST", A + "users/link", {"id": w.ids["admin"]})
    assert me.status_code == 400 and me.json()["error"] == "yourself"
    assert call(w, "admin", "POST", A + "users/link", {"id": "u-" + "0" * 26}).status_code == 404
    st.users_set(w.ids["a"], status="disabled")
    off = call(w, "admin", "POST", A + "users/link", {"id": w.ids["a"]})
    assert off.status_code == 400 and off.json()["error"] == "disabled"
    assert st.get(web_auth.INVITE + w.ids["a"]) is None


def test_with_a_sign_in_provider_there_is_no_link_except_a_local_reset(w):
    import dataclasses

    st = Store(w.root)
    app = w.client.app
    app.state.cfg = dataclasses.replace(
        app.state.cfg, oidc=({"issuer": "https://idp.test", "client_id": "kf", "name": "Firm"},)
    )
    added = call(w, "admin", "POST", A + "users", {"email": "c@firm.test"})
    assert added.status_code == 200 and "link" not in added.json()
    cid = added.json()["id"]
    assert st.users_get(cid)["status"] == "invited" and st.get(web_auth.INVITE + cid) is None
    r = call(w, "admin", "POST", A + "users/link", {"id": cid})
    assert r.status_code == 400 and r.json()["error"] == "uses_provider"
    # someone who already signs in with a local password can still be reset
    st.creds_set(w.ids["b"], pw="scrypt$x", totp_on=1)
    users = {u["id"]: u for u in call(w, "admin", "GET", A + "users").json()["users"]}
    assert users[w.ids["b"]]["link"] is True and users[w.ids["a"]]["link"] is False
    assert call(w, "admin", "POST", A + "users/link", {"id": w.ids["b"]}).status_code == 200


def test_disabling_a_person_ends_their_session(w):
    assert call(w, "b", "GET", "/api/team/me").status_code == 200
    call(w, "admin", "POST", A + "users/status", {"id": w.ids["b"], "status": "disabled"})
    assert call(w, "b", "GET", "/api/team/me").status_code == 401


# ---- spaces, grants, retention -------------------------------------------------------------------


def test_spaces_grants_and_retention(w):
    st = Store(w.root)
    listed = call(w, "admin", "GET", A + "spaces").json()
    hr = next(s for s in listed["spaces"] if s["id"] == "hr")
    assert hr["grants"] == [{"user": w.ids["a"], "who": "Alice", "perm": "steward"}]
    assert {p["name"] for p in listed["people"]} == {"Alice", "Bob", "Root"}
    assert call(w, "admin", "POST", A + "spaces", {"id": "ops", "name": "Ops"}).status_code == 200
    assert st.spaces_get("ops")["name"] == "Ops"
    assert call(w, "admin", "POST", A + "spaces", {"id": "ops"}).status_code == 400
    assert call(w, "admin", "POST", A + "spaces", {"id": "Bad Id " + ECHO}).status_code == 400
    grant = {"space": "ops", "user": w.ids["b"], "perm": "write"}
    assert call(w, "admin", "POST", A + "grants", grant).status_code == 200
    assert call(w, "b", "GET", "/api/team/spaces").json()["spaces"][0]["id"] == "ops"
    assert call(w, "admin", "POST", A + "grants", {**grant, "perm": ECHO}).status_code == 400
    assert call(w, "admin", "POST", A + "grants", {**grant, "space": "nope"}).status_code == 404
    assert (
        call(w, "admin", "POST", A + "grants", {**grant, "user": "u-" + "0" * 26}).status_code
        == 404
    )
    assert (
        call(
            w, "admin", "POST", A + "grants/remove", {"space": "ops", "user": w.ids["b"]}
        ).status_code
        == 200
    )
    assert call(w, "b", "GET", "/api/team/spaces").json() == {"spaces": []}
    assert (
        call(
            w, "admin", "POST", A + "grants/remove", {"space": "ops", "user": w.ids["b"]}
        ).status_code
        == 404
    )
    for days, code in ((30, 200), (None, 200), (0, 400), ("x", 400), (99999, 400)):
        assert (
            call(
                w, "admin", "POST", A + "spaces/retention", {"id": "ops", "days": days}
            ).status_code
            == code
        )
    assert st.spaces_get("ops")["retention_days"] is None
    assert (
        call(w, "admin", "POST", A + "spaces/retention", {"id": "nope", "days": 3}).status_code
        == 404
    )


# ---- tokens and the kill switch --------------------------------------------------------------------


def test_all_tokens_and_revoking_one(w):
    st = Store(w.root)
    got = call(w, "admin", "GET", A + "tokens").json()
    assert got["killed"] is False
    assert {t["who"] for t in got["tokens"]} == {"Alice", "Bob", "Root"}
    assert all("hash" not in t and not t["id"].startswith("kft_") for t in got["tokens"])
    assert (
        call(w, "admin", "POST", A + "tokens/revoke", {"id": w.token_ids["b"]}).status_code == 200
    )
    with pytest.raises(policy.Denied):
        tokens.verify(st, w.tokens["b"])
    assert call(w, "admin", "POST", A + "tokens/revoke", {"id": ECHO}).status_code == 404


def test_the_kill_switch_ends_mcp_and_every_web_session_and_resumes(w):
    st = Store(w.root)
    assert w.mcp("a").call("keepfold_find", query="hr").status == 200
    assert w.mcp("a").post("tools/list").status == 200
    for body in ({}, {"confirm": "stop"}, {"confirm": ECHO}):
        r = call(w, "admin", "POST", A + "kill", body)
        assert r.status_code == 400 and ECHO not in r.text
    assert not tokens.killed(st)
    r = call(w, "admin", "POST", A + "kill", {"confirm": "STOP"})
    assert r.status_code == 200 and tokens.killed(st)
    assert 'kf_session=""' in r.headers["set-cookie"] or "kf_session=;" in r.headers["set-cookie"]
    # the next MCP call, on the open session, is refused at once (G2)
    assert w.mcp("a").post("tools/list").status == 401
    # every web session is gone: the admin's and a member's
    assert call(w, "admin", "GET", "/api/team/me").status_code == 401
    assert call(w, "a", "GET", "/api/team/me").status_code == 401
    # signing in still works; the admin resumes
    web_login(w, "admin")
    assert call(w, "admin", "GET", A + "tokens").json()["killed"] is True
    assert call(w, "admin", "POST", A + "kill", {"off": True}).status_code == 200
    assert not tokens.killed(st)
    w.mcp("a").session = None  # the old session ended with the kill: a new one opens
    assert w.mcp("a").call("keepfold_find", query="hr").status == 200


# ---- audit -------------------------------------------------------------------------------------------


def test_the_audit_shows_hashed_ids_filters_verifies_and_exports(w):
    call(w, "a", "GET", f"/api/team/read?ref={HR_REF}")  # a web.read record with a hashed id
    call(w, "admin", "POST", A + "kill", {"off": True})
    audit.flush(w.root)
    rows = call(w, "admin", "GET", A + "audit").json()["rows"]
    assert rows and {"ts", "action", "actor", "ids", "meta"} <= set(rows[0])
    only = call(w, "admin", "GET", A + "audit?action=kill.off").json()["rows"]
    assert [r["action"] for r in only] == ["kill.off"] and only[0]["actor"] == w.ids["admin"]
    by_hid = call(w, "admin", "GET", A + f"audit?hid={w.hr_hid()}").json()["rows"]
    assert by_hid and all(w.hr_hid() in r["ids"] for r in by_hid)
    assert call(w, "admin", "GET", A + "audit?from=2999-01-01").json() == {"rows": []}
    v = call(w, "admin", "GET", A + "audit/verify").json()
    assert v["ok"] is True and v["records"] > 0 and v["broken"] is None
    exp = call(w, "admin", "POST", A + "audit/export", {"from": "2000-01-01"})
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"]
    assert b'"action"' in exp.content and not leaks(exp.text)
    assert not leaks(str(rows))


def test_a_broken_chain_is_named_by_its_record(w):
    call(w, "admin", "POST", A + "kill", {"off": True})
    audit.flush(w.root)
    seg = sorted((w.root / "server" / "audit").glob("*.jsonl"))[0]
    lines = seg.read_text("utf-8").splitlines()
    lines[1] = lines[1].replace('"ok"', '"no"')
    seg.write_bytes(("\n".join(lines) + "\n").encode())  # write_text would make it CRLF on Windows
    v = call(w, "admin", "GET", A + "audit/verify").json()
    assert v["ok"] is False and v["broken"]["seq"] == 1


# ---- exports and forget -----------------------------------------------------------------------------


def test_exports_list_and_forget_across_spaces(w):
    assert call(w, "admin", "GET", A + "exports").json() == {"exports": []}
    assert call(w, "admin", "POST", "/api/team/export", {"space": "hr"}).status_code == 200
    listed = call(w, "admin", "GET", A + "exports").json()["exports"]
    assert len(listed) == 1 and listed[0]["name"].startswith("space-hr-") and listed[0]["bytes"] > 0
    assert not leaks(str(listed))
    for body in ({"ref": HR_REF}, {"reason": "why"}, {"ref": "", "reason": "why"}):
        assert call(w, "admin", "POST", A + "forget", body).status_code == 400
    missing = call(w, "admin", "POST", A + "forget", {"ref": f"@hr/{ECHO}", "reason": "other"})
    assert missing.status_code == 404 and ECHO not in missing.text
    for reason in (
        "request from legal",
        "",
        None,
    ):  # free text, empty, missing: refused, nothing gone
        bad = call(w, "admin", "POST", A + "forget", {"ref": HR_REF, "reason": reason})
        assert bad.status_code == 400 and bad.json()["error"] == "bad_reason"
    audit.flush(w.root)
    assert not [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.page"]
    r = call(w, "admin", "POST", A + "forget", {"ref": HR_REF, "reason": "legal"})
    assert (
        r.status_code == 200 and r.json()["vaults"] == ["hr"] and sum(r.json()["removed"].values())
    )
    assert not leaks(r.text)
    audit.flush(w.root)
    meta = [x["meta"] for x in audit.rows(w.root, {}, 0, 50) if x["action"] == "forget.page"]
    assert meta and all(m["reason"] == "legal" for m in meta)
    assert call(w, "a", "GET", f"/api/team/read?ref={HR_REF}").status_code == 404


# ---- license and settings ---------------------------------------------------------------------------


def test_license_state_and_install(w, monkeypatch):
    s = call(w, "admin", "GET", A + "license").json()
    assert (s["mode"], s["seats"], s["used"]) == ("evaluation", 5, 3)
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(license, "trusted_keys", lambda: {"k-test": pub})
    bad = call(w, "admin", "POST", A + "license", {"key": f"KFB1.{ECHO}.x"})
    assert bad.status_code == 400 and bad.json()["error"] == "bad_key" and ECHO not in bad.text
    team = license.setting(w.root, "team_id") or ""
    license.set_setting(w.root, "team_id", team := team or "t-web")
    key = license.sign(
        {
            "v": 1,
            "kid": "k-test",
            "firm": "Acme Ltd",
            "team": team,
            "seats": 25,
            "issued": "2026-12-01",
            "expires": "2099-12-31",
            "plan": "business",
        },
        priv,
    )
    ok = call(w, "admin", "POST", A + "license", {"key": key})
    assert ok.status_code == 200 and ok.json()["mode"] == "licensed" and ok.json()["seats"] == 25
    me = call(w, "a", "GET", "/api/team/me").json()["license"]
    assert (me["mode"], me["firm"]) == ("licensed", "Acme Ltd") and me["until"] == "2099-12-31"


def test_settings_are_read_only_facts(w, monkeypatch):
    monkeypatch.setattr(fde, "status", lambda p: fde.Status("on", "BitLocker XTS-AES 256", "x"))
    s = call(w, "admin", "GET", A + "settings").json()
    assert s["disk"] == {"state": "on", "method": "BitLocker XTS-AES 256"}
    assert s["zero_egress"] is True and s["oidc"] == [] and s["tls"]["mode"] == "generated"
    assert call(w, "admin", "POST", A + "settings").status_code == 405


# ---- nothing here is a page ---------------------------------------------------------------------------


def test_no_admin_answer_holds_a_canary(w, monkeypatch):
    monkeypatch.setattr(fde, "status", lambda p: fde.Status("unknown", "", ""))
    text = ""
    for path in GETS:
        text += call(w, "admin", "GET", A + path).text
    assert not leaks(text)
    assert web_auth.COOKIE not in text and CANARIES["hr_title"] not in text
