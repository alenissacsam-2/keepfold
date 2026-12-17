"""The Jira Cloud connector, on a hand-written site (`tests/fixtures/jira/world.json`,
shapes from Atlassian's v3 OpenAPI file, no recorded data). No network, no sleep: `FakeJira` is
`egress.fetch_raw` for auth.atlassian.com and api.atlassian.com, with offset paging, JQL search with
page tokens (the account's time zone is +0530, as Jira reads JQL minutes in it), per-path forced
statuses and a record of every call. The unit tests drive the connector through the real
`conn_sync._Http` (status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a
fake clock and the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: world)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: world)
from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

from _jira_fakes import (
    ALICE,
    BOB,
    ENG_READERS,
    GDEV,
    GOPS,
    GUS,
    LEAK,
    ORG_KEY,
    SECRET_V,
    I,
    U,
    _clean,
    g,
    keys_of,
    run,
    stamp_of,
    u,
    world,
)
from keepfold_business import conn_store


def test_the_first_sync_shows_each_person_only_what_jira_lets_them_browse(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 1  # the team-managed project
    assert world.keys() == keys_of(301, 302, 304, 305, 307)  # no level, no unknown field
    assert world.visible("alice") == keys_of(301, 302) == world.visible("bob")  # their group
    assert world.visible("carol") == keys_of(301, 302, 304)  # the ops group, also a role actor
    assert world.visible("dave") == keys_of(301, 302) == world.visible("erin")  # a user; a role
    assert world.visible("fay") == keys_of(301, 302)  # the project lead
    assert world.visible("gus") == set() == world.visible("zed") == world.visible("nobody")
    s = world.reader()
    pairs = set(s._q("SELECT grp, member FROM ext_members"))
    s.close()
    assert (g(GDEV), U["alice"]) in pairs and (g(GOPS), U["carol"]) in pairs  # X1 wired


def test_the_readers_of_every_project_are_the_computed_acls_and_never_public(world):
    world.sync()
    assert world.readers_of("project:10000") == ENG_READERS
    assert world.readers_of("project:10001") == {g(GOPS)}
    assert world.readers_of("project:10002") == set()  # anyone and applicationRole: nobody
    assert world.readers_of("project:10003") == set()  # no scheme: no ACL at all
    s = world.reader()
    assert not s._q("SELECT 1 FROM readers WHERE principal = '*'")
    s.close()


def test_a_project_the_account_cannot_browse_is_never_mirrored(world):
    world.sync()
    s = world.reader()
    assert not s._q("SELECT 1 FROM scopes WHERE ext = 'project:10004'")
    s.close()


def test_a_group_member_removed_upstream_loses_read_at_the_closure_refresh(world):
    world.sync()
    assert I[301] in world.visible("bob")
    world.fake.groups[GDEV]["members"].remove(BOB)
    world.clock.advance(minutes=11)
    world.sync()
    assert world.visible("bob") == set() and I[301] in world.visible("alice")


def test_a_user_added_to_a_group_gains_read_at_the_same_refresh(world):
    world.sync()
    assert world.visible("gus") == set()
    world.fake.groups[GDEV]["members"].append(GUS)
    world.clock.advance(minutes=11)
    world.sync()
    assert world.visible("gus") == keys_of(301, 302)


def test_a_scheme_change_is_seen_at_the_next_acl_pass(world):
    world.sync()
    assert I[304] not in world.visible("alice")
    world.fake.schemes["20001"].append(
        {
            "permission": "BROWSE_PROJECTS",
            "holder": {"type": "user", "value": ALICE, "user": {"accountId": ALICE}},
        }
    )
    world.fake.schemes["20000"][:] = [
        x
        for x in world.fake.schemes["20000"]
        if x["holder"].get("type") != "group" or x["holder"]["value"] != GDEV
    ]
    world.clock.advance(minutes=11)
    world.sync()
    assert world.readers_of("project:10001") == {g(GOPS), u(ALICE)}
    assert I[304] in world.visible("alice") and I[301] not in world.visible("bob")


def test_an_issue_with_a_security_level_is_never_mirrored_and_one_that_gains_a_level_is_deleted(
    world,
):
    world.sync()
    assert I[303] not in world.keys() and I[306] not in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    assert I[302] in world.visible("alice")
    world.fake.issues["302"].update(
        updated=stamp_of("17:36"), security={"id": "1", "name": "Staff"}
    )
    world.clock.advance(minutes=6)  # the changes pass is due (5 min), the scopes pass is not (10)
    r = world.sync()
    assert r["deleted"] == 1 and I[302] not in world.keys() and I[301] in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    assert I[302] not in world.visible("alice")
    world.fake.issues["302"].update(updated=stamp_of("17:50"), security=None)  # the level is lifted
    world.clock.advance(minutes=6)
    world.sync()
    assert I[302] in world.keys() and I[302] in world.visible("alice")  # noqa: SIM118  # World.keys() is a set method, not a mapping


def test_a_level_added_with_no_change_of_the_updated_time_is_found_by_the_reconcile(world):
    world.sync()
    world.fake.issues["301"]["security"] = {"id": "1", "name": "Staff"}  # `updated` unchanged
    run, left = world.reconcile("project:10000")
    assert I[301] not in left and I[302] in left and run.n["deleted"] == 1


def test_a_moved_issue_changes_scope_and_takes_the_new_projects_readers(world):
    world.sync()
    assert world.scope_of(I[302]) == "project:10000" and I[302] in world.visible("alice")
    world.fake.issues["302"].update(project="10001", key="OPS-2", updated=stamp_of("17:37"))
    world.clock.advance(minutes=6)
    world.sync()
    assert world.scope_of(I[302]) == "project:10001"
    assert I[302] not in world.visible("alice") and I[302] in world.visible("carol")


def test_a_move_into_a_project_the_account_cannot_see_removes_the_issue_by_the_reconcile(world):
    world.sync()
    world.fake.issues["302"].update(project="10004", updated=stamp_of("17:38"))  # not browsable
    run, left = world.reconcile("project:10000")
    assert I[302] not in left and I[301] in left


def test_a_deleted_issue_is_removed_by_the_reconcile_alone(world):
    world.sync()
    del world.fake.issues["302"]  # there is no deletion feed: only the listing shows it
    world.clock.advance(minutes=6)
    world.sync()
    assert I[302] in world.keys()  # the changes pass cannot know  # noqa: SIM118  # World.keys() is a set method, not a mapping
    run, left = world.reconcile("project:10000")
    assert I[302] not in left and I[301] in left and run.n["deleted"] == 1
    assert I[302] not in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping


def test_the_job_reconciles_hourly_by_default_and_removes_a_deleted_issue(world):
    world.sync()
    s = world.reader()
    t0 = s.get_cursor("rec:project:10000")
    s.close()
    del world.fake.issues["302"]
    world.clock.advance(minutes=59)
    world.sync()
    assert I[302] in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping
    world.clock.advance(minutes=2)
    world.sync()
    s = world.reader()
    t1 = s.get_cursor("rec:project:10000")
    s.close()
    assert t1 != t0 and I[302] not in world.keys() and I[301] in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping


def test_a_reconcile_that_cannot_finish_deletes_nothing(world):
    world.sync()
    world.fake.issues.clear()
    world.fake.status["/search/jql"] = 500
    run, left = world.reconcile("project:10000", "project:10001")
    assert run.failed == {"server": 2} and run.n["deleted"] == 0 and len(left) == 5


def test_a_failing_project_fails_that_scope_only_and_its_last_acl_stands_until_stale(world):
    world.sync()
    world.fake.schemes["20001"][0]["holder"] = {
        "type": "user",
        "value": ALICE,
        "user": {"accountId": ALICE},
    }
    world.fake.schemes["20000"].append(
        {
            "permission": "BROWSE_PROJECTS",
            "holder": {"type": "user", "value": GUS, "user": {"accountId": GUS}},
        }
    )
    world.fake.status["/project/10001/permissionscheme"] = 500
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 2  # the team-managed one still fails too
    assert u(GUS) in world.readers_of("project:10000")  # the others moved
    assert I[304] in world.visible("carol")  # its last good ACL stands
    s = world.reader()
    assert {x["ext"]: x["err"] for x in s.scopes()}["project:10001"] == "server"
    s.close()
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert I[304] not in world.visible("carol") and I[301] in world.visible("carol")


def test_a_dead_job_hides_every_issue_at_the_stale_bound(world):
    world.sync()
    assert world.visible("alice")
    world.clock.advance(minutes=61)  # nothing syncs
    assert world.visible("alice") == set() == world.visible("dave")


def test_a_group_closure_that_goes_stale_hides_group_grants_but_not_direct_ones(world):
    world.sync()
    world.fake.status["/rest/api/3/group/bulk"] = 500  # the closure cannot be read any more
    for _ in range(5):
        world.clock.advance(minutes=14)
        world.sync()
    assert I[301] not in world.visible("alice") and I[301] in world.visible("dave")  # u: stays


def test_a_429_pauses_the_job_from_retry_after(world):
    world.sync()
    world.clock.advance(minutes=6)
    world.fake.status["/search/jql"] = 429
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


def test_t23_anyone_grants_nobody_so_an_open_project_stays_invisible_to_everyone(world):
    world.sync()
    assert I[305] in world.keys()  # mirrored, but with no reader  # noqa: SIM118  # World.keys() is a set method, not a mapping
    assert all(I[305] not in world.visible(w) for w in ("alice", "bob", "carol", "dave", "gus"))
    s = world.reader()
    assert not s._q("SELECT 1 FROM readers WHERE principal = '*'")
    s.close()


def test_a_restricted_or_internal_comment_never_reaches_a_stored_body(world):
    world.sync()
    s = world.reader()
    body = s._q("SELECT body FROM items WHERE ext = ?", (I[301],))[0][0]
    s.close()
    assert "publiccomment" in body and "pipelinecanary" in body
    assert "secretcomment" not in body and "internalcomment" not in body


def test_no_secret_and_no_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    world.fake.status["/project/10001/permissionscheme"] = 500
    r = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert errs["project:10001"] == "server" and errs["project:10003"] == "missing"
    world.fake.status.clear()
    world.fake.status["/search/jql"] = 401  # the token is dropped and bought again
    world.clock.advance(minutes=11)
    r2 = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    r2 = repr(r2) + repr(world.sync())
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2)
    for secret in (SECRET_V, ORG_KEY, LEAK, "jr-token-"):
        assert secret.encode() not in blobs and secret not in logs
    assert len(world.fake.valid) >= 2  # a refused token was dropped: another one was bought
