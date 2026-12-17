"""Shared fakes and fixtures for the Confluence connector tests, not collected by pytest."""

from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_atlassian,
    conn_confluence,
    conn_sync,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_atlassian import account_ext
from keepfold_business.conn_confluence import Confluence
from keepfold_business.conn_store import ConnStore
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

FIX = Path(__file__).parent / "fixtures" / "confluence"


CID, CLOUD, ORG = "cf", "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d", "org-0001"


CLIENT, SECRET_V, ORG_KEY = "client-abc123", "s3cr3t-value-xyz-987", "org-key-ABCDEF-55"


BLOB = json.dumps({"client_id": CLIENT, "client_secret": SECRET_V, "org_api_key": ORG_KEY}).encode()


CFG = {"cloud_id": CLOUD, "org_id": ORG, "site": "acme.atlassian.net"}


BASE = "https://acme.atlassian.net/wiki"


LEAK = "leaky-upstream-text-123"


T0 = "2026-12-08T12:00:00Z"


ALICE, BOB, CAROL, DAVE = (
    "712020:alice0001",
    "712020:bob00002",
    "5b10ac8d82e05b22cc7d4ef5",
    "712020:dave0004",
)


GENG, GOPS = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def u(acct: str) -> str:
    return conn.principal(CID, "u", account_ext(acct))


def g(gid: str) -> str:
    return conn.principal(CID, "g", gid)


U = {"alice": u(ALICE), "bob": u(BOB), "carol": u(CAROL), "dave": u(DAVE)}


WORDS = (
    "handbook",
    "runbook",
    "salary",
    "payroll",
    "operations",
    "teamonly",
    "folderdoc",
    "editlocked",
    "grouprestricted",
    "embedded",
)


P = {n: f"page:{n}" for n in range(101, 114)}


OPEN_READERS = {u(DAVE), g(GENG)}  # ENG's space readers, groups as groups


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeConf:
    """`fetch_raw` for the two Atlassian hosts, over `world.json`. `mode` is the role mode the site
    answers (`None`: a 404, a site with no roles). `status[part]` forces a status for any path
    holding `part`. `page_cap` and `v1_cap` are the most rows a v2 and a v1 page serve."""

    def __init__(self):
        w = fx("world")
        self.users, self.org_users, self.groups = w["users"], w["org_users"], w["groups"]
        self.roles, self.spaces, self.folders = w["roles"], w["spaces"], w["folders"]
        self.pages = {p["id"]: p for p in w["pages"]}
        self.mode: str | None = "PRE_ROLES"
        self.valid: set[str] = set()
        self.token_n = 0
        self.page_cap, self.v1_cap = 3, 2
        self.status: dict[str, int] = {}
        self.ancestors: dict[str, list] = {}  # page id -> rows, instead of the real chain
        self.calls: list[tuple] = []  # method, host, path, query, headers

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
            tok = f"cf-token-{self.token_n}-0123456789abcdef"
            self.valid.add(tok)
            return 200, {}, json.dumps({**fx("token"), "access_token": tok}).encode()
        bearer = hdr.get("authorization", "")
        if path.startswith("/admin/"):
            if bearer != f"Bearer {ORG_KEY}":
                return 401, {}, b"{}"
            return self.ok({"data": self.org_users, "links": {}})
        if bearer.removeprefix("Bearer ") not in self.valid:
            return 401, {}, b"{}"
        root = f"/ex/confluence/{CLOUD}"
        assert path.startswith(root), path
        return self.route(path[len(root) :], q)

    @staticmethod
    def ok(d):
        return 200, {}, json.dumps(d).encode()

    def v2(self, rows, q, path):
        off = int(q["cursor"][1:]) if q.get("cursor") else 0
        n = min(int(q.get("limit", 25)), self.page_cap)
        links = {"base": BASE}
        if off + n < len(rows):
            links["next"] = f"{path}?cursor=c{off + n}&limit={n}"
        return self.ok({"results": rows[off : off + n], "_links": links})

    def page_json(self, p, q):
        key = next(s["key"] for i, s in self.spaces.items() if i == p["spaceId"])
        d = {
            "id": p["id"],
            "status": p["status"],
            "title": p["title"],
            "spaceId": p["spaceId"],
            "parentId": p["parentId"],
            "parentType": p["parentType"],
            "authorId": ALICE,
            "version": {"createdAt": p["modified"], "number": 1},
            "_links": {
                "base": BASE,
                "webui": f"/spaces/{key}/pages/{p['id']}/" + p["title"].replace(" ", "+"),
            },
        }
        if q.get("body-format") == "storage":
            d["body"] = {"storage": {"representation": "storage", "value": p["body"]}}
        return d

    def visible_page(self, pid):
        p = self.pages.get(pid)
        return None if p is None or p.get("hidden") else p

    def route(self, p, q):
        no = (404, {}, b"{}")
        if p == "/wiki/api/v2/pages":
            rows = sorted(
                (
                    x
                    for x in self.pages.values()
                    if x["status"] == q.get("status", "current") and not x.get("hidden")
                ),
                key=lambda x: (x["modified"], int(x["id"])),
                reverse=True,
            )
            return self.v2([self.page_json(x, q) for x in rows], q, p)
        if m := re.fullmatch(r"/wiki/api/v2/pages/(\d+)", p):
            pg = self.visible_page(m[1])
            return self.ok(self.page_json(pg, q)) if pg else no
        if m := re.fullmatch(r"/wiki/api/v2/pages/(\d+)/restriction-state", p):
            pg = self.visible_page(m[1])
            return self.ok({"state": pg["state"]}) if pg else no
        if m := re.fullmatch(r"/wiki/api/v2/pages/(\d+)/ancestors", p):
            return self.ok({"results": self.ancestors.get(m[1], self.chain(m[1])), "_links": {}})
        if m := re.fullmatch(r"/wiki/api/v2/folders/(\d+)/restriction-state", p):
            return self.ok({"state": self.folders[m[1]]["state"]}) if m[1] in self.folders else no
        if p == "/wiki/api/v2/space-role-mode":
            return no if self.mode is None else self.ok({"mode": self.mode})
        if p == "/wiki/api/v2/space-roles":
            return self.v2(self.roles, q, p)
        if m := re.fullmatch(r"/wiki/api/v2/spaces/(\d+)/(permissions|role-assignments)", p):
            sp = self.spaces.get(m[1])
            if sp is None:
                return no
            return self.v2(sp["permissions" if m[2] == "permissions" else "role_assignments"], q, p)
        if m := re.fullmatch(r"/wiki/rest/api/content/(\d+)/restriction/byOperation/read", p):
            return self.restriction(m[1], q)
        if p == "/wiki/rest/api/group":
            rows = [{"type": "group", "name": v["name"], "id": k} for k, v in self.groups.items()]
            return self.v1(rows, q)
        if m := re.fullmatch(r"/wiki/rest/api/group/([^/]+)/membersByGroupId", p):
            if m[1] not in self.groups:
                return no
            rows = [
                {"accountId": a, "accountType": "atlassian", "active": True}
                for a in self.groups[m[1]]["members"]
            ]
            return self.v1(rows, q)
        raise AssertionError(f"the fake has no {p}")

    def v1(self, rows, q):
        start, n = int(q.get("start", 0)), min(int(q.get("limit", 50)), self.v1_cap)
        chunk = rows[start : start + n]
        return self.ok({"results": chunk, "start": start, "limit": n, "size": len(chunk)})

    def chain(self, pid):
        out, cur = [], self.pages[pid]
        while cur["parentId"] is not None:
            out.append({"id": cur["parentId"], "type": cur["parentType"]})
            cur = self.pages.get(cur["parentId"])
            if cur is None:
                break
        return out[::-1]  # top to bottom

    def restriction(self, nid, q):
        node = self.pages.get(nid) or self.folders.get(nid)
        if node is None:
            return 404, {}, b"{}"
        start, n = int(q.get("start", 0)), min(int(q.get("limit", 100)), self.v1_cap)

        def part(rows, f):
            ch = rows[start : start + n]
            return {"results": [f(x) for x in ch], "start": start, "limit": n, "size": len(ch)}

        return self.ok(
            {
                "operation": "read",
                "restrictions": {
                    "user": part(
                        node["users"],
                        lambda a: {"accountId": a, "accountType": "atlassian", "type": "known"},
                    ),
                    "group": part(
                        node["groups"],
                        lambda x: {
                            "type": "group",
                            "id": x,
                            "name": self.groups.get(x, {}).get("name", ""),
                        },
                    ),
                },
                "_links": {},
            }
        )


def http_for(fake: FakeConf, clock=None) -> conn_sync._Http:
    run = SimpleNamespace(
        clock=clock or conn_kit.Clock(T0),
        check=lambda: None,
        requests=0,
        s=SimpleNamespace(max_requests=600),
    )
    return conn_sync._Http(run, ("api.atlassian.com", "auth.atlassian.com"), fake, True, None)


def cfg(**over):
    return {"cid": CID, **CFG, **over}


def started(fake, clock=None, **over):
    """A connector and its Http as `conn_sync` makes them: `http.auth` set from `auth`."""
    c, h = Confluence(cfg(**over)), http_for(fake, clock)
    h.auth = c.auth(BLOB, h)
    return c, h


def restart() -> None:
    for cache in (conn_atlassian._TOKENS, conn_confluence._CACHE, conn_sync._WAKE):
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
    return FakeConf()


@pytest.fixture
def clock():
    return conn_kit.Clock(T0)


@pytest.fixture
def cf(fake, clock):
    c, h = started(fake, clock)
    return c, fake, h, clock


def acl_of(c, h, n: int, etag=None) -> conn.Acl:
    return c.acl(h, P[n], etag)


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
    """`conn_sync.sync_all` with the fake Confluence as `fetch`, a fake clock, a fake credential."""

    def __init__(self, root, cfg_=None, store=None, fake=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = fake or FakeConf()
        self.team = store or Store(root)
        self.team.connectors_add(
            CID, "confluence", conn.check_config("confluence", {**CFG, **(cfg_ or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), BLOB)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "confluence", self.clock)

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

    def readers_of(self, key):
        s = self.reader()
        try:
            return {
                r[0]
                for r in s._q(
                    "SELECT r.principal FROM readers r JOIN scopes s ON s.acl = r.acl "
                    "WHERE s.ext = ?",
                    (key,),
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


@pytest.fixture
def world(team_root):
    return World(team_root)


def keys_of(*nums):
    return {P[n] for n in nums}


# ---- the member surfaces: find and read, as paired askers ----------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    for acct, who in ((ALICE, "a"), (BOB, "b")):  # `admin` is mapped to nobody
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
