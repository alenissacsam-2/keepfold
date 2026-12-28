"""The relay folder: where it is, that it is safe to use, and reading and writing the few files
the pairing flow keeps in it (see `keepfold.sync`). Public keys and ciphertext only go in. Every
write is one temp file and `os.replace` (`atomic.replace`), since a sync tool may copy the folder
at any moment; every read is size capped, because anyone who can write the folder can write
anything into it."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from keepfold import atomic, taint
from keepfold.vault import VaultError, invalid

LIST_FILE = "devices.json"
PENDING_DIR = "pending"
SNAPSHOT = "snapshot.age"
SNAPSHOT_SIG = "snapshot.sig"
LIST_MAX = 1 << 20  # a device list of thousands of records
SMALL_MAX = 1 << 14  # a pending entry, a signature file or an ack file
BUNDLE_MAX = 16 << 20  # one sealed bundle: a bigger file is not read
ACKS = "acks.json"
BUNDLE_NAME = re.compile(r"([1-9][0-9]{0,9})\.bundle")
KID = re.compile(r"[0-9a-f]{16}")  # devicekeys.kid_of; a kid names a folder, so it is checked


def _same_or_inside(path: Path, parent: Path) -> bool:
    """Whether `path` is `parent` or under it; case-folded, as Windows paths ignore case."""
    child, top = Path(os.path.normcase(path)), Path(os.path.normcase(parent))
    return child == top or child.is_relative_to(top)


def check_folder(folder: Path | str, vault_root: Path | None) -> Path:
    """The resolved relay folder (made by the first write into it). Refused (`invalid_argument`)
    when it is the vault, inside it, or holds it: the relay is synced to other places, and a
    vault in it would leave as plain files. `vault_root` None only where no vault exists yet (a
    new device)."""
    relay = Path(folder).expanduser().resolve()
    if relay.exists() and not relay.is_dir():
        raise invalid(f"{relay} is not a folder.")
    if vault_root is not None:
        vault = Path(vault_root).resolve()
        if _same_or_inside(relay, vault) or _same_or_inside(vault, relay):
            raise invalid(
                f"The sync folder {relay} and the vault {vault} must be separate folders, "
                "neither inside the other: the folder is copied to other places and holds "
                "encrypted files only, which a vault is not."
            )
    return relay


def configured() -> Path | None:
    """`sync.folder` of config.yaml, None when sync is not set up on this computer."""
    sync = taint.config().get("sync")
    folder = sync.get("folder") if isinstance(sync, dict) else None
    return Path(folder) if isinstance(folder, str) and folder.strip() else None


def folder_for(vault_root: Path | None, given: Path | None) -> Path:
    """The relay a command uses: `given`, else the configured one; checked by `check_folder`."""
    folder = given or configured()
    if folder is None:
        raise invalid(
            "No sync folder is set. Run `keepfold sync setup --folder <folder>` first, or "
            "pass --folder."
        )
    return check_folder(folder, vault_root)


def read_capped(path: Path, cap: int) -> bytes | None:
    """The bytes of `path`, None when it is missing; `relay_file_too_big` over `cap` (read at
    most one byte past it, so a huge file is never loaded)."""
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise VaultError(
            "relay_unreadable", f"Cannot read {path.name} in the sync folder: {e}."
        ) from None
    if len(data) > cap:
        raise VaultError(
            "relay_file_too_big",
            f"{path.name} in the sync folder is larger than Keepfold accepts, so it was left "
            "alone.",
        )
    return data


def loads(data: bytes | str):
    """`json.loads`, but a document nested too deep is a ValueError like any other bad one (not a
    RecursionError that would stop a whole sync round)."""
    try:
        return json.loads(data)
    except RecursionError:
        raise ValueError("nested too deep") from None


def read_json(path: Path, cap: int) -> dict | None:
    """A JSON object from the relay, None when missing; `relay_file_damaged` when it is not one."""
    data = read_capped(path, cap)
    if data is None:
        return None
    try:
        doc = loads(data)
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise VaultError(
            "relay_file_damaged", f"{path.name} in the sync folder is damaged, so it was ignored."
        )
    return doc


def write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, json.dumps(doc, indent=1, sort_keys=True) + "\n")


def read_list(relay: Path) -> list[dict]:
    """The device list's records in the relay, [] when it has none. Not verified: hand them to
    `devicekeys.verify_list` or `adopt_list`."""
    doc = read_json(relay / LIST_FILE, LIST_MAX)
    recs = None if doc is None else doc.get("records")
    if doc is not None and (doc.get("v") != 1 or not isinstance(recs, list)):
        raise VaultError("relay_file_damaged", "The device list in the sync folder is damaged.")
    return recs or []


def publish_list(relay: Path, records: list[dict]) -> None:
    write_json(relay / LIST_FILE, {"v": 1, "records": records})


def device_dir(relay: Path, kid: str) -> Path:
    """`<relay>/<kid>`, where a device's files go; made if missing. `kid` must be 16 hex digits,
    so no name from a file in the relay can point out of it."""
    if not KID.fullmatch(kid):
        raise invalid("That is not a device id.")
    folder = relay / kid
    folder.mkdir(exist_ok=True)
    return folder


def write_bytes(path: Path, data: bytes) -> None:
    """One temp file and `os.replace`: a bundle is whole or not there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, data)


def read_head(path: Path, size: int) -> bytes | None:
    """The first `size` bytes of `path`, None when it is missing (a big file is never loaded)."""
    try:
        with open(path, "rb") as f:
            return f.read(size)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise VaultError(
            "relay_unreadable", f"Cannot read {path.name} in the sync folder: {e}."
        ) from None


def bundle_seqs(relay: Path, kid: str) -> list[int]:
    """The numbers of device `kid`'s bundles in the relay, lowest first (no folder made)."""
    if not KID.fullmatch(kid):
        raise invalid("That is not a device id.")
    folder = relay / kid
    if not folder.is_dir():
        return []
    return sorted(int(m[1]) for p in folder.iterdir() if (m := BUNDLE_NAME.fullmatch(p.name)))


def bundle_path(relay: Path, kid: str, seq: int) -> Path:
    if not KID.fullmatch(kid):
        raise invalid("That is not a device id.")
    return relay / kid / f"{seq}.bundle"


def _pending_file(relay: Path, kid: str, tail: str) -> Path:
    if not KID.fullmatch(kid):
        raise invalid("That is not a device id.")
    return relay / PENDING_DIR / f"{kid}{tail}.json"


def pending_path(relay: Path, kid: str) -> Path:
    return _pending_file(relay, kid, "")


def challenge_path(relay: Path, kid: str) -> Path:
    """The host's answer to `kid`'s request (pairing v2); its stem is not a kid, so
    `pending_kids` skips it."""
    return _pending_file(relay, kid, ".challenge")


def reveal_path(relay: Path, kid: str) -> Path:
    """The new device's reveal of the secret it committed to (pairing v2)."""
    return _pending_file(relay, kid, ".reveal")


def pending_kids(relay: Path) -> list[str]:
    """The kids with a pending file, oldest name first; names that are not a kid are skipped."""
    folder = relay / PENDING_DIR
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.json") if KID.fullmatch(p.stem))
