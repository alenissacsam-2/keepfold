"""The Microsoft Teams connector (R49 C3): the channels of the teams an admin lists (or `all`),
read as an Entra app with a certificate through the Graph helper (`conn_graph.Graph`), mirrored
under Teams' own membership rules, failing closed (R47-R50 plan section 2.3).

What it mirrors: one item per thread (a root message plus its replies) of every standard, private
and shared channel. Chats (1:1 and group) are never requested (no `/chats` path exists in this
module). A system event, a deleted message and a channel type this module does not know are left
out. Scope = channel `chan:<team id>:<channel id>`; item key `thread:<team id>:<channel id>:<root
message id>`. Ids are the immutable Graph ids, never names.

Who may read a channel (the ACL), by `membershipType`:
- `standard`: `g:<team id>`. The team's members come through the X1 `members` hook from
  `GET /teams/{id}/members` (flat; one list per team that has a standard channel), never from
  `/groups/{id}/transitiveMembers`: the plan's Teams permissions (`TeamMember.Read.All`) do not
  include `GroupMember.Read.All`, so a group call would be refused;
- `private` and `shared`: each member of `GET /teams/{id}/channels/{id}/allMembers`, as
  `u:<oid>`.
A member counts only when the tenant's own directory snapshot (`Graph.directory`) lists the id as an
enabled Member. A guest, a cross-tenant user (not in the tenant's `/users`, or a `tenantId` that is
not ours), a disabled user, a row with the `guest` role and any member type other than an Entra
user grant nobody. A member list that cannot be read whole raises: the last good ACL stands until
`stale_after`. `public` is never set (narrower than Teams, never wider).

Sync: `changes` walks, per team, `GET /teams/{id}/channels/getAllMessages` with a
`lastModifiedDateTime` window (replies included; each change is the thread root), and, per shared
channel, `GET /teams/{id}/channels/{id}/messages?$expand=replies` (the plan does not trust shared
channels to be in `getAllMessages`; that list has no time filter, so it is read in full each sweep
and cut here). The first sweep reaches back `max_age_days` (default 90). The next window starts
2 minutes before the last one ended, so a message at the boundary is read twice, never missed. A
deleted root is a delete; a deleted reply re-renders its thread. Deleted messages are "not always
returned", so the kind defaults `reconcile_every_minutes` to 60 (X6): `keys` lists every live root
of a channel.

Permissions the app needs (read only): ChannelMessage.Read.All (a protected API: the tenant files
a request with Microsoft), ChannelMember.Read.All, TeamMember.Read.All, Channel.ReadBasic.All,
Team.ReadBasic.All, User.Read.All and Domain.Read.All. Identities: `Graph.identities` (enabled
Members with a verified-domain address). Every upstream string is untrusted; every refusal is a
reason word.

shortcut: a shared channel's whole message list is re-read each sweep; use `messages/delta` when a
tenant has big shared channels.
shortcut: `teams: all` lists `GET /teams` (documented for Team.ReadBasic.All, not yet run against a
live tenant) and stops at 200 teams; list the team ids for more."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import quote

from keepfold_business import conn, conn_graph
from keepfold_business.conn_graph import GUID_RE, Graph
from keepfold_business.conn_sync import NotFound, SyncError

PER = 50  # messages per page: the framework's page size
MAX_TEAMS = 200
OVERLAP = timedelta(minutes=2)
TYPES = ("standard", "private", "shared")
CHAN = r"19:[A-Za-z0-9_\-]{1,200}@thread\.[A-Za-z0-9]{1,12}"
CHAN_RE = re.compile(CHAN)
SCOPE_RE = re.compile(rf"chan:({GUID_RE.pattern}):({CHAN})")
KEY_RE = re.compile(rf"thread:({GUID_RE.pattern}):({CHAN}):(\d{{1,20}})")
ROOT_RE = re.compile(r"\d{1,20}")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
OWN = (conn_graph.KEYS - {"sharepoint_host"}) | {"teams"}
MAX_AGE_DEFAULT = 90


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- config --------------------------------------------------------------------------------------


def check(rest: dict) -> dict:
    """The helper's keys (tenant, client id, thumbprint, hosts) and `teams`: the string `all` or a
    list of 1 to 200 team ids (GUIDs)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_graph.check({k: v for k, v in rest.items() if k != "teams"})
    t = rest.get("teams")
    if t == "all":
        out["teams"] = "all"
    elif (
        isinstance(t, list)
        and 1 <= len(t) <= MAX_TEAMS
        and all(isinstance(x, str) and GUID_RE.fullmatch(x) for x in t)
    ):
        out["teams"] = sorted({x.lower() for x in t})
    else:
        raise ValueError(f"teams is all, or a list of 1 to {MAX_TEAMS} team ids")
    return out


def make(cfg: dict) -> Teams:
    return Teams(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _guid(v) -> str | None:
    return v.lower() if isinstance(v, str) and GUID_RE.fullmatch(v) else None


def _stamp(s) -> str:
    return s if isinstance(s, str) and TIME_RE.fullmatch(s) else ""


def _time(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(s)
    except ValueError, TypeError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _json(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None


def _digest(*parts) -> str:
    return hashlib.blake2b("\0".join(map(str, parts)).encode(), digest_size=16).hexdigest()


def thread_key(team: str, chan: str, root: str) -> str | None:
    k = f"thread:{team}:{chan}:{root}"
    return k if conn.KEY_RE.fullmatch(k) and KEY_RE.fullmatch(k) else None


def scope_of(team: str, chan: str) -> str:
    return f"chan:{team}:{chan}"


class _Text(HTMLParser):
    """Text of a message's HTML: tags, scripts and styles dropped; mentions keep their name."""

    def __init__(self):
        super().__init__()
        self.bits: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "li", "div", "h1", "h2", "h3", "tr", "blockquote"):
            self.bits.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.bits.append(data)


def _plain(body) -> str:
    """The text of a `chatMessage` body (`contentType` html or text). Cards and images are tags
    with no text, so they vanish."""
    if not isinstance(body, dict) or not isinstance(body.get("content"), str):
        return ""
    if body.get("contentType") != "html":
        return body["content"].strip()
    p = _Text()
    try:
        p.feed(body["content"])
        p.close()
    except Exception:  # noqa: BLE001  hostile markup: no text, never a crash
        return ""
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", "".join(p.bits))).strip()


def _live(m: dict) -> bool:
    """A real message: type `message`, not deleted."""
    return m.get("messageType") == "message" and not m.get("deletedDateTime")


def _cursor(raw) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    return {
        "p": d["p"] if isinstance(d.get("p"), int) and d["p"] >= 0 else 0,
        "s": {k: v for k, v in d["s"].items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(d.get("s"), dict)
        else {},
        "u": d["u"] if isinstance(d.get("u"), str) else "",
        "w": d["w"] if isinstance(d.get("w"), str) else "",
    }


def _dump(st: dict) -> str:
    return json.dumps(st, separators=(",", ":"), sort_keys=True)


# ---- the connector -------------------------------------------------------------------------------


class Teams:
    kind = "teams"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.g = Graph(cfg)
        self.teams = cfg["teams"]
        self.age = timedelta(days=cfg.get("max_age_days") or MAX_AGE_DEFAULT)
        self._lay: dict[tuple[str, str], str] | None = None  # (team, channel) -> membershipType

    def hosts(self) -> tuple[str, ...]:
        return self.g.hosts()

    def auth(self, secret: bytes, http) -> dict[str, str]:
        return self.g.auth(secret, http)

    def identities(self, http) -> list[tuple[str, str, str]]:
        return self.g.identities(http)

    # -- teams and channels

    def _pages(self, http, url: str, *, gone_ok: bool = False) -> list[dict]:
        """Every row of a list, or an error. A 404 that is not the first page of a list that may be
        gone, or any 404 of a list that may not, is `listing_lost`, never `not_found`: the framework
        would read `not_found` out of `acl` or `keys` as "the scope is gone" and delete its items,
        and these lists are only read for a channel the same turn's listing has just named."""
        try:
            return self.g.pages(http, url, gone_ok=gone_ok)
        except NotFound:
            raise SyncError("listing_lost") from None

    def _team_ids(self, http) -> list[str]:
        if self.teams != "all":
            return self.teams
        rows = self._pages(http, f"{self.g.base}/teams?$select=id&$top=100")
        ids = sorted({i for r in rows if (i := _guid(r.get("id")))})
        if len(ids) > MAX_TEAMS:
            raise SyncError("too_many_teams")  # a part is never mirrored: list the teams instead
        return ids

    def _layout(self, http) -> dict[tuple[str, str], str]:
        """Every mirrored channel of every team, once per turn, whole or an error. A team that is
        gone has none; a channel of a type or an id this module does not read is left out."""
        if self._lay is None:
            lay: dict[tuple[str, str], str] = {}
            for t in self._team_ids(http):
                rows = self._pages(
                    http,
                    f"{self.g.base}/teams/{t}/channels?$select=id,membershipType",
                    gone_ok=True,
                )
                for r in rows:
                    cid, kind = r.get("id"), r.get("membershipType")
                    if isinstance(cid, str) and CHAN_RE.fullmatch(cid) and kind in TYPES:
                        lay[t, cid] = kind
            self._lay = lay
        return self._lay

    def _channel(self, http, team: str, chan: str) -> str:
        kind = self._layout(http).get((team, chan))
        if kind is None:  # a channel that is not listed (deleted, or its team left) is gone
            raise NotFound
        return kind

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(scope_of(t, c), False) for t, c in sorted(self._layout(http))]

    # -- who may read

    def _readers_of(self, http, rows: list[dict]) -> set[str]:
        """The user ids of conversation members that count: Entra users of this tenant who are
        enabled Members in the directory snapshot, not guests."""
        snap, out = self.g.directory(http), set()
        for r in rows:
            oid, tid, roles = _guid(r.get("userId")), r.get("tenantId"), r.get("roles")
            if (
                oid is None
                or r.get("@odata.type", "#microsoft.graph.aadUserConversationMember")
                != "#microsoft.graph.aadUserConversationMember"
            ):
                continue
            if isinstance(roles, list) and "guest" in roles:
                continue
            if (
                isinstance(tid, str)
                and GUID_RE.fullmatch(self.g.tenant)
                and tid.lower() != self.g.tenant.lower()
            ):
                continue  # a member of another tenant (a shared channel's guest team)
            if (u := snap.users.get(oid)) and u.member and u.enabled:
                out.add(oid)
        return out

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        m = SCOPE_RE.fullmatch(scope) if isinstance(scope, str) else None
        if not m:
            raise NotFound
        team, chan = m[1], m[2]
        kind = self._channel(http, team, chan)
        if kind == "standard":
            readers = {conn.principal(self.cid, "g", team)}
        else:
            rows = self._pages(http, f"{self.g.base}/teams/{team}/channels/{chan}/allMembers")
            readers = {conn.principal(self.cid, "u", o) for o in self._readers_of(http, rows)}
        digest = _digest(kind, *sorted(readers))
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    def members(self, http) -> list[tuple[str, str]]:
        """X1: `(team id, user id)` for each team that has a standard channel (the only channels
        that name `g:<team id>`), from `GET /teams/{id}/members`; whole or raise."""
        out: set[tuple[str, str]] = set()
        for t in sorted({t for (t, _), k in self._layout(http).items() if k == "standard"}):
            rows = self._pages(http, f"{self.g.base}/teams/{t}/members?$top=999", gone_ok=True)
            out |= {(t, o) for o in self._readers_of(http, rows)}
        return sorted(out)

    # -- changes

    def _streams(self, http) -> list[tuple[str, str, str]]:
        """`(stream id, team, channel)`: one per team, one per shared channel; channel `""` for a
        team stream."""
        lay = self._layout(http)
        teams = sorted({t for t, _ in lay})
        return sorted(
            [(t, t, "") for t in teams]
            + [(f"{t}:{c}", t, c) for (t, c), k in lay.items() if k == "shared"]
        )

    def changes(self, http, cursor: str | None, limit: int):
        """One page of one stream per call. The cursor is JSON: `p` the stream now read, `s` per
        stream the time its last sweep reached back to, `u` the next link of the page in flight
        and `w` the upper bound of the sweep in flight. A stream that ends moves `p` on, so a small
        request budget cannot starve the streams at the end of the list."""
        st = _cursor(cursor)
        streams = self._streams(http)
        st["s"] = {k: v for k, v in st["s"].items() if k in {s[0] for s in streams}}
        if not streams:
            return [], _dump({**st, "p": 0, "u": "", "w": ""}), False
        pos = st["p"] if st["p"] < len(streams) else 0
        sid, team, chan = streams[pos]
        if st["u"] and _time(st["w"]) is None:
            st["u"] = ""  # a cursor that lost its sweep bound starts the stream over
        fresh = not st["u"]
        if fresh:
            now = _utcnow()
            since = _time(st["s"].get(sid)) or now - self.age
            st["w"] = _iso(now)
            st["u"] = self._first(team, chan, _iso(max(since, now - self.age)), st["w"])
        try:
            rows, nxt, _ = self.g.page(http, st["u"])
        except NotFound:  # an expired link starts this stream over once; a first page that
            st["u"] = st["w"] = ""  # answers 404 (a team that left) passes it, `s` kept, so a
            if not fresh:  # stream that keeps answering 404 cannot starve the ones after it
                return [], _dump(st), True
            pos += 1
            more = pos < len(streams)
            st["p"] = pos if more else 0
            return [], _dump(st), more
        got = self._rows(http, team, chan, rows, _time(st["s"].get(sid)) or _utcnow() - self.age)
        if nxt:
            st["u"] = nxt
        else:
            st["s"][sid] = _iso(_time(st["w"]) - OVERLAP)
            st["u"] = st["w"] = ""
            pos += 1
        more = pos < len(streams)
        st["p"] = pos if more else 0
        return got, _dump(st), more

    def _first(self, team: str, chan: str, since: str, until: str) -> str:
        if chan:
            return f"{self.g.base}/teams/{team}/channels/{chan}/messages?$top={PER}&$expand=replies"
        flt = quote(f"lastModifiedDateTime gt {since} and lastModifiedDateTime lt {until}")
        return f"{self.g.base}/teams/{team}/channels/getAllMessages?$filter={flt}&$top={PER}"

    def _rows(self, http, team: str, chan: str, rows: list[dict], since: datetime):
        """The changes of one page: one per thread root, a deletion winning over an update."""
        lay = self._layout(http)
        out: dict[str, conn.Change] = {}
        for m in rows:
            ident = m.get("channelIdentity") if isinstance(m.get("channelIdentity"), dict) else {}
            c = chan or ident.get("channelId")
            if (chan == "" and _guid(ident.get("teamId")) != team) or (team, c) not in lay:
                continue  # not a channel this connector mirrors (no ACL would cover it)
            if m.get("messageType") != "message":
                continue
            reply = m.get("replyToId")
            root = reply if isinstance(reply, str) else m.get("id")
            if (
                not isinstance(root, str)
                or not ROOT_RE.fullmatch(root)
                or (key := thread_key(team, c, root)) is None
            ):
                continue
            gone_root = reply is None and bool(m.get("deletedDateTime"))
            latest = _time(m.get("lastModifiedDateTime"))
            for r in m.get("replies") if isinstance(m.get("replies"), list) else []:
                t = _time(r.get("lastModifiedDateTime")) if isinstance(r, dict) else None
                latest = max(latest, t) if latest and t else latest or t
            if chan and not gone_root and (latest is None or latest < since):
                continue  # the channel list has no time filter: cut here
            if gone_root:
                out[key] = conn.Change(key, scope_of(team, c), deleted=True)
            elif not (key in out and out[key].deleted):
                out[key] = conn.Change(
                    key, scope_of(team, c), updated=_stamp(m.get("lastModifiedDateTime"))
                )
        return [out[k] for k in sorted(out)]

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        m = KEY_RE.fullmatch(key) if isinstance(key, str) else None
        if not m or (m[1], m[2]) not in self._layout(http):
            return None
        team, chan, root = m[1], m[2], m[3]
        base = f"{self.g.base}/teams/{team}/channels/{chan}/messages/{root}"
        msg = _json(self.g.get(http, base)[2])  # a 404 is the framework's "gone"
        if not isinstance(msg, dict) or not _live(msg) or msg.get("replyToId"):
            return None  # a deleted root, a system event or a reply is no item
        replies = [
            r for r in self._pages(http, f"{base}/replies?$top={PER}", gone_ok=True) if _live(r)
        ]
        replies.sort(key=lambda r: str(r.get("createdDateTime")))
        lines = []
        for x in (msg, *replies):
            if t := _plain(x.get("body")):
                lines.append(f"{w}: {t}" if (w := self._who(x)) else t)
        body = "\n".join(lines)
        subject = msg.get("subject") if isinstance(msg.get("subject"), str) else ""
        first = _plain(msg.get("body")).splitlines()
        title = (subject or (first[0] if first else "") or "(no text)")[:120]
        stamps = [s for x in [msg, *replies] if (s := _stamp(x.get("lastModifiedDateTime")))]
        return conn.ItemText(
            key,
            scope_of(team, chan),
            "thread",
            title,
            body,
            msg.get("webUrl"),
            self._who(msg),
            self._origin(http, msg),
            max(stamps, default=""),
        )

    @staticmethod
    def _who(msg: dict) -> str:
        f = msg.get("from") if isinstance(msg.get("from"), dict) else {}
        for k in ("user", "application"):
            w = f.get(k)
            if isinstance(w, dict) and isinstance(w.get("displayName"), str):
                return w["displayName"]
        return ""

    def _origin(self, http, msg: dict) -> str:
        """`member` only when the root's author is an enabled Member of the tenant; a guest, a bot
        or an unknown id is `external`."""
        f = msg.get("from") if isinstance(msg.get("from"), dict) else {}
        u = f.get("user") if isinstance(f.get("user"), dict) else {}
        d = self.g.directory(http).users.get(_guid(u.get("id")) or "")
        return "member" if d and d.member and d.enabled else "external"

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every live thread root of the channel read in the last `max_age_days`, or an error: a
        listing that does not finish deletes nothing. A root counts as recent when it or one of its
        replies was modified inside the window."""
        m = SCOPE_RE.fullmatch(scope) if isinstance(scope, str) else None
        if not m:
            raise NotFound
        team, chan = m[1], m[2]
        self._channel(http, team, chan)
        cutoff, out = _utcnow() - self.age, []
        rows = self._pages(
            http, f"{self.g.base}/teams/{team}/channels/{chan}/messages?$top={PER}&$expand=replies"
        )
        for r in rows:
            root = r.get("id")
            if (
                not isinstance(root, str)
                or not ROOT_RE.fullmatch(root)
                or r.get("replyToId")
                or not _live(r)
                or (key := thread_key(team, chan, root)) is None
            ):
                continue
            stamps = [
                _time(x.get("lastModifiedDateTime"))
                for x in [r, *(r.get("replies") or [])]
                if isinstance(x, dict)
            ]
            if any(t and t >= cutoff for t in stamps):
                out.append(key)
        return sorted(out)


conn.register(
    "teams", check, make, defaults={"reconcile_every_minutes": 60, "max_age_days": MAX_AGE_DEFAULT}
)
