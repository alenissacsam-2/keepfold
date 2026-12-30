"""Sign and check a `keepfold export proof` file.

The signed content is every byte of the file before the signature block. The block is the last
line of the file, `<!-- keepfold-signature {json} -->`, with `{json}` in `devicekeys.canonical`
form: `{"created", "kid", "pub", "sig", "v", "version"}`. `sig` is this device's Ed25519 signature
(the same key that signs log checkpoints) over `LABEL + canonical(the block without sig) + NUL +
the signed content`, so the key, the version and the time are covered too. The file holds the
public key, so anyone can check it offline.

What it proves: these bytes came, unchanged, from a Keepfold install holding that key. It does not
prove the learning or who the person is, and anyone can sign with a key of their own: the reader
must compare the key id (`kid`) with the one the student gave them (`expected_kid`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from keepfold import devicekeys

LABEL = b"keepfold proof v1\0"
MARK = b"<!-- keepfold-signature "
_BLOCK = re.compile(rb"<!-- keepfold-signature (\{.*\}) -->\n")
_HEX = re.compile(r"[0-9a-f]+")


@dataclass
class Result:
    valid: bool
    why: str  # when invalid: what is wrong; when valid: what was checked
    kid: str | None = None
    version: str | None = None
    created: str | None = None


def _message(meta: dict, body: bytes) -> bytes:
    return LABEL + devicekeys.canonical(meta) + b"\0" + body


def sign(body: str, key: Ed25519PrivateKey, version: str, now: datetime | None = None) -> bytes:
    """`body` (UTF-8) followed by its signature block."""
    pub = key.public_key().public_bytes_raw()
    meta = {
        "v": 1,
        "kid": devicekeys.kid_of(pub),
        "pub": pub.hex(),
        "version": version,
        "created": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    raw = body.encode()
    block = devicekeys.canonical({**meta, "sig": key.sign(_message(meta, raw)).hex()})
    return raw + MARK + block + b" -->\n"


def _bad(why: str) -> Result:
    return Result(False, why)


def verify(data: bytes, expected_kid: str | None = None) -> Result:
    """Check a file's signature block against its content, offline."""
    at = data.rfind(MARK)
    if at < 0:
        return _bad("no signature block: this file was not signed by Keepfold")
    body, tail = data[:at], data[at:]
    m = _BLOCK.fullmatch(tail)
    try:
        meta = json.loads(m.group(1)) if m else None
    except ValueError:
        meta = None
    if (
        not isinstance(meta, dict)
        or devicekeys.canonical(meta) != m.group(1)  # one spelling only
        or meta.get("v") != 1
        or not all(
            isinstance(meta.get(k), str) for k in ("kid", "pub", "sig", "version", "created")
        )
        or set(meta) != {"v", "kid", "pub", "sig", "version", "created"}
        or not all(_HEX.fullmatch(meta[k]) for k in ("pub", "sig"))
        or len(meta["pub"]) != 64
        or len(meta["sig"]) != 128
    ):
        return _bad("the signature block is damaged")
    if meta["kid"] != devicekeys.kid_of(meta["pub"]):
        return _bad("the key id does not match the public key")
    sig = meta.pop("sig")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(meta["pub"])).verify(
            bytes.fromhex(sig), _message(meta, body)
        )
    except InvalidSignature:
        return _bad("the content or the signature was changed after Keepfold wrote it")
    who = (meta["kid"], meta["version"], meta["created"])
    if expected_kid and expected_kid != meta["kid"]:
        return Result(False, f"signed by key {meta['kid']}, not the expected {expected_kid}", *who)
    return Result(True, "the content is exactly what Keepfold signed", *who)
