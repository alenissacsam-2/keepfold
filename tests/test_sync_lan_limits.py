"""P2b: the LAN listener's gate and limits, and the pair-guest verbs over real sockets on 127.0.0.1
(port 0, the bound port read back). One device (B) is enrolled in a temp home that is active for
the whole test; the guest is a new device whose key was made beforehand. No real ~/.keepfold, no
fixed port. Verbs between two enrolled devices run in tests/test_sync_lan_two_process.py."""

import hashlib
import json
import os
import socket
import time
from types import SimpleNamespace

import pytest
from test_devicekeys import Device

from keepfold import devicekeys as dk
from keepfold.sync import relay
from keepfold.sync.lan import channel, client, discover
from keepfold.sync.lan import server as srv
from keepfold.vault import Vault

ON = srv.Settings(listen=True, overlay=True, allow=(srv.ipaddress.ip_network("203.0.113.0/24"),))
OFF = srv.Settings()


# ---- the address gate --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.3.4", "169.254.1.1", "::1", "fe80::1%12",
     "fd00::5", "::ffff:192.168.0.9"],
)  # fmt: skip
def test_private_addresses_pass_the_gate(host):
    assert srv.address_ok(host, OFF)


@pytest.mark.parametrize(
    "host",
    ["8.8.8.8", "2001:4860:4860::8888", "100.101.102.103", "203.0.113.1",
     "example.com", "", "::ffff:8.8.8.8", "64:ff9b::808:808"],
)  # fmt: skip
def test_public_and_overlay_addresses_are_refused_unless_switched_on(host):
    assert not srv.address_ok(host, OFF)


def test_the_overlay_and_allow_ranges_open_only_with_their_switch():
    assert srv.address_ok("100.101.102.103", ON) and srv.address_ok("fd7a:115c:a1e0::1", ON)
    assert srv.address_ok("203.0.113.9", ON)
    assert not srv.address_ok("100.101.102.103", srv.Settings(allow=ON.allow))
    assert not srv.address_ok("8.8.8.8", ON)


def test_pairing_never_uses_the_overlay_unless_pair_overlay_is_also_set():
    assert srv.address_ok("192.168.1.2", ON, pairing=True)
    assert not srv.address_ok("100.101.102.103", ON, pairing=True)
    assert not srv.address_ok("203.0.113.9", ON, pairing=True)  # `allow` is not for pairing either
    both = srv.Settings(overlay=True, pair_overlay=True)
    assert srv.address_ok("100.101.102.103", both, pairing=True)
    assert not srv.address_ok("100.101.102.103", srv.Settings(pair_overlay=True), pairing=True)


def test_every_switch_is_off_by_default_and_a_bad_value_changes_nothing(monkeypatch):
    monkeypatch.setattr(srv.taint, "config", dict)
    assert srv.settings() == srv.Settings() and not srv.settings().listen
    monkeypatch.setattr(
        srv.taint,
        "config",
        lambda: {"sync": {"lan": {"listen": "yes", "port": 99999, "allow": ["x", "10.1.0.0/16"]}}},
    )
    got = srv.settings()
    assert got.listen is False and got.port == srv.DEFAULT_PORT
    assert [str(n) for n in got.allow] == ["10.1.0.0/16"]


def test_a_connection_to_a_public_address_is_refused_before_any_socket(monkeypatch):
    made = []
    monkeypatch.setattr(socket, "socket", lambda *a, **k: made.append(a) or pytest.fail("socket"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, **k: [(2, 1, 6, "", ("8.8.8.8", p))])
    with pytest.raises(PermissionError):
        client.connect("typed.example", 47616, OFF)
    monkeypatch.setattr(  # one bad address among good ones refuses the name
        socket,
        "getaddrinfo",
        lambda h, p, **k: [(2, 1, 6, "", ("192.168.1.2", p)), (2, 1, 6, "", ("1.1.1.1", p))],
    )
    with pytest.raises(PermissionError):
        client.connect("typed.example", 47616, OFF)
    assert not made


@pytest.mark.parametrize(
    ("text", "want"),
    [("laptop", ("laptop", 7)), ("1.2.3.4:99", ("1.2.3.4", 99)), ("[::1]:5", ("::1", 5)),
     ("fe80::1", ("fe80::1", 7))],
)  # fmt: skip
def test_peer_addresses_parse(text, want):
    assert client.parse_hostport(text, 7) == want


@pytest.mark.parametrize("text", ["", "a:b", "x:0", "x:70000", "[::1", "a/b"])
def test_a_bad_peer_address_is_refused(text):
    with pytest.raises(Exception, match="address"):
        client.parse_hostport(text, 7)


# ---- limits with a fake clock ------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_ten_failed_handshakes_in_ten_minutes_ban_the_address_for_ten_minutes():
    clock = Clock()
    lim = srv.Limits(clock)
    for _ in range(9):
        lim.failed("192.168.0.9")
        clock.t += 1
    assert not lim.blocked("192.168.0.9")
    lim.failed("192.168.0.9")
    assert lim.blocked("192.168.0.9") and not lim.blocked("192.168.0.10")
    clock.t += srv.BACKOFF_BAN - 1
    assert lim.blocked("192.168.0.9")
    clock.t += 2
    assert not lim.blocked("192.168.0.9")


def test_failures_spread_over_more_than_ten_minutes_do_not_ban():
    clock = Clock()
    lim = srv.Limits(clock)
    for _ in range(30):
        lim.failed("10.0.0.2")
        clock.t += 100
    assert not lim.blocked("10.0.0.2")


def test_at_most_four_sessions_at_once():
    lim = srv.Limits()
    assert [lim.take_slot() for _ in range(5)] == [True] * 4 + [False]
    lim.free_slot()
    assert lim.take_slot()


def test_guests_get_one_attempt_in_three_seconds_one_at_a_time_and_twenty_a_window():
    clock = Clock()
    lim = srv.Limits(clock)
    assert not lim.window_open()
    lim.open_window(600)
    assert lim.window_open()
    assert lim.guest_begin() and not lim.guest_begin()  # busy, and too soon
    lim.guest_end()
    assert not lim.guest_begin()  # still inside the 3 s gap
    for _ in range(19):
        clock.t += srv.GUEST_GAP
        assert lim.guest_begin()
        lim.guest_end()
    clock.t += srv.GUEST_GAP
    assert not lim.guest_begin()  # the 21st
    lim.open_window(600)  # a new window starts the count again
    assert lim.guest_begin()
    clock.t += 601
    assert not lim.window_open()


# ---- discovery packets -------------------------------------------------------------------------


def test_a_probe_is_valid_in_its_bucket_and_the_next_and_for_its_family_only():
    nonce = b"n" * 16
    pkt = discover.probe_packet("a" * 16, nonce, 5000.0)
    assert discover.probe_nonce("a" * 16, pkt, 5000.0) == nonce
    assert discover.probe_nonce("a" * 16, pkt, 5000.0 + discover.BUCKET) == nonce
    assert discover.probe_nonce("a" * 16, pkt, 5000.0 + 2 * discover.BUCKET) is None
    assert discover.probe_nonce("b" * 16, pkt, 5000.0) is None
    assert discover.probe_nonce("a" * 16, pkt[:-1], 5000.0) is None
    assert b"a" * 16 not in pkt  # the family kid is the key, never on the wire


def test_an_answer_needs_the_nonce_it_answers_and_the_family():
    ans = discover.answer_packet("a" * 16, b"n" * 16, 4321)
    assert discover.answer_port("a" * 16, b"n" * 16, ans) == 4321
    assert discover.answer_port("a" * 16, b"m" * 16, ans) is None
    assert discover.answer_port("b" * 16, b"n" * 16, ans) is None
    pair = discover.pair_answer(b"n" * 16, 77, "device-0123abcd")
    assert discover.pair_answer_parts(b"n" * 16, pair) == (77, "device-0123abcd")
    assert discover.pair_answer_parts(b"m" * 16, pair) is None


# ---- a listener on 127.0.0.1 -------------------------------------------------------------------


@pytest.fixture
def host(tmp_path):
    """Device B listens (its home stays active); `guest` is a new device with a key and a pending
    entry made beforehand."""
    dev_b, dev_c = Device(tmp_path / "homeB"), Device(tmp_path / "homeC")
    vault = Vault(tmp_path / "vaultB")
    (tmp_path / "vaultB").mkdir()
    folder = tmp_path / "relayB"
    with dev_b.on():
        dk.enrol(vault, "Laptop")
        relay.publish_list(folder, dk.list_records(vault))
    with dev_c.on():
        key = dk.own_sign_key()
        entry = dk.my_entry("Phone")
        pending = json.dumps({"v": 1, "entry": entry}).encode()
    guest = SimpleNamespace(key=key, kid=entry["kid"], pending=pending)
    with dev_b.on():
        server = srv.Server(
            vault, port=0, host="127.0.0.1", folder=folder, inbox=tmp_path / "inbox"
        ).start()
        try:
            yield SimpleNamespace(
                server=server, vault=vault, folder=folder, guest=guest, tmp=tmp_path
            )
        finally:
            server.stop()


def raw(host, data=b""):
    s = socket.create_connection(("127.0.0.1", host.server.port), timeout=5)
    if data:
        s.sendall(data)
    return s


def closed_soon(s, seconds=3.0):
    s.settimeout(seconds)
    try:
        return s.recv(1) == b""
    except ConnectionResetError:  # closed with bytes unread: Windows resets
        return True
    except TimeoutError, OSError:
        return False


def test_a_fifth_session_is_closed_at_once(host):
    held = [raw(host) for _ in range(srv.MAX_SESSIONS)]  # each waits in the handshake
    time.sleep(0.3)
    fifth = raw(host)
    assert closed_soon(fifth)
    for s in [*held, fifth]:
        s.close()


def test_ten_failed_handshakes_ban_the_address_and_it_is_closed_unread(host):
    for _ in range(srv.BACKOFF_FAILS):
        s = raw(host, b"GET / HTTP/1.1\r\n" + b"x" * 40)
        assert closed_soon(s)
        s.close()
    for _ in range(50):
        if host.server.limits.blocked("127.0.0.1"):
            break
        time.sleep(0.1)
    assert host.server.limits.blocked("127.0.0.1")
    late = raw(host)  # no bytes sent: a handshake would wait 10 s, a ban closes now
    assert closed_soon(late, 2.0)
    late.close()


def test_a_guest_is_refused_while_no_pairing_window_is_open(host):
    g = host.guest
    with pytest.raises(channel.ChannelError):
        client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)
    assert not list(host.folder.glob("pending/*"))


def test_a_guest_in_an_open_window_leaves_its_pending_entry_and_nothing_else(host):
    g = host.guest
    host.server.open_pair_window()
    client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)
    assert (host.folder / "pending" / f"{g.kid}.json").read_bytes() == g.pending
    assert sorted(p.name for p in host.folder.rglob("*") if p.is_file()) == sorted(
        ["devices.json", f"{g.kid}.json"]
    )
    assert g.kid in host.server.guest_codes


def test_a_guest_sees_the_list_and_its_own_snapshot_only(host):
    g = host.guest
    own = host.folder / g.kid
    other = host.folder / ("a" * 16)
    for folder in (own, other):
        folder.mkdir()
        (folder / "snapshot.age").write_bytes(b"sealed")
        (folder / "snapshot.sig").write_bytes(b"{}")
        (folder / "1.bundle").write_bytes(b"bundle")
        (folder / "acks.json").write_bytes(b"{}")
    host.server.open_pair_window()
    link = client._guest_link("127.0.0.1", host.server.port, g.key)  # noqa: SLF001
    try:
        assert sorted(link.manifest()) == sorted(
            ["devices.json", f"{g.kid}/snapshot.age", f"{g.kid}/snapshot.sig"]
        )
        assert not link.fetch(
            "aaaaaaaaaaaaaaaa/1.bundle", 6, hashlib.sha256(b"bundle").hexdigest(), host.tmp / "x"
        )
        assert not link.fetch(
            f"{g.kid}/1.bundle", 6, hashlib.sha256(b"bundle").hexdigest(), host.tmp / "x"
        )
        assert not (host.tmp / "x" / "aaaaaaaaaaaaaaaa").exists()
    finally:
        link.ch.close()


def test_a_guest_may_put_only_its_own_small_pending_entry(host):
    g = host.guest
    host.server.open_pair_window()
    link = client._guest_link("127.0.0.1", host.server.port, g.key)  # noqa: SLF001
    try:
        data = b"x" * 10
        digest = hashlib.sha256(data).hexdigest()
        assert not link.put(f"{relay.PENDING_DIR}/{'b' * 16}.json", 10, digest, [data])
        assert not link.put("devices.json", 10, digest, [data])
        assert not link.put(f"{g.kid}/1.bundle", 10, digest, [data])
        big = b"x" * (srv.PENDING_PUT_MAX + 1)
        assert not link.put(
            f"pending/{g.kid}.json", len(big), hashlib.sha256(big).hexdigest(), [big]
        )
        assert not link.put(f"pending/{g.kid}.json", 10, "0" * 64, [data])  # wrong sha256
    finally:
        link.ch.close()
    assert (
        not list((host.folder / "pending").glob("*"))
        if (host.folder / "pending").exists()
        else True
    )


def test_a_second_guest_attempt_within_three_seconds_is_refused(host):
    g = host.guest
    host.server.open_pair_window()
    client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)
    with pytest.raises(channel.ChannelError):
        client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)


def test_a_snapshot_fetch_resumes_from_a_part_file(host):
    g = host.guest
    data = os.urandom(3 << 20)
    own = host.folder / g.kid
    own.mkdir()
    (own / "snapshot.age").write_bytes(data)
    (own / "snapshot.sig").write_bytes(b"{}")
    dest = host.tmp / "dest"
    (dest / g.kid).mkdir(parents=True)
    (dest / g.kid / "snapshot.age.part").write_bytes(data[: 1 << 20])  # an earlier cut-off visit
    host.server.open_pair_window()
    got = client.guest_fetch("127.0.0.1", host.server.port, g.key, dest)
    assert f"{g.kid}/snapshot.age" in got
    assert (dest / g.kid / "snapshot.age").read_bytes() == data
    assert not (dest / g.kid / "snapshot.age.part").exists()


def test_a_damaged_part_file_is_dropped_not_kept(host):
    g = host.guest
    data = os.urandom(1 << 20)
    own = host.folder / g.kid
    own.mkdir()
    (own / "snapshot.age").write_bytes(data)
    (own / "snapshot.sig").write_bytes(b"{}")
    dest = host.tmp / "dest"
    (dest / g.kid).mkdir(parents=True)
    (dest / g.kid / "snapshot.age.part").write_bytes(b"not the start of it")
    host.server.open_pair_window()
    assert f"{g.kid}/snapshot.age" not in client.guest_fetch(
        "127.0.0.1", host.server.port, g.key, dest
    )
    assert not (dest / g.kid / "snapshot.age").exists()
    assert not (dest / g.kid / "snapshot.age.part").exists()  # the next visit starts clean


def test_both_screens_show_the_same_session_code(host):
    g = host.guest
    host.server.open_pair_window()
    shown = client.guest_request("127.0.0.1", host.server.port, g.key, g.pending)
    assert len(shown) == 6 and shown.isdigit()
    assert host.server.guest_codes[g.kid] == shown


def test_a_device_reaching_itself_is_skipped_as_a_reflection(host):
    addr = f"127.0.0.1:{host.server.port}"
    assert client.sync_peers(host.vault, folder=host.folder, addrs=[addr]) == []


def test_a_reflection_the_address_check_misses_is_still_no_line(host, monkeypatch):
    # with the address check off, the channel's "self" code is what keeps the report quiet
    monkeypatch.setattr(discover, "is_own", lambda *_: False)
    addr = f"127.0.0.1:{host.server.port}"
    assert client.sync_peers(host.vault, folder=host.folder, addrs=[addr]) == []


def test_is_own_matches_loopback_and_local_addresses_on_our_port_only():
    local = frozenset({discover._ip("10.0.0.5")})
    assert discover.is_own("127.0.0.1", 7, 7, frozenset())
    assert discover.is_own("10.0.0.5", 7, 7, local)
    assert not discover.is_own("10.0.0.5", 8, 7, local)  # another port: not our listener
    assert not discover.is_own("10.0.0.6", 7, 7, local)  # another computer
    assert not discover.is_own("example.test", 7, 7, local)  # a name: left to the handshake


def test_unenrolled_or_unconfigured_clients_report_nothing(tmp_path):
    dev = Device(tmp_path / "home")
    (tmp_path / "v").mkdir()
    with dev.on():
        assert client.sync_peers(Vault(tmp_path / "v"), addrs=["127.0.0.1:1"]) == []


def test_a_peer_that_is_not_there_is_a_line_not_an_error(host, tmp_path):
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    port = dead.getsockname()[1]
    dead.close()
    lines = client.sync_peers(host.vault, folder=host.folder, addrs=[f"127.0.0.1:{port}"])
    assert len(lines) == 1 and "could not be reached" in lines[0]


# ---- discovery over loopback UDP ---------------------------------------------------------------


def test_a_listener_answers_a_probe_of_its_own_vault_and_a_pair_probe_only_in_a_window(host):
    responder = discover.Responder(host.server, bind="127.0.0.1").start()
    try:
        port = host.server.port
        found = discover.find(host.vault, port, targets=["127.0.0.1"], timeout=1.0)
        assert found == [("127.0.0.1", port)]
        assert discover.find_pair_windows(port, targets=["127.0.0.1"], timeout=0.5) == []
        host.server.open_pair_window()
        windows = discover.find_pair_windows(port, targets=["127.0.0.1"], timeout=1.0)
        assert windows == [("127.0.0.1", port, dk.label(host.server.me))]
    finally:
        responder.stop()


def test_a_listener_ignores_a_probe_of_another_family(host):
    responder = discover.Responder(host.server, bind="127.0.0.1").start()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.7)
        s.sendto(
            discover.probe_packet("f" * 16, b"n" * 16, time.time()), ("127.0.0.1", host.server.port)
        )
        with pytest.raises(TimeoutError):
            s.recvfrom(100)
        s.close()
    finally:
        responder.stop()
