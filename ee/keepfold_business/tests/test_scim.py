"""R22: SCIM 2.0 provisioning (`/scim/v2/*`, scim.py) over the gate world (members a and b, an
admin, an `hr` space), with the request shapes Entra ID and Okta send."""

from __future__ import annotations

import json
import secrets
import sqlite3
from types import SimpleNamespace

import pytest
from gate_kit import Mcp, build_world, web_login
from hypothesis import given, settings
from hypothesis import strategies as hst
from keepfold_business import audit, exports, policy, scim, tokens
from keepfold_business.cli import app as cli_app
from keepfold_business.store import Store
from typer.testing import CliRunner

PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
USER = scim.S_USER
GROUP = scim.S_GROUP


@pytest.fixture
def s(team_root, team_cfg, https_app):
    w = build_world(team_root, team_cfg, https_app)
    tid, raw = scim.issue(w.store, "idp", by="cli")
    return SimpleNamespace(
        w=w,
        root=team_root,
        st=w.store,
        client=w.client,
        tid=tid,
        raw=raw,
        ids=w.ids,
        member=w.tokens,
    )


def call(s, method, path, body=None, *, token=None, **kw):
    h = {"Authorization": f"Bearer {token or s.raw}", "Content-Type": "application/scim+json"}
    return s.client.request(
        method,
        f"/scim/v2{path}",
        headers=h,
        content=None if body is None else json.dumps(body),
        **kw,
    )


def patch(s, path, ops):
    return call(s, "PATCH", path, {"schemas": [PATCH], "Operations": ops})


def make_user(s, email="new@firm.test", **more):
    r = call(s, "POST", "/Users", {"schemas": [USER], "userName": email, "active": True, **more})
    assert r.status_code == 201, r.text
    return r.json()


def make_group(s, name="Eng", members=(), **more):
    r = call(
        s,
        "POST",
        "/Groups",
        {
            "schemas": [GROUP],
            "displayName": name,
            **more,
            "members": [{"value": m} for m in members],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def actions(s, action):
    audit.flush(s.root)
    return [r for r in audit.rows(s.root, {}, 0, 1000) if r["action"] == action]


def is_error(r, status, scim_type=None):
    j = r.json()
    assert r.status_code == status and r.headers["content-type"].startswith(scim.MEDIA)
    assert j["schemas"] == [scim.S_ERROR] and j["status"] == str(status), j
    assert j.get("scimType") == scim_type, j
    return j


# ---- auth -----------


def test_no_token_bad_token_revoked_expired_killed_and_member_tokens_are_401(s):
    fake = "kfs_" + secrets.token_urlsafe(32)
    revoked_id, revoked = scim.issue(s.st, "old", by="cli")
    assert scim.revoke(s.st, revoked_id, by="cli")
    expired_id, expired = scim.issue(s.st, "exp", by="cli")
    with sqlite3.connect(s.st.path) as con:
        con.execute(
            "UPDATE scim_tokens SET expires_at='2020-01-01T00:00:00Z' WHERE id=?", (expired_id,)
        )
    assert call(s, "GET", "/Users").status_code == 200  # control: the live token works
    bad = {
        "none": None,
        "garbage": "x",
        "unknown": fake,
        "revoked": revoked,
        "expired": expired,
        "member": s.member["a"],
        "admin member": s.member["admin"],
    }
    for name, tok in bad.items():
        h = {} if tok is None else {"Authorization": f"Bearer {tok}"}
        r = s.client.get("/scim/v2/Users", headers=h)
        is_error(r, 401)
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert tok is None or tok not in r.text, name
    tokens.kill(s.st, True, "cli")
    is_error(call(s, "GET", "/Users"), 401)  # the kill switch refuses it too
    tokens.kill(s.st, False, "cli")
    assert call(s, "GET", "/Users").status_code == 200


def test_a_scim_token_works_nowhere_else(s):
    raw = s.raw
    h = {"Authorization": f"Bearer {raw}"}
    assert s.client.post("/mcp", headers=h, content="{}").status_code == 401
    assert Mcp(s.client, raw).init().status == 401
    for path in (
        "/api/v1/me",
        "/api/v1/find?q=x",
        "/api/team/spaces",
        "/api/team/tokens",
        "/api/team/admin/users",
        "/api/team/admin/scim/tokens",
        "/api/team/hook",
    ):
        assert s.client.get(path, headers=h).status_code in (401, 403, 404, 405), path
    r = s.client.post("/api/v1/tools/keepfold_find", headers=h, json={"query": "x"})
    assert r.status_code == 401
    assert tokens.TOKEN_RE.match(raw) is None  # not even shaped like a member token
    with pytest.raises(tokens.Denied):
        tokens.verify(s.st, raw)
    # and the other way round: a member token is no SCIM token (checked above), a SCIM id is no row
    assert s.st.tokens_list() and all(t["id"] != s.tid for t in s.st.tokens_list())


def test_the_token_is_checked_before_the_body_is_read(s):
    r = s.client.post(
        "/scim/v2/Users", content=b"{not json", headers={"Content-Type": "application/scim+json"}
    )
    is_error(r, 401)


def test_auth_failures_are_audited_without_the_token(s):
    s.client.get("/scim/v2/Users", headers={"Authorization": "Bearer kfs_" + "x" * 43})
    recs = [r for r in actions(s, "auth.fail") if r["via"] == "scim"]
    assert recs and recs[0]["meta"] == {"code": "auth"}
    assert "x" * 43 not in json.dumps(recs)


def test_rate_limit_trips_with_retry_after(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(scim, "RATE_PER_MIN", 3)
    w = build_world(team_root, team_cfg, https_app)
    _, raw = scim.issue(w.store, "idp", by="cli")
    h = {"Authorization": f"Bearer {raw}"}
    codes = [w.client.get("/scim/v2/Users", headers=h) for _ in range(5)]
    assert [r.status_code for r in codes] == [200, 200, 200, 429, 429]
    is_error(codes[3], 429)
    assert codes[3].headers["retry-after"] == "60"
    assert (
        w.client.get("/api/v1/me", headers={"Authorization": f"Bearer {w.tokens['a']}"}).status_code
        == 200
    )  # the limit is the SCIM token's own


def test_body_cap_is_413(s, team_cfg):
    r = call(
        s,
        "POST",
        "/Users",
        {"userName": "x@firm.test", "displayName": "y" * (team_cfg.max_body_bytes + 10)},
    )
    assert r.status_code == 413


def test_static_documents_say_what_is_supported(s):
    spc = call(s, "GET", "/ServiceProviderConfig").json()
    assert spc["patch"]["supported"] and spc["filter"] == {"supported": True, "maxResults": 200}
    for off in ("bulk", "changePassword", "sort", "etag"):
        assert spc[off]["supported"] is False
    rts = call(s, "GET", "/ResourceTypes").json()
    assert {r["name"] for r in rts["Resources"]} == {"User", "Group"}
    assert {r["id"] for r in call(s, "GET", "/Schemas").json()["Resources"]} == {USER, GROUP}
    r = call(s, "GET", "/ServiceProviderConfig")
    assert r.headers["content-type"].startswith(scim.MEDIA)
    is_error(call(s, "POST", "/Bulk", {}), 501)


# ---- Entra ID -----------

ENTRA_USER = {
    "schemas": [USER, "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"],
    "externalId": "00000000-aaaa-bbbb-cccc-111111111111",
    "userName": "Ann.Lee@Firm.test",
    "active": True,
    "displayName": "Ann Lee",
    "meta": {"resourceType": "User"},
    "name": {"familyName": "Lee", "givenName": "Ann"},
    "emails": [{"primary": True, "type": "work", "value": "Ann.Lee@Firm.test"}],
    "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User": {"department": "Eng"},
    "roles": [{"value": "admin"}],
}


def test_entra_flow_user_and_group_lifecycle(s):
    # Entra first asks whether the user exists, by userName
    r = call(s, "GET", '/Users?filter=userName eq "Ann.Lee@Firm.test"')
    assert r.status_code == 200 and r.json()["totalResults"] == 0
    assert r.json()["schemas"] == [scim.S_LIST]
    u = call(s, "POST", "/Users", ENTRA_USER)
    doc = u.json()
    assert u.status_code == 201 and u.headers["location"].endswith(f"/scim/v2/Users/{doc['id']}")
    uid = doc["id"]
    row = s.st.users_get(uid)
    assert row["email"] == "ann.lee@firm.test" and row["role"] == "member"  # `roles` is ignored
    assert row["name"] == "Ann Lee" and row["external_id"] == ENTRA_USER["externalId"]
    assert row["status"] == "invited"  # a seat is taken at their first sign-in
    assert doc["userName"] == "ann.lee@firm.test" and doc["active"] is True
    assert doc["meta"]["resourceType"] == "User" and doc["externalId"] == ENTRA_USER["externalId"]
    got = call(s, "GET", '/Users?filter=userName eq "ann.lee@firm.test"').json()
    assert got["totalResults"] == 1 and got["Resources"][0]["id"] == uid
    assert (
        call(s, "GET", f'/Users?filter=externalId eq "{ENTRA_USER["externalId"]}"').json()[
            "totalResults"
        ]
        == 1
    )
    # Entra: Replace with a capital op and the string "False"
    r = patch(s, f"/Users/{uid}", [{"op": "Replace", "path": "active", "value": "False"}])
    assert r.status_code == 200 and r.json()["active"] is False
    assert s.st.users_get(uid)["status"] == "disabled"
    r = patch(s, f"/Users/{uid}", [{"op": "Replace", "path": "active", "value": "True"}])
    assert r.json()["active"] is True and s.st.users_get(uid)["status"] == "active"
    # Entra's attribute mappings
    r = patch(
        s,
        f"/Users/{uid}",
        [
            {"op": "Replace", "path": "displayName", "value": "Ann Q Lee"},
            {"op": "Replace", "path": "name.givenName", "value": "Annie"},
            {"op": "Replace", "path": 'emails[type eq "work"].value', "value": "annie@firm.test"},
            {"op": "Remove", "path": "externalId"},
        ],
    )
    assert r.status_code == 200
    row = s.st.users_get(uid)
    assert row["email"] == "annie@firm.test" and row["name"] == "Annie Lee"
    assert row["external_id"] is None
    # a group with members, then add, then remove, then delete
    b = make_user(s, "bob@firm.test")["id"]
    g = make_group(s, "Entra Eng", [uid], externalId="entra-g-1")
    gid = g["id"]
    assert g["externalId"] == "entra-g-1" and [m["value"] for m in g["members"]] == [uid]
    r = patch(s, f"/Groups/{gid}", [{"op": "Add", "path": "members", "value": [{"value": b}]}])
    assert r.status_code == 200 and {m["value"] for m in r.json()["members"]} == {uid, b}
    r = patch(s, f"/Groups/{gid}", [{"op": "Remove", "path": "members", "value": [{"value": uid}]}])
    assert [m["value"] for m in r.json()["members"]] == [b]
    r = patch(s, f"/Groups/{gid}", [{"op": "Replace", "path": "displayName", "value": "Eng 2"}])
    assert r.json()["displayName"] == "Eng 2"
    assert call(s, "DELETE", f"/Groups/{gid}").status_code == 204
    assert call(s, "GET", f"/Groups/{gid}").status_code == 404
    assert s.st.groups_get(gid) is None
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204
    assert s.st.users_get(uid)["status"] == "disabled"


# ---- Okta -----------


def test_okta_flow_path_less_ops_and_group_pushes(s):
    r = call(s, "GET", '/Users?filter=userName eq "kim@firm.test"&startIndex=1&count=100')
    assert r.json()["totalResults"] == 0
    u = call(
        s,
        "POST",
        "/Users",
        {
            "schemas": [USER],
            "userName": "kim@firm.test",
            "name": {"givenName": "Kim", "familyName": "Ode"},
            "emails": [{"primary": True, "value": "kim@firm.test", "type": "work"}],
            "active": True,
        },
    )
    assert u.status_code == 201
    uid = u.json()["id"]
    assert s.st.users_get(uid)["name"] == "Kim Ode"
    # Okta: a path-less replace whose value is an object
    r = patch(s, f"/Users/{uid}", [{"op": "replace", "value": {"active": False}}])
    assert r.json()["active"] is False
    r = patch(
        s,
        f"/Users/{uid}",
        [
            {
                "op": "replace",
                "value": {"active": True, "displayName": "Kim O", "name": {"familyName": "Oda"}},
            }
        ],
    )
    row = s.st.users_get(uid)
    assert r.status_code == 200 and row["status"] == "active" and row["name"] == "Kim Oda"
    # Okta PUT replaces what it sends
    r = call(
        s,
        "PUT",
        f"/Users/{uid}",
        {
            "schemas": [USER],
            "id": uid,
            "userName": "kim@firm.test",
            "displayName": "Kimmy",
            "active": True,
            "externalId": "okta-1",
        },
    )
    assert r.status_code == 200 and s.st.users_get(uid)["name"] == "Kimmy"
    assert s.st.users_get(uid)["external_id"] == "okta-1"
    # a group push: create with members, PUT it, drop one member with a filter path
    other = make_user(s, "lee@firm.test")["id"]
    g = make_group(s, "Okta Eng", [uid, other])
    assert g["externalId"] == g["id"]  # none sent: its own id
    r = patch(s, f"/Groups/{g['id']}", [{"op": "remove", "path": f'members[value eq "{other}"]'}])
    assert [m["value"] for m in r.json()["members"]] == [uid]
    r = call(
        s,
        "PUT",
        f"/Groups/{g['id']}",
        {
            "schemas": [GROUP],
            "id": g["id"],
            "displayName": "Okta Eng 2",
            "members": [{"value": other}],
        },
    )
    assert r.status_code == 200 and [m["value"] for m in r.json()["members"]] == [other]
    assert call(s, "GET", "/Users?count=0").json()["Resources"] == []
    assert call(s, "GET", "/Users?startIndex=2&count=1").json()["itemsPerPage"] == 1
    assert call(s, "DELETE", f"/Groups/{g['id']}").status_code == 204


# ---- users: errors, ownership -----------


def test_conflicts_mutability_and_bad_values(s):
    make_user(s, "dup@firm.test")
    j = is_error(
        call(s, "POST", "/Users", {"schemas": [USER], "userName": "DUP@firm.test"}),
        409,
        "uniqueness",
    )
    assert "dup@" not in json.dumps(j).lower()
    uid = make_user(s, "other@firm.test")["id"]
    is_error(
        patch(s, f"/Users/{uid}", [{"op": "replace", "path": "id", "value": "u-x"}]),
        400,
        "mutability",
    )
    is_error(
        patch(s, f"/Users/{uid}", [{"op": "replace", "path": "meta", "value": {}}]),
        400,
        "mutability",
    )
    is_error(
        call(s, "PUT", f"/Users/{uid}", {"userName": "other@firm.test", "id": "u-" + "0" * 26}),
        400,
        "mutability",
    )
    is_error(
        patch(
            s, f"/Users/{uid}", [{"op": "replace", "path": "userName", "value": "dup@firm.test"}]
        ),
        409,
        "uniqueness",
    )
    for ops, kind in (
        ([{"op": "replace", "path": "roles", "value": "admin"}], "noTarget"),
        ([{"op": "replace", "path": "role", "value": "admin"}], "noTarget"),
        ([{"op": "replace", "path": "evil<script>[", "value": "x"}], "invalidPath"),
        ([{"op": "replace", "path": "active", "value": "maybe"}], "invalidValue"),
        ([{"op": "replace", "path": "userName", "value": "no-at-sign"}], "invalidValue"),
        ([{"op": "replace", "path": "displayName", "value": "x" * 300}], "invalidValue"),
        ([{"op": "remove", "path": "userName"}], "mutability"),
        ([{"op": "explode", "path": "active"}], "invalidSyntax"),
        ([], "invalidSyntax"),
        ([{"op": "add"}] * 101, "tooMany"),
    ):
        j = is_error(patch(s, f"/Users/{uid}", ops), 400, kind)
        assert "evil" not in json.dumps(j) and "admin" not in j["detail"]
    is_error(call(s, "POST", "/Users", {"schemas": [USER]}), 400, "invalidValue")
    assert s.st.users_get(uid)["role"] == "member"  # nothing above changed anything
    is_error(call(s, "GET", "/Users/not-an-id"), 404)
    is_error(call(s, "GET", "/Users/u-" + "0" * 26), 404)
    r = s.client.post(
        "/scim/v2/Users", content=b"[1]", headers={"Authorization": f"Bearer {s.raw}"}
    )
    is_error(r, 400, "invalidSyntax")


def test_scim_never_sets_or_changes_a_role(s):
    uid = s.ids["a"]
    call(
        s,
        "PUT",
        f"/Users/{uid}",
        {"userName": "a@firm.test", "roles": [{"value": "admin"}], "role": "admin"},
    )
    patch(s, f"/Users/{uid}", [{"op": "replace", "value": {"displayName": "Al"}}])
    assert s.st.users_get(uid)["role"] == "member"
    assert call(s, "POST", "/Users", {"userName": "r@firm.test", "roles": ["admin"]}).json()["id"]
    assert s.st.users_by_email("r@firm.test")["role"] == "member"


def test_every_error_is_scim_shaped_and_never_holds_the_token(s):
    reqs = [
        ("GET", "/Users/zzz", None),
        ("POST", "/Users", {}),
        ("PATCH", "/Users/zzz", {}),
        ("GET", "/Users?filter=bad", None),
        ("GET", "/Groups?startIndex=x", None),
        ("PUT", "/Groups/zzz", {}),
        ("DELETE", "/Users/zzz", None),
    ]
    for method, path, body in reqs:
        r = call(s, method, path, body)
        assert r.json()["schemas"] == [scim.S_ERROR] and s.raw not in r.text, (method, path)


# ---- deprovisioning -----------


def deprovision_checks(s, uid, token):
    row = s.st.users_get(uid)
    assert row["status"] == "disabled"
    assert Mcp(s.client, token).init().status == 401  # the old token is dead
    assert (
        s.client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    )
    assert all(t["revoked_at"] for t in s.st.tokens_list(uid))
    assert (s.root / "users" / uid).is_dir()  # the personal space is never removed
    zips = [z for z in exports.listing(s.root) if z.parent.name.startswith(f"personal-{uid}-")]
    assert len(zips) == 1
    [rec] = actions(s, "scim.user.deprovision")
    assert rec["meta"]["export"] is True and rec["meta"]["tokens"] >= 1
    assert rec["meta"]["user"] == uid and rec["actor"] == s.tid and rec["via"] == "scim"


def test_delete_deprovisions_without_erasing(s):
    uid, tok = s.ids["a"], s.member["a"]
    assert Mcp(s.client, tok).init().status == 200  # control: the token works first
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204
    deprovision_checks(s, uid, tok)
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204  # again: nothing more happens
    assert len(actions(s, "scim.user.deprovision")) == 1
    assert call(s, "GET", f"/Users/{uid}").json()["active"] is False  # still there, inactive


def test_active_false_deprovisions_and_active_true_reenables_but_tokens_stay_revoked(s):
    uid, tok = s.ids["a"], s.member["a"]
    r = patch(s, f"/Users/{uid}", [{"op": "replace", "path": "active", "value": False}])
    assert r.status_code == 200 and r.json()["active"] is False
    deprovision_checks(s, uid, tok)
    r = patch(s, f"/Users/{uid}", [{"op": "Replace", "path": "active", "value": "True"}])
    assert r.json()["active"] is True and s.st.users_get(uid)["status"] == "active"
    assert Mcp(s.client, tok).init().status == 401  # tokens stay revoked
    assert len(actions(s, "scim.user.reactivate")) == 1
    web_login(s.w, "a")  # but the person can sign in again and make a new token
    new_id, new = tokens.issue(s.st, uid, "again", by=uid)
    assert Mcp(s.client, new).init().status == 200


def test_recreating_a_deprovisioned_email_reactivates_the_same_id(s):
    uid = s.ids["b"]
    call(s, "DELETE", f"/Users/{uid}")
    r = call(
        s,
        "POST",
        "/Users",
        {
            "schemas": [USER],
            "userName": "B@firm.test",
            "active": True,
            "externalId": "ext-b",
            "displayName": "Bobby",
        },
    )
    assert r.status_code == 201 and r.json()["id"] == uid
    row = s.st.users_get(uid)
    assert row["status"] == "active" and row["external_id"] == "ext-b" and row["name"] == "Bobby"
    assert row["disabled_by"] is None
    assert len([u for u in s.st.users_list() if u["email"] == "b@firm.test"]) == 1


def _admin_status(s, uid: str, status: str):
    web_login(s.w, "admin")
    web = s.w.web["admin"]
    return s.client.post(
        "/api/team/admin/users/status",
        headers={
            "X-Keepfold-CSRF": web["csrf"],
            "Origin": "https://team.test",
            "Content-Type": "application/json",
        },
        cookies={"kf_session": web["cookie"]},
        json={"id": uid, "status": status},
    )


def test_admin_disabled_user_cannot_be_reenabled_by_scim_patch(s):
    uid = s.ids["a"]
    assert _admin_status(s, uid, "disabled").status_code == 200
    assert s.st.users_get(uid)["disabled_by"] == "admin"
    r = patch(
        s,
        f"/Users/{uid}",
        [
            {"op": "replace", "path": "displayName", "value": "Renamed"},
            {"op": "replace", "path": "active", "value": True},
        ],
    )
    err = is_error(r, 409)
    assert "admin" in err["detail"].lower()
    row = s.st.users_get(uid)
    assert row["status"] == "disabled" and row["disabled_by"] == "admin"
    assert row["name"] == "Alice"  # nothing changed when the reactivation was refused
    [rec] = actions(s, "scim.user.reactivate")
    assert rec["result"] == "refused" and rec["actor"] == s.tid and rec["via"] == "scim"
    assert rec["meta"] == {"user": uid}
    text = json.dumps(rec)
    assert "a@firm.test" not in text and "Alice" not in text and "Renamed" not in text


def test_admin_disabled_user_cannot_be_reenabled_by_scim_post_or_put(s):
    uid = s.ids["b"]
    assert _admin_status(s, uid, "disabled").status_code == 200
    r_post = call(
        s,
        "POST",
        "/Users",
        {
            "schemas": [USER],
            "userName": "b@firm.test",
            "active": True,
            "externalId": "ext-b",
            "displayName": "New Bob",
        },
    )
    assert "admin" in is_error(r_post, 409)["detail"].lower()
    r_put = call(
        s,
        "PUT",
        f"/Users/{uid}",
        {
            "schemas": [USER],
            "userName": "b@firm.test",
            "active": True,
            "externalId": "ext-b",
            "displayName": "New Bob",
        },
    )
    assert "admin" in is_error(r_put, 409)["detail"].lower()
    row = s.st.users_get(uid)
    assert row["status"] == "disabled" and row["disabled_by"] == "admin"
    assert row["name"] == "Bob" and row["external_id"] is None
    recs = actions(s, "scim.user.reactivate")
    assert len(recs) == 2
    assert all(x["result"] == "refused" and x["meta"] == {"user": uid} for x in recs)
    assert all("b@firm.test" not in json.dumps(x) and "Bob" not in json.dumps(x) for x in recs)


def test_scim_deprovisioned_user_reenabled_by_scim_clears_disabled_by(s):
    uid = s.ids["a"]
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204
    assert s.st.users_get(uid)["disabled_by"] == "scim"
    r = patch(s, f"/Users/{uid}", [{"op": "replace", "path": "active", "value": True}])
    assert r.status_code == 200 and r.json()["active"] is True
    row = s.st.users_get(uid)
    assert row["status"] == "active" and row["disabled_by"] is None and row["disabled_at"] is None


def test_admin_reenable_of_scim_disabled_user_works_and_clears_disabled_by(s):
    uid = s.ids["a"]
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204
    assert s.st.users_get(uid)["disabled_by"] == "scim"
    assert _admin_status(s, uid, "active").status_code == 200
    row = s.st.users_get(uid)
    assert row["status"] == "active" and row["disabled_by"] is None and row["disabled_at"] is None


def test_the_last_admin_is_never_deprovisioned_through_scim(s):
    admin = s.ids["admin"]
    is_error(call(s, "DELETE", f"/Users/{admin}"), 403)
    is_error(
        patch(s, f"/Users/{admin}", [{"op": "replace", "path": "active", "value": False}]), 403
    )
    assert s.st.users_get(admin)["status"] == "active" and s.st.tokens_list(admin, live=True)


def test_deprovisioning_a_person_who_never_signed_in_has_no_export(s):
    uid = make_user(s, "fresh@firm.test")["id"]
    assert call(s, "DELETE", f"/Users/{uid}").status_code == 204
    [rec] = actions(s, "scim.user.deprovision")
    assert rec["meta"]["export"] is False and s.st.users_get(uid)["status"] == "disabled"


# ---- groups -----------


def test_scim_sees_only_its_own_groups(s):
    local = s.st.groups_add("Local team", "cli")
    oidc = s.st.groups_add("Mapped team", "cli", "https://idp.firm.test", "mapped-1")
    mine = make_group(s, "Scim team")["id"]
    listed = {g["id"] for g in call(s, "GET", "/Groups").json()["Resources"]}
    assert listed == {mine}
    for gid in (local, oidc):
        is_error(call(s, "GET", f"/Groups/{gid}"), 404)
        is_error(
            patch(
                s,
                f"/Groups/{gid}",
                [{"op": "add", "path": "members", "value": [{"value": s.ids["a"]}]}],
            ),
            404,
        )
        is_error(call(s, "PUT", f"/Groups/{gid}", {"displayName": "x"}), 404)
        is_error(call(s, "DELETE", f"/Groups/{gid}"), 404)
        assert s.st.groups_get(gid) and s.st.groups_get(gid)["name"] != "x"
    assert call(s, "GET", '/Groups?filter=displayName eq "Local team"').json()["totalResults"] == 0
    assert call(s, "GET", f'/Groups?filter=id eq "{local}"').json()["totalResults"] == 0
    assert s.st.groups_get(local)["source"] == "local" and s.st.groups_get(mine)["source"] == "scim"


def test_membership_changes_reach_the_members_next_view(s):
    a = s.ids["a"]
    s.st.spaces_add("lab", "Lab")  # no grant to `a` yet
    gid = make_group(s, "Lab people")["id"]
    s.st.grants_add("lab", gid, "read", "cli")

    def reads() -> bool:
        return "lab" in policy.view_for(s.root, kit_principal(a)).read

    assert not reads()
    patch(s, f"/Groups/{gid}", [{"op": "add", "path": "members", "value": [{"value": a}]}])
    assert reads()
    patch(s, f"/Groups/{gid}", [{"op": "remove", "path": f'members[value eq "{a}"]'}])
    assert not reads()
    call(s, "PUT", f"/Groups/{gid}", {"displayName": "Lab people", "members": [{"value": a}]})
    assert reads()
    assert call(s, "DELETE", f"/Groups/{gid}").status_code == 204
    assert not reads()  # the group's grants went with it


def kit_principal(uid):
    return policy.Principal(uid, "mcp", None, "t")


def test_group_filters_externalid_default_and_excluded_members(s):
    g = make_group(s, "Ops", [s.ids["a"]], externalId="ops-ext")
    h = make_group(s, "Dev", [])
    assert h["externalId"] == h["id"]
    assert call(s, "GET", '/Groups?filter=externalId eq "ops-ext"').json()["totalResults"] == 1
    assert call(s, "GET", '/Groups?filter=displayName eq "OPS"').json()["totalResults"] == 1
    r = call(s, "GET", "/Groups?excludedAttributes=members").json()
    assert r["totalResults"] == 2 and all("members" not in x for x in r["Resources"])
    assert "members" not in call(s, "GET", f"/Groups/{g['id']}?excludedAttributes=members").json()
    assert "members" in call(s, "GET", f"/Groups/{g['id']}").json()
    is_error(call(s, "POST", "/Groups", {"displayName": "Ops"}), 409, "uniqueness")
    is_error(
        call(s, "POST", "/Groups", {"displayName": "New", "externalId": "ops-ext"}),
        409,
        "uniqueness",
    )
    s.st.groups_add("Local team", "cli")  # a local group's name is taken too
    is_error(call(s, "POST", "/Groups", {"displayName": "Local team"}), 409, "uniqueness")
    is_error(call(s, "POST", "/Groups", {}), 400, "invalidValue")


def test_group_member_checks_and_the_1000_cap(s):
    gid = make_group(s, "Cap")["id"]
    many = [{"value": f"u-{i:026x}"} for i in range(1001)]
    is_error(
        patch(s, f"/Groups/{gid}", [{"op": "add", "path": "members", "value": many}]),
        400,
        "tooMany",
    )
    is_error(
        patch(
            s,
            f"/Groups/{gid}",
            [
                {"op": "add", "path": "members", "value": many[:600]},
                {"op": "add", "path": "members", "value": many[600:1001]},
            ],
        ),
        400,
        "tooMany",
    )
    is_error(
        patch(
            s,
            f"/Groups/{gid}",
            [{"op": "add", "path": "members", "value": [{"value": "u-" + "0" * 26}]}],
        ),
        400,
        "invalidValue",
    )  # not a known user: and nothing changed
    is_error(
        patch(
            s,
            f"/Groups/{gid}",
            [{"op": "add", "path": "members", "value": [{"value": "not-an-id"}]}],
        ),
        400,
        "invalidValue",
    )
    is_error(
        patch(s, f"/Groups/{gid}", [{"op": "replace", "path": "id", "value": "g-x"}]),
        400,
        "mutability",
    )
    assert next(g for g in s.st.groups_list() if g["id"] == gid)["members"] == 0


# ---- the filter -----------


def test_filters_are_case_insensitive_for_username_and_injection_proof(s):
    ann = make_user(s, "ann@firm.test")["id"]
    for f in ('userName eq "ANN@firm.test"', 'USERNAME EQ "ann@FIRM.test"', f'id eq "{ann}"'):
        got = call(s, "GET", "/Users", params={"filter": f}).json()
        assert got["totalResults"] == 1 and got["Resources"][0]["id"] == ann, f
    for evil in (
        'x" or userName pr or "y',
        "' OR 1=1 --",
        "a%",
        "%",
        "_nn@firm.test",
        "ann@firm.test'; DROP TABLE users; --",
        "ann@firm.test\\",
        "*",
    ):
        f = 'userName eq "' + evil.replace("\\", "\\\\").replace('"', '\\"') + '"'
        r = call(s, "GET", "/Users", params={"filter": f})
        assert r.status_code == 200 and r.json()["totalResults"] == 0, evil
    for bad in (
        'userName eq "ann@firm.test" or userName eq "x"',
        'userName co "a"',
        "userName eq ann@firm.test",
        'emails[type eq "work"]',
        "active eq true",
        'userName eq "a" and active eq true',
        'userName eq "a\\q"',
        "userName eq 'a'",
        'roles eq "admin"',
        'name.givenName eq "a"',
        '(userName eq "a")',
    ):
        is_error(call(s, "GET", "/Users", params={"filter": bad}), 400, "invalidFilter")
    assert s.st.users_get(ann)  # the table is intact


@settings(max_examples=300, deadline=None)
@given(hst.text(max_size=300))
def test_property_anything_outside_the_grammar_is_invalid_filter_and_never_raises(text):
    try:
        attr, val = scim.parse_filter(text, scim.USER_ATTRS)
    except scim.ScimError as e:
        assert e.status == 400 and e.scim_type == "invalidFilter"
        return
    assert attr in scim.USER_ATTRS and isinstance(val, str)
    assert text.strip().lower().startswith(attr)  # it really was `attr eq "..."`


@settings(max_examples=300, deadline=None)
@given(
    hst.text(alphabet=hst.characters(blacklist_categories=("Cc", "Cs")), max_size=200),
    hst.sampled_from(["userName", "USERNAME", "externalId", "displayName", "id"]),
    hst.sampled_from(["eq", "EQ", "Eq"]),
)
def test_property_a_filter_in_the_grammar_round_trips(value, attr, op):
    quoted = value.replace("\\", "\\\\").replace('"', '\\"')
    assert scim.parse_filter(f'{attr} {op} "{quoted}"', scim.USER_ATTRS) == (attr.lower(), value)


# ---- the token tools -----------


def test_scim_cli_issue_list_revoke(s):
    run = lambda *a: CliRunner().invoke(cli_app, [*a, "--root", str(s.root)])  # noqa: E731
    r = run("scim", "token", "new", "--label", "entra")
    assert r.exit_code == 0, r.output
    raw = next(x for x in r.output.split() if x.startswith("kfs_"))
    tid = next(x for x in r.output.split() if x.startswith("s-"))
    assert call(s, "GET", "/Users", token=raw).status_code == 200
    assert (
        "entra" in run("scim", "token", "list").output
        and raw not in run("scim", "token", "list").output
    )
    assert run("scim", "token", "revoke", tid).exit_code == 0
    assert call(s, "GET", "/Users", token=raw).status_code == 401
    assert run("scim", "token", "revoke", tid).exit_code == 1  # already revoked
    assert run("scim", "token", "new", "--label", "bad label!").exit_code == 1
    assert run("scim", "token", "new", "--days", "0").exit_code == 1
    assert [r["meta"]["token"] for r in actions(s, "scim.token.issue")]
    assert actions(s, "scim.token.revoke")[0]["meta"] == {"token": tid}
    # the member `token list` never shows it, and `token revoke --all` leaves it alone
    assert tid not in run("token", "list").output
    _, other = scim.issue(s.st, "keep", by="cli")
    run("token", "revoke", "--all")
    assert call(s, "GET", "/Users", token=other).status_code == 200


def test_the_admin_routes_issue_list_and_revoke(s):
    web_login(s.w, "admin")
    web = s.w.web["admin"]
    h = {
        "X-Keepfold-CSRF": web["csrf"],
        "Origin": "https://team.test",
        "Content-Type": "application/json",
    }
    ck = {"kf_session": web["cookie"]}
    post = lambda p, **j: s.client.post(  # noqa: E731
        f"/api/team/admin/scim/{p}",
        headers=h,
        cookies=ck,
        json=j,
    )
    new = post("tokens/new", label="okta")
    assert new.status_code == 200 and new.json()["code"].startswith("kfs_")
    assert new.json()["url"].endswith("/scim/v2")
    listed = s.client.get("/api/team/admin/scim/tokens", cookies=ck).json()
    assert any(t["id"] == new.json()["id"] for t in listed["tokens"])
    assert new.json()["code"] not in json.dumps(listed)
    assert call(s, "GET", "/Users", token=new.json()["code"]).status_code == 200
    assert post("tokens/new").status_code == 400  # a label is needed
    assert post("tokens/revoke", id=new.json()["id"]).status_code == 200
    assert post("tokens/revoke", id=new.json()["id"]).status_code == 404
    assert call(s, "GET", "/Users", token=new.json()["code"]).status_code == 401
    # a member is refused; so is a request with no CSRF
    web_login(s.w, "a")
    wa = s.w.web["a"]
    assert s.client.post(
        "/api/team/admin/scim/tokens/new",
        headers={**h, "X-Keepfold-CSRF": wa["csrf"]},
        cookies={"kf_session": wa["cookie"]},
        json={"label": "x"},
    ).status_code in (401, 403)
    assert s.client.post(
        "/api/team/admin/scim/tokens/new",
        headers={**h, "X-Keepfold-CSRF": ""},
        cookies=ck,
        json={"label": "x"},
    ).status_code in (400, 403)
    assert [r["actor"] for r in actions(s, "scim.token.issue")][0] == s.ids["admin"]


# ---- audit and compatibility -----------


def test_every_scim_action_is_audited_with_ids_and_counts_only(s):
    uid = make_user(s, "aud@firm.test", displayName="Secret Name")["id"]
    patch(s, f"/Users/{uid}", [{"op": "replace", "path": "displayName", "value": "Other Name"}])
    gid = make_group(s, "Audit Group", [uid])["id"]
    patch(s, f"/Groups/{gid}", [{"op": "remove", "path": "members", "value": [{"value": uid}]}])
    call(s, "DELETE", f"/Groups/{gid}")
    call(s, "DELETE", f"/Users/{uid}")
    patch(s, f"/Users/{uid}", [{"op": "replace", "path": "active", "value": True}])
    for action in (
        "scim.token.issue",
        "scim.user.create",
        "scim.user.update",
        "scim.user.deprovision",
        "scim.user.reactivate",
        "scim.group.create",
        "scim.group.update",
        "scim.group.delete",
    ):
        recs = actions(s, action)
        assert recs, action
        text = json.dumps(recs)
        for private in ("Secret Name", "Other Name", "Audit Group", "aud@firm.test", s.raw):
            assert private not in text, (action, private)
        for r in recs:
            assert all(
                isinstance(v, bool | int | type(None)) or v[:2] in ("u-", "g-", "s-")
                for v in r["meta"].values()
            ), (action, r["meta"])
    assert audit.verify(s.root)["ok"]


def test_a_team_db_from_before_scim_opens_and_works(team_root):
    st = Store(team_root)  # make it, then take SCIM's parts away
    st.users_add("old@firm.test", "Old", "member")
    with sqlite3.connect(st.path) as con:
        con.execute("DROP TABLE scim_tokens")
        con.execute("DROP INDEX users_email")
        con.execute("ALTER TABLE users DROP COLUMN external_id")
        con.execute("CREATE UNIQUE INDEX users_email ON users(email) WHERE status != 'deleted'")
    from keepfold_business import store as storemod

    storemod._READY.discard(st.path)
    fresh = Store(team_root)
    assert fresh.users_by_email("old@firm.test")["external_id"] is None
    tid, raw = scim.issue(fresh, "idp", by="cli")
    assert scim.verify(fresh, raw)["id"] == tid
    assert fresh.users_update(fresh.users_by_email("old@firm.test")["id"], external_id="x")


def test_migrated_db_without_disabled_by_treats_null_disabled_as_admin(
    team_root, team_cfg, https_app
):
    from keepfold_business import server
    from keepfold_business import store as storemod

    st = Store(team_root)
    uid = st.users_add("legacy@firm.test", "Legacy", "member")
    st.users_set(uid, status="disabled")
    with sqlite3.connect(st.path) as con:
        con.execute("ALTER TABLE users DROP COLUMN disabled_by")
    storemod._READY.discard(st.path)
    fresh = Store(team_root)
    row = fresh.users_get(uid)
    assert "disabled_by" in row and row["disabled_by"] is None and row["status"] == "disabled"
    _, raw = scim.issue(fresh, "idp", by="cli")
    client = https_app(*server.collect(team_root, team_cfg))
    h = {"Authorization": f"Bearer {raw}", "Content-Type": "application/scim+json"}
    r = client.request(
        "PATCH",
        f"/scim/v2/Users/{uid}",
        headers=h,
        content=json.dumps(
            {
                "schemas": [PATCH],
                "Operations": [{"op": "replace", "path": "active", "value": True}],
            }
        ),
    )
    assert "admin" in is_error(r, 409)["detail"].lower()
    assert fresh.users_get(uid)["status"] == "disabled"
    assert fresh.users_get(uid)["disabled_by"] is None
    audit.flush(team_root)
    recs = [x for x in audit.rows(team_root, {}, 0, 1000) if x["action"] == "scim.user.reactivate"]
    assert len(recs) == 1 and recs[0]["result"] == "refused" and recs[0]["meta"] == {"user": uid}


def test_user_values_are_capped(s):
    is_error(call(s, "POST", "/Users", {"userName": "a" * 250 + "@x.test"}), 400, "invalidValue")
    is_error(
        call(s, "POST", "/Users", {"userName": "a@firm.test", "externalId": "e" * 257}),
        400,
        "invalidValue",
    )
    is_error(
        call(s, "POST", "/Users", {"userName": "a@firm.test", "displayName": "x\ny"}),
        400,
        "invalidValue",
    )
    is_error(call(s, "POST", "/Groups", {"displayName": "g" * 81}), 400, "invalidValue")
    assert s.st.users_by_email("a@firm.test") is not None  # a@firm.test was the world's own user
    assert len(s.st.users_list()) == 3
