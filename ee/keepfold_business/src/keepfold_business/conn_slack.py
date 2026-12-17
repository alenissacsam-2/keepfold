"""The Slack connector: the public and private channels of one workspace, read with a bot
token, mirrored so that only the members of a channel find its threads.

What it mirrors, per channel (scope `chan:<channel id>`): threads. An item is a root message with
all its replies (key `<channel id>:<root ts>`); a message without replies is its own item. Direct
messages and group direct messages (`im`, `mpim`) are never listed, asked for or stored, even when
the token could see them; only `public_channel` and `private_channel` are asked for, and each
returned channel is checked again. A channel the bot is not in, or that is archived, is not a scope.

Who may read a scope (the ACL): the members of the channel (`conversations.members`), as principals
`c:<cid>:u:<Slack user id>`. A public channel gets NO `*`: in Keepfold only its members read it,
which is narrower than in Slack (fail closed; the plan's rule that an unknown reader grants
nothing). A Slack user id with no Keepfold user mapped to it grants nobody: its principal is held
by no caller. A member list that cannot be read whole raises, so the scope keeps its last good ACL
until `stale_after` and then hides (never open).

Slack's limits, from the Web API docs (read 10 Dec 2026):
- `conversations.list`, `users.list`: Tier 2 (20+ a minute). `conversations.members`: Tier 4.
- `conversations.history` and `conversations.replies`, workspace's own INTERNAL app (and Marketplace
  apps and installs of unlisted apps from before 29 May 2025): Tier 3 (50+ a minute), up to 999
  objects a call. A commercially DISTRIBUTED app outside the Marketplace (created after 29 May 2025,
  or newly installed): Tier 1, ONE request a minute and at most 15 objects a call.
  https://docs.slack.dev/changelog/2025/05/29/rate-limit-changes-for-non-marketplace-apps
  https://docs.slack.dev/reference/methods/conversations.history
  https://docs.slack.dev/reference/methods/conversations.replies
The strict one is the default: `history_per_minute` (1 to 50, the Tier 3 floor) is how many
history calls AND how many replies calls this connector makes in any rolling minute, and `page_size`
(1 to 200, default 15) is the objects asked per call. An admin with an internal app raises both. A
call the window refuses raises `RateLimited` (the job ends its turn and keeps `sync:next_at`; no
sleep). A real 429 is the framework's: `Retry-After` sets `sync:next_at`.

Scopes the bot needs (read only): `channels:read`, `groups:read`, `channels:history`,
`groups:history`, and for identities `users:read` and `users:read.email`. Never `im:*`, `mpim:*` or
a write scope. The credential is the bot token (`xoxb-...`) in the credential store (`conn-<cid>`);
any other token kind is refused. Nothing is ever written upstream.

Changes: per channel, history newest first from the last sweep's start minus `thread_days` (default
1: a recent thread that gets a reply or an edit is read again soon; 0: only new roots; the first
sweep reads all, down to `max_age_days` when set). A thread whose root is older than that window is
refreshed by the reconcile instead: its listing (`keys`) sees each root's newest reply and edit, and
queues the threads that changed since the last listing for the next sweeps, which read them first.
That queue is in this process's memory: a restart loses what was queued but not yet read (the first
listing after it looks back one reconcile interval, so it may read a thread twice, never miss one).
A reply that is edited or deleted inside a thread shows at the thread's next refresh. Under 1 call
a minute a sweep of a busy workspace takes a long time: that is Slack's limit, not a fault. Work
that waits for the limit is kept in the cursor, or in this process's memory (a restart redoes it).
A thread whose replies call fails three turns in a row with an unknown or server error word is
skipped in that sweep (the counts are in memory), so it cannot stall its channel and those after
it; the next window or refresh tries it again. Auth words still stop the sweep.

Deletions: history by `oldest` cannot see a deleted message. The framework's reconcile (every
`reconcile_every_minutes`, default 24 h) calls `keys`, a full listing of a channel's thread roots
(a deleted root is gone from it; a root deleted with replies left is a tombstone and is left out),
and deletes the stored threads that are not listed. The listing resumes across turns in memory,
ends with a call for what was posted since it began (so a thread the changes pass stored meanwhile
is never dropped), and is returned whole or the call raises. Archive and leaving: a channel
missing from `conversations.list` is `gone`, and its items go at once.

Every upstream string is untrusted: the framework strips and caps it. This module never imports a
network library: `http` is the framework's, bound to `slack.com`. Slack answers most errors with
HTTP 200 and `ok: false`; a fixed table maps those to reason words, so no Slack text reaches an
error, a log or the audit chain."""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from keepfold_business import conn
from keepfold_business.conn_answer import digest_of, json_value, load_cursor
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, Stop, SyncError, http_now

log = logging.getLogger(__name__)

BASE = "https://slack.com/api"
HOST = "slack.com"
PER = 50  # changes per `changes` call: the framework's page size
MAX_PAGES = 200  # a list longer than this is an error, never a silent cut
MAX_THREAD_PAGES = 20
BODY_CAP = 256 * 1024  # characters of thread text read: the item store's own cap
MAX_KEYS = 200_000
MINUTE = timedelta(minutes=1)
SKEW = 300 * 10**6  # microseconds: Slack's clock and ours may differ
PAGE_TTL = timedelta(minutes=10)  # a fetched history page is reused for this long
KEEP_TTL = timedelta(minutes=30)  # an aborted thread, a listing or a fetched item is kept this long

WS_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
CHAN_RE = re.compile(r"[CG][A-Z0-9]{2,20}")
USER_RE = re.compile(r"[UW][A-Z0-9]{2,20}")
SCOPE_RE = re.compile(r"chan:([CG][A-Z0-9]{2,20})")
KEY_RE = re.compile(r"([CG][A-Z0-9]{2,20}):(\d{9,11}\.\d{6})")
TS_RE = re.compile(r"(\d{9,11})\.(\d{6})")
# a plain message and the kinds that carry a person's or an app's own text; everything else
# (joins, topic changes, tombstones ...) is not an item
SUBTYPES = {None, "bot_message", "file_share", "me_message"}

# Slack error words (HTTP 200, ok false) by what they mean to us; any other word is `upstream_error`
_GONE = {
    "channel_not_found",
    "not_in_channel",
    "is_archived",
    "thread_not_found",
    "message_not_found",
}
_AUTH = {"invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired"}
_DENIED = {"no_permission", "access_denied", "team_access_not_granted", "org_login_required"}
_BUSY = {"ratelimited", "rate_limited"}
_SERVER = {
    "internal_error",
    "fatal_error",
    "service_unavailable",
    "request_timeout",
    "fetch_members_failed",
}
PACED = ("conversations.history", "conversations.replies")

# all in memory only, keyed by connector id: a restart loses them and the work is redone
_CALLS: dict[tuple[str, str], deque] = {}  # (cid, method) -> the calls of the last minute
_PAGES: dict[tuple, tuple[datetime, list, str]] = {}  # a history page: (when, roots, next cursor)
_PART: dict[tuple, tuple[datetime, list, str]] = {}  # a thread cut by the limit: (when, msgs, cur)
_LIST: dict[tuple, dict] = {}  # an unfinished or just finished listing of a channel's roots
_ITEMS: dict[tuple, tuple[datetime, conn.ItemText]] = {}  # items fetched for an aborted pass
_SWEPT: dict[tuple, int] = {}  # (cid, chan) -> start of the channel's last finished sweep
_LISTED: dict[tuple, int] = {}  # (cid, chan) -> start of the channel's last whole listing
_REFRESH: dict[tuple, dict] = {}  # (cid, chan) -> root ts of old threads that changed (a set)
_FAILS: dict[tuple, int] = {}  # (cid, chan, ts) -> turns in a row its replies call failed softly
REFRESH_CAP = 2000  # threads queued per channel; the rest wait for a later listing
SOFT_FAILS = 3  # turns in a row a thread may fail with a soft word before a sweep skips it
SOFT = ("upstream_error", "server_error")  # the reason words of a refusal that is not about auth


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _now(http) -> datetime:
    """The job's clock when the connector runs under it (so a fake clock drives the pacing)."""
    return http_now(http, _utcnow)


def _untouched(root: dict, last_sweep: int, cut: int) -> bool:
    """Is this root, in the window, untouched since the last sweep (no reply or edit after `cut`)?
    `last_sweep` 0 means no sweep yet: every root counts."""
    return bool(last_sweep) and max(root["us"], root["latest"], root["edited"]) <= cut


def _micro(t: datetime) -> int:
    return int(t.timestamp() * 1_000_000)


def _us(s) -> int | None:
    m = TS_RE.fullmatch(s) if isinstance(s, str) else None
    return int(m[1]) * 1_000_000 + int(m[2]) if m else None


def _ts(us: int) -> str:
    return f"{us // 1_000_000}.{us % 1_000_000:06d}"


def _stamp(us: int) -> str:
    return datetime.fromtimestamp(us / 1_000_000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _keep(cache: dict, key, value, limit: int = 400) -> None:
    cache.pop(key, None)
    cache[key] = value
    while len(cache) > limit:
        cache.pop(next(iter(cache)))


# ---- config --------------------------------------------------------------------------------------

OWN = {"workspace", "history_per_minute", "page_size", "thread_days"}


def check(rest: dict) -> dict:
    """The kind's own keys. `workspace` is the subdomain of `<workspace>.slack.com`, for the links
    only (no request goes to it)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    ws = rest.get("workspace")
    if not isinstance(ws, str) or not WS_RE.fullmatch(ws):
        raise ValueError("workspace must be the Slack subdomain (acme for acme.slack.com)")
    return {
        "workspace": ws,
        "history_per_minute": conn._int(
            "history_per_minute", rest.get("history_per_minute", 1), 1, 50
        ),
        "page_size": conn._int("page_size", rest.get("page_size", 15), 1, 200),
        "thread_days": conn._int("thread_days", rest.get("thread_days", 1), 0, 30),
    }


def make(cfg: dict) -> Slack:
    """The connector for a checked config."""
    return Slack(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _next(d: dict) -> str:
    meta = d.get("response_metadata")
    c = meta.get("next_cursor") if isinstance(meta, dict) else None
    return c if isinstance(c, str) and 0 < len(c) <= 500 else ""


def _plain(m: dict) -> bool:
    """A message a person wrote in this workspace (an app or a webhook is not)."""
    return (
        isinstance(m.get("user"), str)
        and not m.get("bot_id")
        and m.get("subtype") in (None, "thread_broadcast", "file_share", "me_message")
    )


def _root(m) -> dict | None:
    """A thread root (or a lone message) reduced to what the mirror needs, else None: a reply
    (it belongs to its thread), a tombstone, a join or any other event."""
    if not isinstance(m, dict) or m.get("subtype") not in SUBTYPES:
        return None
    if (us := _us(m.get("ts"))) is None:
        return None
    if m.get("thread_ts") not in (None, m.get("ts")):
        return None
    n = m.get("reply_count")
    n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0
    ed = m.get("edited")
    return {
        "ts": m["ts"],
        "us": us,
        "n": n,
        "m": m,
        "latest": (_us(m.get("latest_reply")) or 0) if n else 0,
        "edited": (_us(ed.get("ts")) or 0) if isinstance(ed, dict) else 0,
    }


def _who(m: dict) -> str:
    u = m.get("user")
    return u if isinstance(u, str) and USER_RE.fullmatch(u) else "bot"


def _cursor_in(raw) -> dict:
    d = load_cursor(raw)
    cs = {}
    for k, v in d["c"].items() if isinstance(d.get("c"), dict) else ():
        if isinstance(k, str) and CHAN_RE.fullmatch(k) and isinstance(v, dict):
            cs[k] = {
                x: v[x] for x in ("d", "t", "f", "k", "x") if type(v.get(x)) is int and v[x] >= 0
            }
            if isinstance(v.get("h"), str) and len(v["h"]) <= 500:
                cs[k]["h"] = v["h"]
    return {"p": d["p"] if isinstance(d.get("p"), int) else 0, "c": cs}


# ---- the connector -------------------------------------------------------------------------


class Slack:
    """The Slack connector: one scope per channel the bot can see, one item per thread."""

    kind = "slack"

    def __init__(self, cfg: dict):
        self.cid, self.ws = cfg["cid"], cfg["workspace"]
        self.per_min = cfg.get("history_per_minute", 1)
        self.page = cfg.get("page_size", 15)
        self.window = cfg.get("thread_days", 1) * 86_400 * 1_000_000
        self.max_age = cfg.get("max_age_days")
        self.reconcile = (
            cfg.get("reconcile_every_minutes", conn.COMMON["reconcile_every_minutes"][0])
            * 60_000_000
        )
        self._chans: dict[str, dict] | None = None
        self._texts: dict[str, conn.ItemText] = {}  # items a changes page already carried
        self._used = 0  # upstream calls this connector made in this turn

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: the Slack API host."""
        return (HOST,)

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The bot token only: a user token would read as that person, so it is refused."""
        if not re.fullmatch(rb"xoxb-[A-Za-z0-9-]{8,250}", secret.strip()):
            raise Denied("bad_credential")
        return {"Authorization": "Bearer " + secret.strip().decode("ascii")}

    # -- one API call

    def _pace(self, http, method: str) -> None:
        """At most `history_per_minute` calls of a method in any rolling minute. A refusal ends the
        turn (RateLimited sets `sync:next_at`); it never sleeps."""
        now = _now(http)
        q = _CALLS.setdefault((self.cid, method), deque())
        while q and q[0] <= now - MINUTE:
            q.popleft()
        if len(q) >= self.per_min:
            raise RateLimited(q[0] + MINUTE)
        q.append(now)

    def _api(self, http, method: str, **params) -> dict:
        if method in PACED:
            self._pace(http, method)
        self._used += 1
        _, _, raw = http(f"{BASE}/{method}?{urlencode(params)}")
        d = json_value(raw)
        if not isinstance(d, dict):
            raise SyncError("bad_answer")
        if d.get("ok") is True:
            return d
        e = d.get("error")
        if e in _GONE:
            raise NotFound
        if e in _AUTH:
            raise Denied("bad_credential")
        if e == "missing_scope":
            raise Denied("missing_scope")
        if e in _DENIED:
            raise Denied("denied")
        if e in _BUSY:
            raise RateLimited(_now(http) + MINUTE)
        # Slack refused THIS request (HTTP 5xx is the framework's `Transient`: an outage). `Denied`
        # makes the ACL and reconcile passes fail this one channel and go on with the others,
        # where any other error would end the pass and starve the channels after it
        raise Denied("server_error" if e in _SERVER else "upstream_error")

    def _all(self, http, method: str, key: str, **params) -> list:
        """Every row of a cursor-paged list, or the call raises: a part is never returned."""
        out, cur = [], ""
        for _ in range(MAX_PAGES):
            d = self._api(http, method, limit=200, **params, **({"cursor": cur} if cur else {}))
            rows = d.get(key)
            if not isinstance(rows, list):
                raise SyncError("bad_answer")
            out += rows
            if not (cur := _next(d)):
                return out
        raise SyncError("too_many_pages")

    # -- the channels the bot is in

    def channels(self, http) -> dict[str, dict]:
        """Public and private channels the bot is a member of and that are not archived. A direct
        message or group direct message is skipped even if Slack sent it."""
        if self._chans is None:
            out = {}
            for c in self._all(
                http,
                "conversations.list",
                "channels",
                types="public_channel,private_channel",
                exclude_archived="true",
            ):
                if (
                    not isinstance(c, dict)
                    or not isinstance(c.get("id"), str)
                    or not CHAN_RE.fullmatch(c["id"])
                    or c.get("is_im")
                    or c.get("is_mpim")
                    or c.get("is_archived")
                    or c.get("is_member") is not True
                ):
                    continue
                out[c["id"]] = {
                    "name": conn.clean(c.get("name"), 80).strip(),
                    "shared": bool(
                        c.get("is_shared") or c.get("is_ext_shared") or c.get("is_org_shared")
                    ),
                }
            self._chans = out
        return self._chans

    def scopes(self, http) -> list[tuple[str, bool]]:
        """One scope per channel, never public."""
        return [(f"chan:{c}", False) for c in sorted(self.channels(http))]  # never public: no `*`

    def _chan(self, http, scope: str) -> str:
        m = SCOPE_RE.fullmatch(scope)
        if not m or m[1] not in self.channels(http):
            raise NotFound
        return m[1]

    # -- who may read

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The channel's members."""
        chan = self._chan(http, scope)
        ids = {
            u
            for u in self._all(http, "conversations.members", "members", channel=chan)
            if isinstance(u, str) and USER_RE.fullmatch(u)
        }  # a malformed id only narrows
        return conn.acl_unless_unchanged(
            scope, (conn.principal(self.cid, "u", u) for u in ids), etag, digest_of(*sorted(ids))
        )

    # -- history

    def _floor(self, http) -> int:
        return _micro(_now(http) - timedelta(days=self.max_age)) if self.max_age else 0

    def _history(self, http, chan: str, oldest: int, cursor: str) -> tuple[list[dict], str]:
        q = {"channel": chan, "limit": self.page}
        if oldest:
            q |= {"oldest": _ts(oldest), "inclusive": "true"}
        if cursor:
            q["cursor"] = cursor
        d = self._api(http, "conversations.history", **q)
        rows = d.get("messages")
        if not isinstance(rows, list):
            raise SyncError("bad_answer")
        return [r for m in rows if (r := _root(m))], _next(d)

    def _thread(self, http, chan: str, ts: str) -> list[dict]:
        """A thread's messages, root first. A pause by the limit keeps the part for the next
        turn."""
        key, now = (self.cid, chan, ts), _now(http)
        part = _PART.pop(key, None)
        msgs, cur = (part[1], part[2]) if part and now - part[0] < KEEP_TTL else ([], "")
        try:
            for _ in range(MAX_THREAD_PAGES):
                d = self._api(
                    http,
                    "conversations.replies",
                    channel=chan,
                    ts=ts,
                    limit=self.page,
                    **({"cursor": cur} if cur else {}),
                )
                rows = d.get("messages")
                if not isinstance(rows, list):
                    raise SyncError("bad_answer")
                seen = {m["ts"] for m in msgs}
                msgs = msgs + [m for m in rows if isinstance(m, dict) and m.get("ts") not in seen]
                cur = _next(d)
                if not cur or sum(len(str(m.get("text", ""))) for m in msgs) > BODY_CAP:
                    break
        except RateLimited, Stop:
            _keep(_PART, key, (now, msgs, cur), 100)
            raise
        return msgs

    def _fetch(self, http, chan: str, ts: str) -> list[dict] | None:
        """A thread, or None when it is to be skipped: its replies call failed with a soft word on
        the third turn in a row (it would stall the sweep for ever). Any other error raises."""
        key = (self.cid, chan, ts)
        try:
            msgs = self._thread(http, chan, ts)
        except Denied as e:
            if e.reason not in SOFT:
                raise
            n = _FAILS.get(key, 0) + 1
            if n < SOFT_FAILS:
                _keep(_FAILS, key, n)
                raise
            _FAILS.pop(key, None)
            log.warning("slack thread skipped after %d failures: %s", n, e.reason)
            return None
        _FAILS.pop(key, None)
        return msgs

    def _item(self, chan: str, msgs: list[dict]) -> conn.ItemText | None:
        """The thread as one item, or None when its root is not an item (a tombstone)."""
        root = _root(msgs[0]) if msgs else None
        if root is None:
            return None
        info = (self._chans or {}).get(chan, {})
        first = str(root["m"].get("text") or "").strip().splitlines()
        title = f"#{info.get('name') or chan}: {(first[0] if first else '(no text)')[:100]}"
        body = "\n".join(f"{_who(m)}: {m.get('text') or ''}" for m in msgs)
        newest = max(
            [
                root["us"],
                root["latest"],
                root["edited"],
                *(u for m in msgs if (u := _us(m.get("ts")))),
            ]
        )
        origin = "member" if not info.get("shared") and all(_plain(m) for m in msgs) else "external"
        link = f"https://{self.ws}.slack.com/archives/{chan}/p{root['ts'].replace('.', '')}"
        return conn.ItemText(
            f"{chan}:{root['ts']}",
            f"chan:{chan}",
            "thread" if len(msgs) > 1 else "message",
            title,
            body,
            link,
            _who(root["m"]),
            origin,
            _stamp(newest),
        )

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One page of work per call, one channel at a time in id order. The cursor is JSON: the
        position in this round and, per channel, `d` (the start of its last whole sweep), and while
        a sweep runs `t` (its start), `f` (its oldest time), `h` (the history cursor of the page in
        hand) and `k` (the roots of that page already handled). A call the limit refuses returns
        what it has, or raises when it has nothing."""
        if limit < 2:  # a page needs its history call and at least one replies call
            raise Stop("budget")
        self._texts.clear()
        st = _cursor_in(cursor)
        self._used = 0
        chans = sorted(self.channels(http))
        if not chans:
            return [], None, False
        pos = st["p"] if 0 <= st["p"] < len(chans) else 0
        chan = chans[pos]
        out, done = self._sweep(http, chan, st["c"].setdefault(chan, {}), limit)
        pos += done
        st["p"] = pos if pos < len(chans) else 0
        st["c"] = {c: v for c, v in st["c"].items() if c in chans}
        return out, json.dumps(st, separators=(",", ":"), sort_keys=True), pos < len(chans)

    def _page(self, http, chan: str, cs: dict) -> tuple[list[dict], str]:
        key, now = (self.cid, chan, cs["h"], cs["f"]), _now(http)
        hit = _PAGES.get(key)
        if hit and now - hit[0] < PAGE_TTL:
            return hit[1], hit[2]
        roots, nxt = self._history(http, chan, cs["f"], cs["h"])
        _keep(_PAGES, key, (now, roots, nxt), 64)
        return roots, nxt

    def _drain(self, http, chan: str, limit: int, out: list) -> bool:
        """Read the old threads the reconcile queued, before the sweep, within the same budget and
        pacing. True when some are left (the call is full or the limit paused it)."""
        q = _REFRESH.get((self.cid, chan))
        while q:
            if len(out) >= PER:
                return True
            ts = next(iter(q))
            try:
                if self._used >= limit - 1:
                    raise Stop("budget")
                msgs = self._fetch(http, chan, ts)
            except NotFound:  # deleted since: nothing to mirror
                msgs = None
            except RateLimited, Stop:
                if not out:
                    raise
                return True
            del q[ts]
            if msgs and (it := self._item(chan, msgs)) is not None:
                self._texts[it.key] = it
                out.append(conn.Change(it.key, it.scope, updated=it.updated))
        return False

    def _sweep(self, http, chan: str, cs: dict, limit: int):
        """(changes, whether this channel's sweep is whole). The queued old threads come first, then
        roots in page order; the cursor moves only past what was handled, so a pause loses
        nothing."""
        out: list[conn.Change] = []
        left = self._drain(http, chan, limit, out)
        if out:
            cs["x"] = cs.get("x", 0) + 1  # the cursor moves with every queued thread read
        if left:
            return out, False
        d = cs.get("d", 0)
        if "t" not in cs:  # a new sweep: roots newer than the last one's start, minus the window
            t = _micro(_now(http))
            cs.update(t=t, f=max((d - self.window) if d else 0, self._floor(http)), h="", k=0)
        try:
            roots, nxt = self._page(http, chan, cs)
        except NotFound:  # the bot left or the channel was archived since the listing
            cs.clear()
            return out, True
        except RateLimited, Stop:
            if out:
                return out, False
            raise
        cs["k"] = self._read_roots(http, chan, roots, cs, d=d, limit=limit, out=out)
        if cs["k"] < len(roots):
            return out, False
        return out, self._end_page(chan, cs, nxt)

    def _read_roots(
        self, http, chan: str, roots: list[dict], cs: dict, *, d: int, limit: int, out: list
    ) -> int:
        """Read the page's roots from the saved position, adding their changes to `out`, until the
        page is done, `PER` changes are out, or a pause. Returns the position reached."""
        k0 = i = cs["k"]
        cut = d - SKEW
        try:
            while i < len(roots) and len(out) < PER:
                r = roots[i]
                if _untouched(r, d, cut):
                    i += 1  # in the window but not touched since the last sweep
                    continue
                if self._used >= limit - 1:
                    raise Stop("budget")
                msgs = self._root_messages(http, chan, r)
                i += 1
                if (ch := self._root_change(chan, msgs)) is not None:
                    out.append(ch)
        except NotFound:  # the thread went between the page and now: nothing to mirror
            i += 1
        except RateLimited, Stop:
            if not out and i == k0:
                raise
        return i

    def _root_messages(self, http, chan: str, r: dict) -> list:
        """A thread's messages: fetched when it has replies, else just its root."""
        return self._fetch(http, chan, r["ts"]) if r["n"] else [r["m"]]

    def _root_change(self, chan: str, msgs: list) -> conn.Change | None:
        """The change for one thread's messages (kept for `text`), or None when it is not one."""
        if msgs and (it := self._item(chan, msgs)) is not None:
            self._texts[it.key] = it
            return conn.Change(it.key, it.scope, updated=it.updated)
        return None

    def _end_page(self, chan: str, cs: dict, nxt: str | None) -> bool:
        """A page's roots are all handled: go on to the next page, or end the sweep (True)."""
        _PAGES.pop((self.cid, chan, cs["h"], cs["f"]), None)
        if nxt:
            cs["h"], cs["k"] = nxt, 0
            return False
        t = cs["t"]
        cs.clear()
        cs["d"] = t
        _keep(_SWEPT, (self.cid, chan), t)
        return True

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        """The thread's text, or None when it is gone or not in a mirrored channel."""
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        if not m or m[1] not in self.channels(http):
            return None
        hit, now = _ITEMS.get((self.cid, key)), _now(http)
        if hit and now - hit[0] < KEEP_TTL:
            return hit[1]
        it = self._item(m[1], self._thread(http, m[1], m[2]))  # NotFound: gone upstream
        if it is not None and it.key == key:
            _keep(_ITEMS, (self.cid, key), (now, it))  # a pass that aborts later need not refetch
            return it
        return None

    # -- the reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every thread root of the channel, or the call raises. The listing is kept in memory
        across turns while the limit slows it, ends with a call for what was posted since it began,
        and a finished one is topped up the same way when asked again within 30 minutes (so the
        threads the changes pass stored since are in it)."""
        chan = self._chan(http, scope)
        key, now = (self.cid, chan), _now(http)
        part = self._listing_part(key, now)
        _keep(_LIST, key, part, 50)
        floor = self._floor(http)
        try:
            while part["ph"] < 2:
                self._list_step(http, chan, key, part, now=now, floor=floor)
        except RateLimited, Stop:
            raise
        except Exception:
            _LIST.pop(key, None)
            raise
        return sorted(part["keys"])

    def _listing_part(self, key: tuple, now: datetime) -> dict:
        """The listing state to go on with: the kept one, or a new one (also when the kept one is
        old); a finished one is set up for one more top-up."""
        part = _LIST.get(key)
        if part is None or now - part["at"] >= KEEP_TTL:
            # `ref`: what changed after it was not seen by an earlier listing; `bound`: a root older
            # than it is outside the window of the next sweep (a restart knows neither, so it
            # looks back one reconcile interval and takes now as the sweep start)
            ref = (_LISTED.get(key) or _micro(now) - self.reconcile) - SKEW
            part = {
                "keys": set(),
                "ph": 0,
                "h": "",
                "t": 0,
                "s": 0,
                "at": now,
                "ref": ref,
                "bound": (_SWEPT.get(key) or _micro(now)) - self.window,
            }
        elif part["ph"] == 2:  # finished before: one more top-up, from the last phase's start
            part |= {"ph": 1, "h": ""}
        return part

    def _list_step(
        self, http, chan: str, key: tuple, part: dict, *, now: datetime, floor: int
    ) -> None:
        """Read one history page of the listing and move its state on."""
        if not part["h"]:
            part["s"] = _micro(now)  # this phase's start: a top-up reaches back to it
        oldest = floor if part["ph"] == 0 else max(part["t"] - SKEW, floor)
        roots, nxt = self._history(http, chan, oldest, part["h"])
        part["keys"].update(f"{chan}:{r['ts']}" for r in roots)
        if part["ph"] == 0:
            self._queue(chan, roots, part)
        if len(part["keys"]) > MAX_KEYS:
            raise SyncError("truncated")
        part["h"], part["at"] = nxt, now
        if not nxt:
            if part["ph"] == 0:
                _keep(_LISTED, key, part["s"])
            part["ph"], part["t"] = part["ph"] + 1, part["s"]

    def _queue(self, chan: str, roots: list[dict], part: dict) -> None:
        """Old roots (outside the next sweep's window) with a reply or an edit newer than the last
        listing: the sweeps will never reach them, so the next ones read them first."""
        if len(_REFRESH) > 400:  # bounded like the other caches
            _REFRESH.pop(next(iter(_REFRESH)))
        q = _REFRESH.setdefault((self.cid, chan), {})
        for r in roots:
            if (
                r["us"] < part["bound"]
                and max(r["latest"], r["edited"]) > part["ref"]
                and len(q) < REFRESH_CAP
            ):
                q[r["ts"]] = None
        if not q:
            _REFRESH.pop((self.cid, chan), None)

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        """`(Slack user id, "email", address)` for each active person whose address Slack says is
        confirmed. A source Slack refuses to this bot (no `users:read.email`) grants less."""
        try:
            users = self._all(http, "users.list", "members")
        except Denied, NotFound:
            return []
        out = []
        for u in users:
            if not isinstance(u, dict):
                continue
            prof = u.get("profile")
            mail = prof.get("email") if isinstance(prof, dict) else None
            if (
                isinstance(u.get("id"), str)
                and USER_RE.fullmatch(u["id"])
                and isinstance(mail, str)
                and "@" in mail
                and not u.get("deleted")
                and not u.get("is_bot")
                and not u.get("is_app_user")
                and u.get("is_email_confirmed") is True
            ):
                out.append((u["id"], "email", mail))
        return out


conn.register("slack", check, make)
