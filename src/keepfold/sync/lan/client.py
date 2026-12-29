"""The LAN client: connect to another computer of this vault, pull what it has, run this device's
round, push what it lacks. `sync_peers(vault)` is one pass over the remembered and the discovered
peers; the pair-guest calls (`guest_request`, `guest_fetch`) are what a new computer does before
it has a list.

One visit: handshake (`channel`, mode 0) -> LIST -> GET what this device wants into a staging
folder -> `mirror.merge(staging -> local relay)` -> `engine.sync_now` -> `mirror.merge(local
relay -> carrier folder)` -> PUT what the peer's listing lacks -> DONE (the peer merges its inbox
and runs its own round a few seconds later). Snapshots are never carried here: a new device gets
its snapshot through the guest calls. A refusal is learned at the first reply: the peer closes.

Every address passes the gate (`server.address_ok`) before a connection: a typed name is resolved
once and every address it gives must pass, and the connection goes to the address checked."""

from __future__ import annotations

import json
import re
import shutil
import socket
import tempfile
import time
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path

from keepfold import atomic, egress
from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError, invalid

from .. import engine, mirror, pairing, relay
from . import channel, discover
from . import server as srv
from .channel import ChannelError

MODULE = "sync/lan/client.py"
CONNECT_TIMEOUT = 3.0  # seconds to reach a peer: asleep or gone is a line in the report
# The line of a peer whose TCP connect got no answer: the report's `lan_unreachable`. Windows
# Firewall drops a blocked connection without a reply, so only a connect timeout is this line:
# a refusal means the computer answered (nothing listens there), a later timeout came mid-talk.
REFUSED_TEXT = "the connection got no answer"
_PEER_ADDR = re.compile(r"[^\x00-\x20/\\]{1,255}")


# ---- remembered peers --------------------------------------------------------------------------


def peers_path() -> Path:
    return Path.home() / ".keepfold" / "sync" / "peers.json"


def load_peers() -> dict[str, dict]:
    """{kid: {"addr": "host:port", "last_ok": epoch seconds}}; damaged entries are dropped."""
    try:
        doc = json.loads(atomic.read_text(peers_path()) or "null")
    except ValueError:
        return {}
    if not isinstance(doc, dict):
        return {}
    return {
        k: {"addr": v["addr"], "last_ok": v.get("last_ok", 0)}
        for k, v in doc.items()
        if relay.KID.fullmatch(k)
        and isinstance(v, dict)
        and isinstance(v.get("addr"), str)
        and _PEER_ADDR.fullmatch(v["addr"])
    }


def remember_peer(kid: str, addr: str, *, last_ok: float | None = None) -> None:
    """Keep the address of device `kid` (16 hex digits) for the next pass."""
    if not relay.KID.fullmatch(kid):
        raise invalid("That is not a device id.")
    host, port = parse_hostport(addr)
    peers = load_peers()
    peers[kid] = {"addr": format_hostport(host, port), "last_ok": last_ok or time.time()}
    p = peers_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(p, json.dumps(peers, sort_keys=True, indent=1) + "\n")


def parse_hostport(text: str, default_port: int | None = None) -> tuple[str, int]:
    """`host`, `host:port`, `[v6]:port` or a bare v6 literal; `invalid_argument` otherwise."""
    text = text.strip()
    host, port = text, None
    if text.startswith("["):
        host, closing, rest = text[1:].partition("]")
        if not closing:
            raise invalid("That is not an address.")
        port = rest[1:] if rest.startswith(":") else None
    elif text.count(":") == 1:
        host, port = text.split(":")
    if not host or not _PEER_ADDR.fullmatch(host):
        raise invalid("That is not an address.")
    try:
        number = int(port) if port else (default_port or srv.settings().port)
    except ValueError:
        raise invalid("That is not an address.") from None
    if not 0 < number < 65536:
        raise invalid("That is not an address.")
    return host, number


def format_hostport(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


# ---- connecting --------------------------------------------------------------------------------


class ConnectTimeout(TimeoutError):
    """The TCP connect itself got no answer: the computer is asleep or gone, or its firewall
    drops the connection."""


def connect(host: str, port: int, cfg: srv.Settings, *, pairing: bool = False) -> socket.socket:
    """A TCP connection to `host`: it is resolved once, every address must pass the gate, and the
    connection goes to one of those addresses. PermissionError when one does not."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos or not all(srv.address_ok(str(i[4][0]), cfg, pairing=pairing) for i in infos):
        raise PermissionError("not an address on this network")
    error: OSError = OSError("no address")
    for family, kind, proto, _, sockaddr in infos:
        sock = socket.socket(family, kind, proto)
        sock.settimeout(CONNECT_TIMEOUT)
        try:
            sock.connect(sockaddr)
        except OSError as e:
            sock.close()
            error = ConnectTimeout(*e.args) if isinstance(e, TimeoutError) else e
        else:
            return sock
    raise error


# ---- one open channel --------------------------------------------------------------------------


class Link:
    """The verbs of `server`, from the asking side. A refused request is `lan_refused` (a
    VaultError); a dropped or refused connection is `ChannelError`."""

    def __init__(self, ch: channel.Channel):
        self.ch = ch

    def _ask(self, **req) -> dict:
        srv.send_json(self.ch, **req)
        return self._reply()

    def _reply(self) -> dict:
        got = srv.recv_json(self.ch, channel.MAX_PAYLOAD)
        if got.get("ok") is not True:
            why = got.get("e")
            why = why if isinstance(why, str) and re.fullmatch(r"[a-z_]{1,32}", why) else "?"
            raise VaultError("lan_refused", f"The other computer refused a request ({why}).")
        return got

    def manifest(self) -> dict[str, tuple[int, str]]:
        """The peer's allowed files: path -> (size, sha256); anything malformed is left out."""
        rows = self._ask(v="LIST").get("files")
        found = {}
        for row in rows if isinstance(rows, list) else []:
            if (
                isinstance(row, list)
                and len(row) == 3
                and mirror.classify(row[0])
                and type(row[1]) is int
                and row[1] >= 0
                and isinstance(row[2], str)
            ):
                found[row[0]] = (row[1], row[2])
        return found

    def fetch(self, path: str, size: int, digest: str, root: Path) -> bool:
        """GET `path` into `root`, resuming a `.part` file from an earlier visit; whole and
        matching `digest` or not kept. False: too big, damaged, or the peer refused it."""
        name = mirror.classify(path)
        if name is None or size > srv.size_cap(name):
            return False
        target = root.joinpath(*path.split("/"))
        part = target.with_name(target.name + ".part")
        have = part.stat().st_size if part.is_file() else 0
        if have > size:
            part.unlink()
            have = 0
        try:
            got = self._ask(v="GET", p=path, o=have)
        except VaultError:
            return False
        if got.get("n") != size - have:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(part, "ab") as out:
            left = size - have
            while left:
                chunk = self.ch.recv()
                if not chunk or len(chunk) > left:
                    raise ChannelError("frame")
                out.write(chunk)
                left -= len(chunk)
        if mirror._sha256_file(part, cache=False) != digest:  # noqa: SLF001
            part.unlink(missing_ok=True)
            return False
        part.replace(target)
        return True

    def put(self, path: str, size: int, digest: str, chunks: Iterable[bytes]) -> bool:
        try:
            self._ask(v="PUT", p=path, n=size, h=digest)
            for chunk in chunks:
                self.ch.send(chunk)
            self._reply()
        except VaultError:
            return False
        return True

    def done(self) -> dict:
        """DONE; a peer busy with its own round is asked again a few times."""
        for wait in (1.0, 2.0, 3.0, 5.0, 0):
            try:
                return self._ask(v="DONE")
            except VaultError as e:
                if "(busy)" not in str(e) or not wait:
                    raise
                time.sleep(wait)
        raise AssertionError("unreachable")


def _file_chunks(path: Path) -> Iterable[bytes]:
    with open(path, "rb") as f:
        while chunk := f.read(srv.BODY_CHUNK):
            yield chunk


# ---- sync with the peers of this vault ---------------------------------------------------------


def sync_peers(
    vault: Vault, *, folder: Path | None = None, addrs: list[str] | None = None
) -> list[str]:
    """One pass over the other computers of this vault on the network: the remembered ones, and
    the ones discovery finds when `sync.lan.discover` is on. `addrs` replaces both ("host" or
    "host:port"). One plain line each for the report; a peer that cannot be reached is a line,
    never an error. Empty when nothing is set up."""
    cfg = srv.settings()
    try:
        me = dk.enrolled_kid(vault)
    except VaultError:
        return []
    where = relay.folder_for(vault.root, folder)
    if addrs is None:
        if not cfg.discover:  # the person has not asked this computer to look for the others
            return []
        addrs = _remembered_and_found(vault, cfg)
        if not addrs:
            return ["No other computer was found on this network."]
    lines, seen, local = [], {me}, discover.local_ips()
    for text in addrs:
        lines += _visit_listed(vault, text, cfg, where=where, me=me, seen=seen, local=local)
    return lines


def _remembered_and_found(vault: Vault, cfg: srv.Settings) -> list[str]:
    """The remembered addresses, then the discovered ones, each address once."""
    remembered = [p["addr"] for p in load_peers().values()]
    found = _discovered(vault, cfg)
    return list(dict.fromkeys(remembered + [format_hostport(h, p) for h, p in found]))


def _visit_listed(
    vault: Vault,
    text: str,
    cfg: srv.Settings,
    *,
    where: Path,
    me: str,
    seen: set[str],
    local: frozenset,
) -> list[str]:
    """One address of the pass, as its report lines; a visit that went well adds none."""
    try:
        host, port = parse_hostport(text, cfg.port)
        if discover.is_own(host, port, cfg.port, local):  # this computer finds itself: no line
            return []
        return _visit(vault, host, port, cfg, where=where, me=me, seen=seen)
    except PermissionError:
        return [f"{text}: not an address on this network, left alone."]
    except ChannelError as e:
        if e.code == "self":  # a reflection the address check did not catch: also no line
            return []
        return [f"{text}: the connection was refused or dropped ({e.code})."]
    except (OSError, VaultError) as e:
        if isinstance(e, ConnectTimeout):  # the TCP connect, not a reply
            what = REFUSED_TEXT
        else:
            what = f"could not be reached ({getattr(e, 'code', type(e).__name__)})"
        return [f"{text}: {what}."]


def _discovered(vault: Vault, cfg: srv.Settings) -> list[tuple[str, int]]:
    if not (cfg.discover and egress.allowed(discover.MODULE, stamp=True)):
        return []
    try:
        return discover.find(vault, cfg.port)
    except OSError, VaultError:
        return []


def _visit(
    vault: Vault,
    host: str,
    port: int,
    cfg: srv.Settings,
    *,
    where: Path,
    me: str,
    seen: set[str],
) -> list[str]:
    ch = channel.initiate(connect(host, port, cfg), vault)
    try:
        if ch.peer_kid in seen:  # this PC answering its own probe, or a peer reached twice
            return []
        seen.add(ch.peer_kid)
        link = Link(ch)
        theirs = link.manifest()  # the first reply: a peer that refused us closes before it
        stage = Path.home() / ".keepfold" / "sync" / "lan" / ch.peer_kid
        problems, got = _pull(vault, link, theirs, stage, where=where, me=me)
        problems += _round(vault, where)
        sent = _push(vault, link, theirs, where=where, me=me, peer=ch.peer_kid)
        link.done()
    finally:
        ch.close()
    remember_peer(ch.peer_kid, format_hostport(host, port))
    head = f"Same network ({host}): {got} files in, {sent} out."
    return [head, *problems]


def _wanted(path: str, owner: str) -> bool:
    """A file worth moving to or from the peer `owner`: not a snapshot, not the owner's own
    folder (only its device writes those)."""
    name = mirror.classify(path)
    return (
        name is not None
        and name.kind not in ("age", "sig")
        and not (name.kid == owner and name.kind in ("bundle", "acks"))
    )


def _pull(
    vault: Vault,
    link: Link,
    theirs: dict[str, tuple[int, str]],
    stage: Path,
    *,
    where: Path,
    me: str,
) -> tuple[list[str], int]:
    mine = mirror.FolderSource(where).files()
    fetched = [
        path
        for path, (size, digest) in sorted(theirs.items())
        if _wanted(path, me)
        and mine.get(path) != (size, digest)
        and link.fetch(path, size, digest, stage)
    ]
    report = mirror.merge(vault, mirror.FolderSource(stage), where, me=me, dst_is_mine=True)
    for path in fetched:  # merged or refused: not kept (a `.part` file stays, to resume)
        stage.joinpath(*path.split("/")).unlink(missing_ok=True)
    return report.problems, report.copied


def _round(vault: Vault, where: Path) -> list[str]:
    try:
        engine.sync_now(vault, where)
    except VaultError as e:
        return [f"This computer's own round did not run ({e.code})."]
    return []


def _push(
    vault: Vault,
    link: Link,
    theirs: dict[str, tuple[int, str]],
    *,
    where: Path,
    me: str,
    peer: str,
) -> int:
    """PUT what the peer's listing lacks: the relay's files run through the carrier rules into a
    temporary folder, so the same rules decide what may go where."""
    out = Path(tempfile.mkdtemp(prefix="keepfold-lan-out-"))
    try:
        mirror.merge(vault, mirror.FolderSource(where), out, me=me, dst_is_mine=False)
        sent = 0
        for path, (size, digest) in sorted(mirror.FolderSource(out).files().items()):
            if _wanted(path, peer) and theirs.get(path) != (size, digest):
                chunks = _file_chunks(out.joinpath(*path.split("/")))
                sent += link.put(path, size, digest, chunks)
        return sent
    finally:
        shutil.rmtree(out, ignore_errors=True)


# ---- a new computer asking to be paired --------------------------------------------------------


def _guest_link(host: str, port: int, key) -> Link:
    cfg = srv.settings()
    sock = connect(host, port, cfg, pairing=True)
    ch = channel.initiate(
        sock, None, mode=channel.GUEST, guest_key=key, guest_seal_pub=dk.own_seal_pub()
    )
    if ch.peer_kid == dk.kid_of(key.public_key().public_bytes_raw()):  # a reflection
        ch.close()
        raise ChannelError("unknown_peer")
    return Link(ch)


def guest_request(host: str, port: int, key, pending: bytes) -> str:
    """Hand the pending entry (`pending/<kid>.json`, up to 16 KiB) to a computer with an open
    pairing window. `key` is this device's sign key (`devicekeys.own_sign_key`); the entry's kid
    must be the one that key makes. Returns the session's 6-digit code (`Channel.sas`) to show:
    the person compares it with the one on the first computer (`Server.guest_codes`), which is
    what proves who is who."""
    kid = dk.kid_of(key.public_key().public_bytes_raw())
    link = _guest_link(host, port, key)
    try:
        if not link.put(
            f"{relay.PENDING_DIR}/{kid}.json", len(pending), sha256(pending).hexdigest(), [pending]
        ):
            raise VaultError("lan_refused", "The other computer did not take the request.")
        link.done()
        return srv.session_code(link.ch)
    finally:
        link.ch.close()


def _host_entry(doc: dict | None) -> list[dict] | None:
    """The one-entry list a computer sends a guest that is not on its device list (`server`'s
    `_blind_list`); None when `doc` is the signed list itself. Its fields are checked against the
    handshake by the caller; here only their shape."""
    if doc is None or "host" not in doc:
        return None
    h = doc["host"]
    ok = isinstance(h, dict) and set(h) == {"kid", "sign_pub", "seal_pub", "name"}
    ok = ok and all(isinstance(v, str) for v in h.values()) and 1 <= len(h["name"]) <= dk.NAME_MAX
    if not ok:
        raise VaultError("lan_refused", "The other computer sent a device list that is not valid.")
    return [{**h, "revoked_at": None}]


def guest_pair(host: str, port: int, key, name: str, stage: Path) -> dict:
    """Ask the computer at `host` to add this one, in one session (a second one within 3 s would be
    refused): take its device list into `stage`, make this computer's request for the device that
    answered (`pairing.request`, which keeps the secrets in this computer's own state), hand it the
    entry and return `{code, approver, entry, joined}`. `code` is the session's 6 digits
    (`Channel.sas`): show it with the answerer's short ID; the person types it on that computer.
    `joined` is what that computer shows once it approved (`pairing.joined_code`): the join waits
    until the person types it. The device that answered must be live on the list it sent, with the
    keys it proved in the handshake."""
    link = _guest_link(host, port, key)
    try:
        ch = link.ch
        listed = link.manifest().get(relay.LIST_FILE)
        if listed is None or not link.fetch(relay.LIST_FILE, *listed, stage):
            raise VaultError("lan_refused", "The other computer did not send its device list.")
        devs = _host_entry(relay.read_json(stage / relay.LIST_FILE, relay.LIST_MAX))
        if devs is None:  # the whole signed list: this computer is on it already
            devs = dk.verify_list(relay.read_list(stage))
        there = next((d for d in devs if d["kid"] == ch.peer_kid and d["revoked_at"] is None), None)
        if (
            there is None
            or there["sign_pub"] != ch.peer_sign_pub.hex()
            or there["seal_pub"] != (ch.peer_seal_pub or b"").hex()
        ):
            raise VaultError("lan_refused", "That computer is not on the device list it sent.")
        asked = pairing.request(stage, name, ch.peer_kid, devs=devs)
        kid = asked["entry"]["kid"]
        pending = relay.pending_path(stage, kid).read_bytes()
        if not link.put(
            f"{relay.PENDING_DIR}/{kid}.json", len(pending), sha256(pending).hexdigest(), [pending]
        ):
            raise VaultError("lan_refused", "The other computer did not take the request.")
        link.done()
        shown = srv.session_code(ch)
        joined = pairing.joined_code(
            shown, key.public_key().public_bytes_raw(), dk.own_seal_pub(), ch.peer_kid
        )  # what the first computer shows once it approved; asked for before the join
        return {
            "code": shown,
            "approver": asked["approver"],
            "entry": asked["entry"],
            "joined": joined,
        }
    finally:
        link.ch.close()


def guest_fetch(host: str, port: int, key, dest: Path) -> list[str]:
    """Fetch the device list and this device's own snapshot into `dest`, laid out as a relay
    folder (`pairing.join` reads it as one). Returns the relay paths that arrived whole."""
    link = _guest_link(host, port, key)
    try:
        return [
            path
            for path, (size, digest) in sorted(link.manifest().items())
            if link.fetch(path, size, digest, dest)
        ]
    finally:
        link.ch.close()
