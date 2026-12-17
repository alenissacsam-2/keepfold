"""The Notion connector: pages under the roots an admin declares, mirrored for the
readers the admin declares. Keepfold cannot see Notion sharing.

Why declared readers: the Notion API has no per-page reader list (a page shows only `public_url`),
the Admin API lists users and permission groups but not teamspace or page permissions, and an
integration sees only what is shared with it. So the readers of a page are the readers its root
declares, and nothing else. This is a decision, not a gap: the setup text says "Keepfold cannot see
Notion sharing; the readers you declare here are the readers". A revocation made inside Notion
reaches Keepfold only when the admin edits the declaration (every edit is audited by the framework
as `connector.update`, with the actor). A connector with no `roots` mirrors nothing, so the kind is
off until an admin declares a root; a root without readers is refused. Nothing is ever public: no
scope is marked public, and a page's `public_url` is never read.

Config (own keys, non-secret): `roots: [{page, readers}]` and `groups: {name: [notion user ids]}`.
A reader entry is `user:<notion user id>`, `group:<name>` (declared in `groups`) or `domain:<d>`.
Principals: `c:<cid>:u:<notion user id>`, `g:<name>`, `d:<domain>`. `members` feeds the declared
groups to the framework (X1) and makes no HTTP call.

Scope = a declared root, `root:<page id, 32 hex>`. Item = a page, `page:<32 hex>` (a database row is
a page). A page belongs to the nearest declared root above it (a root nested in another root is its
own scope). Its ACL is the intersection of the readers of that root and of every declared root above
it, and an empty intersection reads for nobody (the items are stored but hidden). For a nested root
the intersection is taken on expanded readers (a group becomes its users); a `d:` reader meets only
the same `d:` reader, because an email domain cannot be matched to a user id here. The chain above a
root is found by climbing `parent` links; a 404 on the climb ends it (an object the integration
cannot see has no declared root above it, since a declared root's whole subtree is visible).

Sync (no webhooks, no search as an inventory): `changes` walks each root's tree, one entry per call
(a page, a database, a data source's rows, a block scan for child pages), keeping the unfinished
stack in the cursor, and emits a page whose `last_edited_time` is not before the root's last walk.
The time has minute resolution, so an edit in the same minute is seen again, never missed. A page
in the trash (`in_trash` or `archived`) and a page that answers 404 are deleted; `keys` is the full
walk (the reconcile, hourly by default: X6). Text: block children as plain text, at most 5 levels
deep and 2000 blocks a page; child pages and databases beyond that cut are not mirrored. The tree
is walked at most 10 pages deep and 5000 pages a root.

Identities: `GET /users`, people only (bots left out), as `email` entries. Notion does not say an
email is verified, so the kind registers `email_verified=False` (L4): an email maps only for a team
domain, and an admin mapping always works.

Auth: the internal integration token, with read-content and read-user (with email) capabilities, as
`Authorization: Bearer` plus `Notion-Version: 2026-03-11`. Nothing is ever written upstream (every
call is a GET, except the data source query, which is a POST that reads).

Sources (read 10 Dec 2026): developers.notion.com/reference: page, retrieve-a-block-children,
get-users, query-a-data-source, request-limits, errors, versioning, upgrade-guide-2025-09-03,
search-optimizations-and-limitations, capabilities.

Every upstream string is untrusted: the framework strips and caps it. This module never imports a
network library: `http` is the framework's, bound to this connector's host."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from urllib.parse import quote

from keepfold_business import conn
from keepfold_business.conn_answer import digest_of, json_object, load_cursor
from keepfold_business.conn_sync import NotFound, Stop, SyncError, bearer_token

API_VERSION = "2026-03-11"  # the newest the fixtures were written against
HOST = "api.notion.com"
BASE = f"https://{HOST}/v1"
LIST_PAGES = 200  # pages of 100 in any one listing (users, one block's children)
MAX_BLOCKS = 2000  # blocks read of one page
MAX_DEPTH = 5  # block nesting read of one page
PAGE_DEPTH = 10  # page nesting walked below a root
MAX_PAGES = 5000  # pages walked below one root
MAX_CLIMB = 30  # parent links followed up from a page
ROW_PAGE = 50  # database rows per query call: one changes call stays under the page size
BUDGET_NEED = 25  # requests one changes call may use at most: a page of 2000 blocks is 21

GROUP_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
DOMAIN_RE = re.compile(r"[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?")
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{20,255}")
UUID_RE = re.compile(r"[0-9a-f]{32}")
UUID_ANY = re.compile(r"[0-9a-fA-F]{8}(-?[0-9a-fA-F]{4}){3}-?[0-9a-fA-F]{12}")
SCOPE_RE = re.compile(r"root:([0-9a-f]{32})")
KEY_RE = re.compile(r"page:([0-9a-f]{32})")
STAMP_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
MAX_ROOTS, MAX_READERS, MAX_GROUPS, MAX_MEMBERS = 50, 200, 100, 1000
OWN = {"roots", "groups"}
PREFIX = {
    "heading_1": "# ",
    "heading_2": "## ",
    "heading_3": "### ",
    "bulleted_list_item": "- ",
    "numbered_list_item": "1. ",
    "to_do": "[ ] ",
    "quote": "> ",
}


# ---- ids and small parsers -------------------------------------------------------------------


def _hex(s) -> str | None:
    """A Notion id as 32 lower-case hex (dashes dropped), else None."""
    if not isinstance(s, str) or not UUID_ANY.fullmatch(s):
        return None
    return s.replace("-", "").lower()


def _user(s) -> str | None:
    """A Notion user id as a lower-case dashed UUID (the form the API gives), else None."""
    h = _hex(s)
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}" if h else None


def _t(s) -> str:
    """An upstream time cut to whole seconds, for comparing; empty when it is not a time."""
    return s[:19] if isinstance(s, str) and STAMP_RE.match(s) else ""


def _trashed(obj: dict) -> bool:
    return obj.get("in_trash") is True or obj.get("archived") is True


def _rt(parts) -> str:
    if not isinstance(parts, list):
        return ""
    return "".join(
        x["plain_text"]
        for x in parts
        if isinstance(x, dict) and isinstance(x.get("plain_text"), str)
    )


def _title(obj: dict) -> str:
    props = obj.get("properties")
    for v in props.values() if isinstance(props, dict) else ():
        if isinstance(v, dict) and v.get("type") == "title":
            return _rt(v.get("title"))
    return ""


def _line(b: dict) -> str:
    t = b.get("type")
    v = b.get(t) if isinstance(t, str) else None
    if not isinstance(v, dict):
        return ""
    if t == "table_row":
        return " | ".join(_rt(c) for c in v.get("cells") or [] if isinstance(c, list))
    text = _rt(v.get("rich_text"))
    return PREFIX.get(t, "") + text if text else ""


# ---- config ----------------------------------------------------------------------------------


def _readers(raw, groups: dict) -> list[str]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_READERS:
        raise ValueError("every root needs readers: a list of user:, group: and domain: entries")
    out: list[str] = []
    for x in raw:
        tag, _, v = x.partition(":") if isinstance(x, str) else ("", "", "")
        if tag == "user" and (u := _user(v)):
            e = f"user:{u}"
        elif tag == "group" and v in groups:
            e = f"group:{v}"
        elif tag == "domain" and DOMAIN_RE.fullmatch(v := v.strip().lower()) and ".." not in v:
            e = f"domain:{v}"
        else:
            raise ValueError(
                "a reader is user:<notion user id>, group:<declared name> or domain:<domain>"
            )
        if e not in out:
            out.append(e)
    return out


def check(rest: dict) -> dict:
    """The kind's own keys: `roots` and `groups`. A root with no readers is refused; a group reader
    must be declared in `groups`. Absent `roots` is allowed: such a connector mirrors nothing."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    raw_groups = rest.get("groups", {})
    if not isinstance(raw_groups, dict) or len(raw_groups) > MAX_GROUPS:
        raise ValueError("groups is an object of a group name to a list of Notion user ids")
    groups: dict[str, list[str]] = {}
    for name, ids in raw_groups.items():
        if (
            not isinstance(name, str)
            or not GROUP_RE.fullmatch(name)
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= MAX_MEMBERS
        ):
            raise ValueError("a group is a lower-case name and 1 to 1000 Notion user ids")
        users = {_user(i) for i in ids}
        if None in users:
            raise ValueError("a group member is a Notion user id")
        groups[name] = sorted(users)
    raw_roots = rest.get("roots", [])
    if not isinstance(raw_roots, list) or len(raw_roots) > MAX_ROOTS:
        raise ValueError("roots is a list of up to 50 {page, readers}")
    roots, seen = [], set()
    for r in raw_roots:
        if (
            not isinstance(r, dict)
            or set(r) != {"page", "readers"}
            or not (page := _hex(r["page"]))
            or page in seen
        ):
            raise ValueError("a root is {page: <page id>, readers: [...]}, each page once")
        seen.add(page)
        roots.append({"page": page, "readers": _readers(r["readers"], groups)})
    return {"roots": roots, "groups": groups}


def make(cfg: dict) -> Notion:
    """The connector for a checked config."""
    return Notion(cfg)


# ---- the walk cursor -------------------------------------------------------------------------


def _entry_ok(e) -> bool:
    return (
        isinstance(e, list)
        and len(e) in (3, 4)
        and e[0] in ("p", "d", "s", "q")
        and isinstance(e[1], str)
        and UUID_RE.fullmatch(e[1]) is not None
        and isinstance(e[2], int)
        and not isinstance(e[2], bool)
        and 0 <= e[2] <= PAGE_DEPTH + 1
        and (len(e) == 3) == (e[0] != "q")
        and (len(e) == 3 or (isinstance(e[3], str) and len(e[3]) <= 300))
    )


def _parent_ref(p: dict) -> tuple[str | None, str] | None:
    """`(id, API path)` of the node a `parent` object points to, or None for the workspace or a
    kind of parent not known."""
    t = p.get("type")
    if t == "page_id":
        return _hex(p.get("page_id")), "pages"
    if t == "block_id":
        return _hex(p.get("block_id")), "blocks"
    if t == "data_source_id" and _hex(p.get("database_id")):
        return _hex(p.get("database_id")), "databases"
    if t in ("data_source_id", "database_id"):
        return _hex(p.get(t)), "data_sources" if t == "data_source_id" else "databases"
    return None


def _cursor(raw, roots) -> dict:
    """`i` the root being walked, `r` its id, `q` its unfinished stack, `m` the newest edit time
    seen in this walk, `n` the pages seen, `s` each root's `since` from its last finished walk."""
    d = load_cursor(raw)
    s = d.get("s") if isinstance(d.get("s"), dict) else {}
    q = d.get("q") if isinstance(d.get("q"), list) else []
    n = d.get("n")
    return {
        "i": d["i"] if isinstance(d.get("i"), int) and not isinstance(d.get("i"), bool) else 0,
        "r": d["r"] if isinstance(d.get("r"), str) else "",
        "q": [e for e in q if _entry_ok(e)][:MAX_PAGES],
        "m": _t(d.get("m")),
        "n": n if isinstance(n, int) and not isinstance(n, bool) else 0,
        "s": {
            r: v for r, v in s.items() if r in roots and isinstance(v, str) and (v == "" or _t(v))
        },
    }


# ---- the connector ---------------------------------------------------------------------------


class _BlockWalk:
    """The child pages and databases (and the text lines) found under one block, to a depth and a
    block count."""

    def __init__(self, notion: Notion, http, lines: list[str] | None):
        self.notion, self.http, self.lines = notion, http, lines
        self.pages: list[str] = []
        self.dbs: list[str] = []
        self.left = MAX_BLOCKS

    def walk(self, parent: str, depth: int) -> None:
        for b in self.notion._list(self.http, f"/blocks/{parent}/children"):
            if self.left <= 0:
                return
            self.left -= 1
            self._take(b, depth)
            if self.left <= 0:  # stop before the listing fetches a page it would not use
                return

    def _take(self, b: dict, depth: int) -> None:
        i = _hex(b.get("id"))
        if i is None or _trashed(b):
            return
        if b.get("type") == "child_page":
            self.pages.append(i)
        elif b.get("type") == "child_database":
            self.dbs.append(i)
        else:
            if self.lines is not None and (ln := _line(b)):
                self.lines.append(ln)
            if b.get("has_children") is True and depth < MAX_DEPTH:
                self.walk(i, depth + 1)


class Notion:
    """The Notion connector: one scope per declared root, readers declared by the admin."""

    kind = "notion"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.groups = dict(cfg.get("groups", {}))
        tags = {"user": "u", "group": "g", "domain": "d"}
        self.roots: dict[str, frozenset[str]] = {
            r["page"]: frozenset(
                conn.principal(self.cid, tags[t], v)
                for t, _, v in (x.partition(":") for x in r["readers"])
            )
            for r in cfg.get("roots", [])
        }
        self._pages: dict[str, tuple[str, dict]] = {}  # key -> (scope, page) this turn walked
        self._lines: dict[str, str] = {}  # key -> body text a walk read already

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: the Notion API host."""
        return (HOST,)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The integration token and the API version header."""
        token = bearer_token(secret, TOKEN_RE)
        return {"Authorization": f"Bearer {token}", "Notion-Version": API_VERSION}

    # -- calls

    def _get(self, http, path: str) -> dict:
        return json_object(http(f"{BASE}{path}")[2])

    def _list(self, http, path: str) -> Iterator[dict]:
        """Every row of a `results` list, page after page (at most LIST_PAGES pages)."""
        cur, sep = None, "&" if "?" in path else "?"
        for _ in range(LIST_PAGES):
            d = self._get(
                http,
                f"{path}{sep}page_size=100"
                + (f"&start_cursor={quote(cur, safe='')}" if cur else ""),
            )
            res = d.get("results")
            if not isinstance(res, list):
                raise SyncError("bad_answer")
            yield from (x for x in res if isinstance(x, dict))
            cur = d.get("next_cursor")
            if d.get("has_more") is not True or not isinstance(cur, str):
                return
        raise SyncError("too_many_pages")

    # -- one page's blocks: its text, and the child pages and databases below it

    def _scan(self, http, bid: str, lines: list[str] | None) -> tuple[list[str], list[str]]:
        """`(child page ids, child database ids)` under block `bid`, nested blocks included to
        MAX_DEPTH and MAX_BLOCKS; plain text lines are appended to `lines` when it is given."""
        walker = _BlockWalk(self, http, lines)
        walker.walk(bid, 1)
        return walker.pages, walker.dbs

    def _below(self, pids: list[str], dbs: list[str], depth: int) -> list[list]:
        """The stack entries for the child pages and databases of a node at `depth` (none past
        PAGE_DEPTH; a declared root is walked as its own root)."""
        if depth + 1 > PAGE_DEPTH:
            return []
        return [["p", p, depth + 1] for p in pids if p not in self.roots] + [
            ["d", d, depth + 1] for d in dbs
        ]

    def _visit(self, http, entry: list, want: Callable[[dict], bool]):
        """One step of a root's walk: `([(id, page object)], [new stack entries])`. A page is
        fetched and scanned; a database lists its data sources; a data source lists rows (a page
        of ROW_PAGE) and queues a scan of each; `s` scans a row. `want(page)` says whether its
        text is read in the same scan (the page is going to be emitted)."""
        kind, ident, depth = entry[0], entry[1], entry[2]
        if kind == "p":
            return self._visit_page(http, ident, depth, want)
        if kind == "s":
            return [], self._below(*self._scan(http, ident, None), depth)
        if kind == "d":
            sources = self._get(http, f"/databases/{ident}").get("data_sources") or []
            return [], [
                ["q", i, depth, ""]
                for ds in sources
                if isinstance(ds, dict) and (i := _hex(ds.get("id")))
            ]
        return self._visit_rows(http, ident, depth, entry[3])

    def _visit_page(self, http, ident: str, depth: int, want: Callable[[dict], bool]):
        """A page: fetched, then scanned for its text (when `want`) and its child pages."""
        obj = self._get(http, f"/pages/{ident}")
        todo: list[list] = []
        if not _trashed(obj):
            lines: list[str] | None = [] if want(obj) else None
            todo = self._below(*self._scan(http, ident, lines), depth)
            if lines is not None:
                self._lines[f"page:{ident}"] = "\n".join(lines)
        return [(ident, obj)], todo

    def _visit_rows(self, http, ident: str, depth: int, cursor: str):
        """One page of rows of a data source, each queued for a scan; and the next page."""
        body = {"page_size": ROW_PAGE} | ({"start_cursor": cursor} if cursor else {})
        d = json_object(
            http(
                f"{BASE}/data_sources/{ident}/query",
                method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps(body).encode(),
            )[2]
        )
        res = d.get("results")
        if not isinstance(res, list):
            raise SyncError("bad_answer")
        pages: list[tuple[str, dict]] = []
        todo: list[list] = []
        for r in res:
            if isinstance(r, dict) and (i := _hex(r.get("id"))):
                pages.append((i, r))
                if not _trashed(r) and depth + 1 <= PAGE_DEPTH and i not in self.roots:
                    todo.append(["s", i, depth + 1])
        nxt = d.get("next_cursor")
        if d.get("has_more") is True and isinstance(nxt, str) and nxt:
            todo.append(["q", ident, depth, nxt])
        return pages, todo

    # -- scopes and who may read

    def scopes(self, http) -> list[tuple[str, bool]]:
        """One scope per declared root, never public."""
        return [(f"root:{r}", False) for r in sorted(self.roots)]  # never public; no call needed

    def _ancestors(self, http, obj: dict) -> Iterator[str]:
        """Page ids above `obj`, nearest first, by `parent` links. A 404 ends it (see the module
        docstring); a page id is given before it is fetched."""
        cur = obj
        for _ in range(MAX_CLIMB):
            p = cur.get("parent")
            ref = _parent_ref(p if isinstance(p, dict) else {})
            if ref is None or ref[0] is None:
                return  # the workspace, or a kind of parent not known: nothing declared above
            nid, path = ref
            if path == "pages":
                yield nid
            try:
                cur = self._get(http, f"/{path}/{nid}")
            except NotFound:
                return
        raise SyncError("too_deep")

    def _expand(self, ps: frozenset[str]) -> frozenset[str]:
        """Readers with each group replaced by its users (for the intersection of a nested root)."""
        out = set()
        for p in ps:
            m = conn.PRINCIPAL_RE.fullmatch(p)
            if m and m[2] == "g":
                out |= {conn.principal(self.cid, "u", u) for u in self.groups.get(m[3], ())}
            else:
                out.add(p)
        return frozenset(out)

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The readers declared for the root, intersected with those of any root above it."""
        m = SCOPE_RE.fullmatch(scope)
        if not m or m[1] not in self.roots:
            raise NotFound
        obj = self._get(http, f"/pages/{m[1]}")
        if _trashed(obj):
            raise NotFound
        chain = [m[1], *(a for a in self._ancestors(http, obj) if a in self.roots)]
        if len(chain) == 1:
            readers = self.roots[m[1]]
        else:
            readers = frozenset.intersection(*(self._expand(self.roots[r]) for r in chain))
        digest = digest_of(*chain, *sorted(readers))
        return conn.acl_unless_unchanged(scope, readers, etag, digest)

    def members(self, http) -> list[tuple[str, str]]:
        """The groups the admin declared, flat: (group, user) pairs."""
        return [(g, u) for g, users in sorted(self.groups.items()) for u in users]

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One walk step per call. The cursor keeps the unfinished stack of the root being walked,
        so a turn that ends mid-tree resumes where it stopped."""
        if limit < BUDGET_NEED:
            raise Stop("budget")
        order = sorted(self.roots)
        if not order:
            return [], None, False
        st = _cursor(cursor, self.roots)
        i = st["i"] if 0 <= st["i"] < len(order) else 0
        root = order[i]
        if st["r"] != root or not st["q"]:  # a fresh walk of this root
            st.update(r=root, q=[["p", root, 0]], m="", n=0)
        since = st["s"].get(root, "")
        scope = f"root:{root}"
        entry = st["q"].pop()
        out: list[conn.Change] = []
        try:
            pages, todo = self._visit(
                http, entry, lambda o: not since or _t(o.get("last_edited_time")) >= since
            )
        except NotFound:  # a page that answers 404 is gone, whatever the reason
            pages, todo = [], []
            if entry[0] == "p":
                out.append(conn.Change(f"page:{entry[1]}", scope, deleted=True))
        out += self._page_changes(pages, st, scope, since)
        if st["n"] < MAX_PAGES:
            st["q"].extend(reversed(todo))
        more = True
        if not st["q"]:  # this root is walked: its next walk starts from the newest edit seen
            st["s"][root] = st["m"] or since
            st["r"] = ""
            more = i + 1 < len(order)
            st["i"] = (i + 1) % len(order)
        return out, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _page_changes(self, pages: list, st: dict, scope: str, since: str) -> list[conn.Change]:
        """The changes of the pages one walk step fetched; counts them, tracks the newest edit."""
        out: list[conn.Change] = []
        for pid, obj in pages:
            key, edited = f"page:{pid}", _t(obj.get("last_edited_time"))
            st["n"] += 1
            st["m"] = max(st["m"], edited)
            if _trashed(obj):
                out.append(conn.Change(key, scope, deleted=True))
            elif not since or not edited or edited >= since:
                self._pages[key] = (scope, obj)
                out.append(conn.Change(key, scope, updated=obj.get("last_edited_time") or ""))
        return out

    # -- one item

    def _owner(self, http, obj: dict) -> str | None:
        """The nearest declared root of a page: itself, or the first declared page above it."""
        if (pid := _hex(obj.get("id"))) in self.roots:
            return pid
        return next((a for a in self._ancestors(http, obj) if a in self.roots), None)

    def text(self, http, key: str) -> conn.ItemText | None:
        """The page's text, or None when it is gone or trashed."""
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        if key in self._pages:
            scope, obj = self._pages[key]
        else:
            try:
                obj = self._get(http, f"/pages/{m[1]}")
            except NotFound:
                return None
            owner = None if _trashed(obj) else self._owner(http, obj)
            if owner is None:
                return None  # trashed, or under no declared root: not mirrored
            scope = f"root:{owner}"
        if _trashed(obj):
            return None
        if (body := self._lines.pop(key, None)) is None:
            lines: list[str] = []
            self._scan(http, m[1], lines)
            body = "\n".join(lines)
        return conn.ItemText(
            key,
            scope,
            "page",
            _title(obj),
            body,
            obj.get("url"),
            "",
            "member",
            obj.get("last_edited_time"),
        )

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every page key below the root (not below a nested declared root), or an error: a listing
        that does not finish deletes nothing. A page that vanishes mid-walk is not listed."""
        m = SCOPE_RE.fullmatch(scope)
        if not m or m[1] not in self.roots:
            raise NotFound
        found = self._collect_pages(http, m[1])
        for pid, obj in found.items():
            self._pages[f"page:{pid}"] = (scope, obj)
        return sorted(f"page:{p}" for p in found)

    def _collect_pages(self, http, root: str) -> dict[str, dict]:
        """Every live page below the root, by id; a page that vanishes mid-walk is skipped, but
        the root itself vanishing raises."""
        stack: list[list] = [["p", root, 0]]
        found: dict[str, dict] = {}
        first = True
        while stack:
            try:
                pages, todo = self._visit(http, stack.pop(), lambda o: False)
            except NotFound:
                if first:
                    raise
                continue
            first = False
            for pid, obj in pages:
                if pid not in found and not _trashed(obj):
                    found[pid] = obj
            if len(found) < MAX_PAGES:
                stack.extend(reversed(todo))
        return found

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Person users with an email, for the identity mapping."""
        out = []
        for u in self._list(http, "/users"):
            person = u.get("person")
            if (
                u.get("type") == "person"
                and isinstance(person, dict)
                and (i := _user(u.get("id")))
                and isinstance(person.get("email"), str)
            ):
                out.append((i, "email", person["email"]))
        return out


conn.register("notion", check, make, defaults={"reconcile_every_minutes": 60}, email_verified=False)
