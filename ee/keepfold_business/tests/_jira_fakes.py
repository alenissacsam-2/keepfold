"""Shared fakes and fixtures for the Jira connector tests, not collected by pytest."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import conn, conn_atlassian, conn_sync, federate, local_auth, web_auth
from keepfold_business.conn_atlassian import account_ext
from keepfold_business.conn_jira import Jira
from keepfold_business.conn_store import ConnStore
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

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
