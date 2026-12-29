"""`own_ips`: this computer's addresses without a request ever waiting on a hostname lookup (macOS
mDNS can hang for seconds), and without relying on the hostname (Ubuntu maps it to 127.0.1.1)."""

import ipaddress
import socket
import time

import pytest

from keepfold.sync.lan import discover
from keepfold.sync.lan import server as srv

LAN = ipaddress.ip_address("192.168.7.7")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(srv.taint, "config", dict)
    monkeypatch.setattr(srv, "_own", None)
    monkeypatch.setattr(srv, "_by_name", ())
    monkeypatch.setattr(srv, "_lookup", None)


def _resolves(monkeypatch, *addrs, delay=0.0, calls=None):
    def getaddrinfo(host, port, *a, **k):
        if calls is not None:
            calls.append(host)
        time.sleep(delay)
        return [(2, 1, 6, "", (a_, 0)) for a_ in addrs]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def test_a_hanging_hostname_lookup_does_not_block_and_the_route_address_is_listed(monkeypatch):
    monkeypatch.setattr(srv, "_outbound_ips", lambda: [LAN])
    _resolves(monkeypatch, "10.0.0.5", delay=5)
    started = time.monotonic()
    assert srv.local_addresses(7) == ["192.168.7.7:7"]
    assert time.monotonic() - started < 1.5


def test_a_slow_lookup_that_finishes_later_is_used_by_the_next_refresh(monkeypatch):
    monkeypatch.setattr(srv, "_outbound_ips", lambda: [LAN])
    monkeypatch.setattr(srv, "LOOKUP_WAIT", 0.05)
    _resolves(monkeypatch, "10.0.0.5", delay=0.3)
    assert srv.own_ips() == (LAN,)
    srv._lookup.join(2)  # noqa: SLF001
    monkeypatch.setattr(srv, "_own", None)
    assert srv.own_ips() == (LAN, ipaddress.ip_address("10.0.0.5"))


def test_a_hostname_that_only_resolves_to_127_0_1_1_still_finds_the_lan_address(monkeypatch):
    monkeypatch.setattr(srv, "_outbound_ips", lambda: [LAN])
    _resolves(monkeypatch, "127.0.1.1")
    assert srv.local_addresses(7) == ["192.168.7.7:7"]
    assert "192.168.7.255" in discover.broadcast_targets()
    assert LAN in discover.local_ips()


def test_the_answer_is_cached_for_a_short_time(monkeypatch):
    calls = []
    monkeypatch.setattr(srv, "_outbound_ips", lambda: [LAN])
    _resolves(monkeypatch, "10.0.0.5", calls=calls)
    first = srv.own_ips()
    assert srv.own_ips() is first and len(calls) == 1
    monkeypatch.setattr(srv, "_own", (time.monotonic() - srv.OWN_TTL - 1, first))
    srv.own_ips()
    assert len(calls) == 2


def test_the_route_trick_reads_the_socket_name_and_sends_nothing(monkeypatch):
    log = []

    class Sock:
        def __init__(self, family, kind):
            self.family = family

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def connect(self, addr):
            log.append(addr)
            if self.family == socket.AF_INET6:
                raise OSError("no route")

        def getsockname(self):
            return ("192.168.7.7", 5555)

        def send(self, *a):
            pytest.fail("a packet was sent")

        sendto = send

    monkeypatch.setattr(socket, "socket", Sock)
    assert srv._outbound_ips() == [LAN]  # noqa: SLF001
    assert len(log) == 2 and all(ipaddress.ip_address(a[0]).is_private for a in log)
