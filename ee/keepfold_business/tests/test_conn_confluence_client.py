"""R50 C6: the Confluence Cloud connector, on a hand-written site
(`tests/fixtures/confluence/*.json`, shapes from Atlassian's v2 and v1 docs, no recorded data).
No network, no sleep: `FakeConf` is `egress.fetch_raw` for auth.atlassian.com and
api.atlassian.com, with cursor paging, the v1 restriction paging, per-path forced statuses and a
record of every call. The unit tests drive the connector through the real `conn_sync._Http`
(status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a fake clock and
the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: cf, clock, fake)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: cf, clock, fake)
from __future__ import annotations

import pytest
from _confluence_fakes import (
    ALICE,
    BASE,
    BLOB,
    BOB,
    CAROL,
    CFG,
    CLOUD,
    DAVE,
    GENG,
    GOPS,
    OPEN_READERS,
    ORG,
    P,
    U,
    _clean,
    acl_of,
    cf,
    cfg,
    clock,
    fake,
    g,
    http_for,
    started,
    u,
)
from keepfold_business import conn, conn_confluence, egress
from keepfold_business.conn_atlassian import account_ext
from keepfold_business.conn_confluence import Confluence, storage_text
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient

# ---- config --------------------------------------------------------------------------------------


def test_config_defaults_and_cleaning():
    got = conn.check_config("confluence", {**CFG, "site": "Acme.Atlassian.net", "in_prime": True})
    assert got == {
        "cloud_id": CLOUD,
        "org_id": ORG,
        "site": "acme.atlassian.net",
        "max_pages": 5000,
        "reconcile_every_minutes": 60,
        "in_prime": True,
    }
    assert conn.check_config(
        "confluence", {"cloud_id": CLOUD, "max_pages": 50_000, "reconcile_every_minutes": 120}
    ) == {"cloud_id": CLOUD, "max_pages": 50_000, "reconcile_every_minutes": 120}


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"cloud_id": "nope"},
        {"cloud_id": CLOUD, "typo": 1},
        {"cloud_id": CLOUD, "max_pages": 0},
        {"cloud_id": CLOUD, "max_pages": 50_001},
        {"cloud_id": CLOUD, "max_pages": True},
        {"cloud_id": CLOUD, "max_pages": "5"},
        {"cloud_id": CLOUD, "org_id": ""},
        {"cloud_id": CLOUD, "site": "evil.example"},
        {"cloud_id": CLOUD, "site": "a.atlassian.net/x"},
        {"cloud_id": CLOUD, "reconcile_every_minutes": 30},
        {"cloud_id": CLOUD, "acl_every_minutes": 60},
    ],
)
def test_config_refuses_typos_zero_and_out_of_range(bad):
    with pytest.raises(ValueError):
        conn.check_config("confluence", bad)


def test_the_kind_is_registered_hourly_and_names_the_atlassian_hosts(cf):
    c, *_ = cf
    k = conn.find_kind("confluence")
    assert k is not None and "conn_confluence" in conn.KIND_MODULES
    assert k.defaults == {"reconcile_every_minutes": 60} and k.email_verified is True
    assert c.hosts() == ("api.atlassian.com", "auth.atlassian.com") and c.product == "confluence"
    assert any("api.atlassian.com" in row.dest for row in egress.REGISTRY)


# ---- scopes and keys -----------------------------------------------------------------------------


def test_scopes_are_the_current_pages_the_account_can_see_and_never_public(cf):
    c, fake, h, _ = cf
    got = c.scopes(h)
    assert got == [(f"page:{n}", False) for n in (101, 102, 103, 104, 105, 106, 107, 108, 109, 111)]
    # trashed, archived and a page the service account cannot see are not scopes
    assert not {"page:110", "page:112", "page:113"} & {s for s, _ in got}
    assert len(fake.paths("/wiki/api/v2/pages")) == 4  # ten rows, three to a page: paged by cursor


def test_scopes_are_cut_at_max_pages_newest_first(fake, clock):
    c, h = started(fake, clock, max_pages=4)
    assert [s for s, _ in c.scopes(h)] == [P[107], P[108], P[109], P[111]]


def test_a_listing_that_fails_midway_raises_and_returns_no_part(cf):
    c, fake, h, _ = cf
    real = fake.v2
    n = []

    def flaky(rows, q, path):
        n.append(1)
        if len(n) == 2:
            return 500, {}, b"{}"
        return real(rows, q, path)

    fake.v2 = flaky
    with pytest.raises(Transient):
        c.scopes(h)


def test_keys_is_the_page_itself_while_it_is_current(cf):
    c, fake, h, _ = cf
    assert c.keys(h, P[101]) == [P[101]]
    del fake.pages["101"]  # purged: no feed says so, the listing does
    assert Confluence(cfg()).keys(h, P[101]) == []
    for bad in ("", "x", "page:", "page:x", "repo:1"):
        with pytest.raises(NotFound):
            c.keys(h, bad)


# ---- the ACL: computed ---------------------------------------------------------------------------


@pytest.mark.parametrize("n", [101, 102, 108])
def test_an_unrestricted_page_is_read_by_the_space_readers_users_and_groups(cf, n):
    c, _, h, _ = cf
    a = acl_of(c, h, n)  # 108 is edit restricted only: anyone who can see the space may read
    assert a.readers == OPEN_READERS and a.public is False and "*" not in a.readers
    assert a.scope == P[n] and a.etag


def test_a_page_of_another_space_has_that_spaces_readers(cf):
    c, _, h, _ = cf
    assert acl_of(c, h, 105).readers == {g(GOPS)}


def test_a_restricted_page_is_the_intersection_expanded_to_users(cf):
    c, _, h, _ = cf
    assert acl_of(c, h, 103).readers == {U["alice"]}  # space {alice, bob, dave} and {alice}
    # a group restriction expands the group; dave reads the space directly but is not in it
    assert acl_of(c, h, 109).readers == {U["alice"], U["bob"]}


def test_a_page_under_a_restricted_ancestor_gets_only_the_intersection(cf):
    c, _, h, _ = cf
    assert acl_of(c, h, 104).readers == {U["alice"]}  # 101 open, 103 restricted to alice
    assert acl_of(c, h, 107).readers == {U["bob"]}  # a restricted folder above an open page


def test_a_restriction_that_names_nobody_and_an_unaskable_ancestor_grant_nobody(cf):
    c, _, h, _ = cf
    assert acl_of(c, h, 106).readers == frozenset()  # restricted to a Team the APIs do not list
    assert acl_of(c, h, 111).readers == frozenset()  # under an embed: no restriction call exists
    assert not [p for p in cf[1].paths() if "/embeds/" in p]


def test_an_unknown_restriction_state_grants_nobody(cf):
    c, fake, h, _ = cf
    fake.pages["102"]["state"] = "VIEW_RESTRICTED_BY_TEAM"
    assert acl_of(c, h, 102).readers == frozenset()


def test_a_restriction_of_a_user_who_cannot_read_the_space_adds_nobody(cf):
    c, fake, h, _ = cf
    fake.pages["103"]["users"] = [ALICE, CAROL]  # carol is in operations, not in the space
    assert acl_of(c, h, 103).readers == {U["alice"]}


def test_a_restriction_group_that_is_gone_upstream_is_empty_not_a_delete(cf):
    c, fake, h, _ = cf
    fake.pages["109"]["groups"] = [GENG, GOPS]
    del fake.groups[GOPS]  # the restriction still names it; membersByGroupId says 404
    assert acl_of(c, h, 109).readers == {U["alice"], U["bob"]}


def test_a_404_on_a_page_dependency_is_a_reason_word_never_a_delete(cf):
    c, fake, h, _ = cf
    fake.status["/pages/103/restriction-state"] = 404
    with pytest.raises(SyncError) as e:
        acl_of(c, h, 103)
    assert not isinstance(e.value, NotFound) and e.value.reason == "missing"
    fake.status.clear()
    fake.status["/pages/104/ancestors"] = 404
    with pytest.raises(SyncError) as e:
        acl_of(c, h, 104)
    assert not isinstance(e.value, NotFound) and e.value.reason == "missing"


def test_a_page_that_is_gone_hidden_or_not_current_is_not_found(cf):
    c, fake, h, _ = cf
    for scope in ("page:110", "page:999", "chan:1", "page:x"):  # hidden from us, never existed, odd
        with pytest.raises(NotFound):
            c.acl(h, scope, None)
    for status in ("trashed", "archived"):  # the answer is a page that is not current
        fake.pages["102"]["status"] = status
        with pytest.raises(NotFound):
            c.acl(h, P[102], None)


def test_an_unchanged_acl_is_unchanged_and_a_restriction_change_is_not(cf):
    c, fake, h, clock = cf
    a = acl_of(c, h, 102)
    with pytest.raises(conn.Unchanged):
        acl_of(c, h, 102, a.etag)
    fake.pages["102"].update(state="VIEW_RESTRICTED", users=[BOB])
    b = acl_of(c, h, 102, a.etag)  # its own state is never cached
    assert b.readers == {U["bob"]} and b.etag != a.etag


def test_the_space_the_ancestors_and_the_groups_are_cached_five_minutes(fake, clock):
    c, h = started(fake, clock)
    acl_of(c, h, 109)
    acl_of(c, h, 104)
    n = (
        len(fake.paths("/permissions")),
        len(fake.paths("/membersByGroupId")),
        len(fake.paths("/pages/103/restriction-state")),
    )
    # the permissions pages of ENG; the two members pages of eng; 103 asked once, as 104's ancestor
    assert n == (2, 2, 1)
    clock.advance(minutes=4)
    acl_of(c, h, 109)
    acl_of(c, h, 104)
    assert (len(fake.paths("/permissions")), len(fake.paths("/membersByGroupId"))) == (2, 2)
    clock.advance(minutes=2)  # now six minutes old: asked again
    acl_of(c, h, 104)
    assert len(fake.paths("/permissions")) == 4 and len(fake.paths("/membersByGroupId")) == 4
    # an ancestor's restriction changes upstream: seen once its cache has expired
    fake.pages["103"]["users"] = [BOB]
    clock.advance(minutes=6)
    assert acl_of(c, h, 104).readers == {U["bob"]}


def test_the_closure_the_framework_asked_for_fills_the_group_cache(fake, clock):
    c, h = started(fake, clock)
    pairs = c.members(h)
    assert sorted(pairs) == sorted(
        [(GENG, account_ext(ALICE)), (GENG, account_ext(BOB)), (GOPS, account_ext(CAROL))]
    )
    n = len(fake.paths("/membersByGroupId"))
    assert acl_of(c, h, 109).readers == {U["alice"], U["bob"]}
    assert len(fake.paths("/membersByGroupId")) == n  # no second listing of the group


def test_lists_longer_than_one_page_are_read_whole(cf):
    c, fake, h, _ = cf
    sp = fake.spaces["1001"]
    for i in range(7):  # more permission rows than a page, read grants for users
        sp["permissions"].append(
            {
                "id": f"x{i}",
                "principal": {"type": "user", "id": f"7:u{i}"},
                "operation": {"key": "read", "targetType": "space"},
            }
        )
    fake.pages["103"]["users"] = [ALICE] + [f"7:u{i}" for i in range(5)]  # five restricted users
    got = acl_of(c, h, 103).readers
    assert got == {U["alice"], *(u(f"7:u{i}") for i in range(5))}
    assert {x for x in fake.paths("/restriction/byOperation/read")} == {
        f"/ex/confluence/{CLOUD}/wiki/rest/api/content/103/restriction/byOperation/read"
    }
    # 6 users, two to a page: v1 gives no total, so a full last page costs one empty page more
    assert len(fake.paths("/content/103/restriction")) == 4


def test_an_ancestor_chain_that_may_be_cut_or_has_a_bad_row_fails_the_scope(cf):
    c, fake, h, _ = cf
    fake.ancestors["102"] = [{"id": str(i), "type": "page"} for i in range(250)]
    with pytest.raises(SyncError) as e:
        acl_of(c, h, 102)
    assert e.value.reason == "too_deep"
    for bad in ([{"id": "x", "type": "page"}], [{"id": "101"}], [{"id": "101", "type": 5}]):
        fake.ancestors["102"] = bad  # never skipped: a skipped ancestor is a lost restriction
        with pytest.raises(SyncError) as e:
            acl_of(c, h, 102)
        assert e.value.reason == "bad_answer"


# ---- the space readers: the two modes ------------------------------------------------------------


def test_roles_mode_reads_role_assignments_for_roles_that_hold_read_space(cf):
    c, fake, h, _ = cf
    fake.mode = "ROLES"
    # dave and the eng group hold role-viewer; ACCESS_CLASS principals and the poster role grant
    # nobody
    assert acl_of(c, h, 101).readers == OPEN_READERS
    assert acl_of(c, h, 105).readers == {g(GOPS)}
    assert not fake.paths("/spaces/1001/permissions")  # only the mode's own listing is asked
    assert fake.paths("/space-roles") and fake.paths("/spaces/1001/role-assignments")


def test_an_access_class_grants_nobody_and_the_spaces_other_grants_still_apply(cf):
    c, fake, h, _ = cf
    fake.mode = "ROLES"
    fake.spaces["1001"]["role_assignments"] = [
        {"principal": {"principalType": p, "principalId": i}, "roleId": "role-viewer"}
        for p, i in (
            ("ACCESS_CLASS", "anonymous-users"),
            ("ACCESS_CLASS", "authenticated-users"),
            ("ACCESS_CLASS", "all-licensed-users"),
            ("WEIRD", "x"),
        )
    ]
    assert acl_of(c, h, 101).readers == frozenset()  # the space opened to everyone: still nobody
    fake.spaces["1001"]["role_assignments"].append(
        {"principal": {"principalType": "USER", "principalId": DAVE}, "roleId": "role-viewer"}
    )
    conn_confluence._CACHE.clear()
    assert acl_of(c, h, 101).readers == {u(DAVE)}


def test_a_principal_of_another_type_in_permission_mode_grants_nobody(cf):
    c, fake, h, _ = cf
    # p4 in the fixture is a `role` principal with read/space: it adds nobody
    assert all(":r-anyone" not in p for p in acl_of(c, h, 101).readers)


@pytest.mark.parametrize("mode", ["ROLES_TRANSITION", "SOMETHING_NEW", ""])
def test_a_role_mode_that_is_unclear_fails_the_scope_and_guesses_nothing(cf, mode):
    c, fake, h, _ = cf
    fake.mode = mode
    with pytest.raises(SyncError) as e:
        acl_of(c, h, 101)
    assert e.value.reason == "roles_mode"
    assert not fake.paths("/permissions") and not fake.paths("/role-assignments")


def test_a_site_with_no_role_mode_answer_uses_permissions_and_a_refusal_fails_the_scope(cf):
    c, fake, h, _ = cf
    fake.mode = None  # a 404 on /space-role-mode: no roles on this site
    assert acl_of(c, h, 101).readers == OPEN_READERS
    conn_confluence._CACHE.clear()
    fake.status["/space-role-mode"] = 403  # missing scope: the credential, not "no roles"
    with pytest.raises(Denied):
        acl_of(c, h, 101)


# ---- text ----------------------------------------------------------------------------------------


def test_storage_text_drops_macros_markup_and_scripts():
    xhtml = (
        "<h1>Title</h1><p>One &amp; two &lt;3 <b>bold</b></p><ul><li>a</li><li>b</li></ul>"
        "<ac:structured-macro ac:name='x'><ac:parameter>p</ac:parameter>"
        "<ac:rich-text-body><p>inside <ac:structured-macro ac:name='y'/>"
        "deep</p></ac:rich-text-body></ac:structured-macro><p>after</p>"
        "<script>alert(1)</script><ac:link><ri:page ri:content-title='T'/></ac:link>"
        "<![CDATA[ not text ]]>"
    )
    got = storage_text(xhtml)
    assert "Title" in got and "One & two <3 bold" in got and "after" in got
    for gone in ("inside", "deep", "alert", "ac:", "<p>", "not text"):
        assert gone not in got
    assert storage_text(None) == "" and storage_text("<p>" + "x" * 3_000_000)[:3] == "xxx"


def test_text_is_the_page_with_its_title_url_and_time_and_macros_dropped(cf):
    c, fake, h, _ = cf
    it = c.text(h, P[101])
    assert (it.key, it.scope, it.kind, it.title, it.origin) == (
        P[101],
        P[101],
        "page",
        "Handbook",
        "member",
    )
    assert "Welcome to the handbook & the rules." in it.body and "macrosecret" not in it.body
    assert it.url == f"{BASE}/spaces/ENG/pages/101/Handbook" and it.author == ""
    assert it.updated == "2026-12-01T09:00:00.000Z"


def test_the_link_comes_from_the_site_or_a_plain_atlassian_base_and_nowhere_else(fake, clock):
    c = Confluence({k: v for k, v in cfg().items() if k != "site"})  # no `site`: `_links.base`
    h = http_for(fake, clock)
    h.auth = c.auth(BLOB, h)
    assert c.text(h, P[101]).url == f"{BASE}/spaces/ENG/pages/101/Handbook"
    for base in (
        "http://acme.atlassian.net/wiki",
        "https://evil.example/wiki",
        "https://acme.atlassian.net.evil.example/wiki",
        "https://acme.atlassian.net/x",
    ):
        assert c._link_url({"webui": "/spaces/ENG", "base": base}) == ""
    assert c._link_url({"webui": "//evil.example/x", "base": BASE}) == ""
    assert c._link_url({"webui": "/a b", "base": BASE}) == ""
    assert Confluence(cfg())._link_url({"webui": "/spaces/ENG"}) == f"{BASE}/spaces/ENG"
    # a list row has no `base`: the list's own is used, with no site configured too
    c2 = Confluence({k: v for k, v in cfg().items() if k != "site"})
    c2.changes(h, None, 50)
    assert c2.text(h, P[111]).url.startswith(f"{BASE}/spaces/")


@pytest.mark.parametrize("key", ["", "x", "page:", "page:abc", "page:1:2", "repo:101"])
def test_text_of_a_bad_key_is_none(cf, key):
    c, _, h, _ = cf
    assert c.text(h, key) is None


def test_text_of_a_trashed_page_is_none_and_of_a_missing_one_is_gone_for_the_framework(cf):
    c, fake, h, _ = cf
    assert c.text(h, P[112]) is None  # the answer says trashed
    with pytest.raises(NotFound):
        c.text(h, "page:999")
    with pytest.raises(NotFound):
        c.text(h, P[110])  # hidden from us
