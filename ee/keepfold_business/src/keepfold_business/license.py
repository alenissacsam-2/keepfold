"""The offline license key and the evaluation. Never a network call.

Key: `KFB1.<b64url payload>.<b64url Ed25519 signature>`; the payload is canonical JSON
(v, kid, firm, team, seats, issued, expires, plan) and the signature covers its exact bytes. The
public keys are in keys.json (`{kid: base64 raw 32-byte key}`); `team` binds a key to one team
root's `team_id`. The key lives in server/license.key.

States (`state`): licensed, grace (14 days after a paid key lapses), evaluation (no valid key:
30 days from `eval_started`, 5 users), expired (shared spaces off: `shared_allowed` is False).
Expired never takes away sign-in, personal spaces, exports or `keepfold vault release`: those
paths never ask this module, and `policy.view_for` only empties the *shared* sets.

Clock: the latest time seen is kept in team.db's settings (`max_seen_time`); a clock more than a
day behind it counts as expired until it is right."""

from __future__ import annotations

import base64
import importlib
import json
import logging
import os
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import typer
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from keepfold import atomic

log = logging.getLogger("keepfold_business.server")  # its file handler is server/logs/server.log

PREFIX = "KFB1"
KEYS_FILE = Path(__file__).with_name("keys.json")
KEY_FILE = "license.key"
EVAL_DAYS = 30
EVAL_SEATS = 5
GRACE_DAYS = 14
CLOCK_SLACK = timedelta(days=1)
FIELDS = ("v", "kid", "firm", "team", "seats", "issued", "expires", "plan")


class LicenseError(ValueError):
    """A key that cannot be trusted; the text says why and never quotes the key."""


def _db(root: Path) -> sqlite3.Connection:
    con = sqlite3.connect(Path(root) / "server" / "team.db")
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return con


def setting(root: Path, key: str) -> str | None:
    """A row of server/team.db's settings table (the shape root.py and store.py share).
    shortcut: read here, not through root.py, so this module imports on its own while the skeleton
    waits for the core's fde; switch to root.setting once that lands."""
    con = _db(root)
    try:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def set_setting(root: Path, key: str, value: str, *, replace: bool = True) -> None:
    """Write a row of server/team.db's settings table (`replace=False` keeps an existing value)."""
    con = _db(root)
    try:
        con.execute(
            f"INSERT OR {'REPLACE' if replace else 'IGNORE'} INTO settings VALUES (?, ?)",
            (key, value),
        )
        con.commit()
    finally:
        con.close()


def _audit(root: Path, action: str, **meta) -> None:
    """One audit record, skipped while audit.py is missing."""
    try:
        audit = importlib.import_module("keepfold_business.audit")
    except ModuleNotFoundError as e:
        if e.name != "keepfold_business.audit":
            raise
        return
    audit.record(root, action, actor="system", via="cli", meta=meta)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError as e:
        raise LicenseError("the key is not in the KFB1 format") from e


def trusted_keys() -> dict[str, bytes]:
    """The public keys this build trusts (keys.json). Tests patch this function."""
    data = json.loads(KEYS_FILE.read_text(encoding="utf-8") or "{}")
    return {kid: base64.b64decode(v) for kid, v in data.items()}


def parse(key: str) -> tuple[bytes, dict, bytes]:
    """(payload bytes, payload dict, signature) of a key; nothing is trusted yet."""
    parts = key.strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("the key is not in the KFB1 format")
    raw, sig = _b64d(parts[1]), _b64d(parts[2])
    try:
        payload = json.loads(raw)
    except ValueError as e:
        raise LicenseError("the key is not in the KFB1 format") from e
    if not isinstance(payload, dict):
        raise LicenseError("the key is not in the KFB1 format")
    return raw, payload, sig


def _check_fields(p: dict) -> None:
    ok = (
        p.get("v") == 1
        and p.get("plan") == "business"
        and all(isinstance(p.get(k), str) and p[k] for k in ("kid", "firm", "team"))
        and isinstance(p.get("seats"), int)
        and not isinstance(p["seats"], bool)
        and p["seats"] > 0
    )
    try:
        for k in ("issued", "expires"):
            date.fromisoformat(p[k])
    except KeyError, TypeError, ValueError:
        ok = False
    if not ok:
        raise LicenseError("the key's contents are not valid")


def verify(key: str, keys: dict[str, bytes]) -> dict:
    """The payload of `key` when its signature holds under the public key named by its `kid`;
    else LicenseError. Says nothing about dates or the team (`state` does)."""
    raw, payload, sig = parse(key)
    pub = keys.get(payload.get("kid"))
    if pub is None:
        raise LicenseError("the key was signed with a key this version does not know")
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, raw)
    except (InvalidSignature, ValueError) as e:
        raise LicenseError("the key's signature does not match: it was altered or forged") from e
    _check_fields(payload)
    return payload


def sign(payload: dict, private_key: Ed25519PrivateKey) -> str:
    """A KFB1 key for `payload`. Used by ee/tools/issue_key.py on the owner's machine."""
    _check_fields(payload)
    raw = json.dumps(
        {k: payload[k] for k in FIELDS}, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode()
    return f"{PREFIX}.{_b64e(raw)}.{_b64e(private_key.sign(raw))}"


def _active_count(root: Path) -> int:
    try:
        store = importlib.import_module("keepfold_business.store")
    except ModuleNotFoundError as e:
        if e.name != "keepfold_business.store":
            raise
        return 0  # shortcut: without a store module the seats in use read 0
    return store.Store(root).active_count()


def _now(now: datetime | date | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if not isinstance(now, datetime):
        return datetime(now.year, now.month, now.day, tzinfo=UTC)
    return now if now.tzinfo else now.replace(tzinfo=UTC)


def _clock_problem(root: Path, now: datetime) -> str | None:
    raw = setting(root, "max_seen_time")
    try:
        seen = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        seen = None
    if seen and now < seen - CLOCK_SLACK:
        return (
            f"this computer's clock ({now:%Y-%m-%d}) is more than a day behind the last time "
            f"the server saw ({seen:%Y-%m-%d}); set the clock right"
        )
    if seen is None or now - seen >= timedelta(hours=1):  # a write an hour at most
        set_setting(root, "max_seen_time", now.isoformat())
    return None


def _key_text(root: Path) -> str | None:
    try:
        return (Path(root) / "server" / KEY_FILE).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def check_key(root: Path, key: str) -> dict:
    """The payload of `key` if validly signed and bound to this team root; else LicenseError."""
    p = verify(key, trusted_keys())
    if p["team"] != (setting(root, "team_id") or ""):
        raise LicenseError("the key is for another team (see `license status` for this team id)")
    return p


def state(root: Path, now: datetime | date | None = None, active: int | None = None) -> dict:
    """mode (licensed|grace|evaluation|expired), firm, seats, used, days_left, team_id, why.
    `why` is empty when licensed; else the banner's reason. `active` overrides the user count."""
    root, t = Path(root), _now(now)
    today = t.date()
    team = setting(root, "team_id") or ""
    started = setting(root, "eval_started")
    if not started:  # init always sets it; a missing row starts the clock now
        set_setting(root, "eval_started", started := today.isoformat(), replace=False)
    start = date.fromisoformat(started)
    pay, why = None, "no license key is installed"
    if key := _key_text(root):
        try:
            pay = check_key(root, key)
        except LicenseError as e:
            why = f"the installed key is not valid: {e}"
    firm, seats, mode, left = "", EVAL_SEATS, "expired", 0
    if pay:
        firm, seats = pay["firm"], pay["seats"]
        end = date.fromisoformat(pay["expires"])
        if today <= end:
            mode, left, why = "licensed", (end - today).days, ""
        elif today <= end + timedelta(days=GRACE_DAYS):
            mode, left = "grace", (end + timedelta(days=GRACE_DAYS) - today).days
            why = f"the key expired on {end}; renew within {left} days"
        else:
            why = f"the key expired on {end} and the {GRACE_DAYS} days of grace have passed"
    elif (elapsed := (today - start).days) <= EVAL_DAYS:
        mode, left = "evaluation", EVAL_DAYS - elapsed
        why += f"; evaluation: up to {EVAL_SEATS} users, {left} days left"
    else:
        why = f"the {EVAL_DAYS}-day evaluation ended on {start + timedelta(days=EVAL_DAYS)}; " + why
    if problem := _clock_problem(root, t):
        mode, left, why = "expired", 0, problem
    used = _active_count(root) if active is None else active
    return {
        "mode": mode,
        "firm": firm,
        "seats": seats,
        "used": used,
        "days_left": left,
        "team_id": team,
        "why": why,
    }


def shared_allowed(root: Path, now: datetime | date | None = None) -> bool:
    """May shared spaces be served? (`policy.view_for` empties the shared sets when not.)"""
    return state(root, now)["mode"] != "expired"


def can_activate(root: Path, active: int, now: datetime | date | None = None) -> bool:
    """May one more user be activated, given `active` users now? Refusing never cuts anyone off."""
    s = state(root, now, active)
    return s["mode"] != "expired" and active < s["seats"]


def _note(root: Path, st: dict, event: str) -> None:
    """One audit record when the state changed, or on an install or a remove."""
    last = setting(root, "license_mode")
    if event == "check" and last == st["mode"]:
        return
    set_setting(root, "license_mode", st["mode"])
    _audit(
        root,
        "license.state",
        event=event,
        mode=st["mode"],
        previous=last,
        seats=st["seats"],
        used=st["used"],
        days_left=st["days_left"],
    )


def install(root: Path, key: str) -> dict:
    """Install `key` (its text) as the team's license; LicenseError for one that is not validly
    signed for this team, and nothing changes. Returns the new `state`."""
    root, key = Path(root), key.strip()
    check_key(root, key)
    atomic.replace(root / "server" / KEY_FILE, key + "\n")
    _note(root, st := state(root), "install")
    return st


def daily_check(root: Path) -> None:
    """The once-a-day job (and at start): re-read the key and the clock, log, audit a change."""
    st = state(root)
    _note(Path(root), st, "check")
    log.info(
        "license: %s, %d days left, %d of %d users%s",
        st["mode"],
        st["days_left"],
        st["used"],
        st["seats"],
        f" ({st['why']})" if st["why"] else "",
    )


def team_parts(root: Path, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); the daily check."""
    from keepfold_business.server import Job

    return [], [Job("license", lambda: daily_check(root), every=86400)]


# ---- the CLI (called from cli.py's `license` commands) -----------------------------------------


def _team_root(root: Path | None) -> Path | None:
    p = root or os.environ.get("KEEPFOLD_TEAM_ROOT") or Path.cwd()
    p = Path(p)
    if (p / "server" / "team.db").exists():
        return p
    typer.echo(
        "Not a team root: set KEEPFOLD_TEAM_ROOT or run this inside the team root folder.", err=True
    )
    return None


def _show(root: Path) -> None:
    s = state(root)
    typer.echo(f"State:      {s['mode']}")
    if s["firm"]:
        typer.echo(f"Firm:       {s['firm']}")
    typer.echo(f"Users:      {s['used']} of {s['seats']}")
    typer.echo(f"Days left:  {s['days_left']}")
    typer.echo(f"Team id:    {s['team_id']}")
    if s["why"]:
        typer.echo(f"Note:       {s['why']}")


def cli_status(root: Path | None = None) -> int:
    """Run `keepfold business license status`; the exit code."""
    if (root := _team_root(root)) is None:
        return 2
    _show(root)
    return 0


def cli_install(key: str, root: Path | None = None) -> int:
    """Install a key given as text or as a file holding it; refuses one that does not verify."""
    if (root := _team_root(root)) is None:
        return 2
    try:
        text = Path(key).read_text(encoding="utf-8") if Path(key).is_file() else key
    except OSError:
        text = key
    try:
        install(root, text)
    except LicenseError as e:
        typer.echo(f"Not installed: {e}.", err=True)
        return 1
    _show(root)
    return 0


def cli_remove(root: Path | None = None) -> int:
    """Run `keepfold business license remove`; the exit code."""
    if (root := _team_root(root)) is None:
        return 2
    (root / "server" / KEY_FILE).unlink(missing_ok=True)
    _note(root, state(root), "remove")
    _show(root)
    return 0
