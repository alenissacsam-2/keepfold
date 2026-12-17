"""The SharePoint connector: the document libraries of the sites an admin lists, read as an
Entra app with a certificate through the Graph helper (`conn_graph.Graph`), mirrored under
SharePoint's own sharing rules, failing closed.

What it mirrors: one item per file in a library (`.docx`, `.xlsx`, `.pptx` through `conn_text`,
`.txt`, `.md`, `.markdown`, `.csv`) and per site page (`.aspx`, its text web parts). A PDF, an image
or a folder is left out. Personal OneDrives are out of 1.0 (L1): only the sites in `sites`
(`<sharepoint host>:/sites/<name>`) are read. Scope and item key are one string,
`item:<drive id>:<item id>`; a SharePoint drive id starts with `b!` and `!` is not allowed in a key,
so the key holds `.` for it (base64url never uses a dot, so the mapping reverses exactly).

Who may read an item: `GET /drives/{d}/items/{i}/permissions` (direct and inherited together). A
permission counts only with a role that reads (`read`, `write`, `owner` or the `sp.` roles that
include read), then:
- `grantedToV2.user` (an Entra id): `u:<oid>`; `.group` (an Entra or Microsoft 365 group):
  `g:<oid>`, its members come through the X1 `members` hook (`transitiveMembers`, flat);
- `.siteGroup`: expanded through SharePoint REST (`/_api/web/sitegroups/getbyid(<id>)/users`, the
  SharePoint token): a user login `i:0#.f|membership|<upn>` becomes `u:<oid>` through the user
  snapshot, a tenant or federated group claim becomes `g:<oid>`, anything else grants nothing. The
  expansion is made again at every ACL pass, even on a 304 of the permission list, so a person
  removed from a site group loses read. A failed expansion raises: the last good ACL stands;
- a sharing link counts only with `scope=users` (its `grantedToIdentitiesV2`); `organization` and
  `anonymous` grant nobody, nor does "Everyone" or "Everyone except external users" (L2), nor a
  guest. `public` is never set. Narrower than SharePoint, never wider (T23).

Group ids reach `Graph.members(http, group_ids)` from the ACLs this module has read: the groups its
ACL rows name, kept in memory per scope. Until the first ACL pass has run (a restart too) `members`
raises, so the old closure stands rather than a partial one replacing it.

Sync: `scopes` is a full delta listing of every configured drive (complete or an error). `changes`
walks one drive's delta at a time (cursor = the delta link of each drive, a 410 restarts that drive
from a full listing); a `deleted` facet deletes the item. Permission changes are not taken from the
delta (that needs `Sites.FullControl.All`): the ACL pass re-reads them with `If-None-Match`. The
reconcile `keys` of a scope is one GET of its item. File bytes come from the item's
pre-authenticated download URL through `Graph.download` only (no auth header, T25); that URL is
never logged, stored or put in an error.

Permissions the app needs: Sites.Read.All, Files.Read.All, GroupMember.Read.All, User.Read.All and
Domain.Read.All, never Sites.FullControl.All. Identities: `Graph.identities` (enabled Members with a
verified-domain address; a guest never maps). Every upstream string is untrusted."""

from __future__ import annotations

import json
import re
from urllib.parse import quote

from keepfold_business import conn, conn_graph, conn_text
from keepfold_business.conn_answer import digest_of, json_object, load_cursor, rows_of
from keepfold_business.conn_graph import GUID_RE, Graph
from keepfold_business.conn_sync import NotFound, SyncError

MAX_PAGES = 1000  # a delta listing longer than this is an error, never a silent cut
MAX_FILE = 4_000_000  # bytes: under the framework's 4 MB answer cap
MAX_SITES = 20
MAX_REST_PAGES = 100
ITEM_DEFAULT_MAX = 3000  # a permission read costs 5 SharePoint units
SITE_RE = re.compile(r"([A-Za-z0-9.-]{1,253}):/sites/([A-Za-z0-9._~-]{1,128})")
SITE_ID_RE = re.compile(r"[A-Za-z0-9.-]{1,253},[0-9A-Fa-f-]{36},[0-9A-Fa-f-]{36}")
DRIVE_RE = re.compile(r"b![A-Za-z0-9_-]{1,200}")
KEY_RE = re.compile(r"item:(b\.[A-Za-z0-9_-]{1,200}):([A-Za-z0-9_-]{1,100})")
ITEM_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
GROUP_ID_RE = re.compile(r"\d{1,10}")
TEXT_EXT = (".txt", ".md", ".markdown", ".csv")
OFFICE_EXT = (".docx", ".xlsx", ".pptx")
PAGE_EXT = ".aspx"
# a permission without one of these roles grants nothing (`sp.limited access` is a way through a
# folder, not a right to read)
READ_ROLES = {
    "read",
    "write",
    "owner",
    "sp.read",
    "sp.contribute",
    "sp.edit",
    "sp.design",
    "sp.full control",
}
OWN = conn_graph.KEYS | {"sites"}
ITEM_FIELDS = (
    "id,name,size,webUrl,lastModifiedDateTime,lastModifiedBy,file,folder,deleted,"
    "sharepointIds,@microsoft.graph.downloadUrl"
)

_EMPTY: set[str] = set()  # connectors whose last complete listing had no file at all
# (cid, scope) -> (the permission list's HTTP etag or None, its claims, the group ids its readers
# hold): in memory only; it feeds `members` and the `If-None-Match` of the next read
_PERMS: dict[tuple[str, str], tuple[str | None, frozenset, frozenset]] = {}


# ---- config --------------------------------------------------------------------------------------


def check(rest: dict) -> dict:
    """The helper's keys (tenant, client id, thumbprint, hosts) and `sites`, a list of
    `<sharepoint host>:/sites/<name>` on the tenant's own SharePoint host."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_graph.check({k: v for k, v in rest.items() if k != "sites"}, sharepoint=True)
    sites = rest.get("sites")
    if not isinstance(sites, list) or not 1 <= len(sites) <= MAX_SITES:
        raise ValueError(f"sites is a list of 1 to {MAX_SITES} entries like host:/sites/name")
    seen: list[str] = []
    for s in sites:
        m = SITE_RE.fullmatch(s) if isinstance(s, str) else None
        if not m or m[1].lower() != out["sharepoint_host"]:
            raise ValueError("each site is <the sharepoint_host>:/sites/<name>")
        if (n := f"{m[1].lower()}:/sites/{m[2]}") not in seen:
            seen.append(n)
    out["sites"] = seen
    return out


def make(cfg: dict) -> SharePoint:
    """The connector for a checked config."""
    return SharePoint(cfg)


# ---- keys, small parsers -------------------------------------------------------------------------


def item_key(drive: str, item: str) -> str | None:
    """`item:<drive id with ! as .>:<item id>`, or None for an id this module does not mirror."""
    if not DRIVE_RE.fullmatch(drive or "") or not ITEM_RE.fullmatch(item or ""):
        return None
    k = f"item:{drive.replace('!', '.')}:{item}"
    return k if conn.KEY_RE.fullmatch(k) and KEY_RE.fullmatch(k) else None


def _parse(key: str) -> tuple[str, str] | None:
    m = KEY_RE.fullmatch(key) if isinstance(key, str) else None
    return ("b!" + m[1][2:], m[2]) if m else None


def _enc(drive: str) -> str:
    return quote(drive, safe="!")


def _guid(v) -> str | None:
    return v.lower() if isinstance(v, str) and GUID_RE.fullmatch(v) else None


def _ext(name) -> str:
    n = name.lower() if isinstance(name, str) else ""
    return n[n.rfind(".") :] if "." in n else ""


def _mirrored(name) -> bool:
    return _ext(name) in (*TEXT_EXT, *OFFICE_EXT, PAGE_EXT)


def _stamp(s) -> str:
    return s if isinstance(s, str) and TIME_RE.fullmatch(s) else ""


BLOCK_TAGS = frozenset(
    {"p", "br", "li", "div", "h1", "h2", "h3", "h4", "tr"}
)  # a line break at each


def _is_mirrorable_file(it: dict) -> bool:
    """Is this item answer a live file of a kind this module mirrors, small enough to read?"""
    name, size = it.get("name"), it.get("size")
    return not (
        "deleted" in it
        or not isinstance(it.get("file"), dict)
        or not _mirrored(name)
        or not isinstance(size, int)
        or isinstance(size, bool)
        or size > MAX_FILE
    )


def _granted(s: dict) -> set[tuple[str, str]]:
    """What one granted-to identity set names: users, groups and a SharePoint site group."""
    out: set[tuple[str, str]] = set()
    for facet, tag in (("user", "u"), ("group", "g")):
        f = s.get(facet)
        if isinstance(f, dict) and (i := _guid(f.get("id"))):
            out.add((tag, i))  # an id that is no GUID ("Everyone" claims) is skipped
    sg = s.get("siteGroup")
    if isinstance(sg, dict) and isinstance(sg.get("id"), str) and GROUP_ID_RE.fullmatch(sg["id"]):
        out.add(("sg", sg["id"]))
    return out


def _login_claim(login: str) -> tuple[str, str] | None:
    """`("u", email)` for a membership claim, `("g", GUID)` for a tenant or federated group claim,
    else None (a `_o` owners suffix is no GUID: nobody)."""
    claim = login.rsplit("|", 2)
    if len(claim) != 3:
        return None
    if claim[0] == "i:0#.f" and claim[1] == "membership":
        return "u", claim[2]
    kinds = (("c:0t.c", "tenant"), ("c:0o.c", "federateddirectoryclaimprovider"))
    if (claim[0], claim[1]) in kinds and (gid := _guid(claim[2])):
        return "g", gid
    return None


def _web_parts(node, out: list[str], depth: int = 0) -> None:
    """The `innerHtml` of every text web part of a canvas layout (any nesting, depth-limited)."""
    if depth > 12:
        return
    if isinstance(node, dict):
        if node.get("@odata.type") == "#microsoft.graph.textWebPart":
            out.append(
                conn_text.html_to_text(
                    node["innerHtml"] if isinstance(node.get("innerHtml"), str) else "", BLOCK_TAGS
                )
            )
        for v in node.values():
            _web_parts(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _web_parts(v, out, depth + 1)


def _cursor(raw) -> dict:
    d = load_cursor(raw)
    return {
        "t": {
            k: v for k, v in (d.get("t") or {}).items() if isinstance(k, str) and isinstance(v, str)
        }
        if isinstance(d.get("t"), dict)
        else {},
        "d": [x for x in d.get("d") or [] if isinstance(x, str)]
        if isinstance(d.get("d"), list)
        else [],
        "c": d["c"] if isinstance(d.get("c"), str) else "",
        "u": d["u"] if isinstance(d.get("u"), str) else "",
        "o": d["o"] if isinstance(d.get("o"), int) and d["o"] >= 0 else 0,
    }


# ---- the connector -------------------------------------------------------------------------------


class SharePoint(conn_graph.GraphHooks):
    """The SharePoint connector: one scope per file of the listed document libraries."""

    kind = "sharepoint"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.g = Graph(cfg)
        self.sites: list[str] = cfg["sites"]
        self._lay: dict[str, tuple[str, str]] | None = None  # drive id -> (site id, web URL)
        self._page: tuple[str, list, str | None, str | None] | None = None  # the last delta page
        self._sg: dict[tuple[str, str], tuple[frozenset, frozenset]] = {}  # site groups, this turn

    # -- the libraries

    def _layout(self, http) -> dict[str, tuple[str, str]]:
        """Every document library (drive) of the configured sites. A site that is gone has none (its
        items then leave with the next complete listing); any other failure raises."""
        if self._lay is None:
            lay: dict[str, tuple[str, str]] = {}
            for entry in self.sites:
                lay.update(self._site_drives(http, entry))
            self._lay = lay
        return self._lay

    def _site_drives(self, http, entry: str) -> dict[str, tuple[str, str]]:
        """The document libraries of one configured site (`host:path`), by drive id; none when the
        site is gone."""
        host, _, path = entry.partition(":")
        try:
            site = json_object(self.g.get(http, f"{self.g.base}/sites/{host}:{path}?$select=id")[2])
        except NotFound:
            return {}
        sid = site.get("id")
        if not isinstance(sid, str) or not SITE_ID_RE.fullmatch(sid):
            raise SyncError("bad_answer")
        out: dict[str, tuple[str, str]] = {}
        for dr in self.g.pages(
            http, f"{self.g.base}/sites/{sid}/drives?$select=id,name,driveType", gone_ok=True
        ):
            did = dr.get("id")
            if (
                dr.get("driveType") == "documentLibrary"
                and isinstance(did, str)
                and DRIVE_RE.fullmatch(did)
            ):
                out[did] = (sid, f"https://{host}{path}")
        return out

    def _walk(self, http, drive: str) -> tuple[list[dict], str]:
        """Every item of a drive's full delta listing and its delta link, or an error."""
        url: str | None = f"{self.g.base}/drives/{_enc(drive)}/root/delta"
        seen: set[str] = set()
        out: list[dict] = []
        dl = None
        while url:
            if url in seen or len(seen) >= MAX_PAGES:
                raise SyncError("loop" if url in seen else "too_many_pages")
            first = not seen
            seen.add(url)
            try:
                items, url, dl = self.g.page(http, url)
            except NotFound:  # only the first page says "the library is gone"
                if first:
                    raise
                raise SyncError("listing_lost") from None
            out += items
        if dl is None:
            raise SyncError("bad_answer")
        return out, dl

    @staticmethod
    def _entry(drive: str, it: dict) -> str | None:
        """The key of a file this module mirrors, else None (a folder, a PDF, a deleted item)."""
        if "deleted" in it or not isinstance(it.get("file"), dict) or not _mirrored(it.get("name")):
            return None
        iid = it.get("id")
        return item_key(drive, iid) if isinstance(iid, str) else None

    def scopes(self, http) -> list[tuple[str, bool]]:
        """One scope per mirrorable file, never public."""
        lay, out = self._layout(http), set()
        for d in sorted(lay):
            try:
                items, _ = self._walk(http, d)
            except NotFound:  # the library is gone: its files leave with this complete listing
                continue
            out |= {k for it in items if (k := self._entry(d, it))}
        for ck in [c for c in _PERMS if c[0] == self.cid and c[1] not in out]:
            del _PERMS[ck]  # a scope that left takes its group ids with it
        _EMPTY.discard(self.cid)
        if not out:
            _EMPTY.add(self.cid)
        return [(k, False) for k in sorted(out)]

    # -- who may read

    @staticmethod
    def _claims(p) -> set[tuple[str, str]]:
        """What one permission names, unresolved: ("u", oid), ("g", oid) or ("sg", group id)."""
        if not isinstance(p, dict):
            return set()
        roles = p.get("roles")
        if not isinstance(roles, list) or not READ_ROLES & {
            r.lower() for r in roles if isinstance(r, str)
        }:
            return set()
        link = p.get("link")
        if link is not None and not (isinstance(link, dict) and link.get("scope") == "users"):
            return set()  # organization, anonymous, or a link we cannot read: nobody
        out: set[tuple[str, str]] = set()
        many = p.get("grantedToIdentitiesV2")
        for s in [p.get("grantedToV2"), *(many if isinstance(many, list) else [])]:
            if isinstance(s, dict):
                out |= _granted(s)
        return out

    def _site_group(self, http, drive: str, gid: str) -> tuple[frozenset, frozenset]:
        """`(user oids, group oids)` of a SharePoint site group, once per turn. A group that is gone
        (404) grants nobody; any other failure raises, so no partial ACL is written."""
        web = self._layout(http).get(drive, ("", ""))[1]
        if (web, gid) in self._sg:
            return self._sg[web, gid]
        if not web:
            raise SyncError("no_site")
        try:
            users, groups = self._site_group_members(http, web, gid)
        except NotFound:
            users, groups = set(), set()
        self._sg[web, gid] = (frozenset(users), frozenset(groups))
        return self._sg[web, gid]

    def _site_group_members(self, http, web: str, gid: str) -> tuple[set[str], set[str]]:
        """The user and group oids a site group's member list names, page by page."""
        users: set[str] = set()
        groups: set[str] = set()
        snap = None
        url: str | None = f"{web}/_api/web/sitegroups/getbyid({gid})/users?$select=LoginName"
        seen: set[str] = set()
        while url:
            if url in seen or len(seen) >= MAX_REST_PAGES:
                raise SyncError("too_many_pages")
            seen.add(url)
            d = json_object(
                self.g.sp_get(http, url, headers={"Accept": "application/json;odata=nometadata"})[2]
            )
            snap = self._add_members(http, rows_of(d, "value"), users, groups, snap)
            nxt = d.get("odata.nextLink") or d.get("@odata.nextLink")
            url = nxt if isinstance(nxt, str) else None
        return users, groups

    def _add_members(self, http, rows: list[dict], users: set, groups: set, snap):
        """Add the users and groups of a page of site group members; returns the directory
        snapshot, read the first time a user claim needs it."""
        for row in rows:
            login = row.get("LoginName")
            claim = _login_claim(login) if isinstance(login, str) else None
            if claim is None:
                continue
            if claim[0] == "g":
                groups.add(claim[1])
                continue
            snap = snap or self.g.directory(http)
            if oid := snap.oid_of(claim[1]):
                users.add(oid)
        return snap

    def _readers(self, http, drive: str, claims) -> tuple[frozenset[str], frozenset[str]]:
        users: set[str] = set()
        groups: set[str] = set()
        for tag, v in sorted(claims):
            if tag == "u":
                users.add(v)
            elif tag == "g":
                groups.add(v)
            else:
                u2, g2 = self._site_group(http, drive, v)
                users |= u2
                groups |= g2
        if users:  # only an enabled Member of the tenant can be a reader: a guest never maps
            snap = self.g.directory(http)
            users = {u for u in users if (x := snap.users.get(u)) and x.member and x.enabled}
        return (
            frozenset(
                {
                    *(conn.principal(self.cid, "u", u) for u in users),
                    *(conn.principal(self.cid, "g", g) for g in groups),
                }
            ),
            frozenset(groups),
        )

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The file's readers from its sharing permissions, resolved through the directory."""
        parsed = _parse(scope)
        if parsed is None:
            raise NotFound
        drive, item = parsed
        ck = (self.cid, scope)
        hit = _PERMS.get(ck)
        status, h, raw = self.g.get(
            http,
            f"{self.g.base}/drives/{_enc(drive)}/items/{item}/permissions",
            headers={"If-None-Match": hit[0]} if hit and hit[0] else {},
        )
        if status == 304:
            if not hit:
                raise SyncError("bad_answer")
            claims, tag = hit[1], hit[0]
        else:
            d = json_object(raw)
            nxt = d.get("@odata.nextLink")
            rows = rows_of(d, "value") + (self.g.pages(http, nxt) if isinstance(nxt, str) else [])
            claims = frozenset(c for p in rows for c in self._claims(p))
            e = h.get("etag")  # a list in several pages has no one etag: it is read whole each time
            tag = e if isinstance(e, str) and len(e) < 200 and not nxt else None
        # resolved at every pass, 304 or not: a site group changes without the list changing
        readers, groups = self._readers(http, drive, claims)
        _PERMS[ck] = (tag, claims, groups)
        return conn.acl_unless_unchanged(scope, readers, etag, digest_of(*sorted(readers)))

    def members(self, http) -> list[tuple[str, str]]:
        """X1: the flat closure of the groups the ACLs read so far name (whole or raise)."""
        mine = [v for (c, _), v in _PERMS.items() if c == self.cid]
        if not mine and self.cid not in _EMPTY:  # nothing read yet (first turn, a restart): the
            raise SyncError("groups_unknown")
        return self.g.members(http, sorted({g for v in mine for g in v[2]}))

    # -- changes

    def _delta_start(self, drive: str) -> str:
        return f"{self.g.base}/drives/{_enc(drive)}/root/delta"

    def _delta_page(self, http, url: str):
        if self._page and self._page[0] == url:
            return self._page[1:]
        items, nxt, dl = self.g.page(http, url)
        self._page = (url, items, nxt, dl)
        return items, nxt, dl

    def changes(self, http, cursor: str | None, limit: int):
        """One piece of one drive's delta per call. The cursor is JSON: `t` the delta link of each
        drive done, `d` the drives done this round, `c` and `u` the drive and the page now read, `o`
        how many of that page's items were handed out. A 410 on a stored link restarts the drive
        from a full listing (what it may have missed is caught by the scope listing)."""
        st = _cursor(cursor)
        lay = self._layout(http)
        st["t"] = {d: u for d, u in st["t"].items() if d in lay}
        cur = st["c"] if st["c"] in lay else ""
        if not cur:
            todo = [d for d in sorted(lay) if d not in st["d"]]
            if not todo:  # a round is over: the next call starts a new one
                st["d"], st["c"], st["u"], st["o"] = [], "", "", 0
                return [], json.dumps(st, separators=(",", ":"), sort_keys=True), False
            cur = todo[0]
            st["c"], st["u"], st["o"] = cur, st["t"].get(cur) or self._delta_start(cur), 0
        try:
            items, nxt, dl = self._delta_page(http, st["u"])
        except NotFound:
            self._drive_missing(st, cur)
            return [], json.dumps(st, separators=(",", ":"), sort_keys=True), True
        chunk = items[st["o"] : st["o"] + limit]
        out = []
        for it in chunk:
            if ch := self._change(cur, it):
                out.append(ch)
        st["o"] += len(chunk)
        if st["o"] >= len(items):
            st["o"] = 0
            self._next_page(st, cur, nxt, dl)
        return out, json.dumps(st, separators=(",", ":"), sort_keys=True), True

    def _drive_missing(self, st: dict, cur: str) -> None:
        """The page answered 404: the library is gone, or its stored delta link is stale (410)."""
        if st["u"] == self._delta_start(cur):  # the library is gone
            st["d"].append(cur)
            st["c"], st["u"], st["o"] = "", "", 0
        else:  # a stale delta link (410): a full listing of this drive
            st["t"].pop(cur, None)
            st["u"], st["o"] = self._delta_start(cur), 0

    @staticmethod
    def _next_page(st: dict, cur: str, nxt: str | None, dl: str | None) -> None:
        """A page is fully handed out: go on to the next, or finish the drive (its delta link)."""
        if nxt:
            st["u"] = nxt
        elif dl:
            st["t"][cur] = dl
            st["d"].append(cur)
            st["c"], st["u"] = "", ""
        else:
            raise SyncError("bad_answer")

    def _change(self, drive: str, it: dict) -> conn.Change | None:
        iid = it.get("id")
        if not isinstance(iid, str) or (key := item_key(drive, iid)) is None:
            return None
        if "deleted" in it:  # a folder too: deleting a key that is not stored is a no-op
            return conn.Change(key, "", deleted=True)
        if self._entry(drive, it) is None:
            return None
        return conn.Change(key, key, updated=_stamp(it.get("lastModifiedDateTime")))

    # -- one item

    def _item(self, http, drive: str, iid: str) -> dict:
        return json_object(
            self.g.get(
                http, f"{self.g.base}/drives/{_enc(drive)}/items/{iid}?$select={ITEM_FIELDS}"
            )[2]
        )

    def text(self, http, key: str) -> conn.ItemText | None:
        """The file's text, or None when it is gone or has no text."""
        parsed = _parse(key)
        if parsed is None:
            return None
        drive, iid = parsed
        lay = self._layout(http)
        if drive not in lay:
            return None
        it = self._item(http, drive, iid)  # a 404 is the framework's "gone"
        if not _is_mirrorable_file(it):
            return None
        if _ext(it.get("name")) == PAGE_EXT:
            read = self._read_site_page(http, lay[drive][0], it)
        else:
            read = self._read_file(http, it)
        if read is None:
            return None
        body, title, kind = read
        by = (
            (it.get("lastModifiedBy") or {}).get("user")
            if isinstance(it.get("lastModifiedBy"), dict)
            else None
        )
        by = by if isinstance(by, dict) else {}
        return conn.ItemText(
            key,
            key,
            kind,
            title,
            body,
            it.get("webUrl"),
            by.get("displayName"),
            self._origin(http, by),
            _stamp(it.get("lastModifiedDateTime")),
        )

    def _read_site_page(self, http, site: str, it: dict) -> tuple[str, str, str] | None:
        """`(text, title, "page")` of an `.aspx` file that is a site page, else None."""
        ids = it.get("sharepointIds")
        pid = _guid(ids.get("listItemUniqueId")) if isinstance(ids, dict) else None
        if pid is None:
            return None
        body, title = self._site_page(http, site, pid, it["name"])
        return None if body is None else (body, title, "page")

    def _read_file(self, http, it: dict) -> tuple[str, str, str] | None:
        """`(text, name, "file")` of a text or Office file; None when it is skipped or refused."""
        name = it["name"]
        url = it.get("@microsoft.graph.downloadUrl")
        if not isinstance(url, str):
            return None
        try:
            data = self.g.download(http, url)
        except SyncError as e:
            if e.reason == "download_host":  # a host that is not ours: skipped, never fetched
                return None
            raise
        body = (
            conn_text.office(name, data)
            if _ext(name) in OFFICE_EXT
            else data.decode("utf-8", "replace")
        )
        return None if body is None else (body, name, "file")  # None: a cap, a DTD or a bad zip

    def _origin(self, http, by: dict) -> str:
        """`member` only for an enabled Member of the tenant; anyone else (a guest, an app, an
        unknown id) is `external`."""
        u = self.g.directory(http).users.get(_guid(by.get("id")) or "")
        return "member" if u and u.member and u.enabled else "external"

    def _site_page(self, http, site: str, pid: str, name: str) -> tuple[str | None, str]:
        try:
            d = json_object(
                self.g.get(
                    http,
                    f"{self.g.base}/sites/{site}/pages/{pid}/"
                    "microsoft.graph.sitePage?$expand=canvasLayout",
                )[2]
            )
        except NotFound:  # an .aspx file that is no site page
            return None, name
        parts: list[str] = []
        _web_parts(d.get("canvasLayout"), parts)
        title = d.get("title")
        return "\n".join(p for p in parts if p), title if isinstance(title, str) and title else name

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """A scope is one item: its key while it exists and is still mirrored, else nothing. A
        404 is the framework's "scope gone"."""
        parsed = _parse(scope)
        if parsed is None:
            raise NotFound
        drive, iid = parsed
        if drive not in self._layout(http):
            raise NotFound
        it = self._item(http, drive, iid)
        return [scope] if self._entry(drive, it) is not None else []


conn.register("sharepoint", check, make, defaults={"max_items": ITEM_DEFAULT_MAX})
