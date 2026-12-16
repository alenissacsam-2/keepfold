"""The Linear connector (R50, plan 2.9): one workspace's issues, read through an OAuth app that acts
as itself (client credentials, `read` scope), mirrored under the teams' visibility.

Scope = a team, `team:<team id>`; item = an issue, `issue:<issue id>` (title, description and the
last 50 comments). Linear ids are UUIDs; a key or a principal never holds an identifier like ENG-12,
which changes when an issue moves. Documents, projects and per-issue sharing (`sharedAccess`, which
only widens) are not mirrored.

Who may read a scope (the ACL), computed here from visibility and membership, never from what an
answer happens to contain (T31: Linear's own filter failed once, in March 2026):
- a public team: the synthetic group `workspace` (every active, non-guest user) and the team's own
  group (so a guest who belongs to the team reads it);
- any other team (private, restricted, an unknown word, a missing field): the team's group only.
Both kinds of group come from `members` (X1): flat pairs, whole or raise. A person removed from a
team loses read at the next closure refresh; a closure that no pass confirmed for `stale_after` is
emptied by the framework. `public` is never set, so `*` is never used. A group is
`c:<cid>:g:<team id>` or `c:<cid>:g:workspace`; a UUID cannot equal `workspace`.

Identities: `(user id, "email", email)` for active, non-guest users. Linear does not say an email
is verified, so the kind registers with `email_verified=False` (L4): an email maps only when its
domain is a team domain.

Credential: JSON `{"client_id", "client_secret"}` of the OAuth app. A personal API key carries one
person's private-team access, so anything else is refused (`bad_credential`) before a request. The
app token (30 days upstream) is kept in this process only, at most 24 hours, and dropped at the
first refusal. The app actor sees every public team and must be added to private teams (T29: a
team it cannot see is simply not mirrored).

Linear has no deletion feed for hard deletes, so `reconcile_every_minutes` defaults to 60 (X6).
Rate limits (X2): `RATELIMITED` in an answer body, with HTTP 400, 403 or 200, pauses the turn.
A GraphQL answer with any `errors` raises a reason word, never the text, so no partial answer is
ever written.

Docs read 10 Dec 2026: https://linear.app/developers/oauth-2-0-authentication,
https://linear.app/developers/oauth-actor-authorization,
https://linear.app/developers/rate-limiting, https://linear.app/docs/teams (private teams),
https://linear.app/docs/members-roles (guests), https://linear.app/developers/graphql (paging).
Every upstream string is untrusted: the framework strips and caps it."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from keepfold_business import conn
from keepfold_business.conn_answer import digest_of, json_value, load_cursor
from keepfold_business.conn_sync import (
    Denied,
    NotFound,
    Stop,
    SyncError,
    http_now,
    secret_digest,
)

HOST = "api.linear.app"
API = f"https://{HOST}/graphql"
TOKEN_URL = f"https://{HOST}/oauth/token"
TOKEN_LIFE = timedelta(hours=24)  # Linear's is 30 days; the plan refetches after 24 h
TOKEN_MARGIN = timedelta(minutes=5)
PER = 50  # nodes per list page: low complexity
ISSUES_PER = 25  # issues per changes page: each carries up to 50 comments
COMMENTS = 50
MAX_PAGES = 200  # a list longer than 10 000 nodes is an error, never a silent cut
WORKSPACE = "workspace"  # the synthetic group; not a UUID, so no team or user id can equal it
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
KEY_RE = re.compile(r"issue:([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})")
SCOPE_RE = re.compile(r"team:([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z")
LIMITED_RE = re.compile(rb'"code"\s*:\s*"RATELIMITED"')

# the app token, in memory only: hash of the credential -> (token, valid until)
_TOKENS: dict[bytes, tuple[str, datetime]] = {}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _now(http) -> datetime:
    """The job's clock when the connector runs under it (so a fake clock drives token expiry)."""
    return http_now(http, _utcnow)


# ---- config --------------------------------------------------------------------------------------


def check(rest: dict) -> dict:
    """No own keys: one workspace per credential, one host."""
    if rest:
        raise ValueError("unknown setting")
    return {}


def make(cfg: dict) -> Linear:
    return Linear(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _str(v) -> str:
    return v if isinstance(v, str) else ""


def _id(v) -> str | None:
    return v.lower() if isinstance(v, str) and UUID_RE.fullmatch(v) else None


def _stamp(v) -> str:
    return v if isinstance(v, str) and TIME_RE.fullmatch(v) else ""


def limited(status: int, body: bytes) -> bool:
    """X2: Linear says `RATELIMITED` in the body, with a status the docs do not pin down."""
    return bool(LIMITED_RE.search(body))


def _missing(errors) -> bool:
    """Every error says the entity is not there (a deleted issue): the one error text we read."""
    return (
        isinstance(errors, list)
        and bool(errors)
        and all(
            isinstance(e, dict) and _str(e.get("message")).startswith("Entity not found")
            for e in errors
        )
    )


def _cursor(raw) -> dict:
    d = load_cursor(raw)
    return {
        k: _stamp(d.get(k))
        if k != "a"
        else (d["a"] if isinstance(d.get("a"), str) and len(d["a"]) <= 500 else "")
        for k in ("s", "a", "m")
    }


def _gq(text: str) -> str:
    """A query from a plain template: `PAGE` is the page-info fields, `PER` the page size."""
    return text.replace("PAGE", "pageInfo{hasNextPage endCursor}").replace("PER", str(PER))


_ISSUE = (
    "id title description url updatedAt archivedAt trashed team{id} "
    "creator{id name displayName guest} "
    "comments(last:" + str(COMMENTS) + "){nodes{body user{name displayName}}}"
)
_Q_TEAMS = _gq(
    "query Teams($after:String){teams(first:PER,after:$after){PAGE "
    "nodes{id visibility archivedAt}}}"
)
_Q_USERS = _gq(
    "query Users($after:String){users(first:PER,after:$after){PAGE nodes{id email active guest}}}"
)
_Q_MEMBERS = _gq(
    "query TeamMembers($id:String!,$after:String){team(id:$id){members(first:PER,"
    "after:$after){PAGE nodes{id active}}}}"
)
_Q_KEYS = _gq(
    "query Keys($id:ID!,$after:String){issues(first:PER,after:$after,"
    "filter:{team:{id:{eq:$id}}}){PAGE nodes{id}}}"
)
_Q_ISSUE = "query Issue($id:String!){issue(id:$id){" + _ISSUE + "}}"


def _q_issues(since: str) -> str:
    filt = ",filter:{updatedAt:{gte:$since}}" if since else ""
    head = "$since:DateTime," if since else ""
    return _gq(
        "query Issues(" + head + "$first:Int!,$after:String){issues(first:$first,"
        "after:$after,includeArchived:true,orderBy:updatedAt"
        + filt
        + "){PAGE nodes{"
        + _ISSUE
        + "}}}"
    )


# ---- the connector -------------------------------------------------------------------------------


class Linear:
    kind = "linear"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self._teams: dict[str, str] | None = None  # team id -> visibility, live teams only
        self._users: list[dict] | None = None
        self._texts: dict[str, conn.ItemText] = {}  # items a changes page already carried
        self._fp = b""  # the cached token this turn uses, dropped at a refusal

    limited = staticmethod(limited)  # the X2 hook, found by the framework with getattr

    def hosts(self) -> tuple[str, ...]:
        return (HOST,)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """An app token for this turn. The credential must be the OAuth app's JSON: a personal API
        key (or anything else) is refused before any request."""
        cid, sec = _read_credential(secret)
        fp, now = secret_digest(secret), _now(http)
        hit = _TOKENS.get(fp)
        if not (hit and now < hit[1]):
            _TOKENS.pop(fp, None)
            _TOKENS[fp] = hit = _buy_token(http, cid, sec, now)
        self._fp = fp
        return {"Authorization": "Bearer " + hit[0]}

    # -- one GraphQL call

    def _gql(self, http, query: str, variables: dict, *, tolerate_missing=False) -> dict | None:
        """`data` of an answer with no `errors`, or a reason word. `tolerate_missing`: an "Entity
        not found" answer gives None (the caller says the item is gone)."""
        try:
            _, _, raw = http(
                API,
                method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"query": query, "variables": variables}).encode(),
            )
        except Denied:
            _TOKENS.pop(self._fp, None)  # a refused token is bought again
            raise
        d = json_value(raw)
        if not isinstance(d, dict):
            raise SyncError("bad_answer")
        if d.get("errors"):
            if tolerate_missing and _missing(d["errors"]):
                return None
            raise SyncError("graphql_error")
        data = d.get("data")
        if not isinstance(data, dict):
            raise SyncError("bad_answer")
        return data

    def _pages(self, http, query: str, path: tuple, variables: dict | None = None) -> list[dict]:
        """Every node of a paged connection, or the call raises: a part is never returned."""
        out, after = [], None
        for _ in range(MAX_PAGES):
            node = self._gql(http, query, {**(variables or {}), "after": after})
            nodes, info = _connection(node, path)
            out += nodes
            if info.get("hasNextPage") is not True:
                return out
            after = info.get("endCursor")
            if not isinstance(after, str) or not after:
                raise SyncError("bad_answer")
        raise SyncError("too_many_pages")

    # -- teams, people

    def teams(self, http) -> dict[str, str]:
        """Live teams and their visibility word. An archived team is not listed: its scope goes."""
        if self._teams is None:
            out = {}
            for t in self._pages(http, _Q_TEAMS, ("teams",)):
                if (tid := _id(t.get("id"))) and not t.get("archivedAt"):
                    out[tid] = _str(t.get("visibility"))
            self._teams = out
        return self._teams

    def users(self, http) -> list[dict]:
        if self._users is None:
            self._users = self._pages(http, _Q_USERS, ("users",))
        return self._users

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"team:{t}", False) for t in sorted(self.teams(http))]

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        m = SCOPE_RE.fullmatch(scope)
        vis = self.teams(http).get(m[1].lower()) if m else None
        if vis is None:
            raise NotFound
        # only the word `public` opens a team to the workspace: anything else is private
        readers = {conn.principal(self.cid, "g", m[1].lower())}
        if vis == "public":
            readers.add(conn.principal(self.cid, "g", WORKSPACE))
        digest = digest_of("public" if vis == "public" else "private")
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    def members(self, http) -> list[tuple[str, str]]:
        """X1: `workspace` is every active, non-guest user; a team is its active members."""
        out = [
            (WORKSPACE, u)
            for x in self.users(http)
            if x.get("active") is True and x.get("guest") is False and (u := _id(x.get("id")))
        ]
        for tid in sorted(self.teams(http)):
            for x in self._members_of(http, tid):
                if x.get("active") is True and (u := _id(x.get("id"))):
                    out.append((tid, u))
        return out

    def _members_of(self, http, tid: str) -> list[dict]:
        out, after = [], None
        for _ in range(MAX_PAGES):
            data = self._gql(http, _Q_MEMBERS, {"id": tid, "after": after})
            team = data.get("team")
            mem = team.get("members") if isinstance(team, dict) else None
            nodes = mem.get("nodes") if isinstance(mem, dict) else None
            info = mem.get("pageInfo") if isinstance(mem, dict) else None
            if not isinstance(nodes, list) or not isinstance(info, dict):
                raise SyncError("bad_answer")
            out += [n for n in nodes if isinstance(n, dict)]
            if info.get("hasNextPage") is not True:
                return out
            after = info.get("endCursor")
            if not isinstance(after, str) or not after:
                raise SyncError("bad_answer")
        raise SyncError("too_many_pages")

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """Issues updated since the watermark, one page per call, newest first (Linear's order).
        The cursor `s` (watermark) moves only when a round ends, to the newest `updatedAt` seen, so
        a round cut short starts again from the same `s` and loses nothing. `gte`: an issue that
        shares the newest time with the last one is never missed; it costs one re-read a round."""
        if limit < 1:
            raise Stop("budget")
        st, teams = _cursor(cursor), self.teams(http)
        var: dict = {"first": min(limit, ISSUES_PER), "after": st["a"] or None}
        if st["s"]:
            var["since"] = st["s"]
        data = self._gql(http, _q_issues(st["s"]), var)
        conn_ = data.get("issues")
        nodes = conn_.get("nodes") if isinstance(conn_, dict) else None
        info = conn_.get("pageInfo") if isinstance(conn_, dict) else None
        if not isinstance(nodes, list) or not isinstance(info, dict):
            raise SyncError("bad_answer")
        out, newest = self._issue_changes(nodes, teams, st["m"])
        more, end = info.get("hasNextPage") is True, info.get("endCursor")
        if more and (not isinstance(end, str) or not end or len(end) > 500):
            raise SyncError("bad_answer")
        nxt = {"s": st["s"], "a": end, "m": newest} if more else {"s": newest or st["s"]}
        return out, json.dumps(nxt, separators=(",", ":"), sort_keys=True), more

    def _issue_changes(self, nodes: list, teams: dict, newest: str) -> tuple[list, str]:
        """The changes of a page of issues in mirrored teams, and the newest `updatedAt` seen."""
        out = []
        for it in nodes:
            if not isinstance(it, dict) or (iid := _id(it.get("id"))) is None:
                continue
            tid = _team_id(it)
            if tid not in teams:
                continue  # a team we do not mirror (archived, gone): no scope for the item
            key, upd = f"issue:{iid}", _stamp(it.get("updatedAt"))
            newest = max(newest, upd)
            if it.get("archivedAt") or it.get("trashed") is True:
                out.append(conn.Change(key, f"team:{tid}", deleted=True))
                continue
            self._texts[key] = _item(key, tid, it)
            out.append(conn.Change(key, f"team:{tid}", updated=upd))
        return out, newest

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        data = self._gql(http, _Q_ISSUE, {"id": m[1].lower()}, tolerate_missing=True)
        it = data.get("issue") if data else None
        if not isinstance(it, dict) or it.get("archivedAt") or it.get("trashed") is True:
            return None
        tid = _team_id(it)
        if tid is None or tid not in self.teams(http):
            return None
        return _item(key, tid, it)

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every live issue key of the team, or an error: a listing that does not finish deletes
        nothing. Archived and hard-deleted issues are absent, so the reconcile removes them."""
        m = SCOPE_RE.fullmatch(scope)
        if not m or m[1].lower() not in self.teams(http):
            raise NotFound
        nodes = self._pages(http, _Q_KEYS, ("issues",), {"id": m[1].lower()})
        return sorted({f"issue:{i}" for n in nodes if (i := _id(n.get("id")))})

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Active, non-guest users and their emails. The framework maps an email only for a team
        domain (`email_verified=False`)."""
        return [
            (u, "email", e)
            for x in self.users(http)
            if x.get("active") is True
            and x.get("guest") is False
            and (u := _id(x.get("id")))
            and isinstance(e := x.get("email"), str)
            and "@" in e
        ]


def _connection(node, path: tuple) -> tuple[list[dict], dict]:
    """The `nodes` and `pageInfo` of the connection at `path` in a GraphQL `data` object."""
    for k in path:
        node = node.get(k) if isinstance(node, dict) else None
    nodes = node.get("nodes") if isinstance(node, dict) else None
    info = node.get("pageInfo") if isinstance(node, dict) else None
    if (
        not isinstance(nodes, list)
        or not isinstance(info, dict)
        or not all(isinstance(n, dict) for n in nodes)
    ):
        raise SyncError("bad_answer")
    return nodes, info


def _read_credential(secret: bytes) -> tuple[str, str]:
    """`(client id, client secret)` of the OAuth app's JSON credential. A personal API key (or
    anything else) is `bad_credential`, before any request."""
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
            and set(cred) <= {"client_id", "client_secret"}
        ):
            raise ValueError
    except ValueError, KeyError, TypeError:
        raise Denied("bad_credential") from None
    return cid, sec


def _buy_token(http, cid: str, sec: str, now: datetime) -> tuple[str, datetime]:
    """Exchange the app's client credentials for a token: `(token, time to stop using it)`."""
    _, _, raw = http(
        TOKEN_URL,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=urlencode(
            {
                "grant_type": "client_credentials",
                "scope": "read",
                "client_id": cid,
                "client_secret": sec,
            }
        ).encode(),
    )
    d = json_value(raw)
    tok = d.get("access_token") if isinstance(d, dict) else None
    if (
        not isinstance(tok, str)
        or not tok.isascii()
        or not tok.isprintable()
        or " " in tok
        or not tok
    ):
        raise Denied("bad_token")
    until, ttl = now + TOKEN_LIFE, d.get("expires_in")
    if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0:
        until = min(until, now + timedelta(seconds=ttl) - TOKEN_MARGIN)
    return tok, until


def _team_id(it: dict) -> str | None:
    """The id of the team an issue answer names, or None."""
    return _id((it.get("team") or {}).get("id")) if isinstance(it.get("team"), dict) else None


def _comment_lines(it: dict) -> list[str]:
    """`author: text` for each comment of an issue answer that has text."""
    nodes = (
        (it.get("comments") or {}).get("nodes") if isinstance(it.get("comments"), dict) else None
    ) or []
    lines = []
    for c in nodes if isinstance(nodes, list) else []:
        if isinstance(c, dict) and _str(c.get("body")):
            u = c.get("user") if isinstance(c.get("user"), dict) else {}
            lines.append(
                f"{_str(u.get('displayName') or u.get('name')) or 'someone'}: {_str(c['body'])}"
            )
    return lines


def _item(key: str, tid: str, it: dict) -> conn.ItemText:
    who = it.get("creator") if isinstance(it.get("creator"), dict) else {}
    lines = _comment_lines(it)
    body = _str(it.get("description"))
    if lines:
        body += "\n\nComments:\n" + "\n".join(lines)
    # no creator (an integration, an email) or a guest: not one of ours, so untrusted
    origin = "member" if who and who.get("guest") is False else "external"
    return conn.ItemText(
        key,
        f"team:{tid}",
        "issue",
        _str(it.get("title")),
        body,
        _str(it.get("url")),
        _str(who.get("displayName") or who.get("name")),
        origin,
        _stamp(it.get("updatedAt")),
    )


conn.register("linear", check, make, defaults={"reconcile_every_minutes": 60}, email_verified=False)
