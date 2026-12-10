"""R47 F1b: connector framework follow-ups (plan R47-R50 X1, X6, lead decision L4).

- the ACL and reconcile passes: a `Transient` or a bug in ONE scope fails that scope only (its last
  good ACL stands to the stale bound); the others update; the audit counts the reason words.
  `RateLimited` and `Stop` still end the turn; a failing scope listing still fails the pass.
- L4 `register(email_verified=False)`: an `email` identity maps only for a team domain (the union
  of the `domains` of the OIDC and SAML entries); none listed grants nobody; admin mappings work.
- the group closure is ignored at read time once its `members:verified_at` is past `stale_after`,
  even with the sync job dead.

The kit's fake kind and clock; no network, no sleep."""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest
from keepfold_business import audit, conn, conn_ids, conn_store, conn_sync
from keepfold_business.conn_store import ConnStore
from test_conn_hooks import G, Grp, closure
from test_conn_sync import CID, U1, U2, U3, Web, World, _env  # noqa: F401 (_env is autouse)


class Flaky(Web):
    """`up.acl_err` and `up.keys_err`: {scope: exception} raised for that scope's call."""

    def acl(self, http, scope, etag):
        if e := self.up.acl_err.get(scope):
            raise e
        return super().acl(http, scope, etag)

    def keys(self, http, scope):
        if e := self.up.keys_err.get(scope):
            raise e
        return super().keys(http, scope)


def records(root):
    audit.flush(root)
    return audit.rows(root, {"action": "connector.sync"}, limit=1000)[::-1]


@pytest.fixture
def flaky(team_root):
    """Three scopes a, b, c (read by U1); every scope's ACL is then changed to U2, so the next ACL
    pass has three new ACLs to take."""
    w = World(team_root, cls=Flaky)
    w.up.acl_err, w.up.keys_err = {}, {}
    for s in "abc":
        w.up.scope(f"repo:{s}", [U1])
        w.up.add(f"issue:{s}:1", f"repo:{s}")
    assert w.sync()["error"] == "none"
    for s in "abc":
        w.up.scope(f"repo:{s}", [U2])
    w.advance(minutes=11)
    return w


# ---- 1. the ACL pass --------------------------------------------------------------------------

@pytest.mark.parametrize(("exc", "word"), [(conn_sync.Transient("network"), "network"),
                                           (RuntimeError("boom SECRET-TEXT"), "runtimeerror"),
                                           (conn_sync.Denied(), "denied")])
def test_one_failing_scope_fails_only_that_scope_and_the_audit_counts_its_word(flaky, exc, word):
    w = flaky
    w.up.acl_err = {"repo:a": exc}  # the first scope in order: the old code stopped here
    r = w.sync()
    assert r["acls"] == 2 and r["scopes_failed"] == 1 and r["error"] == "none"
    assert w.keys(U2) == {"issue:b:1", "issue:c:1"}  # b and c took their new ACL
    assert w.keys(U1) == {"issue:a:1"}  # a keeps its last good ACL: U1 still reads it
    row = next(x for x in w.store().scopes() if x["ext"] == "repo:a")
    assert row["state"] == "ok" and row["err"] == word and row["fails"] == 1
    rec = records(w.root)[-1]["meta"]
    assert rec[f"fail_{word}"] == 1 and rec["acls"] == 2
    assert "SECRET-TEXT" not in json.dumps(records(w.root))


def test_a_failed_scope_heals_at_the_next_pass_and_a_steady_failure_is_audited_once(flaky):
    w = flaky
    w.up.acl_err = {"repo:a": conn_sync.Transient("network")}
    w.sync()
    n = len(records(w.root))
    w.advance(minutes=11)
    w.sync()  # the same failure again: no new audit record for it
    assert len(records(w.root)) == n
    w.up.acl_err = {}
    w.advance(minutes=11)
    assert w.sync()["scopes_failed"] == 0
    assert w.keys(U2) == {"issue:a:1", "issue:b:1", "issue:c:1"} and w.keys(U1) == set()
    assert len(records(w.root)) == n + 1  # the recovery is a change, so it is audited


def test_a_scope_that_keeps_failing_hides_at_stale_after_like_a_denied_one(flaky):
    w = flaky
    w.up.acl_err = {"repo:a": RuntimeError("boom")}
    for _ in range(5):
        w.sync()
        w.advance(minutes=11)
    assert w.keys(U1) == set() and w.keys(U2) == {"issue:b:1", "issue:c:1"}  # a is stale: hidden


def test_two_words_in_one_pass_are_counted_each(flaky):
    w = flaky
    net = conn_sync.Transient("network")
    w.up.acl_err = {"repo:a": net, "repo:b": net, "repo:c": RuntimeError("x")}
    r = w.sync()
    assert r["scopes_failed"] == 3 and r["acls"] == 0
    rec = records(w.root)[-1]["meta"]
    assert (rec["fail_network"], rec["fail_runtimeerror"]) == (2, 1)


def test_a_rate_limit_or_a_stop_in_a_scope_still_ends_the_turn(flaky):
    w = flaky
    w.up.acl_err = {"repo:b": conn_sync.RateLimited(w.clock() + timedelta(seconds=30))}
    assert w.sync()["error"] == "rate_limited"
    assert w.keys(U2) == {"issue:a:1"}  # a landed, b stopped the turn, c waits for the next one
    w.up.acl_err = {"repo:b": conn_sync.Stop("budget")}
    w.advance(minutes=1)
    assert w.sync()["error"] == "budget"


def test_a_failing_scope_listing_still_fails_the_whole_pass(flaky, monkeypatch):
    w = flaky
    monkeypatch.setattr(Flaky, "scopes", lambda self, http: (_ for _ in ()).throw(
        conn_sync.Transient("network")))
    w.advance(minutes=10)
    r = w.sync()
    assert r["error"] == "network" and r["acls"] == 0 and w.keys(U2) == set()


# ---- 1b. the reconcile pass -------------------------------------------------------------------

def test_one_failing_scope_in_a_reconcile_fails_only_that_scope(team_root):
    w = World(team_root, cfg={"stale_after_minutes": 180, "reconcile_every_minutes": 60},
              cls=Flaky)
    w.stale = timedelta(minutes=180)
    w.up.acl_err, w.up.keys_err = {}, {}
    for s in "abc":
        w.up.scope(f"repo:{s}", [U1])
        w.up.add(f"issue:{s}:1", f"repo:{s}")
        w.up.add(f"issue:{s}:2", f"repo:{s}")
    w.sync()
    for s in "abc":  # silent deletions, no change event
        del w.up.items[f"issue:{s}:2"]
    w.up.keys_err = {"repo:a": conn_sync.Transient("network")}
    w.advance(minutes=61)
    r = w.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 1
    assert w.stored() == {"issue:a:1", "issue:a:2", "issue:b:1", "issue:c:1"}  # a not reconciled
    assert records(w.root)[-1]["meta"]["fail_network"] == 1
    w.up.keys_err = {"repo:b": RuntimeError("boom")}
    w.advance(minutes=61)
    w.sync()
    assert w.stored() == {"issue:a:1", "issue:b:1", "issue:c:1"}  # a healed, b's bug skipped c


# ---- 2. L4: unverified upstream emails need a team domain --------------------------------------

@pytest.fixture
def mapped(team_root):
    """A kind that does not vouch for emails; two users; the upstream names three emails."""
    def build(verified=False):
        w = World(team_root, cls=Web)
        k = conn.KINDS["fake"]
        conn.KINDS["fake"] = conn.Kind(k.check, k.make, k.defaults, verified)
        w.a = w.team.users_add("a@firm.test")
        w.b = w.team.users_add("b@other.test")
        w.up.idents = [("1", "email", "a@firm.test"), ("2", "email", "B@Other.test")]
        return w
    return build


def maps(w):
    return {r["ext"]: (r["user_id"], r["how"]) for r in w.team.conn_ids_list(cid=CID)}


def test_an_unverified_email_maps_only_for_a_team_domain(mapped):
    w = mapped()
    w.sync(team_domains=frozenset({"firm.test"}))
    assert maps(w) == {"1": (w.a, "email")}  # other.test is not a team domain: nobody
    assert conn_ids.caller_principals(w.team, CID, w.b) == {"*"}
    w.advance(hours=2)
    w.sync(team_domains=frozenset({"firm.test", "other.test"}))
    assert maps(w) == {"1": (w.a, "email"), "2": (w.b, "email")}


@pytest.mark.parametrize("kw", [{}, {"team_domains": frozenset()}])
def test_no_listed_domain_grants_nobody_but_an_admin_mapping_still_works(mapped, kw):
    w = mapped()
    conn_ids.admin_map(w.root, w.team, "cli", "cli", CID, w.b, ext="3")
    w.sync(**kw)
    assert maps(w) == {"3": (w.b, "admin")}
    assert conn_ids.caller_principals(w.team, CID, w.a) == {"*"}
    assert conn.principal(CID, "u", "3") in conn_ids.caller_principals(w.team, CID, w.b)


def test_a_verified_kind_is_unchanged_with_or_without_team_domains(mapped):
    w = mapped(verified=True)
    w.sync()
    assert maps(w) == {"1": (w.a, "email"), "2": (w.b, "email")}


def test_the_idp_source_is_not_an_email_claim(mapped):
    w = mapped()
    w.up.idents = [("1", "idp", "a@firm.test")]
    w.sync()
    assert maps(w) == {"1": (w.a, "idp")}


def test_register_takes_email_verified_and_it_defaults_true(monkeypatch):
    monkeypatch.setattr(conn, "KINDS", dict(conn.KINDS))
    conn.register("loose", lambda rest: {}, lambda cfg: None, email_verified=False)
    conn.register("tight", lambda rest: {}, lambda cfg: None)
    assert conn.KINDS["loose"].email_verified is False and conn.KINDS["tight"].email_verified
    assert conn.find_kind("github").email_verified and conn.find_kind("slack").email_verified
    with pytest.raises(ValueError):
        conn.register("odd", lambda rest: {}, lambda cfg: None, email_verified="no")
    assert "odd" not in conn.KINDS


def test_team_domains_are_the_union_of_oidc_and_saml_domains():
    cfg = SimpleNamespace(
        oidc=({"issuer": "x", "domains": ["Firm.Test", " a.test "]}, {"issuer": "y"}, "junk"),
        saml=({"domains": ["firm.test", "b.test", 5, ""]}, {"domains": "c.test"}))
    assert conn_ids.team_domains(cfg) == {"firm.test", "a.test", "b.test"}
    assert conn_ids.team_domains(SimpleNamespace(oidc=(), saml=())) == frozenset()


def test_the_job_hands_the_team_domains_to_every_tick(team_root, monkeypatch):
    seen = {}
    monkeypatch.setattr(conn_sync, "sync_all", lambda root, **kw: seen.update(kw) or {})
    cfg = SimpleNamespace(zero_egress=True, zero_egress_except_connectors=(),
                          oidc=({"domains": ["firm.test"]},), saml=())
    conn_sync.job(team_root, cfg).fn()
    assert seen["team_domains"] == {"firm.test"}


# ---- 3. read-side closure freshness ------------------------------------------------------------

@pytest.fixture
def g(team_root):
    w = World(team_root, cfg={"stale_after_minutes": 30}, cls=Grp)
    w.stale = timedelta(minutes=30)
    w.up.groups, w.up.members_err, w.up.members_hook = {"eng": ["1"]}, None, None
    w.up.scope("repo:1", [G, U2])
    w.up.add("issue:1:1", "repo:1")
    w.sync()
    assert w.keys(U1) == {"issue:1:1"}
    return w


def keep_scope_fresh(w):
    """What a working ACL pass does, without a turn: confirm the scope now (the closure is not)."""
    s = ConnStore.writer(w.root, CID, "fake", w.clock)
    try:
        assert s.confirm("repo:1")
    finally:
        s.close()


def test_a_dead_job_stops_a_group_grant_at_read_time_when_the_closure_is_stale(g):
    g.advance(minutes=29, seconds=59)
    assert g.keys(U1) == {"issue:1:1"}  # inside the bound
    g.advance(seconds=2)
    keep_scope_fresh(g)  # the scope's own ACL is fresh; only the closure is past `stale_after`
    assert g.keys(U1) == set()  # no turn ran, so `_expire` never emptied it: the read path does
    assert g.keys(U2) == {"issue:1:1"} and g.keys(U3) == set()  # a direct grant stays
    assert closure(g) == {(G, U1)}  # the rows are still there: only the read ignores them


def test_a_new_whole_closure_makes_the_group_grant_read_again(g):
    g.advance(minutes=31)
    keep_scope_fresh(g)
    assert g.keys(U1) == set()
    g.sync()  # the job is back: `members` answers, the stamp is new
    assert g.keys(U1) == {"issue:1:1"}


def test_the_read_check_covers_search_and_the_recall_scope_join(g):
    g.advance(minutes=31)
    keep_scope_fresh(g)
    s = g.store()
    try:
        assert s.search([U1], "alpha", stale_after=g.stale) == []
        assert s._read_rows(conn_store._SIDS, s._params([U1], g.stale)) == []
        assert s._read_rows(conn_store._SIDS, s._params([U2], g.stale)) != []
    finally:
        s.close()


def test_the_stale_closure_check_logs_nothing(g, caplog):
    g.advance(minutes=31)
    with caplog.at_level(logging.DEBUG):
        g.keys(U1)
    assert not [r for r in caplog.records if "members" in r.getMessage()]
