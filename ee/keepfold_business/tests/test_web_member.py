"""The team web pages, member side (B9): the need check of every route, the happy path, what the
read gate lets through, and that no error body repeats the caller's input."""

from __future__ import annotations

import io
import zipfile

import pytest
from gate_kit import A_PAGE, B_PAGE, CANARIES, HR_PAGE, HR_REF, build_world, leaks, sign_in_both
from keepfold_business import policy, queue, tokens
from keepfold_business.store import Store
from webkit import call

from keepfold import seams

ECHO = "zq9echo-marker"


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def propose(w, title="Proposed page", who="a", client="claude-ai"):
    v = policy.view_for(w.root, policy.Principal(w.ids[who], "mcp", None, "t"))
    with seams.acting_as(policy.Caller(policy.Principal(w.ids[who], "mcp", None, "t"), v)):
        return queue.propose(
            w.root,
            v,
            "hr",
            "keepfold_add",
            {"kind": "note", "title": title, "fields": {"summary": "one line"}},
            client,
        )["id"]


# ---- every route needs a session --------------------------------------------------------------

GETS = [
    "/api/team/me",
    "/api/team/spaces",
    "/api/team/search?q=x",
    "/api/team/read?ref=x",
    "/api/team/queue?space=hr",
    "/api/team/queue/mine",
    "/api/team/receipts?space=hr",
    "/api/team/tokens",
    "/team/",
    "/team/team.js",
    "/team/admin.js",
    "/team/team.css",
]
POSTS = [
    "/api/team/tokens",
    "/api/team/tokens/revoke",
    "/api/team/queue/approve",
    "/api/team/queue/reject",
    "/api/team/queue/undo",
    "/api/team/export",
]


@pytest.mark.parametrize("path", GETS)
def test_a_get_route_refuses_the_anonymous(w, path):
    assert call(w, None, "GET", path).status_code == 401


@pytest.mark.parametrize("path", POSTS)
def test_a_post_route_refuses_the_anonymous(w, path):
    assert call(w, None, "POST", path, {"space": "hr"}).status_code == 401


def test_the_steward_routes_refuse_a_member_who_is_not_one(w):
    qid = propose(w)
    assert call(w, "b", "GET", "/api/team/queue?space=hr").status_code == 403
    for name in ("approve", "reject", "undo"):
        r = call(w, "b", "POST", f"/api/team/queue/{name}", {"space": "hr", "id": qid})
        assert r.status_code == 403 and qid not in r.text
    assert call(w, "a", "GET", "/api/team/queue?space=hr").status_code == 200


# ---- me and spaces ---------------------------------------------------------------------------


def test_me_names_the_caller_and_the_license(w):
    me = call(w, "a", "GET", "/api/team/me").json()
    assert (me["name"], me["role"], me["license"]["mode"]) == ("Alice", "member", "evaluation")
    assert call(w, "admin", "GET", "/api/team/me").json()["role"] == "admin"


def test_spaces_lists_only_what_the_caller_may_read(w):
    assert call(w, "a", "GET", "/api/team/spaces").json()["spaces"] == [
        {"id": "hr", "name": "HR", "perm": "steward"}
    ]
    assert call(w, "b", "GET", "/api/team/spaces").json() == {"spaces": []}


# ---- search and read ---------------------------------------------------------------------------


def test_search_finds_a_page_for_a_reader_and_nothing_for_anyone_else(w):
    hits = call(w, "a", "GET", f"/api/team/search?q={CANARIES['hr_title']}").json()["results"]
    assert [h["id"] for h in hits] == [HR_REF]
    assert hits[0]["space"] == "hr" and CANARIES["hr_title"] in hits[0]["title"]
    got = call(w, "b", "GET", f"/api/team/search?q={CANARIES['hr_title']}")
    assert got.status_code == 200 and got.json() == {"results": []}
    assert not leaks(got.text)


def test_search_finds_the_callers_own_page(w):
    hits = call(w, "b", "GET", "/api/team/search?q=bownzebraquartz").json()["results"]
    assert [h["id"] for h in hits] == [B_PAGE] and hits[0]["space"] is None


def test_read_returns_plain_text_and_refuses_what_the_caller_may_not_see(w):
    r = call(w, "a", "GET", f"/api/team/read?ref={HR_REF}").json()
    assert r["id"] == HR_REF and CANARIES["hr_body"] in r["text"]
    assert "untrusted_note" not in r["text"] and r["space"] == "hr"
    forbidden = call(w, "b", "GET", f"/api/team/read?ref={HR_REF}")
    missing = call(w, "b", "GET", "/api/team/read?ref=@hr/no-such-page")
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.text == missing.text and not leaks(forbidden.text)
    assert call(w, "b", "GET", f"/api/team/read?ref={A_PAGE}").status_code == 404
    assert call(w, "a", "GET", f"/api/team/read?ref={A_PAGE}").status_code == 200


def test_errors_never_repeat_the_input(w):
    for method, path, body in [
        ("GET", f"/api/team/read?ref={ECHO}", None),
        ("GET", f"/api/team/receipts?space={ECHO}", None),
        ("GET", f"/api/team/queue?space={ECHO}", None),
        ("POST", "/api/team/tokens", {"label": f"bad label {ECHO}"}),
        ("POST", "/api/team/tokens", {"label": "ok", "days": ECHO}),
        ("POST", "/api/team/tokens/revoke", {"id": ECHO}),
        ("POST", "/api/team/queue/approve", {"space": "hr", "id": ECHO}),
        ("POST", "/api/team/queue/approve", {"space": ECHO, "id": ECHO}),
        ("POST", "/api/team/export", {"space": ECHO}),
    ]:
        r = call(w, "a", method, path, body)
        assert r.status_code in (400, 403, 404), (path, r.status_code)
        assert ECHO not in r.text, path


# ---- the queue -----------------------------------------------------------------------------------


def test_a_steward_sees_proposals_approves_and_undoes(w):
    qid = propose(w, "Onboarding checklist")
    items = call(w, "a", "GET", "/api/team/queue?space=hr").json()["items"]
    assert [(i["id"], i["who"], i["tool"], i["args"]["title"]) for i in items] == [
        (qid, "Alice / claude-ai", "keepfold_add", "Onboarding checklist")
    ]
    mine = call(w, "a", "GET", "/api/team/queue/mine").json()["items"]
    assert [i["id"] for i in mine] == [qid]
    assert call(w, "b", "GET", "/api/team/queue/mine").json() == {"items": []}
    r = call(
        w,
        "a",
        "POST",
        "/api/team/queue/approve",
        {"space": "hr", "id": qid, "edits": {"title": "Onboarding steps"}},
    )
    assert r.status_code == 200 and r.json() == {"ok": True, "id": qid}
    found = call(w, "a", "GET", "/api/team/search?q=Onboarding").json()["results"]
    assert any("Onboarding steps" in h["title"] for h in found)
    assert call(w, "a", "GET", "/api/team/queue?space=hr").json() == {"items": []}
    rec = call(w, "a", "GET", "/api/team/receipts?space=hr").json()["receipts"]
    assert rec and "Alice / claude-ai saved" in rec[0]["text"] and "u-" not in rec[0]["text"]
    u = call(w, "a", "POST", "/api/team/queue/undo", {"space": "hr", "id": qid})
    assert u.status_code == 200
    gone = call(w, "a", "GET", "/api/team/search?q=Onboarding").json()["results"]
    assert not any("Onboarding steps" in h["title"] for h in gone)


def test_reject_drops_a_proposal_and_an_unknown_one_is_a_404(w):
    qid = propose(w)
    assert (
        call(w, "a", "POST", "/api/team/queue/reject", {"space": "hr", "id": qid}).status_code
        == 200
    )
    assert call(w, "a", "GET", "/api/team/queue?space=hr").json() == {"items": []}
    again = call(w, "a", "POST", "/api/team/queue/reject", {"space": "hr", "id": qid})
    assert again.status_code == 404


def test_receipts_need_read_access_to_the_space(w):
    assert call(w, "b", "GET", "/api/team/receipts?space=hr").status_code == 403
    assert call(w, "a", "GET", "/api/team/receipts?space=hr").status_code == 200


# ---- tokens -------------------------------------------------------------------------------------


def test_create_list_and_revoke_a_token(w):
    st = Store(w.root)
    made = call(w, "b", "POST", "/api/team/tokens", {"label": "laptop", "days": 30})
    assert made.status_code == 200
    code, tid = made.json()["code"], made.json()["id"]
    assert code.startswith("kft_") and tokens.verify(st, code).user_id == w.ids["b"]
    listed = call(w, "b", "GET", "/api/team/tokens")
    assert code not in listed.text  # the raw token is shown once, never listed
    row = next(t for t in listed.json()["tokens"] if t["id"] == tid)
    assert (row["label"], row["state"]) == ("laptop", "live")
    # a token that is not yours reads as missing
    assert (
        call(w, "b", "POST", "/api/team/tokens/revoke", {"id": w.token_ids["a"]}).status_code == 404
    )
    assert tokens.verify(st, w.tokens["a"])
    assert call(w, "b", "POST", "/api/team/tokens/revoke", {"id": tid}).status_code == 200
    with pytest.raises(policy.Denied):
        tokens.verify(st, code)
    state = {t["id"]: t["state"] for t in call(w, "b", "GET", "/api/team/tokens").json()["tokens"]}
    assert state[tid] == "revoked"


# ---- export -------------------------------------------------------------------------------------


def zip_text(resp) -> tuple[str, str]:
    z = zipfile.ZipFile(io.BytesIO(resp.content))
    return " ".join(z.namelist()), "".join(
        z.read(n).decode("utf-8", "replace") for n in z.namelist()
    )


def test_my_export_is_a_zip_download_of_my_own_space(w):
    r = call(w, "b", "POST", "/api/team/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    names, text = zip_text(r)
    assert B_PAGE in names and not leaks(text) and HR_PAGE not in names


def test_a_space_export_is_for_its_stewards_and_admins(w):
    assert call(w, "b", "POST", "/api/team/export", {"space": "hr"}).status_code == 403
    for who in ("a", "admin"):
        r = call(w, who, "POST", "/api/team/export", {"space": "hr"})
        assert r.status_code == 200 and CANARIES["hr_body"] in zip_text(r)[1]


# ---- the page shell -----------------------------------------------------------------------------


def test_the_shell_sends_the_anonymous_to_the_login(w):
    r = call(w, None, "GET", "/team/")
    assert r.status_code == 401
    assert '<meta http-equiv="refresh" content="0;url=/login">' in r.text and ">Sign in<" in r.text


def test_the_signed_in_get_the_page_and_its_files(w):
    page = call(w, "a", "GET", "/team/")
    assert page.status_code == 200 and 'id="body"' in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert "javascript" in call(w, "a", "GET", "/team/team.js").headers["content-type"]
    assert "KF.add" in call(w, "a", "GET", "/team/admin.js").text
    assert "text/css" in call(w, "a", "GET", "/team/team.css").headers["content-type"]


def test_the_stylesheets_are_public_so_the_login_page_is_styled(w):
    app = call(w, None, "GET", "/auth/app.css")
    assert app.status_code == 200 and "--ground" in app.text and "Night Platform" in app.text
    team = call(w, None, "GET", "/auth/team.css")
    assert team.status_code == 200 and team.text == call(w, "a", "GET", "/team/team.css").text
    login = call(w, None, "GET", "/login").text
    assert 'href="/auth/app.css"' in login and 'href="/auth/team.css"' in login
