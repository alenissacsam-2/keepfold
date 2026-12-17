"""The forget ledger around a backup and a restore: this device's record of it kept when a backup is
made, and the ledger events of the zip, of the vault restored beside it and of that record joined
and applied again before a restored vault is renamed into place. Also the new vault_id a restored
vault is stamped with."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from keepfold import atomic, vault_format
from keepfold.vault import Vault, VaultError, check_day

__all__ = (
    "_mirror",
    "_new_ledger_events",
    "_check_ledger_keys",
    "_append_ledger_rows",
    "_relay",
    "_restamp",
    "log",
)


log = logging.getLogger("keepfold.backup")  # one name for the whole package, as before the split


def _mirror(v: Vault) -> None:
    """`tombstone.mirror`, which a backup or a restore never fails for."""
    from keepfold import tombstone

    try:
        tombstone.mirror(v)
    except (OSError, VaultError) as e:
        log.warning("the forget ledger of %s was not recorded on this device (%s)", v.root, e)


def _new_ledger_events(
    v: Vault, src: Path | None, vault_id: str | None, have: set[str]
) -> tuple[list[dict], dict[Path, list[str]]]:
    """The ledger events of the vault at `src` and of this device's record for `vault_id` that the
    vault `v` lacks (ids not in `have`, which gains them): the events, and their JSON lines by the
    event file each belongs in. An event with no real `day` is left out."""
    from keepfold import tombstone

    added: list[dict] = []
    new: dict[Path, list[str]] = {}
    other = (
        tombstone.ledger(Vault(src)) if src is not None and Path(src).resolve() != v.root else []
    )
    for e in [*other, *(tombstone.mirrored(vault_id) if vault_id else [])]:
        try:
            check_day("day", e.get("day"))
        except VaultError:  # a path is made of it: only a real day will do
            continue
        if e["id"] in have:
            continue
        day = e["day"]
        have.add(e["id"])
        added.append(e)
        p = v.root / "events" / day[:4] / day[5:7] / f"{tombstone.SESSION}.jsonl"
        new.setdefault(p, []).append(json.dumps(e, ensure_ascii=False, separators=(",", ":")))
    return added, new


def _check_ledger_keys(added: list[dict], tomb, warn: list[str] | None) -> None:
    """Refuse (key_missing) when an event copied in names a key this device lacks and nobody
    retired: that forget is newer than the zip and cannot be applied. A key only the zip's own
    ledger names is a warning (logged, and added to `warn`)."""
    from keepfold import tombstone

    if lacking := sorted(
        tombstone.names(e["payload"] for e in added if isinstance(e.get("payload"), dict))[0]
        & tomb.missing
    ):
        raise VaultError(
            "key_missing",
            "A forget you made after this backup is locked with a "
            f"key this device does not have ({', '.join(lacking)}), so Keepfold "
            "will not restore here: forgotten text would come back. Restore on "
            "the device where you forgot it, or, if that key is gone for good, "
            f"run `keepfold retire-key {lacking[0]}` first; then phrases forgotten "
            "under it can come back through an import.",
        )
    if tomb.missing:
        msg = (
            f"This backup's forget list names a key this device does not have "
            f"({', '.join(sorted(tomb.missing))}). What was forgotten under it was removed "
            "before the backup was made, so the restore went ahead. Keepfold will not import "
            "into the restored vault until you carry the key here or run `keepfold "
            "retire-key <id>`; then phrases forgotten under that key can come back through "
            "an import."
        )
        log.warning("%s", msg)
        if warn is not None:
            warn.append(msg)


def _append_ledger_rows(v: Vault, new: dict[Path, list[str]]) -> None:
    """Append the JSON lines to their event files, as they are (a merge keeps ids and stamps)."""
    for p, rows in new.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        old = p.read_text("utf-8") if p.is_file() else ""
        v._atomic_write(
            p,
            old
            + ("\n" if old and not old.endswith("\n") else "")
            + "".join(r + "\n" for r in rows),
        )


def _relay(
    root: Path, src: Path | None, warn: list[str] | None = None, vault_id: str | None = None
) -> list[str]:
    """The ledger events of the vault at `src`, and those this device recorded for the
    zip's vault (`vault_id`: the vault may be lost, with nothing at `src`), that the vault
    unpacked at `root` lacks, copied in as they are (ids and stamps kept, as a merge keeps
    them; an event with no real `day` is left out), then the whole ledger applied again
    (`forget.reapply`). Refused, and with it the restore, when an event copied in names a key
    this device lacks and nobody retired: that forget is newer than the zip and cannot be
    applied. A key only the zip's own ledger names is a warning (added to `warn`, and logged):
    its forgets were swept before the zip was made. The ids of the ledger events applied here
    (those under a key this device holds)."""
    from keepfold import forget, tombstone

    v = Vault(root)
    zipped = tombstone.ledger(v)
    have = {e["id"] for e in zipped}
    added, new = _new_ledger_events(v, src, vault_id, have)
    tomb = tombstone.of([*zipped, *added])
    _check_ledger_keys(added, tomb, warn)
    _append_ledger_rows(v, new)
    tombstone._LEDGER.pop(v.root, None)
    if not have:
        return []
    forget.reapply(v, tomb)
    return sorted(tombstone.applicable([*zipped, *added], tomb))


def _restamp(root: Path, zp: Path, old: dict | None) -> None:
    """Give the vault unpacked at `root` a new vault_id: its stamp names the old id in
    `restored_from` ({vault_id, zip, at}), and a format event copies the stamp into the log
    (vault_format.write_stamp rebuilds a lost stamp from the newest one)."""
    from ulid import ULID

    from keepfold.events import EventLog

    v = Vault(root)
    vault_format.write_stamp(v)  # a 0.x zip has no stamp: it gets an upgraded vault's first
    path = root / vault_format.STAMP
    stamp = json.loads(path.read_text(encoding="utf-8"))
    stamp |= {
        "vault_id": str(ULID()),
        "restored_from": {
            "vault_id": (old or {}).get("vault_id"),
            "zip": zp.name,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
    }
    with v.lock():
        EventLog(v).append(
            session="cli",
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "note": "format",
                    "format": stamp["format"],
                    "vault_id": stamp["vault_id"],
                    "applied": stamp.get("applied") or [],
                    "by": vault_format._version(),
                    "restored_from": stamp["restored_from"]["vault_id"],
                }
            },
        )
        atomic.replace(path, json.dumps(stamp, indent=2) + "\n")
        v._track(path)
