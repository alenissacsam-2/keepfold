"""Share links (R25): off by default, one page read-only, every dead link the same plain 404 as an
unknown token, the token never stored, and the audit never holding a token or page text."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from gate_kit import CANARIES, HR_PAGE, HR_REF, build_world, plant, sign_in_both
from home_scan import system_users
from keepfold_business import audit, cascade, local_auth, policy, spaces, web_auth
from keepfold_business import store as storemod
from keepfold_business.store import Store
from webkit import call

OTHER_PAGE, OTHER_WORD = "hr-other-page", "otherpagecanaryquartz"
LINKS_PAGE = "hr-links-page"
SHARE = "/api/team/share"
POLICY = "/api/team/admin/share"


@pytest.fixture
def w(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    hr = spaces.space_root(w.root, "hr")
    plant(hr, OTHER_PAGE, "Other page", f"Never shared {OTHER_WORD}", "other")
    plant(
        hr,
        LINKS_PAGE,
        "Links page",
        "See [click](http://evil.test/x) ![pic](http://evil.test/i.png) <script>alert(1)</script>"
        " R&D <b>bold</b> https://evil.test/raw",
        "links",
    )
    spaces.refresh(w.root)
    return w


def turn_on(w, days=7):
    r = call(w, "admin", "POST", POLICY, {"on": True, "max_days": days})
    assert r.status_code == 200, r.text


def make(w, who="a", ref=HR_REF, **body):
    return call(w, who, "POST", SHARE, {"ref": ref, **body})


def link(w, who="a", ref=HR_REF, **body) -> dict:
    r = make(w, who, ref, **body)
    assert r.status_code == 200, r.text
    return r.json()


def opened(w, token):
    return w.client.get(f"/s/{token}")


def sql(w, query, *args):
    con = sqlite3.connect(storemod.db_path(w.root))
    try:
        con.execute(query, args)
        con.commit()
    finally:
        con.close()


def the_404(w):
    r = opened(w, "x" * 43)
    assert r.status_code == 404
    return r


# ---- policy ----------------------------------------------------------------------------------


def test_off_by_default_so_create_is_refused(w):
    assert call(w, "admin", "GET", POLICY).json() == {"on": False, "max_days": 7}
    r = make(w)
    assert r.status_code == 403 and Store(w.root).shares_list(w.ids["a"]) == []


def test_only_an_admin_sets_the_policy_and_the_longest_life_is_capped(w):
    assert call(w, "a", "POST", POLICY, {"on": True}).status_code == 403
    assert call(w, "a", "GET", POLICY).status_code == 403
    assert call(w, "admin", "POST", POLICY, {"on": True, "max_days": 31}).status_code == 400
    assert call(w, "admin", "POST", POLICY, {"on": "yes"}).status_code == 400
    turn_on(w, 30)
    assert call(w, "admin", "GET", POLICY).json() == {"on": True, "max_days": 30}


def test_the_switch_is_audited(w):
    turn_on(w)
    audit.flush(w.root)
    rec = audit.rows(w.root, {"action": "policy.set"})
    assert rec and rec[-1]["meta"]["share"] == "on"


# ---- create and open -------------------------------------------------------------------------


def test_create_then_open_shows_the_page_and_nothing_else(w):
    turn_on(w)
    got = link(w)
    assert len(got["token"]) >= 43 and got["path"] == f"/s/{got['token']}"
    r = opened(w, got["token"])
    assert r.status_code == 200 and CANARIES["hr_title"] in r.text and CANARIES["hr_body"] in r.text
    assert OTHER_WORD not in r.text and "text/html" in r.headers["content-type"]


def test_the_page_is_escaped_with_no_links_images_or_markup(w):
    turn_on(w)
    r = opened(w, link(w, ref=f"@hr/{LINKS_PAGE}")["token"])
    assert r.status_code == 200 and "R&amp;D" in r.text
    for bad in ("evil.test", "<script", "<img", "<a ", "<b>", "http"):
        assert bad not in r.text, bad
    assert "click" in r.text  # the link's words stay, the address goes


def test_the_open_carries_the_security_headers(w):
    turn_on(w)
    tok = link(w)["token"]
    for r in (opened(w, tok), the_404(w)):
        assert "default-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["cache-control"] == "no-store"


def test_one_cache_control_and_one_referrer_policy_whoever_sets_them(w, https_app):
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    turn_on(w)
    for r in (opened(w, link(w)["token"]), the_404(w)):
        assert r.headers.get_list("cache-control") == ["no-store"]
        assert r.headers.get_list("referrer-policy") == ["no-referrer"]
        assert len(r.headers.get_list("content-security-policy")) == 1
    own = {
        "Cache-Control": "private",
        "referrer-policy": "same-origin",
        "x-own": "1",
        "Content-Security-Policy": "default-src *",
        "X-Frame-Options": "ALLOWALL",
    }
    c = https_app(
        [
            Route("/own", lambda r: PlainTextResponse("x", headers=own)),
            Route("/plain", lambda r: PlainTextResponse("x")),
        ]
    )
    guard = c.get("/plain").headers
    r = c.get("/own")  # cache-control and referrer-policy stay as the route set them
    assert r.headers.get_list("cache-control") == ["private"]
    assert r.headers.get_list("referrer-policy") == ["same-origin"] and r.headers["x-own"] == "1"
    # a route can never loosen the CSP or the frame rule: the guard's values replace its own
    assert r.headers.get_list("content-security-policy") == [guard["content-security-policy"]]
    assert r.headers.get_list("x-frame-options") == ["DENY"]
    r = c.get("/plain")
    assert r.headers.get_list("cache-control") == ["no-store"]
    assert r.headers.get_list("referrer-policy") == ["no-referrer"]


def test_a_life_past_the_policy_maximum_is_refused(w):
    turn_on(w, 3)
    for days in (4, 0, -1, True, "2", 1.5):
        assert make(w, days=days).status_code == 400, days
    assert link(w, days=3)["expires_at"] > storemod.now()
    assert link(w)["expires_at"]  # no days: the maximum


def test_a_personal_page_is_never_shared(w):
    turn_on(w)
    for ref in ("a-private-idea", f"@{w.ids['a']}/a-private-idea", "@hr/", "nope"):
        assert make(w, ref=ref).status_code in (400, 404), ref
    assert Store(w.root).shares_list(w.ids["a"]) == []


def test_a_member_who_cannot_read_the_page_cannot_share_it(w):
    turn_on(w)
    r = make(w, "b")
    assert r.status_code == 404 and HR_PAGE not in r.text
    assert make(w, ref="@hr/no-such-page").status_code == 404


# ---- a dead link is the same 404 as an unknown token ------------------------------------------


def _expire(w, tok):
    sql(
        w,
        "UPDATE shares SET expires=?",
        (datetime.now(UTC) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _revoke(w, tok):
    got = call(w, "a", "GET", SHARE).json()["links"][0]
    assert call(w, "a", "POST", SHARE + "/revoke", {"id": got["id"]}).status_code == 200


def _lose_grant(w, tok):
    w.store.grants_remove("hr", w.ids["a"])


def _disable(w, tok):
    w.store.users_set(w.ids["a"], status="disabled")


def _delete_user(w, tok):
    w.store.users_set(w.ids["a"], status="disabled")  # remove_user wants a disabled person
    cascade.remove_user(w.root, w.store, w.ids["a"], w.ids["admin"], export=False)


def _forget(w, tok):
    cascade.forget(
        w.root,
        policy.view_for(w.root, policy.Principal(w.ids["a"], "web", None, "t")),
        "all",
        HR_REF,
    )


def _policy_off(w, tok):
    assert call(w, "admin", "POST", POLICY, {"on": False}).status_code == 200


def _space_gone(w, tok):
    w.store.spaces_delete("hr")


@pytest.mark.parametrize(
    "kill",
    [_expire, _revoke, _lose_grant, _disable, _delete_user, _forget, _policy_off, _space_gone],
)
def test_a_dead_link_reads_like_an_unknown_token(w, kill):
    turn_on(w)
    tok = link(w)["token"]
    assert opened(w, tok).status_code == 200  # alive first
    kill(w, tok)
    dead, unknown = opened(w, tok), the_404(w)
    assert (dead.status_code, dead.text) == (unknown.status_code, unknown.text)
    assert (dead.status_code, dead.text) == (404, "Not found.")
    assert CANARIES["hr_title"] not in dead.text


def test_a_forgotten_page_made_again_under_the_same_id_does_not_show_under_the_old_link(w):
    turn_on(w)
    tok = link(w)["token"]
    _forget(w, tok)
    plant(
        spaces.space_root(w.root, "hr"),
        HR_PAGE,
        f"Merger plan {CANARIES['hr_title']}",
        f"Again {CANARIES['hr_body']}",
        "again",
    )
    spaces.refresh(w.root)
    assert call(w, "a", "GET", f"/api/team/read?ref={HR_REF}").status_code == 200  # it is back
    dead, unknown = opened(w, tok), the_404(w)
    assert (dead.status_code, dead.text) == (unknown.status_code, unknown.text)
    assert dead.status_code == 404
    assert call(w, "a", "GET", SHARE).json()["links"][0]["state"] == "revoked"
    link(w)  # a new link to the new page is a new decision


def test_revoke_page_only_touches_live_links_to_those_pages(w):
    turn_on(w)
    a, b = link(w), link(w, ref=f"@hr/{OTHER_PAGE}")
    st = Store(w.root)
    assert st.shares_revoke_page("hr", [HR_PAGE], "x") == 1
    assert st.shares_revoke_page("hr", [HR_PAGE], "x") == 0  # already revoked
    assert st.shares_revoke_page("hr", [], "x") == 0
    assert st.shares_revoke_page("other", [OTHER_PAGE], "x") == 0
    assert opened(w, a["token"]).status_code == 404 and opened(w, b["token"]).status_code == 200


def test_turning_the_policy_back_on_brings_back_a_live_link(w):
    turn_on(w)
    tok = link(w)["token"]
    call(w, "admin", "POST", POLICY, {"on": False})
    assert opened(w, tok).status_code == 404
    turn_on(w)
    assert opened(w, tok).status_code == 200  # still within its life: a switch is not a revoke


def test_a_token_of_the_wrong_shape_or_path_is_a_404(w):
    turn_on(w)
    tok = link(w)["token"]
    for path in (f"/s/{tok}/more", f"/s/{tok[:-1]}", "/s/", f"/s/{tok}x", "/s/%00"):
        assert w.client.get(path).status_code == 404, path
    assert w.client.post(f"/s/{tok}").status_code == 405


def test_a_link_shows_that_one_page_whatever_the_request_asks(w):
    turn_on(w)
    tok = link(w)["token"]
    for extra in ("", f"?ref=@hr/{OTHER_PAGE}", "?space=hr", f"?id={OTHER_PAGE}"):
        r = w.client.get(f"/s/{tok}{extra}")
        assert r.status_code == 200 and OTHER_WORD not in r.text and "Other page" not in r.text
    other = link(w, ref=f"@hr/{OTHER_PAGE}")["token"]
    assert CANARIES["hr_body"] not in opened(w, other).text


# ---- the token is never stored ----------------------------------------------------------------


def test_the_token_is_stored_only_as_a_hash(w):
    turn_on(w)
    tok = link(w)["token"]
    con = sqlite3.connect(storemod.db_path(w.root))
    try:
        rows = con.execute("SELECT * FROM shares").fetchall()
    finally:
        con.close()
    assert len(rows) == 1 and tok not in json.dumps(rows)
    assert rows[0][1] == __import__("hashlib").sha256(tok.encode()).hexdigest()
    for f in storemod.db_path(w.root).parent.glob("team.db*"):
        assert tok.encode() not in f.read_bytes()
    assert tok not in json.dumps(Store(w.root).shares_list(w.ids["a"]))


# ---- list and revoke -------------------------------------------------------------------------


def test_a_member_lists_their_own_links_never_the_token(w):
    turn_on(w)
    got = link(w)
    mine = call(w, "a", "GET", SHARE)
    assert mine.status_code == 200 and got["token"] not in mine.text
    assert [(x["id"], x["state"]) for x in mine.json()["links"]] == [(got["id"], "live")]
    assert call(w, "b", "GET", SHARE).json() == {"links": []}


def test_who_may_revoke(w):
    turn_on(w)
    w.store.grants_add("hr", w.ids["b"], "read", by=w.ids["a"])
    mine = link(w, "a")
    bobs = link(w, "b")
    assert call(w, "b", "POST", SHARE + "/revoke", {"id": mine["id"]}).status_code == 404
    assert opened(w, mine["token"]).status_code == 200
    assert call(w, "b", "POST", SHARE + "/revoke", {"id": bobs["id"]}).status_code == 200
    assert opened(w, bobs["token"]).status_code == 404
    bob2 = link(w, "b")
    assert call(w, "a", "POST", SHARE + "/revoke", {"id": bob2["id"]}).status_code == 200  # steward
    assert opened(w, bob2["token"]).status_code == 404
    bob3 = link(w, "b")
    assert call(w, "admin", "POST", SHARE + "/revoke", {"id": bob3["id"]}).status_code == 200
    assert opened(w, bob3["token"]).status_code == 404
    assert call(w, "a", "POST", SHARE + "/revoke", {"id": "sl-nothing"}).status_code == 404


def test_the_routes_need_a_session(w):
    assert call(w, None, "GET", SHARE).status_code == 401
    assert call(w, None, "POST", SHARE, {"ref": HR_REF}).status_code == 401
    assert call(w, None, "POST", SHARE + "/revoke", {"id": "x"}).status_code == 401


def test_prune_removes_only_long_dead_links(w):
    turn_on(w)
    live, old = link(w), link(w)
    sql(w, "UPDATE shares SET expires='2000-01-01T00:00:00Z' WHERE id=?", old["id"])
    assert Store(w.root).shares_prune("2001-01-01T00:00:00Z") == 1
    assert [x["id"] for x in Store(w.root).shares_list(w.ids["a"])] == [live["id"]]


# ---- the rate limit and the audit ------------------------------------------------------------


def test_opens_are_rate_limited_per_address(w, monkeypatch):
    turn_on(w)
    tok = link(w)["token"]
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=3, window=60))
    assert [opened(w, tok).status_code for _ in range(5)] == [200, 200, 200, 429, 429]
    assert w.client.get("/s/" + "x" * 43).status_code == 429  # an unknown token counts too


def _sign_in_attempt(w):
    return w.client.post(
        "/auth/login",
        headers={"Origin": "https://team.test"},
        json={"email": "a@firm.test", "password": "wrong-password-1"},
    )


def test_opens_and_sign_ins_have_separate_rate_limits(w, monkeypatch):
    turn_on(w)
    tok = link(w)["token"]
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=2, window=60))
    assert [opened(w, tok).status_code for _ in range(3)] == [200, 200, 429]
    assert [_sign_in_attempt(w).status_code for _ in range(3)] == [401, 401, 429]  # own budget
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=2, window=60))
    assert [_sign_in_attempt(w).status_code for _ in range(3)] == [401, 401, 429]
    assert [opened(w, tok).status_code for _ in range(3)] == [200, 200, 429]  # sign-ins spent none


def test_the_audit_names_the_link_and_never_the_token_or_the_page(w):
    turn_on(w)
    got = link(w)
    opened(w, got["token"])
    call(w, "a", "POST", SHARE + "/revoke", {"id": got["id"]})
    audit.flush(w.root)
    recs = [
        r
        for a in ("share.create", "share.open", "share.revoke")
        for r in audit.rows(w.root, {"action": a})
    ]
    assert sorted(r["action"] for r in recs) == ["share.create", "share.open", "share.revoke"]
    blob = json.dumps(audit.rows(w.root, None, 0, 1000)).lower()
    assert got["token"].lower() not in blob
    for word in (CANARIES["hr_title"], CANARIES["hr_body"], "merger"):
        assert word not in blob
    assert all(r["meta"]["link"] == got["id"] and r["space"] == "hr" and r["ids"] for r in recs)
    assert {r["actor"] for r in recs} == {w.ids["a"]}
    assert next(r for r in recs if r["action"] == "share.open")["via"] == "share"
    assert audit.verify(w.root)["ok"]


# ---- no SYSTEM ---------------------------------------------------------------------------------


def test_share_never_uses_the_system_caller():
    assert system_users({"keepfold_business.share"}) == set()
