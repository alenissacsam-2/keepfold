"""R75 (H4): the address check, the pinned connection, NAT64, and sync clients only.

No test here reaches a network: resolvers are replaced, `socket.create_connection` is a recorder,
and the asyncio test is refused before any connect."""

import ast
import asyncio
import socket
import ssl
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from keepfold import cloudllm, egress

ROOT = Path(__file__).resolve().parent.parent
EE_SRC = ROOT / "ee" / "keepfold_business" / "src" / "keepfold_business"
PUBLIC = "93.184.216.34"


# ---- the address rules ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "addr, why",
    [
        ("169.254.169.254", "link_local"),
        ("169.254.0.1", "link_local"),
        ("fe80::1", "link_local"),
        ("fe80::1%eth0", "link_local"),
        ("fd00:ec2::254", "link_local"),
        ("127.0.0.1", "loopback"),
        ("::1", "loopback"),
        ("0.0.0.0", "loopback"),
        ("::", "loopback"),
        ("10.0.0.5", "not_public"),
        ("192.168.1.1", "not_public"),
        ("172.16.0.1", "not_public"),
        ("100.64.0.1", "not_public"),
        ("fc00::1", "not_public"),
        ("224.0.0.1", "multicast"),
        # NAT64 (64:ff9b::/96) and IPv4-mapped (::ffff:0:0/96): judged by the IPv4 inside
        ("64:ff9b::a9fe:a9fe", "link_local"),
        ("::ffff:169.254.169.254", "link_local"),
        ("64:ff9b::7f00:1", "loopback"),
        ("::ffff:127.0.0.1", "loopback"),
        ("64:ff9b::a00:1", "not_public"),
        ("::ffff:10.0.0.1", "not_public"),
        ("64:ff9b::c0a8:101", "not_public"),
        ("[64:ff9b::a00:1]", "not_public"),
        # IPv6 that is not global unicast, 6to4 (IPv4 in bits 16 to 47) and Teredo (2001::/32)
        ("fec0::1", "not_public"),
        ("::10.0.0.1", "not_public"),
        ("::a9fe:a9fe", "link_local"),
        ("2002:c0a8:101::1", "not_public"),
        ("2002:a9fe:a9fe::1", "link_local"),
        ("2002:7f00:1::1", "loopback"),
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", "not_public"),
        # metadata addresses outside 169.254/16
        ("100.100.100.200", "link_local"),
        ("192.0.0.192", "link_local"),
        ("64:ff9b::6464:64c8", "link_local"),
        ("not an address", "unresolved"),
    ],
)
def test_a_user_supplied_url_may_not_reach_these(addr, why):
    assert egress.denied(addr, public_only=True) == why


@pytest.mark.parametrize(
    "addr",
    [PUBLIC, "8.8.8.8", "2606:4700::1111", "64:ff9b::808:808", "::ffff:8.8.8.8", "2002:808:808::1"],
)
def test_public_addresses_pass_including_nat64_of_a_public_one(addr):
    assert egress.denied(addr, public_only=True) is None


def test_link_local_is_refused_even_when_private_addresses_are_allowed():
    """public_only=False is for the firm's own OIDC provider: inside addresses are fine, the
    cloud metadata address (also inside NAT64 or IPv4-mapped) is not."""
    for ok in (
        "10.0.0.5",
        "127.0.0.1",
        "192.168.1.1",
        "::1",
        "64:ff9b::a00:1",
        "fec0::1",
        "::10.0.0.1",
        "2002:c0a8:101::1",
    ):
        assert egress.denied(ok, public_only=False) is None, ok
    for no in (
        "169.254.169.254",
        "fe80::1",
        "64:ff9b::a9fe:a9fe",
        "::ffff:169.254.1.1",
        "fd00:ec2::254",
        "0.0.0.0",
        "224.0.0.1",
        "100.100.100.200",
        "192.0.0.192",
        "2002:a9fe:a9fe::1",
        "64:ff9b::c000:c0",
        "::a9fe:a9fe",
    ):
        assert egress.denied(no, public_only=False), no


def test_a_nat64_address_is_not_private_for_the_zero_egress_guard():
    """It leaves for the translator, so the guard blocks it whatever IPv4 it carries."""
    assert not egress.is_private("64:ff9b::a00:1")
    assert egress.is_private("::ffff:10.0.0.1")


def test_inner_v4():
    import ipaddress as ip

    assert egress.inner_v4(ip.ip_address("64:ff9b::a00:1")) == ip.ip_address("10.0.0.1")
    assert egress.inner_v4(ip.ip_address("::ffff:1.2.3.4")) == ip.ip_address("1.2.3.4")
    assert egress.inner_v4(ip.ip_address("2002:c0a8:101::1")) == ip.ip_address("192.168.1.1")
    assert egress.inner_v4(ip.ip_address("64:ff9b:1::1")) == ip.ip_address("64:ff9b:1::1")
    assert egress.inner_v4(ip.ip_address("2606:4700::1")) == ip.ip_address("2606:4700::1")


def test_check_resolves_once_and_one_bad_answer_refuses(monkeypatch):
    calls = []
    answers = {"a.example": [PUBLIC], "mixed.example": [PUBLIC, "10.1.2.3"], "none.example": []}
    monkeypatch.setattr(egress, "resolve", lambda h, p: calls.append(h) or answers[h])
    assert egress.check("a.example", 443, public_only=True) == [PUBLIC]
    assert calls == ["a.example"]
    with pytest.raises(egress.EgressDenied) as e:
        egress.check("mixed.example", 443, public_only=True)
    assert e.value.reason == "not_public"
    with pytest.raises(egress.EgressDenied) as e:
        egress.check("none.example", 443, public_only=True)
    assert e.value.reason == "unresolved"
    assert egress.check("8.8.8.8", 443, public_only=True) == ["8.8.8.8"]  # a literal: no lookup
    assert calls == ["a.example", "mixed.example", "none.example"]
    monkeypatch.setattr(egress, "resolve", lambda h, p: (_ for _ in ()).throw(OSError("dns")))
    with pytest.raises(egress.EgressDenied, match="unresolved"):
        egress.check("gone.example", 443, public_only=True)


def test_the_host_allowlist():
    hosts = ("api.example.com", "*.cdn.example.com")
    assert egress.host_allowed("api.example.com", hosts)
    assert egress.host_allowed("API.Example.com.", hosts)
    assert egress.host_allowed("api.example.com", ("API.example.com.",))  # a dot on the pattern too
    assert egress.host_allowed("a.cdn.example.com", hosts)
    for no in (
        "example.com",
        "cdn.example.com",
        "evilcdn.example.com",
        "api.example.com.evil.io",
        "x.api.example.com",
        "",
    ):
        assert not egress.host_allowed(no, hosts), no


# ---- the pinned connection ------------------------------------------------------------------


class Net:
    """Stands in for DNS, connect and TLS: records where a request goes, sends nothing."""

    def __init__(self, monkeypatch, *answers):
        self.answers, self.looked_up, self.connected, self.sni = list(answers), [], [], []
        monkeypatch.setattr(egress, "resolve", self.resolve)
        monkeypatch.setattr(socket, "create_connection", self.connect)
        monkeypatch.setattr(
            ssl.SSLContext, "wrap_socket", lambda ctx, sock, **kw: self.wrap(sock, **kw)
        )

    def resolve(self, host, port):  # each lookup gets the next answer (a rebinding name)
        self.looked_up.append(host)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def connect(self, address, timeout=None, source_address=None):
        self.connected.append(address)
        return socket.socket()

    def wrap(self, sock, **kw):
        self.sni.append(kw.get("server_hostname"))
        sock.close()
        raise OSError("stop here: no TLS in a test")


def _open(url, **policy):
    req = urllib.request.Request(url)
    if policy:
        req.policy = egress.Policy(**policy)
    return egress.opener().open(req, timeout=1)


def test_the_connection_goes_to_the_checked_address_and_tls_keeps_the_name(monkeypatch):
    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(urllib.error.URLError):
        _open("https://api.example.com:8443/x")
    assert net.connected == [(PUBLIC, 8443)]
    assert net.sni == ["api.example.com"]  # certificate and SNI are still the name
    assert net.looked_up == ["api.example.com"]  # one lookup, none between check and connect


def test_a_rebinding_name_cannot_slip_an_inside_address_between_check_and_connect(monkeypatch):
    """The first answer is public, the second is the metadata address. The old check-then-connect
    saw the first and connected to the second; now there is one answer and it is the one used."""
    net = Net(monkeypatch, [PUBLIC], ["169.254.169.254"])
    with pytest.raises(urllib.error.URLError):
        _open("https://rebind.example/x")
    assert net.connected == [(PUBLIC, 443)]
    assert len(net.looked_up) == 1


@pytest.mark.parametrize(
    "addrs, why",
    [
        (["169.254.169.254"], "link_local"),
        (["127.0.0.1"], "loopback"),
        (["10.0.0.1"], "not_public"),
        (["64:ff9b::a9fe:a9fe"], "link_local"),
        (["::ffff:127.0.0.1"], "loopback"),
        ([PUBLIC, "192.168.0.9"], "not_public"),
        ([], "unresolved"),
    ],
)
def test_a_refused_address_is_never_connected_to(monkeypatch, addrs, why):
    net = Net(monkeypatch, addrs)
    with pytest.raises(urllib.error.URLError) as e:
        _open("https://x.example/")
    assert isinstance(e.value.reason, egress.EgressDenied) and e.value.reason.reason == why
    assert net.connected == []


def test_a_policy_can_allow_inside_addresses_but_never_link_local(monkeypatch):
    net = Net(monkeypatch, ["10.0.0.5"])
    with pytest.raises(urllib.error.URLError):
        _open("https://idp.lan/x", public_only=False)
    assert net.connected == [("10.0.0.5", 443)]
    net = Net(monkeypatch, ["169.254.169.254"])
    with pytest.raises(urllib.error.URLError):
        _open("https://idp.lan/x", public_only=False)
    assert net.connected == []


def test_the_allowlist_is_checked_before_any_lookup(monkeypatch):
    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(urllib.error.URLError) as e:
        _open("https://other.example/x", hosts=("api.example.com",))
    assert e.value.reason.reason == "host_not_allowed"
    assert net.looked_up == [] and net.connected == []
    with pytest.raises(urllib.error.URLError):  # an allowed host gets as far as the connect
        _open("https://api.example.com/x", hosts=("api.example.com",))
    assert net.connected == [(PUBLIC, 443)]


def test_the_opener_sends_https_only(monkeypatch):
    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(egress.EgressDenied, match="https_only"):
        _open("http://api.example.com/x")
    assert net.looked_up == [] and net.connected == []


def test_the_first_unreachable_address_falls_through_to_the_next(monkeypatch):
    net = Net(monkeypatch, [PUBLIC, "8.8.8.8"])

    def connect(address, timeout=None, source_address=None):
        net.connected.append(address)
        if address[0] == PUBLIC:
            raise OSError("down")
        return socket.socket()

    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(urllib.error.URLError):
        _open("https://x.example/")
    assert [a for a, _ in net.connected] == [PUBLIC, "8.8.8.8"]
    assert net.sni == ["x.example"]


def test_no_proxy_and_no_redirect_handlers():
    o = egress.opener()
    assert any(isinstance(h, egress.NoRedirect) for h in o.handlers)  # one class, shared
    assert not [h for h in o.handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies]
    # the default redirect, file, ftp and data handlers are gone, not just joined by new ones
    kinds = [type(h) for h in o.handlers]
    for default in (
        urllib.request.HTTPRedirectHandler,
        urllib.request.FileHandler,
        urllib.request.FTPHandler,
        urllib.request.DataHandler,
    ):
        assert default not in kinds


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hostname",
        "file://localhost/C:/Windows/win.ini",
        "ftp://ftp.example.com/x",
        "data:text/plain;base64,aGk=",
        "http://example.com/x",
        "gopher://example.com/",
    ],
)
def test_a_bare_opener_refuses_every_scheme_but_https(monkeypatch, url):
    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(OSError):  # EgressDenied, or URLError for a scheme urllib does not know
        egress.opener().open(url, timeout=1)
    assert net.looked_up == [] and net.connected == []


def test_a_bare_opener_does_not_follow_a_redirect(monkeypatch):
    """A 302 would copy Authorization to the next host and drop the request's policy: it is an
    HTTPError that still carries Location, for a caller that checks each hop itself."""
    import http.client
    import io

    sent = []

    class Conn:
        def __init__(self, host, **kw):
            pass

        sock = None

        def set_debuglevel(self, level):
            pass

        def request(self, method, selector, body=None, headers=None, **kw):
            sent.append((method, selector, dict(headers or {})))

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

    o = egress.opener()  # built before the patch: its handler reads HTTPSConnection.debuglevel
    monkeypatch.setattr(http.client, "HTTPSConnection", Conn)
    req = urllib.request.Request("https://api.example.com/a", headers={"Authorization": "Bearer k"})
    with pytest.raises(urllib.error.HTTPError) as e:
        o.open(req, timeout=1)
    assert e.value.code == 302 and e.value.headers["Location"] == "https://169.254.169.254/x"
    assert len(sent) == 1  # only the first hop was sent


def test_a_policy_with_allow_http_pins_plain_http_the_same_way(monkeypatch):
    """The web fetcher's hook: http goes through the same check and connect, never around it."""
    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(urllib.error.URLError):  # no real server: the recorder's socket is unbound
        _open("http://page.example/x", allow_http=True)
    assert net.connected == [(PUBLIC, 80)] and net.looked_up == ["page.example"]
    net = Net(monkeypatch, ["169.254.169.254"])
    with pytest.raises(urllib.error.URLError) as e:
        _open("http://page.example/x", allow_http=True)
    assert e.value.reason.reason == "link_local" and net.connected == []
    net = Net(monkeypatch, [PUBLIC])  # the default policy still refuses http, before any lookup
    with pytest.raises(egress.EgressDenied, match="https_only"):
        _open("http://page.example/x")
    with pytest.raises(egress.EgressDenied, match="https_only"):
        _open("http://page.example/x", public_only=False, hosts=("page.example",))
    assert net.looked_up == [] and net.connected == []


def test_a_policy_deadline_cuts_a_connect_and_track_collects_sockets(monkeypatch):
    import time

    net = Net(monkeypatch, [PUBLIC])
    with pytest.raises(urllib.error.URLError) as e:  # already past: no connect is tried
        _open("http://page.example/", allow_http=True, deadline=time.monotonic() - 1)
    assert isinstance(e.value.reason, TimeoutError) and net.connected == []
    seen = []

    def connect(address, timeout=None, source_address=None):
        seen.append(timeout)
        return socket.socket()

    monkeypatch.setattr(socket, "create_connection", connect)
    track = []
    with pytest.raises(urllib.error.URLError):  # the recorder's socket is not connected: the
        _open(
            "http://page.example/",
            allow_http=True,  # request fails, but connect() ran
            deadline=time.monotonic() + 3,
            track=track,
        )
    assert seen and 0 < seen[0] <= 1  # the open() timeout of 1 s is below the 3 s left
    assert len(track) == 1 and isinstance(track[0], socket.socket)


# ---- the cloud model, with the guard on -----------------------------------------------------

CLOUD = {
    "cloudllm": {
        "provider": "custom",
        "model": "m",
        "base_url": "https://cloud.example/v1",
        "api_key_env": "TEST_CLOUD_KEY",
    }
}


@pytest.fixture
def cloud_runner(monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-key-123")
    monkeypatch.setattr(cloudllm, "_resolve", lambda h, p: [PUBLIC])  # the early check
    return lambda **c: cloudllm.find({"cloudllm": {**CLOUD["cloudllm"], **c}})


def test_the_cloud_model_pins_its_address_so_a_rebind_is_refused(monkeypatch, cloud_runner):
    """The early check saw a public address; the connection's own lookup answers the metadata
    address. The real opener refuses it before connecting."""
    net = Net(monkeypatch, ["169.254.169.254"])
    with pytest.raises(urllib.error.URLError) as e:
        cloud_runner()._post("https://cloud.example/v1/chat/completions", {}, 1)
    assert e.value.reason.reason == "link_local" and net.connected == []


def test_a_local_server_may_be_inside_but_never_link_local(monkeypatch, cloud_runner):
    net = Net(monkeypatch, ["10.0.0.5"])
    with pytest.raises(urllib.error.URLError):
        cloud_runner(local_server=True)._post("https://cloud.example/v1/x", {}, 1)
    assert net.connected == [("10.0.0.5", 443)]
    net = Net(monkeypatch, ["169.254.169.254"])
    with pytest.raises(urllib.error.URLError):
        cloud_runner(local_server=True)._post("https://cloud.example/v1/x", {}, 1)
    assert net.connected == []


def test_the_cloud_model_with_the_guard_on_never_leaves(monkeypatch, cloud_runner):
    """Guard on and the real connect (no recorder): the call dies at the socket, it does not leak
    through some other path."""
    monkeypatch.setattr(egress, "resolve", lambda h, p: [PUBLIC])
    with egress.guard(), pytest.raises(urllib.error.URLError) as e:
        cloud_runner()._post("https://cloud.example/v1/chat/completions", {}, 1)
    assert isinstance(e.value.reason, egress.EgressBlocked)


# ---- sync clients only ----------------------------------------------------------------------


def test_an_async_connect_is_refused_while_the_guard_is_on_windows_included():
    """asyncio's Windows loop connects through ConnectEx, which raises no audit event; the guard
    checks `sock_connect` as well. Refused before anything is sent."""

    async def go(host):
        r, w = await asyncio.open_connection(host, 80)
        w.close()

    with egress.guard():
        for host in ("8.8.8.8", "2606:4700::1111", "64:ff9b::808:808"):
            with pytest.raises(egress.EgressBlocked):
                asyncio.run(go(host))


def test_an_async_connect_to_this_pc_goes_through_the_guard():
    async def go():
        got = []

        async def handle(r, w):
            got.append(await r.read(5))
            w.close()

        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        _, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(b"hello")
        await w.drain()
        w.close()
        await asyncio.sleep(0.1)
        srv.close()
        return got

    with egress.guard():
        assert asyncio.run(go()) == [b"hello"]


def test_the_async_connect_is_free_again_when_the_guard_is_off():
    async def go():
        with pytest.raises(OSError) as e:  # not the guard's refusal: a real (refused) connect
            await asyncio.open_connection("127.0.0.1", 1)
        assert not isinstance(e.value, egress.EgressBlocked)

    asyncio.run(go())


ASYNC_NAMES = {
    "AsyncClient",
    "AsyncHTTPTransport",
    "ClientSession",
    "open_connection",
    "open_unix_connection",
    "create_connection_async",
}
ASYNC_MODULES = {"aiohttp", "httpx2", "httpx", "websockets"}
# module: why an async client is there though outbound calls are sync (R75)
ASYNC_ALLOWED = {
    "bridge.py": "member side: the MCP SDK's transport is async; it connects only to the team "
    "server the member joined (an address the member typed, over a pinned CA), "
    "never to a URL an AI app or a note supplied",
}


def _async_hits(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in ASYNC_MODULES:
                    yield f"import {a.name}", node.lineno
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if node.module.split(".")[0] in ASYNC_MODULES:
                yield f"from {node.module} import ...", node.lineno
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in ASYNC_NAMES:
                yield name, node.lineno


def _async_flagged(src: Path) -> dict[str, list]:
    return {
        p.relative_to(src).as_posix(): h
        for p in sorted(src.rglob("*.py"))
        if (h := sorted(_async_hits(p), key=lambda x: x[1]))
    }


def test_no_outbound_code_uses_an_async_client():
    bad = {}
    for src in (ROOT / "src" / "keepfold", EE_SRC):
        if src.is_dir():
            bad |= {
                f"{src.name}/{m}": h
                for m, h in _async_flagged(src).items()
                if m not in ASYNC_ALLOWED
            }
    assert not bad, f"outbound calls use sync clients only (egress.opener); async found: {bad}"


def test_the_async_scan_catches_a_planted_client(tmp_path):
    (tmp_path / "leak.py").write_text(
        "import httpx2\nimport aiohttp.client\n"
        "async def f():\n    async with httpx2.AsyncClient() as c: pass\n"
        "    await asyncio.open_connection('x', 1)\n",
        encoding="utf-8",
    )
    (tmp_path / "fine.py").write_text("import json\n", encoding="utf-8")
    assert _async_flagged(tmp_path) == {
        "leak.py": [
            ("import httpx2", 1),
            ("import aiohttp.client", 2),
            ("AsyncClient", 4),
            ("open_connection", 5),
        ]
    }
