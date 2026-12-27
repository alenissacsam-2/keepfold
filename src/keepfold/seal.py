"""The age v1 container (C2SP age-encryption.org/v1) for sealed backups and exports.

No format of our own, no algorithm choice, no unauthenticated mode: every file has a header MAC
and a STREAM payload whose last chunk is flagged, so truncation and tampering are refused. Built on
`cryptography` primitives. Stanzas are pluggable: a recipient has `wrap(file_key) -> Stanza`, an
identity has `stanza_type` and `unwrap(stanza) -> file_key | None` (None: not for this identity;
raise `damaged()` for a malformed stanza of its own type). The parser knows no stanza type, so a
later type plugs in by passing such objects. Passphrases arrive as parameters; this module reads
no env var and no argv, and no error text holds a key, passphrase or key path.
"""

from __future__ import annotations

import base64
import contextlib
import hmac
import io
import os
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from keepfold import atomic
from keepfold.vault import VaultError, invalid

INTRO = b"age-encryption.org/v1"
CHUNK = 65536  # plaintext bytes per STREAM chunk
TAG = 16
CT = CHUNK + TAG
SCRYPT_LOG2N = 18  # written default
SCRYPT_MIN, SCRYPT_MAX = 10, 22  # accepted on read, checked before the KDF runs
MAX_HEADER = 64 * 1024
MAX_STANZAS = 32
MAX_BODY = 64 * 1024
EXCLUSIVE_TYPES = {"scrypt"}  # a stanza of these types must be the only one in its file

_MSG = {
    "sealed_damaged": "This backup file is damaged or was changed after it was made, so nothing "
    "was restored.",
    "sealed_wrong_key": "That passphrase or recovery key does not open this backup.",
    "sealed_no_key": "This backup is encrypted. Type its passphrase (keepfold restore FILE asks "
    "for it), use your written recovery key, or restore it on the computer that "
    "made it.",
}


def _err(code: str) -> VaultError:
    return VaultError(code, _MSG[code])


def damaged() -> VaultError:
    return _err("sealed_damaged")


@dataclass(frozen=True)
class Stanza:
    args: tuple[str, ...]  # args[0] is the type
    body: bytes

    @property
    def type(self) -> str:
        return self.args[0]


class Recipient(Protocol):
    def wrap(self, file_key: bytes) -> Stanza: ...


class Identity(Protocol):
    stanza_type: str

    def unwrap(self, stanza: Stanza) -> bytes | None: ...


# ---- base64 (standard alphabet, no padding, strict) -----------------------------------------

_B64 = re.compile(rb"[A-Za-z0-9+/]*")


def _b64e(b: bytes) -> bytes:
    return base64.b64encode(b).rstrip(b"=")


def _b64d(s: bytes | str) -> bytes:
    """Strict: no padding, no stray characters, no non-zero unused low bits."""
    s = s.encode("ascii", "replace") if isinstance(s, str) else s
    if not _B64.fullmatch(s) or len(s) % 4 == 1:
        raise damaged()
    raw = base64.b64decode(s + b"=" * (-len(s) % 4))
    if _b64e(raw) != s:
        raise damaged()
    return raw


# ---- Bech32 (BIP 173, not Bech32m) ------------------------------------------------------------

_CS = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values: Iterable[int]) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _bits(data: Iterable[int], frm: int, to: int, pad: bool) -> list[int]:
    acc = nbits = 0
    out = []
    for v in data:
        acc = (acc << frm) | v
        nbits += frm
        while nbits >= to:
            nbits -= to
            out.append((acc >> nbits) & ((1 << to) - 1))
        acc &= (1 << nbits) - 1
    if pad and nbits:
        out.append((acc << (to - nbits)) & ((1 << to) - 1))
    elif not pad and (nbits >= frm or acc & ((1 << nbits) - 1)):
        raise ValueError("bad padding")
    return out


def _bech_encode(hrp: str, data: bytes) -> str:
    d5 = _bits(data, 8, 5, True)
    chk = _polymod(_hrp_expand(hrp) + d5 + [0] * 6) ^ 1
    return hrp + "1" + "".join(_CS[x] for x in d5 + [(chk >> 5 * (5 - i)) & 31 for i in range(6)])


def _bech_decode(s: str, hrp: str) -> bytes:
    if s != s.lower() and s != s.upper():
        raise invalid("That key is not valid.")
    s = s.lower()
    pos = s.rfind("1")
    try:
        if s[:pos] != hrp or pos < 1 or len(s) - pos < 7 or any(c not in _CS for c in s[pos + 1 :]):
            raise ValueError
        d5 = [_CS.index(c) for c in s[pos + 1 :]]
        if _polymod(_hrp_expand(hrp) + d5) != 1:
            raise ValueError
        return bytes(_bits(d5[:-6], 5, 8, False))
    except ValueError:
        raise invalid("That key is not valid.") from None


# ---- recipients and identities ----------------------------------------------------------------

_ZERO12 = bytes(12)


def _hkdf(ikm: bytes, salt: bytes | None, info: bytes) -> bytes:
    return HKDF(SHA256(), 32, salt, info).derive(ikm)


def _pw(p: str | bytes) -> bytes:
    return p.encode("utf-8") if isinstance(p, str) else bytes(p)


def _scrypt(passphrase: bytes, salt: bytes, log2n: int) -> bytes:
    return Scrypt(b"age-encryption.org/v1/scrypt" + salt, 32, 1 << log2n, 8, 1).derive(passphrase)


class X25519Recipient:
    def __init__(self, public: bytes):
        if len(public) != 32:
            raise invalid("That key is not valid.")
        self._pub = bytes(public)

    @classmethod
    def parse(cls, s: str) -> X25519Recipient:
        return cls(_bech_decode(s, "age"))

    def __str__(self) -> str:
        return _bech_encode("age", self._pub)

    __repr__ = __str__  # a public key

    def wrap(self, file_key: bytes) -> Stanza:
        eph = X25519PrivateKey.generate()
        share = eph.public_key().public_bytes_raw()
        shared = eph.exchange(X25519PublicKey.from_public_bytes(self._pub))
        if shared == bytes(32):
            raise invalid("That key is not valid.")
        key = _hkdf(shared, share + self._pub, b"age-encryption.org/v1/X25519")
        return Stanza(
            ("X25519", _b64e(share).decode()),
            ChaCha20Poly1305(key).encrypt(_ZERO12, file_key, None),
        )


class X25519Identity:
    stanza_type = "X25519"

    def __init__(self, secret: bytes):
        if len(secret) != 32:
            raise invalid("That key is not valid.")
        self._key = X25519PrivateKey.from_private_bytes(bytes(secret))

    @classmethod
    def generate(cls) -> X25519Identity:
        return cls(X25519PrivateKey.generate().private_bytes_raw())

    @classmethod
    def parse(cls, s: str) -> X25519Identity:
        return cls(_bech_decode(s.strip(), "age-secret-key-"))

    def secret_string(self) -> str:
        """The `AGE-SECRET-KEY-1...` text. The only place the secret leaves this object."""
        return _bech_encode("age-secret-key-", self._key.private_bytes_raw()).upper()

    def __repr__(self) -> str:
        return "X25519Identity(<hidden>)"

    def recipient(self) -> X25519Recipient:
        return X25519Recipient(self._key.public_key().public_bytes_raw())

    def unwrap(self, st: Stanza) -> bytes | None:
        if len(st.args) != 2 or len(st.body) != 32:
            raise damaged()
        share = _b64d(st.args[1])
        if len(share) != 32:
            raise damaged()
        try:
            shared = self._key.exchange(X25519PublicKey.from_public_bytes(share))
        except ValueError:
            raise damaged() from None
        if shared == bytes(32):
            raise damaged()
        pub = self._key.public_key().public_bytes_raw()
        key = _hkdf(shared, share + pub, b"age-encryption.org/v1/X25519")
        try:
            return ChaCha20Poly1305(key).decrypt(_ZERO12, st.body, None)
        except InvalidTag:
            return None


class ScryptRecipient:
    def __init__(self, passphrase: str | bytes, log2n: int = SCRYPT_LOG2N):
        if not SCRYPT_MIN <= log2n <= SCRYPT_MAX:
            raise invalid("That passphrase setting is not allowed.")
        self._pw, self._log2n = _pw(passphrase), log2n
        if not self._pw:
            raise invalid("A passphrase cannot be empty.")

    def __repr__(self) -> str:
        return "ScryptRecipient(<hidden>)"

    def wrap(self, file_key: bytes) -> Stanza:
        salt = os.urandom(16)
        key = _scrypt(self._pw, salt, self._log2n)
        return Stanza(
            ("scrypt", _b64e(salt).decode(), str(self._log2n)),
            ChaCha20Poly1305(key).encrypt(_ZERO12, file_key, None),
        )


class ScryptIdentity:
    stanza_type = "scrypt"

    def __init__(self, passphrase: str | bytes):
        self._pw = _pw(passphrase)

    def __repr__(self) -> str:
        return "ScryptIdentity(<hidden>)"

    def unwrap(self, st: Stanza) -> bytes | None:
        if (
            len(st.args) != 3
            or len(st.body) != 32
            or not re.fullmatch(r"[1-9][0-9]{0,2}", st.args[2])
        ):
            raise damaged()
        salt, log2n = _b64d(st.args[1]), int(st.args[2])
        if len(salt) != 16 or not SCRYPT_MIN <= log2n <= SCRYPT_MAX:
            raise damaged()  # before any scrypt work: a hostile file cannot make us burn memory
        try:
            return ChaCha20Poly1305(_scrypt(self._pw, salt, log2n)).decrypt(_ZERO12, st.body, None)
        except InvalidTag:
            return None


# ---- header ----------------------------------------------------------------------------------


def _header(stanzas: Sequence[Stanza], file_key: bytes) -> bytes:
    out = bytearray(INTRO + b"\n")
    for st in stanzas:
        if not st.args or not all(a and all(0x21 <= ord(c) <= 0x7E for c in a) for a in st.args):
            raise invalid("A key stanza is not valid.")
        out += b"-> " + " ".join(st.args).encode() + b"\n"
        b = _b64e(st.body)
        lines = [b[i : i + 64] for i in range(0, len(b), 64)]
        if not lines or len(lines[-1]) == 64:
            lines.append(b"")
        out += b"\n".join(lines) + b"\n"
    out += b"---"
    mac = hmac.new(_hkdf(file_key, None, b"header"), bytes(out), sha256).digest()
    return bytes(out) + b" " + _b64e(mac) + b"\n"


def _parse_header(f: BinaryIO) -> tuple[list[Stanza], bytes, bytes, int]:
    """(stanzas, MAC'd bytes, MAC, header length). Every limit is checked before anything costly."""
    head = f.read(MAX_HEADER + 1)
    pos = 0

    def line() -> tuple[bytes, int]:
        nonlocal pos
        end = head.find(b"\n", pos)
        if end < 0 or end >= MAX_HEADER:
            raise damaged()
        start, pos = pos, end + 1
        return head[start:end], start

    if line()[0] != INTRO:
        raise damaged()
    stanzas: list[Stanza] = []
    while True:
        text, start = line()
        if text.startswith(b"-> "):
            if len(stanzas) >= MAX_STANZAS:
                raise damaged()
            stanzas.append(_read_stanza(text, line))
        elif text.startswith(b"--- "):
            mac = _check_mac_line(text, stanzas)
            return stanzas, head[: start + 3], mac, pos
        else:
            raise damaged()


def _read_stanza(text: bytes, line: Callable[[], tuple[bytes, int]]) -> Stanza:
    """One `-> args` stanza: printable args, then 64-column body lines up to the short one, all
    size-capped before the base64 decode."""
    args = text[3:].split(b" ")
    if not all(a and all(0x21 <= c <= 0x7E for c in a) for a in args):
        raise damaged()
    parts = []
    while True:
        part, _ = line()
        if len(part) > 64:
            raise damaged()
        parts.append(part)
        if len(part) < 64:
            break
    if sum(map(len, parts)) > MAX_BODY * 4 // 3 + 4:
        raise damaged()
    return Stanza(tuple(a.decode() for a in args), _b64d(b"".join(parts)))


def _check_mac_line(text: bytes, stanzas: list[Stanza]) -> bytes:
    """The `--- mac` line's MAC, after the checks that need every stanza: 32 bytes, a stanza
    at least, and no exclusive type beside another."""
    mac = _b64d(text[4:])
    if len(mac) != 32 or not stanzas:
        raise damaged()
    if len(stanzas) > 1 and any(s.type in EXCLUSIVE_TYPES for s in stanzas):
        raise damaged()
    return mac


def _file_key(
    stanzas: list[Stanza], signed: bytes, mac: bytes, identities: Sequence[Identity]
) -> bytes:
    held = {i.stanza_type for i in identities}
    for st in stanzas:
        for ident in identities:
            if ident.stanza_type != st.type:
                continue
            key = ident.unwrap(st)
            if key is None:
                continue
            if len(key) != 16:
                raise damaged()
            want = hmac.new(_hkdf(key, None, b"header"), signed, sha256).digest()
            if not hmac.compare_digest(want, mac):
                raise damaged()
            return key
    raise _err("sealed_wrong_key" if any(s.type in held for s in stanzas) else "sealed_no_key")


# ---- payload ---------------------------------------------------------------------------------


def _nonce(i: int, last: bool) -> bytes:
    return i.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


class _Encoder:
    """Header, nonce, then STREAM chunks, handed to `sink`. The last chunk is held back until
    `finish`, so it is never empty unless the whole payload is."""

    def __init__(self, recipients: Sequence[Recipient], sink: Callable[[bytes], object]):
        if not recipients:
            raise invalid("A sealed file needs at least one key.")
        file_key = os.urandom(16)
        stanzas = [r.wrap(file_key) for r in recipients]
        if len(stanzas) > 1 and any(s.type in EXCLUSIVE_TYPES for s in stanzas):
            raise invalid("A passphrase cannot be combined with another key in one file.")
        if len(stanzas) > MAX_STANZAS:
            raise invalid("Too many keys for one file.")
        nonce = os.urandom(16)
        sink(_header(stanzas, file_key) + nonce)
        self._aead = ChaCha20Poly1305(_hkdf(file_key, nonce, b"payload"))
        self._sink, self._n, self._buf = sink, 0, bytearray()

    def _emit(self, chunk) -> None:
        self._sink(self._aead.encrypt(_nonce(self._n, False), chunk, None))
        self._n += 1

    def write(self, data) -> None:
        """Seals every chunk that cannot be the last (more bytes are known to follow) straight from
        the caller's buffer, copying only the tail that must wait."""
        mv = memoryview(data).cast("B")
        pos = 0
        if self._buf:
            need = CHUNK - len(self._buf)
            if len(mv) <= need:
                self._buf += mv
                return
            self._buf += mv[:need]
            self._emit(self._buf)
            self._buf.clear()
            pos = need
        while len(mv) - pos > CHUNK:
            self._emit(mv[pos : pos + CHUNK])
            pos += CHUNK
        self._buf += mv[pos:]

    def finish(self) -> None:
        self._sink(self._aead.encrypt(_nonce(self._n, True), self._buf, None))
        self._buf.clear()


class _Decoder:
    """Authenticates the header and the final chunk at open (this fixes the length and catches
    truncation); `chunk(i)` then returns chunk i's plaintext only after its tag verifies."""

    def __init__(self, f: BinaryIO, identities: Sequence[Identity]):
        self._f, self._cache = f, (-1, b"")
        stanzas, signed, mac, hlen = _parse_header(f)
        key = _file_key(stanzas, signed, mac, identities)
        f.seek(0, os.SEEK_END)
        ct_len = f.tell() - hlen - 16
        f.seek(hlen)
        nonce = f.read(16)
        if len(nonce) != 16 or ct_len < TAG:
            raise damaged()
        self._aead = ChaCha20Poly1305(_hkdf(key, nonce, b"payload"))
        self._base = hlen + 16
        self.nchunks = -(-ct_len // CT)
        self._last_ct = ct_len - (self.nchunks - 1) * CT
        if self.nchunks > 1 and self._last_ct == TAG:
            raise damaged()  # an empty last chunk is allowed only for an empty payload
        self.length = (self.nchunks - 1) * CHUNK + len(self.chunk(self.nchunks - 1))

    def chunk(self, i: int) -> bytes:
        if self._cache[0] == i:
            return self._cache[1]
        last = i == self.nchunks - 1
        want = self._last_ct if last else CT
        self._f.seek(self._base + i * CT)
        data = self._f.read(want)
        if len(data) != want:
            raise damaged()
        try:
            pt = self._aead.decrypt(_nonce(i, last), data, None)
        except InvalidTag:
            raise damaged() from None
        self._cache = (i, pt)
        return pt


# ---- file objects ----------------------------------------------------------------------------


class SealedWriter(io.RawIOBase):
    """A write-only, non-seekable file: `zipfile.ZipFile(writer, "w")` streams through it. The
    ciphertext goes to `<path>.tmp`; `close()` seals the last chunk, fsyncs and renames. An
    exception inside `with`, or `abort()`, leaves nothing at `path`."""

    def __init__(self, path: str | os.PathLike, recipients: Sequence[Recipient]):
        super().__init__()
        self._path = Path(path)
        self._tmp = self._path.with_name(self._path.name + ".tmp")
        # the writer keeps the file open until close() or abort()
        self._f = open(self._tmp, "wb", buffering=1 << 20)  # noqa: SIM115  # 1 MiB writes: about 2x the disk rate
        try:
            self._enc = _Encoder(recipients, self._f.write)
        except BaseException:
            self._discard()
            raise

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def readable(self) -> bool:
        return False

    def seek(self, *a):
        raise io.UnsupportedOperation("seek")

    def tell(self):
        raise io.UnsupportedOperation("tell")

    def write(self, data) -> int:
        if self.closed:
            raise ValueError("write to closed file")
        n = len(data) if not isinstance(data, memoryview) else data.nbytes
        self._enc.write(data)
        return n

    def close(self) -> None:
        if self.closed:
            return
        try:
            self._enc.finish()
            self._f.flush()
            os.fsync(self._f.fileno())
            self._f.close()
            for attempt in range(atomic.REPLACE_TRIES):
                try:
                    os.replace(self._tmp, self._path)
                    break
                except PermissionError:  # Windows: another program holds the file
                    if attempt == atomic.REPLACE_TRIES - 1:
                        raise
                    time.sleep(0.05 * 2**attempt)
        except BaseException:
            self._discard()
            raise
        finally:
            super().close()

    def _discard(self) -> None:
        with contextlib.suppress(OSError):
            self._f.close()
        self._tmp.unlink(missing_ok=True)

    def abort(self) -> None:
        if not self.closed:
            self._discard()
            super().close()

    def __exit__(self, et, ev, tb) -> None:
        self.abort() if et else self.close()

    def __del__(self) -> None:  # never commit a half-written file from the garbage collector
        with contextlib.suppress(Exception):
            self.abort()


class SealedReader(io.RawIOBase):
    """A read-only seekable file. No plaintext byte is returned before its chunk's tag verifies."""

    def __init__(self, path: str | os.PathLike, identities: Sequence[Identity]):
        super().__init__()
        self._f = open(path, "rb")  # noqa: SIM115  # the reader streams from it until close()
        try:
            self._d = _Decoder(self._f, list(identities))
        except BaseException:
            self._f.close()
            raise
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        base = (0, self._pos, self._d.length)[whence]
        if base + offset < 0:
            raise ValueError("negative seek position")
        self._pos = base + offset
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if self.closed:
            raise ValueError("read of closed file")
        end = self._d.length if size is None or size < 0 else min(self._pos + size, self._d.length)
        out = []
        while self._pos < end:
            i, off = divmod(self._pos, CHUNK)
            piece = memoryview(self._d.chunk(i))[off : off + end - self._pos]  # no per-piece copy
            out.append(piece)
            self._pos += len(piece)
        return out[0].obj if len(out) == 1 and len(out[0]) == len(out[0].obj) else b"".join(out)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            self._f.close()
        super().close()


# ---- whole-file helpers ----------------------------------------------------------------------


def seal_bytes(data: bytes, recipients: Sequence[Recipient]) -> bytes:
    out: list[bytes] = []
    enc = _Encoder(recipients, out.append)
    enc.write(data)
    enc.finish()
    return b"".join(out)  # a list, not one growing bytearray: avoids repeated reallocation copies


def open_bytes(blob: bytes, identities: Sequence[Identity]) -> bytes:
    d = _Decoder(io.BytesIO(blob), list(identities))
    return b"".join(d.chunk(i) for i in range(d.nchunks))


def verify(path: str | os.PathLike, identities: Sequence[Identity]) -> None:
    """A full sequential pass: every chunk's tag. Raises a `sealed_*` VaultError, else returns."""
    with SealedReader(path, identities) as r:
        for i in range(r._d.nchunks):
            r._d.chunk(i)


def read_stanzas(path: str | os.PathLike) -> list[Stanza]:
    """The key stanzas in the header of the file at `path`, parsed under the reading limits and
    NOT authenticated (the header MAC needs a file key): use it to learn which kinds of key a file
    has, never to trust a key id in it. Raises `sealed_damaged` for a header that does not parse."""
    with open(path, "rb") as f:
        return _parse_header(f)[0]
