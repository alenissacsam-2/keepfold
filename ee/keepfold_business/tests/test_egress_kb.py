"""Zero egress for the business package (design §1.7, G5): the only outbound call kb/ may make is
to the firm's OIDC provider, through `keepfold_business.egress.fetch`. A scan of kb/ fails for any
other module that imports a network library or calls one, and `fetch` itself refuses what it must
before any request is made."""

from __future__ import annotations

import ast
import time
import urllib.request
from pathlib import Path

import keepfold_business
import pytest
from keepfold_business import egress

from keepfold import egress as core

SRC = Path(keepfold_business.__file__).parent
NET_MODULES = {"urllib.request", "http.client", "socket", "ssl", "requests", "httpx", "aiohttp",
               "websocket", "websockets", "ftplib", "smtplib", "urllib3"}
NET_CALLS = {"urlopen", "HTTPConnection", "HTTPSConnection", "create_connection",
             "build_opener", "PyJWKClient"}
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
            yield from ((f"from {node.module} import {a.name}", node.lineno) for a in node.names
                        if _net(node.module) or _net(f"{node.module}.{a.name}"))
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in NET_CALLS:
                yield name, node.lineno


def _flagged(src: Path) -> dict[str, list]:
    return {p.relative_to(src).as_posix(): h for p in sorted(src.rglob("*.py"))
            if (h := list(_hits(p)))}


def test_only_registered_modules_reach_the_network():
    known = {e.module for e in egress.REGISTRY} | set(ALLOWED)
    bad = {m: h for m, h in _flagged(SRC).items() if m not in known}
    assert not bad, f"kb/ code that can reach the network outside kb/egress.py: {bad}"


def test_the_registry_is_oidc_and_client_metadata_only_and_still_reached():
    flagged = _flagged(SRC)
    assert [e.module for e in egress.REGISTRY] == ["egress.py", "egress.py"]
    assert "OIDC" in egress.REGISTRY[0].dest and "client metadata" in egress.REGISTRY[1].dest
    assert all(m in flagged for m in ALLOWED), "drop stale ALLOWED entries"


def test_the_scan_finds_a_new_network_module(tmp_path):
    (tmp_path / "leak.py").write_text("import httpx\nfrom urllib.request import urlopen\n"
                                      "urlopen('https://x.invalid')\n", encoding="utf-8")
    (tmp_path / "fine.py").write_text("from urllib.parse import quote\n", encoding="utf-8")
    assert _flagged(tmp_path) == {"leak.py": [("import httpx", 1),
                                              ("from urllib.request import urlopen", 2),
                                              ("urlopen", 3)]}


class _Never:
    def open(self, req, timeout=None):
        raise AssertionError(f"no request may be made: {req.full_url}")


@pytest.fixture
def never(monkeypatch):
    monkeypatch.setattr(egress, "_OPENER", _Never())


@pytest.mark.parametrize("url", ["http://idp.lan/x", "ftp://idp.lan/x", "file:///etc/passwd",
                                 "https://user:pw@idp.lan/x", "https:///nohost"])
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


@pytest.mark.parametrize("addrs", [["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["::1"],
                                   ["93.184.216.34", "192.168.1.9"], ["0.0.0.0"], []])
def test_public_only_refuses_any_non_public_address_before_connecting(never, monkeypatch, addrs):
    """An AI app's client metadata URL is the app's choice (SSRF): one non-public address, or none
    at all, refuses it."""
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p: [(0, 0, 0, "", (a, p)) for a in addrs])
    with pytest.raises(egress.EgressError, match="not_public"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)


def test_public_only_lets_a_public_host_through_to_the_request(never, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p: [(0, 0, 0, "", ("93.184.216.34", p))])
    with pytest.raises(AssertionError, match="no request may be made"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)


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

    for body, why in ((b"x" * (egress.MAX_BYTES + 5), "too_large"), (b"[1]", "not_json"),
                      (b"<html>", "not_json")):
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
    from keepfold.localllm import _NoRedirect
    handlers = egress._OPENER.handlers
    assert any(isinstance(h, _NoRedirect) for h in handlers)
    # ProxyHandler({}) replaces the default one (which reads the system proxy) and, having no
    # proxies, registers nothing: no request can go through a proxy
    assert not [h for h in handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies]


# ---- R75: the address is pinned, NAT64 counts as the IPv4 inside, and the guard stays on -------

@pytest.mark.parametrize("addrs", [["64:ff9b::a9fe:a9fe"], ["64:ff9b::a00:1"], ["64:ff9b::7f00:1"],
                                   ["::ffff:169.254.169.254"], ["fd00:ec2::254"]])
def test_public_only_sees_the_ipv4_inside_nat64_and_mapped_addresses(never, monkeypatch, addrs):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p: [(0, 0, 0, "", (a, p)) for a in addrs])
    with pytest.raises(egress.EgressError, match="not_public"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)


def test_nat64_of_a_public_address_is_still_public(never, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda h, p: [(0, 0, 0, "", ("64:ff9b::808:808", p))])
    with pytest.raises(AssertionError, match="no request may be made"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)


class _Wire:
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
    """R20: the AI app's client id is its own choice. The early check sees a public address, the
    next lookup (the old connect) would see the metadata address: nothing is connected."""
    wire = _Wire(monkeypatch, ["93.184.216.34"], ["169.254.169.254"])
    with pytest.raises(egress.EgressError, match="URLError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert len(wire.looked_up) == 2 and wire.connected == []


def test_the_connection_uses_the_one_answer_it_checked(monkeypatch):
    wire = _Wire(monkeypatch, ["93.184.216.34"], ["169.254.169.254"])
    monkeypatch.setattr(egress, "public", lambda url: True)  # skip the early lookup
    with pytest.raises(egress.EgressError, match="URLError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == [("93.184.216.34", 443)] and len(wire.looked_up) == 1


@pytest.mark.parametrize("addrs", [["169.254.169.254"], ["127.0.0.1"], ["10.0.0.5"],
                                   ["64:ff9b::a9fe:a9fe"], ["93.184.216.34", "10.0.0.5"]])
def test_the_pinned_connection_itself_refuses_when_the_early_check_was_fooled(monkeypatch, addrs):
    """Even if `public` said yes (a rebind between it and the connect), the opener's own lookup
    is checked again and no connection is made."""
    wire = _Wire(monkeypatch, addrs)
    monkeypatch.setattr(egress, "public", lambda url: True)
    with pytest.raises(egress.EgressError, match="URLError"):
        egress.fetch("https://app.example/c.json", zero_egress=False, public_only=True)
    assert wire.connected == []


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
