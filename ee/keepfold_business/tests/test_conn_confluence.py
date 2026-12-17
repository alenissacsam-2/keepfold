"""R50 C6: the Confluence Cloud connector, on a hand-written site
(`tests/fixtures/confluence/*.json`, shapes from Atlassian's v2 and v1 docs, no recorded data).
No network, no sleep: `FakeConf` is `egress.fetch_raw` for auth.atlassian.com and
api.atlassian.com, with cursor paging, the v1 restriction paging, per-path forced statuses and a
record of every call. The unit tests drive the connector through the real `conn_sync._Http`
(status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a fake clock and
the member surfaces (`federate.find`, `federate.read`)."""

from __future__ import annotations

import json
import logging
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
    conn_store,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_atlassian import account_ext
from keepfold_business.conn_confluence import Confluence, storage_text
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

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


def test_a_restricted_page_is_found_and_read_by_its_readers_only(gate):
    w, world = gate
    assert titles(w, "a", "salary") == {"Salary"}
    assert titles(w, "b", "salary") == set() == titles(w, "admin", "salary")
    ref = ref_of(world, P[103])
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-cf" and "salarycanary" in out["text"]
    assert out["url"] == f"{BASE}/spaces/ENG/pages/103/Salary"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("salarycanary", "salary bands", "payroll"):
            assert "salarycanary" not in json.dumps(run(w, who, federate.find, q))
            assert "salarycanary" not in json.dumps(run(w, who, federate.recall, q))


def test_a_page_in_a_restricted_folder_is_bobs_and_not_alices(gate):
    w, _ = gate
    assert titles(w, "b", "folderdoc") == {"Folderdoc"}
    assert titles(w, "a", "folderdoc") == set() == titles(w, "admin", "folderdoc")
    # the group page: both engineers, not the Keepfold admin; a Team-restricted page: nobody
    assert (
        titles(w, "a", "grouprestricted")
        == {"Grouprestricted"}
        == titles(w, "b", "grouprestricted")
    )
    assert titles(w, "admin", "grouprestricted") == set()
    for who in ("a", "b", "admin"):
        assert titles(w, who, "teamonly") == set() == titles(w, who, "embedded")


def test_a_restriction_added_upstream_hides_the_page_from_a_reader_in_one_pass(gate):
    w, world = gate
    assert titles(w, "b", "runbook") == {"Runbook"}
    ref = ref_of(world, P[102])
    world.fake.pages["102"].update(state="VIEW_RESTRICTED", users=[ALICE])
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "b", "runbook") == set() and titles(w, "a", "runbook") == {"Runbook"}
    with pytest.raises(VaultError):
        run(w, "b", federate.read, ref)


def test_a_dead_job_hides_the_pages_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "handbook")
    world.clock.advance(minutes=61)
    assert titles(w, "a", "handbook") == set() and titles(w, "b", "salary") == set()
