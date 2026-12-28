"""Device keys, the signed device list and the sync envelope. No transport: the bundle
and its signature are bytes for a later transport to carry.

Keys: each device holds two key pairs that are never derived from each other: an
Ed25519 `device-sign` key and an X25519 `device-seal` key (an age recipient, through `seal.py`).
The private halves live in `credstore` under those two names and leave it only as a signing or an
opening call here. `kid`, a device's id, is the first 16 hex characters of SHA-256 of the raw
Ed25519 public key (it names a device in the list, the sync folder and the bundles).

The device list `<vault>/.keepfold/devices.json` holds public halves only:

    {"v": 1, "records": [{"kid", "sign_pub", "seal_pub", "name", "added_by", "added_at",
                          "revoked_at", "sig"}, ...]}

`name` is `label(kid)`, a hash that says nothing about the device: the list is copied into the
sync folder, and the name a person gives a computer stays on it (`_names_path`).
`sign_pub` and `seal_pub` are the raw 32-byte keys in lower-case hex; times are UTC
`YYYY-MM-DDTHH:MM:SSZ`. The list is append-only, and `added_by` is the kid of the device that
signed the record. A record with `revoked_at` null adds a device (the first device is signed by
itself, `added_by == kid`; every later one by an enrolled, unrevoked device). A record with
`revoked_at` set revokes: it repeats the device's kid, keys, name and `added_at`, and is signed by
an unrevoked device (a device may revoke itself). A revocation is a new record, never an edit.

Signed form. `sig` is the Ed25519 signature, in hex, over
`b"keepfold device-list v1\\0" + canonical(record without "sig")`, where `canonical` is
`json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`:
keys sorted, no spaces, UTF-8, the record's exact fields and no others. `devices()` checks every
record in order and refuses the whole list (`devices_damaged`) when one has an unknown or malformed
field, a signer that is unknown or was revoked before that record, or a signature that fails. A list
that does not verify is never partly used. All writes go through `Vault.write_text` (lock, temp
file, `os.replace` with retry).

Pairing. A second device `enrol`s into a pending entry (its public halves, unsigned, nowhere
stored) that travels to an enrolled device by whatever means. The new device (guest G) commits to
its entry and a secret `r` (`pairing_commit`); the enrolled device (host A) answers with a fresh
nonce `n`; G then reveals `r`, and both compute `pairing_code2`: 6 decimal digits from SHA-256 of
both devices' public keys, `n` and `r` (a short authentication string with a commitment, so
nobody can grind a key to match it: whoever speaks last committed first). `approve` signs the
entry only when the code the user typed on A matches. One attempt succeeds for an attacker with
probability 10^-6; the callers cap the challenges A issues (`keepfold.sync.pairing`).

Envelope. `seal_for_devices` seals data as an age file to every unrevoked device's `seal_pub`
(this device included) and signs SHA-256 of `b"keepfold device-bundle v1\\0" + kind + b"\\0" + the
whole age file` with `device-sign`. `open_from_device` checks the signer against the list and the
signature before it decrypts anything, refuses an unknown or revoked signer (`bundle_signer`),
a bad signature or a kind other than the one signed (`bundle_signature`), and only then opens with
this device's `device-seal`. A `keys` bundle carries `tombstone.export_keys()`.

Two devices that each add or revoke before seeing the other's record leave lists that share a
prefix and differ after it. `merge_lists` joins them the same way on every device: the shared
prefix,
then the records after it one at a time, a revocation before an addition and otherwise by hash,
each admitted only if the list rules accept it at that point (a record signed by a device revoked
earlier in the merge is dropped, so a revocation always wins).

Revocation does not reach back: a revoked device keeps every bundle it already received, and only
bundles sealed after the revocation leave it out.

No error text and no log line holds a private key, a redaction key or bundle plaintext; this
module logs nothing.
"""

from __future__ import annotations

import hmac
import json
import platform
import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from keepfold import atomic, credstore, seal, tombstone
from keepfold.vault import Vault, VaultError, invalid

SIGN_NAME = "device-sign"
SEAL_NAME = "device-seal"
KINDS = ("events", "pages", "keys", "snapshot", "bundle", "ack")
ENTRY_LABEL = b"keepfold device-list v1\0"
BUNDLE_LABEL = b"keepfold device-bundle v1\0"
COMMIT_LABEL = b"keepfold pairing commit v2\0"
CODE2_LABEL = b"keepfold pairing code v2\0"
LABEL_PREFIX = b"keepfold device label v1\0"
FIELDS = {"kid", "sign_pub", "seal_pub", "name", "added_by", "added_at", "revoked_at"}
_HEX32 = re.compile(r"[0-9a-f]{64}")
_KID = re.compile(r"[0-9a-f]{16}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
NAME_MAX = 64


def _msg(code: str, text: str) -> VaultError:
    return VaultError(code, text)


def _damaged() -> VaultError:
    return _msg(
        "devices_damaged",
        "This vault's list of devices is damaged or was changed, so Keepfold will not use it.",
    )


def _not_enrolled() -> VaultError:
    return _msg(
        "device_not_enrolled",
        "This computer is not an enrolled device of this vault, or it was revoked.",
    )


def canonical(record: dict) -> bytes:
    """The bytes a record is signed over (without the label): see the module doc."""
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def kid_of(sign_pub: bytes | str) -> str:
    raw = bytes.fromhex(sign_pub) if isinstance(sign_pub, str) else sign_pub
    return sha256(raw).hexdigest()[:16]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- this device's keys -----------------------------------------------------------------------


def _keys() -> tuple[Ed25519PrivateKey, bytes, bytes]:
    """(the sign key, the seal secret, the seal public half) of this device, made on first use.
    Shortcut: two processes enrolling at the same moment can each mint a key; enrolment is a
    one-off, hand-run step."""
    out = []
    for name in (SIGN_NAME, SEAL_NAME):
        raw = credstore.get(name)
        if raw is None:
            raw = (
                (Ed25519PrivateKey if name == SIGN_NAME else X25519PrivateKey)
                .generate()
                .private_bytes_raw()
            )
            credstore.put(name, raw)
            if credstore.get(name) != raw:
                raise _msg(
                    "key_unreadable", f"{credstore.backend()} did not keep this device's key."
                )
        if len(raw) != 32:
            raise _msg(
                "key_unreadable", "This device's key is damaged; Keepfold leaves it as it is."
            )
        out.append(raw)
    sign_secret, seal_secret = out
    return (
        Ed25519PrivateKey.from_private_bytes(sign_secret),
        seal_secret,
        X25519PrivateKey.from_private_bytes(seal_secret).public_key().public_bytes_raw(),
    )


def host_name() -> str:
    """This computer's host name as a device name, cut to NAME_MAX (a Mac's can be longer)."""
    return (platform.node() or "This computer")[:NAME_MAX]


def short_kid(kid: str) -> str:
    """A device id the owner can compare across two screens: its first 4 and last 4 characters."""
    return f"{kid[:4]}-{kid[-4:]}"


def label(kid: str) -> str:
    """The name a device goes by in the list and the relay: a hash of its id, stable for the
    device and saying nothing about it. The person's own name for it stays in `_names_path`."""
    return "device-" + sha256(LABEL_PREFIX + kid.encode()).hexdigest()[:8]


def _public(sign: Ed25519PrivateKey, seal_pub: bytes) -> dict:
    sp = sign.public_key().public_bytes_raw()
    kid = kid_of(sp)
    return {"kid": kid, "sign_pub": sp.hex(), "seal_pub": seal_pub.hex(), "name": label(kid)}


def _names_path() -> Path:
    return Path.home() / ".keepfold" / "device-names.json"


def _local_names() -> dict[str, str]:
    """{kid: the name the person gave this computer}; on this computer only, never in the list
    or the relay."""
    try:
        doc = json.loads(atomic.read_text(_names_path()) or "{}")
    except ValueError:
        doc = {}
    return {k: v for k, v in doc.items() if isinstance(v, str)} if isinstance(doc, dict) else {}


def _remember_name(kid: str, name: str) -> None:
    names = _local_names()
    if names.get(kid) != name:
        path = _names_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(path, json.dumps({**names, kid: name}, sort_keys=True))


def my_entry(name: str) -> dict:
    """This device's public entry `{kid, sign_pub, seal_pub, name}` (the name is `label`, the
    given one stays here), made without a vault and never written to one: what a new device
    carries to an enrolled one (`enrol` would make a vault with no devices list this device as
    its first)."""
    sign, _, seal_pub = _keys()
    entry = _public(sign, seal_pub)
    _remember_name(entry["kid"], _name(name))
    return entry


def my_kid() -> str:
    return kid_of(_keys()[0].public_key().public_bytes_raw())


def signer(vault: Vault) -> tuple[Ed25519PrivateKey, str] | None:
    """(the sign key, kid) when this device already holds its keys and is enrolled in `vault`,
    else None. Unlike `_keys` it never makes a key: enrolment is the person's step."""
    if credstore.get(SIGN_NAME) is None or credstore.get(SEAL_NAME) is None:
        return None
    try:
        sign, _, kid, _ = _me(vault)
    except VaultError:
        return None
    return sign, kid


def own_sign_key() -> Ed25519PrivateKey:
    """This device's sign key, made if missing. A new device has no enrolment yet, so `signer` is
    None for it; it uses this key to ask to be paired over the LAN channel (`sync.lan.channel`
    mode 1), and `my_entry` puts the same key in its pending entry."""
    return _keys()[0]


def own_seal_pub() -> bytes:
    """This device's raw seal public key (32 bytes), made if missing: what a pair guest puts in
    the LAN handshake (`sync.lan.channel` mode 1)."""
    return _keys()[2]


def sign_keys(vault: Vault) -> dict[str, Ed25519PublicKey]:
    """{kid: public sign key} of every device on the vault's list, revoked ones too (revocation
    does not reach back: a revoked device's old signatures still count). Empty when there is no
    list or it is damaged."""
    try:
        devs = _verified(vault)
    except VaultError:
        return {}
    return {
        d["kid"]: Ed25519PublicKey.from_public_bytes(bytes.fromhex(d["sign_pub"])) for d in devs
    }


def my_identity() -> seal.X25519Identity:
    """The age identity of this device's seal key, to open what was sealed to it (its repr
    hides the secret)."""
    return seal.X25519Identity(_keys()[1])


def _name(name: str) -> str:
    name = " ".join(str(name).split())
    if not name or len(name) > NAME_MAX or name != name.encode("utf-8", "replace").decode():
        raise invalid(f"A device's name is 1 to {NAME_MAX} characters.")
    return name


# ---- the list ---------------------------------------------------------------------------------


def _path(vault: Vault) -> Path:
    return vault.root / ".keepfold" / "devices.json"


def _signed(sign: Ed25519PrivateKey, record: dict) -> dict:
    return {**record, "sig": sign.sign(ENTRY_LABEL + canonical(record)).hex()}


def _records(vault: Vault) -> list[dict]:
    p = _path(vault)
    if not p.is_file():
        return []
    try:
        doc = json.loads(atomic.read_text(p))
        recs = doc["records"]
        if doc["v"] != 1 or set(doc) != {"v", "records"} or not isinstance(recs, list):
            raise ValueError
    except OSError, ValueError, KeyError, TypeError:
        raise _damaged() from None
    return recs


def _body(rec: Any) -> tuple[dict, bytes]:
    """`(record without sig, sig)` once the record's shape is right; ValueError otherwise."""
    if not isinstance(rec, dict) or set(rec) != FIELDS | {"sig"}:
        raise ValueError
    sig = bytes.fromhex(rec["sig"])
    body = {k: v for k, v in rec.items() if k != "sig"}
    ok = (
        all(isinstance(body[k], str) for k in FIELDS - {"revoked_at"})
        and _KID.fullmatch(body["kid"])
        and _KID.fullmatch(body["added_by"])
        and _HEX32.fullmatch(body["sign_pub"])
        and _HEX32.fullmatch(body["seal_pub"])
        and body["kid"] == kid_of(body["sign_pub"])
        and _TIME.fullmatch(body["added_at"])
        and (
            body["revoked_at"] is None
            or (isinstance(body["revoked_at"], str) and _TIME.fullmatch(body["revoked_at"]))
        )
    )
    if not ok or not 1 <= len(body["name"]) <= NAME_MAX or len(sig) != 64:
        raise ValueError
    return body, sig


def _signing_key(devs: dict[str, dict], body: dict) -> str:
    """The sign_pub that must have signed `body` when it comes after the devices `devs`; ValueError
    when the list rules refuse the record there (the signature is not looked at)."""
    kid, signer, old = body["kid"], body["added_by"], devs.get(body["kid"])
    if body["revoked_at"] is None:
        if old is not None:
            raise ValueError  # added twice: a revoked device is never added again
        if not devs:
            if signer != kid:  # the first device signs its own entry
                raise ValueError
            return body["sign_pub"]
        return _live(devs, signer)
    if (
        old is None
        or old["revoked_at"] is not None
        or any(old[k] != body[k] for k in ("sign_pub", "seal_pub", "name", "added_at"))
    ):
        raise ValueError
    return _live(devs, signer)


def _apply(devs: dict[str, dict], body: dict) -> None:
    old = devs.get(body["kid"])
    devs[body["kid"]] = (
        {k: body[k] for k in FIELDS} if old is None else {**old, "revoked_at": body["revoked_at"]}
    )


def _verify_sig(key: str, sig: bytes, body: dict) -> None:
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
        sig, ENTRY_LABEL + canonical(body)
    )


def _replay(recs: list[dict]) -> dict[str, dict]:
    devs: dict[str, dict] = {}
    for rec in recs:
        try:
            body, sig = _body(rec)
            _verify_sig(_signing_key(devs, body), sig, body)
        except ValueError, KeyError, InvalidSignature:
            raise _damaged() from None
        _apply(devs, body)
    return devs


def verify_list(recs: list[dict]) -> list[dict]:
    """The verified devices (kid, keys, name, added_by, added_at, revoked_at), in the order they
    were added; `devices_damaged` when any record does not verify. Takes records from anywhere
    (a transport's copy of the list too): nothing but the signatures vouches for them."""
    return list(_replay(recs).values())


def _live(devs: dict[str, dict], kid: str) -> str:
    """The sign_pub of an enrolled, unrevoked device; ValueError for any other signer."""
    d = devs.get(kid)
    if d is None or d["revoked_at"] is not None:
        raise ValueError
    return d["sign_pub"]


def _verified(vault: Vault) -> list[dict]:
    return verify_list(_records(vault))


def devices(vault: Vault) -> list[dict]:
    """The verified device list, [] when the vault has none yet, each with the name this computer
    knows for it (the one given here; `label` for the others). Raises `devices_damaged`."""
    names = _local_names()
    return [{**d, "name": names.get(d["kid"], d["name"])} for d in _verified(vault)]


def list_records(vault: Vault) -> list[dict]:
    """The device list's signed records as stored, for a transport to carry; verified first."""
    recs = _records(vault)
    verify_list(recs)
    return recs


def merge_lists(a: list[dict], b: list[dict]) -> list[dict] | None:
    """One list from two lists that grew apart from a shared history, the same whichever is `a`;
    None when they share no first record (not one vault's lists). Both must verify. The shared
    prefix comes first. The records after it (both lists' tails, each once) are put in one at a
    time, always the smallest of those the list rules admit at that point: a revocation before an
    addition, then by SHA-256 of the signed record. So a revocation always wins over a later
    addition by the revoked device (that record, and what hangs on it, is admitted never), of two
    additions or revocations of one device the smaller stays, and a revocation that would leave no
    unrevoked device is left out. A record never admitted is dropped, never forced in."""
    n = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    if n == 0:
        return None
    merged = a[:n]
    devs = _replay(merged)
    left = {_rank(r): r for r in (*a[n:], *b[n:])}
    while True:
        for rank in sorted(left):  # shortcut: sorted again each pass; lists are a few records
            try:
                body, sig = _body(left[rank])
                key = _signing_key(devs, body)
                if (
                    body["revoked_at"] is not None
                    and sum(d["revoked_at"] is None for d in devs.values()) == 1
                ):
                    raise ValueError
                _verify_sig(key, sig, body)
            except ValueError, KeyError, InvalidSignature:
                continue
            merged.append(left.pop(rank))
            _apply(devs, body)
            break
        else:
            return merged


def _rank(rec: dict) -> tuple[int, str]:
    return (rec["revoked_at"] is None, sha256(canonical(rec)).hexdigest())


def reconcile(local: list[dict], remote: list[dict]) -> tuple[str, list[dict]]:
    """`(state, list)`: what `adopt_list` does with two verified lists, as a pure function. The
    list is the one to keep. Lists with no shared first record: `devices_diverged`."""
    if remote[: len(local)] == local and len(remote) > len(local):
        return "adopted", remote
    if local[: len(remote)] == remote:
        return ("same" if len(local) == len(remote) else "ahead"), local
    merged = merge_lists(local, remote)
    if merged is None:
        raise _msg(
            "devices_diverged",
            "The device list in the sync folder and this computer's list do not share "
            "one history, so neither was changed. If the folder is not yours, stop using it.",
        )
    if merged == local:  # remote's extra records were all refused
        return "ahead", local
    return ("adopted" if merged == remote else "merged"), merged


def adopt_list(vault: Vault, remote: list[dict]) -> str:
    """Bring this vault's device list and a transport's copy `remote` together. `remote` must
    verify on its own. "same": equal. "adopted": it extends ours (a device was added or revoked
    elsewhere), so ours became it. "ahead": ours extends it (the caller publishes ours, which also
    heals a rolled-back copy). "merged": each had records the other lacked, so ours became their
    `merge_lists` (the caller publishes it). Lists with no shared first record are two histories:
    `devices_diverged`, nothing written."""
    verify_list(remote)
    with vault.lock():
        local = _records(vault)
        verify_list(local)
        state, keep = reconcile(local, remote)
        if keep != local:
            _store(vault, keep)
        return state


def _store(vault: Vault, recs: list[dict]) -> None:
    vault.write_text(
        _path(vault), json.dumps({"v": 1, "records": recs}, indent=1, sort_keys=True) + "\n"
    )


def _me(vault: Vault) -> tuple[Ed25519PrivateKey, bytes, str, list[dict]]:
    """(sign key, seal secret, kid, the verified list) of this device, which must be on the list
    and unrevoked."""
    sign, seal_secret, _ = _keys()
    kid = kid_of(sign.public_key().public_bytes_raw())
    devs = _verified(vault)
    if not any(d["kid"] == kid and d["revoked_at"] is None for d in devs):
        raise _not_enrolled()
    return sign, seal_secret, kid, devs


def enrolled_kid(vault: Vault) -> str:
    """This device's kid; `device_not_enrolled` unless it is on the vault's list and unrevoked."""
    return _me(vault)[2]


# ---- enrolment, approval, revocation ----------------------------------------------------------


def enrol(vault: Vault, name: str) -> dict:
    """This device's public entry `{kid, sign_pub, seal_pub, name}`. A vault with no devices takes
    it as its first (signed by itself). Otherwise the entry is pending and nothing is written: carry
    it to an enrolled device, compare `pairing_code`, and let that device `approve` it. Asking
    again for a device already on the list returns its entry."""
    name = _name(name)
    sign, _, seal_pub = _keys()
    entry = _public(sign, seal_pub)
    _remember_name(entry["kid"], name)
    with vault.lock():
        recs = _records(vault)
        devs = verify_list(recs)
        for d in devs:
            if d["kid"] == entry["kid"]:
                return {k: d[k] for k in entry}
        if not devs:
            _store(
                vault,
                [
                    _signed(
                        sign,
                        {**entry, "added_by": entry["kid"], "added_at": _now(), "revoked_at": None},
                    )
                ],
            )
    return entry


def checked_entry(entry: Any) -> dict:  # untrusted: any shape from a pending file
    """`entry` cut down to `{kid, sign_pub, seal_pub, name}` once its keys and kid agree; any
    other shape (a pending file from outside) is `invalid_argument`."""
    try:
        e = {k: entry[k] for k in ("kid", "sign_pub", "seal_pub", "name")}
        if not (
            _HEX32.fullmatch(e["sign_pub"])
            and _HEX32.fullmatch(e["seal_pub"])
            and e["kid"] == kid_of(e["sign_pub"])
        ):
            raise ValueError
    except KeyError, TypeError, ValueError:
        raise invalid("That is not a device entry from Keepfold.") from None
    e["name"] = _name(e["name"])
    return e


def pairing_commit(entry: dict, r: bytes) -> str:
    """G's commitment (hex): SHA-256 over a fixed label, the canonical `{kid, sign_pub, seal_pub,
    name}` of its entry and the secret `r`, so the name and both keys are bound."""
    e = {k: entry[k] for k in ("kid", "sign_pub", "seal_pub", "name")}
    return sha256(COMMIT_LABEL + canonical(e) + r).hexdigest()


def pairing_code2(guest: dict, host: dict, n: bytes, r: bytes) -> str:
    """The 6 digits both screens agree on: SHA-256 over a fixed label, the guest's `sign_pub` and
    `seal_pub`, the host's, the host's nonce `n` and the guest's revealed `r`; the first 8 bytes
    mod 10^6, zero-padded. The roles are fixed (guest first), never sorted."""
    keys = b"".join(bytes.fromhex(x[k]) for x in (guest, host) for k in ("sign_pub", "seal_pub"))
    digest = sha256(CODE2_LABEL + keys + n + r).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 10**6:06d}"


def approve(vault: Vault, entry: dict, code: str, n: bytes, r: bytes) -> dict:
    """Add the pending `entry` of another device, signed by this one, when `code` (the 6 digits
    the user read off the other screen) equals `pairing_code2` of it and this device with the
    nonce `n` this device issued and the `r` the other revealed. Mismatch: `pairing_code` error,
    nothing written."""
    e = checked_entry(entry)
    sign, _, seal_pub = _keys()
    mine = _public(sign, seal_pub)
    if not hmac.compare_digest(str(code).strip().encode(), pairing_code2(e, mine, n, r).encode()):
        raise _msg(
            "pairing_code",
            "The code does not match the one on the other device, so "
            "nothing was added. Start again on both devices.",
        )
    return add_entry(vault, e)


def add_entry(vault: Vault, e: dict) -> dict:
    """Sign the checked entry `e` into the list (a device already on it is returned as it is, a
    revoked one refused). The caller has checked the pairing code: `approve`, or the LAN session
    code in `sync.pairing.approve_lan`."""
    with vault.lock():
        sign, _, kid, devs = _me(vault)
        if (old := next((d for d in devs if d["kid"] == e["kid"]), None)) is not None:
            if old["revoked_at"] is not None:
                raise _msg(
                    "device_revoked", "That device was revoked. It needs new keys to join again."
                )
            return old
        rec = {**e, "added_by": kid, "added_at": _now(), "revoked_at": None}
        _store(vault, [*_records(vault), _signed(sign, rec)])
    return rec


def revoke(vault: Vault, kid: str) -> dict:
    """Revoke device `kid` with a new signed record. Bundles sealed from now on leave it out; what
    it already received stays with it. The last unrevoked device cannot be revoked."""
    with vault.lock():
        sign, _, me, devs = _me(vault)
        target = next((d for d in devs if d["kid"] == kid and d["revoked_at"] is None), None)
        if target is None:
            raise invalid("That device is not on this vault's list, or it is revoked already.")
        if sum(d["revoked_at"] is None for d in devs) == 1:
            raise invalid(
                "That is the last device; revoking it would leave the vault with none "
                "to sign for a new one."
            )
        rec = {**{k: target[k] for k in FIELDS}, "added_by": me, "revoked_at": _now()}
        _store(vault, [*_records(vault), _signed(sign, rec)])
    return rec


# ---- the envelope -----------------------------------------------------------------------------


def _digest(kind: str, blob: bytes | Path) -> bytes:
    """What a bundle's signature covers; a file (`Path`) is hashed in chunks, so a big snapshot
    never sits in memory."""
    if kind not in KINDS:
        raise invalid(f"A bundle's kind is one of {', '.join(KINDS)}.")
    h = sha256(BUNDLE_LABEL + kind.encode() + b"\0")
    if isinstance(blob, Path):
        with open(blob, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
    else:
        h.update(blob)
    return h.digest()


def sign_file(vault: Vault, path: Path | bytes, kind: str) -> bytes:
    """This device's signature over the file `path` (or over `bytes`) and `kind` (the envelope's
    signature, for a file too big to hold as bytes). The device must be enrolled."""
    return _me(vault)[0].sign(_digest(kind, path))


def verify_file(devs: list[dict], path: Path | bytes, sig: bytes, kid: str, kind: str) -> None:
    """Check `sig` over the file `path` against device `kid` of `devs` (a verified list, see
    `verify_list`), before anything is decrypted. `bundle_signer` for an unknown or revoked
    signer, `bundle_signature` for a signature that does not match."""
    signer = next((d for d in devs if d["kid"] == kid and d["revoked_at"] is None), None)
    if signer is None:
        raise _msg(
            "bundle_signer",
            "This file comes from a device that is unknown or was revoked, so it was not opened.",
        )
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(signer["sign_pub"])).verify(
            sig, _digest(kind, path)
        )
    except InvalidSignature, ValueError, TypeError:
        raise _msg(
            "bundle_signature", "This file's signature does not match, so it was not opened."
        ) from None


def seal_for_devices(vault: Vault, data: bytes, kind: str) -> tuple[bytes, bytes]:
    """`(blob, sig)`: `data` as an age file for every unrevoked device (this one included) and this
    device's signature over the file and `kind`."""
    sign, _, _, devs = _me(vault)
    blob = seal.seal_bytes(
        data,
        [
            seal.X25519Recipient(bytes.fromhex(d["seal_pub"]))
            for d in devs
            if d["revoked_at"] is None
        ],
    )
    return blob, sign.sign(_digest(kind, blob))


def open_from_device(vault: Vault, blob: bytes, sig: bytes, kid: str, kind: str) -> bytes:
    """The data of a bundle from device `kid`. The signer is checked against the list and the
    signature against the signer before anything is decrypted."""
    digest = _digest(kind, blob)
    _, seal_secret, _ = _keys()  # a revoked device may still open what was sealed to it before
    devs = _verified(vault)
    signer = next((d for d in devs if d["kid"] == kid and d["revoked_at"] is None), None)
    if signer is None:
        raise _msg(
            "bundle_signer",
            "This bundle comes from a device that is unknown or was revoked, so it was not opened.",
        )
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(signer["sign_pub"])).verify(sig, digest)
    except InvalidSignature, ValueError, TypeError:
        raise _msg(
            "bundle_signature", "This bundle's signature does not match, so it was not opened."
        ) from None
    return seal.open_bytes(blob, [seal.X25519Identity(seal_secret)])


def send_keys(vault: Vault) -> tuple[bytes, bytes]:
    """A `keys` bundle with this device's redaction keys, for the other devices."""
    raw = tombstone.export_keys()
    if not raw:
        raise _msg("no_keys", "This device has no redaction keys yet, so there is nothing to send.")
    return seal_for_devices(vault, raw, "keys")


def receive_keys(vault: Vault, blob: bytes, sig: bytes, kid: str) -> list[str]:
    """Open a `keys` bundle and add its redaction keys to this device's; the ids it now holds."""
    return tombstone.import_keys(open_from_device(vault, blob, sig, kid, "keys"))
