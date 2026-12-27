"""Per-user access tokens and the kill switch.

A token is `kft_` + 43 base64url characters (32 random bytes), shown once; team.db keeps only its
SHA-256. It carries no permissions: `policy.view_for` looks those up on every call. `verify`
refuses (Denied) an unknown, revoked or expired token, a user who is not active, and every token
while the kill switch is on. Raw tokens are never logged or stored; `secret_rules` refuses one
pasted into a note.

`Verifier` is what the server asks on each request: `verify` with a cache of TTL seconds that any
policy change (policy_gen, read from team.db on each call) drops at once, so a revoke, disable or
kill applies on the next call, from this process or another (the CLI). It is also the MCP
SDK's `TokenVerifier`."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import importlib
import logging
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
from mcp.server.auth.provider import AccessToken
from ulid import ULID

from keepfold_business import store as storemod
from keepfold_business.policy import Denied, Principal
from keepfold_business.store import Store

log = logging.getLogger("keepfold_business.server")

PREFIX = "kft_"
TTL_DAYS = 90
MAX_DAYS = 366
LABEL_RE = re.compile(r"^[A-Za-z0-9][\w.-]{0,39}$")  # it ends up in grader.client, user/label
TOKEN_RE = re.compile(r"^kft_[A-Za-z0-9_-]{43}$")
USED_EVERY = 60  # seconds between last_used_at writes for one token
MAX_HITS = 10_000  # Verifier cache entries before it starts over

_on_revoke: list[Callable[[list[str]], None]] = []


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def audit(root: Path, action: str, actor: str, via: str, **meta) -> None:
    """One audit record through audit.py, skipped while that module is missing."""
    try:
        chain = importlib.import_module("keepfold_business.audit")
    except ModuleNotFoundError as e:
        if e.name != "keepfold_business.audit":
            raise
        return
    chain.record(root, action, actor=actor, via=via, meta=meta or None)


def on_revoke(cb: Callable[[list[str]], None]) -> None:
    """Call `cb(token_ids)` after tokens are revoked or the kill switch goes on, in this process
    (the MCP registry closes their servers). Another process's revokes reach `verify` instead."""
    _on_revoke.append(cb)


def _fire(ids: list[str]) -> None:
    for cb in list(_on_revoke):
        try:
            cb(ids)
        except Exception as e:  # noqa: BLE001  (one listener's failure never stops a revoke)
            log.warning("a revoke listener failed: %s", type(e).__name__)


def note_use(row: dict, at: str, mark_used: Callable[[str], None]) -> None:
    """Record a token's use with `mark_used(token id)` at most once per USED_EVERY seconds. "Last
    used" is a hint: a busy database never refuses a valid token."""
    last = row["last_used_at"]
    if (
        not last
        or (datetime.fromisoformat(at) - datetime.fromisoformat(last)).total_seconds() >= USED_EVERY
    ):
        try:  # noqa: SIM105  # hot loop (runs once per authenticated request)
            mark_used(row["id"])
        except sqlite3.Error:
            pass


def issue(
    store: Store,
    user_id: str,
    label: str,
    ttl_days: int = TTL_DAYS,
    *,
    by: str | None = None,
    via: str = "cli",
) -> tuple[str, str]:
    """(token id, raw token) for an active user. Only the hash is kept; show the raw token once
    and never log it."""
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label) or not 1 <= ttl_days <= MAX_DAYS:
        raise ValueError(f"a label is 1-40 letters, digits, . _ or -; days are 1-{MAX_DAYS}")
    user = store.users_get(user_id)
    if user is None:
        raise Denied("auth")
    if user["status"] != "active":
        raise Denied("disabled")
    raw = PREFIX + secrets.token_urlsafe(32)
    tid = f"t-{str(ULID()).lower()}"
    expires = (datetime.now(UTC) + timedelta(days=ttl_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    store.tokens_add(tid, _hash(raw), user_id, label, by or user_id, expires)
    audit(store.root, "token.create", by or user_id, via, token=tid, user=user_id)
    return tid, raw


def verify(store: Store, raw: str, resource: str | None = None) -> Principal:
    """The Principal of a bearer token, read fresh from team.db; else Denied: auth (unknown,
    revoked, expired, malformed, or an AI app's token bound to another `resource` than the URL it
    is used at: RFC 8707, oauth.py), disabled (the user is not active), killed (the kill switch),
    policy (team.db unreadable). A CLI token is bound to no resource."""
    if not isinstance(raw, str) or not TOKEN_RE.fullmatch(raw):
        raise Denied("auth")
    h = _hash(raw)
    try:
        row = store.tokens_check(h)
    except sqlite3.Error as e:
        raise Denied("policy") from e
    if row is None or not hmac.compare_digest(row["hash"], h):
        raise Denied("auth")
    t = storemod.now()
    if (
        row["revoked_at"]
        or row["expires_at"] <= t
        or (row["resource"] and not (resource and hmac.compare_digest(row["resource"], resource)))
    ):
        raise Denied("auth")
    if row["user_status"] != "active":
        raise Denied("disabled")
    if row["kill"] == "1":
        raise Denied("killed")
    note_use(row, t, store.tokens_used)
    return Principal(user_id=row["user_id"], via="mcp", token_id=row["id"], label=row["label"])


def revoke(
    store: Store,
    *,
    token_id: str | None = None,
    user_id: str | None = None,
    all: bool = False,
    by: str,
    via: str = "cli",
) -> list[str]:  # noqa: A002  (`all` is the store's own keyword)
    """Revoke one token, every token of a user, or all of them; the ids revoked."""
    ids = store.tokens_revoke(by, token_id=token_id, user_id=user_id, all=all)
    audit(
        store.root,
        "token.revoke",
        by,
        via,
        count=len(ids),
        token=token_id,
        user=user_id,
        all=bool(all),
    )
    _fire(ids)
    return ids


def kill(store: Store, on: bool, by: str, via: str = "cli") -> None:
    """The kill switch: while on, `verify` refuses every token (web sign-in still works, so an
    admin can turn it off from the team page)."""
    store.set("kill", "1" if on else "0", bump=True)
    audit(store.root, "kill.on" if on else "kill.off", by, via)
    if on:
        _fire([t["id"] for t in store.tokens_list(live=True)])


def killed(store: Store) -> bool:
    """Is the kill switch on?"""
    return store.get("kill") == "1"


class Verifier:
    """`verify` with a short cache (see the module text). `principal(raw)` raises Denied;
    `verify_token` is the SDK's TokenVerifier (None when refused)."""

    TTL = 1.0

    def __init__(self, store: Store, ttl: float = TTL):
        self.store, self.ttl = store, ttl
        self._hits: dict[str, tuple[float, int, Principal]] = {}

    def principal(self, raw: str, resource: str | None = None) -> Principal:
        """The Principal of a raw token (`verify`, through the cache); Denied otherwise."""
        key = (_hash(raw) if isinstance(raw, str) else "", resource)
        # policy_gen is read from team.db on every call (one row): a revoke, disable or kill made
        # by ANOTHER process (the CLI) bumps it, so a cached token is never trusted past it.
        # The TTL only bounds what no bump covers (an expiry passing, an app's token rotating).
        try:
            gen = self.store.gen()
        except sqlite3.Error as e:
            raise Denied("policy") from e
        hit = self._hits.get(key)
        if hit and hit[1] == gen and time.monotonic() < hit[0]:
            return hit[2]
        self._hits.pop(key, None)
        if len(self._hits) > MAX_HITS:  # the resource half comes from the Host header (any port)
            self._hits.clear()
        p = verify(self.store, raw, resource)
        # gen was read before verify: a bump in between makes this entry stale at once
        self._hits[key] = (time.monotonic() + self.ttl, gen, p)
        return p

    async def verify_token(self, token: str, resource: str | None = None) -> AccessToken | None:
        """The SDK's TokenVerifier: `resource` is the URL the token is used at (the MCP mount
        passes its own), and an AI app's token bound elsewhere is refused."""
        try:
            p = await anyio.to_thread.run_sync(self.principal, token, resource)
        except Denied:
            return None
        return AccessToken(
            token=token, client_id=p.token_id or "", scopes=[], subject=p.user_id, resource=resource
        )


# ---- the CLI (`keepfold business token ...` and `kill ...`, through cli.py) ---------------------

ROOT = argparse.ArgumentParser(add_help=False)  # `--root` before or after the subcommand
ROOT.add_argument(
    "--root",
    default=argparse.SUPPRESS,
    help="The team root (default: KEEPFOLD_TEAM_ROOT or this folder).",
)


def cli_store(root: str | None) -> Store | None:
    """The team Store for `--root` (or the default team root); None, after a message, when there
    is no team root."""
    from keepfold_business.license import _team_root

    found = _team_root(Path(root) if root else None)
    return Store(found) if found else None


def cli_user(store: Store, who: str) -> dict | None:
    """A user by id (u-...) or email; prints a message and returns None when there is none."""
    u = store.users_get(who) if who.startswith("u-") else store.users_by_email(who)
    if u is None:
        print(f"No user {who!r}.")
    return u


def cli_token(args: list[str]) -> int:
    """Run `keepfold business token ...`; the exit code."""
    a = _token_parser().parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.cmd == "issue":
        return _cli_issue(store, a)
    if a.cmd == "list":
        return _cli_list(store, a)
    return _cli_revoke(store, a)


def _token_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business token",
        description="Issue, list and revoke member tokens.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("issue", help="Make a token for a user; it is shown once.", parents=[ROOT])
    p.add_argument("user", help="The user's id (u-...) or email.")
    p.add_argument("--label", default="cli", help="Where it will be used, e.g. laptop.")
    p.add_argument("--days", type=int, default=TTL_DAYS)
    p = sub.add_parser("list", help="List tokens (never the tokens themselves).", parents=[ROOT])
    p.add_argument("--user", help="Only this user's (id or email).")
    p.add_argument("--live", action="store_true", help="Only those not revoked or expired.")
    p = sub.add_parser("revoke", help="Revoke a token, a user's tokens, or all.", parents=[ROOT])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("token_id", nargs="?", help="The token's id (t-...).")
    g.add_argument("--user", help="Every token of this user (id or email).")
    g.add_argument("--all", action="store_true", help="Every token of every user.")
    return ap


def _filter_user(store: Store, who: str | None) -> tuple[bool, str | None]:
    """(found, user id) of an optional `--user` filter: none given is found with no id; an
    unknown one has already printed its message."""
    if not who:
        return True, None
    if (u := cli_user(store, who)) is None:
        return False, None
    return True, u["id"]


def _cli_issue(store: Store, a: argparse.Namespace) -> int:
    if (u := cli_user(store, a.user)) is None:
        return 1
    try:
        tid, raw = issue(store, u["id"], a.label, a.days, by="cli")
    except (ValueError, Denied) as e:
        print(f"Not issued: {e}.")
        return 1
    print(f"Token {tid} for {u['email']} ({a.label}), valid {a.days} days.")
    print("It is shown this once; paste it into `keepfold business join` now:")
    print(raw)
    return 0


def _cli_list(store: Store, a: argparse.Namespace) -> int:
    found, uid = _filter_user(store, a.user)
    if not found:
        return 1
    t = storemod.now()
    for r in store.tokens_list(uid, live=a.live):
        state = "revoked" if r["revoked_at"] else "expired" if r["expires_at"] <= t else "live"
        print(
            f"{r['id']}  {r['user_id']}  {r['label']:<16} {state:<8} "
            f"expires {r['expires_at'][:10]}  last used {(r['last_used_at'] or '-')[:16]}"
        )
    return 0


def _cli_revoke(store: Store, a: argparse.Namespace) -> int:
    found, uid = _filter_user(store, a.user)
    if not found:
        return 1
    ids = revoke(store, token_id=a.token_id, user_id=uid, all=a.all, by="cli")
    print(f"Revoked {len(ids)} token(s)." + (f" {', '.join(ids)}" if ids else ""))
    return 0


def cli_kill(args: list[str]) -> int:
    """Run `keepfold business kill on|off|status`; the exit code."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business kill",
        description="The kill switch: refuse every token at once.",
    )
    ap.add_argument("state", choices=("on", "off", "status"))
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.state != "status":
        kill(store, a.state == "on", by="cli")
    print("Kill switch: " + ("ON, every token is refused" if killed(store) else "off"))
    return 0
