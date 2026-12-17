"""Connector sync and scheduler: the one writer of every connector store.

One server job, `conn.sync`, ticks every 30 s and visits each enabled connector with a 20 s budget,
so a slow one never starves the rest. A connector's turn runs the passes that are due:

- members (X1, a kind with a `members` hook; each ACL pass, before it): the flat group closure,
  written whole or not at all. A failed call keeps the old closure; one no successful call has
  confirmed for `stale_after` is emptied (`members:verified_at`), so every group grant hides;
- ACL (default every 10 min): list every scope (a complete listing or an error: scopes that are
  missing go, and their items with them), then re-verify each scope whose `verified_at` is older
  than the interval, oldest first. An ACL is replaced whole or not at all;
- changes (every 5 min): pages of upstream changes, each page's items and the cursor that covers
  them in one transaction; deletions delete at once;
- identities (every 60 min): the idp and email sources, through `conn_ids.apply_identities`;
- reconcile (every 24 h per scope): list every key of the scope, then in ONE transaction delete the
  stored items that are no longer listed. A listing that does not finish deletes nothing.

Time is state, never a sleep. A rate-limit answer sets `sync:next_at` for the whole connector (from
`retry-after` or the reset header); a 5xx, a timeout or any other error backs off 30 s times 2^n
with full jitter (at most 30 min). Both end the turn, are kept in the store's `cursors` table and
are checked against the injected clock, so a restart keeps them. At most `max_requests` requests
per turn (default 600) and 4 MB per answer: when a budget runs out the turn ends, the scopes age,
and the stale bound hides them. An error never touches a stored ACL (the last good one stands
until the bound), except a 404 or 410 on a scope, which deletes it.

A connector never sees a network library: `_Http` binds `egress.fetch_raw` to its hosts, its
credential (read from the credential store for this turn only) and the run budget, and turns every
status into a typed error. 404 and 410 raise `NotFound` (gone upstream), so a connector need not
remember to. A connector may define `auth(secret, http) -> {header: value}` (a token exchange);
without it the credential is sent as `Authorization: Bearer <secret>`. A kind may also define
`limited(status, body)` (X2: a rate limit said in a 200, 400 or 403 body), and a call may pass
`auth=False` (X3: no auth header, for a pre-authenticated URL that is itself a secret).

`connector.sync` audit records hold counts and one reason word, never a name, title or error text.
A run row with `finished` NULL (a crash) forces its pass to run again from the stored cursor."""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import islice

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from keepfold import credstore
from keepfold.vault import VaultError
from keepfold_business import audit, conn, conn_ids
from keepfold_business import egress as net
from keepfold_business.conn_store import REASON_RE, ConnStore, stamp
from keepfold_business.store import Store, db_path, reserved_space

log = logging.getLogger(__name__)

TICK = 30.0  # seconds between ticks of the job
TURN_SECONDS = 20.0  # wall time per connector per tick
PAGE = 50  # changes asked for per page
ANSWER_MAX = 4 * 1024 * 1024
BACKOFF_BASE, BACKOFF_CAP = 30, 30 * 60  # seconds
PAUSE_CAP = timedelta(hours=1)  # a longer pause from the upstream is cut: it never freezes a sync
PAUSE_DEFAULT = timedelta(seconds=60)
HEAL = 200  # items a reconcile fetches that the store lacks, per scope
LIMITED_BYTES = 4096  # what a kind's `limited` hook may read of an answer
MEMBERS_MAX = 500_000  # (group, user) pairs `members` may return; more fails, never truncates
MAX_FAIL_WORDS = 8  # failed-scope reason words one audit record names; the rest: fail_other
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# connector id -> (its updated_at, earliest time anything is due): idle ticks open no store
_WAKE: dict[tuple[str, str], tuple[str, datetime]] = {}


# ---- errors: a reason word each, never text ------------------------------------------------------


class SyncError(Exception):
    """A failed sync step. `reason` is one clean word; no upstream text is ever kept."""

    def __init__(self, reason: str):
        self.reason = reason if REASON_RE.fullmatch(reason) else "error"
        super().__init__(self.reason)  # the exception's text is the clean word: no upstream text


class NotFound(SyncError):  # 404 or 410: gone upstream
    """Gone upstream (404 or 410)."""

    def __init__(self):
        super().__init__("not_found")


class Denied(SyncError):  # 401 or 403 that is not a rate limit: our credential, not the readers
    """Our credential was refused (401 or 403 that is not a rate limit)."""

    def __init__(self, reason: str = "denied"):
        super().__init__(reason)


class Transient(SyncError):  # 5xx, timeout, network, a refused host
    """A failure that may pass: a 5xx, a timeout, a network error or a refused host."""


class RateLimited(SyncError):
    """The upstream asked us to wait until `until`."""

    def __init__(self, until: datetime):
        super().__init__("rate_limited")
        self.until = until


class Stop(Exception):
    """The turn ends without an error: a budget ran out. Scopes age and hide themselves."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _word(e: BaseException) -> str:
    w = e.reason if isinstance(e, SyncError) else type(e).__name__.lower()
    return w if REASON_RE.fullmatch(w) else "error"


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- the Http a connector gets -------------------------------------------------------------------


class _Run:
    """One connector turn: its budgets, counters, and what the passes share."""

    def __init__(
        self, root, cid, st: ConnStore, s: conn.Settings, *, clock, mono, turn_s, suppressed
    ):
        self.root, self.cid, self.st, self.s, self.clock, self.mono = root, cid, st, s, clock, mono
        self.deadline = mono() + turn_s
        self.requests = 0
        self.suppressed = suppressed
        self.put: set[str] = set()  # keys this turn stored, for the end-of-turn forget check
        self.cutoff = (clock() - timedelta(days=s.max_age_days)) if s.max_age_days else None
        self.n = dict.fromkeys(
            (
                "added",
                "updated",
                "deleted",
                "scopes_new",
                "scopes_gone",
                "acls",
                "confirmed",
                "ids",
                "skipped",
            ),
            0,
        )
        self.failed: dict[str, int] = {}  # scopes that failed this turn, by reason word
        self.checked = False  # an ACL or reconcile pass ran: `failed` is this turn's whole answer
        self.team_domains: frozenset[str] = frozenset()  # L4, for a kind with email_verified False
        self.mapped: frozenset[str] = frozenset()  # Y2: upstream ids mapped to an active member
        self.http: _Http

    def check(self) -> None:
        if self.mono() >= self.deadline:
            raise Stop("deadline")

    def old(self, updated) -> bool:
        """Is this upstream time before the retention cutoff (`max_age_days`)?"""
        try:
            t = datetime.fromisoformat(updated.strip())
        except ValueError, AttributeError, TypeError:
            return False
        return bool(self.cutoff) and (t if t.tzinfo else t.replace(tzinfo=UTC)) < self.cutoff


class _Http:
    def __init__(self, run: _Run, hosts: tuple[str, ...], fetch, zero_egress: bool, private):
        self.run, self.hosts, self.fetch = run, hosts, fetch
        self.zero_egress, self.private = zero_egress, private
        self.auth: dict[str, str] = {}
        self.limited: Callable[[int, bytes], bool] | None = None  # the kind's X2 hook
        self.limit_until: datetime | None = None  # the upstream said "none left" on a good answer

    def __call__(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict | None = None,
        body: bytes | None = None,
        auth: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        """`auth=False` (X3) sends none of the kind's auth headers: for a pre-authenticated URL on
        another host. Such a URL is a bearer secret and is never logged, stored or put in an error
        (an `EgressError` is a reason word; nothing here formats `url`)."""
        run, now = self.run, self.run.clock()
        run.check()
        if self.limit_until and now < self.limit_until:
            raise RateLimited(self.limit_until)
        if run.requests >= run.s.max_requests:
            raise Stop("budget")
        run.requests += 1
        status, h, raw = self._fetch(url, method, headers, body, auth)
        self._raise_for_status(status, h, raw, now)
        return status, h, raw

    def _fetch(self, url: str, method: str, headers: dict | None, body: bytes | None, auth: bool):
        """The one egress call, bound to this connector's hosts, auth headers and answer cap."""
        try:
            return self.fetch(
                url,
                hosts=self.hosts,
                method=method,
                headers={**(headers or {}), **(self.auth if auth else {})},
                body=body,
                max_bytes=ANSWER_MAX,
                zero_egress=self.zero_egress,
                private=self.private,
            )
        except net.EgressError as e:
            raise Transient(str(e.args[0]).lower() if e.args else "network") from None

    def _raise_for_status(self, status: int, h: dict, raw: bytes, now: datetime) -> None:
        """Type every answer that is not a success: a limit, gone, refused, or an outage."""
        left = h.get("x-ratelimit-remaining")
        if (
            status == 429
            or (status == 403 and ("retry-after" in h or left == "0"))
            or self._limited(status, raw)
        ):  # X2: a limit said in the body
            raise RateLimited(self._until(h, now))
        if left == "0" and status < 300:  # a good answer, but the next one would be refused
            self.limit_until = self._until(h, now)
        if status in (404, 410):
            raise NotFound
        if status in (401, 403):
            raise Denied
        if status >= 500:
            raise Transient("server")
        if status != 304 and not 200 <= status < 300:
            raise Denied("rejected")

    def _limited(self, status: int, raw: bytes) -> bool:
        """The kind's `limited(status, body)` hook (X2) on a 200, 400 or 403: its first 4 KB, never
        logged. A hook that fails says "not limited": the answer is then typed as usual."""
        if self.limited is None or status not in (200, 400, 403):
            return False
        try:
            return self.limited(status, raw[:LIMITED_BYTES]) is True
        except Exception:  # noqa: BLE001  a hook bug must not turn a plain Denied into a crash
            return False

    @staticmethod
    def _until(h: dict, now: datetime) -> datetime:
        try:
            t = now + timedelta(seconds=int(h["retry-after"]))
        except KeyError, ValueError, OverflowError:
            try:
                t = datetime.fromtimestamp(int(h["x-ratelimit-reset"]), UTC)
            except KeyError, ValueError, OverflowError, OSError:
                t = now + PAUSE_DEFAULT
        return min(max(t, now + timedelta(seconds=1)), now + PAUSE_CAP)


def _auth(c, secret: bytes, http: _Http) -> dict[str, str]:
    if hook := getattr(c, "auth", None):
        return {str(k): str(v) for k, v in hook(secret, http).items()}
    try:
        return {"Authorization": "Bearer " + secret.decode("ascii")}
    except UnicodeDecodeError:
        raise Denied("bad_credential") from None


def http_now(http, fallback: Callable[[], datetime] = _utcnow) -> datetime:
    """The job's clock when a connector runs under it (so a fake clock drives its caches and
    windows), else `fallback()`."""
    return getattr(getattr(http, "run", None), "clock", fallback)()


def secret_digest(secret: bytes) -> bytes:
    """A short digest of a credential, so a token cache can tell a rotated secret from the old one
    without keeping the secret."""
    return hashlib.blake2b(secret, digest_size=16).digest()


def load_rsa_key(secret: bytes) -> rsa.RSAPrivateKey:
    """The RSA key (at least 2048 bits) from a PEM or DER credential. A reason word on any
    failure, never key text."""
    try:
        load = (
            serialization.load_pem_private_key
            if secret.lstrip().startswith(b"-----")
            else serialization.load_der_private_key
        )
        key = load(secret, password=None)
    except ValueError, TypeError, UnsupportedAlgorithm:
        raise Denied("bad_credential") from None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise Denied("bad_credential")
    return key


def credential_der(secret: bytes) -> bytes:
    """The key as PKCS#8 DER (about 1.2 KB), the form the credential store should keep: a PEM in
    base64 comes near the Windows Credential Manager limit."""
    return load_rsa_key(secret).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def bearer_token(secret: bytes, shape: re.Pattern[str]) -> str:
    """The credential as one bearer token: ASCII, trimmed, matching `shape`; else `bad_credential`
    (a reason word, never any of the secret)."""
    try:
        token = secret.decode("ascii").strip()
    except UnicodeDecodeError:
        raise Denied("bad_credential") from None
    if not shape.fullmatch(token):
        raise Denied("bad_credential")
    return token


def client_pair(secret: bytes, *, strict: bool = False) -> tuple[str, str]:
    """`(client id, client secret)` of an OAuth app's JSON credential: an object with exactly those
    two keys. `strict` also wants printable characters and no `:` in the id (it goes into a Basic
    header). Anything else is `bad_credential`, before any request."""
    try:
        cred = json.loads(secret)
        cid, sec = cred["client_id"], cred["client_secret"]
        if not (
            isinstance(cid, str)
            and isinstance(sec, str)
            and cid
            and sec
            and cid.isascii()
            and sec.isascii()
            and (not strict or (cid.isprintable() and sec.isprintable() and ":" not in cid))
            and set(cred) <= {"client_id", "client_secret"}
        ):
            raise ValueError
    except ValueError, KeyError, TypeError:
        raise Denied("bad_credential") from None
    return cid, sec


# ---- state kept in the store: pass times, the pause, the backoff ---------------------------------


def _at(st: ConnStore, key: str) -> datetime | None:
    try:
        return datetime.fromisoformat(st.get_cursor(key) or "")
    except ValueError:
        return None


def _expire(st: ConnStore, s: conn.Settings, now: datetime) -> datetime | None:
    """X1 fail-closed: a group closure no successful `members` call has confirmed for `stale_after`
    is emptied (every group grant hides; direct `u:` grants stay). Runs at the top of every turn,
    and again at its end, whatever else is due, paused or failing. Returns when the stamp next
    expires (a wake time), or None when there is no live stamp (no kind with `members` ever ran)."""
    t = _at(st, "members:verified_at")
    if t is None:
        return None
    if t + s.stale_after > now:
        return t + s.stale_after
    with st.batch():  # the empty closure and the cleared stamp land together
        st.set_members([])
        st.set_cursor("members:verified_at", "", 0)
    return None


def _sooner(t: datetime, other: datetime | None) -> datetime:
    return min(t, other) if other else t


def _plan(st: ConnStore, s: conn.Settings, now: datetime, forced: set[str]):
    """What is due now, and when the next thing is. A pass that crashed is forced due."""

    def when(key, every, kind):
        last = None if kind in forced else _at(st, key)
        return (last + every) if last else EPOCH

    live = [x for x in st.scopes() if x["state"] != "gone"]
    times = {
        "changes": when("pass:changes", s.changes_every, "changes"),
        "scopes": when("pass:scopes", s.acl_every, "acl"),
        "identities": when("pass:identities", s.identities_every, "identities"),
    }
    if st.get_cursor("members:on") == "1":  # a kind with a `members` hook: its retry is due too
        times["members"] = when("members:verified_at", s.acl_every, "members")
    acl = {
        x["ext"]: (
            datetime.fromisoformat(x["verified_at"]) + s.acl_every if x["verified_at"] else EPOCH
        )
        for x in live
    }
    rec = {x["ext"]: when(f"rec:{x['ext']}", s.reconcile_every, "") for x in live}
    every = [*times.values(), *acl.values(), *rec.values()]
    due = {
        "changes": times["changes"] <= now,
        "scopes": times["scopes"] <= now,
        "identities": times["identities"] <= now,
        "members": "members" in times and times["members"] <= now,
        "acl": sorted((e for e, t in acl.items() if t <= now), key=lambda e: (acl[e], e)),
        "reconcile": sorted((e for e, t in rec.items() if t <= now), key=lambda e: (rec[e], e)),
    }
    due["any"] = bool(
        due["changes"]
        or due["scopes"]
        or due["identities"]
        or due["acl"]
        or due["reconcile"]
        or due["members"]
    )
    return due, min((t for t in every if t > now), default=now + timedelta(minutes=5))


# ---- the passes ----------------------------------------------------------------------------------


def _pass(run: _Run, kind: str, fn: Callable[[int], None]) -> None:
    """One pass in one run row. An error ends the row as failed; a crash (not an Exception) leaves
    it open, which tells the next start to redo this pass from its cursor."""
    r = run.st.begin_run(kind)
    try:
        fn(r)
    except Exception:
        run.st.end_run(r, False, run.n)
        raise
    run.st.end_run(r, True, run.n)


def _gone(run: _Run, scope: str) -> None:
    run.n["deleted"] += run.st.gone_scope(scope)
    run.n["scopes_gone"] += 1


def _scope_failed(run: _Run, scope: str, e: BaseException) -> None:
    """One scope's pass failed (a refusal, an outage or a bug in the kind): that scope keeps its
    last good ACL until the stale bound, the others go on. Counted by reason word, never text."""
    w = _word(e)
    run.st.fail_scope(scope, w)
    run.failed[w] = run.failed.get(w, 0) + 1


def _scopes_pass(run: _Run, c, r: int) -> None:
    """A COMPLETE listing: the connector raises on any failure, so nothing is written for a part."""
    st = run.st
    names = [
        e for e, _public in c.scopes(run.http) if isinstance(e, str) and conn.KEY_RE.fullmatch(e)
    ]
    before = st.item_count()
    new, gone = st.reconcile_scopes(names)
    with st.batch():  # a new scope starts its 24 h reconcile clock now: its first sync was whole
        for e in names:
            if st.get_cursor(f"rec:{e}") is None:
                st.set_cursor(f"rec:{e}", stamp(run.clock()), r)
    run.n["scopes_new"] += new
    run.n["scopes_gone"] += gone
    run.n["deleted"] += max(before - st.item_count(), 0)
    st.set_cursor("pass:scopes", stamp(run.clock()), r)


def _members_pass(run: _Run, c, r: int) -> None:
    """X1: the kind's flat group closure, whole or not at all. Any failure (an error, a malformed
    or oversize answer, a budget stop) writes nothing and does not stamp, so the old closure stands
    until `stale_after` and `_expire` then empties it. A pair set is never trimmed to fit."""
    t0 = run.clock()  # the answer is at least this old: the stamp must not claim better
    try:
        got = list(islice(c.members(run.http), MEMBERS_MAX + 1))
        if not all(
            isinstance(p, (tuple, list)) and len(p) == 2 and all(isinstance(x, str) for x in p)
            for p in got
        ):
            raise TypeError  # exact pairs of strings: no `None` or `5` becoming an ext
        pairs = {(conn.principal(run.cid, "g", g), conn.principal(run.cid, "u", u)) for g, u in got}
    except ValueError, TypeError:  # not a pair of valid exts: the closure is unusable
        raise SyncError("bad_members") from None
    if len(got) > MEMBERS_MAX:
        raise SyncError("too_many_members")
    with run.st.batch():
        run.st.set_members(pairs)
        run.st.set_cursor("members:verified_at", stamp(t0), r)


def _mapped(tst: Store, cid: str) -> frozenset[str]:
    """Y2: the upstream ids this connector maps to an active Keepfold user. Never a pending `login:`
    row, and never a name: only ids the identity map already holds."""
    rows = [r for r in tst.conn_ids_list(cid=cid) if conn.EXT_RE.fullmatch(r["ext"])]
    active = {
        u
        for u in {r["user_id"] for r in rows}
        if (tst.users_get(u) or {}).get("status") == "active"
    }
    return frozenset(r["ext"] for r in rows if r["user_id"] in active)


def _acl_pass(run: _Run, c, r: int) -> None:
    st = run.st
    run.checked = True
    due = st.scopes_due(run.s.acl_every)
    # Y2: hints for a kind that reads them; a kind that cannot take them runs as before
    try:  # noqa: SIM105  # hot loop (runs once per record)
        c.due, c.mapped = tuple(due), run.mapped
    except AttributeError:
        pass
    for scope in due:
        run.check()
        _acl_scope(run, c, scope)


def _acl_scope(run: _Run, c, scope: str) -> None:
    """Re-verify one scope's ACL. Its failure is counted, never raised, so the other scopes run;
    only a budget stop or a rate limit ends the whole pass."""
    try:
        try:
            a = c.acl(run.http, scope, run.st.get_etag(scope))
        except conn.Unchanged:
            run.st.confirm(scope)
            run.n["confirmed"] += 1
            return
        _store_acl(run, scope, a)
    except NotFound:
        _gone(run, scope)
    except Stop, RateLimited:  # the turn ends; the resume cursor picks up next turn
        raise
    except Exception as e:  # a Denied, a Transient or a bug in this scope's
        _scope_failed(run, scope, e)  # acl(): its last good ACL stands, the others still run


def _store_acl(run: _Run, scope: str, a) -> None:
    """Replace a scope's ACL whole. A bad reader fails the scope and writes nothing."""
    try:
        if a.scope != scope:
            raise ValueError("scope")
        # a public scope is `*`: only the connector's own flag writes it
        run.st.set_acl(scope, {*a.readers, *(["*"] if a.public else [])}, a.public, a.etag)
    except ValueError, TypeError, AttributeError:  # a bad reader: nothing was written
        _scope_failed(run, scope, SyncError("bad_acl"))
        return
    run.n["acls"] += 1


def _op(run: _Run, c, ch):
    """One change as a store operation: ("put", item), ("del", key) or None (skipped)."""
    if not isinstance(ch, conn.Change) or not conn.KEY_RE.fullmatch(str(ch.key)):
        run.n["skipped"] += 1
        return None
    if ch.deleted or run.old(ch.updated):
        return ("del", ch.key)
    if audit.hid(run.root, run.cid, ch.key) in run.suppressed:  # forgotten: never comes back
        return None
    try:
        it = c.text(run.http, ch.key)
    except NotFound:
        it = None
    if it is not None and (not isinstance(it, conn.ItemText) or it.key != ch.key):
        run.n["skipped"] += 1
        return None
    if it is None or run.old(it.updated):
        return ("del", ch.key)
    return ("put", it)


def _apply(run: _Run, r: int, ops: list, cursor: str | None) -> None:
    """The page's items and the cursor that covers them: one transaction, whole or not at all."""
    st = run.st
    with st.batch():
        for kind, v in ops:
            if kind == "del":
                run.n["deleted"] += st.delete_item(v)
                continue
            try:
                _, how = st.put_item(v, r)
            except ValueError:  # a key, scope or kind that fails its pattern: never stored
                run.n["skipped"] += 1
                continue
            run.put.add(v.key)
            if how != "same":
                run.n["added" if how == "new" else "updated"] += 1
        if cursor is not None:
            st.set_cursor("changes", cursor, r)


def _changes_pass(run: _Run, c, r: int) -> None:
    st, s = run.st, run.s
    while True:
        run.check()
        if st.item_count() >= s.max_items:  # ingest stops; the reconcile pass may still delete
            raise Stop("capped")
        cur = st.get_cursor("changes")
        nxt, more = _changes_page(run, c, r, cur)
        if st.item_count() > s.max_items:  # shortcut: a page may overshoot the cap; nothing deleted
            raise Stop("capped")
        if not more:
            break
        if nxt is None or nxt == cur:
            raise SyncError("no_progress")
    if run.cutoff:
        run.n["deleted"] += st.delete_aged(run.cutoff)
    st.set_cursor("pass:changes", stamp(run.clock()), r)


def _changes_page(run: _Run, c, r: int, cur: str | None) -> tuple[str | None, bool]:
    """Fetch one page of changes and store it with its cursor. Returns the next cursor and whether
    the upstream has more."""
    limit = max(1, min(PAGE, run.s.max_requests - run.requests - 1))
    got, nxt, more = c.changes(run.http, cur, limit)
    got = list(got)
    if len(got) > max(limit, PAGE):  # a cursor past a cut page would lose the changes cut off
        raise SyncError("oversize_page")
    ops: list = []
    try:
        for ch in got:
            if op := _op(run, c, ch):
                ops.append(op)
    except Exception:  # keep what was fetched (progress under a small budget); no cursor
        _apply(run, r, ops, None)
        raise
    nxt = nxt if isinstance(nxt, str) else None
    _apply(run, r, ops, nxt)
    return nxt, more


def _reconcile_pass(run: _Run, c, r: int, scopes: list[str]) -> None:
    st = run.st
    run.checked = True
    live = {x["ext"] for x in st.scopes() if x["state"] != "gone"}
    for scope in (x for x in scopes if x in live):
        run.check()
        _reconcile_scope(run, c, r, scope)


def _reconcile_scope(run: _Run, c, r: int, scope: str) -> None:
    """List one scope's keys and delete the stored items that are no longer listed. A listing that
    does not finish deletes nothing and leaves no stamp, so the scope is retried."""
    st = run.st
    try:
        listed, stored, puts = _list_and_heal(run, c, scope)
    except NotFound:
        _gone(run, scope)
        return
    except Stop, RateLimited:
        raise
    except Exception as e:  # as in the ACL pass: this scope fails (no stamp, so it is retried),
        _scope_failed(run, scope, e)  # the others still reconcile
        return
    drop = stored - listed
    if run.suppressed:  # a forget that failed after its suppression landed: the copy goes now
        drop |= {k for k in stored if audit.hid(run.root, run.cid, k) in run.suppressed}
    with st.batch():  # the deletions and the stamp that says this listing was whole
        _apply(run, r, [("del", k) for k in sorted(drop)] + puts, None)
        st.set_cursor(f"rec:{scope}", stamp(run.clock()), r)


def _list_and_heal(run: _Run, c, scope: str) -> tuple[set[str], set[str], list]:
    """The scope's complete key listing (or it raised), the keys stored for it, and the "put"
    operations that fetch the items listed upstream but never stored (at most `HEAL`)."""
    listed = {
        k for k in c.keys(run.http, scope) if isinstance(k, str) and conn.KEY_RE.fullmatch(k)
    }  # complete, or it raised
    stored = run.st.keys_in(scope)
    puts = []
    for k in sorted(listed - stored)[:HEAL]:  # listed upstream, never stored: fetch them
        if audit.hid(run.root, run.cid, k) not in run.suppressed:
            op = _op(run, c, conn.Change(k, scope))
            if op and op[0] == "put":
                puts.append(op)
    return listed, stored, puts


def _identities_pass(run: _Run, c, tst: Store, r: int, verified: bool) -> None:
    # L4: a kind whose upstream does not vouch for emails maps them only for a team domain
    got = conn_ids.apply_identities(
        run.root,
        tst,
        run.cid,
        c.identities(run.http),
        email_domains=None if verified else run.team_domains,
    )
    run.n["ids"] += got["added"] + got["changed"]
    run.st.set_cursor("pass:identities", stamp(run.clock()), r)


# ---- one connector's turn ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Env:
    """What a turn takes from its caller: the clocks, the egress binding and the run limits."""

    zero_egress: bool
    clock: Callable[[], datetime]
    rng: Callable[[], float]
    mono: Callable[[], float]
    fetch: Callable | None
    private: Callable | None
    turn_seconds: float
    team_domains: frozenset[str]


@dataclass
class _Outcome:
    """How a turn's passes ended: a reason word, whether to back off, and a rate-limit pause."""

    word: str = ""
    failed: bool = False
    pause: datetime | None = None


def sync_connector(
    root,
    tst: Store,
    row: dict,
    *,
    zero_egress: bool = True,
    clock: Callable[[], datetime] = _utcnow,
    rng: Callable[[], float] = random.random,
    mono: Callable[[], float] = time.monotonic,
    fetch=None,
    private=None,
    turn_seconds: float = TURN_SECONDS,
    team_domains: frozenset[str] = frozenset(),
) -> dict | None:
    """Run the passes of one connector that are due. A summary dict (counts and one reason word),
    or None when nothing was due, the connector is paused or backing off, or it cannot run (an
    unknown kind, no credential): it then syncs nothing, so its scopes age and hide.
    `team_domains` (L4): the email domains of the team's identity providers; none given, a kind
    whose upstream does not vouch for an email (`email_verified=False`) maps no email."""
    cid, now = row["id"], clock()
    k = conn.find_kind(row["kind"])
    wake = _WAKE.get((str(root), cid))
    if k is None or (wake and wake[0] == row["updated_at"] and now < wake[1]):
        return None
    s = conn.settings(row["config"])
    st = ConnStore.writer(root, cid, row["kind"], clock)
    env = _Env(zero_egress, clock, rng, mono, fetch, private, turn_seconds, team_domains)
    try:
        return _turn(root, tst, row, st=st, kind=k, s=s, env=env)
    finally:
        st.close()


def _turn(root, tst: Store, row: dict, *, st: ConnStore, kind, s: conn.Settings, env: _Env):
    cid, now = row["id"], env.clock()
    wake_key = (str(root), cid)
    exp = _expire(st, s, now)  # first: a pause, backoff or missing credential never stretches it
    held = _at(st, "sync:next_at")
    if held and now < held:
        _WAKE[wake_key] = (row["updated_at"], _sooner(held, exp))
        return None
    crashed = st.unfinished_runs()  # a crash left these open: their passes are forced due
    due, wake = _plan(st, s, now, {k for _, k in crashed})
    if not due["any"]:
        _WAKE[wake_key] = (row["updated_at"], _sooner(wake, exp))
        return None
    secret = _credential(cid)
    if secret is None:  # no credential (or a store that will not answer): sync nothing
        _WAKE[wake_key] = (row["updated_at"], _sooner(now + timedelta(seconds=60), exp))
        return None
    for r, _ in crashed:
        st.end_run(r, False, {"crashed": 1})
    run = _Run(
        root,
        cid,
        st,
        s,
        clock=env.clock,
        mono=env.mono,
        turn_s=env.turn_seconds,
        suppressed=tst.conn_suppress_list(cid),
    )
    run.team_domains = env.team_domains
    try:
        outcome = _run_passes(run, row, kind, secret, due=due, tst=tst, env=env)
    finally:
        secret = None
    _drop_forgotten(run, tst)
    return _finish(root, row, run, outcome, env)


def _credential(cid: str) -> bytes | None:
    """This connector's credential from the credential store, or None when it has none or the
    store will not answer."""
    try:
        return credstore.get(conn.cred_name(cid))
    except VaultError:
        return None


def _run_passes(
    run: _Run, row: dict, kind, secret: bytes, *, due: dict, tst: Store, env: _Env
) -> _Outcome:
    """Bind the connector to its egress, run every due pass, and say how the turn ended. Nothing
    raised here stops the other connectors: a connector bug or hostile answer is one reason word."""
    member_err = None
    try:
        c = kind.make({**row["config"], "cid": run.cid})  # a kind names its principals by it
        hosts = tuple(conn.check_host(h) for h in c.hosts())
        run.http = _Http(run, hosts, env.fetch or net.fetch_raw, env.zero_egress, env.private)
        run.http.auth = _auth(c, secret, run.http)
        run.http.limited = getattr(c, "limited", None)
        member_err = _members_step(run, c, due)
        _data_passes(run, c, kind, due, tst)
        if member_err:  # after the other passes: it backs the connector off, it does not block them
            raise member_err
    except Stop as e:
        return _Outcome(e.reason, failed=member_err is not None)  # a failed members call backs off
    except RateLimited as e:
        return _Outcome(e.reason, pause=e.until)
    except Exception as e:
        return _Outcome(_word(e), failed=True)
    return _Outcome()


def _members_step(run: _Run, c, due: dict) -> Exception | None:
    """X1, before the ACL pass (it may use the budget): the members pass for a kind that has one.
    Returns its failure instead of raising it, so the other passes still run; a rate limit
    raises."""
    if not callable(getattr(c, "members", None)):
        return None
    st = run.st
    on = st.get_cursor("members:on") == "1"
    if not on:
        st.set_cursor("members:on", "1", 0)
    if on and not (due["members"] or due["scopes"]):
        return None
    try:
        _pass(run, "members", lambda r: _members_pass(run, c, r))
    except RateLimited:
        raise
    except Exception as e:  # incl. Stop: a closure too big for one turn must back off,
        return e  # not retry every tick; the old one stands, direct grants verify
    return None


def _data_passes(run: _Run, c, kind, due: dict, tst: Store) -> None:
    """The scope, ACL, change, identity and reconcile passes that are due, in that order."""
    if due["scopes"] or due["acl"]:
        run.mapped = _mapped(tst, run.cid)
        if due["scopes"]:
            _pass(run, "scopes", lambda r: _scopes_pass(run, c, r))
        _pass(run, "acl", lambda r: _acl_pass(run, c, r))
    if due["changes"]:
        _pass(run, "changes", lambda r: _changes_pass(run, c, r))
    if due["identities"]:
        _pass(run, "identities", lambda r: _identities_pass(run, c, tst, r, kind.email_verified))
    if due["reconcile"]:
        _pass(run, "reconcile", lambda r: _reconcile_pass(run, c, r, due["reconcile"]))


def _drop_forgotten(run: _Run, tst: Store) -> None:
    """An admin forget while this turn ran (its suppressions were read at the start): what the
    turn stored of that item goes now. A forget after this check deletes the stored copy itself."""
    if not run.put or (now := tst.conn_suppress_list(run.cid)) <= run.suppressed:
        return
    dropped = 0
    for k in sorted(run.put):
        if audit.hid(run.root, run.cid, k) in now:
            dropped += run.st.delete_item(k)
    if dropped:
        try:
            run.st.compact()  # as the forget itself does: no old page of it stays in the file
        except sqlite3.Error as e:
            log.warning("connector %s compact after a forget failed: %s", run.cid, type(e).__name__)


def _finish(root, row: dict, run: _Run, outcome: _Outcome, env: _Env) -> dict:
    """Record how the turn ended: the backoff or pause, the wake time, an audit line when
    something changed, and the summary the job returns."""
    st, s, cid, now = run.st, run.s, row["id"], env.clock()
    before_word = st.get_cursor("sync:err") or ""
    pause = outcome.pause
    fails = int(st.get_cursor("sync:fails") or 0)
    if outcome.failed:
        top = min(BACKOFF_CAP, BACKOFF_BASE * 2 ** min(fails, 20))
        pause = now + timedelta(seconds=env.rng() * top)  # full jitter
        fails += 1
    elif not outcome.word:
        fails = 0
    state = {
        "sync:fails": str(fails),
        "sync:next_at": stamp(pause) if pause else "",
        "sync:err": outcome.word,
    }
    fails_now = ",".join(f"{w}:{k}" for w, k in sorted(run.failed.items()))
    new_fails = run.checked and (st.get_cursor("scopes:failed") or "") != fails_now
    if new_fails:  # a changed picture of failing scopes is audited once, not on every tick
        state["scopes:failed"] = fails_now
    with st.batch():  # the backoff and its pause land together or not at all
        for name, v in state.items():
            if st.get_cursor(name) != v:
                st.set_cursor(name, v, 0)
        st.prune()  # the 30-day gone memory and old runs, so neither table only grows
    if pause:
        _WAKE[str(root), cid] = (row["updated_at"], _sooner(pause, _expire(st, s, env.clock())))
    else:
        _WAKE.pop((str(root), cid), None)
    counts = st.counts(s.stale_after)
    if _worth_auditing(run, outcome.word != before_word or new_fails):
        _audit_sync(root, run, counts, outcome.word)
    return _summary(run, counts, outcome.word)


def _summary(run: _Run, counts: dict, word: str) -> dict:
    """The dict a turn returns: the run's counters, the request count and the scope tallies."""
    return {
        **run.n,
        "scopes_failed": sum(run.failed.values()),
        "requests": run.requests,
        "error": word or "none",
        "scopes_ok": counts["ok"],
        "scopes_stale": counts["stale"],
        "scopes_unknown": counts["unknown"],
        "scopes_gone_now": counts["gone"],
        "items": counts["items"],
    }


def _worth_auditing(run: _Run, changed: bool) -> bool:
    """Audit a turn that changed something or whose error word or failing scopes changed."""
    n = run.n
    counted = ("added", "updated", "deleted", "scopes_new", "scopes_gone", "acls", "ids")
    return any(n[k] for k in counted) or changed


def _audit_sync(root, run: _Run, counts: dict, word: str) -> None:
    """One `connector.sync` audit record: counts and reason words only, never a name or text."""
    n = run.n
    meta = {
        "connector": run.cid,
        "added": n["added"],
        "updated": n["updated"],
        "deleted": n["deleted"],
        "acls": n["acls"],
        "ids": n["ids"],
        "scopes_ok": counts["ok"],
        "scopes_stale": counts["stale"],
        "scopes_gone": counts["gone"],
        "items": counts["items"],
        "requests": run.requests,
        "error": word or "none",
    }
    top = sorted(run.failed.items(), key=lambda x: (-x[1], x[0]))
    meta.update({f"fail_{w}": k for w, k in top[:MAX_FAIL_WORDS]})
    if len(top) > MAX_FAIL_WORDS:
        meta["fail_other"] = sum(k for _, k in top[MAX_FAIL_WORDS:])
    audit.record(root, "connector.sync", actor="system", via="job", meta=meta)


def egress_exceptions(cfg, rows: list[dict]) -> tuple[list[tuple[str, str]], list[str]]:
    """The connectors team.yaml lists as the zero-egress exception: `([(cid, host)], unknown
    cids)`. Meaningful only while zero egress is on. A kind that cannot say its host shows `?`."""
    by = {r["id"]: r for r in rows}
    out = []
    for cid in cfg.zero_egress_except_connectors:
        r, k = by.get(cid), conn.find_kind(by[cid]["kind"]) if cid in by else None
        if k is None:
            continue
        try:
            out.append((cid, ", ".join(k.make({**r["config"], "cid": cid}).hosts())))
        except Exception:  # noqa: BLE001  a bad config: the sync names it, not this label
            out.append((cid, "?"))
    return out, [c for c in cfg.zero_egress_except_connectors if c not in by]


def sync_all(
    root, *, zero_egress: bool = True, zero_egress_except: tuple[str, ...] = (), **kw
) -> dict[str, dict]:
    """One tick: every enabled connector once. One that fails never stops the next. A space with a
    reserved id (`conn`, `conn-…`, made before they were reserved) keeps them all off; doctor
    names it. A connector in `zero_egress_except` may reach its own public host under zero egress;
    every other one stays refused. A private host needs no listing."""
    tst = Store(root)
    if any(reserved_space(s["id"]) for s in tst.spaces_list()):
        log.error("connectors stay off: a space has a reserved id (see doctor)")
        return {}
    out = {}
    for row in tst.connectors_list():
        if not row["enabled"]:
            continue
        try:
            r = sync_connector(
                root,
                tst,
                row,
                zero_egress=zero_egress and row["id"] not in zero_egress_except,
                **kw,
            )
        except Exception as e:  # the type only: its text can quote an upstream answer
            log.error("connector %s sync failed: %s", row["id"], type(e).__name__)
            continue
        if r:
            out[row["id"]] = r
    return out


def job(root, cfg):
    """The server job that runs `sync_all` every tick; ConfigError for an unknown exception."""
    from keepfold_business.config import ConfigError
    from keepfold_business.server import Job

    if cfg.zero_egress_except_connectors and (db_path(root).is_file()):
        _, unknown = egress_exceptions(cfg, Store(root).connectors_list())
        if unknown:
            raise ConfigError(
                "team.yaml: zero_egress_except_connectors names no connector: " + ", ".join(unknown)
            )
    return Job(
        "conn.sync",
        lambda: sync_all(
            root,
            zero_egress=cfg.zero_egress,
            zero_egress_except=cfg.zero_egress_except_connectors,
            team_domains=conn_ids.team_domains(cfg),
        ),
        every=TICK,
        on_start=False,
    )
