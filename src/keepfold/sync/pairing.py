"""Adding a device to the vault's family through the relay folder (see `keepfold.sync`).

The flow, in order:
1. First computer, `setup`: it enrols as the vault's first device and publishes the signed device
   list to the relay.
2. New computer, `request`: reads that list and writes its public entry to `pending/<kid>.json`
   (naming the device that must approve it), with a commitment to the entry and a secret `r` it
   keeps. It shows nothing yet.
3. First computer, `challenge`: answers with a fresh random nonce in `pending/<kid>.challenge.json`
   and keeps the nonce and the commitment in its own state (the folder's copy is never trusted
   again). At most three challenges per half hour, for all requests together.
4. New computer, `code`: reads the challenge, writes its reveal of `r` once
   (`pending/<kid>.reveal.json`) and shows the 6-digit code, made from both devices' keys, the
   nonce and `r`. Whoever speaks last has committed first, so a key made to fit the code cannot be
   ground in advance (see `keepfold.devicekeys`).
5. First computer, `approve`: the person types the code shown on the new computer, on this one. The
   reveal must open the stored commitment; a match signs the new device into the list, publishes
   the list, and seals a full copy of the vault to the new device's seal key alone
   (`<kid>/snapshot.age`), signed by this device. A wrong code writes nothing and spends that
   attempt (start again on both); five wrong codes for one entry delete it and lock it for half an
   hour. A request without a commitment (the first version) is refused: it could be ground.
6. New computer, `join`: checks the list (this device must be on it, added by the device it asked)
   and the snapshot's signature, then opens the snapshot with its own seal key into an empty folder.

`revoke` adds a signed revocation and publishes it. Every command first brings the vault's device
list and the relay's together (`sync_list`), so a revocation made on one device reaches the others
and a rolled-back copy in the relay is healed.

A pairing code guards against a swapped key, not against guessing (see `keepfold.devicekeys`): a
pending entry is only approved by the device it names, within half an hour, with a code that
matches, and it is removed once approved. The code is not a secret: it only works against the
nonce this device kept.

Over the same network (`keepfold.sync.lan`) the steps 3 and 4 do not exist: the new computer hands
its request to the first one inside a LAN session, and the code is that session's own 6 digits
(`Channel.sas`), which the listener records with the keys the guest proved in the handshake
(`lan_bind`). `approve` then compares the typed code with that record alone, never with a folder
code, and refuses an entry whose keys are not the proved ones (`approve_lan`). A good approval
then shows the first computer's "joined code" (`joined_code`: that session's code, the guest's keys
and the first computer's own id), which the new computer asks for before it joins: a computer that
only pretended to be the first one cannot make the real one show it.

Local state, never trusted from the folder (and tests patch `Path.home`): the host's
`~/.keepfold/pairing-attempts.json` (per kid the tries, the lock, and the stored challenge; the
issue times for the cap), its `~/.keepfold/pairing-lan.json` (per guest kid the session code and
keys of its last LAN session) and the new device's `~/.keepfold/pairing-request.json`."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from keepfold import atomic, backup, seal, vault_format
from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError, invalid

from . import relay

PENDING_TTL = 1800  # seconds a pending entry may be approved after it was written
CLOCK_SLACK = 300  # a pending entry dated this far ahead is another clock's, not a forgery
MAX_TRIES = 5  # wrong codes for one entry before it is deleted and locked
LOCK_SECONDS = 1800
CHALLENGE_CAP = 3  # challenges this device issues per CHALLENGE_WINDOW, over all requests
CHALLENGE_WINDOW = 1800
_HEX64 = re.compile(r"[0-9a-f]{64}")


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


def _request_path() -> Path:
    return Path.home() / ".keepfold" / "pairing-request.json"


def _load_request() -> dict:
    """This computer's own record of its request (`entry`, `target`, `commit`, `r`, and after the
    reveal `revealed` and `nonce`); {} when there is none or it is damaged."""
    try:
        doc = relay.loads(atomic.read_text(_request_path()) or "{}")
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _save_request(doc: dict | None) -> None:
    path = _request_path()
    if doc is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, json.dumps(doc, sort_keys=True))


def request(
    folder: Path,
    name: str,
    approver: str | None = None,
    *,
    now: float | None = None,
    devs: list[dict] | None = None,
):
    """Write this device's pending entry into `folder` and return `{waiting, approver, entry}`:
    the device (`{kid, name}`) that must approve it and this device's entry. No code yet: it comes
    from `code` once the approver's challenge has arrived. `approver` is a kid; the oldest unrevoked
    device by default. Asking again for the same approver before the reveal keeps the same secret;
    after it, a new request starts over. Nothing is written to any vault. `devs`: the devices to
    choose from when the caller has them already (a LAN guest only sees the host's own entry)."""
    if devs is None:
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
    keep = {k: target[k] for k in ("kid", "sign_pub", "seal_pub", "name")}
    old = _load_request()
    reuse = old.get("entry") == entry and old.get("target") == keep and not old.get("revealed")
    if not reuse:
        r = secrets.token_bytes(32)
        old = {"entry": entry, "target": keep, "r": r.hex(), "commit": dk.pairing_commit(entry, r)}
        _save_request(old)
        for stale in (relay.challenge_path, relay.reveal_path):
            stale(folder, entry["kid"]).unlink(missing_ok=True)
    doc = {
        "v": 2,
        "entry": entry,
        "to": target["kid"],
        "at": _now_iso(now or time.time()),
        "format": vault_format.CODE_FORMAT,  # the newest vault this computer can read
        "commit": old["commit"],
    }
    relay.write_json(relay.pending_path(folder, entry["kid"]), doc)
    return {
        "waiting": True,
        "approver": {"kid": target["kid"], "name": target["name"]},
        "entry": entry,
    }


def code(folder: Path, *, now: float | None = None) -> dict:
    """The new device's turn once its request is out: `{waiting, approver, entry}` until the
    approver's challenge for this request is in `folder`, then `{code, approver, entry}`. The first
    time it reads a good challenge it writes its reveal (once; a later challenge is ignored) and
    keeps the nonce, so asking again shows the same code. Only a challenge that names this
    request's commitment and comes from the device asked counts."""
    st = _load_request()
    try:
        entry, target, commit, r = st["entry"], st["target"], st["commit"], bytes.fromhex(st["r"])
    except KeyError, TypeError, ValueError:
        raise invalid("This computer has not asked to join yet. Ask first.") from None
    out = {"approver": {"kid": target["kid"], "name": target["name"]}, "entry": entry}
    if st.get("revealed"):
        nonce = bytes.fromhex(str(st.get("nonce", "")))
    else:
        nonce = _challenge_nonce(folder, entry["kid"], target["kid"], commit)
        if nonce is None:
            return {"waiting": True, **out}
        reveal = {"v": 2, "commit": commit, "r": r.hex(), "at": _now_iso(now or time.time())}
        relay.write_json(relay.reveal_path(folder, entry["kid"]), reveal)
        _save_request({**st, "revealed": True, "nonce": nonce.hex()})
    return {"code": dk.pairing_code2(entry, target, nonce, r), **out}


def _challenge_nonce(folder: Path, kid: str, approver: str, commit: str) -> bytes | None:
    """The nonce of the challenge in `folder` when it is for this request and from the approver."""
    try:
        doc = relay.read_json(relay.challenge_path(folder, kid), relay.SMALL_MAX)
    except VaultError:
        return None
    ok = (
        doc is not None
        and doc.get("v") == 2
        and doc.get("commit") == commit
        and doc.get("from") == approver
        and isinstance(doc.get("nonce"), str)
        and _HEX64.fullmatch(doc["nonce"])
    )
    return bytes.fromhex(doc["nonce"]) if ok else None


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
    commit = doc.get("commit")
    return {
        "entry": entry,
        "to": doc.get("to"),
        "format": doc.get("format"),
        "v": doc.get("v"),
        "commit": commit if isinstance(commit, str) and _HEX64.fullmatch(commit) else None,
    }


def _reveal(folder: Path, kid: str, commit: str) -> bytes | None:
    """`r` from the reveal file when it names `commit`; None when missing or not a reveal of it."""
    try:
        doc = relay.read_json(relay.reveal_path(folder, kid), relay.SMALL_MAX)
    except VaultError:
        return None
    ok = (
        doc is not None
        and doc.get("commit") == commit
        and isinstance(doc.get("r"), str)
        and _HEX64.fullmatch(doc["r"])
    )
    return bytes.fromhex(doc["r"]) if ok else None


def waiting(folder: Path, *, now: float | None = None) -> list[dict]:
    """The devices waiting to be approved: `{kid, name, to, v, commit, ready}` for each valid
    pending entry; `v` is the request's version (2 is the only one that can be approved), `ready`
    that its reveal has arrived (a guest of a LAN session is `lan` and always ready)."""
    now = now or time.time()
    out = []
    for kid in relay.pending_kids(folder):
        try:
            p = _pending(folder, kid, now)
        except VaultError:
            continue
        lan = lan_bound(kid, now) is not None  # its code is the session's: nothing to wait for
        ready = lan or (p["commit"] is not None and _reveal(folder, kid, p["commit"]) is not None)
        out.append(
            {
                "kid": kid,
                "name": p["entry"]["name"],
                "to": p["to"],
                "v": p["v"],
                "commit": p["commit"],
                "ready": ready,
                "lan": lan,
            }
        )
    return out


def _lan_path() -> Path:
    return Path.home() / ".keepfold" / "pairing-lan.json"


def _lan_records() -> dict:
    try:
        doc = relay.loads(atomic.read_text(_lan_path()) or "{}")
    except ValueError:
        doc = {}
    return doc if isinstance(doc, dict) else {}


def lan_bind(kid: str, code_: str, sign_pub: bytes, seal_pub: bytes, *, now: float | None = None):
    """The LAN listener's record of guest `kid`'s session: the 6-digit code both screens show and
    the keys the guest proved in the handshake. One record per guest, the last session's; the
    listener runs in the app or in `keepfold sync serve`, `approve` in another process, so this is
    a file of this computer's own."""
    now = now or time.time()
    keep = {
        k: v
        for k, v in _lan_records().items()
        if isinstance(v, dict) and 0 <= now - float(v.get("at", 0)) <= PENDING_TTL
    }
    keep[kid] = {"code": code_, "sign_pub": sign_pub.hex(), "seal_pub": seal_pub.hex(), "at": now}
    path = _lan_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, json.dumps(keep, sort_keys=True))


def joined_code(code_: str, sign_pub: bytes, seal_pub: bytes, host_kid: str) -> str:
    """The 6 digits the first computer shows after it approved a LAN guest, and the guest derives
    for itself from the same session (its code, its own keys, the id of the computer it talked to).
    Another label than the session code's, so one never stands for the other. shortcut: built from
    the session's 6-digit code, not the whole transcript (which the listener does not hand to
    `lan_bind`); the check is that the REAL first computer displays it, not its entropy."""
    parts = [b"keepfold pair joined", code_.encode(), sign_pub, seal_pub, host_kid.encode()]
    digest = sha256(b"".join(len(p).to_bytes(2, "big") + p for p in parts)).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 10**6:06d}"


def lan_bound(kid: str, now: float) -> dict | None:
    """The fresh LAN session record of guest `kid` (`code`, `sign_pub`, `seal_pub`), or None."""
    rec = _lan_records().get(kid)
    try:
        ok = isinstance(rec, dict) and 0 <= now - float(rec["at"]) <= PENDING_TTL
        return {k: str(rec[k]) for k in ("code", "sign_pub", "seal_pub")} if ok else None
    except KeyError, TypeError, ValueError:
        return None


def _lan_drop(kid: str) -> None:
    rest = {k: v for k, v in _lan_records().items() if k != kid}
    atomic.replace(_lan_path(), json.dumps(rest, sort_keys=True))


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
    """One more wrong code for `kid`: its stored challenge is spent (both start again); at the limit
    the pending entry is deleted and locked."""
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


def _restart(code_: str = "pairing_challenge") -> VaultError:
    return VaultError(
        code_,
        "This request has no answer to check a code against, or it changed. Start again on both "
        "computers, and do not bring your notes over on the new one.",
    )


def _for_me(vault: Vault, folder: Path, kid: str, now: float) -> tuple[str, dict]:
    """This device's kid and the pending file of `kid`, once it names this device and is a v2
    request (a first-version one has no commitment, so it could be ground: `pairing_version`)."""
    sync_list(vault, folder)
    me = dk.enrolled_kid(vault)
    pending = _pending(folder, kid, now)
    if pending["to"] != me:
        raise invalid("That device asked another computer to approve it; run this there.")
    if pending["v"] != 2 or pending["commit"] is None:
        raise VaultError(
            "pairing_version",
            "That computer asked in an older way that is not safe any more. Update Keepfold on "
            "the new computer, then pair again.",
        )
    return me, pending


def _stored(kid: str) -> dict:
    return _tries().get(kid) or {}


def _fresh(stored: dict, now: float) -> bool:
    try:
        return 0 <= now - float(stored["at"]) <= PENDING_TTL
    except KeyError, TypeError, ValueError:
        return False


def challenge(vault: Vault, folder: Path, kid: str, *, now: float | None = None) -> dict:
    """Answer the waiting device `kid` with a fresh nonce (module doc, step 3); `{issued}`. The same
    request that already has a fresh stored challenge gets it back unchanged (a reload of the
    screen makes no new number). `pairing_busy` after CHALLENGE_CAP challenges in
    CHALLENGE_WINDOW, over all requests: that cap is what keeps an attacker's chance at a few in a
    million. A request whose reveal is in already has had its attempt: start again."""
    now = now or time.time()
    me, pending = _for_me(vault, folder, kid, now)
    _require_unlocked(kid, now)
    if lan_bound(kid, now) is not None:  # a LAN guest has no challenge: its code is the session's
        return {"issued": False}
    tries, commit = _tries(), pending["commit"]
    if (cur := tries.get(kid) or {}).get("commit") == commit and _fresh(cur, now):
        return {"issued": False}
    if _reveal(folder, kid, commit) is not None:
        raise _restart()
    issued = [
        t
        for t in tries.get("_issued", [])
        if isinstance(t, int | float) and now - t < CHALLENGE_WINDOW
    ]
    if len(issued) >= CHALLENGE_CAP:
        raise VaultError(
            "pairing_busy",
            "This computer has answered several pairing requests just now. Wait half an hour, "
            "then ask again.",
        )
    nonce = secrets.token_bytes(32)
    tries[kid] = {
        "n": int(cur.get("n", 0)),
        "until": 0,
        "commit": commit,
        "nonce": nonce.hex(),
        "at": now,
    }
    tries["_issued"] = [*issued, now]
    _save_tries(tries)  # kept first: a crash after this costs a challenge, never a free one
    doc = {"v": 2, "from": me, "commit": commit, "nonce": nonce.hex(), "at": _now_iso(now)}
    relay.write_json(relay.challenge_path(folder, kid), doc)
    return {"issued": True}


def approve(vault: Vault, folder: Path, kid: str, code: str, *, now: float | None = None) -> dict:
    """Add the waiting device `kid` when `code` matches (see the module doc, step 5); its record.
    The code is checked against the nonce this device stored and the `r` the new device revealed
    (which must open the commitment in its request), never against the folder's copy of the
    challenge. A wrong code is `pairing_code` and nothing is added; an entry for another device, an
    old one, a first-version one or a locked one is refused before the code is looked at;
    `pairing_waiting` (no try counted) while the reveal has not arrived. A guest that came over the
    LAN is approved by its session's code alone (`approve_lan`)."""
    now = now or time.time()
    me, pending = _for_me(vault, folder, kid, now)
    newest = pending["format"]  # None for a request from a Keepfold that did not send it
    vault_n = vault_format.state(vault.root).vault_format
    if type(newest) is int and vault_n is not None and vault_n > newest:
        raise invalid(
            f"The new computer's Keepfold reads vault format {newest} at most, and this vault is "
            f"format {vault_n}. Update Keepfold on the new computer, then pair again."
        )
    _require_unlocked(kid, now)
    if (bound := lan_bound(kid, now)) is not None:
        return approve_lan(vault, folder, kid, code, bound=bound, pending=pending, me=me, now=now)
    stored = _stored(kid)
    if not stored.get("commit") or not _fresh(stored, now):
        raise _restart()
    if stored["commit"] != pending["commit"]:
        raise _restart("pairing_changed")
    r = _reveal(folder, kid, stored["commit"])
    if r is None:
        raise VaultError(
            "pairing_waiting",
            "The new computer has not shown its code yet. Wait for it, then try again.",
        )
    if not hmac.compare_digest(
        dk.pairing_commit(pending["entry"], r).encode(), stored["commit"].encode()
    ):
        _save_tries({k: v for k, v in _tries().items() if k != kid})
        raise _restart("pairing_changed")
    try:
        record = dk.approve(vault, pending["entry"], code, bytes.fromhex(stored["nonce"]), r)
    except VaultError as e:
        if e.code == "pairing_code":
            _fail(folder, kid, now)
        raise
    return _finish(vault, folder, kid, record, entry=pending["entry"], me=me)


def approve_lan(
    vault: Vault,
    folder: Path,
    kid: str,
    code_: str,
    *,
    bound: dict,
    pending: dict,
    me: str,
    now: float,
) -> dict:
    """`approve` for a guest of a LAN session (`bound`: `lan_bind`'s record). The entry's keys must
    be the ones the guest proved in that session's handshake (a different seal key would take the
    copy of the vault), and the typed code must be that session's. A wrong code spends the session
    (the guest asks again, and sees a new code) and counts as a try: five lock the guest like a
    folder request. The folder's challenge and reveal play no part. The record returned carries
    `joined_code`: this computer shows it, the new one asks for it before it joins."""
    entry = pending["entry"]
    if (entry["sign_pub"], entry["seal_pub"]) != (bound["sign_pub"], bound["seal_pub"]):
        _lan_drop(kid)
        raise _restart("pairing_changed")
    if not hmac.compare_digest(str(code_).strip().encode(), bound["code"].encode()):
        _lan_drop(kid)
        _fail(folder, kid, now)
        raise VaultError(
            "pairing_code",
            "The code does not match the one on the other device, so nothing was added. Start "
            "again on both devices.",
        )
    record = dk.add_entry(vault, entry)
    _lan_drop(kid)
    joined = joined_code(
        bound["code"], bytes.fromhex(bound["sign_pub"]), bytes.fromhex(bound["seal_pub"]), me
    )
    return {**_finish(vault, folder, kid, record, entry=entry, me=me), "joined_code": joined}


def _finish(vault: Vault, folder: Path, kid: str, record: dict, *, entry: dict, me: str) -> dict:
    """The device is on the list: forget its tries, publish the list, send its copy."""
    _save_tries({k: v for k, v in _tries().items() if k != kid})
    relay.publish_list(folder, dk.list_records(vault))
    _flush(vault, folder, kid)
    _send_snapshot(vault, folder, entry, me)
    _drop_files(folder, kid)
    return record


def _drop_files(folder: Path, kid: str) -> None:
    """The request, challenge and reveal files of `kid`."""
    for path in (relay.pending_path, relay.challenge_path, relay.reveal_path):
        path(folder, kid).unlink(missing_ok=True)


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
    st = _load_request()
    target = st.get("target") or {}  # the device this computer asked, as it saw it then
    rec = next(d for d in devs if d["kid"] == me)
    asked = next((d for d in devs if d["kid"] == target.get("kid")), None)
    if (
        (st.get("entry") or {}).get("kid") != me
        or rec["added_by"] != target.get("kid")
        or asked is None
        or asked["sign_pub"] != target.get("sign_pub")
    ):
        raise VaultError(
            "pairing_list",
            "The device list was not signed by the computer this one asked, so it was not used. "
            "Do not bring your notes over; start pairing again on both computers.",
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
    _save_request(None)
    return dest


# ---- revoking ---------------------------------------------------------------------------------


def revoke(vault: Vault, folder: Path, kid: str) -> dict:
    """Revoke device `kid`, publish the list and drop that device's waiting entry and snapshot.
    Bundles sealed from now on leave it out (`devicekeys.revoke`)."""
    sync_list(vault, folder)
    record = dk.revoke(vault, kid)
    relay.publish_list(folder, dk.list_records(vault))
    _drop_files(folder, kid)
    _save_tries({k: v for k, v in _tries().items() if k != kid})
    for name in (relay.SNAPSHOT, relay.SNAPSHOT_SIG):
        (folder / kid / name).unlink(missing_ok=True)
    return record
