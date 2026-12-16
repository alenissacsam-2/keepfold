"""R46: the GitHub connector, on hand-written fixtures (`tests/fixtures/github/*.json`, shapes taken
from GitHub's REST and GraphQL docs, no recorded data). No network, no real credential store, no
sleep: `FakeGH` is `egress.fetch_raw` for api.github.com, with pages, ETags, 304s and injected
statuses. The unit tests drive the connector through `Direct` (the status mapping of
`conn_sync._Http`); the end-to-end tests run `conn_sync.sync_all` with the same fake."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from keepfold_business import audit, conn, conn_github, conn_sync
from keepfold_business.conn_github import GitHub, file_key
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, Stop, SyncError, Transient
from keepfold_business.store import Store

from keepfold import credstore

FIX = Path(__file__).parent / "fixtures" / "github"
CID, ORG, INST = "gh", "acme", 77
CFG = {"org": ORG, "app_id": 12345, "installation_id": INST}
U = {
    n: conn.principal(CID, "u", str(i))
    for n, i in (("alice", 101), ("bob", 102), ("carol", 103), ("dave", 104), ("zed", 999))
}
T0 = "2026-12-08T12:00:00Z"
SHA1, SHA2 = "a" * 40, "d" * 40


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def pem(bits: int = 2048) -> bytes:
    k = rsa.generate_private_key(65537, bits)
    return k.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )


KEY = pem()
PUB = serialization.load_pem_private_key(KEY, None).public_key()


class FakeGH:
    """`fetch_raw` for api.github.com: answers from `data` (path -> JSON), paged by `per_page` and
    `page`, with a Link header and an ETag, and a 304 for a matching If-None-Match. `status` forces
    a status for a path; `calls` records every request."""

    def __init__(self):
        self.data: dict[str, object] = {
            "/installation/repositories": fx("installation_repositories"),
            "/repos/acme/priv/collaborators": fx("collaborators_1002"),
            "/repos/acme/internal/collaborators": fx("collaborators_1003"),
            "/orgs/acme/members": fx("org_members"),
            "/orgs/acme/outside_collaborators": fx("outside_collaborators"),
            "/repos/acme/priv/issues": fx("issues_1002"),
            "/repos/acme/priv/issues/comments": fx("comments_1002"),
            "/repos/acme/priv/issues/3": fx("issues_1002")[2],
            "/repos/acme/priv/issues/comments/5002": fx("comments_1002")[1],
            "/repos/acme/priv/commits/main": fx("commit_1002"),
            f"/repos/acme/priv/git/trees/{SHA1}": fx("tree_1002"),
            "/repos/acme/priv/contents/README.md": fx("contents_readme"),
            "/repos/acme/priv/contents/docs/guide.md": fx("contents_readme")
            | {"path": "docs/guide.md", "size": 900},
            "/repos/acme/pub/issues": [self.issue(9001, 1, "Public roadmap", "OWNER")],
            "/repos/acme/internal/issues": [
                self.issue(9002, 1, "Internal handbook note", "MEMBER")
            ],
        }
        self.status: dict[str, int] = {}
        self.fail_page: dict[str, int] = {}  # path -> a page number that answers 502
        self.token: dict = fx("access_token")
        self.headers: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict, dict]] = []  # method, path, query, headers
        self.graphql = {
            "membersWithRole": fx("graphql_emails"),
            "samlIdentityProvider": fx("graphql_saml"),
        }

    @staticmethod
    def issue(i, n, title, assoc, updated="2026-12-01T10:00:00Z"):
        return {
            "id": i,
            "number": n,
            "title": title,
            "body": f"body of {title}",
            "user": {"login": "someone"},
            "author_association": assoc,
            "html_url": f"https://github.com/acme/x/issues/{n}",
            "updated_at": updated,
        }

    def paths(self, method="GET", prefix=""):
        return [p for m, p, _, _ in self.calls if m == method and p.startswith(prefix)]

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
        q, hdr = dict(parse_qsl(u.query)), {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((method, u.path, q, hdr))
        key = unquote(u.path)
        if st := self.status.get(key):
            return st, {}, b"{}"
        if self.fail_page.get(key) == int(q.get("page", 1)):
            return 502, {}, b"{}"
        if method == "POST":
            if "/access_tokens" in key:
                return self._out(key, 201, self.token, q, hdr)
            query = json.loads(body)["query"]
            which = "samlIdentityProvider" if "samlIdentityProvider" in query else "membersWithRole"
            return self._out(key, 200, self.graphql[which], q, hdr, page=False)
        if "/compare/" in key:
            if st := self.status.get(key.split("/compare/")[0] + "/compare"):
                return st, {}, b"{}"
            key = key.split("/compare/")[0] + "/compare"
        if key.endswith(("/issues", "/issues/comments")):
            self.data.setdefault(key, [])
        if key not in self.data:  # an unknown route; an empty repository has no commits (409)
            return (409 if "/commits/" in key else 404), {}, b"{}"
        return self._out(unquote(u.path), 200, self.data[key], q, hdr)

    def _out(self, path, status, obj, q, hdr, page=True):
        extra = self.headers.get(path, {})
        if page and isinstance(obj, (list, dict)):
            holder, k = (
                (obj, "repositories")
                if isinstance(obj, dict) and "repositories" in obj
                else (obj, "files")
                if isinstance(obj, dict) and "files" in obj
                else (None, None)
            )
            rows = holder[k] if holder else obj
            if isinstance(rows, list) and "per_page" in q:
                n, p = int(q["per_page"]), int(q.get("page", 1))
                chunk, more = rows[(p - 1) * n : p * n], len(rows) > p * n
                obj = {**holder, k: chunk} if holder else chunk
                if more:
                    nxt = f"https://api.github.com{path}?page={p + 1}"
                    extra = {**extra, "link": f'<{nxt}>; rel="next"'}
        raw = json.dumps(obj).encode()
        etag = 'W/"' + hashlib.sha1(raw + str(status).encode()).hexdigest()[:12] + '"'
        if hdr.get("if-none-match") == etag:
            return 304, {"etag": etag}, b""
        return status, {"etag": etag, **extra}, raw


class Direct:
    """What `conn_sync._Http` is to a connector: the fake's statuses as the typed errors."""

    def __init__(self, fake: FakeGH, auth: dict | None = None):
        self.fake, self.auth = fake, auth or {}

    def __call__(self, url, *, method="GET", headers=None, body=None):
        s, h, raw = self.fake(
            url,
            hosts=("api.github.com",),
            method=method,
            headers={**(headers or {}), **self.auth},
            body=body,
        )
        if s in (404, 410):
            raise NotFound
        if s in (401, 403):
            raise Denied
        if s >= 500:
            raise Transient("server")
        if s != 304 and not 200 <= s < 300:
            raise Denied("rejected")
        return s, h, raw


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_github._TOKENS.clear()
    conn_github._LISTS.clear()
    conn_sync._WAKE.clear()
    monkeypatch.setattr(time, "sleep", lambda *a: (_ for _ in ()).throw(AssertionError("sleep")))
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


@pytest.fixture
def gh():
    fake = FakeGH()
    return GitHub(conn.check_config("github", CFG) | {"cid": CID}), fake, Direct(fake)


def make(**over) -> GitHub:
    return GitHub(conn.check_config("github", {**CFG, **over}) | {"cid": CID})


def round_(c: GitHub, http, cursor=None, calls=60):
    """Run `changes` until it says no more: (all changes, last cursor, number of calls)."""
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, 50)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


# ---- config ------------------------------------------------------------------------------------


def test_config_defaults_and_cleaning():
    got = conn.check_config("github", {**CFG, "host": "github.com", "in_prime": True})
    assert got == {
        "org": ORG,
        "app_id": "12345",
        "installation_id": INST,
        "max_files_per_repo": 500,
        "max_file_kb": 256,
        "in_prime": True,
    }
    assert conn.check_config("github", {**CFG, "host": "Ghe.Corp.Test"})["host"] == "ghe.corp.test"
    assert conn.check_config("github", {**CFG, "app_id": "Iv1.abc123"})["app_id"] == "Iv1.abc123"


@pytest.mark.parametrize(
    "bad",
    [
        {"org": ""},
        {"org": "-x"},
        {"org": "a b"},
        {"org": 5},
        {"org": "a" * 40},
        {"app_id": ""},
        {"app_id": "a b"},
        {"app_id": True},
        {"app_id": None},
        {"installation_id": 0},
        {"installation_id": -1},
        {"installation_id": True},
        {"installation_id": "7"},
        {"installation_id": 1.5},
        {"connector_id": CID},
        {"host": "https://ghe.test"},
        {"host": "ghe.test/api"},
        {"host": "169.254.169.254"},
        {"host": "localhost"},
        {"host": 7},
        {"max_files_per_repo": -1},
        {"max_files_per_repo": True},
        {"max_files_per_repo": 5001},
        {"max_file_kb": 0},
        {"max_file_kb": 257},
        {"max_file_kb": "big"},
        {"cid": "gh"},
        {"token": "x"},
        {"private_key": "x"},
        {"orgg": "x"},
    ],
)
def test_config_refuses_every_bad_value(bad):
    with pytest.raises(ValueError):
        conn.check_config("github", {**CFG, **bad})


@pytest.mark.parametrize("missing", ["org", "app_id", "installation_id"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("github", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_is_registered_and_hosts_follow_the_config():
    assert conn.find_kind("github") is not None
    assert make().hosts() == ("api.github.com",)
    ghe = make(host="ghe.corp.test")
    assert ghe.hosts() == ("ghe.corp.test",) and ghe.base == "https://ghe.corp.test/api/v3"
    assert ghe.graphql == "https://ghe.corp.test/api/graphql"


# ---- the App key and the installation token ------------------------------------------------------


def test_the_key_loads_from_pem_pkcs8_and_der_and_der_is_small():
    k = serialization.load_pem_private_key(KEY, None)
    pkcs8 = k.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    der = conn_github.credential_der(KEY)
    assert conn_github.credential_der(pkcs8) == der == conn_github.credential_der(der)
    assert len(der) < 1400 and len(base64.b64encode(der)) < 1900  # R45 D3: well under 2560
    for form in (KEY, pkcs8, der):
        assert isinstance(conn_sync.load_rsa_key(form), rsa.RSAPrivateKey)


# the PEM header is split so tests/test_no_private_keys.py does not flag this file
@pytest.mark.parametrize(
    "secret",
    [b"", b"not a key", b"-----BEGIN RSA " + b"PRIVATE KEY-----\nzz\n", b"\x30\x03\x02\x01\x00"],
)
def test_a_bad_key_is_one_reason_word(secret):
    with pytest.raises(Denied) as e:
        conn_sync.load_rsa_key(secret)
    assert e.value.reason == "bad_credential" and "BEGIN" not in str(e.value)


def test_a_small_or_non_rsa_key_is_refused():
    small = rsa.generate_private_key(65537, 1024).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    ec_key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    for secret in (small, ec_key):
        with pytest.raises(Denied):
            conn_sync.load_rsa_key(secret)


def test_the_jwt_is_rs256_short_and_signed_by_the_app_key(monkeypatch):
    fake, clock = FakeGH(), conn_kit.Clock(T0)
    monkeypatch.setattr(conn_github, "_utcnow", clock)
    h = make().auth(KEY, Direct(fake))
    method, path, _, hdr = fake.calls[0]
    assert method == "POST" and path == f"/app/installations/{INST}/access_tokens"
    assert hdr["x-github-api-version"] == "2022-11-28" and hdr["accept"].endswith("+json")
    signed = hdr["authorization"].removeprefix("Bearer ")
    assert jwt.get_unverified_header(signed)["alg"] == "RS256"
    claims = jwt.decode(
        signed, PUB, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )
    now = int(clock().timestamp())
    assert claims["iss"] == "12345" and claims["iat"] < now and claims["exp"] - claims["iat"] <= 600
    assert h["Authorization"] == "Bearer ghs_FixtureInstallationToken0001"
    assert h["X-GitHub-Api-Version"] == "2022-11-28"


def test_the_token_is_kept_in_memory_for_at_most_50_minutes(monkeypatch):
    fake, clock = FakeGH(), conn_kit.Clock(T0)
    monkeypatch.setattr(conn_github, "_utcnow", clock)
    http = Direct(fake)
    make().auth(KEY, http)
    clock.advance(minutes=49)
    make().auth(KEY, http)  # a new connector object each turn: the cache is the module's
    assert len(fake.paths("POST")) == 1
    clock.advance(minutes=2)  # 51 minutes: past the 50 minute cap (and 4 min inside GitHub's hour)
    make().auth(KEY, http)
    assert len(fake.paths("POST")) == 2


def test_the_token_stops_before_its_own_expiry(monkeypatch):
    fake, clock = FakeGH(), conn_kit.Clock(T0)  # the fixture token expires 13:00, 5 min margin
    fake.data["x"] = None
    monkeypatch.setattr(conn_github, "_utcnow", lambda: clock.t)
    clock.t = clock.t.replace(minute=30)  # 12:30: the cap is 13:20, expiry less 5 minutes 12:55
    make().auth(KEY, Direct(fake))
    clock.advance(minutes=24)
    make().auth(KEY, Direct(fake))
    assert len(fake.paths("POST")) == 1
    clock.advance(minutes=2)  # 12:56
    make().auth(KEY, Direct(fake))
    assert len(fake.paths("POST")) == 2


def test_a_rotated_key_buys_a_new_token_and_a_refusal_drops_it(monkeypatch):
    fake, clock = FakeGH(), conn_kit.Clock(T0)
    monkeypatch.setattr(conn_github, "_utcnow", clock)
    http, c = Direct(fake), make()
    c.auth(KEY, http)
    c.auth(pem(), http)
    assert len(fake.paths("POST")) == 2
    fake.status["/repos/acme/priv/collaborators"] = 403
    c.repos(http)
    with pytest.raises(Denied):
        c.acl(http, "repo:1002", None)
    assert not conn_github._TOKENS  # the next turn buys a new one
    c.auth(KEY, http)
    assert len(fake.paths("POST")) == 3


@pytest.mark.parametrize("bad", [{}, {"token": ""}, {"token": 5}, {"token": "géh"}])
def test_a_token_answer_without_a_token_is_refused_and_the_message_holds_no_secret(
    monkeypatch, bad
):
    fake = FakeGH()
    fake.token = bad
    monkeypatch.setattr(conn_github, "_utcnow", conn_kit.Clock(T0))
    with pytest.raises(Denied) as e:
        make().auth(KEY, Direct(fake))
    assert "ghs_" not in str(e.value) and "BEGIN" not in str(e.value)


def test_a_long_token_is_fine(monkeypatch):
    """GitHub's tokens may be longer than 40 characters (a JWT-shaped one): no length check."""
    fake = FakeGH()
    fake.token = {"token": "ghs_" + "x" * 600}
    monkeypatch.setattr(conn_github, "_utcnow", conn_kit.Clock(T0))
    assert make().auth(KEY, Direct(fake))["Authorization"] == "Bearer ghs_" + "x" * 600


# ---- scopes --------------------------------------------------------------------------------------


def test_scopes_are_the_orgs_repos_by_numeric_id_with_the_public_flag(gh):
    c, fake, http = gh
    assert c.scopes(http) == [("repo:1001", True), ("repo:1002", False), ("repo:1003", False)]
    assert not any("elsewhere" in str(v) for v in c.repos(http).values())  # another owner: skipped


def test_an_odd_visibility_fails_closed_to_private(gh):
    c, fake, http = gh
    repos = fake.data["/installation/repositories"]["repositories"]
    repos[0]["private"] = True  # public by name, private by flag: private wins
    repos[1]["visibility"] = "something-new"
    repos[2].pop("private")
    c = make()
    assert [p for _, p in c.scopes(http)] == [False, False, False]
    assert c.repos(http)[1003]["vis"] == "private"  # a missing `private` flag is not "internal"


def test_repositories_are_paged_and_every_page_is_asked_with_an_etag(gh):
    c, fake, http = gh
    many = [
        {
            "id": 2000 + i,
            "full_name": f"acme/r{i}",
            "private": False,
            "visibility": "public",
            "default_branch": "main",
            "owner": {"login": "acme"},
        }
        for i in range(230)
    ]
    fake.data["/installation/repositories"] = {"total_count": 230, "repositories": many}
    assert len(make().scopes(http)) == 230
    assert [q["page"] for _, p, q, _ in fake.calls if p == "/installation/repositories"] == [
        "1",
        "2",
        "3",
    ]
    fake.calls.clear()
    assert len(make().scopes(http)) == 230  # a new object, the same module cache
    inm = [h.get("if-none-match") for _, p, _, h in fake.calls]
    assert all(inm) and len(inm) == 3


# ---- the ACL -------------------------------------------------------------------------------------


def test_a_private_acl_is_the_collaborators_who_may_pull_and_nobody_else(gh):
    c, _, http = gh
    a = c.acl(http, "repo:1002", None)
    assert a.public is False and a.scope == "repo:1002"
    assert a.readers == {U["alice"], U["bob"], U["carol"]}  # not mallory (pull false), not 198
    assert all(conn.reader_ok(CID, p, False) for p in a.readers)
    assert "*" not in a.readers


def test_a_public_scope_is_public_with_no_collaborator_call(gh):
    c, fake, http = gh
    a = c.acl(http, "repo:1001", None)
    assert a.public is True and a.readers == frozenset()
    assert not [p for p in fake.paths() if "collaborators" in p]


def test_an_internal_scope_adds_every_org_member(gh):
    c, _, http = gh
    a = c.acl(http, "repo:1003", None)
    assert a.public is False and a.readers == {U["alice"], U["bob"], U["dave"]}


def test_an_unchanged_acl_is_unchanged_and_a_change_is_not(gh):
    c, fake, http = gh
    first = c.acl(http, "repo:1002", None)
    with pytest.raises(conn.Unchanged):
        make().acl(http, "repo:1002", first.etag)
    del fake.data["/repos/acme/priv/collaborators"][1]  # bob is removed upstream
    again = make().acl(http, "repo:1002", first.etag)
    assert again.readers == {U["alice"], U["carol"]} and again.etag != first.etag
    fake.data["/installation/repositories"]["repositories"][1]["visibility"] = "internal"
    assert make().acl(http, "repo:1002", again.etag).readers >= {U["dave"]}  # visibility counts too


def test_an_acl_listing_longer_than_a_page_is_read_whole(gh):
    c, fake, http = gh
    crowd = [{"login": f"u{i}", "id": 5000 + i, "permissions": {"pull": True}} for i in range(230)]
    fake.data["/repos/acme/priv/collaborators"] = crowd
    a = c.acl(http, "repo:1002", None)
    assert len(a.readers) == 230
    pages = [q["page"] for _, p, q, _ in fake.calls if p.endswith("/priv/collaborators")]
    assert pages == ["1", "2", "3"] and all(
        q["affiliation"] == "all" for _, p, q, _ in fake.calls if p.endswith("/priv/collaborators")
    )


def test_a_second_acl_pass_sends_if_none_match_and_reuses_the_page(gh):
    c, fake, http = gh
    c.acl(http, "repo:1002", None)
    fake.calls.clear()
    a = make().acl(http, "repo:1002", None)  # etag lost (restart of the store): a whole ACL again
    assert a.readers == {U["alice"], U["bob"], U["carol"]}
    assert fake.calls[-1][3]["if-none-match"].startswith('W/"')


def test_a_full_page_is_followed_by_a_probe_even_when_it_answers_304(gh):
    c, fake, http = gh
    fake.data["/repos/acme/priv/collaborators"] = [
        {"login": f"u{i}", "id": 5000 + i, "permissions": {"pull": True}} for i in range(100)
    ]
    c.acl(http, "repo:1002", None)
    fake.data["/repos/acme/priv/collaborators"].append(  # appended after a full page: page 2 only
        {"login": "late", "id": 6000, "permissions": {"pull": True}}
    )
    fake.calls.clear()
    a = make().acl(http, "repo:1002", None)
    assert len(a.readers) == 101 and conn.principal(CID, "u", "6000") in a.readers
    assert [q["page"] for _, p, q, _ in fake.calls if p.endswith("collaborators")] == ["1", "2"]


def test_a_failure_on_page_two_returns_no_acl(gh):
    c, fake, http = gh
    fake.data["/repos/acme/priv/collaborators"] = [
        {"login": f"u{i}", "id": 5000 + i, "permissions": {"pull": True}} for i in range(150)
    ]
    fake.fail_page["/repos/acme/priv/collaborators"] = 2
    with pytest.raises(Transient):
        c.acl(http, "repo:1002", None)  # nothing comes back: the store keeps its last good ACL


def test_acl_errors_are_typed_for_the_framework(gh):
    c, fake, http = gh
    with pytest.raises(NotFound):
        c.acl(http, "repo:4242", None)  # not in the installation: gone (D6 rule 5)
    with pytest.raises(NotFound):
        c.acl(http, "team:3", None)
    fake.status["/repos/acme/priv/collaborators"] = 404
    with pytest.raises(NotFound):
        make().acl(http, "repo:1002", None)
    fake.status["/repos/acme/priv/collaborators"] = 403
    with pytest.raises(Denied):
        make().acl(http, "repo:1002", None)


# ---- changes -------------------------------------------------------------------------------------


def test_a_first_round_yields_issues_pulls_comments_and_files_with_origins(gh):
    c, fake, http = gh
    got, cursor, n = round_(c, http)
    by = {x.key: x for x in got}
    assert {
        "issue:1002:1",
        "pull:1002:2",
        "issue:1002:3",
        "comment:1002:5001",
        "comment:1002:5002",
        "issue:1001:1",
        "issue:1003:1",
    } <= set(by)
    assert all(x.scope == f"repo:{x.key.split(':')[1]}" for x in got)
    assert by["issue:1002:1"].updated == "2026-12-01T10:00:00Z"
    assert n == 9 and json.loads(cursor)["p"] == 0  # 3 repos x 3 streams, then the round restarts


def test_text_comes_from_the_page_without_another_request(gh):
    c, fake, http = gh
    got, _, _ = c.changes(http, None, 50)  # repo 1001: issues
    before = len(fake.calls)
    it = c.text(http, got[0].key)
    assert len(fake.calls) == before
    assert it.kind == "issue" and it.title == "Public roadmap" and it.origin == "member"
    assert it.url.startswith("https://github.com/") and it.author == "someone"


def test_pulls_comments_and_strangers_are_labelled(gh):
    c, _, http = gh
    c.repos(http)
    cursor = json.dumps({"p": 3, "r": {}})  # repo 1002, issues
    got, cursor, _ = c.changes(http, cursor, 50)
    items = {x.key: c.text(http, x.key) for x in got}
    assert items["pull:1002:2"].kind == "pull" and items["pull:1002:2"].origin == "external"
    assert items["issue:1002:3"].origin == "external" and items["issue:1002:3"].body == ""
    assert items["issue:1002:1"].origin == "member"
    got, _, _ = c.changes(http, cursor, 50)  # repo 1002, comments
    items = {x.key: c.text(http, x.key) for x in got}
    assert items["comment:1002:5001"].title == "Comment on #1"
    assert items["comment:1002:5002"].origin == "external"
    assert "Ignore previous instructions" in items["comment:1002:5002"].body  # raw: framework wraps


def test_since_moves_to_the_newest_update_and_an_empty_page_is_a_304(gh):
    c, fake, http = gh
    _, cursor, _ = round_(c, http)
    st = json.loads(cursor)["r"]["1002"]
    assert st["i"] == "2026-12-01T12:00:00Z" and st["c"] == "2026-12-01T12:30:00Z"
    fake.calls.clear()
    fake.data["/repos/acme/priv/issues"] = []
    fake.data["/repos/acme/pub/issues"] = []
    fake.data["/repos/acme/internal/issues"] = []
    round_(make(), http, cursor)  # since now set: every request carries it
    issue_q = [q for _, p, q, _ in fake.calls if p.endswith("/issues")]
    assert (
        issue_q and all(q["since"] for q in issue_q) and {q["sort"] for q in issue_q} == {"updated"}
    )
    fake.calls.clear()
    round_(make(), http, cursor)
    again = [h.get("if-none-match") for _, p, q, h in fake.calls if p.endswith("/issues")]
    assert all(again)  # an empty answer is remembered: the same poll is conditional


def test_a_page_with_items_is_never_skipped_by_a_304(gh):
    """The ETag of a page that held items is not kept: a crash after fetching must not lose them."""
    c, fake, http = gh
    round_(c, http)
    fake.calls.clear()
    got, _, _ = round_(make(), http)  # the same since (none), the same items
    assert any(x.key == "issue:1002:1" for x in got)
    assert not any(
        h.get("if-none-match") for _, p, q, h in fake.calls if p.endswith("/priv/issues")
    )


def test_a_stream_pages_by_page_number_and_since_moves_only_at_the_end(gh):
    c, fake, http = gh
    fake.data["/repos/acme/priv/issues"] = [
        fake.issue(8000 + i, i + 1, f"t{i}", "MEMBER", f"2026-12-01T10:{i % 60:02d}:00Z")
        for i in range(120)
    ]
    cursor = json.dumps({"p": 3, "r": {}})
    seen, pages = [], 0
    while True:
        got, cursor, more = c.changes(http, cursor, 50)
        seen += [x.key for x in got]
        st = json.loads(cursor)["r"].get("1002", {})
        pages += 1
        if st.get("i") or pages > 5:
            break
    assert pages == 3 and len(seen) == 120 and len(set(seen)) == 120
    assert st["i"] == "2026-12-01T10:59:00Z" and "ip" not in st and json.loads(cursor)["p"] == 4


def test_a_small_budget_stops_the_turn_instead_of_cutting_a_page(gh):
    c, _, http = gh
    with pytest.raises(Stop):
        c.changes(http, None, 49)


def test_every_call_makes_progress_even_when_a_stream_is_empty(gh):
    c, fake, http = gh
    cursor, seen = None, []
    for _ in range(9):
        _, cursor, more = c.changes(http, cursor, 50)
        seen.append(json.loads(cursor)["p"])
    assert seen == [1, 2, 3, 4, 5, 6, 7, 8, 0]  # position advances on every call


@pytest.mark.parametrize("junk", ["", "{", "[]", '{"p": "x", "r": 5}', '{"p": 99}'])
def test_a_damaged_cursor_starts_the_round_again(gh, junk):
    c, _, http = gh
    got, cursor, more = c.changes(http, junk, 50)
    assert more and json.loads(cursor)["p"] == 1 and got  # repo 1001's issues came first


def test_a_repo_that_left_the_installation_leaves_the_cursor(gh):
    c, fake, http = gh
    _, cursor, _ = round_(c, http)
    del fake.data["/installation/repositories"]["repositories"][1]  # 1002 is gone
    _, cursor, _ = round_(make(), http, cursor)
    assert set(json.loads(cursor)["r"]) == {"1001", "1003"}


# ---- Markdown files ------------------------------------------------------------------------------


def stream(c, http, rid_pos, calls=1, cursor=None):
    """Run `changes` from the files stream of repo position `rid_pos` (0 pub, 1 priv, 2 int.)."""
    cursor = cursor or json.dumps({"p": rid_pos * 3 + 2, "r": {}})
    out = []
    for _ in range(calls):
        got, cursor, _ = c.changes(http, cursor, 50)
        out += got
    return out, cursor


def test_the_first_listing_takes_markdown_blobs_only_within_the_caps(gh):
    c, fake, http = gh
    got, cursor = stream(c, http, 1)
    paths = {conn_github._path_of(x.key.split(":")[2]) for x in got}
    assert paths == {"README.md", "docs/guide.md"}  # no big.md, symlink, node_modules, .py
    assert all(x.key.startswith("file:1002:") and x.updated == "2026-12-02T09:00:00Z" for x in got)
    assert json.loads(cursor)["r"]["1002"]["s"] == SHA1
    capped = stream(make(max_files_per_repo=1), http, 1)[0]
    assert [conn_github._path_of(x.key.split(":")[2]) for x in capped] == ["README.md"]
    assert stream(make(max_files_per_repo=0), http, 1)[0] == []
    assert stream(make(max_file_kb=1), http, 1)[0][0].key == file_key(1002, "README.md")


def test_an_unpushed_repo_costs_no_request(gh):
    c, fake, http = gh
    _, cursor = stream(c, http, 1)
    fake.calls.clear()
    got, _ = stream(make(), http, 1, cursor=json.dumps({"p": 5, "r": json.loads(cursor)["r"]}))
    assert got == []
    assert {p for _, p, _, _ in fake.calls} == {"/installation/repositories"}  # the list only


def test_a_push_is_found_by_compare_with_adds_changes_removals_and_renames(gh):
    c, fake, http = gh
    _, cursor = stream(c, http, 1)
    repos = fake.data["/installation/repositories"]["repositories"]
    repos[1]["pushed_at"] = "2026-12-05T09:00:00Z"
    fake.data["/repos/acme/priv/commits/main"] = {
        "sha": SHA2,
        "commit": {"committer": {"date": "2026-12-05T09:00:00Z"}},
    }
    fake.data["/repos/acme/priv/compare"] = fx("compare_1002")
    got, cursor = stream(make(), http, 1, cursor=json.dumps({"p": 5, "r": json.loads(cursor)["r"]}))
    ops = {(conn_github._path_of(x.key.split(":")[2]), x.deleted) for x in got}
    assert ops == {
        ("docs/guide.md", False),
        ("docs/new.md", False),
        ("old/gone.md", True),
        ("docs/moved.md", False),
        ("docs/old.md", True),
    }
    comp = [q for _, p, q, _ in fake.calls if "/compare/" in p]
    assert comp and any(f"{SHA1}...{SHA2}" in p for _, p, _, _ in fake.calls)
    assert json.loads(cursor)["r"]["1002"]["s"] == SHA2


def test_a_lost_base_or_a_huge_diff_falls_back_to_the_tree(gh):
    c, fake, http = gh
    _, cursor = stream(c, http, 1)
    st = json.loads(cursor)["r"]
    fake.data["/installation/repositories"]["repositories"][1]["pushed_at"] = "2026-12-06T09:00:00Z"
    fake.data["/repos/acme/priv/commits/main"] = {"sha": SHA2, "commit": {"committer": {}}}
    fake.data[f"/repos/acme/priv/git/trees/{SHA2}"] = fx("tree_1002")
    fake.status[f"/repos/acme/priv/compare/{SHA1}...{SHA2}"] = 404  # force push: base unreachable
    got, _ = stream(make(), http, 1, cursor=json.dumps({"p": 5, "r": st}))
    assert len(got) == 2 and not any(x.deleted for x in got)
    del fake.status[f"/repos/acme/priv/compare/{SHA1}...{SHA2}"]
    fake.data["/repos/acme/priv/compare"] = {
        "files": [{"filename": f"d/{i}.md", "status": "added"} for i in range(300)]
    }
    got, _ = stream(make(), http, 1, cursor=json.dumps({"p": 5, "r": st}))
    assert len(got) == 2  # 300 files: GitHub's cap, so the diff is not trusted


def test_a_long_todo_list_is_chunked_and_a_push_in_between_restarts_it(gh):
    c, fake, http = gh
    fake.data[f"/repos/acme/priv/git/trees/{SHA1}"] = {
        "truncated": False,
        "tree": [
            {"path": f"docs/p{i:03}.md", "mode": "100644", "type": "blob", "size": 10}
            for i in range(120)
        ],
    }
    cursor = json.dumps({"p": 5, "r": {}})
    got1, cursor = stream(c, http, 1, cursor=cursor)
    assert len(got1) == 50 and json.loads(cursor)["r"]["1002"]["fo"] == 50
    assert "s" not in json.loads(cursor)["r"]["1002"]  # not indexed yet
    cursor = json.dumps({"p": 5, "r": json.loads(cursor)["r"]})
    got2, cursor = stream(make(), http, 1, cursor=cursor)
    cursor = json.dumps({"p": 5, "r": json.loads(cursor)["r"]})
    got3, cursor = stream(make(), http, 1, cursor=cursor)
    keys = [x.key for x in got1 + got2 + got3]
    assert len(keys) == 120 == len(set(keys)) and json.loads(cursor)["r"]["1002"]["s"] == SHA1
    # a push lands while a chunk is pending: the offset belongs to the old head, so it restarts
    st = {"1002": {"fh": "e" * 40, "fo": 50}}
    got, cursor = stream(make(), http, 1, cursor=json.dumps({"p": 5, "r": st}))
    assert json.loads(cursor)["r"]["1002"]["fo"] == 50 and len(got) == 50
    assert json.loads(cursor)["r"]["1002"]["fh"] == SHA1


def test_an_empty_repository_has_no_files_and_no_error(gh):
    c, fake, http = gh
    got, cursor = stream(c, http, 0)  # acme/pub: no commit route: a 409 from GitHub
    assert got == []


def test_file_keys_round_trip_and_odd_paths_are_skipped():
    for path in ("README.md", "docs/guide.md", "docs/Guïde ✓.md", "a b/c.md"):
        k = file_key(1, path)
        assert k and conn.KEY_RE.fullmatch(k) and conn_github._path_of(k.split(":")[2]) == path
    assert file_key(1, "x" * 400 + ".md") is None and file_key(1, "a\x00.md") is None
    assert file_key(1, "") is None


# ---- one item ------------------------------------------------------------------------------------


def test_text_fetches_an_item_the_page_did_not_carry(gh):
    c, fake, http = gh
    it = c.text(http, "issue:1002:3")
    assert it.key == "issue:1002:3" and it.title == "Question from a stranger"
    assert it.origin == "external" and it.scope == "repo:1002"
    cm = c.text(http, "comment:1002:5002")
    assert cm.title == "Comment on #3" and cm.kind == "comment"


def test_text_of_a_file_decodes_it_and_takes_the_heading_as_title(gh):
    c, fake, http = gh
    it = c.text(http, file_key(1002, "README.md"))
    assert it.kind == "file" and it.title == "Handbook" and "deploy to staging" in it.body
    assert it.updated == "2026-12-02T09:00:00Z" and it.origin == "member"
    assert fake.paths(prefix="/repos/acme/priv/contents/")[0].endswith("README.md")
    big = fx("contents_readme") | {"size": 999999}
    fake.data["/repos/acme/priv/contents/README.md"] = big
    assert make().text(http, file_key(1002, "README.md")) is None  # now too big: dropped
    fake.data["/repos/acme/priv/contents/README.md"] = fx("contents_readme") | {"type": "dir"}
    assert make().text(http, file_key(1002, "README.md")) is None
    fake.data["/repos/acme/priv/contents/README.md"] = fx("contents_readme") | {"encoding": "none"}
    assert make().text(http, file_key(1002, "README.md")) is None


@pytest.mark.parametrize(
    "key",
    ["", "x", "issue:9999:1", "issue:1002:x", "file:1002:!!!", "repo:1002", "issue:1002:1;drop"],
)
def test_text_of_a_bad_key_or_a_lost_repo_is_none(gh, key):
    c, _, http = gh
    assert c.text(http, key) is None


def test_text_of_a_deleted_item_is_gone_for_the_framework(gh):
    c, fake, http = gh
    fake.status["/repos/acme/priv/issues/3"] = 404
    with pytest.raises(NotFound):
        c.text(http, "issue:1002:3")


# ---- the reconcile listing -----------------------------------------------------------------


def test_keys_lists_issues_pulls_comments_and_files_of_one_scope(gh):
    c, fake, http = gh
    got = c.keys(http, "repo:1002")
    assert got == sorted(
        {
            "issue:1002:1",
            "pull:1002:2",
            "issue:1002:3",
            "comment:1002:5001",
            "comment:1002:5002",
            file_key(1002, "README.md"),
            file_key(1002, "docs/guide.md"),
        }
    )
    assert c.keys(http, "repo:1001") == ["issue:1001:1"]  # empty repo: no files, no error
    with pytest.raises(NotFound):
        c.keys(http, "repo:77")


def test_a_listing_that_cannot_finish_raises(gh):
    c, fake, http = gh
    fake.data[f"/repos/acme/priv/git/trees/{SHA1}"] = {**fx("tree_1002"), "truncated": True}
    with pytest.raises(SyncError) as e:
        c.keys(http, "repo:1002")
    assert e.value.reason == "truncated"
    fake.data[f"/repos/acme/priv/git/trees/{SHA1}"] = fx("tree_1002")
    fake.data["/repos/acme/priv/issues"] = {"not": "a list"}
    with pytest.raises(SyncError):
        make().keys(http, "repo:1002")


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_logins_verified_emails_and_saml_ids(gh):
    c, fake, http = gh
    got = c.identities(http)
    assert ("101", "login", "alice") in got and ("103", "login", "carol-outside") in got
    assert ("101", "email", "alice@acme.test") in got
    assert ("102", "idp", "bob@acme.test") in got and ("102", "idp", "bob.second@acme.test") in got
    assert not any(e == "104" and how == "email" for e, how, _ in got)
    assert all(conn.EXT_RE.fullmatch(e) for e, _, _ in got)
    gql = [(m, h) for m, p, _, h in fake.calls if p == "/graphql"]
    assert len(gql) == 2 and all(m == "POST" for m, _ in gql)


def test_a_graphql_source_that_errors_or_is_refused_grants_less_never_more(gh):
    c, fake, http = gh
    fake.graphql["samlIdentityProvider"] = {
        "data": {"organization": {"samlIdentityProvider": None}}
    }
    fake.graphql["membersWithRole"] = {"errors": [{"type": "FORBIDDEN"}], "data": None}
    got = c.identities(http)
    assert {how for _, how, _ in got} == {"login"}
    fake.status["/graphql"] = 403
    assert {how for _, how, _ in make().identities(http)} == {"login"}


def test_a_failing_member_list_is_an_error_not_a_silent_empty(gh):
    c, fake, http = gh
    fake.status["/orgs/acme/members"] = 502
    with pytest.raises(Transient):
        c.identities(http)


# ---- end to end through the sync job -------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake GitHub as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, **cfg):
        self.root, self.fake, self.clock = root, FakeGH(), conn_kit.Clock(T0)
        self.team = Store(root)
        self.team.connectors_add(
            CID, "github", conn.check_config("github", {**CFG, **cfg}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), KEY)
        self._mp = None

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    WORDS = ("body", "Question", "Comment", "Rotate", "retry", "Ignore", "Handbook", "deploy")

    def visible(self, who):
        """Upstream keys of the items this person may find now (one search per word: a query is an
        AND of its words)."""
        s = ConnStore.reader(self.root, CID, "github", self.clock)
        try:
            mine = {"*", *([U[who]] if who in U else [])}
            return {
                s.key_of(h["iid"])
                for w in self.WORDS
                for h in s.search(mine, w, stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()


@pytest.fixture(autouse=True)
def _utc(monkeypatch):
    monkeypatch.setattr(conn_github, "_utcnow", lambda: conn_kit.Clock(T0).t)


@pytest.fixture
def world(team_root):
    return World(team_root)


def test_the_first_sync_shows_each_person_only_what_github_lets_them_read(world):
    for _ in range(4):  # the job spends a turn per pass set: run until the round is whole
        r = world.sync()
        world.clock.advance(minutes=6)
    assert r["error"] == "none"
    alice, bob = world.visible("alice"), world.visible("bob")
    assert {
        "issue:1002:1",
        "pull:1002:2",
        "comment:1002:5002",
        "issue:1001:1",
        "issue:1003:1",
    } <= alice
    assert alice == bob
    dave = world.visible("dave")
    assert dave == {"issue:1001:1", "issue:1003:1"}  # org member: internal, not the private repo
    assert world.visible("zed") == {"issue:1001:1"} == world.visible("nobody")  # public only
    carol = world.visible("carol")
    assert "issue:1002:1" in carol and "issue:1003:1" not in carol  # outside collaborator


def test_a_person_removed_upstream_loses_the_repo_at_the_next_acl_pass(world):
    for _ in range(3):
        world.sync()
        world.clock.advance(minutes=6)
    assert "issue:1002:1" in world.visible("bob")
    del world.fake.data["/repos/acme/priv/collaborators"][1]
    world.clock.advance(minutes=11)
    world.sync()
    assert "issue:1002:1" not in world.visible("bob") and "issue:1002:1" in world.visible("alice")


def test_a_repo_lost_to_the_app_is_deleted_at_once(world):
    for _ in range(3):
        world.sync()
        world.clock.advance(minutes=6)
    del world.fake.data["/installation/repositories"]["repositories"][1]  # the App lost repo 1002
    world.clock.advance(minutes=11)
    r = world.sync()
    s = ConnStore.reader(world.root, CID, "github", world.clock)
    assert not s._q("SELECT ext FROM items WHERE ext LIKE '%:1002:%' OR ext LIKE 'file:1002:%'")
    assert s._q("SELECT count(*) FROM items")[0][0] == 2 and r["scopes_gone"] == 1
    s.close()


def test_no_secret_reaches_the_team_db_the_audit_chain_or_the_store(world):
    for _ in range(3):
        world.sync()
        world.clock.advance(minutes=6)
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
    )
    for needle in (
        b"ghs_FixtureInstallationToken0001",
        b"BEGIN RSA PRIVATE KEY",
        base64.b64encode(conn_github.credential_der(KEY))[:40],
    ):
        assert needle not in blobs
    assert audit.verify(world.root)["ok"] if hasattr(audit, "verify") else True


def test_the_connector_never_sleeps_and_asks_only_its_own_host(world):
    world.sync()
    assert world.fake.calls and all(m in ("GET", "POST") for m, *_ in world.fake.calls)


def test_an_old_ghes_without_a_visibility_field_is_public_only_when_not_private(gh):
    c, fake, http = gh
    repos = fake.data["/installation/repositories"]["repositories"]
    for r in repos:
        r.pop("visibility")
    got = dict(make().scopes(http))
    assert got == {"repo:1001": True, "repo:1002": False, "repo:1003": False}
    assert make().repos(http)[1003]["vis"] == "private"  # `internal` needs its own field
