"""Finding the other computers of this vault on the local network: UDP probes on the sync port
number, stdlib only (no mDNS). Discovery is a hint; the handshake (`channel`) decides who is who.
Only runs when `sync.lan.discover` is on.

    probe   KFDISC1 | tag (16) | nonce (16)    tag = HMAC(family kid, "kf-disc" | 10-minute bucket)
    answer  KFHERE1 | HMAC(family kid, "kf-here" | nonce) (16) | tcp port (2, big endian)
    pair    KFPAIR1 | nonce (16)               from a new computer: it holds no list, so no tag
    answer  KFPAIRH | nonce (16) | tcp port (2) | device label (15 chars, `dk.label`, which every
            relay shows anyway)

Nothing on the wire names a device or the vault to someone who does not hold the vault's device
list: the family kid (the first device's id) is the HMAC key. A probe is answered by unicast, only
for an address the address gate lets in, and a pair probe only while a pairing window is open."""

from __future__ import annotations

import contextlib
import hmac
import ipaddress
import os
import socket
import threading
import time
from hashlib import sha256

from keepfold import devicekeys as dk
from keepfold import egress
from keepfold.vault import Vault

from . import server as srv

MODULE = "sync/lan/discover.py"
PROBE, HERE, PAIR, PAIR_HERE = b"KFDISC1", b"KFHERE1", b"KFPAIR1", b"KFPAIRH"
BUCKET = 600  # seconds a probe tag stays valid; the current and the previous one are accepted
TIMEOUT = 1.5  # seconds a probe waits for answers
MAX_ANSWERS_PER_SECOND = 20
_LABEL_LEN = len("device-") + 8


def family(vault: Vault) -> str:
    """The kid of the device list's first record: the same on every device of the vault."""
    return dk.devices(vault)[0]["kid"]


# ---- packets -----------------------------------------------------------------------------------


def _mac(fam: str, *parts: bytes) -> bytes:
    return hmac.new(fam.encode(), b"".join(parts), sha256).digest()[:16]


def _bucket(now: float) -> bytes:
    return int(now // BUCKET).to_bytes(8, "big")


def probe_packet(fam: str, nonce: bytes, now: float) -> bytes:
    return PROBE + _mac(fam, b"kf-disc", _bucket(now)) + nonce


def probe_nonce(fam: str, packet: bytes, now: float) -> bytes | None:
    """The nonce of a valid probe (made in this or the previous bucket), else None."""
    if len(packet) != len(PROBE) + 32 or not packet.startswith(PROBE):
        return None
    tag, nonce = packet[7:23], packet[23:]
    good = (_mac(fam, b"kf-disc", _bucket(now - k * BUCKET)) for k in (0, 1))
    return nonce if any(hmac.compare_digest(tag, g) for g in good) else None


def answer_packet(fam: str, nonce: bytes, port: int) -> bytes:
    return HERE + _mac(fam, b"kf-here", nonce) + port.to_bytes(2, "big")


def answer_port(fam: str, nonce: bytes, packet: bytes) -> int | None:
    if len(packet) != len(HERE) + 18 or not packet.startswith(HERE):
        return None
    if not hmac.compare_digest(packet[7:23], _mac(fam, b"kf-here", nonce)):
        return None
    return int.from_bytes(packet[23:], "big")


def pair_answer(nonce: bytes, port: int, label: str) -> bytes:
    return PAIR_HERE + nonce + port.to_bytes(2, "big") + label.encode("ascii")


def pair_answer_parts(nonce: bytes, packet: bytes) -> tuple[int, str] | None:
    if len(packet) != len(PAIR_HERE) + 16 + 2 + _LABEL_LEN or not packet.startswith(PAIR_HERE):
        return None
    if packet[7:23] != nonce:
        return None
    try:
        return int.from_bytes(packet[23:25], "big"), packet[25:].decode("ascii")
    except UnicodeDecodeError:
        return None


# ---- asking ------------------------------------------------------------------------------------


def _ip(text: str):
    try:
        return ipaddress.ip_address(text.split("%", 1)[0])  # drop an IPv6 zone id
    except ValueError:
        return None


def local_ips() -> frozenset:
    """The addresses this PC's hostname resolves to (one lookup per pass)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        return frozenset()
    return frozenset(ip for i in infos if (ip := _ip(str(i[4][0]))) is not None)


def is_own(host: str, port: int, own_port: int, local: frozenset) -> bool:
    """True for this computer's own listener: a loopback or local interface address on our port.
    Checked before connecting, so a probe or a remembered address that leads back here costs no
    handshake. Only literal addresses are matched; a name is left to the handshake."""
    ip = _ip(host)
    return ip is not None and port == own_port and (ip.is_loopback or ip in local)


def broadcast_targets() -> list[str]:
    """255.255.255.255 and, for each private address of this PC, its /24 directed broadcast.
    shortcut: assumes a /24 network, enough for homes and hostels; upgrade with the real mask."""
    found = ["255.255.255.255"]
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return found
    for info in infos:
        ip = str(info[4][0])
        if egress.is_private(ip) and not ip.startswith("127."):
            found.append(ip.rsplit(".", 1)[0] + ".255")
    return list(dict.fromkeys(found))


def _ask(make, parse, port: int, targets, timeout: float):
    """Send `make(nonce)` to every target and collect `parse(nonce, data)` results (not None)
    from answers inside the gate until `timeout`: a list of (host, result)."""
    cfg = srv.settings()
    nonce = os.urandom(16)
    out: list = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        for target in targets if targets is not None else broadcast_targets():
            try:
                sock.sendto(make(nonce), (target, port))
            except OSError:
                continue  # an interface without a broadcast route
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data, (host, _) = sock.recvfrom(512)
            except TimeoutError, OSError:
                break
            got = parse(nonce, data)
            if got is not None and srv.address_ok(host, cfg):
                out.append((host, got))
    return out


def find(
    vault: Vault, port: int, *, targets=None, timeout: float = TIMEOUT
) -> list[tuple[str, int]]:
    """(address, tcp port) of every computer of this vault that answered a probe; may include
    this PC when it listens too (the handshake shows whose it is)."""
    fam = family(vault)
    found = _ask(
        lambda n: probe_packet(fam, n, time.time()),
        lambda n, data: answer_port(fam, n, data),
        port,
        targets,
        timeout,
    )
    return list(dict.fromkeys((host, p) for host, p in found))


def find_pair_windows(
    port: int, *, targets=None, timeout: float = TIMEOUT
) -> list[tuple[str, int, str]]:
    """(address, tcp port, device label) of every computer with an open pairing window."""
    found = _ask(lambda n: PAIR + n, pair_answer_parts, port, targets, timeout)
    return list(dict.fromkeys((host, p, label) for host, (p, label) in found))


# ---- answering ---------------------------------------------------------------------------------


class Responder:
    """Answers probes for `server` on its UDP port (the same number as its TCP port). Not
    started when the port is taken: discovery is a convenience, never a reason to fail."""

    def __init__(self, server: srv.Server, *, bind: str = "0.0.0.0", pair_only: bool = False):
        self.server, self._bind, self._pair_only = server, bind, pair_only
        self._fam = family(server.vault)
        self._label = dk.label(server.me)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._second, self._count = 0, 0

    def start(self) -> Responder:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self._bind, self.server.port))
        except OSError:
            sock.close()
            return self
        sock.settimeout(0.5)
        self._sock = sock
        threading.Thread(target=self._loop, daemon=True, name="keepfold-lan-discover").start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                data, (host, port) = self._sock.recvfrom(512)
            except TimeoutError:
                continue
            except OSError:
                return
            reply = self._reply(data, host)
            if reply is not None and self._room():
                with contextlib.suppress(OSError):
                    self._sock.sendto(reply, (host, port))

    def _room(self) -> bool:
        """At most MAX_ANSWERS_PER_SECOND answers a second, so a flood gets no amplification."""
        now = int(time.monotonic())
        if now != self._second:
            self._second, self._count = now, 0
        self._count += 1
        return self._count <= MAX_ANSWERS_PER_SECOND

    def _reply(self, data: bytes, host: str) -> bytes | None:
        cfg, port = self.server.cfg, self.server.port
        if data.startswith(PAIR) and len(data) == len(PAIR) + 16:
            window = self.server.limits.window_open() and srv.address_ok(host, cfg, pairing=True)
            return pair_answer(data[7:], port, self._label) if window else None
        if self._pair_only:
            return None
        if srv.address_ok(host, cfg) and (nonce := probe_nonce(self._fam, data, time.time())):
            return answer_packet(self._fam, nonce, port)
        return None
