"""R50 C7: the Jira Cloud connector, on a hand-written site (`tests/fixtures/jira/world.json`,
shapes from Atlassian's v3 OpenAPI file, no recorded data). No network, no sleep: `FakeJira` is
`egress.fetch_raw` for auth.atlassian.com and api.atlassian.com, with offset paging, JQL search with
page tokens (the account's time zone is +0530, as Jira reads JQL minutes in it), per-path forced
statuses and a record of every call. The unit tests drive the connector through the real
`conn_sync._Http` (status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a
fake clock and the member surfaces (`federate.find`, `federate.read`)."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_atlassian,
    conn_jira,
    conn_store,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_atlassian import Atlassian, account_ext
from keepfold_business.conn_jira import Jira, adf_text
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, SyncError
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "jira"
CID, CLOUD, ORG = "jr", "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d", "org-0001"
CLIENT, SECRET_V, ORG_KEY = "client-abc123", "s3cr3t-value-xyz-987", "org-key-ABCDEF-55"
BLOB = json.dumps({"client_id": CLIENT, "client_secret": SECRET_V, "org_api_key": ORG_KEY}).encode()
CFG = {"cloud_id": CLOUD, "org_id": ORG, "site": "acme.atlassian.net"}
LEAK = "leaky-upstream-text-123"
T0 = "2026-12-08T12:00:00Z"  # 17:30 in the account's zone
ZONE = timezone(timedelta(hours=5, minutes=30))
ALICE, BOB, CAROL, DAVE, ERIN, FAY, GUS = (
    "712020:alice0001",
    "712020:bob00002",
    "5b10ac8d82e05b22cc7d4ef5",
    "712020:dave0004",
    "712020:erin0005",
    "712020:fay00006",
    "712020:gus00007",
)
GDEV, GOPS = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def u(acct: str) -> str:
    return conn.principal(CID, "u", account_ext(acct))


def g(gid: str) -> str:
    return conn.principal(CID, "g", gid)


U = {
    n: u(a)
    for n, a in (
        ("alice", ALICE),
        ("bob", BOB),
        ("carol", CAROL),
        ("dave", DAVE),
        ("erin", ERIN),
        ("fay", FAY),
        ("gus", GUS),
    )
}
WORDS = (
    "pipelinecanary",
    "outagecanary",
    "payrollcanary",
    "budgetcanary",
    "anyonecanary",
    "mysterycanary",
    "teamcanary",
    "publiccomment",
    "secretcomment",
    "internalcomment",
)
I = {n: f"issue:{n}" for n in range(301, 308)}  # noqa: E741
ENG_READERS = {g(GDEV), u(DAVE), u(ERIN), g(GOPS), u(FAY)}  # every BROWSE_PROJECTS row that grants


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def when(s: str) -> datetime:
    return datetime.fromisoformat(s)


def stamp_of(hhmm: str) -> str:
    return f"2026-12-08T{hhmm}:00.000+0530"


class FakeJira:
    """`fetch_raw` for the two Atlassian hosts, over `world.json`. `status[part]` forces a status
    for any path holding `part`. `page_cap` is the most issues a search page serves, `list_cap`
    the most rows of a project or group page, `embed_cap` the most comments an issue embeds."""

    def __init__(self):
        w = fx("world")
        self.groups, self.org_users, self.projects = w["groups"], w["org_users"], w["projects"]
        self.schemes, self.roles = w["schemes"], w["roles"]
        self.issues = {i["id"]: i for i in w["issues"]}
        self.valid: set[str] = set()
        self.token_n = 0
        self.page_cap, self.list_cap, self.embed_cap = 3, 2, None
        self.status: dict[str, int] = {}
        self.bad_tokens = False
        self.now = None  # the job clock, set by `http_for`
        self.calls: list[tuple] = []  # method, host, path, query, headers
        self.jql: list[str] = []

    def paths(self, part: str = "") -> list[str]:
        return [p for _, _, p, *_ in self.calls if part in p]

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
        u_ = urlsplit(url)
        assert u_.scheme == "https" and u_.hostname in hosts, url
        assert method in ("GET", "POST")
        q, path = dict(parse_qsl(u_.query)), unquote(u_.path)
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((method, u_.hostname, path, q, hdr))
        for part, st in self.status.items():
            if part in path:
                return (
                    st,
                    ({"retry-after": "120"} if st == 429 else {}),
                    (f'{{"message": "upstream said {LEAK} {SECRET_V}"}}'.encode()),
                )
        if u_.hostname == "auth.atlassian.com":
            self.token_n += 1
            tok = f"jr-token-{self.token_n}-0123456789abcdef"
            self.valid.add(tok)
            return 200, {}, json.dumps({**fx("token"), "access_token": tok}).encode()
        bearer = hdr.get("authorization", "")
        if path.startswith("/admin/"):
            if bearer != f"Bearer {ORG_KEY}":
                return 401, {}, b"{}"
            return self.ok({"data": self.org_users, "links": {}})
        if bearer.removeprefix("Bearer ") not in self.valid:
            return 401, {}, b"{}"
        root = f"/ex/jira/{CLOUD}"
        assert path.startswith(root), path
        return self.route(method, path[len(root) :], q, json.loads(body) if body else None)

    @staticmethod
    def ok(d):
        return 200, {}, json.dumps(d).encode()

    def page(self, rows, q, key="values"):
        start, n = int(q.get("startAt", 0)), min(int(q.get("maxResults", 50)), self.list_cap)
        chunk = rows[start : start + n]
        return self.ok(
            {key: chunk, "startAt": start, "maxResults": n, "isLast": start + n >= len(rows)}
        )

    def render(self, i, want):
        proj = self.projects[i["project"]]
        cs = i["comments"]
        shown = cs[: self.embed_cap] if self.embed_cap else cs
        full = {
            "summary": i["summary"],
            "description": i["description"],
            "updated": i["updated"],
            "project": {"id": i["project"], "key": proj["key"]},
            "reporter": i.get("reporter"),
            "comment": {"comments": shown, "total": len(cs), "startAt": 0},
        }
        if not i.get("nosecurity"):
            full["security"] = i["security"]
        return {"id": i["id"], "key": i["key"], "fields": {k: full[k] for k in want if k in full}}

    def visible(self):
        return [i for i in self.issues.values() if self.projects[i["project"]]["listed"]]

    def search(self, b):
        jql, want = b["jql"], b["fields"]
        self.jql.append(jql)
        rows = self.visible()
        if m := re.search(r'updated >= "(\d{4}-\d\d-\d\d \d\d:\d\d)"', jql):
            since = datetime.strptime(m[1], "%Y-%m-%d %H:%M").replace(tzinfo=ZONE)
            rows = [i for i in rows if when(i["updated"]) >= since]
        elif m := re.search(r"updated >= -(\d+)m ORDER", jql):  # relative: no zone at all
            since = self.now() - timedelta(minutes=int(m[1]))
            rows = [i for i in rows if when(i["updated"]) >= since]
        else:  # an unbounded query is only the reconcile's, and it names a project
            assert "project = " in jql, jql
        if m := re.search(r"project = (\d+)", jql):
            rows = [i for i in rows if i["project"] == m[1]]
        rows.sort(key=lambda i: (when(i["updated"]), int(i["id"])), reverse="DESC" in jql)
        tok = b.get("nextPageToken", "")
        if tok and self.bad_tokens:
            return 400, {}, b'{"errorMessages": ["bad token"]}'
        off = int(tok[1:]) if tok else 0
        n = min(b["maxResults"], self.page_cap)
        out = {"issues": [self.render(i, want) for i in rows[off : off + n]]}
        if off + n < len(rows):
            out["nextPageToken"] = f"p{off + n}"
        else:
            out["isLast"] = True
        return self.ok(out)

    def route(self, method, p, q, body):
        no = (404, {}, b"{}")
        if p == "/rest/api/3/search/jql":
            assert method == "POST"
            return self.search(body)
        assert method == "GET", p
        if p == "/rest/api/3/project/search":
            assert q.get("status") == "live"
            rows = [
                {"id": k, "key": v["key"], "lead": {"accountId": v["lead"]} if v["lead"] else None}
                for k, v in self.projects.items()
                if v["listed"]
            ]
            return self.page(rows, q)
        if m := re.fullmatch(r"/rest/api/3/project/(\d+)/permissionscheme", p):
            pr = self.projects.get(m[1])
            return self.ok({"id": pr["scheme"], "name": "scheme"}) if pr and pr["scheme"] else no
        if m := re.fullmatch(r"/rest/api/3/permissionscheme/(\d+)/permission", p):
            assert q.get("expand") == "all"
            got = self.schemes.get(m[1])
            if got is None:
                return no
            return self.ok(
                {"permissions": [{"id": 1, **x} for x in got] if isinstance(got, list) else got}
            )
        if m := re.fullmatch(r"/rest/api/3/project/(\d+)/role/(\d+)", p):
            actors = self.roles.get(m[1], {}).get(m[2])
            return no if actors is None else self.ok({"id": int(m[2]), "actors": actors})
        if p == "/rest/api/3/group/bulk":
            rows = [{"groupId": k, "name": v["name"]} for k, v in self.groups.items()]
            return self.page(rows, q)
        if p == "/rest/api/3/group/member":
            gr = self.groups.get(q["groupId"])
            if gr is None:
                return no
            rows = [
                {"accountId": a, "accountType": "atlassian", "active": True} for a in gr["members"]
            ]
            return self.page(rows, q)
        if m := re.fullmatch(r"/rest/api/3/issue/(\d+)/comment", p):
            i = self.issues.get(m[1])
            if i is None:
                return no
            cs = i["comments"]
            start, n = int(q.get("startAt", 0)), int(q.get("maxResults", 50))
            return self.ok({"comments": cs[start : start + n], "total": len(cs), "startAt": start})
        if m := re.fullmatch(r"/rest/api/3/issue/(\d+)", p):
            i = self.issues.get(m[1])
            return self.ok(self.render(i, q["fields"].split(","))) if i else no
        raise AssertionError(f"the fake has no {p}")


def http_for(fake: FakeJira, clock=None) -> conn_sync._Http:
    run = SimpleNamespace(
        clock=clock or conn_kit.Clock(T0),
        check=lambda: None,
        requests=0,
        s=SimpleNamespace(max_requests=600),
    )
    fake.now = run.clock  # the fake reads a relative bound against the same clock
    return conn_sync._Http(run, ("api.atlassian.com", "auth.atlassian.com"), fake, True, None)


def cfg(**over):
    return {"cid": CID, **CFG, **over}


def started(fake, clock=None, **over):
    """A connector and its Http as `conn_sync` makes them: `http.auth` set from `auth`."""
    c, h = Jira(cfg(**over)), http_for(fake, clock)
    h.auth = c.auth(BLOB, h)
    return c, h


def restart() -> None:
    for cache in (conn_atlassian._TOKENS, conn_sync._WAKE):
        cache.clear()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    restart()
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


@pytest.fixture
def fake():
    return FakeJira()


@pytest.fixture
def clock():
    return conn_kit.Clock(T0)


@pytest.fixture
def jr(fake, clock):
    c, h = started(fake, clock)
    return c, fake, h, clock


def round_(c, http, cursor=None, calls=40):
    """Run `changes` until it says no more: (all changes, last cursor, number of calls)."""
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, 50)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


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


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Jira as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, cfg_=None, store=None, fake=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = fake or FakeJira()
        self.fake.now = self.clock
        self.team = store or Store(root)
        self.team.connectors_add(
            CID, "jira", conn.check_config("jira", {**CFG, **(cfg_ or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), BLOB)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "jira", self.clock)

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

    def readers_of(self, scope):
        s = self.reader()
        try:
            return {
                r[0]
                for r in s._q(
                    "SELECT r.principal FROM readers r JOIN scopes s ON s.acl = r.acl "
                    "WHERE s.ext = ?",
                    (scope,),
                )
            }
        finally:
            s.close()

    def keys(self):
        s = self.reader()
        try:
            return {r[0] for r in s._q("SELECT ext FROM items")}
        finally:
            s.close()

    def scope_of(self, key):
        s = self.reader()
        try:
            return s._q(
                "SELECT s.ext FROM items i JOIN scopes s ON s.sid = i.scope WHERE i.ext = ?", (key,)
            )[0][0]
        finally:
            s.close()

    def reconcile(self, *scopes):
        """The reconcile pass on its own, over the stored scopes named."""
        st = ConnStore.writer(self.root, CID, "jira", self.clock)
        run = conn_sync._Run(
            self.root,
            CID,
            st,
            conn.settings({}),
            clock=self.clock,
            mono=time.monotonic,
            turn_s=20.0,
            suppressed=set(),
        )
        c = Jira(cfg())
        run.http = conn_sync._Http(run, c.hosts(), self.fake, True, None)
        run.http.auth = c.auth(BLOB, run.http)
        conn_sync._reconcile_pass(run, c, 1, list(scopes))
        left = {r[0] for r in st._q("SELECT ext FROM items")}
        st.close()
        return run, left


@pytest.fixture
def world(team_root):
    return World(team_root)


def keys_of(*nums):
    return {I[n] for n in nums}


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


# ---- the member surfaces: find and read, as paired askers ----------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    for acct, who in ((ALICE, "a"), (CAROL, "b")):  # `admin` is mapped to nobody
        w.store.conn_ids_set(CID, account_ext(acct), w.ids[who], "admin", "t")
    assert world.sync()["error"] == "none"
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


def titles(w, who, q):
    return {h["title"] for h in run(w, who, federate.find, q)}


def test_an_ops_issue_is_found_and_read_by_its_readers_only(gate):
    w, world = gate
    assert titles(w, "b", "budgetcanary") == {"Budget review"}  # the ops group
    assert titles(w, "a", "budgetcanary") == set() == titles(w, "admin", "budgetcanary")
    ref = ref_of(world, I[304])
    out = run(w, "b", federate.read, ref)
    assert out["space"] == "conn-jr" and "budgetcanary" in out["text"]
    assert out["url"] == "https://acme.atlassian.net/browse/OPS-1"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("a", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("budgetcanary", "budget review", "Customer Joe"):
            assert "budgetcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "budgetcanary" not in json.dumps(run(w, who, federate.recall, q))


def test_what_jira_hides_is_found_by_nobody(gate):
    w, _ = gate
    for who in ("a", "b", "admin"):
        for word in (
            "payrollcanary",
            "mysterycanary",
            "secretcomment",
            "internalcomment",
            "anyonecanary",
            "teamcanary",
        ):
            assert titles(w, who, word) == set(), (who, word)
    for who in ("a", "b"):  # both read ENG; the public comment is part of the page
        assert titles(w, who, "pipelinecanary") == {"Pipeline broken"}
        assert titles(w, who, "publiccomment") == {"Pipeline broken"}
    assert titles(w, "admin", "pipelinecanary") == set()


def test_a_group_member_removed_upstream_is_cut_off_for_find_and_read(gate):
    w, world = gate
    assert titles(w, "a", "outagecanary") == {"Outage runbook"}
    ref = ref_of(world, I[302])
    world.fake.groups[GDEV]["members"].remove(ALICE)
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "a", "outagecanary") == set() and titles(w, "b", "outagecanary")
    with pytest.raises(VaultError):
        run(w, "a", federate.read, ref)


def test_a_dead_job_hides_the_issues_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "pipelinecanary")
    world.clock.advance(minutes=61)
    assert titles(w, "a", "pipelinecanary") == set() and titles(w, "b", "budgetcanary") == set()
