"""R50 C9: the Linear connector, on hand-written fixtures (`tests/fixtures/linear/*.json`, shapes
taken from Linear's GraphQL docs, no recorded data). No network, no real credential store, no
sleep: `FakeLinear` is `egress.fetch_raw` for api.linear.app (the token endpoint and `/graphql`,
answered by operation name, with cursor paging, `errors` answers, statuses and a call record).
Unit tests drive the connector through `Direct` (the status typing of `conn_sync._Http`); the end
to end tests run `conn_sync.sync_all` and the member surfaces (`federate.find`, `federate.read`)."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_ids,
    conn_linear,
    conn_store,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_linear import Linear
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, SyncError, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "linear"
CID = "ln"
T0 = "2026-12-08T12:00:00Z"
CLIENT, SECRET = "client-FIXTURE", "secret-FIXTURE-0001"
CRED = json.dumps({"client_id": CLIENT, "client_secret": SECRET}).encode()
UID = {
    n: f"a0000000-0000-4000-8000-00000000000{i}"
    for i, n in enumerate(("alice", "bob", "zed", "carl", "gone", "nomail", "guest7"), 1)
}
ENG, SEC, OPS, OLD = (f"7e000000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3, 4))
ISS = {i: f"1550e000-0000-4000-8000-00000000000{i}" for i in range(1, 6)}
K = {i: f"issue:{v}" for i, v in ISS.items()}  # 1 release, 2 lunch, 3 budget (SEC), 4 deploy (OPS)
WORDS = ("release", "lunch", "deploy", "budget")
LIVE = {K[1], K[2], K[3], K[4]}  # K[5] is archived
U = {n: conn.principal(CID, "u", i) for n, i in UID.items()}


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeLinear:
    """`fetch_raw` for api.linear.app. `errors[op]` is an `errors` answer (a list), `status[op]` an
    HTTP status with a body, `hard_deleted` are ids Linear no longer knows, `token_n` counts the
    tokens it issued. Every call is recorded: (time, op, headers)."""

    def __init__(self, clock):
        self.clock = clock
        self.users = fx("users")["data"]["users"]["nodes"]
        self.teams = fx("teams")["data"]["teams"]["nodes"]
        self.members = fx("members")
        self.issues = fx("issues")
        self.errors: dict[str, list] = {}
        self.status: dict[str, tuple[int, bytes]] = {}
        self.hard_deleted: set[str] = set()
        self.expires_in: int | None = 2_592_000  # 30 days, as Linear says
        self.token_n, self.valid = 0, set()
        self.calls: list[tuple] = []

    def of(self, op: str):
        return [c for c in self.calls if c[1] == op]

    def revoke(self) -> None:
        self.valid.clear()

    def __call__(
        self,
        url,
        *,
        hosts,
        method="GET",
        headers=None,
        body=None,
        max_bytes=0,
        zero_egress=True,
        private=None,
    ):
        u = urlsplit(url)
        assert (
            u.scheme == "https" and u.hostname == "api.linear.app" and hosts == ("api.linear.app",)
        ), url
        assert method == "POST" and body is not None, url
        h = {k.lower(): v for k, v in (headers or {}).items()}
        if u.path == "/oauth/token":
            return self.token(h, dict(parse_qsl(body.decode())))
        assert u.path == "/graphql", url
        req = json.loads(body)
        op = re.match(r"query (\w+)", req["query"])[1]
        self.calls.append((self.clock(), op, h))
        assert h["content-type"] == "application/json"
        if h.get("authorization", "")[len("Bearer ") :] not in self.valid:
            return 401, {}, b'{"errors":[{"extensions":{"code":"AUTHENTICATION_ERROR"}}]}'
        if op in self.status:
            return self.status[op][0], {}, self.status[op][1]
        if op in self.errors:
            return 200, {}, json.dumps({"errors": self.errors[op], "data": None}).encode()
        return 200, {}, json.dumps(self.answer(op, req)).encode()

    def token(self, h, form):
        assert h["content-type"] == "application/x-www-form-urlencoded" and "authorization" not in h
        assert form == {
            "grant_type": "client_credentials",
            "scope": "read",
            "client_id": CLIENT,
            "client_secret": SECRET,
        }, form.keys()
        self.calls.append((self.clock(), "token", h))
        if "token" in self.status:
            return self.status["token"][0], {}, self.status["token"][1]
        self.token_n += 1
        tok = f"lin_oauth_FIXTURE_{self.token_n}"
        self.valid.add(tok)
        out = {"access_token": tok, "token_type": "Bearer", "scope": "read"}
        if self.expires_in is not None:
            out["expires_in"] = self.expires_in
        return 200, {}, json.dumps(out).encode()

    @staticmethod
    def page(rows, v, first=50):
        off = int(v.get("after") or 0)
        n = min(v.get("first", first), first)
        more = len(rows) > off + n
        return {
            "pageInfo": {"hasNextPage": more, "endCursor": str(off + n) if more else None},
            "nodes": rows[off : off + n],
        }

    def answer(self, op, req):
        v, q = req["variables"], req["query"]
        if op == "Teams":
            return {"data": {"teams": self.page(self.teams, v)}}
        if op == "Users":
            return {"data": {"users": self.page(self.users, v)}}
        if op == "TeamMembers":
            rows = self.members.get(v["id"])
            return {"data": {"team": None if rows is None else {"members": self.page(rows, v)}}}
        if op == "Issue":
            it = next(
                (i for i in self.issues if i["id"] == v["id"] and i["id"] not in self.hard_deleted),
                None,
            )
            if it is None:
                return {
                    "errors": [
                        {"message": "Entity not found: Issue - Could not find referenced Issue."}
                    ],
                    "data": None,
                }
            return {"data": {"issue": it}}
        live = [i for i in self.issues if i["id"] not in self.hard_deleted]
        if op == "Keys":
            rows = [
                {"id": i["id"]} for i in live if i["team"]["id"] == v["id"] and not i["archivedAt"]
            ]
            return {"data": {"issues": self.page(rows, v)}}
        assert op == "Issues" and "includeArchived:true" in q and "orderBy:updatedAt" in q
        rows = sorted(live, key=lambda i: i["updatedAt"], reverse=True)  # Linear: newest first
        if "since" in v:
            assert "$since:DateTime" in q
            rows = [i for i in rows if i["updatedAt"] >= v["since"]]
        return {"data": {"issues": self.page(rows, v, 25)}}


class Direct:
    """What `conn_sync._Http` is to a connector: the fake's statuses as the typed errors, and the
    job's clock as `run.clock`."""

    def __init__(self, fake: FakeLinear, auth: dict | None = None):
        self.fake, self.auth, self.run = fake, auth or {}, SimpleNamespace(clock=fake.clock)

    def __call__(self, url, *, method="GET", headers=None, body=None, auth=True):
        s, h, raw = self.fake(
            url,
            hosts=("api.linear.app",),
            method=method,
            headers={**(headers or {}), **(self.auth if auth else {})},
            body=body,
        )
        if s == 429 or conn_linear.limited(s, raw):
            raise RateLimited(self.fake.clock() + timedelta(seconds=60))
        if s in (404, 410):
            raise NotFound
        if s in (401, 403):
            raise Denied
        if s >= 500:
            raise Transient("server")
        return s, h, raw


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_linear._TOKENS.clear()
    conn_sync._WAKE.clear()
    real = time.sleep

    def sleep(*a):  # a connector or the job never sleeps
        import sys

        if sys._getframe(1).f_globals["__name__"].startswith("keepfold_business.conn"):
            raise AssertionError("sleep")
        real(*a)

    monkeypatch.setattr(time, "sleep", sleep)
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


def make() -> Linear:
    return Linear(conn.check_config("linear", {}) | {"cid": CID})


@pytest.fixture
def ln():
    fake = FakeLinear(conn_kit.Clock(T0))
    c, http = make(), Direct(fake)
    http.auth = c.auth(CRED, Direct(fake))  # as the job does: the grant is sent unauthenticated
    return c, fake, http


def round_(c, http, cursor=None, limit=50, calls=40):
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, limit)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


# ---- config and registration ---------------------------------------------------------------------


def test_config_has_no_own_keys_and_reconciles_hourly_by_default():
    assert conn.check_config("linear", {}) == {"reconcile_every_minutes": 60}
    assert conn.check_config("linear", {"reconcile_every_minutes": 120, "in_prime": True}) == {
        "reconcile_every_minutes": 120,
        "in_prime": True,
    }
    for bad in (
        {"host": "api.linear.app"},
        {"typo": 1},
        {"reconcile_every_minutes": 59},
        {"reconcile_every_minutes": 0},
    ):
        with pytest.raises(ValueError):
            conn.check_config("linear", bad)


def test_the_kind_is_registered_unverified_and_names_one_host(ln):
    c, _, _ = ln
    k = conn.find_kind("linear")
    assert k is not None and "conn_linear" in conn.KIND_MODULES
    assert k.email_verified is False  # L4
    assert c.hosts() == ("api.linear.app",)
    assert any("api.linear.app" in row.dest for row in egress.REGISTRY)


# ---- credential and token ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        b"lin_api_PERSONALKEY0123456789",
        b"",
        b"{}",
        b"[]",
        b'{"client_id": "x"}',
        b'{"client_id": "x", "client_secret": 5}',
        b'{"client_id": "", "client_secret": "y"}',
        b'{"client_id": "x", "client_secret": "y", "api_key": "z"}',
        b"\xff\xfe",
    ],
)
def test_a_personal_key_or_anything_but_the_app_json_is_refused_before_any_request(bad):
    fake = FakeLinear(conn_kit.Clock(T0))
    with pytest.raises(Denied) as e:
        make().auth(bad, Direct(fake))
    assert e.value.reason == "bad_credential" and fake.calls == []
    assert not bad or bad.decode("latin1") not in str(e.value) + repr(e.value)


def test_the_token_grant_is_client_credentials_with_read_scope_and_cached(ln):
    c, fake, http = ln
    assert http.auth == {"Authorization": "Bearer lin_oauth_FIXTURE_1"}  # form checked by the fake
    assert c.auth(CRED, Direct(fake)) == http.auth and fake.token_n == 1  # no new token
    fake.clock.advance(hours=23)
    make().auth(CRED, Direct(fake))
    assert fake.token_n == 1
    fake.clock.advance(hours=2)  # Linear's 30 days are cut to the plan's 24 h
    assert make().auth(CRED, Direct(fake)) == {"Authorization": "Bearer lin_oauth_FIXTURE_2"}


def test_a_short_expires_in_wins_and_a_refusal_drops_the_token(ln):
    c, fake, http = ln
    conn_linear._TOKENS.clear()
    fake.expires_in = 3600
    http.auth = make().auth(CRED, Direct(fake))
    fake.clock.advance(minutes=56)  # inside the 5 minute margin of the 1 h token
    assert make().auth(CRED, Direct(fake))["Authorization"].endswith("_3") and fake.token_n == 3
    fake.revoke()  # Linear refuses it: the next call drops it, the next turn buys again
    c = make()
    http.auth = c.auth(CRED, Direct(fake))
    with pytest.raises(Denied):
        c.teams(http)
    assert make().auth(CRED, Direct(fake))["Authorization"].endswith("_4")


@pytest.mark.parametrize(
    "answer",
    [
        b"{}",
        b'{"access_token": ""}',
        b'{"access_token": "a b"}',
        b'{"access_token": 5}',
        b"not json",
    ],
)
def test_a_bad_token_answer_is_a_reason_word(answer):
    fake = FakeLinear(conn_kit.Clock(T0))
    fake.status["token"] = (200, answer)
    with pytest.raises(SyncError) as e:
        make().auth(CRED, Direct(fake))
    assert e.value.reason in ("bad_token", "bad_answer") and SECRET not in repr(e.value)


# ---- scopes and who may read ---------------------------------------------------------------------


def test_scopes_are_the_live_teams_and_never_public(ln):
    c, _, http = ln
    assert c.scopes(http) == [(f"team:{t}", False) for t in (ENG, SEC, OPS)]  # no archived team


def test_acl_public_team_is_workspace_and_team_the_rest_are_team_only(ln):
    c, fake, http = ln
    g = lambda x: conn.principal(CID, "g", x)  # noqa: E731
    a = c.acl(http, f"team:{ENG}", None)
    assert a.readers == {g(ENG), g("workspace")} and a.public is False
    for t in (SEC, OPS):  # private and restricted
        assert c.acl(http, f"team:{t}", None).readers == {g(t)}
    assert all(conn.PRINCIPAL_RE.fullmatch(p) for p in a.readers) and "*" not in a.readers
    with pytest.raises(conn.Unchanged):
        c.acl(http, f"team:{ENG}", a.etag)
    with pytest.raises(NotFound):
        c.acl(http, f"team:{OLD}", None)  # archived
    with pytest.raises(NotFound):
        c.acl(http, "team:not-a-uuid", None)


@pytest.mark.parametrize("word", ["private", "restricted", "secret", "", None, 5, "PUBLIC"])
def test_only_the_word_public_opens_a_team(ln, word):
    c, fake, http = ln
    fake.teams[0]["visibility"] = word
    got = make().acl(http, f"team:{ENG}", None).readers
    assert got == {conn.principal(CID, "g", ENG)}


def test_a_visibility_field_that_is_missing_is_private(ln):
    c, fake, http = ln
    del fake.teams[0]["visibility"]
    assert make().acl(http, f"team:{ENG}", None).readers == {conn.principal(CID, "g", ENG)}


def test_members_are_flat_pairs_of_active_users_and_a_guest_is_only_in_their_team(ln):
    c, _, http = ln
    pairs = set(c.members(http))
    ws = {u for g, u in pairs if g == "workspace"}
    assert ws == {UID[n] for n in ("alice", "bob", "carl", "nomail")}  # no guest, no inactive
    assert {u for g, u in pairs if g == ENG} == {UID[n] for n in ("alice", "bob", "zed")}
    assert {u for g, u in pairs if g == SEC} == {UID["alice"]}
    assert {u for g, u in pairs if g == OPS} == {UID["bob"]}
    assert not {g for g, _ in pairs} & {OLD}


def test_members_page_through_a_long_team(ln):
    c, fake, http = ln
    many = [{"id": f"b0000000-0000-4000-8000-{i:012}", "active": True} for i in range(120)]
    fake.members[SEC] = many
    got = {u for g, u in make().members(http) if g == SEC}
    assert len(got) == 120 and len(fake.of("TeamMembers")) >= 3 + 2


def test_a_members_answer_that_cannot_be_read_whole_raises_never_a_part(ln):
    c, fake, http = ln
    fake.errors["TeamMembers"] = [{"message": "boom upstream text"}]
    with pytest.raises(SyncError) as e:
        make().members(http)
    assert e.value.reason == "graphql_error" and "boom" not in str(e.value) + repr(e.value)
    fake.errors.clear()
    del fake.members[OPS]  # a team whose members cannot be listed
    with pytest.raises(SyncError):
        make().members(http)


def test_a_graphql_errors_answer_never_writes_a_partial_acl(ln):
    c, fake, http = ln
    fake.errors["Teams"] = [{"message": "partial", "extensions": {"code": "INTERNAL"}}]
    for fn in (
        lambda x: x.scopes(http),
        lambda x: x.acl(http, f"team:{SEC}", None),
        lambda x: x.members(http),
    ):
        with pytest.raises(SyncError) as e:
            fn(make())
        assert e.value.reason == "graphql_error"


# ---- changes -------------------------------------------------------------------------------------


def test_changes_carry_issue_text_with_comments_and_archived_is_a_delete(ln):
    c, _, http = ln
    got, cursor, _ = round_(c, http)
    assert {x.key: (x.scope, x.deleted) for x in got} == {
        K[1]: (f"team:{ENG}", False),
        K[2]: (f"team:{ENG}", False),
        K[3]: (f"team:{SEC}", False),
        K[4]: (f"team:{OPS}", False),
        K[5]: (f"team:{ENG}", True),
    }
    assert all(conn.KEY_RE.fullmatch(x.key) for x in got)
    one = c.text(http, K[1])
    assert one.scope == f"team:{ENG}" and one.title == "Release plan for the quarter"
    assert "release checklist" in one.body and "bob: release moved to Monday" in one.body
    assert one.origin == "member" and one.author == "alice" and one.url.startswith("https://")
    assert c.text(http, K[2]).origin == "external"  # no creator: an integration or an email
    assert c.text(http, K[4]).origin == "external"  # a guest wrote it
    assert json.loads(cursor) == {"s": "2026-12-05T10:00:00.000Z"}


def test_the_watermark_moves_only_when_a_round_ends_and_gte_keeps_the_newest(ln):
    c, fake, http = ln
    got, cursor, _ = round_(c, http)
    got2, cursor2, _ = round_(make(), http, cursor)
    assert [x.key for x in got2] == [K[5]] and cursor2 == cursor  # the boundary issue, once
    fake.issues[0]["updatedAt"] = "2026-12-06T09:00:00.000Z"
    got3, cursor3, _ = round_(make(), http, cursor2)
    assert {x.key for x in got3} == {K[1], K[5]} and json.loads(cursor3) == {
        "s": "2026-12-06T09:00:00.000Z"
    }


def test_a_long_round_pages_and_a_cut_round_restarts_from_the_same_watermark(ln):
    c, fake, http = ln
    base = fake.issues[0]
    fake.issues = [
        dict(
            base,
            id=f"1550e000-0000-4000-8000-{i:012}",
            updatedAt=f"2026-12-01T10:{i // 60:02}:{i % 60:02}.000Z",
        )
        for i in range(1, 61)
    ]
    c1 = make()
    got, cursor, more = c1.changes(http, None, 50)
    assert len(got) == 25 and more  # a page is 25 issues: each carries up to 50 comments
    st = json.loads(cursor)
    assert st["s"] == "" and st["a"] and st["m"] == "2026-12-01T10:01:00.000Z"
    assert not conn_linear._cursor(json.dumps({"s": "junk", "a": 5}))["s"]
    out, cur, _ = round_(make(), http, cursor)  # resume
    assert len(got) + len(out) == 60 and json.loads(cur) == {"s": "2026-12-01T10:01:00.000Z"}
    # a cursor that is garbage starts a clean round
    assert round_(make(), http, "{not json")[0]


def test_an_issue_of_a_team_we_do_not_mirror_is_skipped(ln):
    c, fake, http = ln
    fake.issues[0]["team"]["id"] = OLD  # an archived team
    fake.issues[1]["team"] = None
    got, _, _ = round_(c, http)
    assert {x.key for x in got} == {K[3], K[4], K[5]}


def test_text_of_a_hard_deleted_or_odd_key_is_none_and_other_errors_raise(ln):
    c, fake, http = ln
    fake.hard_deleted.add(ISS[1])
    assert c.text(http, K[1]) is None
    assert c.text(http, K[5]) is None  # archived
    for key in ("", "issue:x", "issue:" + "0" * 36, f"comment:{ISS[1]}"):
        assert c.text(http, key) is None
    fake.errors["Issue"] = [{"message": "Something else"}]
    with pytest.raises(SyncError):
        c.text(http, K[2])


def test_keys_lists_live_issues_of_one_team_and_a_failed_listing_raises(ln):
    c, fake, http = ln
    assert c.keys(http, f"team:{ENG}") == sorted([K[1], K[2]])  # the archived one is absent
    with pytest.raises(NotFound):
        c.keys(http, f"team:{OLD}")
    fake.errors["Keys"] = [{"message": "x"}]
    with pytest.raises(SyncError):
        make().keys(http, f"team:{ENG}")


def test_identities_are_emails_of_active_non_guest_people(ln):
    c, _, http = ln
    assert sorted(c.identities(http)) == sorted(
        [
            (UID["alice"], "email", "alice@acme.test"),
            (UID["bob"], "email", "bob@acme.test"),
            (UID["carl"], "email", "carl@other.test"),
        ]
    )


def test_the_rate_limit_word_in_a_body_is_a_limit_and_issue_text_is_not():
    body = b'{"errors":[{"message":"Rate limit exceeded","extensions":{"code":"RATELIMITED"}}]}'
    assert conn_linear.limited(400, body) and conn_linear.limited(200, body)
    assert not conn_linear.limited(400, b'{"errors":[{"extensions":{"code":"INVALID"}}]}')
    # an issue that quotes the line inside its text is JSON-escaped: it never matches
    quoted = json.dumps({"data": {"issue": {"description": '"code": "RATELIMITED"'}}}).encode()
    assert not conn_linear.limited(200, quoted)


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Linear as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = FakeLinear(self.clock)
        self.team = store or Store(root)
        self.team.connectors_add(CID, "linear", conn.check_config("linear", {}), ["*"], "t")
        credstore.put(conn.cred_name(CID), CRED)

    def sync(self, **kw):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake, **kw
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "linear", self.clock)

    def visible(self, who):
        s = self.reader()
        try:
            mine = {U[who]} if who in U else set()
            return {
                s.key_of(h["iid"])
                for w in WORDS
                for h in s.search(mine, w, stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()

    def settle(self, turns=6):
        last = None
        for _ in range(turns):
            last = self.sync() or last  # an idle tick answers None
            self.clock.advance(seconds=25)
        return last


@pytest.fixture
def world(team_root):
    w = World(team_root)
    assert w.settle()["error"] == "none"
    return w


def test_a_public_team_is_read_by_non_guest_members_and_by_its_own_guests(world):
    assert world.visible("alice") == {K[1], K[2], K[3]}  # ENG (public) and SEC (her team)
    assert world.visible("bob") == {K[1], K[2], K[4]}  # ENG and OPS (restricted, he is in it)
    assert world.visible("carl") == {K[1], K[2]}  # workspace member, in no team: public only
    assert world.visible("zed") == {K[1], K[2]}  # a guest, in ENG: that team and nothing else
    assert world.visible("guest7") == set() == world.visible("nobody")  # a guest of no team
    assert world.visible("gone") == set()  # inactive: not in any closure


def test_a_private_team_is_read_by_its_members_only(world):
    for who in ("bob", "carl", "zed", "guest7"):
        assert K[3] not in world.visible(who)
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert all(conn.reader_ok(CID, p, False) for p in readers) and "*" not in readers


def test_an_upstream_that_returns_a_private_team_issue_to_the_app_is_bounded_by_the_acl(world):
    # T31: the fake always hands the app the SEC issue (as Linear did in March 2026); only the
    # people the membership says may read it can
    assert K[3] in world.visible("alice")
    assert not any(K[3] in world.visible(w) for w in ("bob", "carl", "zed", "guest7", "gone"))


def test_a_member_removed_upstream_loses_read_at_the_next_closure_refresh(world):
    world.fake.members[SEC] = []
    world.clock.advance(minutes=11)
    world.settle(2)
    assert K[3] not in world.visible("alice") and K[1] in world.visible("alice")
    world.fake.members[ENG] = [m for m in world.fake.members[ENG] if m["id"] != UID["zed"]]
    world.clock.advance(minutes=11)
    world.settle(2)
    assert world.visible("zed") == set()


def test_a_closure_that_cannot_be_refreshed_goes_stale_and_hides_group_grants(world):
    world.fake.errors["TeamMembers"] = [{"message": "down"}]
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert K[3] in world.visible("alice")  # 55 minutes: the last good closure stands
    for _ in range(2):
        world.clock.advance(minutes=11)
        world.sync()
    assert world.visible("alice") == set() == world.visible("carl")  # fail closed


def test_a_team_visibility_change_takes_effect_at_the_next_acl_pass(world):
    world.fake.teams[1]["visibility"] = "public"  # SEC opened to the workspace
    world.clock.advance(minutes=11)
    world.settle(2)
    assert K[3] in world.visible("carl")
    world.fake.teams[1]["visibility"] = "private"
    world.clock.advance(minutes=11)
    world.settle(2)
    assert K[3] not in world.visible("carl")


def test_an_archived_issue_is_deleted_by_changes_and_a_hard_delete_by_reconcile(world):
    assert K[5] not in world.visible("alice")
    world.fake.issues[0]["archivedAt"] = "2026-12-07T10:00:00.000Z"
    world.fake.issues[0]["updatedAt"] = "2026-12-07T10:00:00.000Z"
    world.clock.advance(minutes=6)
    world.settle(3)
    assert K[1] not in world.visible("alice")
    world.fake.hard_deleted.add(ISS[2])  # no tombstone: only the listing shows it
    assert K[2] in world.visible("alice")
    world.clock.advance(minutes=61)  # reconcile every hour, the kind's default
    world.settle(4)
    assert K[2] not in world.visible("alice") and K[3] in world.visible("alice")


def test_a_team_archived_upstream_takes_its_items_with_it(world):
    world.fake.teams[2]["archivedAt"] = "2026-12-07T00:00:00.000Z"  # OPS
    world.clock.advance(minutes=11)
    r = world.settle(2)
    assert K[4] not in world.visible("bob") and K[1] in world.visible("bob")
    assert r["error"] == "none"


def test_a_ratelimited_body_pauses_the_job_and_fails_no_scope(world):
    body = b'{"errors":[{"message":"Rate limit exceeded","extensions":{"code":"RATELIMITED"}}]}'
    world.fake.status["Issues"] = (400, body)
    world.clock.advance(minutes=6)
    r = world.sync()
    assert r["error"] == "rate_limited"
    s = world.reader()
    assert all(x["state"] == "ok" for x in s.scopes())
    assert s.get_cursor("sync:next_at") == conn_store.stamp(world.clock() + timedelta(seconds=60))
    s.close()
    n = len(world.fake.calls)
    world.clock.advance(seconds=30)
    assert world.sync() is None and len(world.fake.calls) == n  # nothing asked while it waits
    world.fake.status.clear()
    world.clock.advance(seconds=40)
    assert world.sync()["error"] == "none"


def test_a_personal_key_is_refused_before_any_request(team_root):
    w = World(team_root)
    credstore.put(conn.cred_name(CID), b"lin_api_PERSONALKEY0123456789")
    r = w.sync()
    assert r["error"] == "bad_credential" and w.fake.calls == []


def test_a_revoked_token_is_dropped_and_bought_again_next_turn(world):
    n = world.fake.token_n
    world.fake.revoke()
    world.clock.advance(minutes=6)
    assert world.sync()["error"] == "denied"
    world.clock.advance(minutes=1)
    assert world.sync()["error"] == "none" and world.fake.token_n == n + 1


def test_the_token_is_fetched_once_for_many_turns(world):
    world.clock.advance(minutes=6)
    world.sync()
    world.clock.advance(minutes=11)
    world.sync()
    assert world.fake.token_n == 1 and len(world.fake.of("token")) == 1


def test_no_secret_no_token_and_no_linear_text_reaches_a_file_a_log_or_the_audit_chain(
    world, caplog
):
    caplog.set_level(logging.DEBUG)
    leak = f"upstream said {SECRET} lin_oauth_FIXTURE_1 {K[3]}"
    world.fake.errors["TeamMembers"] = [{"message": leak}]
    world.clock.advance(minutes=11)
    r = world.sync()
    world.fake.errors.clear()
    world.fake.errors["Teams"] = [{"message": leak}]
    world.clock.advance(minutes=11)
    r2 = world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2)
    assert SECRET.encode() not in blobs and CLIENT.encode() not in blobs
    assert b"lin_oauth_FIXTURE" not in blobs and b"upstream said" not in blobs
    for needle in (SECRET, "lin_oauth_FIXTURE", "upstream said", "api.linear.app/graphql"):
        assert needle not in logs


# ---- identity: L4, an unverified email needs a team domain ---------------------------------------


def test_an_email_outside_the_team_domains_grants_nobody(team_root):
    w = World(team_root)
    ua = w.team.users_add("alice@acme.test")
    uc = w.team.users_add("carl@other.test")
    ub = w.team.users_add("bob@acme.test")
    w.settle(2)
    assert not w.team.conn_ids_list(cid=CID)  # no team domain listed: nobody maps
    w.clock.advance(hours=2)
    w.settle(2)
    w.sync(team_domains=frozenset({"acme.test"}))
    w.clock.advance(hours=2)
    w.sync(team_domains=frozenset({"acme.test"}))
    got = {r["ext"]: r["user_id"] for r in w.team.conn_ids_list(cid=CID)}
    assert got == {UID["alice"]: ua, UID["bob"]: ub}  # carl is on other.test: not mapped
    assert conn_ids.caller_principals(w.team, CID, uc) == {"*"}
    assert U["alice"] in conn_ids.caller_principals(w.team, CID, ua)
    # an admin mapping works with no team domain at all
    conn_ids.admin_map(w.root, w.team, "cli", "cli", CID, uc, ext=UID["carl"])
    assert U["carl"] in conn_ids.caller_principals(w.team, CID, uc)


def test_a_guest_or_an_inactive_user_never_maps_even_in_a_team_domain(team_root):
    w = World(team_root)
    w.team.users_add("zed@acme.test")
    w.team.users_add("gone@acme.test")
    w.settle(2)
    w.sync(team_domains=frozenset({"acme.test"}))
    assert not w.team.conn_ids_list(cid=CID)


# ---- the member surfaces: find and read, as paired askers ----------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    for ext, who in ((UID["alice"], "a"), (UID["bob"], "b")):  # `admin` is mapped to nobody
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
    assert world.settle()["error"] == "none"
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def ref_of(world, key) -> str:
    s = world.reader()
    try:
        return conn.make_ref(CID, dict(s._q("SELECT ext, iid FROM items"))[key])
    finally:
        s.close()


def test_a_private_team_issue_is_found_and_read_by_its_members_only(gate):
    w, world = gate
    titles = {
        who: {h["title"] for h in run(w, who, federate.find, "budget")}
        for who in ("a", "b", "admin")
    }
    assert titles["a"] == {"Budget cuts for next year"}
    assert titles["b"] == set() == titles["admin"]
    secret = ref_of(world, K[3])
    out = run(w, "a", federate.read, secret)
    assert out["space"] == "conn-ln" and "secretcanary" in out["text"]
    assert out["url"] == "https://linear.app/acme/issue/SEC-1"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a member, and a missing id: one and the same error
        for r in (secret, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("secretcanary", "budget cuts"):
            assert "secretcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "secretcanary" not in json.dumps(run(w, who, federate.recall, q))


def test_a_restricted_team_issue_is_bobs_and_not_alices_and_a_public_one_is_both(gate):
    w, _ = gate
    assert {h["title"] for h in run(w, "b", federate.find, "deploy")} == {"Deploy freeze notes"}
    assert run(w, "a", federate.find, "deploy") == []
    for who in ("a", "b"):
        assert {h["title"] for h in run(w, who, federate.find, "release")} == {
            "Release plan for the quarter"
        }
    assert run(w, "admin", federate.find, "release") == []  # a Keepfold admin: mapped to nobody


def test_an_issue_from_no_creator_reads_as_external(gate):
    w, _ = gate
    assert next(h for h in run(w, "a", federate.find, "lunch"))["origin"] == "external"


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "budget")
    world.fake.errors["Teams"] = [{"message": "down"}]
    for _ in range(7):
        world.clock.advance(minutes=11)
        world.sync()
    assert run(w, "a", federate.find, "budget") == []  # past stale_after: hidden, not open
