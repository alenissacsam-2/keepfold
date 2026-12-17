"""R50 C7: the Jira Cloud connector, on a hand-written site (`tests/fixtures/jira/world.json`,
shapes from Atlassian's v3 OpenAPI file, no recorded data). No network, no sleep: `FakeJira` is
`egress.fetch_raw` for auth.atlassian.com and api.atlassian.com, with offset paging, JQL search with
page tokens (the account's time zone is +0530, as Jira reads JQL minutes in it), per-path forced
statuses and a record of every call. The unit tests drive the connector through the real
`conn_sync._Http` (status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a
fake clock and the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, fake, jr)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, fake, jr)
from __future__ import annotations

import json

import pytest
from _jira_fakes import (
    ALICE,
    BOB,
    CAROL,
    CFG,
    CLIENT,
    CLOUD,
    DAVE,
    ENG_READERS,
    ERIN,
    FAY,
    GDEV,
    GOPS,
    GUS,
    ORG,
    SECRET_V,
    I,
    _clean,
    cfg,
    clock,
    fake,
    g,
    http_for,
    jr,
    round_,
    stamp_of,
    started,
    u,
    when,
)
from keepfold_business import conn, conn_jira, conn_sync, egress
from keepfold_business.conn_atlassian import Atlassian, account_ext
from keepfold_business.conn_jira import Jira, adf_text
from keepfold_business.conn_sync import Denied, NotFound, SyncError

# ---- config --------------------------------------------------------------------------------------


def test_config_defaults_and_cleaning():
    got = conn.check_config("jira", {**CFG, "site": "Acme.Atlassian.net", "in_prime": True})
    assert got == {
        "cloud_id": CLOUD,
        "org_id": ORG,
        "site": "acme.atlassian.net",
        "reconcile_every_minutes": 60,
        "in_prime": True,
    }
    assert conn.check_config("jira", {"cloud_id": CLOUD, "reconcile_every_minutes": 120}) == {
        "cloud_id": CLOUD,
        "reconcile_every_minutes": 120,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"cloud_id": "nope"},
        {"cloud_id": CLOUD, "typo": 1},
        {"cloud_id": CLOUD, "max_pages": 5},
        {"cloud_id": CLOUD, "org_id": ""},
        {"cloud_id": CLOUD, "site": "evil.example"},
        {"cloud_id": CLOUD, "site": "a.atlassian.net/x"},
        {"cloud_id": CLOUD, "reconcile_every_minutes": 30},
        {"cloud_id": CLOUD, "acl_every_minutes": 60},
    ],
)
def test_config_refuses_typos_zero_and_out_of_range(bad):
    with pytest.raises(ValueError):
        conn.check_config("jira", bad)


def test_the_kind_is_registered_hourly_and_names_the_atlassian_hosts(jr):
    c, *_ = jr
    k = conn.find_kind("jira")
    assert k is not None and "conn_jira" in conn.KIND_MODULES
    assert k.defaults == {"reconcile_every_minutes": 60} and k.email_verified is True
    assert c.hosts() == ("api.atlassian.com", "auth.atlassian.com") and c.product == "jira"
    assert any("jira" in row.dest and "api.atlassian.com" in row.dest for row in egress.REGISTRY)


@pytest.mark.xfail(
    strict=True,
    reason="conn_atlassian.Atlassian has no POST call: the JQL search "
    "needs one, so conn_jira carries its own `_post`",
)
def test_the_helper_offers_a_post_call():
    assert hasattr(Atlassian, "post")


# ---- scopes --------------------------------------------------------------------------------------


def test_scopes_are_the_live_projects_the_account_can_browse_and_never_public(jr):
    c, fake, h, _ = jr
    got = c.scopes(h)
    assert got == [(f"project:{n}", False) for n in (10000, 10001, 10002, 10003)]  # 10004 hidden
    assert len(fake.paths("/project/search")) == 2  # paged by startAt, two rows a page


# ---- who may read --------------------------------------------------------------------------------


def test_each_browse_holder_row_maps_as_the_plan_says_and_nothing_else_grants(jr):
    c, fake, h, _ = jr
    a = c.acl(h, "project:10000", None)
    assert a.readers == ENG_READERS and a.public is False and a.scope == "project:10000"
    # group -> g:, user -> u:, projectRole -> its actors (users u:, groups g:), projectLead -> u:
    assert g(GDEV) in a.readers and u(DAVE) in a.readers and u(FAY) in a.readers
    assert u(ERIN) in a.readers and g(GOPS) in a.readers
    # anyone, applicationRole, reporter, assignee, custom fields, an unknown type, other
    # permissions, a group whose two ids disagree, a dotted account id, a role actor of an
    # unknown type, and a dotted actor: nobody
    assert (
        not {
            u(GUS),
            g("33333333-3333-4333-8333-333333333333"),
            g("44444444-4444-4444-8444-444444444444"),
            g("55555555-5555-4555-8555-555555555555"),
            "*",
        }
        & a.readers
    )
    assert len(a.readers) == 5
    assert fake.paths("/role/10100") and not fake.paths("/role/10101")


def test_anyone_and_application_role_grant_nobody_and_nothing_is_public(jr):
    c, _, h, _ = jr
    a = c.acl(h, "project:10002", None)
    assert a.readers == frozenset() and a.public is False
    assert c.acl(h, "project:10001", None).readers == {g(GOPS)}


def test_an_unchanged_acl_is_unchanged_and_a_new_one_has_a_new_digest(jr):
    c, fake, h, _ = jr
    a = c.acl(h, "project:10001", None)
    with pytest.raises(conn.Unchanged):
        c.acl(h, "project:10001", a.etag)
    fake.schemes["20001"].append(
        {
            "permission": "BROWSE_PROJECTS",
            "holder": {"type": "user", "value": ALICE, "user": {"accountId": ALICE}},
        }
    )
    b = c.acl(h, "project:10001", a.etag)
    assert b.readers == {g(GOPS), u(ALICE)} and b.etag != a.etag


def test_a_missing_scheme_or_role_fails_that_scope_and_never_deletes_it(jr):
    c, fake, h, clock = jr
    with pytest.raises(SyncError) as e:  # a team-managed project has no scheme
        c.acl(h, "project:10003", None)
    assert e.value.reason == "missing" and not isinstance(e.value, NotFound)
    del fake.roles["10000"]["10100"]
    with pytest.raises(SyncError) as e:
        c.acl(h, "project:10000", None)
    assert e.value.reason == "missing" and not isinstance(e.value, NotFound)
    fake.projects["10001"]["listed"] = False  # no longer in the listing (next turn): gone
    c, h = started(fake, clock)
    with pytest.raises(NotFound):
        c.acl(h, "project:10001", None)
    with pytest.raises(NotFound):
        c.acl(h, "garbage", None)


def test_an_incomplete_or_odd_answer_never_writes_an_acl(jr):
    c, fake, h, _ = jr
    fake.status["/permission"] = 500
    with pytest.raises(conn_sync.Transient):
        c.acl(h, "project:10000", None)
    fake.status.clear()
    fake.schemes["20000"] = {"nope": 1}  # not a list of grants
    with pytest.raises(SyncError) as e:
        c.acl(h, "project:10000", None)
    assert e.value.reason == "bad_answer"


def test_the_group_closure_is_the_helpers_flat_membership(jr):
    c, _, h, _ = jr
    pairs = set(c.members(h))
    assert pairs == {
        (GDEV, account_ext(ALICE)),
        (GDEV, account_ext(BOB)),
        (GOPS, account_ext(CAROL)),
    }


def test_identities_are_the_active_managed_accounts_and_none_without_the_org_key(fake, clock):
    c, h = started(fake, clock)
    assert sorted(c.identities(h)) == sorted(
        [
            (account_ext(ALICE), "email", "alice@acme.example"),
            (account_ext(BOB), "email", "bob@acme.example"),
            (account_ext(CAROL), "email", "carol@acme.example"),
        ]
    )  # Dave is inactive
    c2, h2 = Jira(cfg()), http_for(fake, clock)
    h2.auth = c2.auth(json.dumps({"client_id": CLIENT, "client_secret": SECRET_V}).encode(), h2)
    assert c2.identities(h2) == []


# ---- changes and text ----------------------------------------------------------------------------


def test_the_first_round_lists_the_mirrorable_issues_and_deletes_the_secured_ones(jr):
    c, fake, h, _ = jr
    got, cursor, n = round_(c, h)
    assert [ch.key for ch in got] == [I[n] for n in range(307, 300, -1)]  # newest first
    assert {ch.key for ch in got if ch.deleted} == {I[303], I[306]}  # a level; no `security` field
    scopes = {ch.key: ch.scope for ch in got}
    assert scopes[I[301]] == "project:10000" and scopes[I[304]] == "project:10001"
    assert n == 3 and 'updated >= "1990-01-01 00:00"' in fake.jql[0]  # a bounded first query
    assert all(j.endswith("ORDER BY updated DESC") for j in fake.jql)
    assert json.loads(cursor) == {"m": "", "s": stamp_of("17:10"), "t": ""}


def test_the_next_round_is_bounded_by_a_relative_time_never_a_zone(jr):
    c, fake, h, _ = jr
    _, cursor, _ = round_(c, h)
    fake.jql.clear()
    got, cursor2, n = round_(c, h, cursor)
    # newest 17:10 +0530 = 11:40Z, now 12:00Z: 20 minutes late, plus the 10 minute overlap
    assert set(fake.jql) == {"updated >= -30m ORDER BY updated DESC"}  # the same on every page
    assert {ch.key for ch in got} == {I[k] for k in range(301, 308)}  # the overlap re-reads
    assert cursor2 == cursor and n == 3


def test_a_round_keeps_its_query_while_the_clock_moves_between_pages(jr):
    c, fake, h, clock = jr
    _, cursor, _ = round_(c, h)
    fake.jql.clear()
    _, cur, more = c.changes(h, cursor, 50)
    assert more and json.loads(cur)["b"] == "-30m"
    clock.advance(minutes=3)  # a page token belongs to its query: the bound must not move
    got, cur, more = c.changes(h, cur, 50)
    assert set(fake.jql) == {"updated >= -30m ORDER BY updated DESC"}
    # this fake's token is an offset and the window's far end slid 3 minutes: newest first, the
    # rows that dropped off are the oldest, inside the overlap the last round read; none is skipped
    assert not more and "b" not in json.loads(cur) and got  # the next round gets a fresh bound
    assert json.loads(cur)["s"] == json.loads(cursor)["s"]


def test_an_issue_edited_mid_round_is_never_skipped(jr):
    c, fake, h, clock = jr
    got, cursor, _ = c.changes(h, None, 50)  # page 1 of the first round, newest first
    first = {ch.key for ch in got}
    unread = [i for i in fake.issues.values() if I[int(i["id"])] not in first]
    edited = min(unread, key=lambda i: when(i["updated"]))
    edited["updated"] = stamp_of("17:30")  # an unread issue edited while the round pages
    rest, cursor, _ = round_(c, h, cursor)
    nxt, _, _ = round_(c, h, cursor)
    this = first | {ch.key for ch in rest}
    assert this >= {I[int(i["id"])] for i in unread} - {I[int(edited["id"])]}  # none skipped
    assert I[int(edited["id"])] in {ch.key for ch in nxt}  # the edit itself: next round at most


def test_the_relative_bound_is_exact_for_a_positive_offset_three_hours_later(jr):
    c, fake, h, clock = jr
    clock.advance(hours=3)  # 15:00Z; the newest time written in +0530 is 11:40Z: 200 minutes
    c.changes(h, json.dumps({"s": stamp_of("17:10"), "m": "", "t": ""}), 50)
    assert fake.jql[-1] == "updated >= -210m ORDER BY updated DESC"
    c.changes(h, json.dumps({"s": "2026-12-08T17:10:30.000+0530", "m": "", "t": ""}), 50)
    assert fake.jql[-1] == "updated >= -210m ORDER BY updated DESC"  # 199.5 rounds up to 200
    c.changes(h, json.dumps({"s": "2026-12-08T17:09:30.000+0530", "m": "", "t": ""}), 50)
    assert fake.jql[-1] == "updated >= -211m ORDER BY updated DESC"  # 200.5 rounds up to 201


def test_the_relative_bound_reads_a_negative_or_zero_offset_by_its_instant(jr):
    c, fake, h, clock = jr
    # 03:40 -0800 is 11:40Z; 11:40 +0000 is the same instant: the same 20 + 10 minutes
    for s in ("2026-12-08T03:40:00.000-0800", "2026-12-08T11:40:00.000+0000"):
        c.changes(h, json.dumps({"s": s, "m": "", "t": ""}), 50)
        assert fake.jql[-1] == "updated >= -30m ORDER BY updated DESC"
    # a newest time ahead of this clock (skew) never gives a bound under the overlap
    c.changes(h, json.dumps({"s": "2026-12-08T19:00:00.000+0530", "m": "", "t": ""}), 50)
    assert fake.jql[-1] == f"updated >= -{conn_jira.OVERLAP_MIN}m ORDER BY updated DESC"
    assert not any('"' in j.split("ORDER")[0] for j in fake.jql)  # no absolute date, no zone


def test_an_updated_issue_comes_back_and_an_old_one_does_not(jr):
    c, fake, h, _ = jr
    fake.issues["301"]["updated"] = stamp_of("15:00")  # long before the next round's window
    _, cursor, _ = round_(c, h)
    fake.issues["302"]["updated"] = stamp_of("17:20")
    got, cursor, _ = round_(c, h, cursor)
    assert I[302] in {ch.key for ch in got} and I[301] not in {ch.key for ch in got}
    assert json.loads(cursor)["s"] == stamp_of("17:20")


def test_an_issue_that_gains_a_security_level_becomes_a_deletion(jr):
    c, fake, h, _ = jr
    _, cursor, _ = round_(c, h)
    fake.issues["302"].update(updated=stamp_of("17:21"), security={"id": "1", "name": "Staff"})
    got, _, _ = round_(c, h, cursor)
    assert [(ch.key, ch.deleted) for ch in got if ch.key == I[302]] == [(I[302], True)]
    assert c.text(h, I[302]) is None  # and a direct read says so too


def test_a_moved_issue_is_a_change_with_its_new_scope(jr):
    c, fake, h, _ = jr
    _, cursor, _ = round_(c, h)
    fake.issues["302"].update(project="10001", key="OPS-2", updated=stamp_of("17:22"))
    got, _, _ = round_(c, h, cursor)
    ch = next(x for x in got if x.key == I[302])
    assert ch.scope == "project:10001" and not ch.deleted
    it = c.text(h, I[302])
    assert it.scope == "project:10001" and it.url == "https://acme.atlassian.net/browse/OPS-2"


def test_a_page_token_jira_refuses_restarts_the_round(jr):
    c, fake, h, _ = jr
    got, cursor, more = c.changes(h, None, 50)
    assert more and json.loads(cursor)["t"] == "p3"
    fake.bad_tokens = True
    got, cursor, more = c.changes(h, cursor, 50)
    assert got == [] and more and json.loads(cursor)["t"] == ""  # progress: the cursor changed
    fake.bad_tokens = False
    rest, _, _ = round_(c, h, cursor)
    assert len(rest) == 7 and {ch.key for ch in rest if not ch.deleted} == {
        I[301],
        I[302],
        I[304],
        I[305],
        I[307],
    }
    fake.status["/search/jql"] = 400  # with no token to blame, a 400 is an error
    with pytest.raises(Denied):
        c.changes(h, None, 50)


def test_a_bad_cursor_starts_over_and_a_bad_answer_raises(jr):
    c, fake, h, _ = jr
    got, _, _ = c.changes(h, "{not json", 50)
    assert got
    got, cursor, _ = c.changes(h, json.dumps({"s": "yesterday", "m": 5, "t": "has space"}), 50)
    assert 'updated >= "1990' in fake.jql[-1]
    fake.status.clear()
    fake.page_cap = 3
    orig = fake.search
    fake.search = lambda b: fake.ok({"issues": "no"})
    with pytest.raises(SyncError) as e:
        c.changes(h, None, 50)
    assert e.value.reason == "bad_answer"
    fake.search = lambda b: fake.ok({"issues": [], "nextPageToken": "has space"})
    with pytest.raises(SyncError):
        c.changes(h, None, 50)
    fake.search = orig


def test_text_is_summary_description_and_only_the_comments_everyone_with_browse_may_see(jr):
    c, fake, h, _ = jr
    it = c.text(h, I[301])
    assert (it.key, it.scope, it.kind, it.title) == (
        I[301],
        "project:10000",
        "issue",
        "Pipeline broken",
    )
    assert "pipelinecanary" in it.body and "@Fay" in it.body and "first item" in it.body
    assert "publiccomment" in it.body
    assert "secretcomment" not in it.body and "internalcomment" not in it.body
    assert it.url == "https://acme.atlassian.net/browse/ENG-1"
    assert it.author == "Alice" and it.origin == "member" and it.updated == stamp_of("17:00")
    assert c.text(h, I[304]).origin == "external"  # a customer's issue


def test_text_of_a_missing_secured_or_odd_issue(jr):
    c, fake, h, _ = jr
    with pytest.raises(NotFound):
        c.text(h, "issue:9999")
    assert c.text(h, I[303]) is None and c.text(h, I[306]) is None  # a level; no field
    assert c.text(h, "page:1") is None and c.text(h, "issue:x") is None
    fake.issues["302"]["id"] = "999"
    fake.issues["999"] = fake.issues.pop("302")
    with pytest.raises(NotFound):
        c.text(h, I[302])
    fake.issues["302"] = {**fake.issues["999"], "id": "998"}  # an answer for another id
    with pytest.raises(SyncError) as e:
        c.text(h, I[302])
    assert e.value.reason == "bad_answer"


def test_the_last_fifty_comments_are_fetched_when_the_embedded_list_is_a_cut(jr):
    c, fake, h, _ = jr
    fake.issues["302"]["comments"] = [
        {"id": str(n), "created": stamp_of("16:00"), "body": f"remark{n}end"} for n in range(60)
    ]
    fake.embed_cap = 5
    it = c.text(h, I[302])
    assert "remark59end" in it.body and "remark10end" in it.body and "remark9end" not in it.body
    assert "remark0end" not in it.body and fake.paths("/issue/302/comment")
    fake.embed_cap = None  # whole: no second call, and still only the last fifty
    fake.calls.clear()
    it = c.text(h, I[302])
    assert "remark10end" in it.body and "remark9end" not in it.body and not fake.paths("/comment")


def test_adf_text_reads_text_runs_and_is_bounded():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "a"},
                    {"type": "hardBreak"},
                    {"type": "text", "text": "b", "marks": [{"type": "link"}]},
                    {"type": "emoji", "attrs": {"text": ":)"}},
                    {"type": "inlineCard", "attrs": {"url": "https://x.example"}},
                ],
            },
            {"type": "mediaSingle", "content": [{"type": "media", "attrs": {"id": "f"}}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "c"}]},
        ],
    }
    assert adf_text(doc) == "a\nb:)\nc"
    assert adf_text("plain string") == "plain string"
    assert adf_text(None) == adf_text(5) == adf_text({"type": "doc"}) == ""
    deep: dict = {"type": "text", "text": "bottom"}
    for _ in range(200):
        deep = {"type": "bulletList", "content": [deep]}
    assert adf_text(deep) == ""  # deeper than the bound: dropped, not a crash
    assert (
        len(adf_text({"type": "doc", "content": [{"type": "text", "text": "x" * 2_000_000}]}))
        <= conn_jira.ADF_MAX
    )


# ---- the reconcile listing -----------------------------------------------------------------------


def test_keys_list_one_project_and_leave_secured_and_unknown_issues_out(jr):
    c, fake, h, _ = jr
    assert c.keys(h, "project:10000") == [I[301], I[302]]  # 303 has a level, 306 no field
    assert c.keys(h, "project:10001") == [I[304]]
    assert len([j for j in fake.jql if "project = 10000" in j]) == 2  # 4 rows, 3 a page
    fake.page_cap = 1
    assert c.keys(h, "project:10000") == [I[301], I[302]]  # paged by token
    with pytest.raises(NotFound):
        c.keys(h, "bad")


def test_a_listing_that_does_not_finish_raises(jr):
    c, fake, h, _ = jr
    fake.page_cap = 1
    calls = []
    orig = fake.search

    def flaky(b):
        calls.append(1)
        return fake.ok({"issues": [], "nextPageToken": "x"}) if len(calls) > 2 else orig(b)

    fake.search = flaky
    with pytest.raises(SyncError) as e:
        c.keys(h, "project:10000")
    assert e.value.reason == "too_many_pages"
    fake.search = orig
    fake.status["/search/jql"] = 500
    with pytest.raises(conn_sync.Transient):
        c.keys(h, "project:10000")


# ---- auth and errors -----------------------------------------------------------------------------


def test_a_refused_call_drops_the_token_so_the_next_turn_buys_another(jr):
    c, fake, h, clock = jr
    assert fake.token_n == 1
    fake.status["/rest/api/3/project/search"] = 403
    with pytest.raises(Denied):
        c.scopes(h)
    fake.status.clear()
    fake.status["/search/jql"] = 401
    with pytest.raises(Denied):
        c.keys(h, "project:10000")
    fake.status.clear()
    c2, h2 = started(fake, clock)  # the next turn
    assert fake.token_n == 2 and c2.scopes(h2)


def test_a_rate_limit_is_typed_by_the_framework(jr):
    c, fake, h, _ = jr
    fake.status["/search/jql"] = 429
    with pytest.raises(conn_sync.RateLimited):
        c.changes(h, None, 50)


def test_ids_in_paths_never_escape_and_the_search_goes_through_one_post(jr):
    c, fake, h, _ = jr
    assert c.text(h, I[301]) and c.keys(h, "project:10001")
    posts = [(m, p) for m, _, p, *_ in fake.calls if m == "POST" and "/ex/" in p]
    assert posts and all(p.endswith("/rest/api/3/search/jql") for _, p in posts)
    assert all(
        hd.get("authorization", "").startswith("Bearer jr-token-")
        for m, host, p, q, hd in fake.calls
        if host == "api.atlassian.com" and not p.startswith("/admin/")
    )
