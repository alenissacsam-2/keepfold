"""R47 F3m: the Microsoft Graph helper (`conn_graph.py`), on hand-written fixtures
(`tests/fixtures/graph/*.json`, shapes from Microsoft's docs, no recorded data). No network, no
sleep: `FakeMS` is the `fetch` under a real `conn_sync._Http`, so the status typing and the rule
that the kind's auth header beats a per-call header are the framework's own. The fake token endpoint
verifies each client assertion against the certificate's public key."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from keepfold_business import conn, conn_graph, conn_sync
from keepfold_business import egress as net
from keepfold_business.conn_graph import Graph
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient

FIX = Path(__file__).parent / "fixtures" / "graph"
CID, TENANT = "ms", "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SP = "contoso.sharepoint.com"
T0 = "2026-12-08T12:00:00Z"
G_A, G_B = "20000000-0000-4000-8000-00000000000a", "20000000-0000-4000-8000-00000000000b"
GONE = "20000000-0000-4000-8000-0000000000ff"
U = {n: f"10000000-0000-4000-8000-00000000000{n}" for n in "123456789ab"}
DL = "https://contoso.sharepoint.com/dl/file.docx?tempauth=DownloadSecret123"


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def new_key() -> bytes:
    return rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = new_key()
PUB = serialization.load_der_private_key(KEY, None).public_key()
THUMB_HEX = hashlib.sha256(b"the certificate").hexdigest()
THUMB = base64.urlsafe_b64encode(bytes.fromhex(THUMB_HEX)).decode().rstrip("=")
RAW = {"tenant": TENANT, "client_id": CLIENT, "thumbprint": THUMB_HEX, "sharepoint_host": SP}
CFG = conn_graph.check(RAW, sharepoint=True) | {"cid": CID}


class FakeMS:
    """`egress.fetch_raw` for the token endpoint, Graph and SharePoint. `data` maps
    `path|skiptoken` to a JSON body; `status` forces a status per path; `calls` records
    (method, host, path, lower-cased headers)."""

    def __init__(self):
        self.data: dict[str, object] = {
            "/v1.0/users|": fx("users_1"),
            "/v1.0/users|PAGE2": fx("users_2"),
            "/v1.0/domains|": fx("domains"),
            f"/v1.0/groups/{G_A}/transitiveMembers|": fx("group_a_1"),
            f"/v1.0/groups/{G_A}/transitiveMembers|PAGE2": fx("group_a_2"),
            f"/v1.0/groups/{G_B}/transitiveMembers|": fx("group_b"),
            "/sites/x|": {"ok": True},
            "/v1.0/me|": {"ok": True},
        }
        self.status: dict[str, int] = {}
        self.token = fx("token")
        self.expires_in: dict[str, int] = {}  # per resource host
        self.calls: list[tuple[str, str, str, dict]] = []
        self.assertions: list[dict] = []  # {"signed", "header", "claims", "form", "url"}
        self.issued: list[str] = []
        self.dl = b"downloaded bytes"
        self.pub = PUB  # the certificate's public key: what a signature is checked against

    def paths(self, host=None):
        return [p for _, h, p, _ in self.calls if host in (None, h)]

    def token_calls(self):
        return [c for c in self.calls if c[0] == "POST"]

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
        assert u.scheme == "https" and u.hostname in hosts, "a host the kind did not list"
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((method, u.hostname, u.path, hdr))
        if st := self.status.get(u.path):
            return st, {}, b"{}"
        if method == "POST":
            return self._token(url, u, body)
        if u.path == "/dl/file.docx":
            assert "authorization" not in hdr
            return 200, {}, self.dl
        q = dict(parse_qsl(u.query))
        key = f"{u.path}|{q.get('$skiptoken', '')}"
        if key not in self.data:
            return 404, {}, b"{}"
        return 200, {"content-type": "application/json"}, json.dumps(self.data[key]).encode()

    def _token(self, url, u, body):
        form = dict(parse_qsl(body.decode()))
        signed = form["client_assertion"]
        header = jwt.get_unverified_header(signed)
        claims = jwt.decode(
            signed,
            self.pub,
            algorithms=["PS256"],
            audience=url.split("?")[0],
            options={"verify_exp": False, "verify_nbf": False, "verify_iat": False},
        )
        self.assertions.append(
            {"signed": signed, "header": header, "claims": claims, "form": form, "url": url}
        )
        host = urlsplit(form["scope"]).hostname
        body = dict(self.token)
        body["access_token"] = f"tok-{host}-{len(self.assertions)}"
        body["expires_in"] = self.expires_in.get(host, body["expires_in"])
        self.issued.append(body["access_token"])
        return 200, {"content-type": "application/json"}, json.dumps(body).encode()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_graph._TOKENS.clear()
    conn_graph._SNAPSHOTS.clear()
    monkeypatch.setattr(time, "sleep", lambda *a: (_ for _ in ()).throw(AssertionError("sleep")))
    monkeypatch.setattr(conn_graph, "_utcnow", clock := conn_kit.Clock(T0))
    return clock


@pytest.fixture
def clock(_clean):
    return _clean


def run_http(fake: FakeMS, g: Graph, clock, *, secret=KEY):
    """What the framework does at the top of a turn: a real `_Http`, then the kind's auth hook."""
    r = conn_sync._Run(
        None,
        CID,
        None,
        conn.settings({}),
        clock=clock,
        mono=lambda: 0.0,
        turn_s=20.0,
        suppressed=set(),
    )
    http = conn_sync._Http(r, g.hosts(), fake, True, lambda url: True)
    r.http = http
    http.auth = g.auth(secret, http)
    return http


@pytest.fixture
def env(clock):
    fake, g = FakeMS(), Graph(CFG)
    return fake, g, run_http(fake, g, clock)


# ---- config ----------


def test_config_normalises_and_defaults():
    got = conn_graph.check(
        {**RAW, "client_id": CLIENT.upper(), "authority": "Login.Test"}, sharepoint=True
    )
    assert got == {
        "tenant": TENANT,
        "client_id": CLIENT,
        "thumbprint": THUMB,
        "authority": "login.test",
        "graph_host": "graph.microsoft.com",
        "sharepoint_host": SP,
    }
    assert conn_graph.check({**RAW, "thumbprint": THUMB})["thumbprint"] == THUMB
    assert "sharepoint_host" not in conn_graph.check(
        {k: v for k, v in RAW.items() if k != "sharepoint_host"}
    )
    assert conn_graph.check({**RAW, "tenant": "contoso.onmicrosoft.com"})["tenant"]


@pytest.mark.parametrize(
    "bad",
    [
        {"tenant": ""},
        {"tenant": "common"},
        {"tenant": "Organizations"},
        {"tenant": "a/b"},
        {"tenant": "a b"},
        {"tenant": 5},
        {"tenant": None},
        {"client_id": "x"},
        {"client_id": ""},
        {"client_id": 7},
        {"client_id": CLIENT + "0"},
        {"thumbprint": hashlib.sha1(b"x").hexdigest()},  # the SHA-1 one: wrong header
        {"thumbprint": ""},
        {"thumbprint": "z" * 64},
        {"thumbprint": THUMB + "="},
        {"thumbprint": 5},
        {"authority": "https://login.test"},
        {"authority": "login.test/x"},
        {"authority": "169.254.169.254"},
        {"authority": "localhost"},
        {"graph_host": "graph.test:8443"},
        {"graph_host": "127.0.0.1"},
        {"sharepoint_host": "https://x.test"},
        {"sharepoint_host": None},
    ],
)
def test_config_refuses_every_bad_value(bad):
    with pytest.raises(ValueError):
        conn_graph.check({**RAW, **bad}, sharepoint=True)


@pytest.mark.parametrize("missing", ["tenant", "client_id", "thumbprint", "sharepoint_host"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn_graph.check({k: v for k, v in RAW.items() if k != missing}, sharepoint=True)


def test_hosts_follow_the_config():
    assert Graph(CFG).hosts() == ("graph.microsoft.com", "login.microsoftonline.com", SP)
    gov = Graph(
        CFG
        | {
            "authority": "login.microsoftonline.us",
            "graph_host": "graph.microsoft.us",
            "sharepoint_host": None,
        }
    )
    assert gov.hosts() == ("graph.microsoft.us", "login.microsoftonline.us")


# ---- the certificate assertion and the token ----------


def test_the_assertion_has_the_documented_header_claims_and_signature(env, clock):
    fake, g, _ = env
    a = fake.assertions[0]
    assert a["url"] == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert a["header"]["alg"] == conn_graph.ASSERTION_ALG == "PS256"
    assert a["header"]["x5t#S256"] == THUMB and a["header"]["typ"] == "JWT"
    c, now = a["claims"], int(clock().timestamp())
    assert c["aud"] == a["url"] and c["iss"] == c["sub"] == CLIENT
    assert c["nbf"] <= now <= c["exp"] and c["exp"] - c["nbf"] <= 600  # the vendor's 5 to 10 min
    assert c["iat"] == now and c["jti"]
    f = a["form"]
    assert f["grant_type"] == "client_credentials" and f["client_id"] == CLIENT
    assert f["scope"] == "https://graph.microsoft.com/.default"
    assert f["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert "client_secret" not in f
    m, host, _, hdr = fake.calls[0]
    assert (m, host) == ("POST", "login.microsoftonline.com")
    assert "authorization" not in hdr  # the token request carries no bearer


def test_the_assertion_is_pss_signed_and_an_rs256_decode_fails(env):
    """The vendor page names PS256 for the `x5t#S256` header: the algorithm must not slip back."""
    a = env[0].assertions[0]
    assert a["header"]["alg"] == "PS256" and "x5t" not in a["header"]
    with pytest.raises(jwt.InvalidAlgorithmError):
        jwt.decode(a["signed"], PUB, algorithms=["RS256"], options={"verify_aud": False})
    # the signature is RSA-PSS, not PKCS#1 v1.5: the PKCS#1 check of the same bytes fails
    sig = a["signed"].split(".")[2]
    raw = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
    body = a["signed"].rsplit(".", 1)[0].encode()
    with pytest.raises(InvalidSignature):
        PUB.verify(raw, body, padding.PKCS1v15(), hashes.SHA256())
    PUB.verify(
        raw,
        body,
        padding.PSS(padding.MGF1(hashes.SHA256()), hashes.SHA256.digest_size),
        hashes.SHA256(),
    )


def test_a_custom_authority_is_the_audience_and_the_host(clock):
    fake = FakeMS()
    g = Graph(CFG | {"authority": "login.microsoftonline.us", "graph_host": "graph.microsoft.us"})
    run_http(fake, g, clock)
    a = fake.assertions[0]
    assert a["url"] == f"https://login.microsoftonline.us/{TENANT}/oauth2/v2.0/token"
    assert a["claims"]["aud"] == a["url"]
    assert a["form"]["scope"] == "https://graph.microsoft.us/.default"


def test_each_assertion_has_its_own_jti(clock):
    fake = FakeMS()
    for _ in range(2):
        conn_graph._TOKENS.clear()
        run_http(fake, Graph(CFG), clock)
    assert len({a["claims"]["jti"] for a in fake.assertions}) == 2


def test_tokens_are_kept_until_five_minutes_before_expiry(env, clock):
    fake, g, _ = env  # expires_in 3599 s: usable until 3599 - 300 s
    clock.advance(minutes=54)
    run_http(fake, Graph(CFG), clock)  # a new object each turn: the cache is the module's
    assert len(fake.token_calls()) == 1
    clock.advance(minutes=2)  # 56 min: past 3599 s less the 5 minute margin
    run_http(fake, Graph(CFG), clock)
    assert len(fake.token_calls()) == 2


@pytest.mark.parametrize("life", [1, 299, 300])
def test_a_token_that_lives_less_than_the_margin_is_used_once_never_kept(clock, life):
    fake = FakeMS()
    fake.expires_in["graph.microsoft.com"] = life
    for _ in range(2):
        run_http(fake, Graph(CFG), clock)
    assert len(fake.token_calls()) == 2


def test_a_claimed_lifetime_over_a_day_is_cut_to_a_day(clock):
    fake = FakeMS()
    fake.expires_in["graph.microsoft.com"] = 10**9
    run_http(fake, Graph(CFG), clock)
    clock.advance(hours=24)
    run_http(fake, Graph(CFG), clock)
    assert len(fake.token_calls()) == 2


def test_the_token_is_per_resource_and_each_goes_to_its_own_host_only(env):
    fake, g, http = env
    g.get(http, f"{g.base}/me")
    g.sp_get(http, f"https://{SP}/sites/x")
    g.sp_get(http, f"https://{SP}/sites/x")  # the SharePoint token is cached too
    posts = fake.token_calls()
    assert [urlsplit(a["form"]["scope"]).hostname for a in fake.assertions] == [
        "graph.microsoft.com",
        SP,
    ]
    assert len(posts) == 2
    by_host = {}
    for m, host, _, hdr in fake.calls:
        if m == "GET":
            by_host.setdefault(host, set()).add(hdr["authorization"])
    assert by_host == {
        "graph.microsoft.com": {f"Bearer {fake.issued[0]}"},
        SP: {f"Bearer {fake.issued[1]}"},
    }


def test_a_graph_call_to_another_host_is_refused_before_it_is_sent(env):
    fake, g, http = env
    n = len(fake.calls)
    for url in (
        f"https://{SP}/sites/x",
        "https://evil.test/v1.0/me",
        "http://graph.microsoft.com/x",
        "https://graph.microsoft.com:8443/x",
        "https://u:p@graph.microsoft.com/x",
        "https://graph.microsoft.com.evil.test/x",
    ):
        with pytest.raises(SyncError) as e:
            g.get(http, url)
        assert e.value.reason == "bad_host" and "evil" not in str(e.value)
    with pytest.raises(SyncError):
        g.sp_get(http, "https://graph.microsoft.com/v1.0/me")
    assert len(fake.calls) == n


def test_sharepoint_needs_its_host_in_the_config(clock):
    fake, g = FakeMS(), Graph({k: v for k, v in CFG.items() if k != "sharepoint_host"})
    http = run_http(fake, g, clock)
    with pytest.raises(SyncError) as e:
        g.sp_get(http, f"https://{SP}/sites/x")
    assert e.value.reason == "no_sharepoint"


def test_a_refusal_drops_that_resources_token_only(env, clock):
    fake, g, http = env
    g.sp_get(http, f"https://{SP}/sites/x")
    fake.status["/v1.0/me"] = 403
    with pytest.raises(Denied):
        g.get(http, f"{g.base}/me")
    assert [k[3] for k in conn_graph._TOKENS] == [SP]  # the Graph token is gone
    fake.status.clear()
    run_http(fake, Graph(CFG), clock)  # the next turn buys a new Graph token
    assert [urlsplit(a["form"]["scope"]).hostname for a in fake.assertions] == [
        "graph.microsoft.com",
        SP,
        "graph.microsoft.com",
    ]
    fake.status["/sites/x"] = 401
    with pytest.raises(Denied):
        g.sp_get(http, f"https://{SP}/sites/x")
    assert [k[3] for k in conn_graph._TOKENS] == ["graph.microsoft.com"]


def test_a_rotated_key_buys_a_new_token(env, clock):
    fake, *_ = env
    rotated = new_key()
    fake.pub = serialization.load_der_private_key(rotated, None).public_key()
    run_http(fake, Graph(CFG), clock, secret=rotated)
    assert len(fake.token_calls()) == 2


def test_the_der_and_pem_forms_load_and_der_is_small():
    pem = serialization.load_der_private_key(KEY, None).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    assert conn_graph.credential_der(pem) == conn_graph.credential_der(KEY) == KEY
    assert len(KEY) < 1400


@pytest.mark.parametrize(
    "bad",
    [b"", b"not a key", b"-----BEGIN RSA " + b"PRIVATE KEY-----\nzz\n", b"\x30\x03\x02\x01\x00"],
)
def test_a_bad_key_is_one_reason_word(clock, bad):
    fake = FakeMS()
    with pytest.raises(Denied) as e:
        Graph(CFG).auth(bad, conn_sync._Http(None, (), fake, True, None))
    assert e.value.reason == "bad_credential" and "BEGIN" not in str(e.value)
    assert not fake.calls


def test_a_small_or_non_rsa_key_is_refused(clock):
    small = rsa.generate_private_key(65537, 1024).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    ec_key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    for secret in (small, ec_key):
        with pytest.raises(Denied):
            Graph(CFG).auth(secret, None)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"access_token": ""},
        {"access_token": 5},
        {"access_token": "gé"},
        {"access_token": "t", "token_type": "mac", "expires_in": 3599},
        {"access_token": "t", "token_type": "Bearer"},
        {"access_token": "t", "token_type": "Bearer", "expires_in": 0},
        {"access_token": "t", "token_type": "Bearer", "expires_in": True},
        {"access_token": "t", "token_type": "Bearer", "expires_in": "soon"},
    ],
)
def test_a_token_answer_without_a_usable_token_is_refused_with_a_reason_word(clock, bad):
    fake = FakeMS()
    fake._token = lambda url, u, body: (200, {}, json.dumps(bad).encode())
    with pytest.raises(Denied) as e:
        run_http(fake, Graph(CFG), clock)
    assert e.value.reason == "bad_token"


def test_a_string_lifetime_is_accepted(clock):
    fake = FakeMS()
    fake._token = lambda url, u, body: (
        200,
        {},
        json.dumps({"access_token": "t", "token_type": "bearer", "expires_in": "3599"}).encode(),
    )
    assert run_http(fake, Graph(CFG), clock).auth == {"Authorization": "Bearer t"}


@pytest.mark.parametrize("status, exc", [(400, Denied), (401, Denied), (503, Transient)])
def test_a_token_endpoint_failure_is_typed_and_names_nothing(clock, status, exc):
    fake = FakeMS()
    fake.status[f"/{TENANT}/oauth2/v2.0/token"] = status
    with pytest.raises(exc) as e:
        run_http(fake, Graph(CFG), clock)
    assert str(e.value) in ("denied", "rejected", "server")
    assert not conn_graph._TOKENS


def test_a_token_answer_that_is_not_json_is_bad_answer(clock):
    fake = FakeMS()
    fake._token = lambda url, u, body: (200, {}, b"<html>")
    with pytest.raises(SyncError) as e:
        run_http(fake, Graph(CFG), clock)
    assert e.value.reason == "bad_answer"


def test_sp_get_without_auth_first_has_no_credential(clock):
    with pytest.raises(Denied) as e:
        Graph(CFG).sp_get(None, f"https://{SP}/sites/x")
    assert e.value.reason == "no_credential"


# ---- paging ----------


def test_pages_follow_every_next_link_and_return_all(env):
    fake, g, http = env
    rows = g.pages(http, f"{g.base}/users?$top=999")
    assert len(rows) == 12
    assert fake.paths(g.graph_host) == ["/v1.0/users", "/v1.0/users"]


def test_page_returns_the_links_and_checks_the_delta_link_host(env):
    fake, g, http = env
    fake.data["/v1.0/users|"] = {"value": [], "@odata.deltaLink": "https://graph.microsoft.com/d"}
    assert g.page(http, f"{g.base}/users") == ([], None, "https://graph.microsoft.com/d")
    fake.data["/v1.0/users|"] = {"value": [], "@odata.deltaLink": "https://evil.test/d"}
    with pytest.raises(SyncError) as e:
        g.page(http, f"{g.base}/users")
    assert e.value.reason == "bad_next_link" and "evil" not in str(e.value)


@pytest.mark.parametrize(
    "link",
    [
        f"https://{SP}/v1.0/users?$skiptoken=PAGE2",
        "https://evil.test/v1.0/users?$skiptoken=PAGE2",
        "http://graph.microsoft.com/v1.0/users?$skiptoken=PAGE2",
        "https://graph.microsoft.com:444/v1.0/users?$skiptoken=PAGE2",
        "https://graph.microsoft.com.evil.test/v1.0/users?$skiptoken=PAGE2",
        "https://u@graph.microsoft.com/v1.0/users?$skiptoken=PAGE2",
        "//graph.microsoft.com/x",
        "/v1.0/users?$skiptoken=PAGE2",
        "",
    ],
)
def test_a_next_link_off_the_graph_host_is_refused_and_never_requested(env, link):
    fake, g, http = env
    fake.data["/v1.0/users|"] = {"value": [{"id": "x"}], "@odata.nextLink": link}
    with pytest.raises(SyncError) as e:
        g.pages(http, f"{g.base}/users")
    assert e.value.reason == "bad_next_link"
    assert fake.paths("graph.microsoft.com") == ["/v1.0/users"]  # the link was never requested
    assert {h for _, h, _, _ in fake.calls} == {"graph.microsoft.com", "login.microsoftonline.com"}


def test_a_non_string_next_link_is_a_bad_answer(env):
    fake, g, http = env
    fake.data["/v1.0/users|"] = {"value": [], "@odata.nextLink": 5}
    with pytest.raises(SyncError) as e:
        g.pages(http, f"{g.base}/users")
    assert e.value.reason == "bad_answer"


def test_a_repeated_link_is_a_loop(env):
    fake, g, http = env
    fake.data["/v1.0/users|"] = {"value": [], "@odata.nextLink": f"{g.base}/users"}
    with pytest.raises(SyncError) as e:
        g.pages(http, f"{g.base}/users")
    assert e.value.reason == "loop"


def test_a_list_too_long_is_an_error_never_a_cut(env, monkeypatch):
    fake, g, http = env
    monkeypatch.setattr(conn_graph, "MAX_PAGES", 1)
    with pytest.raises(SyncError) as e:
        g.pages(http, f"{g.base}/users")
    assert e.value.reason == "too_many_pages"


@pytest.mark.parametrize("body", [[], {"value": "x"}, {"value": [1]}, {}, {"value": None}])
def test_a_malformed_page_is_a_bad_answer(env, body):
    fake, g, http = env
    fake.data["/v1.0/users|"] = body
    with pytest.raises(SyncError) as e:
        g.pages(http, f"{g.base}/users")
    assert e.value.reason == "bad_answer"


def test_a_page_that_fails_midway_returns_nothing(env):
    fake, g, http = env
    del fake.data["/v1.0/users|PAGE2"]
    with pytest.raises(NotFound):
        g.pages(http, f"{g.base}/users")


# ---- the directory snapshot and identities ----------


def test_identities_are_enabled_members_with_a_verified_domain_only(env):
    _, g, http = env
    got = g.identities(http)
    assert got == [
        (U["1"], "email", "alice@contoso.com"),  # mail
        (U["2"], "email", "bob@contoso.com"),  # no mail: the UPN
        (U["8"], "email", "hank@contoso.com"),  # lower-cased
        (U["9"], "email", "shared@contoso.com"),
        (U["a"], "email", "shared@contoso.com"),
    ]
    owners = {o for o, _, _ in got}
    assert owners.isdisjoint({U["3"], U["4"], U["5"], U["6"], U["7"], U["b"]})
    # carol: unverified mail, her UPN is not tried; dave: a guest; erin: disabled; frank: unverified
    # UPN; gina: no user type; kim: accountEnabled is the string "true"; "not-a-guid" is dropped


def test_oid_of_maps_a_upn_or_mail_and_not_a_shared_or_unknown_name(env):
    _, g, http = env
    d = g.directory(http)
    assert d.oid_of("Alice@Contoso.com") == U["1"] and d.oid_of("ivy@contoso.com") == U["9"]
    assert d.oid_of("shared@contoso.com") is None and d.oid_of("nobody@contoso.com") is None
    assert d.oid_of(None) is None and d.oid_of(5) is None
    assert "not-a-guid" not in d.users and d.verified == {"contoso.com", "contoso.onmicrosoft.com"}


def test_the_snapshot_is_at_most_ten_minutes_old(env, clock):
    fake, g, http = env
    g.directory(http)
    n = len(fake.calls)
    clock.advance(minutes=9, seconds=59)
    Graph(CFG).directory(http)
    assert len(fake.calls) == n  # served from the snapshot, by another object of the same tenant
    clock.advance(seconds=2)
    Graph(CFG).directory(http)
    assert len(fake.calls) > n and fake.paths().count("/v1.0/domains") == 2


def test_a_failed_refresh_raises_and_never_serves_the_old_snapshot(env, clock):
    fake, g, http = env
    g.directory(http)
    clock.advance(minutes=11)
    fake.status["/v1.0/domains"] = 502
    with pytest.raises(Transient):
        g.directory(http)
    assert not conn_graph._SNAPSHOTS
    fake.status.clear()
    assert g.directory(http).users


def test_a_failed_first_fetch_caches_nothing(env):
    fake, g, http = env
    fake.status["/v1.0/domains"] = 502
    with pytest.raises(Transient):
        g.identities(http)
    assert not conn_graph._SNAPSHOTS


def test_snapshots_are_per_tenant(clock):
    fake = FakeMS()
    other = CFG | {"tenant": "22222222-2222-4333-8444-555555555555"}
    for cfg in (CFG, other):
        g = Graph(cfg)
        g.directory(run_http(fake, g, clock))
    assert fake.paths().count("/v1.0/domains") == 2


# ---- groups ----------


def test_group_members_flatten_nested_groups_and_keep_users_only(env):
    fake, g, http = env
    got = g.group_members(http, G_A)
    # users from both pages, the nested group object, the cycle back to A, a device and a bad id
    # are all in the one flat answer: only users with a good id count, each once
    assert got == frozenset({U["1"], U["2"], U["3"]})
    assert fake.paths().count(f"/v1.0/groups/{G_A}/transitiveMembers") == 2


def test_members_is_the_sorted_flat_closure_for_x1(env):
    _, g, http = env
    assert g.members(http, [G_B.upper(), G_A, G_A]) == sorted(
        [(G_A, U["1"]), (G_A, U["2"]), (G_A, U["3"]), (G_B, U["4"])]
    )
    assert g.members(http, []) == []


def test_a_group_that_is_gone_has_no_members(env):
    _, g, http = env
    assert g.members(http, [GONE, G_B]) == [(G_B, U["4"])]


def test_a_group_that_breaks_midway_fails_the_whole_closure(env):
    fake, g, http = env
    del fake.data[f"/v1.0/groups/{G_A}/transitiveMembers|PAGE2"]  # a 404 after page 1: not "gone"
    with pytest.raises(NotFound):
        g.members(http, [G_B, G_A])


@pytest.mark.parametrize("status, exc", [(403, Denied), (502, Transient)])
def test_a_group_error_other_than_gone_raises_and_returns_no_part(env, status, exc):
    fake, g, http = env
    fake.status[f"/v1.0/groups/{G_A}/transitiveMembers"] = status
    with pytest.raises(exc):
        g.members(http, [G_B, G_A])


@pytest.mark.parametrize("bad", ["", "x", "../users", f"{G_A}/x", None, 5])
def test_a_group_id_that_is_not_a_guid_is_refused_before_any_call(env, bad):
    fake, g, http = env
    n = len(fake.calls)
    with pytest.raises(SyncError) as e:
        g.members(http, [bad])
    assert e.value.reason == "bad_group" and len(fake.calls) == n


# ---- the pre-authenticated download (X3, T25) ----------


def test_a_download_sends_no_auth_header_and_returns_the_bytes(env):
    fake, g, http = env
    assert http.auth  # the framework would add the Graph token to any other call
    assert g.download(http, DL) == b"downloaded bytes"
    m, host, path, hdr = fake.calls[-1]
    assert (m, host, path) == ("GET", SP, "/dl/file.docx") and "authorization" not in hdr


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.test/dl/file.docx?tempauth=x",
        "http://contoso.sharepoint.com/dl/file.docx",
        "https://user@contoso.sharepoint.com/dl/file.docx",
        "ftp://contoso.sharepoint.com/x",
        "",
        None,
        "https://contoso.sharepoint.com.evil.test/x?tempauth=SecretQuery9",
    ],
)
def test_a_download_off_this_connectors_hosts_is_refused_unsent_and_unnamed(env, url):
    fake, g, http = env
    n = len(fake.calls)
    with pytest.raises(SyncError) as e:
        g.download(http, url)
    assert e.value.reason == "download_host" and "evil" not in str(e.value)
    assert "SecretQuery9" not in str(e.value) and len(fake.calls) == n


@pytest.mark.parametrize("status, exc", [(404, NotFound), (403, Denied), (503, Transient)])
def test_a_failed_download_error_holds_no_url(env, status, exc):
    fake, g, http = env
    fake.status["/dl/file.docx"] = status
    with pytest.raises(exc) as e:
        g.download(http, DL)
    assert "DownloadSecret123" not in str(e.value) and "sharepoint" not in str(e.value)
    assert "DownloadSecret123" not in repr(e.value.__dict__)


def test_a_download_refused_by_the_egress_host_list_is_a_reason_word(env, monkeypatch):
    fake, g, http = env

    def refuse(url, **kw):
        raise net.EgressError("HOST")

    http.fetch = refuse
    with pytest.raises(Transient) as e:
        g.download(http, DL)
    assert "DownloadSecret123" not in str(e.value) and e.value.reason == "host"


# ---- nothing secret is ever logged or put in an error ----------


def test_no_key_token_assertion_or_download_url_reaches_a_log_or_an_error(env, clock, caplog):
    fake, g, http = env
    caplog.set_level(logging.DEBUG)
    errors = []
    calls = [
        lambda: g.identities(http),
        lambda: g.members(http, [G_A, G_B]),
        lambda: g.sp_get(http, f"https://{SP}/sites/x"),
        lambda: g.download(http, DL),
        lambda: g.get(http, "https://evil.test/x"),
        lambda: g.download(http, "https://e.test/"),
        lambda: g.get(http, f"{g.base}/nothing"),
        lambda: g.sp_get(http, f"https://{SP}/nope"),
    ]
    for call in calls:
        try:
            call()
        except SyncError as e:
            errors.append(f"{e} {e!r} {vars(e)}")
    for status in (400, 401, 403, 502):
        fake.status[f"/{TENANT}/oauth2/v2.0/token"] = status
        conn_graph._TOKENS.clear()
        try:
            run_http(fake, Graph(CFG), clock)
        except SyncError as e:
            errors.append(f"{e} {e!r} {vars(e)}")
    secrets = [
        *fake.issued,
        *(a["signed"] for a in fake.assertions),
        "DownloadSecret123",
        base64.b64encode(KEY).decode(),
        base64.urlsafe_b64encode(KEY).decode()[:60],
        THUMB,
        "tempauth",
    ]
    blob = caplog.text + "\n".join(errors) + repr(g) + repr(vars(g).keys())
    for s in secrets:
        assert s not in blob, s[:12]
    assert fake.issued and errors


def test_the_graph_object_never_holds_the_key_bytes(env):
    _, g, _ = env
    assert KEY not in [v for v in vars(g).values() if isinstance(v, (bytes, bytearray))]
    assert KEY.hex() not in repr(g)
