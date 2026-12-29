"""The LAN channel: a signed Diffie-Hellman handshake (the SIGMA-I shape of TLS 1.3 and IKEv2), then
ChaCha20-Poly1305 frames. Built only from the `cryptography` primitives `seal` and `devicekeys`
already use; the device's private sign key is reached through `devicekeys.signer` alone and is
never written anywhere.

    M1  I -> R   "KFLAN1" | mode | eI (X25519, 32) | nI (16 random) | [cI (32)]
    M2  R -> I   eR (32) | nR (16) | AEAD(k_hs_R, 0, kidR | [signpubR | sealpubR] | sigR)
    M3  I -> R   AEAD(k_hs_I, 0, kidI | [signpubI | sealpubI | rI (32)] | sigI)

    [..] only in mode 1. cI = SHA-256(label | signpubI | sealpubI | rI): the guest commits in M1
    to everything it will contribute to the pairing and reveals it in M3.

    dh     = X25519(e_self, e_peer)           th2 = SHA-256(M1 | eR | nR)    th3 = SHA-256(M1 | M2)
    k_hs_* = HKDF(dh, salt=th2, "kflan1 hs R" | "kflan1 hs I")
    sigR   = Ed25519(signR, "keepfold lan v1 responder\\0" | th2 | kidR | [sealpubR])
    sigI   = Ed25519(signI, "keepfold lan v1 initiator\\0" | th3 | kidI | [sealpubI | rI])
    k_i2r, k_r2i = HKDF(dh, salt=SHA-256(M1 | M2 | M3), "kflan1 i2r" | "kflan1 r2i")

Mode 0 (sync): both kids must be live on the checking side's verified device list and the
signature must verify under the key listed there. Mode 1 (pair guest): the responder accepts a
guest it does not know only while `pair_window_open`, and the guest proves it holds the key of the
kid it claims (`kid == kid_of(signpub)`). A guest has no list, so it cannot check the responder
against one; both screens show `Channel.sas()` instead (a short authentication string in the
ZRTP / Bluetooth numeric-comparison style): 6 digits of SHA-256 over the whole M1 | M2 | M3
transcript and rI. A man in the middle runs two sessions, one with each device, and needs the same
sas in both; the guest's commitment is fixed in M1 before the responder's nonce exists and the
responder's M2 is fixed before rI is revealed, so he cannot grind either side until they agree.
Both devices' seal keys travel inside that transcript (`Channel.peer_seal_pub`), so nothing about
the pairing is chosen after the commitment. `Channel.listed` tells the caller whether the peer
was matched against a list. Each signature covers both
ephemeral keys, both nonces' hash and the signer's own kid, so it cannot be replayed into another
session or claimed by another device.

Frames: 4-byte big-endian length of the ciphertext, then AEAD(k_dir, counter, payload). The counter
is a 64-bit per-direction message number that is never sent: both sides count, so a dropped,
repeated or reordered frame fails its tag. Every failure closes the socket and raises one
`ChannelError`; no plaintext is returned after a failed tag, and no message carries peer data.

The socket is any object with `sendall`, `recv`, `settimeout` and `close`. The handshake has an
absolute deadline (`HANDSHAKE_TIMEOUT`), so a peer that drips bytes cannot hold it open; the
caller's connection limits, address gate and rate limits live outside this module. A `Channel` is
for one thread at a time."""

from __future__ import annotations

import contextlib
import hmac
import os
import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Protocol

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from keepfold import devicekeys as dk
from keepfold.sync.relay import BUNDLE_MAX
from keepfold.vault import Vault, VaultError

MAGIC = b"KFLAN1"
SYNC, GUEST = 0, 1
HANDSHAKE_TIMEOUT = 10.0  # seconds for the whole handshake, as one deadline
IDLE_TIMEOUT = 60.0  # seconds one frame may take to send or arrive
MAX_FRAME = BUNDLE_MAX + 4096  # ciphertext bytes in one frame; a bigger length closes
TAG = 16
MAX_PAYLOAD = MAX_FRAME - TAG

_LABEL_R = b"keepfold lan v1 responder\0"
_LABEL_I = b"keepfold lan v1 initiator\0"
_KID = re.compile(rb"[0-9a-f]{16}")
_LABEL_COMMIT = b"keepfold lan commit v1\0"
_LABEL_SAS = b"keepfold lan sas v1\0"
_M1_LEN = len(MAGIC) + 1 + 32 + 16  # mode 0; mode 1 adds the 32-byte commitment
_COMMIT = 32


class ChannelError(Exception):
    """The one error of this module. `code` is local diagnosis only (never sent to the peer and
    never carries peer data): `timeout`, `closed`, `io`, `handshake` (malformed or wrong message),
    `not_enrolled`, `unknown_peer`, `revoked`, `bad_signature`, `bad_tag`, `no_window`, `frame`,
    `too_big`, `exhausted`, `self` (the peer is this device: a reflection, not an error)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _Sock(Protocol):
    def sendall(self, data: bytes, /) -> None: ...
    def recv(self, n: int, /) -> bytes: ...
    def settimeout(self, value: float | None, /) -> None: ...
    def close(self) -> None: ...


# ---- primitives -------------------------------------------------------------------------------


def _nonce(counter: int) -> bytes:
    return b"\0\0\0\0" + counter.to_bytes(8, "big")


def _hkdf(ikm: bytes, salt: bytes, info: bytes) -> bytes:
    return HKDF(SHA256(), 32, salt, info).derive(ikm)


def _seal(key: bytes, counter: int, data: bytes) -> bytes:
    return ChaCha20Poly1305(key).encrypt(_nonce(counter), data, None)


def _open(key: bytes, counter: int, data: bytes) -> bytes:
    try:
        return ChaCha20Poly1305(key).decrypt(_nonce(counter), data, None)
    except InvalidTag:
        raise ChannelError("bad_tag") from None


def _message(label: bytes, transcript: bytes, kid: bytes, extra: bytes = b"") -> bytes:
    return label + transcript + kid + extra


def _verify(
    pub: Ed25519PublicKey,
    sig: bytes,
    label: bytes,
    transcript: bytes,
    kid: bytes,
    *,
    extra: bytes = b"",
) -> None:
    try:
        pub.verify(sig, _message(label, transcript, kid, extra))
    except InvalidSignature:
        raise ChannelError("bad_signature") from None


def _read_exact(sock: _Sock, n: int, deadline: float) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ChannelError("timeout")
        try:
            sock.settimeout(left)
            chunk = sock.recv(min(n - len(buf), 1 << 20))
        except TimeoutError:
            raise ChannelError("timeout") from None
        except OSError:
            raise ChannelError("io") from None
        if not chunk:
            raise ChannelError("closed")
        buf += chunk
    return bytes(buf)


def _send(sock: _Sock, data: bytes, deadline: float) -> None:
    left = deadline - time.monotonic()
    if left <= 0:
        raise ChannelError("timeout")
    try:
        sock.settimeout(left)
        sock.sendall(data)
    except TimeoutError:
        raise ChannelError("timeout") from None
    except OSError:
        raise ChannelError("io") from None


def _x25519(secret: X25519PrivateKey, peer: bytes) -> bytes:
    try:
        return secret.exchange(X25519PublicKey.from_public_bytes(peer))
    except ValueError:  # a low-order point gives an all-zero secret, which the library refuses
        raise ChannelError("handshake") from None


def _raw(pub) -> bytes:
    return pub.public_bytes_raw()


def _commit(sign_pub: bytes, seal_pub: bytes, r_i: bytes) -> bytes:
    """What a guest commits to in M1 and reveals in M3: all it adds to the pairing."""
    return sha256(_LABEL_COMMIT + sign_pub + seal_pub + r_i).digest()


def _sas_digest(m1: bytes, m2: bytes, m3: bytes, r_i: bytes) -> bytes:
    return sha256(_LABEL_SAS + sha256(m1 + m2 + m3).digest() + r_i).digest()


def _sas(m1: bytes, m2: bytes, m3: bytes, r_i: bytes) -> str:
    return f"{int.from_bytes(_sas_digest(m1, m2, m3, r_i)[:4], 'big') % 10**6:06d}"


# ---- who we are and who we accept -------------------------------------------------------------


@dataclass(frozen=True)
class _Identity:
    key: Ed25519PrivateKey = field(repr=False)
    kid: str
    live: dict[str, bytes]  # kid -> raw sign key, unrevoked devices of the verified list
    revoked: frozenset[str]
    seal_pub: bytes = bytes(32)  # own seal key; only mode 1 puts it on the wire


# The verified PUBLIC list (live keys, revoked kids, seal keys), one per list file, valid while its
# (mtime_ns, size) holds. Never a private key: the signer is fetched per handshake. shortcut: a
# same-size, same-mtime rewrite of the file is not noticed; upgrade if that matters.
_PublicList = tuple[dict[str, bytes], frozenset[str], dict[str, bytes]]
_CACHE: dict[str, tuple[tuple[int, int], _PublicList]] = {}


def _stamp(vault: Vault) -> tuple[int, int] | None:
    try:
        st = dk._path(vault).stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _public_list(vault: Vault) -> _PublicList:
    stamp, key = (
        _stamp(vault),
        str(vault.root),
    )  # stamped before the read: a newer file misses later
    hit = _CACHE.get(key)
    if stamp is not None and hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        devs = dk.devices(vault)
    except VaultError:
        raise ChannelError("not_enrolled") from None
    out = (
        {d["kid"]: bytes.fromhex(d["sign_pub"]) for d in devs if d["revoked_at"] is None},
        frozenset(d["kid"] for d in devs if d["revoked_at"] is not None),
        {d["kid"]: bytes.fromhex(d["seal_pub"]) for d in devs},
    )
    if stamp is not None:
        if len(_CACHE) >= 8:
            _CACHE.clear()
        _CACHE[key] = (stamp, out)
    return out


def _identity(vault: Vault) -> _Identity:
    me = dk.signer(vault)
    if me is None:
        raise ChannelError("not_enrolled")
    live, revoked, seals = _public_list(vault)
    if me[1] not in seals:  # the list changed under us
        raise ChannelError("not_enrolled")
    return _Identity(me[0], me[1], live, revoked, seals[me[1]])


def _guest_identity(key: Ed25519PrivateKey, seal_pub: bytes) -> _Identity:
    kid = dk.kid_of(_raw(key.public_key()))
    return _Identity(key, kid, {}, frozenset(), seal_pub)


def _peer_key(ident: _Identity, mode: int, kid: bytes, pub: bytes | None) -> bytes:
    """The raw sign key to verify a peer's signature with, after the list checks. Mode 0: the
    key the list holds for a live kid. Mode 1: the key the peer sent, which must hash to its kid
    (and match the list's key if the list knows the kid); a revoked kid is never accepted. A
    guest's own `ident` has an empty list, so only the hash is checked there."""
    if not _KID.fullmatch(kid):
        raise ChannelError("handshake")
    name = kid.decode("ascii")
    if name == ident.kid:
        if mode == SYNC:  # a reflection only if the signature verifies with our own listed key:
            own = ident.live.get(name)  # the caller raises "self" after `_verify` (`_reflected`)
            if own is None:
                raise ChannelError("handshake")
            return own
        # mode 1: a reflection only with our own key; another key claiming us is refused
        raise ChannelError("self" if pub is not None and dk.kid_of(pub) == name else "handshake")
    if name in ident.revoked:
        raise ChannelError("revoked")
    listed = ident.live.get(name)
    if mode == SYNC:
        if listed is None:
            raise ChannelError("unknown_peer")
        return listed
    if pub is None or dk.kid_of(pub) != name:
        raise ChannelError("handshake")
    if listed is not None and listed != pub:
        raise ChannelError("unknown_peer")
    return pub


def _reflected(ident: _Identity, kid: bytes) -> None:
    """After a peer's signature verified: a mode 0 peer that proved our own key is our own
    connection coming back (a reflection), not a peer."""
    if kid.decode("ascii") == ident.kid:
        raise ChannelError("self")


# ---- the handshake ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Keys:
    send: bytes = field(repr=False)
    recv: bytes = field(repr=False)


def _session_keys(dh: bytes, m1: bytes, m2: bytes, m3: bytes, *, initiator: bool) -> _Keys:
    salt = sha256(m1 + m2 + m3).digest()
    i2r, r2i = _hkdf(dh, salt, b"kflan1 i2r"), _hkdf(dh, salt, b"kflan1 r2i")
    return _Keys(i2r, r2i) if initiator else _Keys(r2i, i2r)


def _lens(mode: int) -> tuple[int, int]:
    """(M2 length, M3 length): fixed per mode, so nothing is read on the peer's say-so."""
    guest = mode == GUEST
    return 32 + 16 + 16 + (64 if guest else 0) + 64 + TAG, 16 + (96 if guest else 0) + 64 + TAG


def initiate(
    sock: _Sock,
    vault: Vault | None,
    *,
    mode: int = SYNC,
    guest_key: Ed25519PrivateKey | None = None,
    guest_seal_pub: bytes | None = None,
    timeout: float = HANDSHAKE_TIMEOUT,
) -> Channel:
    """Connect as the initiator. Mode 0 needs an enrolled `vault`. Mode 1 (a new device asking to
    be paired) has no list: pass the device's own sign key as `guest_key` and its seal public key
    (32 raw bytes) as `guest_seal_pub` (`vault` is unused). The peer is `Channel.peer_kid`; in
    mode 1 it only proved it holds that key (`listed` False): compare `Channel.sas()`."""
    try:
        if mode not in (SYNC, GUEST):
            raise ChannelError("handshake")
        if mode == GUEST:
            if guest_key is None or guest_seal_pub is None or len(guest_seal_pub) != 32:
                raise ChannelError("not_enrolled")
            ident = _guest_identity(guest_key, bytes(guest_seal_pub))
        else:
            if vault is None:
                raise ChannelError("not_enrolled")
            ident = _identity(vault)
        return _initiate(sock, ident, mode, time.monotonic() + timeout)
    except BaseException as e:
        _close(sock)
        raise _typed(e) from None


def _initiate(sock: _Sock, ident: _Identity, mode: int, deadline: float) -> Channel:
    guest = mode == GUEST
    secret = X25519PrivateKey.generate()
    pub_i, r_i = _raw(ident.key.public_key()), os.urandom(32)
    m1 = MAGIC + bytes([mode]) + _raw(secret.public_key()) + os.urandom(16)
    if guest:
        m1 += _commit(pub_i, ident.seal_pub, r_i)
    _send(sock, m1, deadline)
    m2 = _read_exact(sock, _lens(mode)[0], deadline)
    e_r, nonce_r, body = m2[:32], m2[32:48], m2[48:]
    dh = _x25519(secret, e_r)
    th2 = sha256(m1 + e_r + nonce_r).digest()
    plain = _open(_hkdf(dh, th2, b"kflan1 hs R"), 0, body)
    kid_r, rest = plain[:16], plain[16:]
    pub_r, seal_r = (rest[:32], rest[32:64]) if guest else (None, None)
    pub = _peer_key(ident, mode, kid_r, pub_r)
    _verify(
        Ed25519PublicKey.from_public_bytes(pub),
        rest[-64:],
        _LABEL_R,
        th2,
        kid_r,
        extra=seal_r or b"",
    )
    _reflected(ident, kid_r)

    th3 = sha256(m1 + m2).digest()
    kid_i = ident.kid.encode("ascii")
    mine = ident.seal_pub + r_i if guest else b""
    sig_i = ident.key.sign(_message(_LABEL_I, th3, kid_i, mine))
    m3 = _seal(_hkdf(dh, th2, b"kflan1 hs I"), 0, kid_i + (pub_i + mine if guest else b"") + sig_i)
    _send(sock, m3, deadline)
    keys = _session_keys(dh, m1, m2, m3, initiator=True)
    sas = _sas(m1, m2, m3, r_i) if guest else None
    return Channel(sock, keys, kid_r.decode(), pub, mode, listed=not guest, seal=seal_r, sas=sas)


def respond(
    sock: _Sock,
    vault: Vault,
    *,
    pair_window_open: bool = False,
    timeout: float = HANDSHAKE_TIMEOUT,
) -> Channel:
    """Answer a connection as the responder. A mode 1 guest is refused unless `pair_window_open`;
    the caller decides that, and also limits it to private addresses and one guest at a time."""
    try:
        return _respond(
            sock, lambda: _identity(vault), pair_window_open, time.monotonic() + timeout
        )
    except BaseException as e:
        _close(sock)
        raise _typed(e) from None


def _respond(sock: _Sock, who: Callable[[], _Identity], window: bool, deadline: float) -> Channel:
    """`who` makes our identity (and reaches the device key) only once a whole M1 has arrived, so a
    connection that sends garbage costs nothing."""
    m1 = _read_exact(sock, _M1_LEN, deadline)
    if m1[:6] != MAGIC or m1[6] not in (SYNC, GUEST):
        raise ChannelError("handshake")
    mode = m1[6]
    guest = mode == GUEST
    if guest:
        if not window:
            raise ChannelError("no_window")
        m1 += _read_exact(sock, _COMMIT, deadline)
    e_i = m1[7:39]
    ident = who()
    secret = X25519PrivateKey.generate()
    e_r, nonce_r = _raw(secret.public_key()), os.urandom(16)
    dh = _x25519(secret, e_i)
    th2 = sha256(m1 + e_r + nonce_r).digest()
    # Mode 0 names our kid before the peer has proved anything (SIGMA-I): accepted, a kid is
    # already public in every relay and says nothing a stranger can use.
    kid_r = ident.kid.encode("ascii")
    mine = ident.seal_pub if guest else b""
    sig_r = ident.key.sign(_message(_LABEL_R, th2, kid_r, mine))
    pub_r = _raw(ident.key.public_key()) if guest else b""
    m2 = e_r + nonce_r + _seal(_hkdf(dh, th2, b"kflan1 hs R"), 0, kid_r + pub_r + mine + sig_r)
    _send(sock, m2, deadline)

    m3 = _read_exact(sock, _lens(mode)[1], deadline)
    plain = _open(_hkdf(dh, th2, b"kflan1 hs I"), 0, m3)
    kid_i, rest = plain[:16], plain[16:]
    pub_i, seal_i, r_i = (rest[:32], rest[32:64], rest[64:96]) if guest else (None, None, b"")
    if pub_i is not None and not hmac.compare_digest(
        _commit(pub_i, seal_i or b"", r_i), m1[_M1_LEN:]
    ):
        raise ChannelError("handshake")  # what was revealed is not what M1 committed to
    pub = _peer_key(ident, mode, kid_i, pub_i)
    th3 = sha256(m1 + m2).digest()
    extra = rest[32:96] if guest else b""
    _verify(Ed25519PublicKey.from_public_bytes(pub), rest[-64:], _LABEL_I, th3, kid_i, extra=extra)
    _reflected(ident, kid_i)
    keys = _session_keys(dh, m1, m2, m3, initiator=False)
    name = kid_i.decode("ascii")
    sas = _sas(m1, m2, m3, r_i) if guest else None
    return Channel(
        sock, keys, name, pub, mode, listed=ident.live.get(name) == pub, seal=seal_i, sas=sas
    )


# ---- the channel ------------------------------------------------------------------------------


def _typed(e: BaseException) -> BaseException:
    """`ChannelError` as it is; a library or system error as the one typed error. Anything that is
    not an `Exception` (Ctrl-C) is returned as it is, after the socket was closed."""
    if isinstance(e, ChannelError) or not isinstance(e, Exception):
        return e
    return ChannelError("io" if isinstance(e, OSError) else "handshake")


def _close(sock: _Sock) -> None:
    with contextlib.suppress(OSError):
        sock.close()


class Channel:
    """An open, authenticated, encrypted link. `send` and `recv` move whole byte strings (a frame
    each). `peer_kid` is the peer's device id; `peer_sign_pub` its raw sign key;
    `peer_seal_pub` its raw seal key (mode 1 only, else None); `sas()` the 6-digit string both
    screens show in mode 1 (`ChannelError("handshake")` in mode 0); `mode` 0 or 1;
    `listed` whether the peer was matched against this device's verified list (False for the
    guest side of mode 1, which has none, and for a guest the responder does not list)."""

    __slots__ = (
        "_k",
        "_n",
        "_sas",
        "_sock",
        "listed",
        "mode",
        "peer_kid",
        "peer_seal_pub",
        "peer_sign_pub",
    )

    def __init__(
        self,
        sock: _Sock,
        keys: _Keys,
        peer_kid: str,
        pub: bytes,
        mode: int,
        *,
        listed: bool,
        seal: bytes | None = None,
        sas: str | None = None,
    ):
        self._sock: _Sock | None = sock
        self._k = keys
        self._n = [0, 0]  # messages sent, messages received
        self.peer_kid = peer_kid
        self.peer_sign_pub = pub
        self.peer_seal_pub = seal
        self._sas = sas
        self.mode = mode
        self.listed = listed

    def sas(self) -> str:
        if self._sas is None:
            raise ChannelError("handshake")
        return self._sas

    def _live(self) -> _Sock:
        if self._sock is None:
            raise ChannelError("closed")
        return self._sock

    def send(self, payload: bytes) -> None:
        sock = self._live()
        try:
            if len(payload) > MAX_PAYLOAD:
                raise ChannelError("too_big")
            if self._n[0] >> 64:
                raise ChannelError("exhausted")
            body = _seal(self._k.send, self._n[0], bytes(payload))
            _send(sock, struct.pack(">I", len(body)) + body, time.monotonic() + IDLE_TIMEOUT)
            self._n[0] += 1
        except BaseException as e:
            self.close()
            raise _typed(e) from None

    def recv(self) -> bytes:
        sock = self._live()
        deadline = time.monotonic() + IDLE_TIMEOUT
        try:
            (size,) = struct.unpack(">I", _read_exact(sock, 4, deadline))
            if size < TAG or size > MAX_FRAME:  # judged before a byte of the body is read
                raise ChannelError("frame")
            if self._n[1] >> 64:
                raise ChannelError("exhausted")
            plain = _open(self._k.recv, self._n[1], _read_exact(sock, size, deadline))
            self._n[1] += 1
            return plain
        except BaseException as e:
            self.close()
            raise _typed(e) from None

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            _close(sock)
