"""The Confluence Cloud connector, on a hand-written site
(`tests/fixtures/confluence/*.json`, shapes from Atlassian's v2 and v1 docs, no recorded data).
No network, no sleep: `FakeConf` is `egress.fetch_raw` for auth.atlassian.com and
api.atlassian.com, with cursor paging, the v1 restriction paging, per-path forced statuses and a
record of every call. The unit tests drive the connector through the real `conn_sync._Http`
(status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a fake clock and
the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: cf, clock, fake, world)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: cf, clock, fake, world)
from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from _confluence_fakes import (
    ALICE,
    BLOB,
    BOB,
    CAROL,
    CID,
    CLIENT,
    CLOUD,
    GENG,
    GOPS,
    LEAK,
    OPEN_READERS,
    ORG_KEY,
    SECRET_V,
    P,
    U,
    _clean,
    cf,
    cfg,
    clock,
    fake,
    g,
    http_for,
    keys_of,
    round_,
    run,
    started,
    world,
)
from keepfold_business import conn, conn_atlassian, conn_store, conn_sync
from keepfold_business.conn_atlassian import account_ext
from keepfold_business.conn_confluence import Confluence
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import SyncError

# ---- changes -------------------------------------------------------------------------------------


def test_the_first_round_lists_current_pages_newest_first_with_their_text_in_hand(cf):
    c, fake, h, _ = cf
    got, cursor, n = round_(c, h)
    live = [x for x in got if not x.deleted]
    assert [x.key for x in live] == [
        P[n] for n in (111, 109, 108, 107, 106, 105, 104, 103, 102, 101)
    ]
    assert all(x.scope == x.key and x.updated for x in live)
    assert {x.key for x in got if x.deleted} == {P[112], P[113]}  # trashed and archived: deletions
    assert not fake.paths("/wiki/api/v2/pages/10")  # the text came with the list: no second call
    assert c.text(h, P[101]).body.startswith("Handbook")
    assert json.loads(cursor)["s"] == "2026-12-01T10:40:00.000Z"
    assert all(x.key != "page:110" for x in got)


def test_the_next_round_reads_down_to_the_newest_time_less_two_minutes(cf):
    c, fake, h, _ = cf
    _, cursor, _ = round_(c, h)
    got, cursor2, _ = round_(Confluence(cfg()), h, cursor)
    # nothing changed: only the page inside the two minute overlap comes again
    assert [x.key for x in got if not x.deleted] == [P[111]]
    fake.pages["102"]["modified"] = "2026-12-02T08:00:00.000Z"
    fake.pages["102"]["body"] = "<p>Runbook, edited.</p>"
    got, cursor3, _ = round_(Confluence(cfg()), h, cursor2)
    assert [x.key for x in got if not x.deleted] == [P[102], P[111]]
    assert json.loads(cursor3)["s"] == "2026-12-02T08:00:00.000Z"


def test_a_restriction_change_is_not_a_change_so_only_the_acl_pass_can_see_it(cf):
    c, fake, h, _ = cf
    _, cursor, _ = round_(c, h)
    fake.pages["102"].update(state="VIEW_RESTRICTED", users=[ALICE])  # no `modified` bump
    got, _, _ = round_(Confluence(cfg()), h, cursor)
    assert P[102] not in [x.key for x in got]


def test_a_trashed_or_archived_page_comes_as_a_deletion(cf):
    c, fake, h, _ = cf
    _, cursor, _ = round_(c, h)
    fake.pages["102"]["status"] = "trashed"
    fake.pages["103"]["status"] = "archived"
    got, _, _ = round_(Confluence(cfg()), h, cursor)
    assert {x.key for x in got if x.deleted} >= {P[102], P[103], P[112], P[113]}
    assert P[102] not in [x.key for x in got if not x.deleted]


def test_max_pages_ends_the_round_and_the_cursor_survives_a_small_budget(fake, clock):
    c, h = started(fake, clock, max_pages=4)
    got, _, _ = round_(c, h)
    assert [x.key for x in got if not x.deleted] == [P[n] for n in (111, 109, 108, 107)]
    c, h = started(fake, clock)
    out, cursor, more, n = [], None, True, 0
    while more:  # one row a call
        part, cursor, more = Confluence(cfg()).changes(h, cursor, 1)
        out += part
        n += 1
        assert len(part) <= 1 and n < 200
    assert len([x for x in out if not x.deleted]) == 10


@pytest.mark.parametrize("junk", [None, "", "x", "[]", '{"ph": 9, "n": -1}', '{"s": 5, "nx": []}'])
def test_a_damaged_cursor_starts_the_round_again(cf, junk):
    c, _, h, _ = cf
    got, _, _ = round_(c, h, junk)
    assert len([x for x in got if not x.deleted]) == 10


def test_a_next_link_is_only_a_token_never_a_url_to_follow(cf):
    c, fake, h, _ = cf
    real = fake.v2

    def evil(rows, q, path):
        st, hd, raw = real(rows, q, path)
        d = json.loads(raw)
        if "next" in d["_links"]:
            d["_links"]["next"] = "https://evil.example" + d["_links"]["next"]
        return st, hd, json.dumps(d).encode()

    fake.v2 = evil
    c.scopes(h)
    assert all(host in ("api.atlassian.com", "auth.atlassian.com") for _, host, *_ in fake.calls)
    fake.v2 = lambda rows, q, path: (
        200,
        {},
        json.dumps({"results": rows[:1], "_links": {"next": "/x?nocursor=1"}}).encode(),
    )
    with pytest.raises(SyncError) as e:
        Confluence(cfg()).scopes(h)
    assert e.value.reason == "bad_link"


def test_identities_are_the_active_managed_accounts_and_none_without_the_org_key(fake, clock):
    c, h = started(fake, clock)
    assert sorted(c.identities(h)) == sorted(
        [
            (account_ext(ALICE), "email", "alice@acme.example"),
            (account_ext(BOB), "email", "bob@acme.example"),
            (account_ext(CAROL), "email", "carol@acme.example"),
        ]
    )
    c2, h2 = Confluence(cfg()), http_for(fake, clock)
    h2.auth = c2.auth(json.dumps({"client_id": CLIENT, "client_secret": SECRET_V}).encode(), h2)
    assert c2.identities(h2) == []


def test_the_first_sync_shows_each_person_only_what_confluence_lets_them_read(world):
    r = world.sync()
    assert r["error"] == "none" and r["items"] == 10 and r["scopes_failed"] == 0
    assert world.visible("alice") == keys_of(101, 102, 108, 103, 104, 109)
    assert world.visible("bob") == keys_of(101, 102, 108, 107, 109)
    assert world.visible("carol") == keys_of(105)
    assert world.visible("dave") == keys_of(101, 102, 108)  # a direct reader, not in the group
    assert world.visible("zed") == set() == world.visible("nobody")
    s = world.reader()
    pairs = set(s._q("SELECT grp, member FROM ext_members"))
    s.close()
    assert (g(GENG), U["alice"]) in pairs and (g(GOPS), U["carol"]) in pairs  # X1 wired


def test_a_page_the_service_account_cannot_see_is_never_mirrored(world):
    world.sync()
    assert P[110] not in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    s = world.reader()
    assert not s._q("SELECT 1 FROM scopes WHERE ext = 'page:110'")
    s.close()


def test_the_readers_of_every_page_are_the_acls_of_the_unit_tests_and_never_public(world):
    world.sync()
    assert world.readers_of(P[101]) == OPEN_READERS
    assert world.readers_of(P[104]) == {U["alice"]}
    assert world.readers_of(P[106]) == set() == world.readers_of(P[111])
    assert all("*" not in world.readers_of(k) for k in world.keys())  # noqa: SIM118  # World.keys() is a set method, not a mapping


def test_t32_a_restriction_added_upstream_without_a_modified_change_hides_the_page_in_one_pass(
    world,
):
    world.sync()
    assert P[102] in world.visible("bob") and P[102] in world.visible("dave")
    world.fake.pages["102"].update(state="VIEW_RESTRICTED", users=[ALICE])  # `modified` unchanged
    world.clock.advance(minutes=11)  # one ACL pass
    world.sync()
    assert P[102] in world.visible("alice")
    assert P[102] not in world.visible("bob") and P[102] not in world.visible("dave")
    assert P[101] in world.visible("bob")  # its parent is untouched


def test_a_restriction_added_to_an_ancestor_reaches_its_children_after_the_cache(world):
    world.sync()
    assert P[104] not in world.visible("bob") and P[102] in world.visible("bob")
    world.fake.pages["101"].update(state="VIEW_RESTRICTED", users=[ALICE])  # the root of the tree
    world.clock.advance(minutes=11)
    world.sync()
    assert world.visible("bob") == keys_of(108, 107, 109)  # 101 and 102 are alice's now
    assert {P[101], P[102], P[103], P[104]} <= world.visible("alice")


def test_t32_a_group_change_re_expands_a_restricted_page_and_the_group_closure(world):
    world.sync()
    assert P[109] in world.visible("bob")
    world.fake.groups[GENG]["members"].remove(BOB)
    world.clock.advance(minutes=11)
    world.sync()
    assert P[109] not in world.visible("bob") and P[101] not in world.visible("bob")
    assert world.readers_of(P[109]) == {U["alice"]}
    assert P[109] in world.visible("alice")


def test_a_moved_page_takes_the_acl_of_its_new_ancestors_and_space(world):
    world.sync()
    f = world.fake
    f.pages["102"].update(parentId="103", parentType="page")  # under the restricted page
    f.pages["105"].update(spaceId="1001")  # from operations to engineering
    f.pages["104"].update(parentId="102")  # still below 103 through 102
    world.clock.advance(minutes=11)
    world.sync()
    assert world.readers_of(P[102]) == {U["alice"]}
    assert world.readers_of(P[105]) == OPEN_READERS and P[105] not in world.visible("carol")
    f.pages["102"].update(parentId=None, parentType=None)  # and back out: 104 follows it (via 102)
    world.clock.advance(minutes=11)
    world.sync()
    assert world.readers_of(P[102]) == OPEN_READERS == world.readers_of(P[104])


def test_a_page_trashed_upstream_leaves_by_the_changes_pass_before_any_acl_pass(world):
    world.sync()
    f = world.fake
    f.pages["102"].update(status="trashed")
    world.clock.advance(minutes=6)  # the changes pass is due (5 min), the scopes pass is not (10)
    r = world.sync()
    assert r["deleted"] == 1 and P[102] not in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    assert P[102] not in world.visible("dave") and P[101] in world.visible("dave")


def test_a_purged_page_is_removed_by_the_scopes_pass_and_by_the_reconcile_alone(world):
    world.sync()
    world.fake.pages["101"]["status"] = "current"
    del world.fake.pages["101"]  # purged: no trash feed has it, the listing lacks it
    world.clock.advance(minutes=11)
    world.sync()
    assert P[101] not in world.keys() and P[102] in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    # the reconcile on its own: the scope is still known, the listing no longer has the page
    del world.fake.pages["102"]
    st = ConnStore.writer(world.root, CID, "confluence", world.clock)
    run = conn_sync._Run(
        world.root,
        CID,
        st,
        conn.settings({}),
        clock=world.clock,
        mono=lambda: 0.0,
        turn_s=20.0,
        suppressed=set(),
    )
    c = Confluence(cfg())
    run.http = conn_sync._Http(run, c.hosts(), world.fake, True, None)
    run.http.auth = c.auth(BLOB, run.http)
    assert P[102] in {r[0] for r in st._q("SELECT ext FROM items")}
    conn_sync._reconcile_pass(run, c, 1, [P[102]])
    assert P[102] not in {r[0] for r in st._q("SELECT ext FROM items")}
    assert run.n["deleted"] == 1 and P[103] in {r[0] for r in st._q("SELECT ext FROM items")}
    st.close()


def test_a_reconcile_that_cannot_finish_deletes_nothing(world):
    world.sync()
    st = ConnStore.writer(world.root, CID, "confluence", world.clock)
    run = conn_sync._Run(
        world.root,
        CID,
        st,
        conn.settings({}),
        clock=world.clock,
        mono=lambda: 0.0,
        turn_s=20.0,
        suppressed=set(),
    )
    c = Confluence(cfg())
    run.http = conn_sync._Http(run, c.hosts(), world.fake, True, None)
    run.http.auth = c.auth(BLOB, run.http)
    world.fake.pages.clear()
    world.fake.status["/wiki/api/v2/pages"] = 500
    conn_sync._reconcile_pass(run, c, 1, [P[101], P[102]])
    assert run.failed == {"server": 2} and run.n["deleted"] == 0
    assert len(st._q("SELECT ext FROM items")) == 10
    st.close()


def test_the_job_reconciles_hourly_by_default(world):
    world.sync()
    s = world.reader()
    t0 = s.get_cursor(f"rec:{P[101]}")
    s.close()
    world.clock.advance(minutes=59)
    world.sync()
    world.clock.advance(minutes=2)
    world.sync()
    s = world.reader()
    t1 = s.get_cursor(f"rec:{P[101]}")
    s.close()
    assert t1 != t0


def test_a_failing_page_fails_that_scope_only_and_its_last_acl_stands_until_stale(world):
    world.sync()
    world.fake.pages["102"].update(state="VIEW_RESTRICTED", users=[ALICE])
    world.fake.pages["109"].update(groups=[], users=[BOB])
    world.fake.status["/pages/102/restriction-state"] = 500
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and world.readers_of(P[109]) == {U["bob"]}  # the others moved
    assert P[102] in world.visible("dave")  # its last good ACL stands
    s = world.reader()
    assert {x["ext"]: x["err"] for x in s.scopes()}[P[102]] == "server"
    s.close()
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert P[102] not in world.visible("dave") and P[101] in world.visible("dave")


def test_a_dead_job_hides_every_page_at_the_stale_bound(world):
    world.sync()
    assert world.visible("alice")
    world.clock.advance(minutes=61)  # nothing syncs
    assert world.visible("alice") == set() == world.visible("dave")


def test_a_group_closure_that_goes_stale_hides_group_grants_but_not_direct_ones(world):
    world.sync()
    world.fake.status["/wiki/rest/api/group"] = 500  # the closure cannot be read any more
    for _ in range(5):  # past stale_after (60 min)
        world.clock.advance(minutes=14)
        world.sync()
    assert P[101] not in world.visible("bob") and P[101] in world.visible("dave")  # u: stays


def test_a_429_pauses_the_job_from_retry_after(world):
    world.sync()
    world.clock.advance(minutes=6)
    world.fake.status["/wiki/api/v2/pages"] = 429
    r = world.sync()
    assert r["error"] == "rate_limited"
    s = world.reader()
    assert s.get_cursor("sync:next_at") == conn_store.stamp(world.clock() + timedelta(seconds=120))
    s.close()
    n = len(world.fake.calls)
    world.clock.advance(seconds=119)
    assert world.sync() is None and len(world.fake.calls) == n
    world.fake.status.clear()
    world.clock.advance(seconds=2)
    assert world.sync()["error"] == "none"


def test_t23_a_public_link_and_an_open_space_grant_nobody_and_no_link_is_ever_asked(world):
    f = world.fake
    f.pages["101"]["public_link"] = True  # a public link has no API: the mirror never knows
    f.mode = "ROLES"
    f.spaces["1001"]["role_assignments"] = [
        {
            "principal": {"principalType": "ACCESS_CLASS", "principalId": "anonymous-users"},
            "roleId": "role-viewer",
        }
    ]
    world.sync()
    assert world.readers_of(P[101]) == set() and world.visible("nobody") == set()
    assert all(world.visible(w) == set() for w in ("alice", "bob", "dave", "zed"))
    assert not [p for p in f.paths() if "public" in p or "share" in p]
    s = world.reader()
    assert not s._q("SELECT 1 FROM readers WHERE principal = '*'")
    s.close()


def test_no_secret_and_no_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    world.fake.status["/pages/103/restriction-state"] = 500
    r = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert errs[P[103]] == "server"
    world.fake.status.clear()
    world.fake.status["/pages/104/ancestors"] = 403  # the token is dropped and bought again
    world.clock.advance(minutes=11)
    r2 = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    world.sync()  # the next turn buys a new token
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2)
    for secret in (SECRET_V, ORG_KEY, LEAK, "cf-token-"):
        assert secret.encode() not in blobs and secret not in logs
    assert len(world.fake.valid) >= 2  # a refused token was dropped: another one was bought
    assert all(
        h.get("authorization", "").startswith("Bearer cf-token-")
        for _, host, p, _, h in world.fake.calls
        if host == "api.atlassian.com" and not p.startswith("/admin/")
    )


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500, 503])
def test_an_error_names_a_reason_never_the_body_a_secret_a_token_or_a_url(fake, clock, status):
    c, h = started(fake, clock)
    fake.status["/wiki/api/v2/pages"] = status
    with pytest.raises(Exception) as e:  # whichever typed error the framework makes of it
        c.scopes(h)
    fake.status.clear()
    fake.status["/oauth/token"] = status  # the token call fails too
    conn_atlassian._TOKENS.clear()
    with pytest.raises(Exception) as e2:
        Confluence(cfg()).auth(BLOB, http_for(fake, clock))
    for err in (e.value, e2.value):
        text = f"{err!s} {err!r} {getattr(err, 'reason', '')}"
        for bad in (
            LEAK,
            SECRET_V,
            ORG_KEY,
            CLIENT,
            "cf-token",
            "https://",
            "atlassian.com",
            CLOUD,
        ):
            assert bad not in text
