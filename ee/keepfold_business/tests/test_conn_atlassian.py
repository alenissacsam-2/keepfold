"""R50 F3a: the Atlassian helper, on hand-written fixtures (`tests/fixtures/atlassian`, shapes
from Atlassian's docs, no recorded data). No network, no sleep: `FakeAtl` is `egress.fetch_raw` for
auth.atlassian.com (the token endpoint) and api.atlassian.com (product and admin APIs), and
the tests drive the helper through the real `conn_sync._Http`, so the status typing (429, 401,
404, 5xx) and `auth=False` are the framework's own."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from keepfold_business import conn, conn_atlassian, conn_sync
from keepfold_business.conn_atlassian import Atlassian, account_ext, account_id
from keepfold_business.conn_sync import Denied, RateLimited, SyncError, Transient

FIX = Path(__file__).parent / "fixtures" / "atlassian"
CID, CLOUD, ORG = "atl", "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d", "org-0001"
CLIENT, SECRET_V, ORG_KEY = "client-abc123", "s3cr3t-value-xyz-987", "org-key-ABCDEF-55"
BLOB = json.dumps({"client_id": CLIENT, "client_secret": SECRET_V, "org_api_key": ORG_KEY}).encode()
BLOB_NO_ORG = json.dumps({"client_id": CLIENT, "client_secret": SECRET_V}).encode()
SERVER_PAGE = 2  # the fake serves at most this many rows a page, whatever is asked
T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class Conf(Atlassian):
    product = "confluence"


class Jira(Atlassian):
    product = "jira"


class FakeAtl:
    """`fetch_raw` for the two Atlassian hosts. Tokens are `atl-token-<n>`; only the newest one the
    token endpoint gave is accepted, and `revoke()` makes every one stale. `status[path]` forces a
    status, `page_status[(path, page)]` one page of a list, `override[path]` a whole answer."""

    def __init__(self):
        self.token_n, self.valid = 0, set()
        self.expires_in = 3600
        self.token_body: dict | None = None
        # method, host, path, query, headers, body
        self.calls: list[tuple[str, str, str, dict, dict, bytes]] = []
        self.status: dict[str, int] = {}
        self.page_status: dict[tuple[str, int], int] = {}
        self.override: dict = {}
        self.conf_members, self.jira_members = fx("confluence_members"), fx("jira_members")
        self.conf_groups, self.jira_groups = fx("confluence_groups"), fx("jira_groups")
        self.spaces, self.users = fx("spaces"), fx("org_users")

    def revoke(self):
        self.valid.clear()

    def paths(self, host):
        return [p for _, h, p, *_ in self.calls if h == host]

    def hdrs(self, path_part):
        return [h for _, _, p, _, h, _ in self.calls if path_part in p]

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
        assert u.scheme == "https" and u.hostname in hosts, url
        q = dict(parse_qsl(u.query))
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        path = unquote(u.path)
        self.calls.append((method, u.hostname, path, q, hdr, body or b""))
        if st_ := self.status.get(path):
            return st_, {}, b"{}"
        if fn := self.override.get(path):
            return fn(q)
        if u.hostname == "auth.atlassian.com":
            assert path == "/oauth/token" and method == "POST"
            self.token_n += 1
            tok = f"atl-token-{self.token_n}-0123456789abcdef"
            self.valid.add(tok)
            d = (
                self.token_body
                if self.token_body is not None
                else {**fx("token"), "access_token": tok, "expires_in": self.expires_in}
            )
            return 200, {}, json.dumps(d).encode()
        bearer = hdr.get("authorization", "")
        if path.startswith("/admin/"):
            if bearer != f"Bearer {ORG_KEY}":
                return 401, {}, b"{}"
            return self.admin(path, q)
        if bearer.removeprefix("Bearer ") not in self.valid:
            return 401, {}, b"{}"
        return self.product(path, q)

    def _page(self, path, rows, q, style, key, last_flag):
        sp, lp = style
        start, n = int(q.get(sp, 0)), min(int(q.get(lp, 50)), SERVER_PAGE)
        if code := self.page_status.get((path, start // n)):
            return code, {}, b"{}"
        chunk = rows[start : start + n]
        d = {key: chunk, "start" if sp == "start" else "startAt": start}
        d |= {"isLast": start + n >= len(rows)} if last_flag else {"limit": n, "size": len(chunk)}
        return 200, {}, json.dumps(d).encode()

    def product(self, path, q):
        c, j = f"/ex/confluence/{CLOUD}", f"/ex/jira/{CLOUD}"
        if path == c + "/wiki/rest/api/group":
            return self._page(
                path, self.conf_groups["results"], q, conn_atlassian.CONF, "results", False
            )
        if path.startswith(c + "/wiki/rest/api/group/") and path.endswith("/membersByGroupId"):
            g = path.split("/")[-2]
            return self._page(path, self.conf_members[g], q, conn_atlassian.CONF, "results", False)
        if path == j + "/rest/api/3/group/bulk":
            return self._page(
                path, self.jira_groups["values"], q, conn_atlassian.JIRA, "values", True
            )
        if path == j + "/rest/api/3/group/member":
            return self._page(
                path, self.jira_members[q["groupId"]], q, conn_atlassian.JIRA, "values", True
            )
        if path == c + "/wiki/api/v2/spaces":
            page = {"": 0, "c2": 1}[q.get("cursor", "")]
            return 200, {}, json.dumps(self.spaces[page]).encode()
        return 404, {}, b"{}"

    def admin(self, path, q):
        assert path == f"/admin/v1/orgs/{ORG}/users"
        rows, p = self.users["data"], {"": 0, "p2": 1, "p3": 2}[q.get("cursor", "")]
        chunk = rows[p * 4 : (p + 1) * 4]
        d: dict = {"data": chunk, "meta": self.users["meta"], "links": {"self": "x"}}
        if (p + 1) * 4 < len(rows):
            d["links"]["next"] = f"p{p + 2}"  # the admin API gives a bare cursor token
        return 200, {}, json.dumps(d).encode()


class Clock:
    now = T0

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    c.now = T0
    monkeypatch.setattr(conn_atlassian, "_utcnow", c)
    return c


@pytest.fixture(autouse=True)
def _clean(clock):
    conn_atlassian._TOKENS.clear()
    yield


@pytest.fixture
def fake():
    return FakeAtl()


def http_for(fake: FakeAtl, clock=None) -> conn_sync._Http:
    run = SimpleNamespace(
        clock=clock or Clock(), check=lambda: None, requests=0, s=SimpleNamespace(max_requests=600)
    )
    return conn_sync._Http(run, ("api.atlassian.com", "auth.atlassian.com"), fake, True, None)


def cfg(**over):
    return {"cid": CID, "cloud_id": CLOUD, "org_id": ORG, **over}


def started(fake, cls=Conf, blob=BLOB, **over):
    """A connector and its Http, as `conn_sync` makes them: `http.auth` set from `auth`."""
    c, h = cls(cfg(**over)), http_for(fake)
    h.auth = c.auth(blob, h)
    return c, h


# ---- config ----------------------------------------------------------


def test_check_site():
    out = conn_atlassian.check_site(
        {"cloud_id": CLOUD.upper(), "org_id": ORG, "site": "Acme.Atlassian.net", "other": 1}
    )
    assert out == {"cloud_id": CLOUD, "org_id": ORG, "site": "acme.atlassian.net"}
    assert conn_atlassian.check_site({"cloud_id": CLOUD}) == {"cloud_id": CLOUD}
    for bad in (
        {},
        {"cloud_id": "nope"},
        {"cloud_id": CLOUD + "0"},
        {"cloud_id": 5},
        {"cloud_id": CLOUD, "org_id": ""},
        {"cloud_id": CLOUD, "org_id": "a b"},
        {"cloud_id": CLOUD, "org_id": 7},
        {"cloud_id": CLOUD, "site": "evil.example"},
        {"cloud_id": CLOUD, "site": "acme.atlassian.net/x"},
        {"cloud_id": CLOUD, "site": "localhost"},
    ):
        with pytest.raises(ValueError):
            conn_atlassian.check_site(bad)


def test_hosts_and_product():
    assert Conf(cfg()).hosts() == ("api.atlassian.com", "auth.atlassian.com")
    with pytest.raises(ValueError):
        Atlassian(cfg())  # a kind must say which product


@pytest.mark.parametrize(
    "blob",
    [
        b"",
        b"not json",
        b"[]",
        b"\xff\xfe",
        b"{}",
        b'{"client_id": "a"}',
        b'{"client_id": "a", "client_secret": ""}',
        b'{"client_id": "a b", "client_secret": "x"}',
        b'{"client_id": "a", "client_secret": "x\\ny"}',
        b'{"client_id": "a", "client_secret": 5}',
        b'{"client_id": "a", "client_secret": "x", "org_api_key": 5}',
        b'{"client_id": "a", "client_secret": "x", "org_api_key": ""}',
        b'{"client_id": "a", "client_secret": "x", "extra": "y"}',
    ],
)
def test_bad_credential(fake, blob):
    with pytest.raises(Denied) as e:
        Conf(cfg()).auth(blob, http_for(fake))
    assert e.value.reason == "bad_credential" and not fake.calls


def test_credential_without_org_key_is_fine(fake):
    assert started(fake, blob=BLOB_NO_ORG)[1].auth["Authorization"].startswith("Bearer atl-token-1")


# ---- the token grant ----------------------------------------------------------


def test_token_request_shape(fake):
    started(fake)
    ((method, host, path, _, hdr, body),) = fake.calls
    assert (method, host, path) == ("POST", "auth.atlassian.com", "/oauth/token")
    assert dict(parse_qsl(body.decode())) == {
        "grant_type": "client_credentials",
        "client_id": CLIENT,
        "client_secret": SECRET_V,
    }
    assert hdr["content-type"] == "application/x-www-form-urlencoded"
    assert "authorization" not in hdr  # the token request carries no bearer, ever


def test_token_cached_across_turns_and_objects(fake, clock):
    c, h = started(fake)
    assert h.auth == {"Authorization": "Bearer atl-token-1-0123456789abcdef"}
    clock.advance(minutes=54)  # a new connector object each turn: the cache is the module's
    started(fake)
    assert fake.token_n == 1
    clock.advance(minutes=1, seconds=1)  # 55 min: within the 5 minute margin of a 60 minute token
    started(fake)
    assert fake.token_n == 2


def test_token_expires_in_is_respected(fake, clock):
    fake.expires_in = 600  # 10 min: used for 5
    started(fake)
    clock.advance(minutes=4)
    started(fake)
    assert fake.token_n == 1
    clock.advance(minutes=2)
    started(fake)
    assert fake.token_n == 2


def test_token_never_kept_longer_than_an_hour(fake, clock):
    fake.expires_in = 86400  # the upstream says a day: an hour is the cap
    started(fake)
    clock.advance(minutes=56)
    started(fake)
    assert fake.token_n == 2


def test_token_too_short_to_keep_is_used_once(fake):
    fake.expires_in = 120  # inside the margin already
    c, h = started(fake)
    assert h.auth["Authorization"].endswith("0123456789abcdef") and not conn_atlassian._TOKENS
    started(fake)
    assert fake.token_n == 2


def test_rotated_secret_buys_a_new_token(fake):
    started(fake)
    started(fake, blob=json.dumps({"client_id": CLIENT, "client_secret": "rotated"}).encode())
    assert fake.token_n == 2


def test_denied_drops_the_token(fake):
    c, h = started(fake)
    fake.revoke()  # the upstream refuses the token now
    with pytest.raises(Denied):
        c.get(h, "/wiki/api/v2/spaces")
    assert not conn_atlassian._TOKENS
    c2, h2 = started(fake)  # the next turn buys a new token and works
    assert fake.token_n == 2 and c2.get(h2, "/wiki/api/v2/spaces")["results"]


def test_not_found_and_server_errors_keep_the_token(fake):
    c, h = started(fake)
    for code, err in ((404, conn_sync.NotFound), (503, Transient)):
        fake.status[f"/ex/confluence/{CLOUD}/wiki/api/v2/x"] = code
        with pytest.raises(err):
            c.get(h, "/wiki/api/v2/x")
    assert conn_atlassian._TOKENS and fake.token_n == 1


def test_token_endpoint_refusals_are_reason_words(fake):
    fake.status["/oauth/token"] = 401
    with pytest.raises(Denied) as e:
        started(fake)
    assert e.value.reason == "denied" and not conn_atlassian._TOKENS
    fake.status["/oauth/token"] = 400  # invalid_client
    with pytest.raises(Denied) as e:
        started(fake)
    assert e.value.reason == "rejected"
    fake.status["/oauth/token"] = 429
    with pytest.raises(RateLimited):
        started(fake)


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"access_token": ""},
        {"access_token": 5},
        {"access_token": "has space"},
        {"access_token": "tokén"},
        {"access_token": "x" * 4097},
        {"access_token": "okok", "token_type": "MAC"},
        {"access_token": "okok", "token_type": 7},
    ],
)
def test_bad_token_answers(fake, body):
    fake.token_body = body
    with pytest.raises(Denied) as e:
        started(fake)
    assert e.value.reason == "bad_token" and not conn_atlassian._TOKENS


def test_token_answer_not_json(fake):
    fake.override["/oauth/token"] = lambda q: (200, {}, b"<html>")
    with pytest.raises(SyncError) as e:
        started(fake)
    assert e.value.reason == "bad_answer"


def test_a_long_token_is_not_cut(fake):
    fake.token_body = {"access_token": "t" * 600, "expires_in": 3600, "token_type": "bearer"}
    assert started(fake)[1].auth["Authorization"] == "Bearer " + "t" * 600


# ---- rate limits ----------------------------------------------------------


def test_rate_limit_is_typed_by_the_framework(fake, clock):
    c, h = started(fake)
    fake.override[f"/ex/confluence/{CLOUD}/wiki/api/v2/x"] = lambda q: (
        429,
        {"retry-after": "1847"},
        b"{}",
    )
    with pytest.raises(RateLimited) as e:
        c.get(h, "/wiki/api/v2/x")
    assert e.value.until == h.run.clock() + timedelta(seconds=1847)
    assert conn_atlassian._TOKENS  # a limit is not a refusal: the token stays


# ---- the two auth headers never cross ----------------------------------------------------------


def test_org_key_and_token_go_to_their_own_api_only(fake):
    c, h = started(fake)
    assert c.identities(h)
    assert c.get(h, "/wiki/api/v2/spaces")["results"]
    admin = fake.hdrs("/admin/")
    prod = fake.hdrs("/ex/")
    assert admin and prod
    assert all(x["authorization"] == f"Bearer {ORG_KEY}" for x in admin)
    assert all(x["authorization"].startswith("Bearer atl-token-") for x in prod)
    # the client secret goes to the token call only
    assert not any(SECRET_V in str(x) for x in fake.calls[1:])


# ---- paging ----------------------------------------------------------


def test_cursor_paging_follows_the_relative_link(fake):
    c, h = started(fake)
    rows = c.cursor_all(h, "/wiki/api/v2/spaces", {"limit": 2})
    assert [r["key"] for r in rows] == ["ENG", "OPS", "HR"]
    assert fake.paths("api.atlassian.com")[-1] == f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/wiki/api/v2/spaces?cursor=c2",
        "https://acme.atlassian.net/wiki/api/v2/spaces?cursor=c2",  # the site, not the gateway
        "http://api.atlassian.com/wiki/api/v2/spaces?cursor=c2",
        f"https://api.atlassian.com:444/ex/confluence/{CLOUD}/wiki/api/v2/spaces?cursor=c2",
        f"https://user@api.atlassian.com/ex/confluence/{CLOUD}/wiki/api/v2/spaces?cursor=c2",
        "//evil.example/wiki/api/v2/spaces?cursor=c2",
        "/wiki/api/v2/pages?cursor=c2",  # another endpoint
        "/ex/confluence/1111/wiki/api/v2/spaces?cursor=c2",  # another site
        "/wiki/api/v2/../v2/spaces?cursor=c2",
        "/wiki/api/v2/spaces",  # no cursor: the same page again
        "\\evil",
        "",
        5,
        ["x"],
    ],
)
def test_a_next_link_may_only_continue_the_same_list(fake, link):
    c, h = started(fake)
    page = {"results": [{"id": "1"}], "_links": {"next": link}}
    fake.override[f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"] = lambda q: (
        200,
        {},
        json.dumps(page).encode(),
    )
    if not link:  # an empty link is "no next page"
        assert c.cursor_all(h, "/wiki/api/v2/spaces") == [{"id": "1"}]
        return
    with pytest.raises(SyncError) as e:
        c.cursor_all(h, "/wiki/api/v2/spaces")
    assert e.value.reason == "bad_link"
    assert fake.paths("evil.example") == []  # nothing was sent anywhere else


def test_admin_cursor_is_a_bare_token_and_a_full_url_still_works(fake):
    c, h = started(fake)
    users = c.cursor_all(h, f"/admin/v1/orgs/{ORG}/users", None, "data", org=True)
    assert len(users) == 7
    calls = [q for _, _, p, q, *_ in fake.calls if p.startswith("/admin/")]
    assert calls == [{}, {"cursor": "p2"}]  # the same endpoint, the token as `cursor`
    fake.calls.clear()  # the same list, `next` given as a full admin URL
    base = fake.admin
    fake.admin = lambda path, q: (
        lambda r: (
            r[0],
            r[1],
            r[2].replace(
                b'"next": "p2"', b'"next": "https://api.atlassian.com%b?cursor=p2"' % path.encode()
            ),
        )
    )(base(path, q))
    assert len(c.cursor_all(h, f"/admin/v1/orgs/{ORG}/users", None, "data", org=True)) == 7


def test_a_cursor_is_quoted_and_keeps_the_rest_of_the_query(fake):
    c, h = started(fake)
    path = f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"
    pages = iter(
        [
            {"results": [{"id": "1"}], "_links": {"next": "kloHX1ZQ~_-=.%3D"}},
            {"results": [{"id": "2"}]},
        ]
    )
    fake.override[path] = lambda q: (200, {}, json.dumps(next(pages)).encode())
    assert len(c.cursor_all(h, "/wiki/api/v2/spaces", {"limit": 2})) == 2
    q = [q for _, _, p, q, *_ in fake.calls if p == path]
    assert q == [{"limit": "2"}, {"limit": "2", "cursor": "kloHX1ZQ~_-=.%3D"}]


@pytest.mark.parametrize("token", ["a b", "a/b", "a?b", "a#b", "a\\b", "x" * 513, "a\nb", "é"])
def test_a_refused_cursor_token_sends_nothing(fake, token):
    c, h = started(fake)
    fake.admin = lambda path, q: (
        200,
        {},
        json.dumps({"data": [], "links": {"next": token}}).encode(),
    )
    n = len(fake.calls)
    with pytest.raises(SyncError) as e:
        c.cursor_all(h, f"/admin/v1/orgs/{ORG}/users", None, "data", org=True)
    assert e.value.reason == "bad_link" and len(fake.calls) == n + 1  # no second request


def test_an_empty_next_ends_paging(fake):
    c, h = started(fake)
    fake.admin = lambda path, q: (
        200,
        {},
        json.dumps({"data": [{"id": 1}], "links": {"next": ""}}).encode(),
    )
    assert c.cursor_all(h, f"/admin/v1/orgs/{ORG}/users", None, "data", org=True) == [{"id": 1}]


def test_a_repeated_cursor_is_a_loop(fake):
    c, h = started(fake)
    fake.admin = lambda path, q: (
        200,
        {},
        json.dumps({"data": [], "links": {"next": "same"}}).encode(),
    )
    with pytest.raises(SyncError) as e:
        c.cursor_all(h, f"/admin/v1/orgs/{ORG}/users", None, "data", org=True)
    assert e.value.reason == "bad_link"


def test_a_link_loop_ends_with_an_error(fake):
    c, h = started(fake)
    page = {"results": [{"id": "1"}], "_links": {"next": "/wiki/api/v2/spaces?cursor=c2&limit=2"}}
    fake.override[f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"] = lambda q: (
        200,
        {},
        json.dumps(page).encode(),
    )
    with pytest.raises(SyncError) as e:
        c.cursor_all(h, "/wiki/api/v2/spaces", {"limit": 2})
    assert e.value.reason == "bad_link"


def test_too_many_pages_is_an_error_never_a_cut(fake, monkeypatch):
    monkeypatch.setattr(conn_atlassian, "MAX_PAGES", 3)
    c, h = started(fake)
    n = iter(range(100))
    fake.override[f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"] = lambda q: (
        200,
        {},
        json.dumps(
            {"results": [{}], "_links": {"next": f"/wiki/api/v2/spaces?cursor=k{next(n)}"}}
        ).encode(),
    )
    with pytest.raises(SyncError) as e:
        c.cursor_all(h, "/wiki/api/v2/spaces")
    assert e.value.reason == "too_many_pages"


def test_bad_answers_are_reason_words(fake):
    c, h = started(fake)
    path = f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"
    for raw in (b"not json", b"[]", b'{"results": 5}', b'{"results": [1]}', b'{"other": []}'):
        fake.override[path] = lambda q, raw=raw: (200, {}, raw)
        with pytest.raises(SyncError) as e:
            c.cursor_all(h, "/wiki/api/v2/spaces")
        assert e.value.reason == "bad_answer"


def test_paths_are_checked(fake):
    c, h = started(fake)
    for bad in ("wiki/x", "/wiki/../x", "/wiki/x y", "//x", "/wiki/x?y=1", ""):
        with pytest.raises(SyncError) as e:
            c.get(h, bad)
        assert e.value.reason == "bad_path"
    for bad in ("", ".", "..", 5, None):
        with pytest.raises(SyncError):
            conn_atlassian.seg(bad)
    assert conn_atlassian.seg("a/b c") == "a%2Fb%20c"
    assert len(fake.calls) == 1  # only the token call


# ---- group closure (X1) -------------------------------------------------------------------------

E = conn_atlassian.account_ext
ALICE, BOB, CAROL = (
    E("712020:aaaa1111-2222-3333-4444-555566667777"),
    E("5b10ac8d82e05b22cc7d4ef5"),
    E("712020:cccc"),
)
G = {
    "eng": "11111111-1111-4111-8111-111111111111",
    "ops": "22222222-2222-4222-8222-222222222222",
    "empty": "33333333-3333-4333-8333-333333333333",
}


def test_confluence_closure_is_flat_and_paged(fake):
    c, h = started(fake)
    pairs = c.members(h)
    assert sorted(pairs) == sorted(
        [
            (G["eng"], ALICE),
            (G["eng"], BOB),
            (G["eng"], E("70:20:20:x1-y2")),
            (G["ops"], BOB),
            (G["ops"], CAROL),
        ]
    )
    assert len(pairs) == len(set(pairs))  # each user once per group
    # the 8-row group came in four pages of two: the server's limit decided, not ours
    assert len(fake.paths("api.atlassian.com")) > 8


def test_confluence_closure_leaves_out_what_cannot_grant(fake):
    c, h = started(fake)
    users = {u for _, u in c.members(h)}
    assert not any(E_ in users for E_ in ("6.customer", "6.gone"))  # customer, inactive
    assert not any("with-a-dot" in u for u in users)  # a dotted id is refused
    assert "has space" not in c.groups(h)  # a group id that is no ext makes no reader
    assert c.groups(h) == sorted(G.values())  # the empty group is still a group


def test_jira_closure(fake):
    c, h = started(fake, cls=Jira)
    assert sorted(c.members(h)) == sorted(
        [
            ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", ALICE),
            ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", BOB),
            ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", CAROL),
            ("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", ALICE),
        ]
    )
    member_calls = [q for _, _, p, q, *_ in fake.calls if p.endswith("/group/member")]
    assert member_calls and all(q["includeInactiveUsers"] == "false" for q in member_calls)


def test_closure_is_whole_or_raises(fake):
    c, h = started(fake)
    path = f"/ex/confluence/{CLOUD}/wiki/rest/api/group/{G['eng']}/membersByGroupId"
    fake.page_status[(path, 1)] = 502  # the second page of one group fails
    with pytest.raises(Transient):
        c.members(h)
    c, h = started(fake, cls=Jira)
    fake.page_status[(f"/ex/jira/{CLOUD}/rest/api/3/group/bulk", 0)] = 502
    with pytest.raises(Transient):
        c.members(h)


def test_closure_principals_pass_the_framework(fake):
    c, h = started(fake)
    for g, u in c.members(h):
        conn.principal(CID, "g", g)
        conn.principal(CID, "u", u)


def test_a_group_id_is_one_path_segment(fake):
    c, h = started(fake)
    with pytest.raises(SyncError):
        c.group_users(h, "..")
    seen = []

    def spy(url, **kw):
        seen.append(url)
        raise SyncError("stop")

    with pytest.raises(SyncError):
        c.group_users(spy, "a/b")  # encoded, not a path
    assert seen and "/group/a%2Fb/membersByGroupId" in seen[0]


# ---- identities ----------------------------------------------------------


def test_identities_are_managed_active_atlassian_accounts(fake):
    c, h = started(fake)
    got = c.identities(h)
    assert got == [
        (ALICE, "email", "alice@acme.example"),
        (BOB, "email", "bob@acme.example"),
        (E("70:20:20:multi"), "email", "multi@acme.example"),
    ]
    # inactive, an app, no email and a dotted id were all left out; two pages were read
    assert len([p for p in fake.paths("api.atlassian.com") if p.startswith("/admin/")]) == 2


def test_no_email_identities_without_the_org_key_or_org_id(fake):
    c, h = started(fake, blob=BLOB_NO_ORG)
    assert c.identities(h) == []
    c, h = started(fake, org_id=None)
    c.org = None
    assert c.identities(h) == []
    assert not fake.hdrs("/admin/")


def test_a_refused_org_key_fails_the_pass_and_keeps_the_token(fake):
    c, h = started(fake)
    c._org_key = "wrong-key"
    with pytest.raises(Denied):
        c.identities(h)
    assert conn_atlassian._TOKENS  # the admin refusal is the org key's, not the token's


def test_identities_before_auth_have_no_key(fake):
    assert Conf(cfg()).identities(http_for(fake)) == []


# ---- the accountId ext ----------------------------------------------------------


@pytest.mark.parametrize(
    "aid",
    [
        "5b10ac8d82e05b22cc7d4ef5",
        "712020:aaaa-bbbb",
        "a:b:c:d:e",
        "70:20:20:x",
        ":lead",
        "trail:",
        "::",
        "x" * 128,
    ],
)
def test_colon_to_dot_round_trip(aid):
    ext = account_ext(aid)
    assert ":" not in ext and conn.EXT_RE.fullmatch(ext)
    assert ext.count(".") == aid.count(":")
    assert account_id(ext) == aid
    conn.principal(CID, "u", ext)


@pytest.mark.parametrize(
    "aid",
    ["701.020:x", ".", "a.b", "712020:a.b:c", "", "x" * 129, "a b", "a/b", "é", None, 5, b"a"],
)
def test_accountids_that_cannot_round_trip_are_refused(aid):
    with pytest.raises(ValueError):
        account_ext(aid)


@settings(max_examples=300, deadline=None)
@given(
    st.text(
        alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:@+=_-",
        min_size=1,
        max_size=128,
    )
)
def test_round_trip_property(aid):
    assert account_id(account_ext(aid)) == aid


@settings(max_examples=200, deadline=None)
@given(st.tuples(st.text(max_size=20), st.text(max_size=20)).map(lambda t: t[0] + "." + t[1]))
def test_a_dotted_id_never_gets_an_ext(aid):
    with pytest.raises(ValueError):
        account_ext(aid)


# ---- no secret, token or key in any error or log -------------------------------------------------


def test_no_secret_in_errors_or_logs(fake, caplog):
    caplog.set_level(logging.DEBUG)
    secrets = (SECRET_V, ORG_KEY, "atl-token-", CLIENT + SECRET_V)
    errors: list[BaseException] = []

    def run(fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    c, h = started(fake)
    c.members(h), c.identities(h), c.cursor_all(h, "/wiki/api/v2/spaces")
    fake.revoke()
    run(lambda: c.get(h, "/wiki/api/v2/spaces"))  # 401
    fake.override[f"/ex/confluence/{CLOUD}/wiki/api/v2/spaces"] = lambda q: (
        200,
        {},
        b"%s" % (ORG_KEY.encode() + b" not json " + SECRET_V.encode()),
    )
    run(lambda: started(fake) and c.get(h, "/wiki/api/v2/spaces"))  # a body that holds the secrets
    fake.token_body = {"access_token": "bad token " + SECRET_V}
    conn_atlassian._TOKENS.clear()
    run(lambda: started(fake))
    run(
        lambda: Conf(cfg()).auth(
            b'{"client_id": "%s", "client_secret": "x y %s"}'
            % (CLIENT.encode(), SECRET_V.encode()),
            http_for(fake),
        )
    )
    run(lambda: conn_atlassian.parse_credential(BLOB + b"x"))
    c._org_key = ORG_KEY
    fake.status["/admin/v1/orgs/org-0001/users"] = 403
    run(lambda: c.identities(h))
    assert len(errors) == 6
    for e in errors:
        text = f"{e!s} {e!r} {getattr(e, 'reason', '')} {e.__cause__!r} {e.__context__!r}"
        assert not any(s in text for s in secrets), text
        assert e.__cause__ is None
    assert not any(s in caplog.text for s in secrets)
    # a reason word is the whole message
    assert all(str(e) == e.reason for e in errors if isinstance(e, SyncError))


def test_the_token_is_only_held_in_the_cache(fake):
    c, h = started(fake)
    held = [repr(v) for v in vars(c).values()]
    assert not any("atl-token" in x or SECRET_V in x for x in held)
    assert ORG_KEY not in repr(conn_atlassian._TOKENS) and SECRET_V not in repr(
        conn_atlassian._TOKENS
    )


def test_module_has_no_network_library():
    src = (Path(conn_atlassian.__file__)).read_text(encoding="utf-8")
    for bad in (
        "import urllib.request",
        "import http",
        "import requests",
        "import httpx",
        "import socket",
        "urlopen",
        "fetch_raw",
    ):
        assert bad not in src
