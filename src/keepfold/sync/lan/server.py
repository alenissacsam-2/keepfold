"""The LAN listener: the other computers of this vault connect, prove with their device key that
they are on its device list (`channel`), and exchange relay files. Off until `sync.lan.listen` is
true. The listener holds no keys of its own and serves the local relay folder only: what a peer
sends lands in a per-session inbox and reaches the relay through `mirror.merge`, the one place
that decides what may be copied where.

Verbs, after the handshake (JSON request frames, bodies in frames of at most 1 MiB):
    LIST                  {"ok", "files": [[path, size, sha256], ...]}  allowed relay paths only
    GET path offset       {"ok", "n"} then n bytes (resume from `offset`)
    PUT path n sha256     {"ok"}, n bytes from the peer, {"ok"} once size and sha256 match
    DONE                  merge the inbox into the relay, answer counts, schedule a round later
A pair guest (mode 1, only while the pairing window is open) may LIST/GET `devices.json` (until
the list carries it, only this computer's own entry, `_blind_list`) and its
own `<kid>/snapshot.*`, and PUT `pending/<its kid>.json` (16 KiB) and nothing else.

The first reply frame is the initiator's only confirmation: a refusal (a device not on the list, a
full house, a rate limit, a guest with no window) is a closed socket and nothing more.

Address gate: before a byte is read, and again before a connection is made (`client`), the peer
address must be in the private ranges, in `sync.lan.allow`, or in an overlay range when
`sync.lan.overlay` is on. Limits: 4 sessions, a handshake deadline (and 2 s for its first bytes),
an idle deadline, 2 GiB a session, a backoff per address (per /64 for IPv6) after repeated failed
handshakes, and guest rate limits (a guest session ends with its pairing window, after 2 minutes
or 12 requests). A listener that was started while `sync.lan.listen` was on stops itself when the
switch (or Local model only) turns it off."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import threading
import time
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from keepfold import devicekeys as dk
from keepfold import egress, taint
from keepfold.vault import Vault, VaultError, invalid

from .. import engine, mirror, pairing, relay
from . import channel
from .channel import ChannelError

log = logging.getLogger(__name__)

MODULE = "sync/lan/server.py"
DEFAULT_PORT = 47616
OVERLAY = tuple(ipaddress.ip_network(n) for n in ("100.64.0.0/10", "fd7a:115c:a1e0::/48"))
MAX_SESSIONS = 4
SESSION_BYTES = 2 << 30  # bytes one session may move, both ways
BODY_CHUNK = 1 << 20
REQUEST_MAX = 1 << 16  # a request frame is a few hundred bytes; a bigger one is not a request
BACKOFF_FAILS = 10  # failed handshakes from one address ...
BACKOFF_WINDOW = 600.0  # ... within this many seconds ...
BACKOFF_BAN = 600.0  # ... and the address is refused for this long
GUEST_GAP = 3.0  # seconds between two pair-guest attempts
GUEST_MAX = 20  # pair-guest attempts in one window
GUEST_SESSION = 120.0  # seconds one guest session may last (a guest needs seconds)
GUEST_REQUESTS = 12  # requests one guest session may make (LIST, 3 GETs, PUT, DONE, a resume)
FIRST_BYTES = 2.0  # seconds a new connection has to send the first bytes of its handshake
PENDING_PUT_MAX = 16 << 10
PAIR_WINDOW = 600.0  # seconds a pairing window stays open
INBOX_TTL = 3600.0  # an inbox left by a dropped session is deleted after an hour
ROUND_DELAY = 5.0  # seconds after a DONE until this device runs its own round
_SHA = re.compile(r"[0-9a-f]{64}")


# ---- settings and the address gate --------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """`sync.lan` of config.yaml; every switch is off until the person sets it."""

    listen: bool = False
    port: int = DEFAULT_PORT
    discover: bool = False
    overlay: bool = False
    allow: tuple = ()
    pair_overlay: bool = False


def settings() -> Settings:
    sync = taint.config().get("sync")
    lan = sync.get("lan") if isinstance(sync, dict) else None
    lan = lan if isinstance(lan, dict) else {}
    port = lan.get("port")
    allow = lan.get("allow")
    nets = []
    for text in allow if isinstance(allow, list) else []:
        try:
            nets.append(ipaddress.ip_network(str(text), strict=False))
        except ValueError:
            continue  # a mistyped range allows nothing
    return Settings(
        listen=lan.get("listen") is True,
        port=port if type(port) is int and 0 < port < 65536 else DEFAULT_PORT,
        discover=lan.get("discover") is True,
        overlay=lan.get("overlay") is True,
        allow=tuple(nets),
        pair_overlay=lan.get("pair_overlay") is True,
    )


def parse_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address literal `host` (a scope id and brackets dropped, a v4-mapped v6 as v4)."""
    try:
        ip = ipaddress.ip_address(host.split("%")[0].strip("[]"))
    except ValueError:
        return None
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


def address_ok(host: str, cfg: Settings, *, pairing: bool = False) -> bool:
    """May this address talk to us (or may we talk to it)? Private ranges always; `allow` ranges
    and the overlay ranges only when switched on. Pairing is stricter: private ranges, and the
    overlay only when both `overlay` and `pair_overlay` are on."""
    ip = parse_address(host)
    if ip is None:
        return False
    if egress.is_private(str(ip)):
        return True
    if pairing:
        return cfg.overlay and cfg.pair_overlay and any(ip in n for n in OVERLAY)
    return any(ip in n for n in (*cfg.allow, *(OVERLAY if cfg.overlay else ())))


def net_key(host: str) -> str:
    """What the backoff counts `host` as: its address (IPv4), or its /64 (IPv6), since one network
    hands out any number of IPv6 addresses."""
    ip = parse_address(host)
    if ip is None:
        return host
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


# ---- wire helpers (the client uses them too) -----------------------------------------------------


def send_json(ch: channel.Channel, **doc) -> None:
    ch.send(json.dumps(doc, separators=(",", ":")).encode())


def recv_json(ch: channel.Channel, limit: int = REQUEST_MAX) -> dict:
    """The next frame as a JSON object; anything else closes the channel."""
    raw = ch.recv()
    try:
        doc = json.loads(raw) if len(raw) <= limit else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        ch.close()
        raise ChannelError("handshake")
    return doc


def size_cap(name: mirror.Name) -> int:
    """The most bytes one file of this kind may have."""
    return {
        "list": relay.LIST_MAX,
        "bundle": relay.BUNDLE_MAX,
        "age": mirror.SNAPSHOT_MAX,
    }.get(name.kind, relay.SMALL_MAX)


class Budget:
    """Bytes a session may still move; spending past it closes the session."""

    def __init__(self, left: int = SESSION_BYTES):
        self.left = left

    def spend(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise ChannelError("too_big")


def session_code(ch: channel.Channel) -> str:
    """The 6-digit pairing code of this session, from the handshake transcript (`Channel.sas`),
    never `devicekeys.pairing_code`: it must be bound to the session."""
    return ch.sas()


# ---- limits --------------------------------------------------------------------------------------


class Limits:
    """Session slots, the per-network backoff and the pairing window with its guest limits. One
    lock; `clock` is replaced in tests."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._slots = 0
        self._fails: dict[str, list[float]] = {}
        self._banned: dict[str, float] = {}
        self._window_end = 0.0
        self._guests = 0
        self._guest_at = -GUEST_GAP
        self._guest_busy = False
        self._epoch = 0  # +1 whenever a window opens or closes: a guest session belongs to one
        self._guest_tok = 0
        self._guest_until = 0.0
        self._guest_reqs = 0

    def take_slot(self) -> bool:
        with self._lock:
            if self._slots >= MAX_SESSIONS:
                return False
            self._slots += 1
            return True

    def free_slot(self) -> None:
        with self._lock:
            self._slots = max(0, self._slots - 1)

    def blocked(self, host: str) -> bool:
        host = net_key(host)
        with self._lock:
            return self._banned.get(host, 0.0) > self._clock()

    def failed(self, host: str) -> None:
        """A handshake from `host` (its /64 for IPv6) did not succeed."""
        host, now = net_key(host), self._clock()
        with self._lock:
            recent = [t for t in self._fails.get(host, []) if now - t < BACKOFF_WINDOW] + [now]
            self._fails[host] = recent
            if len(recent) >= BACKOFF_FAILS:
                self._banned[host] = now + BACKOFF_BAN
                self._fails.pop(host)
            if len(self._fails) > 1024:  # a scan from many addresses must not grow this forever
                self._fails = {h: ts for h, ts in self._fails.items() if now - ts[-1] < 60}
            if len(self._banned) > 1024:
                self._banned = {h: end for h, end in self._banned.items() if end > now}

    def open_window(self, seconds: float = PAIR_WINDOW) -> None:
        with self._lock:
            self._window_end = self._clock() + seconds
            self._guests = 0
            self._new_epoch()

    def close_window(self) -> None:
        with self._lock:
            self._window_end = 0.0
            self._new_epoch()

    def _new_epoch(self) -> None:
        """A guest session ends with its window: its slot frees now, its next request is refused."""
        self._epoch += 1
        self._guest_busy = False

    def window_open(self) -> bool:
        with self._lock:
            return self._window_end > self._clock()

    def window_left(self) -> float:
        """Seconds the pairing window stays open (0 when it is shut)."""
        with self._lock:
            return max(0.0, self._window_end - self._clock())

    def guest_begin(self) -> int:
        """A guest finished its handshake: one at a time, one attempt in 3 s, 20 per window. The
        session's token (truthy), or 0 when refused; the session passes it to `guest_request` and
        `guest_end`. It lasts at most `GUEST_SESSION` seconds, the window and `GUEST_REQUESTS`."""
        now = self._clock()
        with self._lock:
            if self._guest_busy or now - self._guest_at < GUEST_GAP or self._guests >= GUEST_MAX:
                return 0
            self._guest_busy, self._guest_at = True, now
            self._guests += 1
            self._guest_tok = self._epoch + 1
            self._guest_until = now + min(GUEST_SESSION, max(0.0, self._window_end - now))
            self._guest_reqs = 0
            return self._guest_tok

    def guest_request(self, token: int) -> bool:
        """May the guest session `token` make another request? Not after its window closed (or was
        reopened), its deadline or its request cap."""
        now = self._clock()
        with self._lock:
            self._guest_reqs += 1
            return (
                token == self._guest_tok == self._epoch + 1
                and now < self._guest_until
                and now < self._window_end
                and self._guest_reqs <= GUEST_REQUESTS
            )

    def guest_end(self, token: int = 0) -> None:
        """The guest session is over (every way out). A session whose window already ended does not
        free the slot of the next window's guest."""
        with self._lock:
            if token in (0, self._guest_tok):
                self._guest_busy = False


# ---- a debounced round after a DONE --------------------------------------------------------------

_timers: dict[str, threading.Timer] = {}
_timers_lock = threading.Lock()


def schedule_round(vault: Vault, folder: Path) -> None:
    """Run this device's own round in `ROUND_DELAY` seconds; a DONE while one is waiting adds
    nothing. Tests replace this function."""
    key = str(folder)
    with _timers_lock:
        if key in _timers:
            return
        timer = threading.Timer(ROUND_DELAY, _fire, (vault, folder))
        timer.daemon = True
        _timers[key] = timer
        timer.start()


def _fire(vault: Vault, folder: Path) -> None:
    with _timers_lock:
        _timers.pop(str(folder), None)
    try:
        engine.sync_now(vault, folder)
    except Exception as e:  # a failed round is the next round's to retry; never a dead thread
        log.warning("lan: the round after a peer's visit failed (%s)", getattr(e, "code", type(e)))


# ---- one session ---------------------------------------------------------------------------------


class Session:
    """The verbs for one authenticated channel. `guest` is the guest's kid for a mode 1 session."""

    def __init__(self, ch: channel.Channel, srv: Server, inbox: Path, token: int = 0):
        self.ch, self.srv, self.dir, self.token = ch, srv, inbox, token
        self.guest = ch.peer_kid if ch.mode == channel.GUEST else None
        self.budget = Budget()

    def run(self) -> None:
        try:
            while self._one():
                pass
        except ChannelError, OSError:
            pass
        finally:
            self.ch.close()
            shutil.rmtree(self.dir, ignore_errors=True)

    def _one(self) -> bool:
        req = recv_json(self.ch)
        if self.guest is not None and not self.srv.limits.guest_request(self.token):
            raise ChannelError("window")  # its window, deadline or request cap is over
        verb = req.get("v")
        if verb == "LIST":
            self._list()
        elif verb == "GET":
            self._get(req)
        elif verb == "PUT":
            self._put(req)
        elif verb == "DONE":
            return self._done()
        else:
            self._no("verb")
            return False
        return True

    def _no(self, why: str) -> None:
        send_json(self.ch, ok=False, e=why)

    def _may_read(self, path: object) -> bool:
        name = mirror.classify(path)
        if name is None:
            return False
        if self.guest is None:
            return True
        return name.kind == "list" or (name.kid == self.guest and name.kind in ("age", "sig"))

    def _may_write(self, path: object, size: int) -> bool:
        name = mirror.classify(path)
        if name is None or size > size_cap(name):
            return False
        if self.guest is None:
            return True
        return path == f"{relay.PENDING_DIR}/{self.guest}.json" and size <= PENDING_PUT_MAX

    def _blind_list(self) -> bytes | None:
        """What `devices.json` is to a guest that is not on the device list yet: this computer's own
        entry and nothing else (the window's opener may be named; the other computers' names, keys
        and times are not for a stranger on the network). None, so the signed list itself, for a
        listed device and for a guest the list now carries (it fetches the list to join)."""
        if self.guest is None:
            return None
        try:
            devs = dk.verify_list(dk.list_records(self.srv.vault))  # the signed names, as before
        except VaultError:
            devs = []
        if any(d["kid"] == self.guest and d["revoked_at"] is None for d in devs):
            return None
        mine = next((d for d in devs if d["kid"] == self.srv.me), None)
        host = {k: mine[k] for k in ("kid", "sign_pub", "seal_pub", "name")} if mine else None
        return json.dumps({"v": 1, "host": host}, sort_keys=True).encode()

    def _list(self) -> None:
        found = mirror.FolderSource(self.srv.folder).files()
        blind = self._blind_list()
        if blind is not None:
            found[relay.LIST_FILE] = (len(blind), sha256(blind).hexdigest())
        rows = [[p, n, h] for p, (n, h) in sorted(found.items()) if self._may_read(p)]
        send_json(self.ch, ok=True, files=rows)

    def _get(self, req: dict) -> None:
        path, offset = req.get("p"), req.get("o", 0)
        if not isinstance(path, str) or type(offset) is not int or offset < 0:
            return self._no("request")
        if not self._may_read(path):
            return self._no("path")
        blind = self._blind_list() if path == relay.LIST_FILE else None
        if blind is not None:
            return self._send_blind(blind, offset)
        return self._send_file(path, offset)

    def _send_blind(self, blind: bytes, offset: int) -> None:
        if offset > len(blind):
            return self._no("range")
        send_json(self.ch, ok=True, n=len(blind) - offset)
        if offset < len(blind):
            self.budget.spend(len(blind) - offset)
            self.ch.send(blind[offset:])
        return None

    def _send_file(self, path: str, offset: int) -> None:
        try:
            f = mirror._open_regular(self.srv.folder.joinpath(*path.split("/")))  # noqa: SLF001
        except VaultError:
            return self._no("missing")
        with f:
            size = os.fstat(f.fileno()).st_size
            if offset > size:
                return self._no("range")
            send_json(self.ch, ok=True, n=size - offset)
            f.seek(offset)
            left = size - offset
            while left:
                chunk = f.read(min(left, BODY_CHUNK))
                if not chunk:  # the file shrank under us
                    raise ChannelError("io")
                self.budget.spend(len(chunk))
                self.ch.send(chunk)
                left -= len(chunk)
        return None

    def _put(self, req: dict) -> None:
        path, size, digest = req.get("p"), req.get("n"), req.get("h")
        valid = isinstance(path, str) and type(size) is int and size >= 0
        if not (valid and isinstance(digest, str) and _SHA.fullmatch(digest)):
            return self._no("request")
        if not self._may_write(path, size):
            return self._no("path")
        send_json(self.ch, ok=True)
        target = self.dir.joinpath(*path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        part, seen, got = target.with_name(target.name + ".part"), sha256(), 0
        with open(part, "wb") as out:
            while got < size:
                chunk = self.ch.recv()
                got += len(chunk)
                if not chunk or got > size:
                    raise ChannelError("frame")
                self.budget.spend(len(chunk))
                seen.update(chunk)
                out.write(chunk)
        if seen.hexdigest() != digest:
            return self._no("hash")
        os.replace(part, target)
        if self.guest is not None:  # its only file: this session is what the approver's code binds
            code = session_code(self.ch)
            self.srv.guest_codes[self.guest] = code
            pairing.lan_bind(self.guest, code, self.ch.peer_sign_pub, self.ch.peer_seal_pub or b"")
        send_json(self.ch, ok=True)
        return None

    def _done(self) -> bool:
        """Merge the inbox into the relay. True when the session goes on: a `busy` merge (this
        device's own round holds the lock) leaves the inbox for the peer to ask again."""
        try:
            got = mirror.merge(
                self.srv.vault,
                mirror.FolderSource(self.dir),
                self.srv.folder,
                me=self.srv.me,
                dst_is_mine=True,
            )
        except VaultError as e:
            self._no(e.code)
            return e.code == "busy"
        if self.guest is None:
            schedule_round(self.srv.vault, self.srv.folder)
        send_json(self.ch, ok=True, copied=got.copied, refused=got.refused)
        return False


# ---- the listener --------------------------------------------------------------------------------


class Server:
    """Listens on `port` (0: any free one, read back from `port`), dual stack when `host` is None.
    `folder` is the local relay (default `sync.folder`); `inbox` the folder for session inboxes."""

    def __init__(
        self,
        vault: Vault,
        *,
        port: int | None = None,
        host: str | None = None,
        folder: Path | None = None,
        inbox: Path | None = None,
        pair_discovery: bool = False,
    ):
        self.vault = vault
        self.me = dk.enrolled_kid(vault)  # a device that is not enrolled has nothing to offer
        self.cfg = settings()
        self.folder = relay.folder_for(vault.root, folder)
        self.inbox = inbox or Path.home() / ".keepfold" / "sync" / "inbox"
        self.host, self.port = host, self.cfg.port if port is None else port
        self.limits = Limits()
        # guest kid -> the code its last pending-entry session shows; `pairing.lan_bind` keeps
        # it (with the proved keys) for `devices approve`, which runs in another process
        self.guest_codes: dict[str, str] = {}
        self.pair_discovery = pair_discovery  # answer new computers' pair probes, nothing else
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._responder = None
        # started with the egress switch on: it is read again at every accept (tests that build a
        # Server with the switch off are not guarded)
        self._guarded = egress.allowed(MODULE)

    def start(self) -> Server:
        self._sock = _listen(self.host, self.port)
        self.port = self._sock.getsockname()[1]
        self._clean_inbox()
        threading.Thread(target=self._accept_loop, daemon=True, name="keepfold-lan").start()
        if self.cfg.discover or self.pair_discovery:
            from . import discover

            self._responder = discover.Responder(self, pair_only=not self.cfg.discover).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._responder is not None:
            self._responder.stop()
        if self._sock is not None:
            self._sock.close()

    def open_pair_window(self, seconds: float = PAIR_WINDOW) -> None:
        self.limits.open_window(seconds)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except TimeoutError:
                conn, addr = None, ("", 0)
            except OSError:
                return
            if self._switched_off():
                if conn is not None:
                    conn.close()
                return
            if conn is None:
                continue
            host = str(addr[0])
            if not self._admit(host):
                conn.close()
                continue
            threading.Thread(target=self._session, args=(conn, host), daemon=True).start()

    def _switched_off(self) -> bool:
        """The switch this listener started under is off now: stop it (True)."""
        if not self._guarded or egress.allowed(MODULE):
            return False
        log.info("lan: the switch is off, the listener stops")
        self.stop()
        return True

    def _admit(self, host: str) -> bool:
        """The address gate, the backoff and a session slot (taken here, freed by `_session`)."""
        if not address_ok(host, self.cfg) or self.limits.blocked(host):
            return False
        return self.limits.take_slot()

    def _session(self, conn: socket.socket, host: str) -> None:
        token = 0
        try:
            window = self.limits.window_open() and address_ok(host, self.cfg, pairing=True)
            try:
                ch = channel.respond(_EarlySock(conn), self.vault, pair_window_open=window)
            except ChannelError:
                self.limits.failed(host)
                return
            if ch.peer_kid == self.me:  # a reflection: this device talking to itself
                ok = False
            elif ch.mode == channel.GUEST:
                token = self.limits.guest_begin()
                ok = bool(token)
            else:
                ok = ch.listed
            if ok:
                self._clean_inbox()
                Session(ch, self, self.inbox / secrets.token_hex(8), token).run()
            else:
                ch.close()
        finally:
            if token:
                self.limits.guest_end(token)
            self.limits.free_slot()

    def _clean_inbox(self) -> None:
        try:
            old = [p for p in self.inbox.iterdir() if time.time() - p.stat().st_mtime > INBOX_TTL]
        except OSError:
            return
        for p in old:
            shutil.rmtree(p, ignore_errors=True)


_M1_LEN = channel._M1_LEN  # noqa: SLF001


class _EarlySock:
    """A connection whose first handshake message must arrive within `FIRST_BYTES`: a client that
    sends nothing cannot hold one of the 4 slots for the whole handshake deadline."""

    def __init__(self, sock: socket.socket):
        self._s, self._end, self._got = sock, time.monotonic() + FIRST_BYTES, 0

    def settimeout(self, value: float | None, /) -> None:
        if self._got < _M1_LEN and value is not None:
            value = max(0.001, min(value, self._end - time.monotonic()))
        self._s.settimeout(value)

    def recv(self, n: int, /) -> bytes:
        data = self._s.recv(n)
        self._got += len(data)
        return data

    def sendall(self, data: bytes, /) -> None:
        self._s.sendall(data)

    def close(self) -> None:
        self._s.close()


def _listen(host: str | None, port: int) -> socket.socket:
    """A listening socket: dual stack on `::` (v6-only off) when `host` is None, falling back to
    IPv4 `0.0.0.0` where v6 is missing."""
    families = [(socket.AF_INET6, "::")] if host is None else []
    families.append((socket.AF_INET, host or "0.0.0.0"))
    error: OSError | None = None
    for family, where in families:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            if os.name != "nt":  # on Windows this option lets another process take the port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((where, port))
            sock.listen(16)
            sock.settimeout(0.5)
            return sock
        except OSError as e:
            sock.close()
            error = e
    raise error or OSError("no socket")


_current: Server | None = None


def start_if_enabled(vault: Vault) -> Server | None:
    """Start the listener when `sync.lan.listen` is on (and sync is set up and this device is
    enrolled); None otherwise. The app calls this at start and when the switch changes."""
    global _current
    if current() is not None or not egress.allowed(MODULE, stamp=True):
        return current()
    try:
        _current = Server(vault).start()
    except (VaultError, OSError) as e:
        log.warning("lan: not listening (%s)", getattr(e, "code", type(e)))
    return _current


def current() -> Server | None:
    """The listener `start_if_enabled` started, or None (also after it stopped itself)."""
    return _current if _current is not None and not _current._stop.is_set() else None  # noqa: SLF001


OWN_TTL = 30.0  # seconds `own_ips` keeps its answer
LOOKUP_WAIT = 1.0  # seconds a request waits for the hostname lookup (macOS mDNS can hang)
_own: tuple[float, tuple] | None = None
_by_name: tuple = ()  # the last hostname lookup that finished
_lookup: threading.Thread | None = None
_own_lock = threading.Lock()


def _name_lookup() -> None:
    global _by_name
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, type=socket.SOCK_STREAM)
    except OSError:
        return
    _by_name = tuple(ip for i in infos if (ip := parse_address(str(i[4][0]))) is not None)


def _outbound_ips() -> list:
    """The address the OS would send from toward a private IPv4 and a ULA IPv6 destination. A UDP
    connect only picks a route (no packet leaves), with no name lookup; empty without a route."""
    found = []
    for family, dest in ((socket.AF_INET, "10.255.255.255"), (socket.AF_INET6, "fd00::1")):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect((dest, 9))
                ip = parse_address(str(s.getsockname()[0]))
        except OSError:
            continue
        if ip is not None and not ip.is_unspecified:
            found.append(ip)
    return found


def own_ips() -> tuple:
    """This computer's interface addresses (ipaddress objects, loopback included, primary first):
    the outbound routes plus what the hostname resolves to. The lookup runs on a daemon thread and
    is waited for `LOOKUP_WAIT` seconds at most; its last result is kept, so a hanging resolver
    never blocks a request. Cached for `OWN_TTL` seconds."""
    global _own, _lookup
    with _own_lock:
        if _own is not None and time.monotonic() - _own[0] < OWN_TTL:
            return _own[1]
        if _lookup is None or not _lookup.is_alive():  # a lookup still hanging is not waited for
            _lookup = threading.Thread(target=_name_lookup, daemon=True)
            _lookup.start()
            _lookup.join(LOOKUP_WAIT)
        found = tuple(dict.fromkeys([*_outbound_ips(), *_by_name]))
        _own = (time.monotonic(), found)
        return found


def local_addresses(port: int) -> list[str]:
    """`host:port` of this computer's addresses the gate accepts (private ranges, and the overlay
    ranges when switched on), for show. Loopback is left out."""
    cfg = settings()
    found = []
    for ip in own_ips():
        if ip.is_loopback or not address_ok(str(ip), cfg):
            continue
        text = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
        if text not in found:
            found.append(text)
    return found


def stop() -> None:
    """Stop the listener `start_if_enabled` started."""
    global _current
    server, _current = _current, None
    if server is not None:
        server.stop()


def serve_forever(vault: Vault, port: int | None = None, *, host: str | None = None) -> None:
    """A foreground listener (`keepfold sync serve`) until Ctrl-C or until the switch turns off.
    Refused (`VaultError`) while `sync.lan.listen` is off or Local model only is on."""
    if not egress.allowed(MODULE, stamp=True):
        raise invalid(
            "Same-network sync is off (`keepfold sync lan on` turns it on), or Local model only "
            "is on, so this cannot listen."
        )
    server = Server(vault, port=port, host=host).start()
    try:
        while not server._stop.is_set():  # noqa: SLF001
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
