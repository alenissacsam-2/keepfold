"""Server state in `server/team.db`: users, identities, local credentials, web
sessions, tokens, spaces, grants, settings and the OAuth sign-ins of AI apps (oauth.py). Never
a vault: nothing an AI app writes can change policy.

Every call opens its own connection (WAL, secure_delete=ON, foreign_keys=ON) and reads in
autocommit, so a change made by another process (the CLI) is seen on the next call. Every write
that changes who may see what bumps `policy_gen` in the same transaction; `policy.view_for` and
`tokens.Verifier` key their caches on it.

Times are UTC text, `YYYY-MM-DDTHH:MM:SSZ`, which sorts as it compares."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from ulid import ULID

ROLES = ("admin", "member", "viewer")
STATUSES = ("invited", "active", "disabled", "deleted")
DISABLED_BY = ("scim", "admin")
PERMS = ("read", "write", "steward")  # each includes the ones before it
SPACE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,80}$")  # vault.ID_RE
RESERVED = ("users", "server")
USER_RE = re.compile(r"^u-[0-9a-z]{26}$")
GROUP_RE = re.compile(r"^g-[0-9a-z]{26}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL CHECK (role IN ('admin','member','viewer')),
  status TEXT NOT NULL CHECK (status IN ('invited','active','disabled','deleted')),
  created_at TEXT NOT NULL, disabled_at TEXT, disabled_by TEXT);
CREATE TABLE IF NOT EXISTS identities (
  issuer TEXT NOT NULL, subject TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id),
  email_at_bind TEXT, created_at TEXT NOT NULL, PRIMARY KEY (issuer, subject));
CREATE TABLE IF NOT EXISTS local_creds (
  user_id TEXT PRIMARY KEY REFERENCES users(id), pw TEXT, totp_secret TEXT,
  totp_on INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0, locked_until TEXT);
CREATE TABLE IF NOT EXISTS web_sessions (
  id_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), csrf TEXT NOT NULL,
  created TEXT NOT NULL, last_seen TEXT NOT NULL, expires TEXT NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS saml_pending (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, next TEXT NOT NULL, browser TEXT NOT NULL,
  expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saml_seen (key TEXT PRIMARY KEY, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (
  id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL REFERENCES users(id),
  label TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
  expires_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT, revoked_by TEXT, resource TEXT);
CREATE TABLE IF NOT EXISTS spaces (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, retention_days INTEGER, created_at TEXT NOT NULL,
  deleted_at TEXT, held_at TEXT, hold_reason TEXT);
CREATE TABLE IF NOT EXISTS grants (
  space_id TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE, principal TEXT NOT NULL,
  perm TEXT NOT NULL CHECK (perm IN ('read','write','steward')), granted_by TEXT NOT NULL,
  granted_at TEXT NOT NULL, PRIMARY KEY (space_id, principal));
CREATE TABLE IF NOT EXISTS oauth_clients (id TEXT PRIMARY KEY, info TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS oauth_codes (
  hash TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('request','code','refresh')),
  client_id TEXT NOT NULL, user_id TEXT, token_id TEXT, data TEXT NOT NULL,
  expires_at TEXT NOT NULL, used_at TEXT);
CREATE INDEX IF NOT EXISTS oauth_codes_token ON oauth_codes(token_id);
CREATE TABLE IF NOT EXISTS app_policy (
  app TEXT PRIMARY KEY, disabled TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shares (
  id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, space TEXT NOT NULL, page TEXT NOT NULL,
  creator TEXT NOT NULL REFERENCES users(id), created TEXT NOT NULL, expires TEXT NOT NULL,
  revoked_at TEXT, revoked_by TEXT);
CREATE INDEX IF NOT EXISTS shares_creator ON shares(creator);
CREATE TABLE IF NOT EXISTS groups (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL, external_id TEXT,
  created_at TEXT NOT NULL, created_by TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS group_members (
  group_id TEXT NOT NULL REFERENCES groups(id), user_id TEXT NOT NULL REFERENCES users(id),
  added_by TEXT NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (group_id, user_id));
CREATE UNIQUE INDEX IF NOT EXISTS groups_name ON groups(name) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS groups_external ON groups(source, external_id)
  WHERE external_id IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS group_members_user ON group_members(user_id);
CREATE TABLE IF NOT EXISTS connectors (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, config TEXT NOT NULL, audience TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
  updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS conn_ids (
  cid TEXT NOT NULL REFERENCES connectors(id), ext TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES users(id),
  how TEXT NOT NULL CHECK (how IN ('admin','idp','email')),
  set_by TEXT NOT NULL, set_at TEXT NOT NULL, PRIMARY KEY (cid, ext));
CREATE INDEX IF NOT EXISTS conn_ids_user ON conn_ids(user_id);
CREATE TABLE IF NOT EXISTS conn_suppress (
  cid TEXT NOT NULL REFERENCES connectors(id), hash TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (cid, hash));
CREATE TABLE IF NOT EXISTS scim_tokens (
  id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, label TEXT NOT NULL, created_at TEXT NOT NULL,
  created_by TEXT NOT NULL, expires_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT,
  revoked_by TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email) WHERE status != 'deleted';
CREATE INDEX IF NOT EXISTS tokens_user ON tokens(user_id);
CREATE INDEX IF NOT EXISTS sessions_user ON web_sessions(user_id);
CREATE INDEX IF NOT EXISTS grants_principal ON grants(principal);
"""

_READY: set[Path] = set()
_ready_lock = threading.Lock()


def now() -> str:
    """The current UTC time as the text every stored time uses."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def db_path(root: Path) -> Path:
    """Where the team database of the team root `root` lives."""
    return Path(root) / "server" / "team.db"


def reserved_space(sid: str) -> bool:
    """`conn` and `conn-…` name connectors (`@conn/<cid>/<iid>` refs), never a space."""
    return sid == "conn" or sid.startswith("conn-")


# Columns added to a table after its first release: (table, columns). A team.db made before
# them gets each one here, as TEXT. The columns are, in order: the audience of an app's token
# (oauth.py); the identity provider's id for a user (SCIM); who disabled a user, 'scim' or
# 'admin' (NULL on a disabled row fails closed as 'admin'); the legal hold of a space (off by
# default).
LATER_COLUMNS = (
    ("tokens", ("resource",)),
    ("users", ("external_id", "disabled_by")),
    ("spaces", ("held_at", "hold_reason")),
)


def _add_later_columns(con: sqlite3.Connection) -> None:
    """Add each of `LATER_COLUMNS` the table lacks."""
    for table, columns in LATER_COLUMNS:
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for column in columns:
            if column not in have:
                # another process may add the column first
                with suppress(sqlite3.OperationalError):
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")


def _check_disabled_by(disabled_by: str | None, status: str | None) -> None:
    """Refuse (ValueError) a `disabled_by` that is unknown or goes with a status that is not off."""
    if disabled_by is not None and (
        disabled_by not in DISABLED_BY or status not in ("disabled", "deleted")
    ):
        raise ValueError("unknown disabled_by")


def _check_user_change(old: dict, role: str | None, status: str | None, disabled_by) -> None:
    """Refuse (ValueError) an unknown role, status or `disabled_by`, or a way back from deleted."""
    if (role and role not in ROLES) or (status and status not in STATUSES):
        raise ValueError("unknown role or status")
    _check_disabled_by(disabled_by, status)
    if old["status"] == "deleted" and status not in (None, "deleted"):
        raise ValueError("a deleted user stays deleted; add them again for a new id")


class Store:
    """The team database (`server/team.db`): every call opens its own connection."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = db_path(root)

    # ---- plumbing ---------------------------------------------------------------------------

    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)  # autocommit reads
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA secure_delete=ON")
        if self.path not in _READY:
            with _ready_lock:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(SCHEMA)
                _add_later_columns(con)
                _READY.add(self.path)
        return con

    def _one(self, sql: str, *args) -> dict | None:
        with closing(self._con()) as con:
            row = con.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, *args) -> list[dict]:
        with closing(self._con()) as con:
            return [dict(r) for r in con.execute(sql, args)]

    @contextmanager
    def tx(self, bump: bool = False) -> Iterator[sqlite3.Connection]:
        """One write transaction (BEGIN IMMEDIATE); `bump` raises policy_gen inside it."""
        with closing(self._con()) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                if bump:
                    _bump(con)
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    # ---- settings, policy_gen ---------------------------------------------------------------

    def get(self, key: str, default: str | None = None) -> str | None:
        """The value of setting `key`, or `default` when it is not set."""
        row = self._one("SELECT value FROM settings WHERE key=?", key)
        return row["value"] if row else default

    def set(self, key: str, value: str, bump: bool = False) -> None:
        """Set `key` to `value`; `bump` also raises policy_gen in the same transaction."""
        with self.tx(bump=bump) as con:
            con.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))

    def gen(self) -> int:
        """The current policy generation."""
        return int(self.get("policy_gen", "0"))

    def bump(self) -> int:
        """Raise the policy generation and return the new one."""
        with self.tx(bump=True):
            pass
        return self.gen()

    def active_count(self) -> int:
        """How many users are active (the seats in use)."""
        return self._one("SELECT count(*) AS n FROM users WHERE status='active'")["n"]

    # ---- users ------------------------------------------------------------------------------

    def _seat(self) -> None:
        """Refuse one more active user past the seats or the evaluation cap; no
        current user is cut off. shortcut: two activations at the same instant can both pass;
        it is a seat count, not an access boundary."""
        from keepfold_business import license
        from keepfold_business.policy import Denied

        if not license.can_activate(self.root, self.active_count()):
            raise Denied("license")

    def users_add(
        self,
        email: str,
        name: str = "",
        role: str = "member",
        status: str = "active",
        *,
        disabled_by: str | None = None,
    ) -> str:
        """A new user (`u-` + a ULID, never reused); `status="invited"` for one who has not
        signed in yet. An active one takes a seat (Denied("license") past the cap)."""
        email = email.strip().lower()
        if "@" not in email or role not in ROLES or status not in STATUSES:
            raise ValueError("a user needs an email, a known role and a known status")
        _check_disabled_by(disabled_by, status)
        if status == "active":
            self._seat()
        uid = f"u-{str(ULID()).lower()}"
        off = status in ("disabled", "deleted")
        try:
            with self.tx(bump=True) as con:
                con.execute(
                    "INSERT INTO users (id, email, name, role, status, created_at, disabled_at, "
                    "disabled_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        uid,
                        email,
                        name,
                        role,
                        status,
                        now(),
                        now() if off else None,
                        disabled_by if off else None,
                    ),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("a user with that email exists") from e
        return uid

    def users_erase(self, user_id: str) -> bool:
        """For a deleted user: blank the email and name, drop their sign-in bindings and local
        password, and keep the row and id (audit records name the id, which is never reused).
        False when the user is unknown or not deleted."""
        old = self.users_get(user_id)
        if old is None or old["status"] != "deleted":
            return False
        with self.tx(bump=True) as con:
            con.execute(
                "UPDATE users SET email=?, name='' WHERE id=?",
                (f"erased+{user_id}@invalid", user_id),
            )
            con.execute("DELETE FROM identities WHERE user_id=?", (user_id,))
            con.execute("DELETE FROM local_creds WHERE user_id=?", (user_id,))
        return True

    def users_get(self, user_id: str) -> dict | None:
        """The user with this id, or None."""
        return self._one("SELECT * FROM users WHERE id=?", user_id)

    def users_by_email(self, email: str) -> dict | None:
        """The live (not deleted) user with this email, or None."""
        return self._one(
            "SELECT * FROM users WHERE email=? AND status != 'deleted'", email.strip().lower()
        )

    def users_list(self, status: str | None = None) -> list[dict]:
        """The users, oldest first; only those with `status` when it is given."""
        if status:
            return self._all("SELECT * FROM users WHERE status=? ORDER BY created_at", status)
        return self._all("SELECT * FROM users ORDER BY created_at")

    def users_set(
        self,
        user_id: str,
        *,
        role: str | None = None,
        status: str | None = None,
        name: str | None = None,
        disabled_by: str | None = None,
    ) -> bool:
        """Change a user's role, status or name. Activating checks the seat cap and clears
        `disabled_by`; disabling or deleting ends their web sessions in the same transaction.
        False: no such user."""
        old = self.users_get(user_id)
        if old is None:
            return False
        _check_user_change(old, role, status, disabled_by)
        if status == "active" and old["status"] != "active":
            self._seat()
        with self.tx(bump=True) as con:
            if role:
                con.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
            if name is not None:
                con.execute("UPDATE users SET name=? WHERE id=?", (name, user_id))
            if status:
                off = status in ("disabled", "deleted")
                con.execute(
                    "UPDATE users SET status=?, disabled_at=?, disabled_by=? WHERE id=?",
                    (status, now() if off else None, disabled_by if off else None, user_id),
                )
                if off:
                    con.execute("DELETE FROM web_sessions WHERE user_id=?", (user_id,))
        return True

    def users_update(self, user_id: str, **fields) -> bool:
        """Set a user's `email`, `name` and/or `external_id` (SCIM). ValueError when the email is
        taken by another live user; False: no such user."""
        if not fields or set(fields) - {"email", "name", "external_id"}:
            raise ValueError("a user's email, name and external_id can change here")
        sets = ", ".join(f"{k}=?" for k in fields)
        try:
            with self.tx(bump=True) as con:
                return (
                    con.execute(
                        f"UPDATE users SET {sets} WHERE id=?", (*fields.values(), user_id)
                    ).rowcount
                    > 0
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("a user with that email exists") from e

    def users_delete(self, user_id: str) -> bool:
        """Mark a user deleted: the row and id stay, so the id is never given out again."""
        return self.users_set(user_id, status="deleted")

    # ---- identities, local credentials, web sessions ----------------------------------

    def identities_bind(self, issuer: str, subject: str, user_id: str, email: str) -> None:
        """Bind a sign-in identity to a user; ValueError when it is taken or the user is unknown."""
        try:
            with self.tx() as con:
                con.execute(
                    "INSERT INTO identities VALUES (?, ?, ?, ?, ?)",
                    (issuer, subject, user_id, email.strip().lower(), now()),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("that identity is bound already, or the user is unknown") from e

    def identities_get(self, issuer: str, subject: str) -> dict | None:
        """The identity row for (`issuer`, `subject`), or None."""
        return self._one("SELECT * FROM identities WHERE issuer=? AND subject=?", issuer, subject)

    def identities_for(self, user_id: str) -> list[dict]:
        """Every sign-in identity bound to the user."""
        return self._all("SELECT * FROM identities WHERE user_id=?", user_id)

    def identities_remove(self, issuer: str, subject: str) -> bool:
        """Unbind an identity; False when there was none."""
        with self.tx() as con:
            return (
                con.execute(
                    "DELETE FROM identities WHERE issuer=? AND subject=?", (issuer, subject)
                ).rowcount
                > 0
            )

    CRED_FIELDS = ("pw", "totp_secret", "totp_on", "failures", "locked_until")

    def creds_get(self, user_id: str) -> dict | None:
        """The user's local credential row (password, TOTP, lockout), or None."""
        return self._one("SELECT * FROM local_creds WHERE user_id=?", user_id)

    def creds_set(self, user_id: str, **fields) -> None:
        """Insert or update the named fields of a user's local credentials."""
        if not fields or set(fields) - set(self.CRED_FIELDS):
            raise ValueError(f"credential fields are {self.CRED_FIELDS}")
        cols = ", ".join(fields)
        sets = ", ".join(f"{k}=excluded.{k}" for k in fields)
        with self.tx() as con:
            con.execute(
                f"INSERT INTO local_creds (user_id, {cols}) VALUES (?{', ?' * len(fields)})"
                f" ON CONFLICT(user_id) DO UPDATE SET {sets}",
                (user_id, *fields.values()),
            )

    def sessions_add(
        self, id_hash: str, user_id: str, csrf: str, expires: str, ip: str | None = None
    ) -> None:
        """Store a web session, keyed by the hash of its cookie, with its CSRF token and expiry."""
        t = now()
        with self.tx() as con:
            con.execute(
                "INSERT INTO web_sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id_hash, user_id, csrf, t, t, expires, ip),
            )

    def sessions_get(self, id_hash: str) -> dict | None:
        """The web session with this cookie hash, or None."""
        return self._one("SELECT * FROM web_sessions WHERE id_hash=?", id_hash)

    def sessions_touch(self, id_hash: str) -> None:
        """Note that the session was used just now."""
        with self.tx() as con:
            con.execute("UPDATE web_sessions SET last_seen=? WHERE id_hash=?", (now(), id_hash))

    def sessions_remove(self, *, id_hash: str | None = None, user_id: str | None = None) -> int:
        """End the session with this cookie hash, or every session of the user; how many went."""
        if (id_hash is None) == (user_id is None):
            raise ValueError("give one of id_hash or user_id")
        col, val = ("id_hash", id_hash) if id_hash else ("user_id", user_id)
        with self.tx() as con:
            return con.execute(f"DELETE FROM web_sessions WHERE {col}=?", (val,)).rowcount

    # ---- SAML sign-in state (saml.py) -------------------------------------------------------

    def saml_pending_add(
        self, rid: str, provider: str, next_: str, browser: str, expires: str, *, cap: int = 10_000
    ) -> bool:
        """Keep an AuthnRequest id until `expires`; False when the table is full of live rows."""
        with self.tx() as con:
            con.execute("DELETE FROM saml_pending WHERE expires <= ?", (now(),))
            if con.execute("SELECT count(*) FROM saml_pending").fetchone()[0] >= cap:
                return False
            con.execute(
                "INSERT INTO saml_pending VALUES (?, ?, ?, ?, ?)",
                (rid, provider, next_, browser, expires),
            )
        return True

    def saml_pending_take(self, rid: str, at: str | None = None) -> dict | None:
        """The live row of request `rid`, deleted in the same transaction: a request id is used
        once, so a second response to it finds nothing."""
        with self.tx() as con:
            row = con.execute("SELECT * FROM saml_pending WHERE id=?", (rid,)).fetchone()
            con.execute("DELETE FROM saml_pending WHERE id=?", (rid,))
        return dict(row) if row and row["expires"] > (at or now()) else None

    def saml_seen_add(
        self, key: str, expires: str, at: str | None = None, cap: int = 100_000
    ) -> bool:
        """Remember an assertion `key` until `expires`; False when it is already remembered
        (a replay) or the table is full of live rows (fail closed)."""
        with self.tx() as con:
            con.execute("DELETE FROM saml_seen WHERE expires <= ?", (at or now(),))
            if con.execute("SELECT count(*) FROM saml_seen").fetchone()[0] >= cap:
                return False
            return (
                con.execute(
                    "INSERT OR IGNORE INTO saml_seen VALUES (?, ?)", (key, expires)
                ).rowcount
                == 1
            )

    # ---- tokens (tokens.py) -----------------------------------------------------------------

    def tokens_add(
        self, token_id: str, hash_: str, user_id: str, label: str, created_by: str, expires_at: str
    ) -> None:
        """Store a team token by the hash of its secret, never the secret."""
        with self.tx() as con:
            con.execute(
                "INSERT INTO tokens (id, hash, user_id, label, created_at, created_by, "
                "expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (token_id, hash_, user_id, label, now(), created_by, expires_at),
            )

    def tokens_check(self, hash_: str) -> dict | None:
        """The token row with its user's status and the kill switch, in one read."""
        return self._one(
            "SELECT t.*, u.status AS user_status, "
            "(SELECT value FROM settings WHERE key='kill') AS kill "
            "FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.hash=?",
            hash_,
        )

    def tokens_used(self, token_id: str) -> None:
        """Note that the token was used just now."""
        with self.tx() as con:
            con.execute("UPDATE tokens SET last_used_at=? WHERE id=?", (now(), token_id))

    def tokens_list(self, user_id: str | None = None, live: bool = False) -> list[dict]:
        """Tokens (never their hashes), newest first; `live`: not revoked and not expired."""
        sql = (
            "SELECT id, user_id, label, created_at, created_by, expires_at, last_used_at, "
            "revoked_at, revoked_by FROM tokens WHERE 1=1"
        )
        args: list = []
        if user_id:
            sql, args = sql + " AND user_id=?", [user_id]
        if live:
            sql, args = sql + " AND revoked_at IS NULL AND expires_at > ?", [*args, now()]
        return self._all(sql + " ORDER BY created_at DESC, id DESC", *args)

    def tokens_revoke(
        self, by: str, *, token_id: str | None = None, user_id: str | None = None, all: bool = False
    ) -> list[str]:  # noqa: A002
        """Revoke the live tokens of one `token_id`, one `user_id` or `all`; returns their ids."""
        if sum((token_id is not None, user_id is not None, bool(all))) != 1:
            raise ValueError("give exactly one of token_id, user_id or all")
        where, args = (
            ("id=?", (token_id,))
            if token_id
            else ("user_id=?", (user_id,))
            if user_id
            else ("1=1", ())
        )
        with self.tx(bump=True) as con:
            ids = [
                r["id"]
                for r in con.execute(
                    f"SELECT id FROM tokens WHERE {where} AND revoked_at IS NULL", args
                )
            ]
            con.executemany(
                "UPDATE tokens SET revoked_at=?, revoked_by=? WHERE id=?",
                [(now(), by, i) for i in ids],
            )
        return ids

    # ---- SCIM tokens (scim.py): their own table, so no member route can ever accept one ---------

    def scim_tokens_add(
        self, token_id: str, hash_: str, label: str, created_by: str, expires_at: str
    ) -> None:
        """Store a SCIM token by the hash of its secret, never the secret."""
        with self.tx() as con:
            con.execute(
                "INSERT INTO scim_tokens (id, hash, label, created_at, created_by, "
                "expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (token_id, hash_, label, now(), created_by, expires_at),
            )

    def scim_tokens_check(self, hash_: str) -> dict | None:
        """The SCIM token row with the kill switch, in one read."""
        return self._one(
            "SELECT t.*, (SELECT value FROM settings WHERE key='kill') AS kill "
            "FROM scim_tokens t WHERE t.hash=?",
            hash_,
        )

    def scim_tokens_used(self, token_id: str) -> None:
        """Note that the SCIM token was used just now."""
        with self.tx() as con:
            con.execute("UPDATE scim_tokens SET last_used_at=? WHERE id=?", (now(), token_id))

    def scim_tokens_list(self) -> list[dict]:
        """SCIM tokens (never their hashes), newest first."""
        return self._all(
            "SELECT id, label, created_at, created_by, expires_at, last_used_at, "
            "revoked_at, revoked_by FROM scim_tokens "
            "ORDER BY created_at DESC, id DESC"
        )

    def scim_tokens_revoke(self, token_id: str, by: str) -> bool:
        """Revoke a SCIM token; False when it is unknown or already revoked."""
        with self.tx() as con:
            return (
                con.execute(
                    "UPDATE scim_tokens SET revoked_at=?, revoked_by=? WHERE id=? AND "
                    "revoked_at IS NULL",
                    (now(), by, token_id),
                ).rowcount
                > 0
            )

    # ---- share links (share.py): a hash, never the token --------------------------------------

    def shares_add(
        self, share_id: str, hash_: str, space: str, page: str, creator: str, expires: str
    ) -> None:
        """Store a share link by the hash of its token, never the token."""
        with self.tx() as con:
            con.execute(
                "INSERT INTO shares (id, hash, space, page, creator, created, expires) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (share_id, hash_, space, page, creator, now(), expires),
            )

    def shares_by_hash(self, hash_: str) -> dict | None:
        """The share link with this token hash, or None."""
        return self._one("SELECT * FROM shares WHERE hash=?", hash_)

    def shares_get(self, share_id: str) -> dict | None:
        """The share link with this id, or None."""
        return self._one("SELECT * FROM shares WHERE id=?", share_id)

    def shares_list(self, creator: str) -> list[dict]:
        """A member's own links, newest first, without their hashes."""
        return self._all(
            "SELECT id, space, page, created, expires, revoked_at FROM shares "
            "WHERE creator=? ORDER BY created DESC, id DESC",
            creator,
        )

    def shares_revoke(self, share_id: str, by: str) -> bool:
        """Revoke a share link; False when it is unknown or already revoked."""
        with self.tx() as con:
            return (
                con.execute(
                    "UPDATE shares SET revoked_at=?, revoked_by=? WHERE id=? AND "
                    "revoked_at IS NULL",
                    (now(), by, share_id),
                ).rowcount
                > 0
            )

    def shares_revoke_page(self, space: str, pages: list[str], by: str) -> int:
        """Revoke every live link to these pages of `space` (a forgotten page: a page later made
        under the same id must not show under an old link). How many."""
        if not pages:
            return 0
        with self.tx() as con:
            return con.execute(
                "UPDATE shares SET revoked_at=?, revoked_by=? WHERE space=? AND revoked_at IS NULL "
                f"AND page IN ({', '.join('?' * len(pages))})",
                (now(), by, space, *pages),
            ).rowcount

    def shares_prune(self, before: str) -> int:
        """Delete links that expired or were revoked before `before`."""
        with self.tx() as con:
            return con.execute(
                "DELETE FROM shares WHERE expires < ? OR revoked_at < ?", (before, before)
            ).rowcount

    # ---- per-app tool policy (policy.tools_off, web_admin) ----------------------------------

    def token_client(self, token_id: str | None) -> str | None:
        """The OAuth client_id the server recorded when it issued this token's sign-in (oauth.py
        keeps it on the grant's code and refresh rows), else None: a token made by hand has none."""
        row = self._one(
            "SELECT client_id FROM oauth_codes WHERE token_id=? AND kind IN "
            "('code','refresh') ORDER BY expires_at DESC LIMIT 1",
            token_id,
        )
        return row["client_id"] if row else None

    def app_policy_all(self) -> dict[str, list[str]]:
        """Every app's list of turned-off tools, by app."""
        return {
            r["app"]: json.loads(r["disabled"])
            for r in self._all("SELECT app, disabled FROM app_policy ORDER BY app")
        }

    def app_policy_set(self, app: str, tools: list[str] | None, by: str) -> None:
        """Set the tools turned off for `app` (an empty list keeps a row, which exempts the app
        from the "default" row); None removes the row. Bumps policy_gen."""
        with self.tx(bump=True) as con:
            if tools is None:
                con.execute("DELETE FROM app_policy WHERE app=?", (app,))
            else:
                con.execute(
                    "INSERT OR REPLACE INTO app_policy VALUES (?, ?, ?, ?)",
                    (app, json.dumps(sorted(set(tools))), now(), by),
                )

    # ---- spaces and grants ------------------------------------------------------------------

    def spaces_add(self, sid: str, name: str, retention_days: int | None = None) -> None:
        """Add a shared space `sid`, optionally with a retention period in days."""
        if (
            not SPACE_RE.fullmatch(sid)
            or sid in RESERVED
            or sid.startswith("u-")
            or reserved_space(sid)
        ):
            raise ValueError(
                "a space id is a lowercase slug, not users, server, conn, conn-… or u-…"
            )
        try:
            with self.tx(bump=True) as con:
                con.execute(
                    "INSERT INTO spaces (id, name, retention_days, created_at) VALUES (?, ?, ?, ?)",
                    (sid, name, retention_days, now()),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("that space id is taken (ids are never reused)") from e

    def spaces_get(self, sid: str) -> dict | None:
        """The space with this id, or None."""
        return self._one("SELECT * FROM spaces WHERE id=?", sid)

    def spaces_list(self, include_deleted: bool = False) -> list[dict]:
        """The spaces by id, without the deleted ones unless `include_deleted`."""
        where = "" if include_deleted else " WHERE deleted_at IS NULL"
        return self._all(f"SELECT * FROM spaces{where} ORDER BY id")

    def spaces_set(self, sid: str, **fields) -> bool:
        """Change a space's `name`, `retention_days` (None: keep forever) and/or legal hold
        (`held_at`, `hold_reason`; None: no hold)."""
        if not fields or set(fields) - {"name", "retention_days", "held_at", "hold_reason"}:
            raise ValueError("a space's name, retention_days and hold can change")
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.tx(bump=True) as con:
            return (
                con.execute(
                    f"UPDATE spaces SET {sets} WHERE id=?", (*fields.values(), sid)
                ).rowcount
                > 0
            )

    def spaces_delete(self, sid: str) -> bool:
        """Mark a space deleted (its id is never reused); its grants stop counting at once."""
        with self.tx(bump=True) as con:
            return (
                con.execute(
                    "UPDATE spaces SET deleted_at=? WHERE id=? AND deleted_at IS NULL", (now(), sid)
                ).rowcount
                > 0
            )

    def grants_add(self, sid: str, principal: str, perm: str, by: str) -> None:
        """Grant `perm` on space `sid` to a user id, a live group id (`g-…`) or `*` (every active
        user); replaces the principal's earlier grant on that space."""
        if (
            perm not in PERMS
            or not isinstance(principal, str)
            or not (
                principal == "*" or USER_RE.fullmatch(principal) or GROUP_RE.fullmatch(principal)
            )
        ):
            raise ValueError("a grant is read, write or steward, to u-…, g-… or *")
        try:
            with self.tx(bump=True) as con:
                if (
                    GROUP_RE.fullmatch(principal)
                    and not con.execute(
                        "SELECT 1 FROM groups WHERE id=? AND deleted_at IS NULL", (principal,)
                    ).fetchone()
                ):
                    raise ValueError("no such group")
                con.execute(
                    "INSERT OR REPLACE INTO grants VALUES (?, ?, ?, ?, ?)",
                    (sid, principal, perm, by, now()),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("no such space") from e

    def grants_remove(self, sid: str, principal: str) -> bool:
        """Remove the principal's grant on the space; False when there was none."""
        with self.tx(bump=True) as con:
            return (
                con.execute(
                    "DELETE FROM grants WHERE space_id=? AND principal=?", (sid, principal)
                ).rowcount
                > 0
            )

    def grants_list(self, sid: str | None = None) -> list[dict]:
        """The grants of one space, or of every space, by principal."""
        if sid:
            return self._all("SELECT * FROM grants WHERE space_id=? ORDER BY principal", sid)
        return self._all("SELECT * FROM grants ORDER BY space_id, principal")

    def view_rows(self, user_id: str) -> tuple[int, dict | None, list[dict]]:
        """(policy_gen, the user, their grants on live spaces, read together): those to the user,
        to `*`, and to a live group the user is in."""
        with closing(self._con()) as con:
            con.execute("BEGIN")  # one snapshot for the three reads
            try:
                g = con.execute("SELECT value FROM settings WHERE key='policy_gen'").fetchone()
                u = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
                grants = con.execute(
                    "SELECT g.space_id, g.perm FROM grants g JOIN spaces s ON s.id = g.space_id "
                    "WHERE s.deleted_at IS NULL AND (g.principal IN (?, '*') OR g.principal IN "
                    "(SELECT m.group_id FROM group_members m JOIN groups r ON r.id = m.group_id "
                    "WHERE m.user_id = ? AND r.deleted_at IS NULL))",
                    (user_id, user_id),
                ).fetchall()
            finally:
                con.execute("COMMIT")
        return int(g[0]) if g else 0, dict(u) if u else None, [dict(r) for r in grants]

    # ---- groups (groups.py): a grant may name one; membership applies at the next call ----------

    def groups_add(
        self, name: str, by: str, source: str = "local", external_id: str | None = None
    ) -> str:
        """A new live group (`g-` + a ULID, never reused). ValueError for a bad or taken name, or
        an external id already mapped to another live group of that source."""
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise ValueError("a group name is 1-80 printable characters")
        gid = f"g-{str(ULID()).lower()}"
        try:
            with self.tx(bump=True) as con:
                con.execute(
                    "INSERT INTO groups (id, name, source, external_id, created_at, "
                    "created_by) VALUES (?, ?, ?, ?, ?, ?)",
                    (gid, name, source, external_id, now(), by),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("a live group has that name, or that external id") from e
        return gid

    def groups_get(self, gid: str) -> dict | None:
        """The live group `gid`, else None."""
        return self._one("SELECT * FROM groups WHERE id=? AND deleted_at IS NULL", gid)

    def groups_by_name(self, name: str) -> dict | None:
        """The live group with this name, or None."""
        return self._one("SELECT * FROM groups WHERE name=? AND deleted_at IS NULL", name)

    def groups_list(self) -> list[dict]:
        """Live groups by name, each with `members` (a count) and `member_ids`."""
        with closing(self._con()) as con:
            con.execute("BEGIN")  # one snapshot for both reads
            try:
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT * FROM groups WHERE deleted_at IS NULL ORDER BY name, id"
                    )
                ]
                mem = con.execute(
                    "SELECT group_id, user_id FROM group_members ORDER BY user_id"
                ).fetchall()
            finally:
                con.execute("COMMIT")
        for r in rows:
            r["member_ids"] = [m["user_id"] for m in mem if m["group_id"] == r["id"]]
            r["members"] = len(r["member_ids"])
        return rows

    def groups_rename(self, gid: str, name: str) -> bool:
        """Rename a live group (SCIM). ValueError for a bad or taken name; False: no such group."""
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise ValueError("a group name is 1-80 printable characters")
        try:
            with self.tx() as con:
                return (
                    con.execute(
                        "UPDATE groups SET name=? WHERE id=? AND deleted_at IS NULL", (name, gid)
                    ).rowcount
                    > 0
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("a live group has that name") from e

    def groups_delete(self, gid: str) -> tuple[int, int] | None:
        """Soft-delete a live group; its grants and memberships go in the same transaction.
        (grants removed, members removed), or None when there is no such live group."""
        with self.tx(bump=True) as con:
            if not con.execute(
                "UPDATE groups SET deleted_at=? WHERE id=? AND deleted_at IS NULL", (now(), gid)
            ).rowcount:
                return None
            g = con.execute("DELETE FROM grants WHERE principal=?", (gid,)).rowcount
            m = con.execute("DELETE FROM group_members WHERE group_id=?", (gid,)).rowcount
        return g, m

    def groups_member(self, gid: str, user_id: str, by: str, add: bool = True) -> bool:
        """Add (or remove) one user of a live group. False when nothing changed; ValueError for
        an unknown group, or an unknown or deleted user when adding."""
        with self.tx(bump=True) as con:
            if not con.execute(
                "SELECT 1 FROM groups WHERE id=? AND deleted_at IS NULL", (gid,)
            ).fetchone():
                raise ValueError("no such group")
            if add:
                if not con.execute(
                    "SELECT 1 FROM users WHERE id=? AND status != 'deleted'", (user_id,)
                ).fetchone():
                    raise ValueError("no such user")
                return (
                    con.execute(
                        "INSERT OR IGNORE INTO group_members VALUES (?, ?, ?, ?)",
                        (gid, user_id, by, now()),
                    ).rowcount
                    > 0
                )
            return (
                con.execute(
                    "DELETE FROM group_members WHERE group_id=? AND user_id=?", (gid, user_id)
                ).rowcount
                > 0
            )

    def groups_map(self, gid: str, source: str | None, external_id: str | None) -> bool:
        """Set the sign-in provider (`source`, an issuer) and the provider's group value of a
        live group; both None: back to `local`. False for no such group; ValueError when that
        value is mapped to another live group."""
        if (source is None) != (external_id is None) or source == "local":
            raise ValueError("give an issuer and a group value, or neither")
        try:
            with self.tx(bump=True) as con:
                return (
                    con.execute(
                        "UPDATE groups SET source=?, external_id=? WHERE id=? AND deleted_at IS "
                        "NULL",
                        (source or "local", external_id, gid),
                    ).rowcount
                    > 0
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("that group value is mapped already") from e

    def groups_sync(self, user_id: str, issuer: str, values) -> tuple[int, int]:
        """Make `user_id`'s memberships in the live groups mapped to `issuer` exactly those whose
        external id is in `values`; no other group is touched. (added, removed); policy_gen is
        bumped only when something changed."""
        want = set(values)
        added = removed = 0
        if issuer == "local":  # the source word of local groups: never an issuer
            return 0, 0
        with self.tx() as con:
            have = {
                r[0]
                for r in con.execute(
                    "SELECT m.group_id FROM group_members m JOIN groups g ON g.id = m.group_id "
                    "WHERE m.user_id=? AND g.source=? AND g.deleted_at IS NULL",
                    (user_id, issuer),
                )
            }
            target = {
                r[0]
                for r in con.execute(
                    "SELECT id, external_id FROM groups WHERE source=? AND external_id IS NOT NULL "
                    "AND deleted_at IS NULL",
                    (issuer,),
                )
                if r[1] in want
            }
            for gid in target - have:
                added += con.execute(
                    "INSERT OR IGNORE INTO group_members VALUES (?, ?, ?, ?)",
                    (gid, user_id, "sync", now()),
                ).rowcount
            for gid in have - target:
                removed += con.execute(
                    "DELETE FROM group_members WHERE group_id=? AND user_id=?", (gid, user_id)
                ).rowcount
            if added or removed:
                _bump(con)
        return added, removed

    def groups_drop_user(self, user_id: str) -> int:
        """Remove `user_id` from every group; how many memberships went."""
        with self.tx(bump=True) as con:
            return con.execute("DELETE FROM group_members WHERE user_id=?", (user_id,)).rowcount

    def principal_rows(self, user_id: str) -> tuple[list[str], list[dict]]:
        """(the ids of the user's live groups, their bound identities), from one snapshot."""
        with closing(self._con()) as con:
            con.execute("BEGIN")
            try:
                groups = [
                    r[0]
                    for r in con.execute(
                        "SELECT m.group_id FROM group_members m JOIN groups g ON g.id = m.group_id "
                        "WHERE m.user_id=? AND g.deleted_at IS NULL ORDER BY m.group_id",
                        (user_id,),
                    )
                ]
                idents = [
                    dict(r)
                    for r in con.execute(
                        "SELECT issuer, subject FROM identities WHERE user_id=? "
                        "ORDER BY issuer, subject",
                        (user_id,),
                    )
                ]
            finally:
                con.execute("COMMIT")
        return groups, idents

    # ---- connectors (conn.py): definitions, identity mappings, forget suppressions ------------
    # Every change bumps policy_gen. Secrets are never here: they live in the credential store
    # under `conn-<id>`, and `config` holds only what conn.check_config accepted.

    def connectors_add(
        self, cid: str, kind: str, config: dict, audience: list[str], by: str
    ) -> None:
        """A new enabled connector; ValueError when the id is taken (ids are never reused, so the
        credential name `conn-<id>` is not either)."""
        try:
            with self.tx(bump=True) as con:
                con.execute(
                    "INSERT INTO connectors VALUES (?, ?, ?, ?, 1, ?, ?, ?, NULL)",
                    (
                        cid,
                        kind,
                        json.dumps(config, sort_keys=True),
                        json.dumps(audience),
                        now(),
                        by,
                        now(),
                    ),
                )
        except sqlite3.IntegrityError as e:
            raise ValueError("that connector id is taken (ids are never reused)") from e

    def connectors_get(self, cid: str) -> dict | None:
        """The live connector `cid` with `config` and `audience` decoded, else None."""
        return _conn_row(
            self._one("SELECT * FROM connectors WHERE id=? AND deleted_at IS NULL", cid)
        )

    def connectors_list(self) -> list[dict]:
        """The connectors that are not deleted, by id."""
        return [
            _conn_row(r)
            for r in self._all("SELECT * FROM connectors WHERE deleted_at IS NULL ORDER BY id")
        ]

    def connectors_set(self, cid: str, **fields) -> bool:
        """Change a live connector's `enabled`, `config` (a dict) and/or `audience` (a list);
        False when there is none."""
        if not fields or set(fields) - {"enabled", "config", "audience"}:
            raise ValueError("a connector's enabled, config and audience can change")
        vals = {
            k: (json.dumps(v, sort_keys=k == "config") if k != "enabled" else int(bool(v)))
            for k, v in fields.items()
        }
        sets = ", ".join(f"{k}=?" for k in vals)
        with self.tx(bump=True) as con:
            return (
                con.execute(
                    f"UPDATE connectors SET {sets}, updated_at=? WHERE id=? AND deleted_at IS NULL",
                    (*vals.values(), now(), cid),
                ).rowcount
                > 0
            )

    def connectors_delete(self, cid: str) -> int | None:
        """Mark a live connector deleted (hidden at the next call) and drop its identity
        mappings in the same transaction; how many mappings went, or None when there is none."""
        with self.tx(bump=True) as con:
            if not con.execute(
                "UPDATE connectors SET deleted_at=?, enabled=0 WHERE id=? AND deleted_at IS NULL",
                (now(), cid),
            ).rowcount:
                return None
            return con.execute("DELETE FROM conn_ids WHERE cid=?", (cid,)).rowcount

    def conn_ids_set(self, cid: str, ext: str, user_id: str, how: str, by: str) -> bool:
        """Map the upstream id `ext` of connector `cid` to a user. A weaker source (admin, idp,
        email: strongest first) never replaces a stronger one: then False and nothing changes."""
        if how not in CONN_HOW:
            raise ValueError("a mapping is made by admin, idp or email")
        with self.tx(bump=True) as con:
            if (
                not con.execute(
                    "SELECT 1 FROM connectors WHERE id=? AND deleted_at IS NULL", (cid,)
                ).fetchone()
                or not con.execute(
                    "SELECT 1 FROM users WHERE id=? AND status != 'deleted'", (user_id,)
                ).fetchone()
            ):
                raise ValueError("no such connector or user")
            old = con.execute(
                "SELECT how FROM conn_ids WHERE cid=? AND ext=?", (cid, ext)
            ).fetchone()
            if old and CONN_HOW.index(old[0]) < CONN_HOW.index(how):
                return False
            con.execute(
                "INSERT OR REPLACE INTO conn_ids VALUES (?, ?, ?, ?, ?, ?)",
                (cid, ext, user_id, how, by, now()),
            )
            return True

    def conn_ids_remove(self, cid: str, ext: str) -> bool:
        """Remove one connector identity mapping; False when there was none."""
        with self.tx(bump=True) as con:
            return (
                con.execute("DELETE FROM conn_ids WHERE cid=? AND ext=?", (cid, ext)).rowcount > 0
            )

    def conn_ids_list(self, cid: str | None = None, user_id: str | None = None) -> list[dict]:
        """The connector identity mappings, filtered by connector and/or user."""
        where = " AND ".join(f"{k}=?" for k, v in (("cid", cid), ("user_id", user_id)) if v)
        return self._all(
            "SELECT * FROM conn_ids" + (f" WHERE {where}" if where else "") + " ORDER BY cid, ext",
            *(v for v in (cid, user_id) if v),
        )

    def conn_ids_drop_user(self, user_id: str) -> int:
        """Remove every mapping of `user_id` (a removed user); how many went."""
        with self.tx(bump=True) as con:
            return con.execute("DELETE FROM conn_ids WHERE user_id=?", (user_id,)).rowcount

    def conn_suppress_add(self, cid: str, hash_: str) -> None:
        """Keep a forgotten item's `hash_` (of its upstream key) so a re-sync never restores it."""
        with self.tx(bump=True) as con:
            con.execute("INSERT OR IGNORE INTO conn_suppress VALUES (?, ?, ?)", (cid, hash_, now()))

    def conn_suppress_list(self, cid: str) -> set[str]:
        """The hashes of the items a connector must not bring back."""
        return {r["hash"] for r in self._all("SELECT hash FROM conn_suppress WHERE cid=?", cid)}


CONN_HOW = ("admin", "idp", "email")  # a mapping's source, strongest first


def _conn_row(row: dict | None) -> dict | None:
    return (
        None
        if row is None
        else {
            **row,
            "config": json.loads(row["config"]),
            "audience": json.loads(row["audience"]),
            "enabled": bool(row["enabled"]),
        }
    )


def _bump(con: sqlite3.Connection) -> None:
    con.execute(
        "INSERT INTO settings VALUES ('policy_gen', '1') ON CONFLICT(key) DO UPDATE "
        "SET value = CAST(value AS INTEGER) + 1"
    )
