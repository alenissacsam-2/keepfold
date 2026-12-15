"""Zero egress for the business package (design §1.7, G5): the only outbound call kb/ may make is
to the firm's OIDC provider, through `keepfold_business.egress.fetch`. A scan of kb/ fails for any
other module that imports a network library or calls one, and `fetch` itself refuses what it must
before any request is made."""

from __future__ import annotations

import ast
import socket
import time
import urllib.request
from pathlib import Path

import keepfold_business
import pytest
from keepfold_business import egress

from keepfold import egress as core

SRC = Path(keepfold_business.__file__).parent
NET_MODULES = {
    "urllib.request",
    "http.client",
    "socket",
    "ssl",
    "requests",
    "httpx",
    "aiohttp",
    "websocket",
    "websockets",
    "ftplib",
    "smtplib",
    "urllib3",
}
NET_CALLS = {
    "urlopen",
    "HTTPConnection",
    "HTTPSConnection",
    "create_connection",
    "build_opener",
    "PyJWKClient",
}
# module: why it is flagged though it sends nothing out (so it is not in egress.REGISTRY)
ALLOWED = {
    "root.py": "socket.gethostname() names this PC in team.yaml's default hosts; no connection",
    "server.py": "socket.getaddrinfo() asks the OS resolver whether an OIDC issuer is private "
    "(the one lookup zero egress allows); no connection",
    "tls.py": "ssl builds the server's own TLS 1.3 listening context; it connects nowhere",
    # B7: not the server's egress at all. The bridge runs on a member's PC and connects only to
    # the team server URL in ~/.keepfold/team.json (MCP JSON-RPC with the member's token, TLS
    # 1.3, the pinned CA), while an AI app runs `keepfold business bridge`.
    "bridge.py": "member-side: MCP to the firm's own team server only, while an app runs it",
    # C3: also on a member's PC, never on the server: `join` fetches the TLS certificate of the one
    # URL the member typed, checks the token there, and pins the CA the member confirmed; `hook`
    # POSTs the app's prompt hook to the joined team server (3 s) over that pinned CA.
    "join.py": "member-side: the typed team server only, once, to pin its CA and check the token",
    "hook.py": "member-side: the joined team server only, over the pinned CA, per prompt",
}


def _net(name: str) -> bool:
    return any(name == m or name.startswith(m + ".") for m in NET_MODULES)


def _hits(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((f"import {a.name}", node.lineno) for a in node.names if _net(a.name))
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield from (
                (f"from {node.module} import {a.name}", node.lineno)
                for a in node.names
                if _net(node.module) or _net(f"{node.module}.{a.name}")
            )
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in NET_CALLS:
                yield name, node.lineno


def _flagged(src: Path) -> dict[str, list]:
    return {
        p.relative_to(src).as_posix(): h for p in sorted(src.rglob("*.py")) if (h := list(_hits(p)))
    }


def test_only_registered_modules_reach_the_network():
    known = {e.module for e in egress.REGISTRY} | set(ALLOWED)
    bad = {m: h for m, h in _flagged(SRC).items() if m not in known}
    assert not bad, f"kb/ code that can reach the network outside kb/egress.py: {bad}"


def test_the_registry_is_oidc_client_metadata_webhooks_and_connectors_and_still_reached():
    flagged = _flagged(SRC)
    assert [e.module for e in egress.REGISTRY] == ["egress.py"] * 24
    assert "OIDC" in egress.REGISTRY[0].dest and "client metadata" in egress.REGISTRY[1].dest
    assert "webhook" in egress.REGISTRY[2].dest and "connector" in egress.REGISTRY[3].dest
    assert "api.supermemory.ai" in egress.REGISTRY[4].dest
    assert "GitHub" in egress.REGISTRY[5].dest
    assert "Vault" in egress.REGISTRY[6].dest and "AWS KMS" in egress.REGISTRY[7].dest
    assert "Azure" in egress.REGISTRY[8].dest and "Google" in egress.REGISTRY[9].dest
    assert "Slack" in egress.REGISTRY[10].dest and "Linear" in egress.REGISTRY[11].dest
    assert "Notion" in egress.REGISTRY[12].dest and "SharePoint" in egress.REGISTRY[13].dest
    assert "gdrive" in egress.REGISTRY[14].dest
    assert "Atlassian" in egress.REGISTRY[15].dest
    assert "jira" in egress.REGISTRY[16].dest
    assert "`teams` connector" in egress.REGISTRY[17].dest
    assert "`outlook` connector" in egress.REGISTRY[18].dest
    assert "`gmail` connector" in egress.REGISTRY[19].dest
    assert "`hubspot` connector" in egress.REGISTRY[20].dest
    assert "`zoom` connector" in egress.REGISTRY[21].dest
    assert "`gmeet` connector" in egress.REGISTRY[22].dest
    assert "`salesforce` connector" in egress.REGISTRY[23].dest
    assert all(m in flagged for m in ALLOWED), "drop stale ALLOWED entries"


def test_the_scan_finds_a_new_network_module(tmp_path):
    (tmp_path / "leak.py").write_text(
        "import httpx\nfrom urllib.request import urlopen\nurlopen('https://x.invalid')\n",
        encoding="utf-8",
    )
    (tmp_path / "fine.py").write_text("from urllib.parse import quote\n", encoding="utf-8")
    assert _flagged(tmp_path) == {
        "leak.py": [("import httpx", 1), ("from urllib.request import urlopen", 2), ("urlopen", 3)]
    }


class _Wire:
    """DNS and connect, recorded; the real opener runs, nothing is sent. Each lookup gets the next
    answer (a name that changes its mind), the last one repeating."""

    def __init__(self, monkeypatch, *answers):
        self.answers, self.looked_up, self.connected = list(answers), [], []
        monkeypatch.setattr(core, "resolve", self.resolve)
        monkeypatch.setattr(socket, "create_connection", self.connect)

    def resolve(self, host, port):
        self.looked_up.append(host)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def connect(self, address, timeout=None, source_address=None):
        self.connected.append(address)
        raise OSError("stop here: nothing is sent in a test")


class _Never:
    def open(self, req, timeout=None):
        raise AssertionError(f"no request may be made: {req.full_url}")


@pytest.fixture
def never(monkeypatch):
    monkeypatch.setattr(egress, "_OPENER", _Never())


@pytest.mark.parametrize(
    "url",
    [
        "http://idp.lan/x",
        "ftp://idp.lan/x",
        "file:///etc/passwd",
        "https://user:pw@idp.lan/x",
        "https:///nohost",
    ],
)
def test_fetch_refuses_anything_but_plain_https(never, url):
    with pytest.raises(egress.EgressError):
        egress.fetch(url, zero_egress=False)


def test_zero_egress_refuses_a_public_host_before_connecting(never, monkeypatch):
    with pytest.raises(egress.EgressError, match="zero_egress"):
        egress.fetch("https://8.8.8.8/.well-known/openid-configuration")
    seen = []
    monkeypatch.setattr(egress, "_private", lambda u: seen.append(u) or False)
    with pytest.raises(egress.EgressError):
        egress.fetch("https://idp.example/x")
    assert seen == ["https://idp.example/x"]


@pytest.mark.parametrize(
    "addrs, why",
    [
        (["127.0.0.1"], "loopback"),
        (["10.0.0.5"], "not_public"),
        (["169.254.169.254"], "link_local"),
        (["::1"], "loopback"),
        (["93.184.216.34", "192.168.1.9"], "not_public"),
        (["0.0.0.0"], "loopback"),
        ([], "unresolved"),
    ],
)
def test_public_only_refuses_any_non_public_address_before_connecting(monkeypatch, addrs, why):
    """An AI app's client metadata URL is the app's choice (SSRF): one non-public address, or none
    at all, refuses it. The opener's own single lookup does it (no second, early lookup)."""
    wire = _Wire(monkeypatch, addrs)
    with pytest.raises(egress.EgressError, match=why):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == [] and len(wire.looked_up) == 1


def test_public_only_lets_a_public_host_through_to_the_connect(monkeypatch):
    wire = _Wire(monkeypatch, ["93.184.216.34"])
    with pytest.raises(egress.EgressError, match="URLError"):  # the recorder stops it
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == [("93.184.216.34", 443)]


def test_fetch_caps_the_answer_and_wants_a_json_object(monkeypatch):
    class Big:
        def __init__(self, body):
            self.body = body

        def open(self, req, timeout=None):
            import io

            class R(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    pass

            return R(self.body)

    for body, why in (
        (b"x" * (egress.MAX_BYTES + 5), "too_large"),
        (b"[1]", "not_json"),
        (b"<html>", "not_json"),
    ):
        monkeypatch.setattr(egress, "_OPENER", Big(body))
        with pytest.raises(egress.EgressError, match=why):
            egress.fetch("https://10.0.0.5/x")
    monkeypatch.setattr(egress, "_OPENER", Big(b'{"ok": 1}'))
    assert egress.fetch("https://10.0.0.5/x") == {"ok": 1}


def test_a_trickling_answer_hits_the_total_deadline(monkeypatch):
    """Each read is quick (under the socket timeout), but the whole answer is bounded."""

    class Trickle:
        reads = 0

        def open(self, req, timeout=None):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read1(self, n):
            Trickle.reads += 1
            time.sleep(0.02)
            return b" "

    monkeypatch.setattr(egress, "TIMEOUT", 0.2)
    monkeypatch.setattr(egress, "_OPENER", Trickle())
    with pytest.raises(egress.EgressError, match="timeout"):
        egress.fetch("https://10.0.0.5/x")
    assert Trickle.reads < 50  # stopped at the deadline, not at max_bytes


def test_no_proxy_and_no_redirects():
    handlers = egress._OPENER.handlers
    assert any(isinstance(h, core.NoRedirect) for h in handlers)
    # ProxyHandler({}) replaces the default one (which reads the system proxy) and, having no
    # proxies, registers nothing: no request can go through a proxy
    assert not [h for h in handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies]


# ---- R75: the address is pinned, NAT64 counts as the IPv4 inside, and the guard stays on -------
@pytest.mark.parametrize(
    "addr, why",
    [
        ("64:ff9b::a9fe:a9fe", "link_local"),
        ("64:ff9b::a00:1", "not_public"),
        ("64:ff9b::7f00:1", "loopback"),
        ("::ffff:169.254.169.254", "link_local"),
        ("fd00:ec2::254", "link_local"),
        ("2002:a9fe:a9fe::1", "link_local"),
        ("2002:c0a8:101::1", "not_public"),
        ("fec0::1", "not_public"),
        ("::a9fe:a9fe", "link_local"),
        ("100.100.100.200", "link_local"),
    ],
)
def test_public_only_sees_the_ipv4_inside_nat64_6to4_and_mapped_addresses(monkeypatch, addr, why):
    wire = _Wire(monkeypatch, [addr])
    with pytest.raises(egress.EgressError, match=why):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == []


def test_nat64_of_a_public_address_is_still_public(monkeypatch):
    wire = _Wire(monkeypatch, ["64:ff9b::808:808"])
    with pytest.raises(egress.EgressError, match="URLError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == [("64:ff9b::808:808", 443)]

    """DNS and connect, recorded; the real opener runs, nothing is sent."""

    def __init__(self, monkeypatch, *answers):
        import socket

        self.answers, self.looked_up, self.connected = list(answers), [], []
        monkeypatch.setattr(core, "resolve", self.resolve)
        monkeypatch.setattr(socket, "create_connection", self.connect)

    def resolve(self, host, port):
        self.looked_up.append(host)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def connect(self, address, timeout=None, source_address=None):
        self.connected.append(address)
        raise OSError("stop here: nothing is sent in a test")


def test_the_client_metadata_fetch_is_pinned_against_a_rebind(monkeypatch):
    """R20: the AI app's client id is its own choice. The name answers a public address, then the
    metadata address on a second lookup. There is one lookup, and the connection goes to its
    answer, so the second answer never matters."""
    wire = _Wire(monkeypatch, ["93.184.216.34"], ["169.254.169.254"])
    with pytest.raises(egress.EgressError, match="URLError"):  # the recorder stops the connect
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == [("93.184.216.34", 443)] and len(wire.looked_up) == 1


def test_a_redirect_is_an_error_not_a_second_request(monkeypatch):
    """A 302 to the metadata address would be followed, with the token header, by the default
    handler; here it ends the fetch."""
    import http.client
    import io

    class Conn:
        sock = None

        def __init__(self, host, **kw):
            pass

        def set_debuglevel(self, level):
            pass

        def request(self, *a, **k):
            pass

        def getresponse(self):
            r = http.client.HTTPResponse(socket.socket())
            r.fp = io.BytesIO(
                b"HTTP/1.1 302 Found\r\nLocation: https://169.254.169.254/x\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
            r.begin()
            return r

        def close(self):
            pass

    opener = core.opener()
    monkeypatch.setattr(http.client, "HTTPSConnection", Conn)
    monkeypatch.setattr(egress, "_OPENER", opener)
    with pytest.raises(egress.EgressError, match="HTTPError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)


def test_the_oidc_fetch_may_reach_the_inside_but_never_the_metadata_address(monkeypatch):
    wire = _Wire(monkeypatch, ["10.0.0.5"])
    with pytest.raises(egress.EgressError):
        egress.fetch("https://idp.lan/.well-known/openid-configuration", private=lambda u: True)
    assert wire.connected == [("10.0.0.5", 443)]
    wire = _Wire(monkeypatch, ["169.254.169.254"])
    with pytest.raises(egress.EgressError):
        egress.fetch("https://idp.lan/x", zero_egress=False, private=lambda u: True)
    assert wire.connected == []


def test_with_the_guard_on_a_public_fetch_dies_at_the_socket(monkeypatch):
    """Zero egress on in this process (the team server's state) and the real connect: the fetch
    ends in the guard's refusal, not in a request."""
    seen = []
    real = core._check_connect

    def spy(addr):
        seen.append(addr[0])
        real(addr)

    monkeypatch.setattr(core, "_check_connect", spy)
    monkeypatch.setattr(core, "resolve", lambda h, p: ["93.184.216.34"])
    with core.guard(), pytest.raises(egress.EgressError, match="URLError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert seen == ["93.184.216.34"]
