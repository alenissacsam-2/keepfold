# ruff: noqa: F811
"""SYNCSEC M2, L2, L6: a guest session ends with its window (and has a deadline and a request cap),
the backoff counts an IPv6 /64 as one address, a silent connection gives up its slot early, and the
listener (and `keepfold sync serve`) obey the `sync.lan.listen` switch live."""

import socket
import threading
import time

import pytest
from test_sync_lan_limits import Clock, closed_soon, host, raw  # noqa: F401  (host is a fixture)
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.sync.lan import channel, client
from keepfold.sync.lan import server as srv
from keepfold.vault import VaultError

# ---- M2: a guest session is bounded ------------------------------------------------------------


def test_a_guest_session_ends_with_its_window_and_the_next_window_gets_the_slot():
    clock = Clock()
    lim = srv.Limits(clock)
    lim.open_window(600)
    hog = lim.guest_begin()
    assert hog and lim.guest_request(hog)
    lim.close_window()  # the window ends: the hog's next request is refused, its slot is free
    assert not lim.guest_request(hog)
    lim.open_window(600)
    clock.t += srv.GUEST_GAP
    fresh = lim.guest_begin()
    assert fresh and fresh != hog and lim.guest_request(fresh)
    lim.guest_end(hog)  # the old session's exit must not free the new guest's slot
    clock.t += srv.GUEST_GAP
    assert not lim.guest_begin()
    assert not lim.guest_request(hog) and lim.guest_request(fresh)
    lim.guest_end(fresh)
    clock.t += srv.GUEST_GAP
    assert lim.guest_begin()


def test_a_reopened_window_also_cuts_the_old_guest_session():
    lim = srv.Limits(Clock())
    lim.open_window(600)
    hog = lim.guest_begin()
    lim.open_window(600)
    assert not lim.guest_request(hog)


def test_a_guest_session_has_a_deadline_and_a_request_cap():
    clock = Clock()
    lim = srv.Limits(clock)
    lim.open_window(600)
    tok = lim.guest_begin()
    for _ in range(srv.GUEST_REQUESTS):
        assert lim.guest_request(tok)
    assert not lim.guest_request(tok)  # the 13th
    lim.guest_end(tok)
    clock.t += srv.GUEST_GAP
    tok = lim.guest_begin()
    assert lim.guest_request(tok)
    clock.t += srv.GUEST_SESSION + 1
    assert not lim.guest_request(tok)  # past the deadline, with the window still open
    assert lim.window_open()


def test_a_guest_deadline_is_never_past_the_window():
    clock = Clock()
    lim = srv.Limits(clock)
    lim.open_window(10)
    tok = lim.guest_begin()
    clock.t += 11
    assert not lim.guest_request(tok)


def test_a_held_guest_is_cut_when_the_window_closes_and_a_new_guest_pairs(host, monkeypatch):
    monkeypatch.setattr(srv, "GUEST_GAP", 0.0)
    g = host.guest
    host.server.open_pair_window()
    hog = client._guest_link("127.0.0.1", host.server.port, g.key)  # noqa: SLF001
    assert hog.manifest()  # a request in the open window is served
    host.server.limits.close_window()
    with pytest.raises(channel.ChannelError):
        hog.manifest()  # the session is over
    host.server.open_pair_window()
    client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)  # a new guest gets in
    assert (host.folder / "pending" / f"{g.kid}.json").read_bytes() == g.pending


# ---- L2: the backoff counts a /64, a silent connection is cut early ------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [("fd00::1", "fd00::ffff"), ("fd00:0:0:5::1", "fd00:0:0:5:aaaa:bbbb:cccc:dddd")],
)
def test_many_addresses_of_one_slash_64_are_banned_together(a, b):
    lim = srv.Limits(Clock())
    for i in range(srv.BACKOFF_FAILS):
        lim.failed(f"fd00::{i + 1:x}" if a == "fd00::1" else f"fd00:0:0:5::{i + 1:x}")
    assert lim.blocked(a) and lim.blocked(b) and lim.blocked(f"{a}%12")
    assert not lim.blocked("fd00:0:0:6::1")  # another /64


def test_ipv4_stays_per_address_and_v4_mapped_counts_as_v4():
    lim = srv.Limits(Clock())
    for _ in range(srv.BACKOFF_FAILS):
        lim.failed("::ffff:192.168.0.9")
    assert lim.blocked("192.168.0.9") and not lim.blocked("192.168.0.10")


def test_the_ban_table_is_pruned():
    clock = Clock()
    lim = srv.Limits(clock)
    for n in range(1100):
        for _ in range(srv.BACKOFF_FAILS):
            lim.failed(f"10.{n // 250}.{n % 250}.1")
    clock.t += srv.BACKOFF_BAN + 1
    lim.failed("10.9.9.9")
    assert len(lim._banned) < 1100  # noqa: SLF001


def test_a_connection_that_sends_nothing_gives_up_its_slot_after_the_first_bytes_deadline(
    host, monkeypatch
):
    monkeypatch.setattr(srv, "FIRST_BYTES", 0.3)
    s = raw(host)
    assert closed_soon(s, 3.0)  # not the 10 s handshake deadline
    s.close()
    for _ in range(30):
        if host.server.limits._slots == 0:  # noqa: SLF001
            break
        time.sleep(0.1)
    assert host.server.limits._slots == 0  # noqa: SLF001


# ---- L6: the switch is read at every accept ----------------------------------------------------


def test_a_switch_turned_off_mid_run_makes_the_next_accept_refuse_and_stops_the_listener(
    host, monkeypatch
):
    on = {"v": True}
    monkeypatch.setattr(srv.egress, "allowed", lambda module, **k: on["v"])
    live = srv.Server(
        host.vault, port=0, host="127.0.0.1", folder=host.folder, inbox=host.tmp / "inbox2"
    ).start()
    try:
        s = socket.create_connection(("127.0.0.1", live.port), timeout=5)
        time.sleep(0.2)  # on: it waits for a handshake
        assert not closed_soon(s, 0.3)
        s.close()
        on["v"] = False  # Local model only, or `keepfold sync lan off`
        for _ in range(40):
            if live._stop.is_set():  # noqa: SLF001
                break
            time.sleep(0.1)
        assert live._stop.is_set()  # noqa: SLF001  (it stops itself, without any connection)
    finally:
        live.stop()


def test_current_is_none_after_the_listener_stopped_itself_and_it_can_start_again(
    host, monkeypatch
):
    on = {"v": True}
    monkeypatch.setattr(srv.egress, "allowed", lambda module, **k: on["v"])
    monkeypatch.setattr(srv, "_current", None)
    monkeypatch.setattr(srv, "Server", _Fake)
    first = srv.start_if_enabled(host.vault)
    assert srv.current() is first
    first._stop.set()  # noqa: SLF001  (what the accept loop does)
    assert srv.current() is None
    assert srv.start_if_enabled(host.vault) is not first


class _Fake:
    def __init__(self, vault):
        self._stop = threading.Event()

    def start(self):
        return self


def test_serve_forever_refuses_while_the_switch_is_off(host, monkeypatch):
    monkeypatch.setattr(srv.egress, "allowed", lambda module, **k: False)
    monkeypatch.setattr(srv, "Server", lambda *a, **k: pytest.fail("listened"))
    with pytest.raises(VaultError):
        srv.serve_forever(host.vault)


def test_keepfold_sync_serve_exits_with_an_error_while_the_switch_is_off(home, root):
    out = CliRunner().invoke(app, ["sync", "serve", "--vault", str(root)])
    assert out.exit_code != 0
    assert "cannot listen" in out.output or "off" in out.output
