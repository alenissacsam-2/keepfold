"""The Outlook mail connector: the Inbox and Sent Items of the mailboxes an admin lists,
read as an Entra app with a certificate through the Graph helper (`conn_graph.Graph`), mirrored
under narrow rules and failing closed.

Vendor docs this follows (read 10 Dec 2026, read only):
- message delta (`@removed` is a delete or a move out of the folder; the delta link is the cursor):
  https://learn.microsoft.com/en-us/graph/api/message-delta?view=graph-rest-1.0
- immutable ids (`Prefer: IdType="ImmutableId"`; stable across folder moves in one mailbox):
  https://learn.microsoft.com/en-us/graph/outlook-immutable-id
- text bodies (`Prefer: outlook.body-content-type="text"`):
  https://learn.microsoft.com/en-us/graph/api/message-get?view=graph-rest-1.0
- scoping `Mail.Read` to chosen mailboxes (RBAC for Applications in Exchange):
  https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac
- throttling (429 with `Retry-After`; the framework already handles it):
  https://learn.microsoft.com/en-us/graph/throttling

What it mirrors: one item per message in the Inbox or Sent Items folder of a listed mailbox, key
`msg:<mailbox id>:<immutable message id>`, one scope per mailbox, `mbox:<mailbox id>` (the mailbox's
Entra object id). Attachments, other folders, drafts and conversation grouping are left out.

Config (`mailboxes` is required, an admin lists every mailbox; nothing else is ever read):
- a string `"<Entra object id>"` is a user mailbox;
- an object `{"id": "<object id>", "readers_group": "<Entra group id>"}` is a shared mailbox (it
  has no owner who signs in). Without `readers_group` the config is refused (a shared mailbox
  nobody was declared for would be readable by nobody, which is surely a mistake);
- `rbac_confirmed: true` is required. `Mail.Read` is tenant-wide until the admin scopes it with
  RBAC for Applications in Exchange (T26) and removes the Entra-level consent. This module cannot
  check that, so the admin states it, and the stored config is the record of it.

Who may read a mailbox (narrower than Exchange, never wider):
- a user mailbox: its owner, `u:<object id>`, and only while the owner is an enabled Member of the
  tenant. FullAccess holders and delegates are NOT mirrored: Graph cannot list them, only Exchange
  PowerShell can, and Keepfold does not run that;
- a shared mailbox: `g:<readers_group>`, its members through the X1 `members` hook
  (`transitiveMembers`, flat). Revoke: a person removed from the group loses read at the next
  members refresh; the closure that no refresh confirms for `stale_after` is emptied by the
  framework;
- a mailbox removed from the config is no longer listed, so its scope goes and its items are
  deleted at the next scope pass; a mailbox deleted upstream (404) goes the same way;
- `public` is never set; anything unreadable or unknown grants nobody.

Sync: `changes` walks one (mailbox, folder) delta at a time; the cursor is JSON and holds each
folder's delta link (a 410 restarts that folder from a full listing). `@removed` deletes. Reconcile
`keys` is a fresh full delta of both folders, whole or an error. A message moved between the two
folders is deleted by one folder's `@removed` and listed by the other's page; if the removal lands
last, the next reconcile restores it. With `max_age_days` set, the delta asks only for mail
received since then (`$filter=receivedDateTime ge ...`).

Permissions the app needs: Mail.Read (scoped by RBAC), User.Read.All, GroupMember.Read.All and
Domain.Read.All. Identities: `Graph.identities` (enabled Members with a verified-domain address).
Mail is untrusted text: origin is always `external` (the sender header can be forged), and the
store cleans and caps it. Every upstream string is untrusted and every refusal is a reason word."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from urllib.parse import quote

from keepfold_business import conn, conn_graph, conn_text
from keepfold_business.conn_answer import digest_of, json_object, load_cursor, rows_of
from keepfold_business.conn_graph import Graph
from keepfold_business.conn_sync import NotFound, SyncError

FOLDERS = ("inbox", "sentitems")  # well-known folder names: the only two ever requested
MAX_BOXES = 50
MAX_PAGES = 1000  # a delta listing longer than this is an error, never a silent cut
PAGE_SIZE = 50  # odata.maxpagesize
_G = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
SCOPE_RE = re.compile(rf"mbox:({_G})")
KEY_RE = re.compile(rf"msg:({_G}):([A-Za-z0-9_=-]{{1,200}})")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
OWN = conn_graph.KEYS - {"sharepoint_host"} | {"mailboxes", "rbac_confirmed"}
# a message keeps its id when it moves inside a mailbox, and the body comes as text
PREFER = 'IdType="ImmutableId", outlook.body-content-type="text"'
MSG_FIELDS = "id,subject,body,from,receivedDateTime,sentDateTime,webLink,isDraft"


# ---- config --------------------------------------------------------------------------------------


def _id(v, what: str) -> str:
    if not isinstance(v, str) or not conn_graph.GUID_RE.fullmatch(v):
        raise ValueError(f"{what} must be an Entra object id")
    return v.lower()


def check(rest: dict) -> dict:
    """The helper's keys, `rbac_confirmed: true` and `mailboxes`: user mailbox ids, and shared
    mailboxes as `{"id", "readers_group"}` (one without `readers_group` is refused)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_graph.check(
        {k: v for k, v in rest.items() if k not in ("mailboxes", "rbac_confirmed")}
    )
    if rest.get("rbac_confirmed") is not True:
        raise ValueError(
            "rbac_confirmed must be true: the app's Mail.Read has to be scoped to "
            "these mailboxes with RBAC for Applications in Exchange"
        )
    out["rbac_confirmed"] = True
    out["mailboxes"] = _check_mailboxes(rest.get("mailboxes"))
    return out


def _check_mailboxes(boxes) -> list:
    """The mailboxes, each a user id or a shared `{id, readers_group}`, with none listed twice."""
    if not isinstance(boxes, list) or not 1 <= len(boxes) <= MAX_BOXES:
        raise ValueError(f"mailboxes is a list of 1 to {MAX_BOXES} mailboxes")
    seen: dict[str, object] = {}
    for b in boxes:
        if isinstance(b, dict):
            if "readers_group" not in b:
                raise ValueError("a shared mailbox needs readers_group")
            if set(b) != {"id", "readers_group"}:
                raise ValueError("a shared mailbox is {id, readers_group}")
            entry: object = {
                "id": _id(b["id"], "a mailbox id"),
                "readers_group": _id(b["readers_group"], "readers_group"),
            }
            oid = entry["id"]  # type: ignore[index]
        else:
            entry = oid = _id(b, "a mailbox id")
        if seen.setdefault(oid, entry) != entry:  # one mailbox, two meanings: refused
            raise ValueError("a mailbox is listed twice")
    return list(seen.values())


def make(cfg: dict) -> Outlook:
    """The connector for a checked config."""
    return Outlook(cfg)


# ---- keys, small parsers -------------------------------------------------------------------------


def scope_of(oid: str) -> str:
    """The scope of a mailbox, by its Entra object id."""
    return f"mbox:{oid}"


def msg_key(oid: str, mid) -> str | None:
    """`msg:<mailbox id>:<message id>`, or None for an id this module does not mirror."""
    k = f"msg:{oid}:{mid}" if isinstance(mid, str) else ""
    return k if KEY_RE.fullmatch(k) and conn.KEY_RE.fullmatch(k) else None


def _parse(key) -> tuple[str, str] | None:
    m = KEY_RE.fullmatch(key) if isinstance(key, str) else None
    return (m[1], m[2]) if m else None


def _stamp(s) -> str:
    return s if isinstance(s, str) and TIME_RE.fullmatch(s) else ""


BLOCK_TAGS = frozenset({"p", "br", "li", "div", "h1", "h2", "h3", "tr"})  # a line break at each


def _cursor(raw) -> dict:
    d = load_cursor(raw)

    def s(k):
        return d[k] if isinstance(d.get(k), str) else ""

    return {
        "t": {k: v for k, v in d["t"].items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(d.get("t"), dict)
        else {},
        "d": [x for x in d["d"] if isinstance(x, str)] if isinstance(d.get("d"), list) else [],
        "c": s("c"),
        "u": s("u"),
        "o": d["o"] if isinstance(d.get("o"), int) and d["o"] >= 0 else 0,
        "f": 1 if d.get("f") == 1 else 0,
    }


def _dump(st: dict) -> str:
    return json.dumps(st, separators=(",", ":"), sort_keys=True)


# ---- the connector -------------------------------------------------------------------------------


class Outlook(conn_graph.GraphHooks):
    """The Outlook connector: one scope per listed mailbox, one item per message."""

    kind = "outlook"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.g = Graph(cfg)
        # mailbox id -> the readers group of a shared mailbox, None for a user mailbox
        self.boxes: dict[str, str | None] = {
            (b["id"] if isinstance(b, dict) else b): (
                b["readers_group"] if isinstance(b, dict) else None
            )
            for b in cfg["mailboxes"]
        }
        self.max_age = cfg.get("max_age_days")
        self._users: dict[str, dict] = {}  # this turn's mailbox owners
        self._pg: tuple[str, list, str | None, str | None] | None = None  # the last delta page

    def _get(self, http, url: str):
        return self.g.get(http, url, headers={"Prefer": PREFER})

    # -- the mailboxes

    def _user(self, http, oid: str) -> dict:
        """The mailbox's own user object, once per turn. A 404 is the framework's "gone"."""
        if oid not in self._users:
            d = json_object(
                self.g.get(http, f"{self.g.base}/users/{oid}?$select=id,userType,accountEnabled")[2]
            )
            if conn_graph._ok_id(d.get("id")) != oid:
                raise SyncError("bad_answer")
            self._users[oid] = d
        return self._users[oid]

    def scopes(self, http) -> list[tuple[str, bool]]:
        """The listed mailboxes that exist. A mailbox deleted upstream is left out (its items then
        leave with this complete listing); any other failure raises."""
        out = []
        for oid in sorted(self.boxes):
            try:
                self._user(http, oid)
            except NotFound:
                continue
            out.append((scope_of(oid), False))
        return out

    # -- who may read

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The mailbox's owner (an enabled member), or the group that owns it."""
        m = SCOPE_RE.fullmatch(scope) if isinstance(scope, str) else None
        if m is None or m[1] not in self.boxes:
            raise NotFound  # not a mailbox of this config: gone, its items are deleted
        oid, group = m[1], self.boxes[m[1]]
        u = self._user(http, oid)
        if group is not None:
            readers = {conn.principal(self.cid, "g", group)}
        elif u.get("userType") == "Member" and u.get("accountEnabled") is True:
            readers = {conn.principal(self.cid, "u", oid)}
        else:  # a guest, a disabled owner or a shape we do not know: nobody
            readers = set()
        return conn.acl_unless_unchanged(scope, readers, etag, digest_of(*sorted(readers)))

    def members(self, http) -> list[tuple[str, str]]:
        """X1: the flat closure of the readers groups of the shared mailboxes (whole or raise)."""
        return self.g.members(http, sorted({g for g in self.boxes.values() if g}))

    # -- delta

    def _units(self) -> list[str]:
        return [f"{o}/{f}" for o in sorted(self.boxes) for f in FOLDERS]

    def _base(self, unit: str) -> str:
        oid, folder = unit.split("/")
        return f"{self.g.base}/users/{oid}/mailFolders/{folder}/messages/delta"

    def _start(self, unit: str) -> str:
        q = "$select=id,receivedDateTime,sentDateTime"
        if self.max_age:
            since = (conn_graph._utcnow() - timedelta(days=self.max_age)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            q += "&$filter=" + quote(f"receivedDateTime ge {since}")
        return f"{self._base(unit)}?{q}"

    def _page(self, http, url: str):
        if self._pg and self._pg[0] == url:
            return self._pg[1:]
        d = json_object(
            self.g.get(http, url, headers={"Prefer": f"{PREFER}, odata.maxpagesize={PAGE_SIZE}"})[2]
        )
        rows = rows_of(d, "value")
        link = self.g._link
        got = (rows, link(d.get("@odata.nextLink")), link(d.get("@odata.deltaLink")))
        self._pg = (url, *got)
        return got

    def _listing(self, http, unit: str) -> set[str]:
        """Every message key of one folder from a full delta listing, or an error (never a part)."""
        oid = unit.split("/")[0]
        url: str | None = self._start(unit)
        seen: set[str] = set()
        out: set[str] = set()
        dl = None
        while url:
            if url in seen or len(seen) >= MAX_PAGES:
                raise SyncError("loop" if url in seen else "too_many_pages")
            first = not seen
            seen.add(url)
            try:
                rows, url, dl = self._page(http, url)
            except NotFound:  # only the first page says "the mailbox or folder is gone"
                if first:
                    raise
                raise SyncError("listing_lost") from None
            out |= {k for it in rows if "@removed" not in it and (k := msg_key(oid, it.get("id")))}
        if dl is None:
            raise SyncError("bad_answer")
        return out

    def changes(self, http, cursor: str | None, limit: int):
        """One piece of one folder's delta per call. The cursor is JSON: `t` the delta link of each
        folder done, `d` the folders done this round, `c` and `u` the folder and the page now read
        (`f` = that page starts a full listing), `o` how many of that page's items were handed
        out. A 410 on a stored link restarts the folder from a full listing."""
        st, units = _cursor(cursor), self._units()
        st["t"] = {u: x for u, x in st["t"].items() if u in units}
        st["d"] = [u for u in st["d"] if u in units]
        cur = st["c"] if st["c"] in units else ""
        if not cur:
            todo = [u for u in units if u not in st["d"]]
            if not todo:  # a round is over: the next call starts a new one
                st["d"], st["c"], st["u"], st["o"], st["f"] = [], "", "", 0, 0
                return [], _dump(st), False
            cur = todo[0]
            self._begin_folder(st, cur)
        try:
            rows, nxt, dl = self._page(http, st["u"])
        except NotFound:
            self._folder_missing(st, cur)
            return [], _dump(st), True
        oid, chunk = cur.split("/")[0], rows[st["o"] : st["o"] + limit]
        out = [ch for it in chunk if (ch := self._change(oid, it))]
        st["o"] += len(chunk)
        if st["o"] >= len(rows):
            st["o"] = 0
            self._next_page(st, cur, nxt, dl)
        return out, _dump(st), True

    def _begin_folder(self, st: dict, cur: str) -> None:
        """Start reading a folder: from its stored delta link, else from a full listing."""
        link = st["t"].get(cur, "")
        if not link.startswith(self._base(cur)):  # none, or one for another folder
            st["t"].pop(cur, None)
            link = ""
        st["c"], st["u"], st["o"], st["f"] = cur, link or self._start(cur), 0, int(not link)

    def _folder_missing(self, st: dict, cur: str) -> None:
        """The page answered 404: the folder is gone, or its stored link is stale (410)."""
        if st["f"]:  # the mailbox or folder is gone: nothing to read, nothing mirrored
            st["d"].append(cur)
            st["c"], st["u"], st["o"] = "", "", 0
        else:  # a stale link (410): a full listing of this folder
            st["t"].pop(cur, None)
            st["u"], st["o"], st["f"] = self._start(cur), 0, 1

    @staticmethod
    def _next_page(st: dict, cur: str, nxt: str | None, dl: str | None) -> None:
        """A page is fully handed out: go on to the next, or finish the folder (its delta link)."""
        if nxt:
            st["u"], st["f"] = nxt, 0
        elif dl:
            st["t"][cur] = dl
            st["d"].append(cur)
            st["c"], st["u"], st["f"] = "", "", 0
        else:
            raise SyncError("bad_answer")

    @staticmethod
    def _change(oid: str, it: dict) -> conn.Change | None:
        if (key := msg_key(oid, it.get("id"))) is None:
            return None
        if "@removed" in it:  # a delete, or a move out of the folder
            return conn.Change(key, "", deleted=True)
        return conn.Change(
            key, scope_of(oid), updated=_stamp(it.get("receivedDateTime") or it.get("sentDateTime"))
        )

    # -- one message

    def text(self, http, key: str) -> conn.ItemText | None:
        """The message's text, or None when it is gone or not in a listed mailbox."""
        parsed = _parse(key)
        if parsed is None or parsed[0] not in self.boxes:
            return None
        oid, mid = parsed
        d = json_object(
            self._get(http, f"{self.g.base}/users/{oid}/messages/{mid}?$select={MSG_FIELDS}")[2]
        )  # a 404 is the framework's "gone"
        if d.get("isDraft") is not False:  # a draft, or a shape we do not know
            return None
        body = d.get("body") if isinstance(d.get("body"), dict) else {}
        raw = body.get("content") if isinstance(body.get("content"), str) else ""
        text = raw if body.get("contentType") == "text" else conn_text.html_to_text(raw, BLOCK_TAGS)
        who = (d.get("from") or {}).get("emailAddress") if isinstance(d.get("from"), dict) else None
        who = who if isinstance(who, dict) else {}
        return conn.ItemText(
            key,
            scope_of(oid),
            "mail",
            d.get("subject"),
            text,
            d.get("webLink"),
            who.get("name") or who.get("address"),
            "external",
            _stamp(d.get("receivedDateTime") or d.get("sentDateTime")),
        )

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every message key of the mailbox's two folders, whole or an error. A 404 is the
        framework's "scope gone"."""
        m = SCOPE_RE.fullmatch(scope) if isinstance(scope, str) else None
        if m is None or m[1] not in self.boxes:
            raise NotFound
        self._pg = None  # a fresh listing, never a page cached by `changes`
        out: set[str] = set()
        for f in FOLDERS:
            out |= self._listing(http, f"{m[1]}/{f}")
        return sorted(out)


conn.register("outlook", check, make)
