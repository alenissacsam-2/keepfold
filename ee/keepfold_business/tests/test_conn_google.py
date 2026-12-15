"""F3g: the Google helper (`conn_google`), on hand-written fixtures (`tests/fixtures/google/*.json`,
shapes taken from Google's docs, no recorded data). No network, no real credential store, no
sleep: `FakeGoogle` is `egress.fetch_raw` for oauth2.googleapis.com and admin.googleapis.com, and
the helper runs under the real `conn_sync._Http` (status typing, the X2 hook, `auth=False`) with
an injected clock."""

from __future__ import annotations

import base64
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from keepfold_business import conn, conn_google, conn_sync
from keepfold_business.conn_google import Google
from keepfold_business.conn_sync import Denied, RateLimited, SyncError

FIX = Path(__file__).parent / "fixtures" / "google"
CID = "gd"
ACCOUNT = {
    "client_email": "keepfold@proj-1.iam.gserviceaccount.com",
    "key_id": "0123456789abcdef",
    "admin": "Reader@acme.example",
}
T0 = "2026-12-10T12:00:00Z"
ADMIN = "reader@acme.example"
KIND_HEADER = {"Authorization": "Bearer KIND-DEFAULT-HEADER"}


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def new_key():
    return rsa.generate_private_key(65537, 2048)


def der(k) -> bytes:
    return k.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = new_key()
SECRET = der(KEY)
PUB = KEY.public_key()


class FakeGoogle:
    """`fetch_raw` for the token endpoint and the Directory: checks every assertion against the
    service account's public key, hands out numbered tokens and accepts only those on Directory
    calls. `status` forces a status for a path, `body` a body, `page` splits lists into pages."""

    def __init__(self, page: int = 0):
        self.users = [fx("users_page1"), fx("users_page2")]
        self.groups, self.domains, self.members = fx("groups"), fx("domains"), fx("members")
        self.status: dict[str, int] = {}
        self.body: dict[str, bytes] = {}
        self.page = page
        self.issued: dict[str, dict] = {}  # token -> its assertion's claims
        self.assertions: list[tuple[dict, dict, dict]] = []  # header, claims, form
        self.calls: list[tuple[str, str, dict, dict]] = []  # method, path, query, headers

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
        path = unquote(u.path)
        self.calls.append((method, path, q, hdr))
        assert hdr.get("authorization") != KIND_HEADER["Authorization"]  # auth=False held
        if path in self.body:
            return self.status.get(path, 200), {}, self.body[path]
        if path == "/token":
            return self._token(method, body)
        tok = hdr.get("authorization", "").removeprefix("Bearer ")
        if tok not in self.issued:
            return 401, {}, b"{}"
        if st := self.status.get(path):
            return st, {}, b"{}"
        d = path.removeprefix("/admin/directory/v1/")
        if d == "users":
            return self._page(self.users, "users", q)
        if d == "groups":
            return self._page([self.groups], "groups", q)
        if d.startswith("customer/") and d.endswith("/domains"):
            return 200, {}, json.dumps(self.domains).encode()
        if d.startswith("groups/") and d.endswith("/members"):
            gid = d.split("/")[1]
            if gid not in self.members:
                return 404, {}, b"{}"
            rows = self.members[gid]
            return self._page([{"members": rows}] if rows else [{}], "members", q)
        return 404, {}, b"{}"

    def _token(self, method, body):
        assert method == "POST"
        form = dict(parse_qsl(body.decode()))
        if (st := self.status.get("/token")) is not None:
            return st, {}, b'{"error": "invalid_grant", "error_description": "Bad Request"}'
        assert form["grant_type"] == conn_google.GRANT
        signed = form["assertion"]
        claims = jwt.decode(
            signed,
            PUB,
            algorithms=["RS256"],
            audience=conn_google.TOKEN_URL,
            options={"verify_exp": False, "verify_iat": False},
        )
        self.assertions.append((jwt.get_unverified_header(signed), claims, form))
        out = dict(fx("token"))
        out["access_token"] += f"{len(self.assertions):03d}"
        out.update(self.body_override)
        self.issued[out["access_token"]] = claims
        return 200, {}, json.dumps(out).encode()

    body_override: dict = {}

    def _page(self, pages, key, q):
        """`pages` is a list of whole pages (users), or one page to split by `self.page` rows."""
        if len(pages) == 1 and self.page and isinstance(pages[0].get(key), list):
            rows = pages[0][key]
            off = int(q.get("pageToken", 0))
            out = {key: rows[off : off + self.page]}
            if off + self.page < len(rows):
                out["nextPageToken"] = str(off + self.page)
            return 200, {}, json.dumps(out).encode()
        n = int(q.get("pageToken", "page1").removeprefix("page") or 1) if len(pages) > 1 else 1
        return 200, {}, json.dumps(pages[n - 1]).encode()


class World:
    """A real `_Http` over the fake, a fake clock and a `Google` as a kind would hold it."""

    def __init__(self, monkeypatch, fake: FakeGoogle | None = None, cfg=None, secret=SECRET):
        self.fake, self.clock = fake or FakeGoogle(), conn_kit.Clock(T0)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        run = conn_sync._Run(
            None,
            CID,
            None,
            conn.settings({}),
            clock=self.clock,
            mono=lambda: 0.0,
            turn_s=20.0,
            suppressed=set(),
        )
        self.http = conn_sync._Http(run, conn_google.HOSTS, self.fake, True, lambda url: True)
        self.http.auth, self.http.limited = dict(KIND_HEADER), conn_google.limited
        run.http = self.http
        self.cfg = conn_google.check_account(cfg or ACCOUNT) | {"cid": CID}
        self.g = self.make(secret)

    def make(self, secret=SECRET) -> Google:
        g = Google(self.cfg)
        g.auth(secret, self.http)
        return g


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_google._TOKENS.clear()
    conn_google._SNAPS.clear()
    conn_sync._WAKE.clear()
    monkeypatch.setattr(time, "sleep", lambda *a: (_ for _ in ()).throw(AssertionError("sleep")))


@pytest.fixture
def w(monkeypatch):
    return World(monkeypatch)


# ---- config and key ----------------------------------------------------------------------------


def test_account_config_is_cleaned_and_defaults():
    assert conn_google.check_account(ACCOUNT) == {
        "client_email": ACCOUNT["client_email"],
        "key_id": "0123456789abcdef",
        "admin": ADMIN,
        "customer": "my_customer",
    }
    assert conn_google.check_account({**ACCOUNT, "customer": "C03abc12"})["customer"] == "C03abc12"


@pytest.mark.parametrize(
    "over",
    [
        {"client_email": "x@gmail.com"},
        {"client_email": 5},
        {"client_email": "no-at"},
        {"admin": ""},
        {"admin": "a b@acme.example"},
        {"admin": None},
        {"key_id": "short"},
        {"key_id": "bad key id!!"},
        {"key_id": 5},
        {"customer": "other"},
        {"customer": "C"},
        {"customer": 7},
    ],
)
def test_account_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn_google.check_account({**ACCOUNT, **over})


@pytest.mark.parametrize("missing", sorted(set(ACCOUNT)))
def test_account_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn_google.check_account({k: v for k, v in ACCOUNT.items() if k != missing})


def test_the_key_loads_from_pem_and_der_and_der_is_small():
    pem = KEY.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    assert conn_google.credential_der(pem) == SECRET and len(SECRET) < 2560
    assert conn_sync.load_rsa_key(SECRET).public_key().public_numbers() == PUB.public_numbers()


@pytest.mark.parametrize(
    "secret",
    [b"", b"not a key", b"-----BEGIN " + b"PRIVATE KEY-----\nzz\n", b"\x30\x03\x02\x01\x00"],
)
def test_a_bad_key_is_one_reason_word(secret):
    with pytest.raises(Denied) as e:
        conn_sync.load_rsa_key(secret)
    assert e.value.reason == "bad_credential"
    assert not secret or secret not in str(e.value).encode()


def test_a_small_or_non_rsa_key_is_refused():
    small = der(rsa.generate_private_key(65537, 1024))
    ec_key = der(ec.generate_private_key(ec.SECP256R1()))
    for secret in (small, ec_key):
        with pytest.raises(Denied):
            Google(conn_google.check_account(ACCOUNT) | {"cid": CID}).auth(secret, None)


def test_a_call_before_auth_has_no_credential(monkeypatch):
    world = World(monkeypatch)
    g = Google(world.cfg)
    with pytest.raises(Denied) as e:
        g.token(world.http, ADMIN, conn_google.DRIVE_READ)
    assert e.value.reason == "no_credential" and not world.fake.calls


def test_auth_returns_no_header_so_the_kind_never_sends_the_key_as_a_bearer(w):
    assert w.g.auth(SECRET, w.http) == {}


# ---- the token grant ---------------------------------------------------------------------------


def test_the_grant_posts_a_signed_jwt_with_the_documented_claims(w):
    scopes = (conn_google.DRIVE_READ, conn_google.DIR_USERS)
    tok = w.g.token(w.http, "Owner@Acme.Example", scopes)
    method, path, _, hdr = w.fake.calls[0]
    assert method == "POST" and path == "/token"
    assert hdr["content-type"] == "application/x-www-form-urlencoded"
    header, claims, form = w.fake.assertions[0]
    assert header == {"alg": "RS256", "typ": "JWT", "kid": ACCOUNT["key_id"]}
    assert form.keys() == {"grant_type", "assertion"}
    assert claims["iss"] == ACCOUNT["client_email"] and claims["sub"] == "owner@acme.example"
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert set(claims["scope"].split(" ")) == set(scopes)
    now = int(w.clock().timestamp())
    assert claims["iat"] < now < claims["exp"] and claims["exp"] - claims["iat"] <= 3600
    assert tok == "ya29.FixtureAccessToken001"


def test_calls_carry_the_delegated_token_and_never_the_kinds_default_header(w):
    w.g.snapshot(w.http)  # the fake asserts the kind's header never arrives
    sent = {hdr["authorization"] for _, p, _, hdr in w.fake.calls if p != "/token"}
    assert sent == {"Bearer ya29.FixtureAccessToken001"}  # one token for every Directory call
    assert len(w.fake.assertions) == 1


def test_a_token_is_cached_per_subject_and_scopes_for_at_most_50_minutes(w):
    s = (conn_google.DRIVE_READ,)
    a = w.g.token(w.http, ADMIN, s)
    assert w.g.token(w.http, ADMIN, s) == a and w.make().token(w.http, ADMIN, s) == a  # per turn
    assert len(w.fake.assertions) == 1
    w.g.token(w.http, "other@acme.example", s)  # another subject
    w.g.token(w.http, ADMIN, (conn_google.GMAIL_READ,))  # other scopes
    w.g.token(w.http, ADMIN, (conn_google.DRIVE_READ, conn_google.GMAIL_READ))
    assert len(w.fake.assertions) == 4
    w.g.token(w.http, ADMIN, (conn_google.GMAIL_READ, conn_google.DRIVE_READ))  # order is no key
    assert len(w.fake.assertions) == 4
    w.clock.advance(minutes=49)
    w.g.token(w.http, ADMIN, s)
    assert len(w.fake.assertions) == 4
    w.clock.advance(minutes=2)  # 51 minutes: past the cap, though Google's own hour is not up
    assert w.g.token(w.http, ADMIN, s) != a
    assert len(w.fake.assertions) == 5


def test_a_token_stops_before_its_own_expiry(w):
    w.fake.body_override = {"expires_in": 600}
    s = (conn_google.DRIVE_READ,)
    w.g.token(w.http, ADMIN, s)
    w.clock.advance(minutes=4)
    w.g.token(w.http, ADMIN, s)
    assert len(w.fake.assertions) == 1
    w.clock.advance(minutes=2)  # 6 minutes: inside the 5 minute margin of a 10 minute token
    w.g.token(w.http, ADMIN, s)
    assert len(w.fake.assertions) == 2


def test_a_refusal_drops_the_token_and_a_rotated_key_buys_a_new_one(w):
    s = (conn_google.DRIVE_READ,)
    url = "https://admin.googleapis.com/admin/directory/v1/users"
    w.g.request(w.http, url, scopes=s)
    w.g.request(w.http, url, scopes=s)
    assert len(w.fake.assertions) == 1
    w.fake.status["/admin/directory/v1/users"] = 403
    with pytest.raises(Denied):
        w.g.request(w.http, url, scopes=s)
    assert not conn_google._TOKENS  # the next call buys a new one
    del w.fake.status["/admin/directory/v1/users"]
    w.g.request(w.http, url, scopes=s)
    assert len(w.fake.assertions) == 2
    other = der(new_key())  # a rotated key: the cached token is not reused (new fake key pair)
    g2 = Google(w.cfg)
    g2.auth(other, w.http)
    w.fake.status["/token"] = 400  # the fake's public key no longer matches: it refuses
    with pytest.raises(Denied):
        g2.token(w.http, ADMIN, s)
    assert len(w.fake.assertions) == 2  # and it did not serve the old key's token from the cache


def test_a_refusal_drops_only_that_subjects_token(w):
    a, b = (conn_google.DRIVE_READ,), (conn_google.GMAIL_READ,)
    w.g.token(w.http, ADMIN, a)
    w.g.token(w.http, ADMIN, b)
    w.fake.status["/x"] = 403
    with pytest.raises(Denied):
        w.g.request(w.http, "https://admin.googleapis.com/x", scopes=a)
    assert list(conn_google._TOKENS) == [(ACCOUNT["client_email"], ADMIN, b)]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"access_token": ""},
        {"access_token": 5},
        {"access_token": "géh"},
        {"access_token": "ok", "token_type": "MAC"},
        {"access_token": "ok", "expires_in": 0},
        {"access_token": "ok", "expires_in": "3600"},
        {"access_token": "ok", "expires_in": True},
        {"access_token": "ok"},
        [],
        "text",
    ],
)
def test_a_bad_token_answer_is_refused_and_not_cached(w, bad):
    w.fake.body["/token"] = json.dumps(bad).encode()
    with pytest.raises(Denied) as e:
        w.g.token(w.http, ADMIN, conn_google.DRIVE_READ)
    assert e.value.reason == "bad_token" and not conn_google._TOKENS


def test_an_unreadable_token_answer_is_bad_answer(w):
    w.fake.body["/token"] = b"<html>"
    with pytest.raises(SyncError) as e:
        w.g.token(w.http, ADMIN, conn_google.DRIVE_READ)
    assert e.value.reason == "bad_answer"


def test_the_token_endpoint_refusing_the_grant_is_denied_with_no_text(w):
    w.fake.status["/token"] = 400
    with pytest.raises(Denied) as e:
        w.g.token(w.http, ADMIN, conn_google.DRIVE_READ)
    assert e.value.reason == "rejected" and "invalid_grant" not in str(e.value)
    assert not conn_google._TOKENS
    w.fake.status["/token"] = 401
    with pytest.raises(Denied):
        w.g.token(w.http, ADMIN, conn_google.DRIVE_READ)


@pytest.mark.parametrize(
    "scope",
    [
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/admin.directory.user",
        "https://mail.google.com/",
        "",
        "x",
    ],
)
def test_only_allow_listed_scopes_are_ever_requested(w, scope):
    with pytest.raises(Denied) as e:
        w.g.token(w.http, ADMIN, (conn_google.DRIVE_READ, scope))
    assert e.value.reason == "bad_scope" and not w.fake.calls
    with pytest.raises(Denied):
        w.g.token(w.http, ADMIN, ())


def test_the_allow_list_holds_read_scopes_and_one_named_exception():
    names = {s.removeprefix(conn_google._AUTH) for s in conn_google.ALLOWED_SCOPES}
    assert {n for n in names if not n.endswith("readonly")} == {"gmail.settings.basic"}


@pytest.mark.parametrize("subject", ["", "not an email", None, 5, "a@b@c"])
def test_a_bad_subject_is_refused_before_any_request(w, subject):
    with pytest.raises(Denied) as e:
        w.g.token(w.http, subject, conn_google.DRIVE_READ)
    assert e.value.reason == "bad_subject" and not w.fake.calls


# ---- the Directory snapshot --------------------------------------------------------------------


def test_the_snapshot_holds_active_users_groups_and_verified_domains(w):
    s = w.g.snapshot(w.http)
    assert dict(s.users) == {
        "1001": "alice@acme.example",
        "1002": "bob@acme.example",
        "1005": "erin@pending.example",
        "1006": "frank@acme.example",
    }
    assert s.user_id("BOB@acme.example") == "1002" and s.user_id("carol@acme.example") is None
    assert s.user_id("dave@acme.example") is None and s.user_id(None) is None
    assert s.group_id("Eng@acme.example") == "g-eng" and s.group_id("nobody@acme.example") is None
    assert s.domains == {"acme.example"}  # unverified, odd and alias entries are not domains
    assert s.verified("ACME.example") and not s.verified("pending.example")
    assert not s.verified("acme.test") and not s.verified(None)


def test_the_snapshot_asks_for_the_directory_with_read_scopes_only(w):
    w.g.snapshot(w.http)
    granted = {c["scope"] for c in w.fake.issued.values()}
    allowed = " ".join(conn_google.ALLOWED_SCOPES)
    assert all(s in allowed for g in granted for s in g.split(" "))
    users = [q for _, p, q, _ in w.fake.calls if p.endswith("/users")]
    assert users[0]["customer"] == "my_customer" and users[0]["showDeleted"] == "false"
    assert users[1]["pageToken"] == "page2"
    assert "/admin/directory/v1/customer/my_customer/domains" in w.fake.paths()


def test_a_snapshot_is_reused_for_under_10_minutes_then_fetched_again(w):
    w.g.snapshot(w.http)
    n = len(w.fake.calls)
    w.clock.advance(minutes=9)
    assert w.make().snapshot(w.http) is w.g.snapshot(w.http) and len(w.fake.calls) == n
    w.clock.advance(minutes=2)
    w.g.snapshot(w.http)
    assert len(w.fake.calls) > n


def test_a_snapshot_failure_on_page_two_returns_and_caches_nothing(w):
    w.fake.users[1] = {"users": "oops"}
    with pytest.raises(SyncError):
        w.g.snapshot(w.http)
    assert not conn_google._SNAPS
    w.fake.users[1] = fx("users_page2")
    w.fake.status["/admin/directory/v1/customer/my_customer/domains"] = 502
    with pytest.raises(SyncError):
        w.g.snapshot(w.http)
    assert not conn_google._SNAPS


def test_a_snapshot_is_per_connector(w, monkeypatch):
    w.g.snapshot(w.http)
    other = Google(w.cfg | {"cid": "other"})
    other.auth(SECRET, w.http)
    n = len(w.fake.calls)
    other.snapshot(w.http)
    assert len(w.fake.calls) > n


def test_one_email_on_two_ids_maps_to_nobody_and_odd_flags_grant_nothing(w):
    w.fake.users = [
        {
            "users": [
                {"id": "1", "primaryEmail": "twin@acme.example"},
                {"id": "2", "primaryEmail": "TWIN@acme.example"},
                {"id": "3", "primaryEmail": "ok@acme.example"},
                {"id": "4", "primaryEmail": "odd@acme.example", "suspended": "false"},
                {"id": "5", "primaryEmail": "odd2@acme.example", "archived": None},
                {"id": "a:b", "primaryEmail": "colon@acme.example"},
                {"id": "6", "primaryEmail": 7},
                {"id": 8, "primaryEmail": "int@acme.example"},
                {"id": "9"},
            ]
        }
    ]
    assert dict(w.g.snapshot(w.http).users) == {"3": "ok@acme.example"}


def test_a_list_of_the_wrong_shape_is_bad_answer(w):
    w.fake.groups = {"groups": "nope"}
    with pytest.raises(SyncError) as e:
        w.g.snapshot(w.http)
    assert e.value.reason == "bad_answer"


def test_a_list_that_never_ends_is_too_many_pages(w):
    loop = {"groups": [], "nextPageToken": "t"}
    w.fake.body["/admin/directory/v1/groups"] = json.dumps(loop).encode()
    with pytest.raises(SyncError) as e:
        w.g.snapshot(w.http)
    assert e.value.reason == "too_many_pages"


def test_identities_are_verified_domain_emails_of_active_users_only(w):
    got = w.g.identities(w.http)
    assert got == [
        ("1001", "email", "alice@acme.example"),
        ("1002", "email", "bob@acme.example"),
        ("1006", "email", "frank@acme.example"),
    ]
    # suspended carol, archived dave, and erin (unverified domain) have none
    assert all(how == "email" and conn.EXT_RE.fullmatch(ext) for ext, how, _ in got)


# ---- nested groups -----------------------------------------------------------------------------

EXPECT = {
    ("g-eng", "1001"),
    ("g-eng", "1002"),
    ("g-plat", "1001"),
    ("g-plat", "1002"),
    ("g-all", "1001"),
    ("g-all", "1002"),
    ("g-loopa", "1006"),
    ("g-loopb", "1006"),
}


def test_nested_groups_flatten_to_users_and_cycles_end(w):
    got = w.g.members(w.http)
    assert set(got) == EXPECT and len(got) == len(EXPECT) and got == sorted(got)
    # suspended carol, outsider 9999, CUSTOMER and EXTERNAL members, the empty group: nobody
    assert not {u for _, u in got} & {"1003", "9999", "1004", "1005", "7777"}


def test_members_pages_are_followed_and_the_result_is_the_same(monkeypatch):
    world = World(monkeypatch, FakeGoogle(page=1))
    assert set(world.g.members(world.http)) == EXPECT
    pages = [q for _, p, q, _ in world.fake.calls if p.endswith("/g-eng/members")]
    assert len(pages) == 3 and pages[1]["pageToken"] == "1"
    assert all(q["includeDerivedMembership"] == "false" for q in pages)


def test_members_flatten_is_pure_and_stable_on_a_dense_cycle():
    ids = [f"g{i}" for i in range(30)]
    direct = {
        g: [("GROUP", ids[(i + 1) % 30]), ("GROUP", ids[(i + 7) % 30]), ("USER", f"u{i}")]
        for i, g in enumerate(ids)
    }
    got = conn_google.flatten(direct, {f"u{i}" for i in range(30)})
    assert len(got) == 30 * 30 and got == conn_google.flatten(
        dict(reversed(direct.items())), [f"u{i}" for i in range(30)]
    )
    assert conn_google.flatten({"g": [("GROUP", "g")]}, ["u"]) == []
    odd = {"g": [("GROUP", "unknown"), ("USER", None), ("X", "u")]}
    assert conn_google.flatten(odd, ["u"]) == []


def test_a_group_gone_between_list_and_call_has_no_members_but_others_stay(w):
    del w.fake.members["g-plat"]
    got = set(w.g.members(w.http))
    assert ("g-plat", "1002") not in got and ("g-eng", "1001") in got
    assert ("g-eng", "1002") not in got  # reached only through the vanished group


def test_a_failing_group_fails_the_whole_closure(w):
    w.fake.status["/admin/directory/v1/groups/g-all/members"] = 502
    with pytest.raises(SyncError):
        w.g.members(w.http)


def test_members_after_a_membership_change_follow_the_next_snapshot(w):
    assert ("g-eng", "1002") in set(w.g.members(w.http))
    w.fake.members["g-plat"] = [{"id": "1006", "type": "USER"}]
    w.clock.advance(minutes=11)
    got = set(w.g.members(w.http))
    assert ("g-eng", "1002") not in got and ("g-eng", "1006") in got


# ---- X2: rate limits against real refusals -----------------------------------------------------


@pytest.mark.parametrize("name", ["error_rate_limit", "error_rate_limit_details"])
@pytest.mark.parametrize("status", [403, 400])
def test_a_rate_limit_body_is_limited(name, status):
    assert conn_google.limited(status, (FIX / f"{name}.json").read_bytes()) is True


@pytest.mark.parametrize(
    "reason", ["rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded"]
)
def test_every_documented_rate_reason_is_limited(reason):
    body = json.dumps({"error": {"errors": [{"reason": "x"}, {"reason": reason}], "code": 403}})
    assert conn_google.limited(403, body.encode())


@pytest.mark.parametrize(
    "status, body",
    [
        (403, (FIX / "error_permission.json").read_bytes()),
        (403, b'{"error": {"errors": [{"reason": "forbidden"}], "code": 403}}'),
        (403, b'{"error": {"errors": [{"reason": "domainPolicy"}]}}'),
        (403, b'{"error": {"message": "rateLimitExceeded userRateLimitExceeded"}}'),
        (
            403,
            b'{"error": {"errors": [{"reason": "insufficientFilePermissions",'
            b'"message": "\\"reason\\": \\"rateLimitExceeded\\""}]}}',
        ),
        (403, b'{"error": "rateLimitExceeded"}'),
        (403, b'{"error": {"errors": "rateLimitExceeded"}}'),
        (403, b'{"error": {"errors": ["rateLimitExceeded"]}}'),
        (403, b"[]"),
        (403, b"null"),
        (403, b""),
        (403, b"not json rateLimitExceeded"),
        (403, b'{"error": {"errors": [{"reason": "rate'),
        (403, b"\xff\xfe"),
        (200, (FIX / "error_rate_limit.json").read_bytes()),
        (404, (FIX / "error_rate_limit.json").read_bytes()),
    ],
)
def test_a_real_403_or_an_odd_body_is_not_limited(status, body):
    assert conn_google.limited(status, body) is False


def test_under_the_real_http_a_rate_limit_403_pauses_and_a_real_403_is_denied(w):
    s = (conn_google.DRIVE_READ,)
    url = "https://admin.googleapis.com/admin/directory/v1/users"
    w.fake.body["/admin/directory/v1/users"] = (FIX / "error_rate_limit.json").read_bytes()
    w.fake.status["/admin/directory/v1/users"] = 403
    with pytest.raises(RateLimited) as e:
        w.g.request(w.http, url, scopes=s)
    assert e.value.until == w.clock() + conn_sync.PAUSE_DEFAULT
    assert conn_google._TOKENS  # a limit is not a refusal of the credential: the token stays
    w.fake.body["/admin/directory/v1/users"] = (FIX / "error_permission.json").read_bytes()
    w.http.limit_until = None
    with pytest.raises(Denied):
        w.g.request(w.http, url, scopes=s)
    assert not conn_google._TOKENS


def test_a_429_is_rate_limited_by_the_framework(w):
    w.fake.status["/admin/directory/v1/users"] = 429
    with pytest.raises(RateLimited):
        w.g.snapshot(w.http)


# ---- no key, assertion or token in an error or a log -------------------------------------------


def test_no_key_assertion_or_token_is_in_any_error_or_log(w, caplog):
    caplog.set_level(logging.DEBUG)
    secrets = {
        base64.b64encode(SECRET).decode()[:60],
        base64.urlsafe_b64encode(SECRET).decode()[:60],
        "ya29.",
        "BEGIN PRIVATE KEY",
    }
    errors: list[BaseException] = []

    def attempt(fn):
        try:
            fn()
        except (SyncError, ValueError) as e:  # pragma: no cover - every attempt below raises
            errors.append(e)

    w.g.snapshot(w.http)
    for status in (400, 401, 403, 429, 502):
        conn_google._TOKENS.clear()
        w.fake.status["/token"] = status
        attempt(lambda: w.g.token(w.http, ADMIN, conn_google.DRIVE_READ))
    w.fake.status.pop("/token")
    leak = {"access_token": "ya29.SECRETLEAK", "token_type": "MAC"}
    w.fake.body["/token"] = json.dumps(leak).encode()
    attempt(lambda: w.g.token(w.http, ADMIN, conn_google.DRIVE_READ))
    w.fake.body.pop("/token")
    attempt(lambda: Google(w.cfg).auth(b"-----BEGIN " + b"PRIVATE KEY-----\nSECRETLEAK\n", w.http))
    attempt(lambda: w.g.token(w.http, "SECRETLEAK", conn_google.DRIVE_READ))
    attempt(lambda: w.g.token(w.http, ADMIN, "SECRETLEAK"))
    w.fake.status["/admin/directory/v1/users"] = 403
    conn_google._SNAPS.clear()
    attempt(lambda: w.g.snapshot(w.http))
    assert len(errors) == 10
    for e in errors:
        text = f"{e!s} {e!r} {e.args}"
        assert "SECRETLEAK" not in text and not any(s in text for s in secrets)
        assert getattr(e, "reason", "").isidentifier()  # one reason word
    assert not caplog.records  # the module logs nothing
    assert "SECRETLEAK" not in caplog.text and not any(s in caplog.text for s in secrets)


def test_the_module_has_no_logging_and_no_network_library():
    src = (Path(conn_google.__file__)).read_text(encoding="utf-8")
    for banned in (
        "import logging",
        "urllib.request",
        "import requests",
        "import httpx",
        "import socket",
        "print(",
    ):
        assert banned not in src


def test_the_helper_never_stores_the_key_in_the_module_caches(w):
    w.g.snapshot(w.http)
    blob = repr(conn_google._TOKENS) + repr(conn_google._SNAPS)
    assert base64.b64encode(SECRET).decode()[:40] not in blob
    assert all(len(hit[0]) == 16 for hit in conn_google._TOKENS.values())


def test_snapshot_age_uses_the_injected_clock(w):
    w.g.snapshot(w.http)
    assert w.g.snapshot(w.http).at == w.clock()
    w.clock.advance(minutes=10)
    assert w.g.snapshot(w.http).at == w.clock()  # exactly 10 minutes is already too old
    assert timedelta(minutes=10) == conn_google.SNAP_LIFE
