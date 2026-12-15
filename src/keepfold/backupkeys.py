"""R37 T2: the recovery identity, the passphrase rules and the keyring behind sealed backups.

Everything here plugs into `keepfold.seal` (age v1) through its recipient and identity objects;
`seal.py` is not changed. A "stanza type" is a recipient class (`wrap`) plus an identity class
(`stanza_type`, `unwrap`) defined here.

Keys (R37-PLAN D3, D5):
- The recovery identity is one age X25519 key pair. The private half (`AGE-SECRET-KEY-1...`) lives
  in `credstore` under `backup-recovery`; the public half (`age1...`) is written to config.yaml
  `backup.recovery`. The passphrase-sealed copy of the private half is `recovery-identity.age`, a
  standard scrypt age file (`age -d` opens it).
- A PORTABLE file carries its own key: the recovery X25519 stanza plus a `keepfold-identity`
  stanza, so the passphrase opens it anywhere. It cannot be shredded.
- A SHREDDABLE file carries exactly one `keepfold-keyring <kid>` stanza (or `keepfold-subject
  <kid> <salt>`). Its file key exists only in the keyring; shredding the key makes the file
  unreadable. The claim is exactly the one in docs/PRIVACY.md: copies of the keyring file made
  before a shred, or portable backups, still open.

`keepfold-identity` stanza layout:
    -> keepfold-identity <b64 ephemeral share>
    body = 32 bytes + the bytes of `recovery-identity.age`
  The first 32 bytes are the file key wrapped to the recovery public key exactly as age's X25519
  stanza body (the stanza's args hold the share). The rest is the scrypt-sealed recovery private
  key, copied unchanged. The passphrase opens the sealed copy (one scrypt run), the private key
  then unwraps the file key. The sealed copy is the stored file, so no passphrase is needed when a
  backup is written (automatic backups stay headless). The body is about 330 bytes, far below
  seal.py's 64 KiB body limit; a larger sealed copy (more than 2 KiB) is refused.

`keepfold-keyring <kid>`: body = the file key under ChaCha20-Poly1305 with a key HKDF-derived
from the keyring key (salt = the kid bytes, info `keepfold-keyring`) and a zero nonce. Each
keyring key wraps exactly one file key, so the zero nonce is never reused.

`keepfold-subject <kid> <b64 salt>`: the same, but the keyring key is a per-subject key that wraps
many file keys, so the wrapping key is HKDF(subject key, salt = the stanza's fresh random 16-byte
salt, info `keepfold-subject`) and the zero nonce is safe because that key is used once.

This module logs nothing, reads no env var and no argv; no error text holds a passphrase, key,
file key or file name from the user.
"""

from __future__ import annotations

import base64
import binascii
import enum
import getpass
import json
import os
import re
import secrets
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from datetime import date
from importlib.metadata import entry_points
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from keepfold import atomic, credstore, seal, taint
from keepfold.seal import (
    INTRO,
    Identity,
    Recipient,
    ScryptIdentity,
    ScryptRecipient,
    Stanza,
    X25519Identity,
    X25519Recipient,
    _b64d,
    _b64e,
    _file_key,
    _header,
    _parse_header,
    damaged,
    open_bytes,
    seal_bytes,
)
from keepfold.vault import VaultError, invalid

CRED_NAME = "backup-recovery"
IDENTITY_FILE = "recovery-identity.age"
KEYRING_FILE = "backup-keyring.age"
IDENTITY, KEYRING, SUBJECT = "keepfold-identity", "keepfold-keyring", "keepfold-subject"
MIN_CHARS, MIN_DISTINCT, MAX_BYTES = 14, 6, 1024
MAX_SEALED_IDENTITY = 2048
_KID = re.compile(r"[0-9a-f]{16}")
_ZERO12 = bytes(12)

_MSG = {
    "sealed_shredded": "This backup's key was shredded on {date}, so it can no longer be opened.",
    "sealed_needs_keyring": "This backup can be opened only with its key file, keyring.age, from "
    "the backup folder. Put that file beside it and try again.",
    "sealed_kms": "This backup needs Keepfold Business to reach its key service.",
}


def _kid_ok(kid: str) -> str:
    if not isinstance(kid, str) or not _KID.fullmatch(kid):
        raise invalid("A key id is 16 lowercase hex characters.")
    return kid


def new_kid() -> str:
    return secrets.token_hex(8)


def _wrap_key(key: bytes, salt: bytes, info: bytes) -> ChaCha20Poly1305:
    return ChaCha20Poly1305(HKDF(SHA256(), 32, salt, info).derive(key))


# ---- passphrase ------------------------------------------------------------------------------


def _nfc(p: str) -> str:
    if not isinstance(p, str):
        raise invalid("A passphrase is text.")
    return unicodedata.normalize("NFC", p)


def validate_passphrase(p: str) -> str:
    """The NFC form of `p`, or a VaultError. NIST SP 800-63B: at least 14 characters after NFC, at
    least 6 different characters, at most 1,024 bytes of UTF-8, and no composition rules. Limit:
    this checks shape, not guessability; a long common phrase passes. Error texts never hold `p`."""
    n = _nfc(p)
    if not n:
        raise invalid("A passphrase cannot be empty.")
    try:
        size = len(n.encode("utf-8"))
    except UnicodeEncodeError:
        raise invalid("A passphrase must be valid text.") from None
    if len(n) < MIN_CHARS:
        raise invalid(f"A passphrase needs at least {MIN_CHARS} characters.")
    if len(set(n)) < MIN_DISTINCT:
        raise invalid(f"A passphrase needs at least {MIN_DISTINCT} different characters.")
    if size > MAX_BYTES:
        raise invalid(f"A passphrase can be at most {MAX_BYTES} bytes.")
    return n


def prompt_passphrase(confirm: bool, stdin: bool = False) -> str:
    """A passphrase typed at a no-echo prompt (`getpass`), or one line from stdin (`stdin=True`,
    for scripts). Never argv or an environment variable. `confirm=True` (setup, change) asks twice,
    checks they match and applies `validate_passphrase`; `confirm=False` (opening a backup) asks
    once and only NFC-normalises, so a passphrase made under older rules still opens its files.
    With `stdin=True` the confirmation is not asked: the script owns the line."""
    if stdin:
        line = sys.stdin.readline()
        p = line[:-1].removesuffix("\r") if line.endswith("\n") else line
        return validate_passphrase(p) if confirm else _nfc(p)
    p = getpass.getpass("Passphrase: ")
    if not confirm:
        return _nfc(p)
    p = validate_passphrase(p)
    if _nfc(getpass.getpass("Type it again: ")) != p:
        raise invalid("The two passphrases do not match.")
    return p


# ---- the recovery identity -------------------------------------------------------------------


def _stored() -> X25519Identity | None:
    raw = credstore.get(CRED_NAME)
    if raw is None:
        return None
    try:
        return X25519Identity.parse(raw.decode("ascii"))
    except VaultError, UnicodeDecodeError:
        raise VaultError(
            "credstore_error", "The stored recovery key is damaged; Keepfold leaves it as it is."
        ) from None


def _sealed_copy(passphrase: str, secret: str) -> bytes:
    rcp = ScryptRecipient(passphrase, log2n=seal.SCRYPT_LOG2N)  # read at call time: tests lower it
    return seal_bytes(secret.encode("ascii"), [rcp])


def setup(passphrase: str, *, folder: Path) -> tuple[str, str]:
    """Make the recovery identity. Writes the private half to credstore (`backup-recovery`),
    `recovery-identity.age` (a standard scrypt age file) into `folder`, and the public half to
    config.yaml `backup.recovery`. Returns (public key `age1...`, recovery key
    `AGE-SECRET-KEY-1...`): the caller shows the second once and keeps neither. Refuses when a
    recovery key already exists: replacing it would orphan every backup sealed to it. Limit: the
    passphrase rules are shape checks only; a lost passphrase with no device and no written
    recovery key cannot be recovered by anyone."""
    pw = validate_passphrase(passphrase)
    if credstore.get(CRED_NAME) is not None:
        raise VaultError("backup_key_exists", "A recovery key already exists on this device.")
    if (folder / IDENTITY_FILE).exists():  # a new device: overwriting it could orphan the keyring
        raise VaultError(
            "backup_key_exists",
            "That backup folder already holds a recovery key "
            "file. Restore with it instead of making a new one.",
        )
    ident = X25519Identity.generate()
    secret, public = ident.secret_string(), str(ident.recipient())
    folder.mkdir(parents=True, exist_ok=True)
    atomic.replace(folder / IDENTITY_FILE, _sealed_copy(pw, secret))
    credstore.put(CRED_NAME, secret.encode("ascii"))
    taint.write_config(lambda cfg: {"backup": {**(cfg.get("backup") or {}), "recovery": public}})
    return public, secret


def _open_identity_file(passphrase: str, folder: Path) -> X25519Identity:
    try:
        blob = (folder / IDENTITY_FILE).read_bytes()
    except OSError:
        raise VaultError(
            "sealed_no_key", "No recovery-identity.age was found in that folder."
        ) from None
    secret = open_bytes(blob, [ScryptIdentity(_nfc(passphrase))])  # sealed_wrong_key when wrong
    try:
        return X25519Identity.parse(secret.decode("ascii"))
    except VaultError, UnicodeDecodeError:
        raise damaged() from None


def check(passphrase: str, *, folder: Path) -> bool:
    """True when `passphrase` opens `recovery-identity.age` in `folder` (no restore needed). False
    for a wrong passphrase; a missing or damaged file raises."""
    try:
        _open_identity_file(passphrase, folder)
    except VaultError as e:
        if e.code == "sealed_wrong_key":
            return False
        raise
    return True


def change_passphrase(old: str, new: str, *, folder: Path) -> None:
    """Re-seal `recovery-identity.age` under `new` (checked by `validate_passphrase`). The recovery
    key itself does not change, so credstore and config.yaml stay as they are. Limit: backups made
    earlier keep the old sealed copy in their header, so the old passphrase still opens them until
    `rekey_header` rewrites each. A wrong `old` raises `sealed_wrong_key`."""
    npw = validate_passphrase(new)
    ident = _open_identity_file(old, folder)
    atomic.replace(folder / IDENTITY_FILE, _sealed_copy(npw, ident.secret_string()))


# ---- the keepfold-identity stanza ------------------------------------------------------------


class IdentityRecipient:
    """PORTABLE's second stanza: the file key wrapped to the recovery public key, carrying the
    passphrase-sealed private key (`sealed`, the bytes of `recovery-identity.age`)."""

    def __init__(self, recovery: X25519Recipient, sealed: bytes):
        if not sealed.startswith(INTRO) or len(sealed) > MAX_SEALED_IDENTITY:
            raise invalid("That sealed recovery key is not valid.")
        self._rec, self._sealed = recovery, bytes(sealed)

    def wrap(self, file_key: bytes) -> Stanza:
        x = self._rec.wrap(file_key)
        return Stanza((IDENTITY, x.args[1]), x.body + self._sealed)


class PassphraseIdentity:
    """Opens a `keepfold-identity` stanza with the passphrase (one scrypt run per file). A wrong
    passphrase gives None, so the final error is `sealed_wrong_key`."""

    stanza_type = IDENTITY

    def __init__(self, passphrase: str):
        self._pw = _nfc(passphrase)

    def __repr__(self) -> str:
        return "PassphraseIdentity(<hidden>)"

    def unwrap(self, st: Stanza) -> bytes | None:
        if len(st.args) != 2 or not 32 < len(st.body) <= 32 + MAX_SEALED_IDENTITY:
            raise damaged()
        try:
            secret = open_bytes(st.body[32:], [ScryptIdentity(self._pw)])
            ident = X25519Identity.parse(secret.decode("ascii"))
        except VaultError as e:
            if e.code == "sealed_wrong_key":
                return None
            raise damaged() from None
        except UnicodeDecodeError:
            raise damaged() from None
        key = ident.unwrap(Stanza(("X25519", st.args[1]), st.body[:32]))
        if key is None:
            raise damaged()
        return key


class _FileIdentity:
    """X25519 stanzas, through `recovery-identity.age` and the passphrase (opened on first use)."""

    stanza_type = "X25519"

    def __init__(self, passphrase: str, folder: Path):
        self._pw, self._dir, self._ident = passphrase, folder, None

    def unwrap(self, st: Stanza) -> bytes | None:
        if self._ident is None:
            try:
                self._ident = _open_identity_file(self._pw, self._dir)
            except VaultError:
                self._ident = False
        return self._ident.unwrap(st) if self._ident else None


def identities(
    passphrase: str | None = None, recovery_key: str | None = None, *, folder: Path | None = None
) -> list[Identity]:
    """The identities to try, in order: the key in credstore (no prompt), the written recovery
    key, then the passphrase, through `recovery-identity.age` in `folder` (when given) and through
    any `keepfold-identity` stanza. It never prompts; the CLI does. A malformed `recovery_key`
    raises `invalid_argument` (the key is not echoed)."""
    out: list[Identity] = []
    if (stored := _stored()) is not None:
        out.append(stored)
    if recovery_key:
        out.append(X25519Identity.parse(recovery_key))
    if passphrase is not None:
        if folder is not None:
            out.append(_FileIdentity(passphrase, folder))
        out.append(PassphraseIdentity(passphrase))
    return out


def rekey_header(
    path: str | os.PathLike,
    identities: Sequence[Identity],
    recovery: X25519Recipient,
    sealed: bytes,
) -> None:
    """Rewrite only the header of a PORTABLE file so the passphrase behind `sealed` (the new
    `recovery-identity.age` bytes) opens it. The file key is opened with `identities`; the
    `keepfold-identity` stanza is replaced, every other stanza is kept, and the nonce and payload
    bytes are copied unchanged (the temp file is in the same folder, fsynced, then os.replace
    with the retry of `atomic`). Limit: the old stanza copy is gone only from this file; the old
    passphrase still opens every copy of it made earlier (a USB stick, a cloud history)."""
    path = Path(path)
    with open(path, "rb") as f:
        stanzas, signed, mac, hlen = _parse_header(f)
        key = _file_key(stanzas, signed, mac, identities)
        if not any(s.type == IDENTITY for s in stanzas):
            raise invalid("This file carries no passphrase key, so there is nothing to rekey.")
        new = IdentityRecipient(recovery, sealed).wrap(key)
        head = _header([new if s.type == IDENTITY else s for s in stanzas], key)
        f.seek(hlen)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(head)
                while block := f.read(1 << 20):
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
        except BaseException:
            os.unlink(tmp)
            raise
    try:  # the source is closed first: Windows cannot replace an open file
        _replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _replace(tmp: str | os.PathLike, path: Path) -> None:
    for attempt in range(atomic.REPLACE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: another program holds the file
            if attempt == atomic.REPLACE_TRIES - 1:
                raise
            time.sleep(0.05 * 2**attempt)


# ---- keyring stanzas -------------------------------------------------------------------------


class KeyringRecipient:
    """`keepfold-keyring <kid>`. `key` wraps exactly one file key (see the module doc)."""

    def __init__(self, kid: str, key: bytes):
        if len(key) != 32:
            raise invalid("A keyring key is 32 bytes.")
        self._kid, self._key = _kid_ok(kid), bytes(key)

    def wrap(self, file_key: bytes) -> Stanza:
        body = _wrap_key(self._key, bytes.fromhex(self._kid), b"keepfold-keyring").encrypt(
            _ZERO12, file_key, None
        )
        return Stanza((KEYRING, self._kid), body)


class SubjectRecipient:
    """`keepfold-subject <kid> <b64 salt>`. `key` is a per-subject key that wraps many file keys,
    each under a fresh random salt."""

    def __init__(self, kid: str, key: bytes):
        if len(key) != 32:
            raise invalid("A subject key is 32 bytes.")
        self._kid, self._key = _kid_ok(kid), bytes(key)

    def wrap(self, file_key: bytes) -> Stanza:
        salt = os.urandom(16)
        body = _wrap_key(self._key, salt, b"keepfold-subject").encrypt(_ZERO12, file_key, None)
        return Stanza((SUBJECT, self._kid, _b64e(salt).decode()), body)


class _KeyringIdentity:
    stanza_type = KEYRING
    _argc = 2

    def __init__(self, ring: Keyring):
        self._ring = ring

    def _salt_info(self, st: Stanza) -> tuple[bytes, bytes]:
        return bytes.fromhex(st.args[1]), b"keepfold-keyring"

    def unwrap(self, st: Stanza) -> bytes | None:
        if len(st.args) != self._argc or len(st.body) != 32 or not _KID.fullmatch(st.args[1]):
            raise damaged()
        key = self._ring.get(st.args[1])  # sealed_shredded or sealed_needs_keyring
        salt, info = self._salt_info(st)
        try:
            return _wrap_key(key, salt, info).decrypt(_ZERO12, st.body, None)
        except InvalidTag:
            raise damaged() from None


class _SubjectIdentity(_KeyringIdentity):
    stanza_type = SUBJECT
    _argc = 3

    def _salt_info(self, st: Stanza) -> tuple[bytes, bytes]:
        salt = _b64d(st.args[2])
        if len(salt) != 16:
            raise damaged()
        return salt, b"keepfold-subject"


def keyring_identities(ring: Keyring) -> list[Identity]:
    """The identities that open `keepfold-keyring` and `keepfold-subject` stanzas from `ring`."""
    return [_KeyringIdentity(ring), _SubjectIdentity(ring)]


# ---- modes -----------------------------------------------------------------------------------


class Mode(enum.Flag):
    """A file is PORTABLE or SHREDDABLE, never both."""

    PORTABLE = 1
    SHREDDABLE = 2


def recipients_for(
    mode: Mode,
    *,
    recovery: X25519Recipient | None = None,
    sealed_identity: bytes | None = None,
    keyring_key: tuple[str, bytes] | None = None,
    subject_key: tuple[str, bytes] | None = None,
    extra: Iterable[Recipient] = (),
) -> list[Recipient]:
    """The recipients for one sealed file. PORTABLE: `recovery` plus a `keepfold-identity` stanza
    (from `sealed_identity`), plus `extra` (a KMS stanza in ee). SHREDDABLE: exactly one of
    `keyring_key=(kid, key)` or `subject_key=(kid, key)` and nothing else. Any mix, a missing
    part or a combined mode raises `invalid_argument` here, before a byte is written. Limit: this
    cannot stop a caller that builds recipients by hand and hands them to seal.py directly."""
    extra = list(extra)
    if mode == Mode.PORTABLE:
        if recovery is None or sealed_identity is None or keyring_key or subject_key:
            raise invalid(
                "A portable file needs the recovery key and its sealed copy, and no shreddable key."
            )
        return [recovery, IdentityRecipient(recovery, sealed_identity), *extra]
    if mode == Mode.SHREDDABLE:
        if recovery is not None or sealed_identity is not None or extra:
            raise invalid("A shreddable file cannot also carry a portable key.")
        if (keyring_key is None) == (subject_key is None):
            raise invalid("A shreddable file needs exactly one keyring key or subject key.")
        if keyring_key is not None:
            return [KeyringRecipient(*keyring_key)]
        return [SubjectRecipient(*subject_key)]
    raise invalid("A file is either portable or shreddable, not both.")


# ---- the keyring -----------------------------------------------------------------------------


def default_live() -> Path:
    return Path.home() / ".keepfold" / "keys" / KEYRING_FILE


class Keyring:
    """kid -> {key (32 bytes), covers (space ids), made (date)}, a shredded list {kid: date} and a
    `gen` counter, as JSON inside an age file sealed to `recipients` (the recovery public key; a
    KMS stanza joins later). Two copies: `live` and `escrow` (a path the caller gives, or None).
    Every `add` and `shred` rewrites live first, then escrow, each atomically. A crash between the
    two leaves live newer; `load` takes the higher `gen` and sets `source`. Limits: this object is
    not safe for two processes at once (the caller holds the vault lock); a copy of the keyring file
    made before a shred still holds the shredded key, and nothing here can reach it."""

    def __init__(
        self,
        live: Path,
        escrow: Path | None,
        recipients: Sequence[Recipient],
        state: dict,
        source: str,
    ):
        self._live, self._escrow, self._rcp = Path(live), escrow, list(recipients)
        self._s, self.source = state, source

    @classmethod
    def load(
        cls,
        live: Path | None = None,
        escrow: Path | None = None,
        *,
        identities: Sequence[Identity],
        recipients: Sequence[Recipient],
    ) -> Keyring:
        """The copy with the higher `gen` (live on a tie); `source` is "live", "escrow" or "new"
        (neither file exists: an empty keyring, gen 0). A copy that cannot be opened is skipped
        when the other can; if every existing copy fails, the first error is raised."""
        live = Path(live) if live else default_live()
        found, first = [], None
        for name, p in (("live", live), ("escrow", escrow)):
            if p is None or not Path(p).exists():
                continue
            try:
                found.append(
                    (_parse_state(open_bytes(Path(p).read_bytes(), list(identities))), name)
                )
            except VaultError as e:
                first = first or e
        if not found:
            if first:
                raise first
            return cls(live, escrow, recipients, {"gen": 0, "keys": {}, "shredded": {}}, "new")
        state, source = max(found, key=lambda t: t[0]["gen"])  # max is first-wins: live on a tie
        return cls(live, escrow, recipients, state, source)

    @property
    def gen(self) -> int:
        return self._s["gen"]

    @property
    def shredded(self) -> dict[str, str]:
        """kid -> the date it was shredded (a copy)."""
        return dict(self._s["shredded"])

    def kids(self) -> list[str]:
        return list(self._s["keys"])

    def covers(self, kid: str) -> list[str]:
        e = self._s["keys"].get(kid)
        if e is None:
            raise self._missing(kid)
        return list(e["covers"])

    def _missing(self, kid: str) -> VaultError:
        if kid in self._s["shredded"]:
            return VaultError(
                "sealed_shredded", _MSG["sealed_shredded"].format(date=self._s["shredded"][kid])
            )
        return VaultError("sealed_needs_keyring", _MSG["sealed_needs_keyring"])

    def get(self, kid: str) -> bytes:
        """The key for `kid`. A shredded kid raises `sealed_shredded` (with the date), a kid in
        neither list raises `sealed_needs_keyring`."""
        e = self._s["keys"].get(kid)
        if e is None:
            raise self._missing(kid)
        return e["key"]

    def add(self, covers: Iterable[str], *, kid: str | None = None) -> tuple[str, bytes]:
        """Mint a random 32-byte key under `kid` (default: 16 random hex characters), record the
        space ids it `covers` (ids only, never names) and persist both copies. Returns (kid, key).
        An existing or shredded kid is refused: a key wraps one file key (a subject key, many)."""
        kid = new_kid() if kid is None else _kid_ok(kid)
        if kid in self._s["keys"] or kid in self._s["shredded"]:
            raise invalid("That key id is already used.")
        key = secrets.token_bytes(32)
        state = self._copy()
        state["keys"][kid] = {
            "key": key,
            "covers": sorted(map(str, covers)),
            "made": date.today().isoformat(),
        }
        self._commit(state)
        return kid, key

    def shred(
        self, kids: Iterable[str], hold_check: Callable[[list[str]], bool], refusal: str
    ) -> list[str]:
        """Remove `kids` and record them in `shredded` with today's date; rewrite both copies.
        `hold_check(covers) -> bool` runs for every held kid first; any True raises
        VaultError("held", refusal) and changes nothing. A kid already gone is skipped. Returns
        the kids shredded now. Limit: files sealed under a shredded key stay on disk, unreadable."""
        todo = [k for k in dict.fromkeys(kids) if k in self._s["keys"]]
        for k in todo:
            if hold_check(list(self._s["keys"][k]["covers"])):
                raise VaultError("held", refusal)
        if not todo:
            return []
        state, today = self._copy(), date.today().isoformat()
        for k in todo:
            del state["keys"][k]
            state["shredded"][k] = today
        self._commit(state)
        return todo

    def _copy(self) -> dict:
        return {
            "gen": self._s["gen"],
            "shredded": dict(self._s["shredded"]),
            "keys": {k: dict(v) for k, v in self._s["keys"].items()},
        }

    def _commit(self, state: dict) -> None:
        state["gen"] += 1
        blob = seal_bytes(_dump_state(state), self._rcp)
        self._write(self._live, blob)
        self._s = state  # only once live holds it: a failed write loses no key the caller used
        if self._escrow is not None:
            self._write(Path(self._escrow), blob)

    @staticmethod
    def _write(path: Path, blob: bytes) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic.replace(path, blob)


def _dump_state(s: dict) -> bytes:
    keys = {
        k: {"key": base64.b64encode(v["key"]).decode(), "covers": v["covers"], "made": v["made"]}
        for k, v in s["keys"].items()
    }
    return json.dumps(
        {"gen": s["gen"], "keys": keys, "shredded": s["shredded"]}, sort_keys=True
    ).encode()


def _parse_state(raw: bytes) -> dict:
    try:
        d = json.loads(raw)
        keys = {}
        for k, v in d["keys"].items():
            key = base64.b64decode(v["key"], validate=True)
            if len(key) != 32 or not isinstance(v["covers"], list):
                raise ValueError
            keys[_kid_ok(k)] = {
                "key": key,
                "covers": [str(c) for c in v["covers"]],
                "made": str(v["made"]),
            }
        shredded = {_kid_ok(k): str(v) for k, v in d["shredded"].items()}
        if not isinstance(d["gen"], int) or d["gen"] < 0 or set(keys) & set(shredded):
            raise ValueError
    except ValueError, KeyError, TypeError, AttributeError, binascii.Error, VaultError:
        raise damaged() from None
    return {"gen": d["gen"], "keys": keys, "shredded": shredded}


# ---- KMS adapters (D4) -----------------------------------------------------------------------


class KeyWrapper(Protocol):
    """A key service adapter. Business ships them under the entry-point group `keepfold.kms`;
    core only defines the shape. `ref` is not secret; `context` binds the wrap where the service
    supports it."""

    provider: str  # "aws" | "azure" | "gcp" | "vault" | "fake"

    def ref(self) -> str: ...
    def wrap(self, file_key: bytes, context: bytes) -> bytes: ...
    def unwrap(self, blob: bytes, context: bytes) -> bytes: ...


def kms(provider: str) -> KeyWrapper:
    """The adapter for `provider`: the entry point `keepfold.kms` named `provider` must load to a
    callable that returns a `KeyWrapper`. With none installed (core without Keepfold Business)
    this raises `sealed_kms`: "This backup needs Keepfold Business to reach its key service."."""
    for ep in entry_points(group="keepfold.kms"):
        if ep.name == provider:
            return ep.load()()
    raise VaultError("sealed_kms", _MSG["sealed_kms"])
