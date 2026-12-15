"""The Zoom connector (R51 half A, plan 2.1): the AI Companion meeting summaries of one Zoom
account, read through a Server-to-Server OAuth app, mirrored for the meeting host only, failing
closed.

What it mirrors: one item per meeting summary, key and scope `sum:<meeting uuid>` (topic, start
time, overview, details and next steps, as text). Recordings, transcripts, chat, whiteboards, Zoom
Docs, webinars and phone are not mirrored (Y1): their files come through a redirect to a CDN host,
and `egress.fetch_raw` follows no redirect. The summaries of the last 365 days (`max_age_days` when
set) are listed; an older one leaves the mirror. `users` (optional, up to 500 Zoom user ids or
emails) limits the mirror to the meetings those users host.

Who may read a summary (the ACL): the meeting host, as `u:<Zoom user id>`, and only when the host is
in the account's `/users` listing with status `active`. A host that is missing, unknown, pending,
inactive or a Zoom Room grants nobody: the summary is stored and stays invisible. Nobody else is
ever a reader: the "share with participants" setting names no one through any API, share links and
passcodes are link-based, and account roles are not readable per item. No settings call is made,
because settings can only widen access. `public` is never set, so `*` is never written (T34, T35).

Credential: JSON `{"client_id", "client_secret"}` of the Server-to-Server app; `account_id` is in
the config. The token (one hour upstream) is kept in this process only, at most 50 minutes, and is
bought again once per turn after a refusal; a second refusal fails the run. Every call sets its
own `Authorization` (`auth=False`), so no header of the framework's is ever sent to `zoom.us`.
Granular scopes: `meeting:read:list_summaries:admin`, `meeting:read:summary:admin` and
`user:read:list_users:admin`. The exact name of the last one is to be checked in Zoom's scope page
before an admin sets the app up (plan 6, unclear).

Sync: the listing asks `meeting_summaries` in windows of at most 30 days with `next_page_token`
paging. It runs once per turn and serves the scopes pass, the ACL pass (the host id is in each
row; a row without one asks the summary itself) and the reconcile. Changes keep a cursor
`{"s": the newest summary_last_modified_time handed out, "i": the ids handed out at that exact
time}` and list again from 7 days before it (Zoom does not say which time `from` filters on), so
an edited summary is fetched again and two summaries edited in the same second are both seen.
There is no deletion feed: `reconcile_every_minutes` defaults to 60 (X6), and the scopes pass drops
a summary that is no longer listed.

Rate limits: a 429 with `Retry-After` (the daily cap) pauses until then; a 429 without it pauses 60
seconds (`conn_sync._until`). A meeting uuid that starts with `/` or holds `//` is encoded twice in
the path, as Zoom documents.

shortcut: the listing costs about 13 requests per turn for a year of summaries, and more for a busy
account (300 rows per page); a turn whose listing does not finish ends with the scopes still old,
and they hide at `stale_after_minutes`.
shortcut: two summaries edited in the same second as the cursor, 200 or more of them, may be shown
again; none is lost.

Zoom's docs read for this module (11 Dec 2026): developers.zoom.us/docs/internal-apps/s2s-oauth,
.../oauth-scopes-granular, /docs/api/rate-limits, /docs/api/meetings (meeting summaries).
Every upstream string is untrusted: the framework strips and caps it. Errors are reason words;
this module never logs and never formats a URL, a token or an answer into a message."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote, urlencode

from keepfold_business import conn
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient

HOSTS = ("zoom.us", "api.zoom.us")
API = "https://api.zoom.us/v2"
TOKEN_URL = "https://zoom.us/oauth/token"
TOKEN_LIFE = timedelta(minutes=50)  # Zoom's is an hour
TOKEN_MARGIN = timedelta(minutes=5)
PAGE = 300  # page_size: the largest Zoom takes
MAX_PAGES = 200  # a list longer than this many pages is an error, never a silent cut
WINDOW_DAYS = 30  # the widest `from`..`to` range one list call asks for
LOOKBACK_DAYS = 7  # changes list this far before the cursor
HORIZON_DAYS = 365
MAX_IDS = 200
MAX_LINES = 200  # detail sections and next steps kept per summary
SKIP_FETCH = frozenset({"too_large", "redirect"})  # `Transient` words that mean "not this item"

ACCOUNT_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
UUID_RE = re.compile(r"[A-Za-z0-9+/=_\-]{1,64}")
SCOPE_RE = re.compile(r"sum:([A-Za-z0-9+/=_\-]{1,64})")
EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}")

# (hash of the credential, account id) -> (token, valid until); memory only
_TOKENS: dict[tuple[bytes, str], tuple[str, datetime]] = {}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _now(http) -> datetime:
    """The job's clock when the connector runs under it (so a fake clock drives token expiry)."""
    run = getattr(http, "run", None)
    return run.clock() if run is not None and hasattr(run, "clock") else _utcnow()


# ---- config ------------------------------------------------------------------------------------

OWN = {"account_id", "users"}


def check(rest: dict) -> dict:
    """The kind's own keys: `account_id` (the Zoom account id, required) and `users` (optional: 1 to
    500 Zoom user ids or emails whose meetings are mirrored; the default is every host)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    acct = rest.get("account_id")
    if not isinstance(acct, str) or not ACCOUNT_RE.fullmatch(acct):
        raise ValueError("account_id must be the Zoom account id")
    out: dict = {"account_id": acct}
    if "users" in rest:
        users = rest["users"]
        if (
            not isinstance(users, list)
            or not 1 <= len(users) <= 500
            or not all(isinstance(u, str) and conn.EXT_RE.fullmatch(u) for u in users)
        ):
            raise ValueError("users is a list of 1 to 500 Zoom user ids or emails")
        out["users"] = sorted({u.lower() if "@" in u else u for u in users})
    return out


def make(cfg: dict) -> Zoom:
    return Zoom(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _obj(raw: bytes) -> dict:
    try:
        d = json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None
    if not isinstance(d, dict):
        raise SyncError("bad_answer")
    return d


def _str(v) -> str:
    return v if isinstance(v, str) else ""


def _stamp(s) -> str:
    """A fixed-width UTC stamp, so strings compare as times; "" for anything that is not one."""
    try:
        t = datetime.fromisoformat(s)
    except ValueError, TypeError:
        return ""
    return (
        (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )


def _uid(key) -> str | None:
    m = SCOPE_RE.fullmatch(key) if isinstance(key, str) else None
    return m[1] if m else None


def _enc(uuid: str) -> str:
    """A meeting uuid in a path: encoded twice when it starts with `/` or holds `//` (Zoom)."""
    once = quote(uuid, safe="")
    return quote(once, safe="") if uuid.startswith("/") or "//" in uuid else once


def _row(d) -> dict | None:
    """One list row as the fields this module uses, or None for a malformed one."""
    uuid = d.get("meeting_uuid") if isinstance(d, dict) else None
    if not (isinstance(uuid, str) and UUID_RE.fullmatch(uuid)):
        return None
    host = d.get("meeting_host_id")
    return {
        "uuid": uuid,
        "host": host if isinstance(host, str) and conn.EXT_RE.fullmatch(host) else "",
        "email": _str(d.get("meeting_host_email")).lower(),
        "stamp": _stamp(d.get("summary_last_modified_time")),
    }


def _cursor(raw) -> tuple[str, list[str]]:
    """`(newest stamp handed out, the uuids handed out at that stamp)`; anything odd restarts."""
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    s, ids = d.get("s"), d.get("i")
    if not (
        isinstance(s, str)
        and (s == "" or _stamp(s) == s)
        and isinstance(ids, list)
        and all(isinstance(i, str) and UUID_RE.fullmatch(i) for i in ids)
    ):
        return "", []
    return s, ids[-MAX_IDS:]


def _text(d: dict) -> tuple[str, str]:
    """`(title, body)` of a summary answer."""
    topic = _str(d.get("meeting_topic")).strip()
    lines = [f"Meeting: {topic}" if topic else "Meeting summary"]
    if start := _str(d.get("meeting_start_time")):
        lines.append(f"Started: {start}")
    if title := _str(d.get("summary_title")).strip():
        lines.append(title)
    if over := _str(d.get("summary_overview")).strip():
        lines += ["", "Overview", over]
    rows = d.get("summary_details")
    for r in (rows if isinstance(rows, list) else [])[:MAX_LINES]:
        if isinstance(r, dict) and (_str(r.get("label")) or _str(r.get("summary"))):
            lines += ["", _str(r.get("label")).strip(), _str(r.get("summary")).strip()]
    steps = [
        s.strip()
        for s in (d["next_steps"] if isinstance(d.get("next_steps"), list) else [])
        if isinstance(s, str) and s.strip()
    ][:MAX_LINES]
    if steps:
        lines += ["", "Next steps", *(f"- {s}" for s in steps)]
    return topic or "Meeting summary", "\n".join(lines)


# ---- the connector ---------------------------------------------------------------------------


class Zoom:
    kind = "zoom"

    def __init__(self, cfg: dict):
        self.cid, self.account = cfg["cid"], cfg["account_id"]
        self.users = frozenset(cfg.get("users", ()))  # empty: every host
        self.horizon = timedelta(days=cfg.get("max_age_days") or HORIZON_DAYS)
        self._basic, self._fp = "", b""
        self._renewed = False  # a refused token is bought again once per turn
        self._active_memo: dict[str, str] | None = None
        self._rows_memo: dict[date, dict[str, dict]] = {}

    def hosts(self) -> tuple[str, ...]:
        return HOSTS

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """Checks the credential for this turn (`bad_credential` at once, before any request) and
        returns no header: every call carries its own token."""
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
                and cid.isprintable()
                and sec.isprintable()
                and ":" not in cid
                and set(cred) <= {"client_id", "client_secret"}
            ):
                raise ValueError
        except ValueError, KeyError, TypeError:
            raise Denied("bad_credential") from None
        self._basic = base64.b64encode(f"{cid}:{sec}".encode("ascii")).decode("ascii")
        self._fp = hashlib.blake2b(secret, digest_size=16).digest()
        return {}

    def _token(self, http) -> str:
        key, now = (self._fp, self.account), _now(http)
        hit = _TOKENS.get(key)
        if hit and now < hit[1]:
            return hit[0]
        _TOKENS.pop(key, None)
        q = urlencode({"grant_type": "account_credentials", "account_id": self.account})
        _, _, raw = http(
            f"{TOKEN_URL}?{q}",
            method="POST",
            auth=False,
            body=b"",
            headers={"Authorization": "Basic " + self._basic},
        )
        d = _obj(raw)
        tok, life = d.get("access_token"), d.get("expires_in")
        if (
            not isinstance(tok, str)
            or not tok
            or not tok.isascii()
            or not tok.isprintable()
            or " " in tok
            or str(d.get("token_type", "")).lower() != "bearer"
            or not isinstance(life, int)
            or isinstance(life, bool)
            or life <= 0
        ):
            raise Denied("bad_token")
        _TOKENS[key] = (tok, now + min(TOKEN_LIFE, timedelta(seconds=life) - TOKEN_MARGIN))
        return tok

    # -- calls

    def _get(self, http, path: str, q: dict | None = None) -> bytes:
        url = f"{API}/{path}" + (f"?{urlencode(q)}" if q else "")
        while True:
            tok = self._token(http)
            try:
                return http(url, auth=False, headers={"Authorization": f"Bearer {tok}"})[2]
            except Denied:
                _TOKENS.pop((self._fp, self.account), None)
                if self._renewed:
                    raise
                self._renewed = True

    def _pages(self, http, path: str, q: dict, key: str) -> list[dict]:
        """Every row of a `next_page_token` list or the call raises: a part is never returned."""
        out: list[dict] = []
        token = ""
        for _ in range(MAX_PAGES):
            d = _obj(self._get(http, path, {**q, **({"next_page_token": token} if token else {})}))
            rows = d.get(key)
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise SyncError("bad_answer")
            out += rows
            token = d.get("next_page_token")
            if not token:
                return out
            if not isinstance(token, str):
                raise SyncError("bad_answer")
        raise SyncError("too_many_pages")

    def _active(self, http) -> dict[str, str]:
        """Zoom user id -> email for the account's active users; whole or the call raises."""
        if self._active_memo is None:
            got: dict[str, str] = {}
            for u in self._pages(http, "users", {"status": "active", "page_size": PAGE}, "users"):
                uid, mail = u.get("id"), _str(u.get("email")).lower()
                if (
                    u.get("status") == "active"
                    and isinstance(uid, str)
                    and conn.EXT_RE.fullmatch(uid)
                    and EMAIL_RE.fullmatch(mail)
                ):
                    got[uid] = mail
            self._active_memo = got
        return self._active_memo

    def _wanted(self, r: dict) -> bool:
        return not self.users or r["host"] in self.users or r["email"] in self.users

    def _rows(self, http, since: date) -> dict[str, dict]:
        """The summaries listed from `since` to today, by uuid (the newest edit of each), in
        windows of at most 30 days; or the call raises."""
        if since not in self._rows_memo:
            end, cur, rows = _now(http).date(), since, {}
            while cur <= end:
                stop = min(cur + timedelta(days=WINDOW_DAYS - 1), end)
                for d in self._pages(
                    http,
                    "meetings/meeting_summaries",
                    {"from": cur.isoformat(), "to": stop.isoformat(), "page_size": PAGE},
                    "summaries",
                ):
                    r = _row(d)
                    if (
                        r
                        and self._wanted(r)
                        and (r["uuid"] not in rows or r["stamp"] > rows[r["uuid"]]["stamp"])
                    ):
                        rows[r["uuid"]] = r
                cur = stop + timedelta(days=1)
            self._rows_memo[since] = rows
        return self._rows_memo[since]

    def _all(self, http) -> dict[str, dict]:
        return self._rows(http, (_now(http) - self.horizon).date())

    def _summary(self, http, uuid: str) -> dict | None:
        """The summary answer, or None when it is not JSON, too big or a redirect (skipped)."""
        try:
            raw = self._get(http, f"meetings/{_enc(uuid)}/meeting_summary")
        except Transient as e:
            if e.reason in SKIP_FETCH:
                return None
            raise
        try:
            d = json.loads(raw)
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    # -- scopes, keys, ACL

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"sum:{u}", False) for u in sorted(self._all(http))]

    def keys(self, http, scope: str) -> list[str]:
        uuid = _uid(scope)
        if uuid is None:
            raise NotFound
        return [scope] if uuid in self._all(http) else []

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        uuid = _uid(scope)
        if uuid is None:
            raise NotFound
        r = self._all(http).get(uuid)
        if r is None:
            raise NotFound
        host = r["host"]
        if not host:  # the list row had no host id: the summary itself says
            d = self._summary(http, uuid)
            h = d.get("meeting_host_id") if d else None
            host = h if isinstance(h, str) else ""
        readers = {conn.principal(self.cid, "u", host)} if host in self._active(http) else set()
        digest = hashlib.blake2b("\0".join(sorted(readers)).encode(), digest_size=16).hexdigest()
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        s, ids = _cursor(cursor)
        since = (_now(http) - self.horizon).date()
        if s:
            since = max(since, datetime.fromisoformat(s).date() - timedelta(days=LOOKBACK_DAYS))
        todo = sorted(
            (
                r
                for r in self._rows(http, since).values()
                if r["stamp"] > s or (r["stamp"] == s and r["uuid"] not in ids)
            ),
            key=lambda r: (r["stamp"], r["uuid"]),
        )
        page = todo[:limit]
        if page:
            last = page[-1]["stamp"]
            ids = [*(ids if last == s else []), *(r["uuid"] for r in page if r["stamp"] == last)][
                -MAX_IDS:
            ]
            s = last
        out = [
            conn.Change(f"sum:{r['uuid']}", f"sum:{r['uuid']}", updated=r["stamp"]) for r in page
        ]
        return out, json.dumps({"s": s, "i": ids}, separators=(",", ":")), len(todo) > len(page)

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        uuid = _uid(key)
        if uuid is None:
            return None
        d = self._summary(http, uuid)
        if d is None or _str(d.get("meeting_uuid")) not in ("", uuid):
            return None
        title, body = _text(d)
        return conn.ItemText(
            key,
            key,
            "summary",
            title,
            body,
            "",
            "",
            "external",
            _stamp(d.get("summary_last_modified_time")),
        )

    def identities(self, http) -> list[tuple[str, str, str]]:
        """D8: `(Zoom user id, "email", email)` for each active user. Zoom does not say an email is
        verified, so the kind registers with `email_verified=False` (L4, Y6). An email two users
        share maps to nobody."""
        active = self._active(http)
        count: dict[str, int] = {}
        for m in active.values():
            count[m] = count.get(m, 0) + 1
        return [(uid, "email", m) for uid, m in sorted(active.items()) if count[m] == 1]


conn.register("zoom", check, make, defaults={"reconcile_every_minutes": 60}, email_verified=False)
