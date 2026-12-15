"""egress.guard (zero-egress mode, Business edition): a connect outside loopback, RFC 1918,
link-local and fc00::/7 raises; private ranges and unix sockets go through; the guard switches off
when released. The audit hook itself stays installed for the process; `_depth` switches it."""

import socket
import threading

import pytest

from keepfold import egress


def test_private_table():
    for ok in (
        "127.0.0.1",
        "127.9.9.9",
        "10.0.0.5",
        "10.255.255.255",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.1.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "fd12:3456::1",
        "::ffff:10.0.0.5",
        "fe80::1%eth0",
        "[::1]",
    ):
        assert egress.is_private(ok), ok
    for no in (
        "8.8.8.8",
        "172.32.0.1",
        "172.15.0.1",
        "192.169.0.1",
        "11.0.0.1",
        "100.64.0.1",
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
        "example.com",
        "",
        "localhost",
    ):
        assert not egress.is_private(no), no


def test_guard_blocks_public_and_allows_private_connects():
    with egress.guard():
        for host, family in (
            ("8.8.8.8", socket.AF_INET),
            ("93.184.216.34", socket.AF_INET),
            ("2606:4700::1111", socket.AF_INET6),
        ):
            with pytest.raises(egress.EgressBlocked), socket.socket(family) as s:
                s.connect((host, 80))
        # a private address is attempted for real (and times out): not blocked by the guard
        s = socket.socket()
        s.settimeout(0.05)
        try:
            s.connect(("10.255.255.1", 80))
        except OSError as e:
            assert not isinstance(e, egress.EgressBlocked)
        finally:
            s.close()


def test_guard_allows_loopback_traffic():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = []
    t = threading.Thread(target=lambda: got.append(srv.accept()[0].recv(5)))
    t.start()
    with egress.guard():
        c = socket.create_connection(("127.0.0.1", srv.getsockname()[1]), timeout=2)
        c.sendall(b"hello")
        c.close()
        egress._audit("socket.connect", (None, ("localhost", 80)))  # the name localhost passes
    t.join(5)
    srv.close()
    assert got == [b"hello"]


def test_release_switches_it_off_and_nests():
    before = egress._depth
    g1, g2 = egress.guard(), egress.guard()
    assert egress._depth == before + 2
    g1.release()
    g1.release()  # twice is harmless
    assert egress._depth == before + 1
    with pytest.raises(egress.EgressBlocked):
        socket.socket().connect(("8.8.8.8", 80))
    g2.release()
    assert egress._depth == before
    egress._audit("socket.connect", (None, ("8.8.8.8", 80)))  # off: nothing raised


def test_unix_sockets_and_other_events_pass():
    with egress.guard():
        egress._audit("socket.connect", (None, "/tmp/x.sock"))
        egress._audit("socket.connect", (None, b"\0abstract"))
        egress._audit("socket.getaddrinfo", (None, "example.com"))  # DNS stays with the OS
        egress._audit("open", ("x",))


def test_blocked_is_an_oserror_and_names_the_host():
    with egress.guard(), pytest.raises(OSError, match="8.8.8.8"):
        socket.socket().connect(("8.8.8.8", 53))
