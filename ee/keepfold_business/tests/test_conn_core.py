"""The connector framework core (R45 C1): admin routes and CLI, the config checks, the credential
that never leaves the credential store, `fetch_raw`, the three team.db tables and their upgrade, the
principal vocabulary and the reserved space ids."""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path

import conn_kit
import pytest
from conn_kit import Opener
from gate_kit import build_world, sign_in_both
from hypothesis import given, settings
from hypothesis import strategies as st
from keepfold_business import audit, conn, egress
from keepfold_business import store as storemod
from keepfold_business.store import Store
from webkit import call

from keepfold import credstore

A = "/api/team/admin/connectors"
SECRET = "ghp_cnrySECRETvalue0123456789abcdef"


@pytest.fixture(autouse=True)
def creds():
    c = conn_kit.use_fake_creds()
    conn_kit.register_fake_kind()
    yield c
    credstore.use(None)


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def everywhere(root: Path) -> bytes:
    """Every byte of team.db (and its WAL) and of the audit chain, as written so far."""
    audit.flush(root)
    files = [*(root / "server").glob("team.db*"), *(root / "server" / "audit").rglob("*")]
    return b"".join(p.read_bytes() for p in files if p.is_file())


# ---- admin routes -------------------------------------------------------------------------------

ROUTES = [
    ("GET", ""),
    ("POST", ""),
    ("POST", "/update"),
    ("POST", "/remove"),
    ("POST", "/credential"),
    ("POST", "/credential/remove"),
]


@pytest.mark.parametrize("method, path", ROUTES)
def test_a_route_refuses_the_anonymous_and_a_member(w, method, path):
    assert call(w, None, method, A + path).status_code == 401
    assert call(w, "b", method, A + path, {"id": "x"}).status_code == 403


@pytest.mark.parametrize("path", [p for m, p in ROUTES if m == "POST"])
def test_a_post_without_the_csrf_token_is_refused_like_the_other_admin_routes(w, path):
    s = w.web["admin"]
    for headers in (
        {"Origin": "https://team.test", "Content-Type": "application/json"},
        {
            "Origin": "https://team.test",
            "Content-Type": "application/json",
            "X-Keepfold-CSRF": "wrong",
        },
        {
            "Origin": "https://evil.test",
            "Content-Type": "application/json",
            "X-Keepfold-CSRF": s["csrf"],
        },
    ):
        r = w.client.post(
            A + path,
            headers=headers,
            cookies={"kf_session": s["cookie"]},
            content=json.dumps({"id": "x"}),
        )
        assert r.status_code == 403
    assert Store(w.root).connectors_list() == []


def test_add_list_disable_enable_and_remove_through_the_api(w):
    aud = [w.ids["a"]]
    r = call(
        w,
        "admin",
        "POST",
        A,
        {
            "id": "eng",
            "kind": "fake",
            "audience": aud,
            "config": {"host": "API.Fake.test", "in_prime": True},
        },
    )
    assert r.status_code == 200
    row = call(w, "admin", "GET", A).json()["connectors"]
    assert [(c["id"], c["kind"], c["enabled"], c["audience"], c["credential"]) for c in row] == [
        ("eng", "fake", True, aud, False)
    ]
    assert row[0]["config"] == {"host": "api.fake.test", "in_prime": True}
    for enabled in (False, True):
        assert (
            call(w, "admin", "POST", A + "/update", {"id": "eng", "enabled": enabled}).status_code
            == 200
        )
        assert call(w, "admin", "GET", A).json()["connectors"][0]["enabled"] is enabled
    gen = Store(w.root).gen()
    assert call(w, "admin", "POST", A + "/remove", {"id": "eng"}).status_code == 200
    assert call(w, "admin", "GET", A).json() == {"connectors": []}
    assert Store(w.root).gen() > gen
    assert call(w, "admin", "POST", A + "/remove", {"id": "eng"}).status_code == 404
    # an id is never reused
    r = call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": aud})
    assert r.status_code == 400
    acts = [
        json.loads(line)["action"]
        for p in sorted((w.root / "server/audit").glob("*.jsonl"))
        for line in p.read_text("utf-8").splitlines()
    ]
    assert [a for a in acts if a.startswith("connector.")] == [
        "connector.add",
        "connector.update",
        "connector.update",
        "connector.remove",
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"id": "Eng", "kind": "fake", "audience": ["*"]},  # not a lowercase id
        {"id": "e" * 32, "kind": "fake", "audience": ["*"]},  # too long
        {"id": "eng", "kind": "github", "audience": ["*"]},  # a kind that is not built: closed
        {"id": "eng", "kind": "fake"},  # no audience: there is no default
        {"id": "eng", "kind": "fake", "audience": []},
        {"id": "eng", "kind": "fake", "audience": "*"},
        {"id": "eng", "kind": "fake", "audience": ["u-" + "0" * 26]},  # a user that does not exist
        {"id": "eng", "kind": "fake", "audience": ["g-" + "0" * 26]},
        {"id": "eng", "kind": "fake", "audience": ["everyone"]},
        {"id": "eng", "kind": "fake", "audience": ["*"], "config": []},
    ],
)
def test_a_bad_connector_is_refused_and_nothing_is_stored(w, body):
    assert call(w, "admin", "POST", A, body).status_code == 400
    assert Store(w.root).connectors_list() == []


def test_an_update_checks_its_values_and_a_config_is_replaced_whole(w):
    call(
        w,
        "admin",
        "POST",
        A,
        {"id": "eng", "kind": "fake", "audience": ["*"], "config": {"stale_after_minutes": 90}},
    )
    for body in (
        {"id": "eng"},
        {"id": "eng", "enabled": "yes"},
        {"id": "eng", "enabled": 0},
        {"id": "eng", "audience": []},
        {"id": "eng", "config": {"stale_after_minutes": 0}},
    ):
        assert call(w, "admin", "POST", A + "/update", body).status_code == 400
    assert (
        call(
            w, "admin", "POST", A + "/update", {"id": "eng", "config": {"max_age_days": 30}}
        ).status_code
        == 200
    )
    assert Store(w.root).connectors_get("eng")["config"] == {"max_age_days": 30}
    assert (
        call(w, "admin", "POST", A + "/update", {"id": "nope", "enabled": False}).status_code == 404
    )


def test_the_audience_may_be_a_live_group(w):
    gid = Store(w.root).groups_add("eng", "test")
    r = call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": [gid, w.ids["b"]]})
    assert r.status_code == 200
    assert Store(w.root).connectors_get("eng")["audience"] == sorted([gid, w.ids["b"]])


# ---- the credential ------------------------------------------------------------------------------


def test_the_credential_round_trips_through_the_store_and_is_never_written_elsewhere(
    w, creds, caplog
):
    caplog.set_level(logging.DEBUG)
    call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": ["*"]})
    r = call(w, "admin", "POST", A + "/credential", {"id": "eng", "secret": SECRET})
    assert r.status_code == 200 and SECRET not in r.text
    assert creds.data == {"conn-eng": SECRET.encode()}  # under conn-<id>, and only there
    assert call(w, "admin", "GET", A).json()["connectors"][0]["credential"] is True
    assert SECRET not in call(w, "admin", "GET", A).text
    call(w, "admin", "POST", A + "/credential", {"id": "eng", "secret": SECRET + "2"})  # rotate
    assert call(w, "admin", "POST", A + "/credential/remove", {"id": "eng"}).status_code == 200
    assert creds.data == {}
    call(w, "admin", "POST", A + "/credential", {"id": "eng", "secret": SECRET})
    call(w, "admin", "POST", A + "/update", {"id": "eng", "enabled": False})
    assert call(w, "admin", "POST", A + "/remove", {"id": "eng"}).status_code == 200
    assert creds.data == {}  # removing the connector deletes its credential
    blob, text = everywhere(w.root), caplog.text
    assert SECRET.encode() not in blob and SECRET not in text and "secret" not in text.lower()
    recs = [
        json.loads(line)
        for p in sorted((w.root / "server/audit").glob("*.jsonl"))
        for line in p.read_text("utf-8").splitlines()
    ]
    cred = [r for r in recs if r["action"] == "connector.credential"]
    assert [r["meta"]["change"] for r in cred] == ["set", "rotate", "delete", "set"]
    assert all(set(r["meta"]) == {"connector", "change", "backend"} for r in cred)


@pytest.mark.parametrize("secret", ["", "   ", "x" * (conn.SECRET_MAX + 1), 5, None])
def test_a_bad_secret_is_refused_without_echo(w, creds, secret):
    call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": ["*"]})
    r = call(w, "admin", "POST", A + "/credential", {"id": "eng", "secret": secret})
    assert r.status_code == 400 and creds.data == {}
    assert (
        call(w, "admin", "POST", A + "/credential", {"id": "nope", "secret": SECRET}).status_code
        == 404
        and creds.data == {}
    )


def test_a_credential_store_that_fails_changes_nothing_and_leaks_nothing(w, creds, caplog):
    call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": ["*"]})
    call(w, "admin", "POST", A + "/credential", {"id": "eng", "secret": SECRET})

    def boom(*a):
        raise conn.VaultError("credstore_error", "the store said no")

    creds.delete = boom
    caplog.set_level(logging.DEBUG)
    r = call(w, "admin", "POST", A + "/remove", {"id": "eng"})
    assert r.status_code >= 400 and SECRET not in r.text
    assert Store(w.root).connectors_get("eng") is not None  # still there: retry later
    creds.get = boom  # a store that will not answer: no credential, never an error
    assert conn.has_credential("eng") is False
    assert SECRET not in caplog.text


# ---- the command line ---------------------------------------------------------------------------


def run(root, *args) -> int:
    return conn.cli_connector(["--root", str(root), *args])


def test_the_cli_adds_lists_disables_and_removes(team_root, creds, capsys, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    Store(team_root).gen()  # makes team.db
    assert (
        run(
            team_root,
            "add",
            "eng",
            "--kind",
            "fake",
            "--audience",
            "*",
            "--config",
            '{"host": "api.fake.test"}',
        )
        == 0
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(SECRET + "\n"))
    assert run(team_root, "credential", "eng") == 0
    assert creds.data == {"conn-eng": SECRET.encode()}  # no trailing newline
    assert run(team_root, "disable", "eng") == 0
    capsys.readouterr()
    assert run(team_root, "list") == 0
    out = capsys.readouterr().out
    assert "eng  fake  off  credential set  for *" in out and SECRET not in out
    assert run(team_root, "enable", "eng") == 0
    assert Store(team_root).connectors_get("eng")["enabled"] is True
    assert run(team_root, "credential", "eng", "--remove") == 0 and creds.data == {}
    assert run(team_root, "rm", "eng") == 0
    assert run(team_root, "rm", "eng") == 1
    assert run(team_root, "add", "x", "--kind", "fake", "--audience", "*", "--config", "{") == 1
    assert (
        run(
            team_root,
            "add",
            "x",
            "--kind",
            "fake",
            "--audience",
            "*",
            "--config",
            '{"stale_after_minutes": 0}',
        )
        == 1
    )
    assert run(team_root, "add", "x", "--kind", "nope", "--audience", "*") == 1
    assert Store(team_root).connectors_list() == []
    assert SECRET.encode() not in everywhere(team_root) and SECRET not in caplog.text


def test_the_credential_is_never_an_argument(team_root):
    Store(team_root).gen()
    run(team_root, "add", "eng", "--kind", "fake", "--audience", "*")
    with pytest.raises(SystemExit) as e:
        run(team_root, "credential", "eng", SECRET)  # a second positional: refused by argparse
    assert e.value.code == 2
    with pytest.raises(SystemExit):
        run(team_root, "credential", "eng", "--secret", SECRET)


def test_the_cli_is_mounted_as_keepfold_business_connector():
    from keepfold_business import cli
    from typer.testing import CliRunner

    assert cli._later("conn", "cli_connector") is conn.cli_connector
    assert "connector" in CliRunner().invoke(cli.app, ["--help"]).output


# ---- config checks (D6 rule 3, D11) --------------------------------------------------------------

GOOD = {
    "stale_after_minutes": 90,
    "changes_every_minutes": 5,
    "acl_every_minutes": 30,
    "identities_every_minutes": 60,
    "reconcile_every_minutes": 1440,
    "max_requests": 100,
    "max_items": 5000,
    "max_age_days": 30,
    "in_prime": True,
    "host": "api.fake.test",
}


def test_a_good_config_passes_and_defaults_match_the_plan():
    assert conn.check_config("fake", GOOD) == GOOD
    s = conn.settings({})
    assert (
        s.stale_after.total_seconds(),
        s.acl_every.total_seconds(),
        s.changes_every.total_seconds(),
        s.reconcile_every.total_seconds(),
    ) == (3600, 600, 300, 86400)
    assert (s.max_requests, s.max_items, s.max_age_days, s.in_prime) == (600, 200_000, None, False)
    assert conn.check_config("fake", {}) == {}


@pytest.mark.parametrize(
    "key, bad",
    [
        *[
            (k, v)
            for k in (
                "stale_after_minutes",
                "changes_every_minutes",
                "acl_every_minutes",
                "identities_every_minutes",
                "reconcile_every_minutes",
                "max_requests",
                "max_items",
                "max_age_days",
            )
            for v in (0, -1, 1.5, "60", None, True, [60], 10**9)
        ],
        ("stale_after_minutes", 14),
        ("stale_after_minutes", 1441),
        ("max_requests", 601),
        ("max_items", 200_001),
        ("in_prime", "false"),
        ("in_prime", 1),
        ("in_prime", None),
        ("host", ""),
        ("host", "https://api.fake.test"),
        ("host", "api.fake.test:8443"),
        ("host", "a/b"),
        ("host", "169.254.169.254"),
        ("host", "127.0.0.1"),
        ("host", "0.0.0.0"),
        ("host", "localhost"),
        ("host", "x.localhost"),
        ("host", "0x7f.1"),
        ("host", "2130706433"),
        ("host", "user@host"),
        ("host", "a..b"),
        ("host", 5),
        ("host", "[::1]"),
        ("verify_ssl", False),
        ("stale_after", 60),
        ("stale_after_minute", 60),
    ],
)
def test_every_bad_value_is_refused(key, bad):
    with pytest.raises(ValueError) as e:
        conn.check_config("fake", {key: bad})
    assert key not in str(e.value) or key in COMMON_KEYS  # an unknown key is not echoed


COMMON_KEYS = sorted({*conn.COMMON, *conn.FLAGS, "host"})


@pytest.mark.parametrize("key", [*COMMON_KEYS, "cnryTYPO"])
def test_a_refusal_never_quotes_the_value(key):
    canary = "cnryVALUE ZZ.example"
    with pytest.raises(ValueError) as e:
        conn.check_config("fake", {key: canary})
    assert canary not in str(e.value)
    with pytest.raises(ValueError) as e:
        conn.check_config("fake", {key: 5.5, "cnryTYPO": canary})
    assert canary not in str(e.value) and "cnryTYPO" not in str(e.value)


def test_the_acl_pass_must_come_before_the_data_goes_stale():
    for acl, stale in ((60, 60), (61, 60), (15, 15)):
        with pytest.raises(ValueError):
            conn.check_config("fake", {"acl_every_minutes": acl, "stale_after_minutes": stale})
    assert conn.check_config("fake", {"acl_every_minutes": 59})  # default stale is 60
    with pytest.raises(ValueError):  # the default ACL pass (10) against the lowest stale (15) is ok
        conn.check_config("fake", {"stale_after_minutes": 15, "acl_every_minutes": 15})
    conn.check_config("fake", {"stale_after_minutes": 15})


def test_a_kind_cannot_redefine_a_common_key_and_an_unknown_kind_is_refused():
    conn.register("sly", lambda rest: {"stale_after_minutes": 0}, lambda cfg: None)
    with pytest.raises(ValueError):
        conn.check_config("sly", {})
    for kind in ("nope", "", None, 5):
        with pytest.raises(ValueError):
            conn.check_config(kind, {})
    assert conn.find_kind("GitHub") is None
    with pytest.raises(ValueError):
        conn.register("Bad Kind", lambda r: r, lambda c: None)


def test_an_audience_of_a_deleted_user_or_group_is_refused(w):
    st = Store(w.root)
    gid = st.groups_add("old", "t")
    st.groups_delete(gid)
    st.users_delete(w.ids["b"])
    for aud in ([gid], [w.ids["b"]], ["*", gid]):
        with pytest.raises(ValueError):
            conn.check_audience(st, aud)
    assert conn.check_audience(st, ["*", "*", w.ids["a"]]) == sorted(["*", w.ids["a"]])


# ---- fetch_raw (D10) -----------------------------------------------------------------------------

HOSTS = ("api.fake.test",)
URL = "https://api.fake.test/repos"


@pytest.fixture
def op(monkeypatch):
    def make(*script):
        o = Opener(*script)
        monkeypatch.setattr(egress, "_OPENER", o)
        return o

    return make


def test_fetch_raw_returns_status_filtered_headers_and_the_body(op):
    o = op(
        (
            200,
            {
                "ETag": '"abc"',
                "Link": '<https://x>; rel="next"',
                "Retry-After": "7",
                "X-RateLimit-Remaining": "4",
                "X-RateLimit-Reset": "99",
                "Content-Type": "application/json",
                "Set-Cookie": "s=1",
                "Server": "x",
                "X-Secret": "no",
                "Authorization": "echo",
            },
            b"[1]",
        )
    )
    status, headers, body = egress.fetch_raw(
        URL, hosts=HOSTS, zero_egress=False, headers={"Authorization": "Bearer t"}
    )
    assert (status, body) == (200, b"[1]")
    assert headers == {
        "etag": '"abc"',
        "link": '<https://x>; rel="next"',
        "retry-after": "7",
        "x-ratelimit-remaining": "4",
        "x-ratelimit-reset": "99",
        "content-type": "application/json",
    }
    req = o.requests[0]
    assert req.policy.public_only and req.policy.hosts == HOSTS and req.get_method() == "GET"
    assert req.get_header("Authorization") == "Bearer t"


def test_a_304_is_a_status_and_so_is_an_error_answer_with_its_headers(op):
    op(
        (304, {"ETag": '"abc"'}, b""),
        (429, {"Retry-After": "30", "X-Evil": "1"}, b'{"m": 1}'),
        (502, {}, b"bad gateway"),
    )
    assert egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False) == (304, {"etag": '"abc"'}, b"")
    assert egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False) == (
        429,
        {"retry-after": "30"},
        b'{"m": 1}',
    )
    assert egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False)[0] == 502


@pytest.mark.parametrize(
    "url",
    [
        "http://api.fake.test/x",
        "ftp://api.fake.test/x",
        "file:///etc/passwd",
        "https://u:p@api.fake.test/x",
        "https:///x",
    ],
)
def test_fetch_raw_is_https_only(op, url):
    o = op((200, {}, b"{}"))
    with pytest.raises(egress.EgressError, match="https_only"):
        egress.fetch_raw(url, hosts=HOSTS, zero_egress=False)
    assert o.requests == []


@pytest.mark.parametrize(
    "url, hosts",
    [
        ("https://evil.test/x", HOSTS),
        ("https://api.fake.test.evil.test/x", HOSTS),
        ("https://evilapi.fake.test/x", HOSTS),
        ("https://api.fake.test/x", ()),
        ("https://a.api.fake.test/x", HOSTS),
    ],
)
def test_fetch_raw_refuses_a_host_outside_the_call_before_any_request(op, url, hosts):
    o = op((200, {}, b"{}"))
    with pytest.raises(egress.EgressError, match="host_not_allowed"):
        egress.fetch_raw(url, hosts=hosts, zero_egress=False)
    assert o.requests == []
    assert (
        egress.fetch_raw(
            "https://a.api.fake.test/x", hosts=("*.api.fake.test",), zero_egress=False
        )[0]
        == 200
    )


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308, 300])
def test_fetch_raw_refuses_a_redirect_and_never_follows_it(op, code):
    o = op((code, {"Location": "https://evil.test/steal"}, b""))
    with pytest.raises(egress.EgressError) as e:
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False, headers={"Authorization": "t"})
    assert str(e.value) == "redirect" and len(o.requests) == 1


def test_fetch_raw_methods_and_size(op):
    op((200, {}, b"x" * 20))
    with pytest.raises(egress.EgressError, match="method"):
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False, method="DELETE")
    with pytest.raises(egress.EgressError, match="method"):
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False, body=b"x")
    with pytest.raises(egress.EgressError, match="too_large"):
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False, max_bytes=10)
    assert (
        egress.fetch_raw(
            URL, hosts=HOSTS, zero_egress=False, method="POST", body=b"{}", max_bytes=20
        )[2]
        == b"x" * 20
    )


def test_fetch_raw_under_zero_egress_wants_a_private_host(op, monkeypatch):
    o = op((200, {}, b"{}"))
    seen = []
    monkeypatch.setattr(egress, "_private", lambda u: seen.append(u) or False)
    with pytest.raises(egress.EgressError, match="zero_egress"):
        egress.fetch_raw(URL, hosts=HOSTS)  # zero_egress defaults on
    assert seen == [URL] and o.requests == []
    assert egress.fetch_raw(URL, hosts=HOSTS, private=lambda u: True)[0] == 200
    assert o.requests[0].policy.public_only is False  # a private host may have private addresses


class Wire:
    """DNS and connect, recorded: the real opener and pin run, nothing is sent."""

    def __init__(self, monkeypatch, addrs):
        import socket

        self.addrs, self.connected = addrs, []
        monkeypatch.setattr("keepfold.egress.resolve", lambda host, port: list(self.addrs))
        monkeypatch.setattr(socket, "create_connection", self.connect)

    def connect(self, address, timeout=None, source_address=None):
        self.connected.append(address)
        raise OSError("stop here: nothing is sent in a test")


@pytest.mark.parametrize(
    "addrs, why",
    [
        (["10.0.0.5"], "not_public"),
        (["127.0.0.1"], "loopback"),
        (["169.254.169.254"], "link_local"),
        (["93.184.216.34", "192.168.1.9"], "not_public"),
        (["fd00:ec2::254"], "link_local"),
        ([], "unresolved"),
    ],
)
def test_fetch_raw_pins_public_addresses_only_and_never_connects_to_the_rest(
    monkeypatch, addrs, why
):
    wire = Wire(monkeypatch, addrs)
    with pytest.raises(egress.EgressError, match=why):
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False)
    assert wire.connected == []


def test_fetch_raw_link_local_is_refused_even_for_a_private_host(monkeypatch):
    wire = Wire(monkeypatch, ["169.254.169.254"])
    with pytest.raises(egress.EgressError, match="link_local"):
        egress.fetch_raw(URL, hosts=HOSTS, private=lambda u: True)
    assert wire.connected == []
    wire = Wire(monkeypatch, ["93.184.216.34"])
    with pytest.raises(egress.EgressError):  # the recorder stops it after the pin let it through
        egress.fetch_raw(URL, hosts=HOSTS, zero_egress=False)
    assert wire.connected == [("93.184.216.34", 443)]


def test_fetch_raw_errors_name_a_reason_never_the_url_or_a_header(monkeypatch):
    class Bad:
        def open(self, req, timeout=None):
            raise OSError(f"boom {req.full_url} {req.get_header('Authorization')}")

    monkeypatch.setattr(egress, "_OPENER", Bad())
    with pytest.raises(egress.EgressError) as e:
        egress.fetch_raw(
            URL + "?code=sekrit",
            hosts=HOSTS,
            zero_egress=False,
            headers={"Authorization": "Bearer sekrit"},
        )
    assert str(e.value) == "OSError" and e.value.__cause__ is None


def test_the_registry_has_a_row_for_connectors():
    assert any("connector" in e.dest for e in egress.REGISTRY)


# ---- team.db: the three tables, and an old team.db -----------------------------------------------


def old_db(root: Path) -> Path:
    """A team.db as BASE (before connectors) wrote it: today's schema minus the three tables."""
    schema = re.sub(
        r"CREATE TABLE IF NOT EXISTS (connectors|conn_ids|conn_suppress) \(.*?\);\n",
        "",
        storemod.SCHEMA,
        flags=re.DOTALL,
    )
    schema = schema.replace("CREATE INDEX IF NOT EXISTS conn_ids_user ON conn_ids(user_id);\n", "")
    path = storemod.db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as con:
        con.executescript(schema)
        con.execute(
            "INSERT INTO users (id, email, name, role, status, created_at, disabled_at) "
            "VALUES ('u-old', 'old@firm.test', 'Old', 'admin', 'active', "
            "'2026-01-01T00:00:00Z', NULL)"
        )
        con.execute(
            "INSERT INTO spaces (id, name, created_at) VALUES ('hr', 'HR', '2026-01-01T00:00:00Z')"
        )
        con.execute("INSERT INTO settings VALUES ('policy_gen', '7')")
    with sqlite3.connect(path) as con:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    assert not names & {"connectors", "conn_ids", "conn_suppress"}
    return path


def test_an_old_team_db_opens_and_upgrades_without_losing_anything(tmp_path):
    root = tmp_path / "old"
    old_db(root)
    st = Store(root)
    assert st.connectors_list() == [] and st.users_get("u-old")["role"] == "admin"
    assert st.spaces_get("hr")["name"] == "HR" and st.gen() == 7
    st.connectors_add("eng", "fake", {}, ["*"], "test")
    assert st.gen() == 8 and st.connectors_get("eng")["audience"] == ["*"]
    assert st.conn_ids_set("eng", "42", "u-old", "admin", "test")
    Store(root)._con().close()  # a second open does not trip over the tables it made
    assert st.conn_ids_list("eng")[0]["user_id"] == "u-old"


def test_the_tables_hold_what_the_methods_say_and_every_change_bumps_the_generation(team_root):
    st = Store(team_root)
    u = st.users_add("a@firm.test")
    v = st.users_add("b@firm.test")
    st.connectors_add("eng", "fake", {"in_prime": True}, ["*"], "t")
    with pytest.raises(ValueError):
        st.connectors_add("eng", "fake", {}, ["*"], "t")
    for step in (
        lambda: st.conn_ids_set("eng", "42", u, "email", "t"),
        lambda: st.conn_ids_set("eng", "42", u, "idp", "t"),
        lambda: st.conn_ids_remove("eng", "42"),
        lambda: st.conn_suppress_add("eng", "ab" * 32),
        lambda: st.connectors_set("eng", enabled=False),
        lambda: st.connectors_set("eng", audience=[u]),
        lambda: st.connectors_set("eng", config={}),
    ):
        before = st.gen()
        step()
        assert st.gen() > before
    assert st.conn_suppress_list("eng") == {"ab" * 32} and st.conn_suppress_list("x") == set()
    for bad in ({}, {"kind": "x"}, {"enabled": True, "kind": "x"}):
        with pytest.raises(ValueError):
            st.connectors_set("eng", **bad)
    assert st.connectors_set("nope", enabled=True) is False
    with pytest.raises(ValueError):
        st.conn_ids_set("eng", "1", v, "self", "t")  # no member self-link (D8)
    with pytest.raises(ValueError):
        st.conn_ids_set("nope", "1", v, "admin", "t")
    with pytest.raises(ValueError):
        st.conn_ids_set("eng", "1", "u-missing", "admin", "t")


def test_a_weaker_source_never_replaces_a_stronger_one(team_root):
    st = Store(team_root)
    u, v = st.users_add("a@firm.test"), st.users_add("b@firm.test")
    st.connectors_add("eng", "fake", {}, ["*"], "t")
    assert st.conn_ids_set("eng", "42", u, "email", "t")
    assert st.conn_ids_set("eng", "42", u, "idp", "t")  # stronger replaces
    assert st.conn_ids_set("eng", "42", v, "admin", "t")
    for how in ("idp", "email"):
        assert st.conn_ids_set("eng", "42", u, how, "t") is False
    assert [(r["user_id"], r["how"]) for r in st.conn_ids_list("eng")] == [(v, "admin")]
    # one user may hold several upstream ids, one upstream id maps to one user
    st.conn_ids_set("eng", "43", v, "email", "t")
    assert [r["ext"] for r in st.conn_ids_list(user_id=v)] == ["42", "43"]


def test_removing_a_connector_and_a_user_drop_their_mappings(team_root):
    st = Store(team_root)
    u = st.users_add("a@firm.test")
    for cid in ("eng", "ops"):
        st.connectors_add(cid, "fake", {}, ["*"], "t")
        st.conn_ids_set(cid, "1", u, "admin", "t")
    assert st.connectors_delete("eng") == 1 and st.connectors_delete("eng") is None
    assert st.conn_ids_list() == [r for r in st.conn_ids_list() if r["cid"] == "ops"] != []
    assert st.conn_ids_drop_user(u) == 1 and st.conn_ids_list() == []
    assert st.connectors_get("eng") is None and [c["id"] for c in st.connectors_list()] == ["ops"]


def test_removing_a_connector_deletes_its_store_folder(w):
    call(w, "admin", "POST", A, {"id": "eng", "kind": "fake", "audience": ["*"]})
    (w.root / "connectors" / "eng").mkdir(parents=True)
    (w.root / "connectors" / "eng" / "store.db").write_bytes(b"cache")
    (w.root / "connectors" / "ops").mkdir()
    call(w, "admin", "POST", A + "/remove", {"id": "eng"})
    assert not (w.root / "connectors" / "eng").exists() and (w.root / "connectors" / "ops").exists()


@pytest.mark.parametrize(
    "sid, ok",
    [
        ("conn", False),
        ("conn-eng", False),
        ("conn-", False),
        ("connx", True),
        ("connector", True),
        ("my-conn", True),
        ("users", False),
        ("hr", True),
    ],
)
def test_conn_and_conn_dash_are_reserved_space_ids(team_root, sid, ok):
    st = Store(team_root)
    if ok:
        st.spaces_add(sid, "x")
    else:
        with pytest.raises(ValueError):
            st.spaces_add(sid, "x")


# ---- principal vocabulary, refs, untrusted strings -----------------------------------------------


def test_the_principal_vocabulary():
    p = conn.principal("eng", "u", "12345")
    assert p == "c:eng:u:12345" and conn.reader_ok("eng", p, False)
    assert conn.principal("eng", "d", "firm.example") and conn.principal("eng", "g", "t_9")
    assert conn.reader_ok("eng", "*", True) and not conn.reader_ok("eng", "*", False)
    for bad in (
        "c:ops:u:12345",
        "c:eng:x:1",
        "c:eng:u:",
        "c:eng:u:a:b",
        "u-" + "0" * 26,
        "g-" + "0" * 26,
        "oidc:https://i|s",
        "",
        "c:eng:u:a b",
        5,
        None,
    ):
        assert not conn.reader_ok("eng", bad, True), bad
    for args in (("eng", "x", "1"), ("eng", "u", ""), ("eng", "u", "a:b"), ("E", "u", "1")):
        with pytest.raises(ValueError):
            conn.principal(*args)


def test_refs():
    iid = conn.new_iid()
    assert conn.IID_RE.fullmatch(iid) and conn.new_iid() != iid
    assert conn.parse_ref(conn.make_ref("eng", iid)) == ("eng", iid)
    for bad in (
        "@conn/eng/x",
        "@conn/eng",
        "@conn/eng/" + iid + "/x",
        "@hr/" + iid,
        "conn/eng/" + iid,
        "@conn/ENG/" + iid,
        "@conn//" + iid,
        "@conn/eng/" + iid + "\n",
        None,
        5,
    ):
        assert conn.parse_ref(bad) is None


@settings(deadline=None)  # a config check, not a timing test: load must not fail it
@given(
    st.dictionaries(
        st.sampled_from([*COMMON_KEYS, "typo"]),
        st.one_of(
            st.integers(-5, 2000),
            st.booleans(),
            st.none(),
            st.sampled_from(["", "x", "api.fake.test"]),
        ),
    )
)
def test_a_checked_config_is_always_safe_or_a_value_error(cfg):
    try:
        out = conn.check_config("fake", cfg)
    except ValueError:
        return
    s = conn.settings(out)
    assert s.acl_every < s.stale_after and conn.check_config("fake", out) == out
    assert all(not isinstance(v, bool) for k, v in out.items() if k in conn.COMMON)


@settings(deadline=None)
@given(st.text(max_size=300), st.integers(0, 50))
def test_clean_makes_an_upstream_string_safe(s, cap):
    out = conn.clean(s, cap)
    assert len(out) <= cap and out == conn.clean(out, cap)
    assert not any(ord(c) < 32 and c not in "\n\t" for c in out) and "\x00" not in out
    assert not any(c in out for c in "‪‮⁦⁩")


def test_clean_keeps_scripts_that_need_joiners_and_rejects_non_strings():
    ml = "ക്‍ക"  # Malayalam with a zero-width joiner
    assert conn.clean(ml, 50) == ml and conn.clean("a\x00b\x07c‮d", 50) == "abcd"
    assert conn.clean("é", 5) == "é"  # NFC
    assert conn.clean(None, 5) == conn.clean(7, 5) == conn.clean(b"x", 5) == ""


@given(
    st.sets(st.text(alphabet="abcdefghij0123456789-", min_size=1, max_size=8), max_size=4),
    st.sets(st.sampled_from(["*", "u-1", "g-1", "oidc:x|y"]), max_size=3),
)
def test_the_audience_only_narrows(audience, mine):
    aud = sorted(audience)
    assert conn.in_audience(aud, frozenset(mine)) == bool(set(aud) & set(mine))
    assert conn.in_audience([], frozenset(mine)) is False  # an empty audience is nobody


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-.@+=_", min_size=1, max_size=40))
def test_a_connector_never_accepts_another_connectors_principal(ext):
    p = f"c:other:u:{ext}"
    assert not conn.reader_ok("eng", p, True) and not conn.reader_ok("eng", p, False)
    assert conn.reader_ok("other", p, False) == bool(conn.PRINCIPAL_RE.fullmatch(p))


def test_audit_knows_the_connector_actions_and_records_no_text(team_root):
    for a in ("add", "update", "remove", "credential", "sync", "map", "forget"):
        assert f"connector.{a}" in audit.ACTIONS
    audit.record(
        team_root,
        "connector.sync",
        actor="system",
        via="job",
        meta={"added": 1, "stale": 0, "error": "none"},
    )
    with pytest.raises(audit.AuditError):
        audit.record(team_root, "connector.nope", actor="cli", via="cli")
