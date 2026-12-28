"""The bundle: what one device writes to the relay and the others apply (see `keepfold.sync`).

A bundle is the file `<relay>/<kid>/<seq>.bundle`: one header line of JSON, then an age file.

    keepfold-bundle 1 {"signer": kid, "seq": n, "to": [kid, ...], "sig": hex}\\n<age file>

The age file is sealed to every live device (`devicekeys.seal_for_devices`, kind "bundle") and
`sig` is the sender's signature over it. Opened and unzipped (zlib), it is JSON:

    {"v": 1, "signer": kid, "seq": n, "to": [...], "prev": {kid: seq}, "t": "<UTC time>",
     "keys": {"blob": base64, "sig": hex} | absent, "events": [...], "pages": [...]}

`prev[kid]` is the number of the sender's last earlier bundle addressed to `kid` (0 for none), so
a receiver tells a bundle that has not reached it yet (stop and wait) from one it was never sent
(skip it, as the header's `to` shows) and from a replay (its number is not above the last one
applied). `keys` is `devicekeys.send_keys`: this device's forget keys, with every bundle so a
forget's text can be told on every device. A page is `{kind, id, rel, text, base}`: `base` is the
hash the sender last agreed with the relay, and the receiver writes only over a page that still
has it (`keepfold.sync.pages`).

The header is read before anything else and is only a hint; the signature covers the age file and
the plain text repeats the signer, the number and `to`, so a header changed in transit is refused
once opened. Files are size capped when read and when unzipped.
"""

from __future__ import annotations

import base64
import json
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError

from . import relay

MAGIC = b"keepfold-bundle 1 "
HEADER_MAX = 4096
PLAIN_MAX = 64 << 20  # unzipped text of one bundle
CHUNK_BYTES = 4 << 20  # text one bundle is filled to when it is written
_KID = re.compile(r"[0-9a-f]{16}")


@dataclass
class Bundle:
    signer: str
    seq: int
    to: list[str]
    prev: dict[str, int]
    t: str
    keys: dict | None = None
    events: list[dict] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)


def _damaged(name: str) -> VaultError:
    return VaultError(
        "bundle_damaged", f"{name} in the sync folder is damaged or not from Keepfold; left alone."
    )


def _header(data: bytes, name: str) -> tuple[dict, int]:
    """(the header, where the age file starts) of the first bytes of a bundle."""
    end = data.find(b"\n")
    if not data.startswith(MAGIC) or not 0 < end <= HEADER_MAX:
        raise _damaged(name)
    try:
        head = relay.loads(data[len(MAGIC) : end])
        ok = (
            isinstance(head, dict)
            and _KID.fullmatch(head["signer"])
            and type(head["seq"]) is int
            and isinstance(head["to"], list)
            and all(isinstance(k, str) and _KID.fullmatch(k) for k in head["to"])
            and isinstance(head["sig"], str)
        )
    except ValueError, KeyError, TypeError:
        ok = False
    if not ok:
        raise _damaged(name)
    return head, end + 1


def addressed_to(folder: Path, kid: str, seq: int) -> list[str] | None:
    """The `to` of a bundle's header, None when the file is missing; only a hint."""
    path = relay.bundle_path(folder, kid, seq)
    data = relay.read_head(path, HEADER_MAX + 1)
    return None if data is None else _header(data, path.name)[0]["to"]


def write(vault: Vault, folder: Path, bundle: Bundle) -> Path:
    """Seal `bundle` to every live device, sign it and put it in this device's folder of the
    relay (whole or not at all)."""
    doc = {
        "v": 1,
        "signer": bundle.signer,
        "seq": bundle.seq,
        "to": bundle.to,
        "prev": bundle.prev,
        "t": bundle.t,
        "events": bundle.events,
        "pages": bundle.pages,
    }
    if bundle.keys is not None:
        doc["keys"] = bundle.keys
    plain = zlib.compress(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode())
    blob, sig = dk.seal_for_devices(vault, plain, "bundle")
    head = {"signer": bundle.signer, "seq": bundle.seq, "to": bundle.to, "sig": sig.hex()}
    out = relay.bundle_path(folder, bundle.signer, bundle.seq)
    relay.write_bytes(out, MAGIC + json.dumps(head, separators=(",", ":")).encode() + b"\n" + blob)
    return out


def keys_part(vault: Vault) -> dict | None:
    """This device's forget keys as the nested sealed bundle `devicekeys.receive_keys` opens;
    None when this device has made none yet."""
    try:
        blob, sig = dk.send_keys(vault)
    except VaultError as e:
        if e.code == "no_keys":
            return None
        raise
    return {"blob": base64.b64encode(blob).decode(), "sig": sig.hex()}


def open_keys(vault: Vault, part: dict, signer: str) -> list[str]:
    """Add the redaction keys of a bundle's `keys` part to this device's."""
    try:
        blob, sig = base64.b64decode(part["blob"], validate=True), bytes.fromhex(part["sig"])
    except KeyError, TypeError, ValueError:
        raise _damaged("a bundle's keys") from None
    return dk.receive_keys(vault, blob, sig, signer)


def _unzip(plain: bytes, name: str) -> dict:
    inflater = zlib.decompressobj()
    try:
        text = inflater.decompress(plain, PLAIN_MAX + 1)
        doc = relay.loads(text) if len(text) <= PLAIN_MAX and inflater.eof else None
    except zlib.error, ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise _damaged(name)
    return doc


def _checked(doc: dict, kid: str, seq: int, to: list[str], name: str) -> Bundle:
    """The bundle of an opened document, when it repeats the header's signer, number and `to`
    and its parts have the right shapes."""
    prev = doc.get("prev")
    ok = (
        type(doc.get("v")) is int
        and doc["v"] == 1
        and doc.get("signer") == kid
        and type(doc.get("seq")) is int  # not True or 1.0
        and doc["seq"] == seq
        and doc.get("to") == to
        and isinstance(prev, dict)
        and all(_KID.fullmatch(k) and type(v) is int and v >= 0 for k, v in prev.items())
        and isinstance(doc.get("t"), str)
        and isinstance(doc.get("events"), list)
        and isinstance(doc.get("pages"), list)
        and isinstance(doc.get("keys", {}), dict)
    )
    if not ok:
        raise _damaged(name)
    return Bundle(kid, seq, to, prev, doc["t"], doc.get("keys"), doc["events"], doc["pages"])


def open_bundle(vault: Vault, folder: Path, kid: str, seq: int, me: str) -> Bundle | None:
    """The bundle `seq` of device `kid`, opened by this device `me`. None when it was not sealed
    to `me` (the header says so; nothing is opened). The signer and the signature are checked
    before the age file is decrypted (`devicekeys.open_from_device`: `bundle_signer`,
    `bundle_signature`); `bundle_damaged` for anything that does not fit this module doc,
    `relay_file_too_big` for a file over the cap."""
    path = relay.bundle_path(folder, kid, seq)
    data = relay.read_capped(path, relay.BUNDLE_MAX)
    if data is None:
        raise _damaged(path.name)
    head, start = _header(data, path.name)
    if head["signer"] != kid or head["seq"] != seq:
        raise _damaged(path.name)
    if me not in head["to"]:
        return None
    try:
        sig = bytes.fromhex(head["sig"])
    except ValueError:
        raise _damaged(path.name) from None
    plain = dk.open_from_device(vault, data[start:], sig, kid, "bundle")
    return _checked(_unzip(plain, path.name), kid, seq, head["to"], path.name)


def _acks_body(acks: dict[str, int]) -> bytes:
    return json.dumps({"v": 1, "acks": acks}, sort_keys=True, separators=(",", ":")).encode()


def write_acks(vault: Vault, folder: Path, me: str, acks: dict[str, int]) -> None:
    """Say how far this device applied each other device's bundles: `<relay>/<me>/acks.json`,
    signed (`devicekeys.sign_file`, kind "ack") so only a device on the list can move a bundle
    towards deletion."""
    sig = dk.sign_file(vault, _acks_body(acks), "ack")
    relay.write_json(
        relay.device_dir(folder, me) / relay.ACKS, {"v": 1, "acks": acks, "sig": sig.hex()}
    )


def read_acks(folder: Path, kid: str, devs: list[dict]) -> dict[str, int]:
    """{signer kid: the last of its bundles device `kid` applied}; {} when there is no file, it
    is not signed by `kid` (a live device of `devs`) or it is damaged. A wrong-shaped entry is
    left out."""
    doc = (
        relay.read_json(folder / kid / relay.ACKS, relay.SMALL_MAX) if _KID.fullmatch(kid) else None
    )
    acks = doc.get("acks") if doc else None
    if not doc or not isinstance(acks, dict) or doc.get("v") != 1:
        return {}
    acks = {k: v for k, v in acks.items() if _KID.fullmatch(k) and type(v) is int and v >= 0}
    try:
        dk.verify_file(devs, _acks_body(acks), bytes.fromhex(doc["sig"]), kid, "ack")
    except VaultError, KeyError, TypeError, ValueError:
        return {}
    return acks
