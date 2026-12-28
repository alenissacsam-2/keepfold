"""Adding a device to the vault's family through the relay folder (see `keepfold.sync`).

The flow, in order:
1. First computer, `setup`: it enrols as the vault's first device and publishes the signed device
   list to the relay.
2. New computer, `request`: reads that list, writes its public entry to `pending/<kid>.json`
   (naming the device that must approve it) and shows a 6-digit code, made from both devices'
   public keys.
3. First computer, `approve`: the person types the code shown on the new computer. A match signs
   the new device into the list, publishes the list, and seals a full copy of the vault to the new
   device's seal key alone (`<kid>/snapshot.age`), signed by this device. A wrong code writes
   nothing; five wrong codes for one entry delete it and lock it for half an hour.
4. New computer, `join`: checks the list and the snapshot's signature, then opens the snapshot with
   its own seal key into an empty folder.

`revoke` adds a signed revocation and publishes it. Every command first brings the vault's device
list and the relay's together (`sync_list`), so a revocation made on one device reaches the others
and a rolled-back copy in the relay is healed.

A pairing code guards against a swapped key, not against guessing (see `keepfold.devicekeys`): a
pending entry is only approved by the device it names, within half an hour, with a code that
matches, and it is removed once approved."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

from keepfold import atomic, backup, seal, vault_format
from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError, invalid

from . import relay

PENDING_TTL = 1800  # seconds a pending entry may be approved after it was written
CLOCK_SLACK = 300  # a pending entry dated this far ahead is another clock's, not a forgery
MAX_TRIES = 5  # wrong codes for one entry before it is deleted and locked
LOCK_SECONDS = 1800


# ---- the device list, both ways ---------------------------------------------------------------


def sync_list(vault: Vault, folder: Path) -> list[dict]:
    """Bring the vault's device list and the relay's together; the verified devices. `devices_
    diverged` when they do not share a history (nothing is changed)."""
    folder = relay.check_folder(folder, vault.root)
    state = dk.adopt_list(vault, relay.read_list(folder))
    if state in ("ahead", "merged"):
        relay.publish_list(folder, dk.list_records(vault))
    return dk.devices(vault)


def setup(vault: Vault, folder: Path, name: str) -> list[dict]:
    """Make this computer the vault's first device (or confirm it is on the list) and publish
    the list to `folder`. `device_not_enrolled` when the vault has a list without this computer."""
    relay.check_folder(folder, vault.root)  # before anything is written
    dk.enrol(vault, name)
    dk.enrolled_kid(vault)
    devs = sync_list(vault, folder)
    if sum(d["revoked_at"] is None for d in devs) == 1:  # alone: what is here is the start
        from . import engine

        engine.baseline(vault)
    return devs


# ---- the new device asks ----------------------------------------------------------------------


def _now_iso(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def request(folder: Path, name: str, approver: str | None = None, *, now: float | None = None):
    """Write this device's pending entry into `folder` and return `{code, approver, entry}`: the
    code to show on this screen and the device (`{kid, name}`) that must approve it. `approver`
    is a kid; the oldest unrevoked device by default. Nothing is written to any vault."""
    devs = dk.verify_list(relay.read_list(folder))
    live = [d for d in devs if d["revoked_at"] is None]
    if not live:
        raise invalid(
            "There is no device list in that folder yet. Run `keepfold sync setup --folder "
            "<folder>` on your first computer, wait for it to sync, then try again."
        )
    entry = dk.my_entry(name)
    if any(d["kid"] == entry["kid"] for d in devs):
        raise invalid("This computer is already on that folder's device list (or was revoked).")
    target = next((d for d in live if approver in (None, d["kid"])), None)
    if target is None:
        raise invalid("That device is not on the list, or it was revoked.")
    doc = {
        "v": 1,
        "entry": entry,
        "to": target["kid"],
        "at": _now_iso(now or time.time()),
        "format": vault_format.CODE_FORMAT,  # the newest vault this computer can read
    }
    relay.write_json(relay.pending_path(folder, entry["kid"]), doc)
    return {
        "code": dk.pairing_code(entry, target),
        "approver": {"kid": target["kid"], "name": target["name"]},
        "entry": entry,
    }


# ---- the first device approves ----------------------------------------------------------------


def _age(at: object, now: float) -> float | None:
    try:
        return (
            now - datetime.strptime(str(at), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
        )
    except ValueError:
        return None


def _pending(folder: Path, kid: str, now: float) -> dict:
    """The pending file of `kid`: its checked entry, the device it names, and its age. Refused
    when it is missing, is not an entry of that kid, or is older than the window."""
    doc = relay.read_json(relay.pending_path(folder, kid), relay.SMALL_MAX)
    if doc is None:
        raise invalid("No device is waiting under that id.")
    entry = dk.checked_entry(doc.get("entry"))
    age = _age(doc.get("at"), now)
    if entry["kid"] != kid or age is None:
        raise invalid("That pending device entry is damaged, so it was ignored.")
    if not -CLOCK_SLACK <= age <= PENDING_TTL:
        raise VaultError(
            "pairing_expired",
            "That pairing request is too old. Run `keepfold devices pair` on the new computer "
            "again.",
        )
    return {"entry": entry, "to": doc.get("to"), "format": doc.get("format")}


def waiting(folder: Path, *, now: float | None = None) -> list[dict]:
    """The devices waiting to be approved: `{kid, name, to}` for each valid pending entry."""
    now = now or time.time()
    out = []
    for kid in relay.pending_kids(folder):
        try:
            p = _pending(folder, kid, now)
        except VaultError:
            continue
        out.append({"kid": kid, "name": p["entry"]["name"], "to": p["to"]})
    return out


def _tries_path() -> Path:
    return Path.home() / ".keepfold" / "pairing-attempts.json"


def _tries() -> dict:
    try:
        doc = relay.loads(atomic.read_text(_tries_path()) or "{}")
    except ValueError:
        doc = {}
    return doc if isinstance(doc, dict) else {}


def _save_tries(tries: dict) -> None:
    path = _tries_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, json.dumps(tries, sort_keys=True))


def _fail(folder: Path, kid: str, now: float) -> None:
    """One more wrong code for `kid`; at the limit the pending entry is deleted and locked."""
    tries = _tries()
    n = int((tries.get(kid) or {}).get("n", 0)) + 1
    tries[kid] = {"n": n, "until": now + LOCK_SECONDS if n >= MAX_TRIES else 0}
    _save_tries(tries)
    if n >= MAX_TRIES:
        relay.pending_path(folder, kid).unlink(missing_ok=True)


def _require_unlocked(kid: str, now: float) -> None:
    if float((_tries().get(kid) or {}).get("until", 0)) > now:
        raise VaultError(
            "pairing_locked",
            "Too many wrong codes for that device, so it is locked for half an hour. Check "
            "the code on the new computer and start again later.",
        )


def approve(vault: Vault, folder: Path, kid: str, code: str, *, now: float | None = None) -> dict:
    """Add the waiting device `kid` when `code` matches (see the module doc, step 3); its record.
    A wrong code is `pairing_code` and nothing is added; an entry for another device, an old one,
    or a locked one is refused before the code is looked at."""
    now = now or time.time()
    sync_list(vault, folder)
    me = dk.enrolled_kid(vault)
    pending = _pending(folder, kid, now)
    if pending["to"] != me:
        raise invalid("That device asked another computer to approve it; run this there.")
    newest = pending["format"]  # None for a request from a Keepfold that did not send it
    vault_n = vault_format.state(vault.root).vault_format
    if type(newest) is int and vault_n is not None and vault_n > newest:
        raise invalid(
            f"The new computer's Keepfold reads vault format {newest} at most, and this vault is "
            f"format {vault_n}. Update Keepfold on the new computer, then pair again."
        )
    _require_unlocked(kid, now)
    try:
        record = dk.approve(vault, pending["entry"], code)
    except VaultError as e:
        if e.code == "pairing_code":
            _fail(folder, kid, now)
        raise
    _save_tries({k: v for k, v in _tries().items() if k != kid})
    relay.publish_list(folder, dk.list_records(vault))
    _flush(vault, folder, kid)
    _send_snapshot(vault, folder, pending["entry"], me)
    relay.pending_path(folder, kid).unlink(missing_ok=True)
    return record


def _flush(vault: Vault, folder: Path, kid: str) -> None:
    """Send what changed here to the devices now on the list before the copy is taken, so the
    new device's copy and this device's record of what the others have agree. A round that is
    running already does it. The new device `kid` gets the copy, so no catch-up bundle."""
    from . import engine

    engine.know(vault, kid)
    try:
        engine.sync_now(vault, folder)
    except VaultError as e:
        if e.code != "busy":
            raise


def _send_snapshot(vault: Vault, folder: Path, entry: dict, me: str) -> None:
    """The whole vault, sealed to `entry`'s seal key alone, signed by this device. The signature
    goes last and is removed first: a half-written pair never verifies."""
    out = relay.device_dir(folder, entry["kid"])
    (out / relay.SNAPSHOT_SIG).unlink(missing_ok=True)
    backup.backup_for_device(
        vault.root, out / relay.SNAPSHOT, seal.X25519Recipient(bytes.fromhex(entry["seal_pub"]))
    )
    sig = dk.sign_file(vault, out / relay.SNAPSHOT, "snapshot")
    relay.write_json(out / relay.SNAPSHOT_SIG, {"v": 1, "signer": me, "sig": sig.hex()})


# ---- the new device joins ---------------------------------------------------------------------


def join(folder: Path, dest: Path) -> Path:
    """Restore the vault that device `approve`d for this computer into the new or empty `dest`.
    The list must carry this device and the snapshot's signature must verify before anything is
    opened. `pairing_pending` while the approval or the copy has not reached the folder."""
    folder = relay.check_folder(folder, dest)  # a vault restored into the folder would leave it
    records = relay.read_list(folder)
    devs = dk.verify_list(records)
    me = dk.my_kid()
    if not any(d["kid"] == me and d["revoked_at"] is None for d in devs):
        raise VaultError(
            "pairing_pending",
            "This computer is not on the device list yet. Approve it on your first computer, "
            "wait for the folder to sync, then try again.",
        )
    mine = folder / me
    sig_doc = relay.read_json(mine / relay.SNAPSHOT_SIG, relay.SMALL_MAX)
    if sig_doc is None or not (mine / relay.SNAPSHOT).is_file():
        raise VaultError(
            "pairing_pending",
            "The first copy of the vault has not reached the sync folder yet. Wait for the "
            "folder to sync, then try again.",
        )
    try:
        sig, signer = bytes.fromhex(sig_doc["sig"]), sig_doc["signer"]
    except KeyError, TypeError, ValueError:
        raise VaultError(
            "relay_file_damaged", "The first copy's signature file is damaged."
        ) from None
    dk.verify_file(devs, mine / relay.SNAPSHOT, sig, signer, "snapshot")
    backup.restore(mine / relay.SNAPSHOT, dest, identities=[dk.my_identity()])
    new = Vault(dest)
    dk.adopt_list(new, records)  # a device added after the snapshot was made
    from . import engine

    engine.baseline(new)  # the copy is the start: none of it is a change to send back
    return dest


# ---- revoking ---------------------------------------------------------------------------------


def revoke(vault: Vault, folder: Path, kid: str) -> dict:
    """Revoke device `kid`, publish the list and drop that device's waiting entry and snapshot.
    Bundles sealed from now on leave it out (`devicekeys.revoke`)."""
    sync_list(vault, folder)
    record = dk.revoke(vault, kid)
    relay.publish_list(folder, dk.list_records(vault))
    relay.pending_path(folder, kid).unlink(missing_ok=True)
    for name in (relay.SNAPSHOT, relay.SNAPSHOT_SIG):
        (folder / kid / name).unlink(missing_ok=True)
    return record
