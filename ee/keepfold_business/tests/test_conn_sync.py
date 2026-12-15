"""R45 C3: connector sync and scheduler (D6 to D11) under a fake clock. No network, no model, no
sleep (`time.sleep` fails the test). The crash tests are in test_conn_crash.py and reuse `World`."""

from __future__ import annotations

import time
from datetime import timedelta

import conn_kit
import pytest
from keepfold_business import audit, conn, conn_store, conn_sync
from keepfold_business import egress as net
from keepfold_business.conn_store import ConnStore
from keepfold_business.store import Store

from keepfold import credstore

CID = "gh"
SECRET = b"s3cr3t-token-value"
STALE = timedelta(minutes=60)
U1, U2, U3 = (conn.principal(CID, "u", n) for n in (1, 2, 3))
MIN = timedelta(minutes=1)


class Up(conn_kit.Upstream):
    """The kit's upstream plus an ordered change log, identities and scope errors."""

    def __init__(self):
        super().__init__()
        self.log, self.idents, self.deny, self.gone404, self.n_etag = [], [], set(), set(), 0
        self.crash_at: set[int] = set()  # call numbers that kill the process (not an Exception)

    def call(self):
        if self.calls + 1 in self.crash_at:
            self.calls += 1
            raise Crash
        super().call()

    def scope(self, name, readers=(), public=False):
        self.n_etag += 1  # a new ACL has a new etag, as upstream's would
        self.scopes[name] = conn_kit.Scope(public, set(readers), f"e{self.n_etag}")

    def add(self, key, scope, **kw):
        it = self.put(key, scope, body=kw.pop("body", "alpha"), **kw)
        self.log.append(conn.Change(key, scope, updated=it.updated))

    def remove(self, key):  # an upstream deletion with its change event
        del self.items[key]
        self.log.append(conn.Change(key, "", deleted=True))


class Log(conn_kit.FakeConnector):
    """The kit's fake with real cursor paging and an ACL read in two pages (so a crash can land
    between them)."""

    def changes(self, http, cursor, limit):
        self.up.call()
        i = int(cursor or 0)
        page = self.up.log[i : i + limit]
        return page, str(i + len(page)), i + len(page) < len(self.up.log)

    def acl(self, http, scope, etag):
        self.up.call()
        if scope in self.up.deny:
            raise conn_sync.Denied
        if scope in self.up.gone404:
            raise conn_sync.NotFound
        s = self.up.scopes[scope]
        if etag is not None and etag == s.etag:
            raise conn.Unchanged
        rs, got = sorted(s.readers), set()
        for part in (rs[: len(rs) // 2], rs[len(rs) // 2 :]):
            self.up.call()
            got |= set(part)
        return conn.Acl(scope, frozenset(got), s.public, s.etag)

    def identities(self, http):
        self.up.call()
        return list(self.up.idents)


class Web(Log):
    """Every call goes through `http` first, so the budget, limiter and backoff are exercised."""

    def _hit(self, http, what):
        http(f"https://api.fake.test/{what}")

    def scopes(self, http):
        self._hit(http, "scopes")
        return super().scopes(http)

    def changes(self, http, cursor, limit):
        self._hit(http, "changes")
        return super().changes(http, cursor, limit)

    def text(self, http, key):
        self._hit(http, "text")
        return super().text(http, key)

    def acl(self, http, scope, etag):
        self._hit(http, "acl")
        return super().acl(http, scope, etag)

    def keys(self, http, scope):
        self._hit(http, "keys")
        return super().keys(http, scope)

    def identities(self, http):
        self._hit(http, "identities")
        return super().identities(http)


class Crash(BaseException):
    """A process dying: not an Exception, so nothing in the job may catch it."""


class Fetch:
    """`egress.fetch_raw` replaced: scripted answers (a tuple or an exception), then 200."""

    def __init__(self):
        self.script, self.calls = [], []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        if self.script:
            a = self.script.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a
        return 200, {}, b"{}"


class World:
    def __init__(self, root, cfg=None, cls=Log, readers=("1", "2")):
        self.root, self.cls, self.up, self.fetch = root, cls, Up(), Fetch()
        self.clock = conn_kit.Clock()
        self.rng, self.stale = 1.0, STALE
        conn_kit.register_fake_kind(self.up)
        k = conn.KINDS["fake"]
        conn.KINDS["fake"] = conn.Kind(
            k.check, lambda c: cls(self.up, c.get("host", "api.fake.test"))
        )
        self.team = Store(root)
        self.team.connectors_add(CID, "fake", cfg or {}, ["*"], "t")
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self, **kw):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: self.rng, fetch=self.fetch, **kw
        ).get(CID)

    def advance(self, **kw):
        self.clock.advance(**kw)

    def store(self):
        return ConnStore.reader(self.root, CID, "fake", self.clock)

    def keys(self, *mine, q="alpha"):
        """Upstream keys of the items the principals may see now (`self.stale` bound)."""
        s = self.store()
        try:
            hits = s.search(mine, q, stale_after=self.stale, limit=200)
            return {s.key_of(h["iid"]) for h in hits}
        finally:
            s.close()

    def cursor(self, name):
        s = self.store()
        try:
            return s.get_cursor(name)
        finally:
            s.close()

    def stored(self):
        s = self.store()
        try:
            return {r[0] for r in s._q("SELECT ext FROM items")}
        finally:
            s.close()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    creds = conn_kit.use_fake_creds()
    conn_sync._WAKE.clear()

    def no_sleep(*a):
        raise AssertionError("the sync job must never sleep")

    monkeypatch.setattr(time, "sleep", no_sleep)
    yield creds
    credstore.use(None)


@pytest.fixture
def w(team_root):
    w = World(team_root)
    w.up.scope("repo:1", [U1, U2])
    w.up.scope("repo:2", [U2])
    w.up.scope("repo:pub", public=True)
    w.up.add("issue:1:1", "repo:1")
    w.up.add("issue:2:1", "repo:2")
    w.up.add("issue:9:1", "repo:pub")
    return w


# ---- the first sync, ACL before items ------------------------------------------------------------


def test_first_sync_shows_each_principal_only_its_scopes(w):
    r = w.sync()
    assert r["added"] == 3 and r["scopes_new"] == 3 and r["acls"] == 3 and r["error"] == "none"
    assert w.keys(U1) == {"issue:1:1", "issue:9:1"}
    assert w.keys(U2) == {"issue:1:1", "issue:2:1", "issue:9:1"}
    assert w.keys(U3) == {"issue:9:1"} and w.keys() == {"issue:9:1"}  # `*` only on a public scope


def test_a_scope_whose_acl_is_denied_stays_hidden_and_the_others_show(w):
    w.up.deny = {"repo:2"}
    r = w.sync()
    assert r["scopes_unknown"] == 1 and r["error"] == "none"
    assert w.keys(U2) == {"issue:1:1", "issue:9:1"}  # repo 2 has no whole ACL: invisible
    s = w.store()
    row = next(x for x in s.scopes() if x["ext"] == "repo:2")
    assert row["state"] == "unknown" and row["err"] == "denied" and row["fails"] == 1


def test_a_bad_reader_writes_nothing_and_the_scope_stays_hidden(w):
    w.up.scope("repo:1", [U1, conn.principal("other", "u", "1")])  # another connector's principal
    w.sync()
    assert "issue:1:1" not in w.keys(U1) and "issue:1:1" not in w.keys(U2)
    assert next(x for x in w.store().scopes() if x["ext"] == "repo:1")["err"] == "bad_acl"


def test_a_star_reader_on_a_private_scope_is_refused(w):
    w.up.scope("repo:1", ["*"])  # not marked public
    w.sync()
    assert w.keys(U3) == {"issue:9:1"}


def test_changes_are_paged_and_the_cursor_moves_with_each_page(w):
    for i in range(120):
        w.up.add(f"issue:1:{100 + i}", "repo:1")
    r = w.sync()
    assert r["added"] == 123 and len(w.keys(U1)) == 122 and w.cursor("changes") == "123"


# ---- revocation, deletion, scope loss ------------------------------------------------------------


def test_revocation_shows_until_the_next_acl_pass_then_hides(w):
    w.sync()
    w.up.scope("repo:1", [U2])  # u1 removed upstream
    w.advance(minutes=9)
    w.sync()
    assert "issue:1:1" in w.keys(U1)  # ACL pass not due yet
    w.advance(minutes=2)
    r = w.sync()
    assert r["acls"] >= 1 and "issue:1:1" not in w.keys(U1) and "issue:1:1" in w.keys(U2)


def test_a_failing_acl_pass_keeps_the_acl_until_exactly_stale_after(w):
    w.sync()
    w.rng = 0.0  # no backoff pause: every tick tries again
    w.up.fail_at = set(range(1, 10_000))  # every upstream call fails from now on
    w.advance(minutes=30)
    w.sync()
    w.advance(minutes=29, seconds=59)  # 59 min 59 s after the last good verification
    w.sync()
    assert "issue:1:1" in w.keys(U1)
    w.advance(seconds=2)
    w.sync()
    assert w.keys(U1) == set() and w.keys() == set()  # hidden, public scopes too


def test_an_item_deleted_upstream_is_gone_after_the_next_changes_pass(w):
    w.sync()
    w.up.remove("issue:1:1")
    w.advance(minutes=6)
    r = w.sync()
    assert r["deleted"] == 1 and w.stored() == {"issue:2:1", "issue:9:1"}
    assert w.store().was_gone("issue:1:1")


def test_a_change_whose_text_is_gone_deletes_the_item(w):
    w.sync()
    del w.up.items["issue:1:1"]  # text() answers None
    w.up.log.append(conn.Change("issue:1:1", "repo:1"))
    w.advance(minutes=6)
    w.sync()
    assert "issue:1:1" not in w.stored()


def test_a_404_on_a_scope_deletes_its_items_in_that_pass(w):
    w.sync()
    w.up.gone404 = {"repo:2"}
    w.up.scope("repo:2", [U2])  # new etag: the ACL is fetched
    w.advance(minutes=11)
    r = w.sync()
    assert r["scopes_gone"] >= 1 and "issue:2:1" not in w.stored()
    assert next(x for x in w.store().scopes() if x["ext"] == "repo:2")["state"] == "gone"


def test_a_scope_missing_from_the_listing_goes_with_its_items(w):
    w.sync()
    del w.up.scopes["repo:2"]
    del w.up.items["issue:2:1"]
    w.advance(minutes=11)
    r = w.sync()
    assert r["scopes_gone"] == 1 and r["deleted"] == 1 and "issue:2:1" not in w.stored()


def test_a_gone_scope_listed_again_is_verified_before_it_shows(w):
    w.sync()
    w.up.gone404 = {"repo:2"}
    w.up.scope("repo:2", [U2])
    w.advance(minutes=11)
    w.sync()
    w.up.gone404 = set()
    w.up.add("issue:2:7", "repo:2")
    w.advance(minutes=11)
    w.sync()
    assert w.keys(U2) >= {"issue:2:7"}


def test_a_forgotten_item_never_comes_back(w):
    w.team.conn_suppress_add(CID, audit.hid(w.root, CID, "issue:1:1"))
    w.sync()
    assert "issue:1:1" not in w.stored() and "issue:2:1" in w.stored()


def test_an_item_with_a_bad_key_is_skipped_not_stored(w):
    w.up.add("issue:1:1\nDROP", "repo:1")
    w.up.add("issue:1:2", "repo:1")
    r = w.sync()
    assert r["skipped"] == 1 and "issue:1:2" in w.stored()


# ---- reconcile: deletes only after a complete listing --------------------------------------------


def test_reconcile_deletes_a_silently_dropped_item_after_a_day_not_before(w):
    w.sync()
    w.up.items.pop("issue:1:1")  # no change event
    w.advance(hours=23)
    w.sync()
    assert "issue:1:1" in w.stored()
    w.advance(hours=2)
    w.sync()
    assert "issue:1:1" not in w.stored() and "issue:2:1" in w.stored()


def test_a_reconcile_that_does_not_finish_deletes_nothing(w):
    w.sync()
    w.up.items.pop("issue:1:1")
    w.advance(hours=25)
    w.rng = 0.0
    real = w.cls.keys

    def broken(self, http, scope):
        if scope == "repo:1":
            self.up.call()
            raise conn_kit.UpstreamError("mid listing")
        return real(self, http, scope)

    w.cls.keys = broken
    try:
        w.sync()
    finally:
        w.cls.keys = real
    assert "issue:1:1" in w.stored()
    w.advance(minutes=1)
    w.sync()
    assert "issue:1:1" not in w.stored()


def test_reconcile_fetches_an_item_whose_event_was_missed(w):
    w.sync()
    w.up.put("issue:2:5", "repo:2", body="alpha")  # no change event
    w.advance(hours=25)
    w.sync()
    assert "issue:2:5" in w.stored()


# ---- caps and retention --------------------------------------------------------------------------


def test_the_item_cap_stops_ingest_and_deletes_nothing(team_root):
    w = World(team_root, {"max_items": 2})
    w.up.scope("repo:1", [U1])
    for i in range(1, 6):
        w.up.add(f"issue:1:{i}", "repo:1")
    r = w.sync()
    assert r["error"] == "capped" and len(w.stored()) == 5  # the page was whole: overshoot noted
    w.up.remove("issue:1:1")
    w.advance(minutes=6)
    assert w.sync()["error"] == "capped" and len(w.stored()) == 5  # stopped: even deletions wait


def test_max_age_days_skips_and_deletes_old_items(team_root):
    w = World(team_root, {"max_age_days": 30})
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1", updated="2026-12-07T00:00:00Z")
    w.up.add("issue:1:2", "repo:1", updated="2026-01-01T00:00:00Z")
    w.sync()
    assert w.stored() == {"issue:1:1"}


# ---- identities ----------------------------------------------------------------------------------


def test_the_identities_pass_maps_a_verified_email(w):
    uid = w.team.users_add("a@firm.test")
    w.up.idents = [("42", "email", "a@firm.test")]
    w.sync()
    assert [(r["ext"], r["user_id"], r["how"]) for r in w.team.conn_ids_list(cid=CID)] == [
        ("42", uid, "email")
    ]


# ---- the scheduler: pauses, backoff, budgets, wall time, no sleeping -----------------------------


def test_idle_ticks_do_nothing_and_open_no_store(w, monkeypatch):
    w.sync()
    w.advance(seconds=30)

    def boom(*a, **k):
        raise AssertionError("opened a store with nothing due")

    monkeypatch.setattr(ConnStore, "writer", boom)
    assert w.sync() is None


def test_passes_run_on_their_own_intervals(w):
    w.sync()
    n = w.up.calls
    w.advance(minutes=4)
    assert w.sync() is None and w.up.calls == n
    w.advance(minutes=2)  # changes (5 min) due, ACL (10 min) not
    w.sync()
    c = w.up.calls
    assert c > n and w.cursor("pass:scopes") is not None
    w.advance(minutes=5)  # now ACL due: scopes listed and each scope confirmed by a 304
    r = w.sync()
    assert r["confirmed"] == 3


def test_a_rate_limit_pauses_the_whole_connector_as_stored_state(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.fetch.script = [(429, {"retry-after": "120"}, b"")]
    r = w.sync()
    assert r["error"] == "rate_limited" and r["requests"] == 1
    assert w.cursor("sync:next_at").startswith("2026-12-08T12:02:00")
    n = len(w.fetch.calls)
    w.advance(seconds=100)
    assert w.sync() is None and len(w.fetch.calls) == n  # still paused
    w.advance(seconds=21)
    assert w.sync()["error"] == "none" and w.keys(U1) == {"issue:1:1"}
    assert w.cursor("sync:next_at") == ""


def test_the_pause_state_survives_a_restart(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.fetch.script = [(429, {"retry-after": "300"}, b"")]
    w.sync()
    conn_sync._WAKE.clear()  # a new process knows only the store
    w.advance(seconds=60)
    n = len(w.fetch.calls)
    assert w.sync() is None and len(w.fetch.calls) == n


def test_a_403_with_no_calls_left_pauses_until_the_reset_and_is_capped_at_an_hour(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    reset = int((w.clock() + timedelta(minutes=20)).timestamp())
    w.fetch.script = [(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}, b"")]
    assert w.sync()["error"] == "rate_limited"
    assert w.cursor("sync:next_at").startswith("2026-12-08T12:20:00")
    w.advance(minutes=21)
    w.fetch.script = [(429, {"retry-after": "999999"}, b"")]
    w.sync()
    assert w.cursor("sync:next_at").startswith("2026-12-08T13:21:00")  # now + 1 h at most


def test_a_good_answer_with_none_left_stops_the_turn_before_the_next_request(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    reset = int((w.clock() + timedelta(minutes=10)).timestamp())
    w.fetch.script = [(200, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}, b"{}")]
    r = w.sync()
    assert r["requests"] == 1 and r["error"] == "rate_limited"


def test_backoff_doubles_with_full_jitter_caps_and_resets(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.fetch.script = [(503, {}, b"")] * 12
    seen = []
    for _ in range(8):
        r = w.sync()
        assert r["error"] == "server"
        t = conn_store.datetime.fromisoformat(w.cursor("sync:next_at"))
        seen.append((t - w.clock()).total_seconds())
        w.clock.t = t  # exactly when the backoff ends
    assert seen == [30, 60, 120, 240, 480, 960, 1800, 1800]  # rng 1.0: the top of each window
    w.fetch.script = []
    w.rng = 0.25
    assert w.sync()["error"] == "none" and w.cursor("sync:fails") == "0"


def test_backoff_full_jitter_scales_with_the_random_draw(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.rng = 0.5
    w.fetch.script = [(502, {}, b"")]
    w.sync()
    assert w.cursor("sync:next_at").startswith("2026-12-08T12:00:15")


@pytest.mark.parametrize(
    "answer, word",
    [
        (net.EgressError("timeout"), "timeout"),
        (net.EgressError("zero_egress"), "zero_egress"),
        ((401, {}, b""), "denied"),
        ((403, {}, b""), "denied"),
        ((418, {}, b""), "rejected"),
    ],
)
def test_a_failed_request_ends_the_turn_with_a_reason_word_and_a_backoff(team_root, answer, word):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.fetch.script = [answer]
    r = w.sync()
    assert r["error"] == word and w.cursor("sync:next_at") and w.cursor("sync:fails") == "1"


def test_a_404_from_a_connector_that_forgot_to_catch_it_is_a_scope_loss_or_an_error(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.sync()
    w.up.log.append(conn.Change("issue:1:1", "repo:1"))
    w.advance(minutes=6)
    w.fetch.script = [(404, {}, b"")]  # the first request of the turn: the ACL listing
    assert w.sync()["error"] == "not_found"  # not a scope: backoff, nothing deleted
    assert w.stored() == {"issue:1:1"}


def test_the_request_budget_ends_the_turn_without_an_error_and_the_next_tick_goes_on(team_root):
    w = World(team_root, {"max_requests": 4}, cls=Web)
    w.up.scope("repo:1", [U1])
    for i in range(1, 11):
        w.up.add(f"issue:1:{i}", "repo:1")
    r = w.sync()
    assert r["requests"] == 4 and r["error"] == "budget" and w.cursor("sync:fails") == "0"
    assert w.cursor("sync:next_at") == ""  # a budget is not a failure
    for _ in range(12):
        w.advance(seconds=30)
        w.sync()
    assert len(w.stored()) == 10  # progress under a small budget: partial pages are kept


def test_a_slow_connector_is_cut_at_the_wall_clock_budget(team_root):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    ticks = iter(range(0, 10_000, 7))  # each look at the clock is 7 s later
    r = conn_sync.sync_all(
        team_root, clock=w.clock, rng=lambda: 1.0, fetch=w.fetch, mono=lambda: float(next(ticks))
    )[CID]
    assert r["error"] == "deadline"


def test_the_credential_is_sent_and_never_stored_or_logged(team_root, caplog):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1", title="SECRET-TITLE-xyz")
    w.fetch.script = [(503, {}, b"")]
    w.sync()
    w.advance(hours=1)
    w.sync()
    assert w.fetch.calls[0][1]["headers"]["Authorization"] == "Bearer " + SECRET.decode()
    sent = w.fetch.calls[0][1]
    assert sent["hosts"] == ("api.fake.test",) and sent["max_bytes"] == 4 * 1024 * 1024
    audit.flush(team_root)
    for p in team_root.rglob("*"):
        if p.is_file() and not p.name.endswith("-shm"):
            assert SECRET not in p.read_bytes(), p
    assert SECRET.decode() not in caplog.text


def test_a_connector_may_exchange_the_credential_for_its_own_headers(team_root):
    class Exchange(Web):
        def auth(self, secret, http):
            http("https://api.fake.test/token", method="POST", body=secret)
            return {"Authorization": "token minted"}

    w = World(team_root, cls=Exchange)
    w.up.scope("repo:1", [U1])
    w.sync()
    assert w.fetch.calls[0][0].endswith("/token") and w.fetch.calls[0][1]["body"] == SECRET
    assert all(c[1]["headers"].get("Authorization") == "token minted" for c in w.fetch.calls[1:])


def test_a_binary_credential_without_an_auth_hook_is_refused(team_root):
    w = World(team_root, cls=Web)
    credstore.put(conn.cred_name(CID), bytes([0xFF, 0xFE]))
    assert w.sync()["error"] == "bad_credential" and not w.fetch.calls


def test_a_connector_with_no_credential_a_disabled_one_and_an_unknown_kind_sync_nothing(w):
    credstore.delete(conn.cred_name(CID))
    assert w.sync() is None and not w.up.calls
    credstore.put(conn.cred_name(CID), SECRET)
    conn_sync._WAKE.clear()
    w.team.connectors_set(CID, enabled=False)
    assert w.sync() is None and not w.up.calls
    w.team.connectors_set(CID, enabled=True)
    w.team.connectors_add("ghost", "nokind", {}, ["*"], "t")  # a kind that is not built
    assert w.sync() is not None  # the real one still runs; the ghost is skipped, no error


def test_one_connector_that_fails_never_stops_the_next(team_root):
    w = World(team_root)
    w.team.connectors_add("aaa", "fake", {}, ["*"], "t")
    credstore.put(conn.cred_name("aaa"), SECRET)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    orig = ConnStore.writer.__func__

    def writer(cls, root, cid, kind, clock=None):
        if cid == "aaa":
            raise OSError("disk")
        return orig(cls, root, cid, kind, clock)

    ConnStore.writer = classmethod(writer)
    try:
        out = conn_sync.sync_all(team_root, clock=w.clock, rng=lambda: 1.0, fetch=w.fetch)
    finally:
        ConnStore.writer = classmethod(orig)
    assert CID in out and "aaa" not in out and w.keys(U1) == {"issue:1:1"}


# ---- the audit record: counts and a word, nothing else -------------------------------------------


def sync_records(root):
    audit.flush(root)
    return [r for r in audit.rows(root, {"action": "connector.sync"}, limit=1000)][::-1]


def test_the_sync_record_holds_counts_and_a_word_only(w):
    w.up.add("issue:1:2", "repo:1", title="SECRET-TITLE-xyz", body="alpha PRIVATE-BODY")
    w.sync()
    (rec,) = sync_records(w.root)
    assert (rec["actor"], rec["via"], rec["space"], rec["ids"]) == ("system", "job", None, [])
    assert rec["meta"] == {
        "connector": CID,
        "added": 4,
        "updated": 0,
        "deleted": 0,
        "acls": 3,
        "ids": 0,
        "scopes_ok": 3,
        "scopes_stale": 0,
        "scopes_gone": 0,
        "items": 4,
        "requests": 0,
        "error": "none",
    }
    blob = repr(rec)
    for text in ("SECRET-TITLE", "PRIVATE-BODY", "issue:1", "repo:", SECRET.decode()):
        assert text not in blob


def test_a_record_is_written_for_counts_or_a_changed_error_word_not_for_idle_passes(w):
    w.sync()
    w.advance(minutes=6)
    w.sync()  # changes pass, nothing new
    w.advance(minutes=6)
    w.sync()
    assert len(sync_records(w.root)) == 1
    w.up.fail_at = {w.up.calls + 1}
    w.advance(minutes=11)
    w.sync()  # the first failure: the error word changes
    w.advance(hours=1)
    w.up.fail_at = {w.up.calls + 1}
    w.sync()  # the same word again: no record
    recs = sync_records(w.root)
    assert [r["meta"]["error"] for r in recs] == ["none", "upstreamerror"]


# ---- a crash leaves an open run: that pass runs again --------------------------------------------


def test_an_open_run_forces_its_pass_again_from_the_stored_cursor(w):
    w.sync()
    for i in range(3):
        w.up.add(f"issue:1:{10 + i}", "repo:1")
    w.advance(minutes=6)
    real = w.cls.text

    def die(self, http, key):
        raise Crash

    w.cls.text = die
    try:
        with pytest.raises(Crash):
            w.sync()
    finally:
        w.cls.text = real
    assert [k for _, k in w.store().unfinished_runs()] == ["changes"]
    w.advance(seconds=30)  # inside the changes interval: only the forced pass explains a rerun
    r = w.sync()
    assert r["added"] == 3 and {"issue:1:10", "issue:1:11", "issue:1:12"} <= w.stored()
    assert not w.store().unfinished_runs()


# ---- wiring --------------------------------------------------------------------------------------


def test_the_job_is_registered_with_the_connector_routes(team_root, team_cfg):
    routes, jobs = conn.team_parts(team_root, team_cfg)
    assert [(j.name, j.every, j.on_start) for j in jobs] == [("conn.sync", 30.0, False)]
    paths = {r.path for r in routes}
    assert "/api/team/admin/connectors" in paths and "/api/team/admin/connectors/map" in paths


def test_the_job_runs_a_tick_under_the_teams_zero_egress_setting(team_root, team_cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(conn_sync, "sync_all", lambda root, **kw: seen.append(kw))
    conn.team_parts(team_root, team_cfg)[1][0].fn()
    assert seen == [{"zero_egress": True, "zero_egress_except": (), "team_domains": frozenset()}]


# ---- review fixes --------------------------------------------------------------------------------


def test_a_denied_scope_in_reconcile_fails_alone_and_the_others_still_reconcile(w, monkeypatch):
    w.sync()
    w.up.items.pop("issue:2:1")  # dropped silently from repo:2, which reconcile must still reach
    orig = Log.keys

    def keys(self, http, scope):
        if scope == "repo:1":
            raise conn_sync.Denied
        return orig(self, http, scope)

    monkeypatch.setattr(Log, "keys", keys)
    w.advance(hours=25)
    r = w.sync()
    assert r["error"] == "none" and "issue:2:1" not in w.stored() and "issue:1:1" in w.stored()
    assert next(x for x in w.store().scopes() if x["ext"] == "repo:1")["err"] == "denied"


def test_a_changes_page_longer_than_asked_is_refused_whole(w, monkeypatch):
    orig = Log.changes

    def changes(self, http, cursor, limit):
        got, nxt, more = orig(self, http, cursor, limit)
        return list(got) * (conn_sync.PAGE + 1), nxt, more

    monkeypatch.setattr(Log, "changes", changes)
    r = w.sync()
    assert r["error"] == "oversize_page" and w.cursor("changes") is None and w.stored() == set()


def test_a_turn_prunes_the_old_runs_and_keeps_the_newest(w):
    w.sync()
    w.advance(days=31)
    w.sync()
    st = w.store()
    try:
        runs = [r for (r,) in st._q("SELECT run FROM runs")]
    finally:
        st.close()
    assert runs and min(runs) > 1  # the first turn's runs are gone, this turn's stay


def test_a_sync_error_carries_only_its_clean_word():
    e = conn_sync.Transient("refused https://user:tok@host/x?k=v")
    assert e.reason == "error" and str(e) == "error" and e.args == ("error",)
