"""The Confluence Cloud connector (R50, plan 2.7): one site's current pages, mirrored under
Confluence's own page restrictions. Built on `conn_atlassian.Atlassian` (service account OAuth 2.0
client credentials, `api.atlassian.com/ex/confluence/<cloud id>`, cursor paging, the group closure).

What it mirrors: pages only (`status=current`; blog posts, folders and whiteboards wait). Scope and
item are the same page: scope `page:<id>`, key `page:<id>`. The text is the `body.storage` XHTML
reduced to plain text; macros (`ac:structured-macro`) are dropped with their bodies. At most
`max_pages` pages (default 5000), the most recently modified first; a page that falls outside the
cap
leaves the mirror like a deleted one. Archived and trashed pages are deleted.

Who may read a page (the ACL). No endpoint lists a page's viewers, so it is COMPUTED:

    readers = space readers AND the view restriction of every ancestor AND the page's own

- The space readers are read in the mode the site is in (`/space-role-mode`): `PRE_ROLES` uses
  `/spaces/{id}/permissions` (the `read` operation on target `space`); `ROLES` uses
  `/spaces/{id}/role-assignments` for the roles whose `spacePermissions` hold `read/space`. Any
  other
  mode (`ROLES_TRANSITION`, an unknown word) fails the scope with the reason `roles_mode`: which
  listing is authoritative then is unclear in the docs, and nothing is guessed. A site that
  answers 404
  to the mode call has no roles, so it is `PRE_ROLES`.
- A node (the page, or an ancestor: a page, folder, whiteboard or database) is view restricted
when its
  `restriction-state` is `VIEW_RESTRICTED`; then `restriction/byOperation/read` (v1) names the users
  and groups. A restricted node that names nobody (for example one restricted to an Atlassian Team,
  which the APIs do not list) has NO readers, and so has a node of a type this module cannot ask
  (an embed), and one whose state word is not in the enum. A state of `OPEN` or `EDIT_RESTRICTED`
  restricts nothing to view.
- With no restricted node, the readers are the space's own principals: `u:` (accountId) and `g:`
  (group id; the group closure is the framework's X1 `members` hook). With any restricted node a
  union of principals cannot say AND, so every set is expanded to users and the readers are their
  intersection, as `u:` principals only. A group listing is read at most every 5 minutes.
- Grants nobody (narrower than Confluence, plan L3 and T23): `ACCESS_CLASS` principals
  (`anonymous-users`, `authenticated-users`, `all-licensed-users`), a principal of any other type,
  public links (they have no API and ignore restrictions, so they are never asked for), a group that
  `membersByGroupId` no longer finds, and app and customer accounts. The scope is never public
  (`*`).
- Guests and external collaborators are not special here: they map to a team user only through the
  identity mapping (D8), which they normally fail.
- Ancestors are asked fresh for every ACL (a move is seen at the next pass); the restriction of an
  ancestor and the space readers are cached 5 minutes in memory, so the pages of one tree share
  calls. The plan says 10 minutes for space ACLs; 5 is kept on purpose: `acl_every_minutes`
  defaults to 10, so a 10 minute cache could carry a revoked grant across two passes, and 5
  minutes never does at the default (a revocation is seen by the next pass).
  The page's own state is never cached. A restriction change does not touch `lastmodified`, so
  the ACL pass re-reads every page: about 3 requests a page plus one per restricted node, so a
  site of
  5000 pages should lengthen `acl_every_minutes`. A failing call fails that scope only (the
  framework
  keeps its last ACL until `stale_after`); a 404 on a page deletes it; a 404 on anything else a page
  depends on is the reason `missing`, never a delete.

Identities: from the helper (the organization admin API, managed accounts only). Without
`org_api_key`
and `org_id` only admin mappings work. The accountId ext holds a colon as a dot (`account_ext`).

Sync: `changes` walks `GET /pages?status=current&sort=-modified-date&body-format=storage` newest
first
to the previous round's newest time minus 2 minutes (`lastmodified` has minute granularity), then
reads one page each of `status=trashed` and `status=archived` (the trash order is unclear in the
docs,
so it is not cut by time) and emits those as deletions. There is no purge feed: `keys` lists the
current pages, and the kind default for `reconcile_every_minutes` is 60 (X6).

Scopes the service account's credential needs (granular, read only; the classic names in brackets):
`read:page:confluence`, `read:content.metadata:confluence` (ancestors), `read:folder:confluence`,
`read:whiteboard:confluence`, `read:database:confluence`, `read:space:confluence`,
`read:space.permission:confluence`, `read:configuration:confluence` (the role mode),
`read:content-details:confluence` [`read:confluence-content.all`] (restrictions, v1),
`read:group:confluence` and `read:user:confluence` [`read:confluence-groups`]. The service account
must be added to every space to mirror: a page it cannot see is never mirrored (safe).

Upstream docs (read 10 Dec 2026):
- https://developer.atlassian.com/cloud/confluence/openapi-v2.v3.json (pages, ancestors,
  restriction-state, spaces permissions, role assignments, space roles, space role mode)
- https://developer.atlassian.com/cloud/confluence/swagger.v3.json (v1 content restrictions,
  groups and membersByGroupId)
- https://support.atlassian.com/confluence-cloud/docs/what-are-page-restrictions/
- https://developer.atlassian.com/cloud/confluence/rate-limiting/ (the helper's page)

Every upstream string is untrusted: the framework strips and caps it. This module never imports a
network library: `http` is the framework's, bound to `hosts()`."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit

from keepfold_business import conn, conn_atlassian
from keepfold_business.conn_answer import digest_of, iso_time, load_cursor, rows_of
from keepfold_business.conn_atlassian import (
    PATH_RE,
    Atlassian,
    group_ext,
    numeric_id,
    user_ext,
)
from keepfold_business.conn_sync import NotFound, SyncError, http_now

PER = 50  # items per changes call: the framework's page size
V2_PER = 250  # the most a v2 list gives
MAX_PAGES = 200  # a list longer than 50 000 rows is an error, never a silent cut
LIST_PER = conn_atlassian.LIST_PER  # the v1 restriction lists
OVERLAP = timedelta(minutes=2)  # `lastmodified` has minute granularity
TTL = timedelta(minutes=5)  # how long the space readers, an ancestor's restriction and a group stay
CACHE_MAX = 20_000
BODY_MAX = 2_000_000  # characters of storage XHTML read

PAGES = "/wiki/api/v2/pages"
KEY_RE = re.compile(r"page:([0-9]{1,18})")
STATE = ("OPEN", "EDIT_RESTRICTED", "VIEW_RESTRICTED")
RESTRICT = {
    "page": "pages",
    "folder": "folders",
    "whiteboard": "whiteboards",
    "database": "databases",
}  # ancestor types that have a restriction-state call
MODES = ("PRE_ROLES", "ROLES")  # ROLES_TRANSITION and anything else: no guess
STATUSES = ("current", "trashed", "archived")  # the order of the changes phases
OWN = {"cloud_id", "org_id", "site", "max_pages"}

# in memory only: (cid, cloud, what, ...) -> (stored at, value)
_CACHE: dict[tuple, tuple[datetime, object]] = {}


# ---- config ----------------------------------------------------------------------------------


def check(rest: dict) -> dict:
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_atlassian.check_site(rest)
    out["max_pages"] = conn._int("max_pages", rest.get("max_pages", 5000), 1, 50_000)
    return out


def make(cfg: dict) -> Confluence:
    return Confluence(cfg)


# ---- small parsers -----------------------------------------------------------------------------


def _cached(key: tuple, now: datetime, fetch):
    hit = _CACHE.get(key)
    if hit and hit[0] <= now < hit[0] + TTL:
        return hit[1]
    val = fetch()  # a failure is never cached
    _put(key, now, val)
    return val


def _put(key: tuple, now: datetime, val) -> None:
    if len(_CACHE) >= CACHE_MAX:  # shortcut: drop everything; the next pass refills it
        _CACHE.clear()
    _CACHE[key] = (now, val)


def _next_cursor(d) -> str | None:
    """The `cursor` of a v2 `_links.next` (a path-only URL). Only the token is taken: no URL the
    upstream names is ever followed."""
    links = d.get("_links", {}) if isinstance(d, dict) else None
    if not isinstance(links, dict):
        raise SyncError("bad_answer")
    nxt = links.get("next")
    if nxt is None:
        return None
    cur = (
        dict(parse_qsl(urlsplit(nxt).query)).get("cursor")
        if isinstance(nxt, str) and len(nxt) <= 4000
        else None
    )
    if not cur or len(cur) > 2000:
        raise SyncError("bad_link")
    return cur


class _Text(HTMLParser):
    """Storage XHTML to text. A macro (`ac:structured-macro`) is dropped with everything in it."""

    BLOCK = {
        "p",
        "br",
        "div",
        "li",
        "tr",
        "ul",
        "ol",
        "table",
        "blockquote",
        "pre",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("ac:structured-macro", "script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("ac:structured-macro", "script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def storage_text(xhtml) -> str:
    if not isinstance(xhtml, str):
        return ""
    p = _Text()
    p.feed(xhtml[:BODY_MAX])
    p.close()
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _cursor(raw) -> dict:
    d = load_cursor(raw)

    def s(k):
        return d[k] if isinstance(d.get(k), str) and len(d[k]) <= 2100 else ""

    def n(k, hi):
        return (
            d[k]
            if isinstance(d.get(k), int) and not isinstance(d.get(k), bool) and 0 <= d[k] <= hi
            else 0
        )

    return {"s": s("s"), "m": s("m"), "nx": s("nx"), "n": n("n", 10**9), "ph": n("ph", 2)}


# ---- the connector -----------------------------------------------------------------------------


class _Restr:
    """The view restriction of one node: who may read it (users as exts, groups as exts)."""

    def __init__(self, users=(), groups=()):
        self.users, self.groups = frozenset(users), frozenset(groups)


class Confluence(Atlassian):
    kind = "confluence"
    product = "confluence"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.max_pages = cfg.get("max_pages", 5000)
        self._rows: dict[str, dict] | None = None  # the page listing of this turn
        self._texts: dict[str, conn.ItemText] = {}  # items a changes page already carried

    def _key(self, *what) -> tuple:
        return (self.cid, self.cloud, *what)

    # -- calls: a 404 on anything but the page itself is a reason word, never "gone"

    def _sub(self, http, path: str, params: dict | None = None):
        try:
            return self.get(http, path, params)
        except NotFound:
            raise SyncError("missing") from None

    def _sub_all(self, http, path: str, params: dict | None = None) -> list[dict]:
        try:
            return self.cursor_all(http, path, params)
        except NotFound:
            raise SyncError("missing") from None

    # -- the listing: scopes and the reconcile keys

    def listing(self, http) -> dict[str, dict]:
        """Current pages by id, newest modified first, at most `max_pages`; whole or it raises."""
        if self._rows is None:
            self._rows = self._fetch_listing(http)
        return self._rows

    def _fetch_listing(self, http) -> dict[str, dict]:
        rows: dict[str, dict] = {}
        cur, seen = None, set()
        for _ in range(MAX_PAGES):
            d = self.get(
                http,
                PAGES,
                {
                    "status": "current",
                    "sort": "-modified-date",
                    "limit": V2_PER,
                    **({"cursor": cur} if cur else {}),
                },
            )
            for r in rows_of(d, "results"):
                if (pid := numeric_id(r.get("id"))) is not None and r.get("status") == "current":
                    rows[pid] = r
            cur = _next_cursor(d)
            if cur is None or len(rows) >= self.max_pages:
                break
            if cur in seen:
                raise SyncError("bad_link")
            seen.add(cur)
        else:
            raise SyncError("too_many_pages")
        return dict(list(rows.items())[: self.max_pages])

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"page:{p}", False) for p in sorted(self.listing(http), key=int)]  # never public

    def keys(self, http, scope: str) -> list[str]:
        """The page's own key while it is a current page, else nothing: the reconcile then deletes
        it. The listing is whole or it raised, so a failure deletes nothing."""
        m = KEY_RE.fullmatch(scope)
        if not m:
            raise NotFound
        return [scope] if m[1] in self.listing(http) else []

    # -- who may read

    def _mode(self, http) -> str:
        def ask():
            try:
                d = self.get(http, "/wiki/api/v2/space-role-mode")
            except NotFound:  # a site with no roles
                return "PRE_ROLES"
            m = d.get("mode") if isinstance(d, dict) else None
            return m if isinstance(m, str) else ""

        return _cached(self._key("mode"), http_now(http), ask)

    def _read_roles(self, http) -> frozenset[str]:
        def ask():
            roles = self._sub_all(http, "/wiki/api/v2/space-roles", {"limit": V2_PER})
            return frozenset(
                r["id"]
                for r in roles
                if isinstance(r.get("id"), str)
                and "read/space"
                in (r["spacePermissions"] if isinstance(r.get("spacePermissions"), list) else ())
            )

        return _cached(self._key("roles"), http_now(http), ask)

    def _space(self, http, space: str) -> tuple[frozenset[str], frozenset[str]]:
        """`(user exts, group exts)` that may read the space; five minutes in memory."""
        return _cached(
            self._key("space", space), http_now(http), lambda: self._space_now(http, space)
        )

    def _space_now(self, http, space: str):
        mode = self._mode(http)
        if mode == "PRE_ROLES":
            grants = self._pre_role_grants(http, space)
        elif mode == "ROLES":
            grants = self._role_grants(http, space)
        else:
            raise SyncError("roles_mode")
        users = {u for t, i in grants if t == "user" and (u := user_ext(i))}
        groups = {g for t, i in grants if t == "group" and (g := group_ext(i))}
        return frozenset(users), frozenset(groups)  # ACCESS_CLASS, a role, anything else: nobody

    def _pre_role_grants(self, http, space: str) -> list[tuple]:
        """`(principal type word, id)` of every read grant on the space (a site without roles)."""
        grants: list[tuple] = []
        for r in self._sub_all(http, f"/wiki/api/v2/spaces/{space}/permissions", {"limit": V2_PER}):
            p, op = r.get("principal"), r.get("operation")
            if (
                isinstance(p, dict)
                and isinstance(op, dict)
                and op.get("key") == "read"
                and op.get("targetType") == "space"
            ):
                grants.append((p.get("type"), p.get("id")))
        return grants

    def _role_grants(self, http, space: str) -> list[tuple]:
        """`(principal type word, id)` of every assignment of a role that can read the space."""
        read = self._read_roles(http)
        grants: list[tuple] = []
        for r in self._sub_all(
            http, f"/wiki/api/v2/spaces/{space}/role-assignments", {"limit": V2_PER}
        ):
            p = r.get("principal")
            if isinstance(p, dict) and r.get("roleId") in read:
                kind = {"USER": "user", "GROUP": "group"}.get(p.get("principalType"))
                grants.append((kind, p.get("principalId")))
        return grants

    def _node(self, http, typ, nid: str, fresh: bool) -> _Restr | None:
        """None: no view restriction. Else who may read the node (empty: nobody)."""
        if not fresh:
            return _cached(
                self._key("node", typ, nid), http_now(http), lambda: self._node_now(http, typ, nid)
            )
        return self._node_now(http, typ, nid)

    def _node_now(self, http, typ, nid: str) -> _Restr | None:
        if typ not in RESTRICT:
            return _Restr()  # a node type we cannot ask: nobody
        d = self._sub(http, f"/wiki/api/v2/{RESTRICT[typ]}/{nid}/restriction-state")
        state = d.get("state") if isinstance(d, dict) else None
        if not isinstance(state, str):
            raise SyncError("bad_answer")
        if state in ("OPEN", "EDIT_RESTRICTED"):
            return None
        if state != "VIEW_RESTRICTED":
            return _Restr()  # a word we do not know: nobody
        return self._view_restricted(http, nid)

    def _view_restricted(self, http, nid: str) -> _Restr:
        """Who the node's view restriction names, read page by page; whole or it raises."""
        users: set[str] = set()
        groups: set[str] = set()
        parts = (
            ("user", users, self._restricted_user),
            ("group", groups, lambda g: group_ext(g.get("id"))),
        )
        start = 0
        for _ in range(MAX_PAGES):
            d = self._sub(
                http,
                f"/wiki/rest/api/content/{nid}/restriction/byOperation/read",
                {"start": start, "limit": LIST_PER},
            )
            r = d.get("restrictions") if isinstance(d, dict) else None
            if not isinstance(r, dict):
                raise SyncError("bad_answer")
            full, step = False, 0
            for part_key, into, pick in parts:
                count, part_full = _restriction_part(r, part_key, into, pick)
                full |= part_full
                step = max(step, count)
            if not full or not step:
                return _Restr(users, groups)
            start += step
        raise SyncError("too_many_pages")

    @staticmethod
    def _restricted_user(u: dict) -> str | None:
        return None if u.get("accountType") == "app" else user_ext(u.get("accountId"))

    def _group_users(self, http, gid: str) -> frozenset[str]:
        def ask():
            try:
                return frozenset(self.group_users(http, gid))
            except NotFound:  # a group deleted upstream has no members
                return frozenset()

        return _cached(self._key("group", gid), http_now(http), ask)

    def _expand(self, http, users, groups) -> frozenset[str]:
        out = set(users)
        for g in sorted(groups):
            out |= self._group_users(http, g)
        return frozenset(out)

    def members(self, http) -> list[tuple[str, str]]:
        """X1 (the helper's closure); the same answer also fills the group cache, so the
        expansion of a restricted page needs no second listing."""
        pairs = super().members(http)
        by: dict[str, set[str]] = {}
        for g, u in pairs:
            by.setdefault(g, set()).add(u)
        now = http_now(http)
        for g, us in by.items():
            _put(self._key("group", g), now, frozenset(us))
        return pairs

    def _ancestors(self, http, pid: str) -> list[tuple[str, str]]:
        d = self._sub(http, f"{PAGES}/{pid}/ancestors", {"limit": V2_PER})
        rows = rows_of(d, "results")
        if len(rows) >= V2_PER:
            raise SyncError("too_deep")  # a chain cut here could drop a restriction
        out = []
        for r in rows:
            nid = numeric_id(r.get("id"))
            if nid is None or not isinstance(r.get("type"), str):
                raise SyncError("bad_answer")  # never skipped: that would lose a restriction
            out.append((r["type"], nid))
        return out

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        m = KEY_RE.fullmatch(scope)
        if not m:
            raise NotFound
        pid = m[1]
        page = self.get(http, f"{PAGES}/{pid}")  # a 404 here: the page is gone
        if not isinstance(page, dict) or numeric_id(page.get("id")) != pid:
            raise SyncError("bad_answer")
        if page.get("status") != "current":
            raise NotFound
        if (space := numeric_id(page.get("spaceId"))) is None:
            raise SyncError("bad_answer")
        nodes = [self._node(http, t, i, False) for t, i in self._ancestors(http, pid)]
        nodes.append(self._node(http, "page", pid, True))  # its own state: never from the cache
        restricted = [n for n in nodes if n is not None]
        space_users, space_groups = self._space(http, space)
        if not restricted:
            readers = {conn.principal(self.cid, "u", u) for u in space_users}
            readers |= {conn.principal(self.cid, "g", g) for g in space_groups}
        else:  # AND is not a union of principals: expand every set and intersect
            users = self._expand(http, space_users, space_groups)
            for n in restricted:
                if not users:
                    break
                users &= self._expand(http, n.users, n.groups)
            readers = {conn.principal(self.cid, "u", u) for u in users}
        digest = digest_of(*sorted(readers))
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """Three phases in one cursor: the current pages newest first down to the last round's
        newest time minus the overlap (`ph` 0, `nx` the next cursor, `n` pages seen, `m` the newest
        time of this round), then one page of trashed and one of archived pages as deletions."""
        self._texts.clear()
        st = _cursor(cursor)
        ph, n = st["ph"], max(1, min(limit, PER))
        params = {"status": STATUSES[ph], "sort": "-modified-date", "limit": n}
        if ph == 0:
            params["body-format"] = "storage"
            if st["nx"]:
                params["cursor"] = st["nx"]
        d = self.get(http, PAGES, params)
        if ph == 0:
            out, more = self._read_current(d, st), True
        else:
            out, st, more = _read_deletions(d, st, ph)
        return out, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _read_current(self, d: dict, st: dict) -> list[conn.Change]:
        """Phase 0: one page of current pages; moves the cursor on, or on to the deletion phases."""
        out, end = self._scan_current(d, st)
        nxt = _next_cursor(d)
        if end or nxt is None or st["n"] >= self.max_pages:
            st["ph"], st["nx"] = 1, ""
        else:
            st["nx"] = nxt
        return out

    def _scan_current(self, d: dict, st: dict) -> tuple[list[conn.Change], bool]:
        """The changes of a page's rows, and whether the round's end (the cap, or a row older than
        the last round's newest time minus the overlap) was reached."""
        since = iso_time(st["s"])
        cut = since - OVERLAP if since else None
        out: list[conn.Change] = []
        top = d.get("_links") if isinstance(d.get("_links"), dict) else {}
        for r in rows_of(d, "results"):
            if st["n"] >= self.max_pages or _older_than(r, cut):
                return out, True
            st["n"] += 1
            if (it := self._item(r, top.get("base"))) is not None:
                self._texts[it.key] = it
                out.append(conn.Change(it.key, it.scope, updated=it.updated))
                if _is_newer(it.updated, st["m"]):
                    st["m"] = it.updated
        return out, False

    # -- one item

    def _item(self, d, base=None) -> conn.ItemText | None:
        """The item of a page answer (a list row or a single page; a list row has no `base` of its
        own, the list's is passed); None: not a current page."""
        pid = numeric_id(d.get("id")) if isinstance(d, dict) else None
        if pid is None or d.get("status") != "current":
            return None
        body = d.get("body")
        stored = body.get("storage") if isinstance(body, dict) else None
        xhtml = stored.get("value") if isinstance(stored, dict) else ""
        links = {"base": base, **(d["_links"] if isinstance(d.get("_links"), dict) else {})}
        return conn.ItemText(
            f"page:{pid}",
            f"page:{pid}",
            "page",
            d.get("title"),
            storage_text(xhtml),
            self._link_url(links),
            "",
            "member",
            _updated(d),
        )

    def _link_url(self, links: dict) -> str:
        web, base = links.get("webui"), links.get("base")
        if not isinstance(web, str) or not PATH_RE.fullmatch(web) or "//" in web:
            return ""
        if self.site:
            return f"https://{self.site}/wiki{web}"
        host = urlsplit(base).hostname if isinstance(base, str) else None
        if (
            isinstance(base, str)
            and base.startswith("https://")
            and host
            and host.endswith(".atlassian.net")
            and urlsplit(base).path in ("", "/wiki")
        ):
            return f"https://{host}/wiki{web}"
        return ""

    def text(self, http, key: str) -> conn.ItemText | None:
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        d = self.get(http, f"{PAGES}/{m[1]}", {"body-format": "storage"})  # 404: gone
        it = self._item(d)
        if it is not None and it.key != key:
            raise SyncError("bad_answer")
        return it


def _older_than(row: dict, cut) -> bool:
    """Was this row last modified before `cut` (None: no cut)?"""
    return bool(cut and (mod := iso_time(_updated(row))) is not None and mod < cut)


def _is_newer(updated: str, newest: str) -> bool:
    """Is `updated` a time later than `newest` (an empty `newest` is beaten by any time)?"""
    return bool((mod := iso_time(updated)) and (not newest or mod > iso_time(newest)))


def _restriction_part(r: dict, key: str, into: set, pick) -> tuple[int, bool]:
    """Add the pickable rows of one restriction list (`user` or `group`) to `into`. Returns the
    row count and whether the page was full (so there may be more)."""
    part = r.get(key)
    if not isinstance(part, dict):
        raise SyncError("bad_answer")
    rows = rows_of(part, "results")
    into.update(x for g in rows if (x := pick(g)))
    lim = part.get("limit")
    return len(rows), len(rows) >= (lim if isinstance(lim, int) and lim > 0 else LIST_PER)


def _read_deletions(d: dict, st: dict, ph: int) -> tuple[list[conn.Change], dict, bool]:
    """Phases 1 and 2: one page of trashed (1) or archived (2) pages as deletions. After phase 2
    the round is whole: its newest time becomes the next round's `since`."""
    out = [
        conn.Change(f"page:{pid}", f"page:{pid}", deleted=True)
        for r in rows_of(d, "results")
        if (pid := numeric_id(r.get("id"))) is not None
    ]
    more = ph == 1
    if more:
        st["ph"] = 2
    else:
        st = {"s": st["m"] or st["s"], "m": "", "nx": "", "n": 0, "ph": 0}
    return out, st, more


def _updated(d: dict) -> str:
    v = d.get("version")
    t = v.get("createdAt") if isinstance(v, dict) else None
    return t if isinstance(t, str) else ""


conn.register("confluence", check, make, defaults={"reconcile_every_minutes": 60})
