"""R47 F1: the connector framework hooks (plan R47-R50 X1, X2, X3, X6 and the ACL-pass resume).

- X1 `members`: a kind's flat group closure grants through `g:` readers; a failed, partial or
  oversize call never widens it; one nothing has confirmed for `stale_after` is emptied; a kind
  without the hook is untouched.
- X2 `limited(status, body)`: a rate limit said in a 200, 400 or 403 body is `RateLimited`.
- X3 `auth=False`: no auth header on that call; the URL never reaches a log, error or file.
- X6 `register(defaults=...)`: a COMMON key default per kind, range-checked, stored in the config.
- an ACL pass over more scopes than one turn's budget finishes over several turns.

A fake kind and the fake clock from the kits; no network, no sleep."""

from __future__ import annotations

import itertools
import logging
import time
from datetime import timedelta
from functools import partial
from types import MappingProxyType

import conn_kit
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from keepfold_business import conn, conn_sync
from keepfold_business import egress as net
from keepfold_business.conn_store import ConnStore, stamp
from test_conn_sync import CID, U1, U2, U3, Web, World, _env  # noqa: F401 (_env is autouse)

from keepfold import credstore

G = conn.principal(CID, "g", "eng")
G2 = conn.principal(CID, "g", "ops")
STALE30 = timedelta(minutes=30)


class Grp(Web):
    """A kind with the X1 hook: the closure comes from `up.groups` ({group: [user ext]}), or from
    `up.members_hook()` when set, or fails with `up.members_err`."""

    def members(self, http):
        self._hit(http, "members")
        if self.up.members_err:
            raise self.up.members_err
        if self.up.members_hook:
            return self.up.members_hook()
        return [(g, u) for g, us in self.up.groups.items() for u in us]


class Lim(Web):
    """A kind with the X2 hook: `up.lim(status, body)` answers, and records what it was asked."""

    def limited(self, status, body):
        self.up.asked.append((status, len(body)))
        return self.up.lim(status, body)


def closure(w) -> set[tuple[str, str]]:
    s = w.store()
    try:
        return {tuple(r) for r in s._q("SELECT grp, member FROM ext_members")}
    finally:
        s.close()


@pytest.fixture
def g(team_root):
    """A `Grp` connector (stale after 30 min): repo:1 is read by group eng and by U2 directly."""
    w = World(team_root, cfg={"stale_after_minutes": 30}, cls=Grp)
    w.stale = STALE30
    w.up.groups, w.up.members_err, w.up.members_hook = {"eng": ["1"]}, None, None
    w.up.scope("repo:1", [G, U2])
    w.up.add("issue:1:1", "repo:1")
    return w


# ---- X1: the group closure ----


def test_group_grant_works_through_members(g):
    r = g.sync()
    assert r["error"] == "none"
    assert closure(g) == {(G, U1)}
    assert g.keys(U1) == {"issue:1:1"}  # U1 is in eng
    assert g.keys(U3) == set()  # nobody else; U2 is a direct reader, not via the group
    assert g.keys(U2) == {"issue:1:1"}


def test_a_member_removed_upstream_loses_read_at_the_next_pass(g):
    g.sync()
    g.up.groups = {"eng": ["3"]}
    g.advance(minutes=11)
    g.sync()
    assert closure(g) == {(G, U3)}
    assert g.keys(U1) == set() and g.keys(U3) == {"issue:1:1"}


def test_a_group_reader_without_a_members_call_reads_nothing(team_root):
    w = World(team_root, cls=Web)  # a kind with no `members`: a `g:` reader is dead weight
    w.up.scope("repo:1", [G])
    w.up.add("issue:1:1", "repo:1")
    w.sync()
    assert w.keys(U1) == set() and closure(w) == set() and w.cursor("members:on") is None


def test_a_failed_call_keeps_the_old_closure_until_stale_after_then_empties_it(g):
    g.sync()
    g.up.members_err = conn_sync.Transient("network")
    for minutes in (11, 22):  # inside stale_after (30): the last whole closure stands
        g.advance(minutes=11)
        assert g.sync()["error"] == "network"
        assert g.keys(U1) == {"issue:1:1"}, minutes
    g.advance(minutes=11)  # 33 min since the last success
    g.sync()
    assert closure(g) == set() and g.cursor("members:verified_at") == ""
    assert g.keys(U1) == set()  # the group grant hides ...
    assert g.keys(U2) == {"issue:1:1"}  # ... a direct grant stays, its ACL is still verified
    g.up.members_err = None  # upstream is back: the closure and the grant come back
    g.advance(minutes=11)
    g.sync()
    assert closure(g) == {(G, U1)} and g.keys(U1) == {"issue:1:1"}


def test_the_closure_empties_during_a_pause_and_with_no_credential(g):
    g.sync()
    g.advance(minutes=11)
    g.up.members_err = conn_sync.RateLimited(g.clock() + timedelta(hours=1))
    g.sync()  # paused for an hour from here
    assert closure(g) == {(G, U1)}
    g.advance(minutes=20)  # 31 min since the last success, 40 min of the pause left
    assert g.sync() is None  # still paused ...
    assert closure(g) == set()  # ... but the closure did not wait for the pause
    g.up.members_err = None


def test_a_connector_that_cannot_run_still_empties_its_closure(g):
    g.sync()
    credstore.delete(conn.cred_name(CID))
    g.advance(minutes=31)
    assert g.sync() is None  # no credential: syncs nothing
    assert closure(g) == set()


@pytest.mark.parametrize(
    "bad",
    [
        [("eng", "1"), ("eng", None)],
        [("eng", "1"), ("eng", 2)],
        [("eng", "1"), ("e:ng", "2")],
        [("eng", "1"), ("eng", "a b")],
        [("eng", "1"), ("eng", "2", "3")],
        [("eng", "1"), "ab"],
        [("eng", "1"), ("", "2")],
        [("eng", "1"), ("eng", "x" * 129)],
        5,
        None,
    ],
)
def test_a_malformed_answer_never_widens_or_changes_the_closure(g, bad):
    g.sync()
    g.up.members_hook = lambda: bad
    g.advance(minutes=11)
    assert g.sync()["error"] == "bad_members"
    assert closure(g) == {(G, U1)}  # unchanged: not the good pairs of a bad answer either


def test_an_answer_that_fails_midway_writes_nothing(g):
    g.sync()

    def half():
        yield ("eng", "2")
        raise conn_sync.Transient("network")

    g.up.members_hook = half
    g.advance(minutes=11)
    assert g.sync()["error"] == "network"
    assert closure(g) == {(G, U1)} and g.keys(U2) == {"issue:1:1"}


def test_an_oversize_answer_fails_whole_and_is_never_truncated(g, monkeypatch):
    g.sync()
    monkeypatch.setattr(conn_sync, "MEMBERS_MAX", 3)
    g.up.groups = {"eng": ["1", "2", "3"], "ops": ["1"]}  # 4 pairs
    g.advance(minutes=11)
    assert g.sync()["error"] == "too_many_members"
    assert closure(g) == {(G, U1)}
    g.up.groups = {"eng": ["1", "2", "3"]}  # exactly the cap is fine
    g.advance(minutes=11)
    g.sync()
    assert closure(g) == {(G, U1), (G, U2), (G, U3)}


def test_the_stamp_is_the_time_the_call_started_and_a_failure_does_not_move_it(g):
    g.sync()
    t0 = g.cursor("members:verified_at")
    g.up.members_err = conn_sync.Transient("network")
    g.advance(minutes=11)
    g.sync()
    assert g.cursor("members:verified_at") == t0


def test_a_members_failure_does_not_stop_the_acl_pass(g):
    g.sync()
    g.up.scope("repo:1", [U3])  # a new ACL, a new etag
    g.up.members_err = conn_sync.Denied()
    g.advance(minutes=11)
    assert g.sync()["error"] == "denied"
    assert g.keys(U3) == {"issue:1:1"} and g.keys(U2) == set()  # the ACL was re-verified anyway


def test_a_kind_without_members_never_has_its_closure_touched(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [G])
    w.up.add("issue:1:1", "repo:1")
    w.sync()
    s = ConnStore.writer(w.root, CID, "fake", w.clock)
    s.set_members([(G, U1)])  # as a test (or an older build) left it
    s.close()
    for _ in range(3):
        w.advance(hours=2)  # far past stale_after
        w.sync()
    assert closure(w) == {(G, U1)} and w.cursor("members:verified_at") is None


def test_a_closure_too_big_for_one_turn_fails_whole_and_backs_off(team_root):
    """members needs more requests than a turn has: it never writes half, and it must not retry
    every tick (a full budget of requests each 30 s) but back off like any failure."""
    w = World(team_root, cfg={"max_requests": 2, "stale_after_minutes": 30}, cls=Grp)

    class Big(Grp):
        def members(self, http):
            for _ in range(3):  # the third request is over the budget of 2
                self._hit(http, "members")
            return [("eng", "1")]

    conn.KINDS["fake"] = conn.Kind(
        conn.KINDS["fake"].check, lambda c: Big(w.up, c.get("host", "api.fake.test"))
    )
    w.up.scope("repo:1", [G])
    w.up.add("issue:1:1", "repo:1")
    assert w.sync()["error"] == "budget" and closure(w) == set()
    assert w.cursor("sync:fails") == "1" and w.cursor("sync:next_at")  # backed off
    assert w.sync() is None  # not retried on the next tick
    assert closure(w) == set()


# a property: whatever the sequence of good answers, failures, bad answers and waits, the stored
# closure is exactly the last whole answer, until it is `stale_after` old, and then it is empty.
# Never a mix of two answers, never wider. (Waits are at least 11 min, so a turn that runs always
# has the members call due; a paused turn makes no attempt.)
_EXAMPLES = itertools.count()


@settings(max_examples=25, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["ok", "ok", "fail", "bad"]),
            st.sets(
                st.tuples(st.sampled_from(["eng", "ops"]), st.sampled_from(["1", "2", "3"])),
                max_size=4,
            ),
            st.integers(min_value=11, max_value=45),
        ),
        min_size=1,
        max_size=7,
    )
)
def test_property_the_closure_is_the_last_whole_answer_and_never_outlives_stale_after(
    tmp_path, steps
):
    root = tmp_path / f"e{next(_EXAMPLES)}"
    for sub in ("server", "users", "spaces"):
        (root / sub).mkdir(parents=True)
    w = World(root, cfg={"stale_after_minutes": 30}, cls=Grp)
    w.up.groups, w.up.members_err, w.up.members_hook = {}, None, None
    w.up.scope("repo:1", [G])
    w.up.add("issue:1:1", "repo:1")
    model, stamped, now = set(), None, 0

    def pr(pairs):
        return {(conn.principal(CID, "g", a), conn.principal(CID, "u", b)) for a, b in pairs}

    for how, pairs, wait in steps:
        w.advance(minutes=wait)
        now += wait
        w.up.members_err = None
        if how == "ok":
            w.up.members_hook = partial(list, sorted(pairs))
        elif how == "fail":
            w.up.members_err = conn_sync.Transient("network")
        else:
            w.up.members_hook = partial(list, [*sorted(pairs), ("eng", None)])
        if stamped is not None and now - stamped >= 30:  # emptied at the top of any turn
            model, stamped = set(), None
        if w.sync() is not None and how == "ok":
            model, stamped = pr(pairs), now
        assert closure(w) == model
        assert closure(w) <= pr((a, b) for a in ("eng", "ops") for b in "123")


# ---- X2: limits said in the body ----


def http_for(monkeypatch, *script, limited=None):
    """A real `_Http` over the real `fetch_raw` and a scripted opener; returns (http, opener)."""
    op = conn_kit.Opener(*script)
    monkeypatch.setattr(net, "_OPENER", op)
    clock = conn_kit.Clock()
    run = conn_sync._Run(
        None,
        CID,
        None,
        conn.settings({}),
        clock=clock,
        mono=time.monotonic,
        turn_s=20.0,
        suppressed=set(),
    )
    http = conn_sync._Http(
        run, ("api.fake.test", "dl.fake.test"), net.fetch_raw, True, lambda url: True
    )
    http.auth, http.limited = {"Authorization": "Bearer TOK"}, limited
    run.http = http
    return http, op, clock


GOOGLE_BODY = b'{"error":{"errors":[{"reason":"rateLimitExceeded"}],"code":403}}'


def google_limited(status, body):
    return b"rateLimitExceeded" in body or b"userRateLimitExceeded" in body


@pytest.mark.parametrize("status", [403, 400, 200])
def test_a_limit_in_the_body_is_rate_limited_with_the_default_pause(monkeypatch, status):
    http, _, clock = http_for(monkeypatch, (status, {}, GOOGLE_BODY), limited=google_limited)
    with pytest.raises(conn_sync.RateLimited) as e:
        http("https://api.fake.test/x")
    assert e.value.until == clock() + conn_sync.PAUSE_DEFAULT


def test_the_body_limit_honours_retry_after_when_there_is_one(monkeypatch):
    http, _, clock = http_for(
        monkeypatch, (400, {"retry-after": "120"}, GOOGLE_BODY), limited=google_limited
    )
    with pytest.raises(conn_sync.RateLimited) as e:
        http("https://api.fake.test/x")
    assert e.value.until == clock() + timedelta(seconds=120)


@pytest.mark.parametrize("status, exc", [(403, conn_sync.Denied), (400, conn_sync.Denied)])
def test_a_plain_403_or_400_is_still_denied_with_a_hook_that_says_no(monkeypatch, status, exc):
    http, _, _ = http_for(
        monkeypatch, (status, {}, b'{"error":"forbidden"}'), limited=google_limited
    )
    with pytest.raises(exc):
        http("https://api.fake.test/x")


def test_a_kind_without_the_hook_types_the_same_body_as_denied(monkeypatch):
    http, _, _ = http_for(monkeypatch, (403, {}, GOOGLE_BODY))
    with pytest.raises(conn_sync.Denied):
        http("https://api.fake.test/x")


def test_the_hook_sees_at_most_4_kb_and_only_for_200_400_403(monkeypatch):
    seen = []
    http, _, _ = http_for(
        monkeypatch,
        (403, {}, b"x" * 10_000),
        (200, {}, b"y" * 9000),
        (500, {}, b"z"),
        (404, {}, b"z"),
        (304, {}, b""),
        limited=lambda s, b: seen.append((s, len(b))) or False,
    )
    with pytest.raises(conn_sync.Denied):
        http("https://api.fake.test/x")
    http("https://api.fake.test/x")
    for exc in (conn_sync.Transient, conn_sync.NotFound):
        with pytest.raises(exc):
            http("https://api.fake.test/x")
    http("https://api.fake.test/x")
    assert seen == [(403, 4096), (200, 4096)]  # not asked for 500, 404 or 304


@pytest.mark.parametrize("bad", [lambda s, b: 1 / 0, lambda s, b: "yes", lambda s, b: None])
def test_a_hook_that_fails_or_is_not_a_bool_says_not_limited(monkeypatch, bad):
    http, _, _ = http_for(monkeypatch, (403, {}, GOOGLE_BODY), limited=bad)
    with pytest.raises(conn_sync.Denied):
        http("https://api.fake.test/x")


@pytest.mark.parametrize("hooked", [True, False])
def test_a_body_limit_pauses_the_connector_and_does_not_fail_the_scope(team_root, hooked):
    w = World(team_root, cls=Lim if hooked else Web)
    w.up.asked, w.up.lim = [], google_limited
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.sync()
    w.advance(minutes=11)
    w.fetch.script = [(200, {}, b"{}"), (403, {}, GOOGLE_BODY)]  # the scopes call, then the ACL's
    r = w.sync()
    row = next(x for x in w.store().scopes() if x["ext"] == "repo:1")
    if hooked:
        assert r["error"] == "rate_limited" and row["fails"] == 0 and row["err"] is None
        assert w.cursor("sync:next_at") == stamp(w.clock() + conn_sync.PAUSE_DEFAULT)
        assert w.sync() is None  # paused
    else:
        assert row["fails"] == 1 and row["err"] == "denied"  # what a Denied does


def test_a_limited_body_is_never_logged(team_root, caplog):
    caplog.set_level(logging.DEBUG)
    w = World(team_root, cls=Lim)
    w.up.asked, w.up.lim = [], google_limited
    w.up.scope("repo:1", [U1])
    w.fetch.script = [(403, {}, GOOGLE_BODY)]
    w.sync()
    assert "rateLimitExceeded" not in caplog.text


# ---- X3: a request without the kind's auth ----


def test_auth_false_sends_no_authorization_and_the_default_does(monkeypatch):
    http, op, _ = http_for(monkeypatch, (200, {}, b"ok"))
    http("https://dl.fake.test/f?sig=ABC", auth=False, headers={"X-Mine": "1"})
    http("https://api.fake.test/y")
    pre, normal = op.requests
    assert pre.get_header("Authorization") is None and pre.get_header("X-mine") == "1"
    assert normal.get_header("Authorization") == "Bearer TOK"


def test_a_pre_authenticated_url_is_in_no_error_log_or_file(team_root, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    sig = "SIGNED-URL-SECRET-123"

    class Dl(Web):
        def text(self, http, key):
            http(f"https://api.fake.test/dl?sig={sig}", auth=False)
            return super().text(http, key)

    w = World(team_root, cls=Dl)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.fetch.script = [(200, {}, b"{}")] * 3 + [net.EgressError("redirect")]
    r = w.sync()
    assert r["error"] == "redirect" and sig not in repr(r)
    assert any(c[1]["headers"] == {} and sig in c[0] for c in w.fetch.calls)  # it was fetched bare
    assert any("Authorization" in c[1]["headers"] for c in w.fetch.calls if sig not in c[0])
    assert sig not in caplog.text
    for p in w.root.rglob("*"):  # team.db, the audit chain, the connector store, run rows
        assert not p.is_file() or sig.encode() not in p.read_bytes(), p.name
    assert w.cursor("sync:err") == "redirect"


# ---- X6: kind defaults for the common keys ----


@pytest.fixture
def kinds(monkeypatch):
    monkeypatch.setattr(conn, "KINDS", dict(conn.KINDS))


def test_a_kind_default_applies_is_stored_and_an_explicit_value_wins(kinds):
    conn.register(
        "hourly", lambda rest: {}, lambda cfg: None, defaults={"reconcile_every_minutes": 60}
    )
    assert conn.check_config("hourly", {})["reconcile_every_minutes"] == 60
    assert (
        conn.check_config("hourly", {"reconcile_every_minutes": 120})["reconcile_every_minutes"]
        == 120
    )
    assert conn.settings(conn.check_config("hourly", {})).reconcile_every == timedelta(minutes=60)
    assert conn.KINDS["hourly"].defaults == {"reconcile_every_minutes": 60}
    assert conn.check_config("hourly", {"stale_after_minutes": 15, "acl_every_minutes": 14})
    with pytest.raises(ValueError, match="reconcile_every_minutes"):  # the range still holds
        conn.check_config("hourly", {"reconcile_every_minutes": 59})


@pytest.mark.parametrize(
    "bad",
    [
        {"reconcile_every_minutes": 59},
        {"reconcile_every_minutes": True},
        {"reconcile_every_minutes": "60"},
        {"stale_after_minutes": 14},
        {"max_requests": 601},
        {"max_requests": 0},
        {"colour": 3},
        {"in_prime": True},
        {"stale_after_minutes": 15, "acl_every_minutes": 15},  # acl must stay under stale_after
    ],
)
def test_a_bad_default_fails_at_register_not_at_runtime(kinds, bad):
    with pytest.raises(ValueError):
        conn.register("hourly", lambda rest: {}, lambda cfg: None, defaults=bad)
    assert "hourly" not in conn.KINDS


def test_a_kind_without_defaults_and_the_kit_kinds_are_unchanged(kinds):
    conn_kit.register_fake_kind()
    assert conn.KINDS["fake"].defaults == {}
    assert conn.check_config("fake", {}) == {}
    assert conn.find_kind("github").defaults == {}


@pytest.mark.parametrize("hourly", [True, False])
def test_the_hourly_reconcile_default_removes_a_silent_deletion(team_root, hourly):
    w = World(team_root, cls=Web)
    if hourly:
        k = conn.KINDS["fake"]
        conn.KINDS["fake"] = conn.Kind(
            k.check, k.make, MappingProxyType({"reconcile_every_minutes": 60})
        )
        w.team.connectors_set(CID, config=conn.check_config("fake", {}))
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.up.add("issue:1:2", "repo:1")
    w.sync()
    assert w.stored() == {"issue:1:1", "issue:1:2"}
    del w.up.items["issue:1:2"]  # deleted upstream with no change event (Jira, Linear ...)
    w.advance(minutes=61)
    w.sync()
    assert w.stored() == ({"issue:1:1"} if hourly else {"issue:1:1", "issue:1:2"})


# ---- the ACL pass resumes across turns ----


def test_an_acl_pass_over_more_scopes_than_one_turn_finishes_over_several_turns(team_root):
    w = World(team_root, cfg={"max_requests": 5}, cls=Web)
    for i in range(12):
        w.up.scope(f"repo:{i:02d}", [U1])
        w.up.add(f"issue:{i}:1", f"repo:{i:02d}")
    verified, first = [], w.sync()
    assert first["error"] == "budget"  # one turn cannot do it
    for _ in range(14):
        verified.append(sum(1 for x in w.store().scopes() if x["state"] == "ok"))
        if verified[-1] == 12:
            break
        w.advance(seconds=30)
        w.sync()
    assert verified[-1] == 12 and verified == sorted(verified) and len(set(verified)) > 2
    listed = [c for c in w.fetch.calls if c[0].endswith("/scopes")]
    assert len(listed) == 1  # the listing was not repeated: the pass resumed, it did not restart
    assert {x["verified_at"] is not None for x in w.store().scopes()} == {True}
