"""The HubSpot connector: deals and tickets of the pipelines an admin lists, with
their notes (and, when asked, calls and meetings), read through a private app token and mirrored
under what HubSpot lets each owner see, failing closed. Contacts, companies and logged emails are
never read.

Scope = key = one record: `deal:<id>`, `ticket:<id>`, `note:<id>`, `call:<id>`, `meeting:<id>`.

Who may read a record (the ACL). HubSpot's API does not say what a seat may see, so the readers are
the narrowest set the API can prove, plus what the admin declares in config:
- the record's owner: `hubspot_owner_id` resolves through `/crm/v3/owners` (not archived) to a
  `userId` that `/settings/v3/users` also lists: `u:<user id>`. An unassigned record, an archived
  owner, an owner with no `userId` and an owner the users list lacks grant nobody;
- every user with `superAdmin: true` and every id in `all_viewers`, on every record;
- with `team_view: true` (the admin's statement that every primary member of a team has team view
  or wider), the owner's PRIMARY team as `g:<team id>`. Its members are the team's primary
  `userIds` (X1, `members`); secondary members and parent teams grant nobody. An owner's team that
  the teams answer lacks is an error, never a grant;
- `deny_users`: those users get nothing, on records they own, as Super Admin, as an
  `all_viewers` entry and through a team. An id in `deny_users` or `all_viewers` that the users
  answer lacks is a config error (`config_user`), and so is a listed pipeline HubSpot does not know
  (`unknown_pipeline`).
- a note, call or meeting (Y5): the union of the readers of its associated records that are
  mirrored, found from HubSpot in the same call. No mirrored parent: not mirrored. `public` is never
  set, so `*` is never written.

`view_rules_confirmed: true` is required: the admin states that the listed pipelines carry no access
restriction and the mirrored properties no field permission (neither is readable by API). A property
whose definition has a `dataSensitivity` other than `non_sensitive` is never read.

Sync: scopes and ACL come from one whole listing per turn (`GET /crm/v3/objects/<object>` with
`after`, every page or an error; notes, calls and meetings carry their `associations`), kept in a
per-turn memo, so `acl` costs no request. Owners, users and teams are read once a turn, whole or
raise. Changes: CRM search `hs_lastmodifieddate >= watermark - 5 min`, oldest first. Search holds
10 000 rows per query: before that, the walk starts again from the newest time seen and skips the
ids it already emitted at that time. At most 4 searches a second inside a turn (the turn ends early
when over). Deleted and merged records, and records that leave a listed pipeline, go at the next
scopes pass (it lists the scope again); `keys` is the same listing.

shortcut: the listing reads every record of the object, not only the listed pipelines (the list call
has no filter), so a portal with over 60 000 records of one object fails with `too_many_pages`;
upgrade to search by pipeline then. A record of a changes page that raced the search index (the
offset shifts when a row is edited mid-walk) is read again by the next round or the reconcile heal.
HubSpot's usage headers are not kept (Y3), so a 429 pauses the framework's default 60 s.

Identities: `(user id, "email", email)` for every user HubSpot lists. HubSpot does not say an email
is verified, so the kind registers `email_verified=False` (L4).

Docs read for this module: developers.hubspot.com CRM search, owners, settings users and teams,
properties (`dataSensitivity`), usage guidelines and scopes.

Every upstream string is untrusted: the framework strips and caps it. Errors are reason words; this
module never logs and never formats a URL, a token or an answer into a message."""

from __future__ import annotations

import html
import json
import re
import time
from urllib.parse import urlencode

from keepfold_business import conn
from keepfold_business.conn_answer import digest_of, iso_time, json_object, load_cursor
from keepfold_business.conn_sync import NotFound, Stop, SyncError, bearer_token

HOST = "api.hubapi.com"
BASE = f"https://{HOST}"
OBJECTS = ("deals", "tickets", "notes", "calls", "meetings")
PARENTS = ("deals", "tickets")
ACTIVITIES = ("notes", "calls", "meetings")
DEFAULT_OBJECTS = ("deals", "tickets", "notes")
SINGULAR = {
    "deals": "deal",
    "tickets": "ticket",
    "notes": "note",
    "calls": "call",
    "meetings": "meeting",
}
PLURAL = {v: k for k, v in SINGULAR.items()}
PIPE = {"deals": "pipeline", "tickets": "hs_pipeline"}  # the property that names the pipeline
PROPS = {  # the fixed text properties; a sensitive one is dropped (see `_schema`)
    "deals": ("dealname", "dealstage", "closedate", "description"),
    "tickets": ("subject", "content", "hs_pipeline_stage"),
    "notes": ("hs_note_body",),
    "calls": ("hs_call_title", "hs_call_body"),
    "meetings": ("hs_meeting_title", "hs_meeting_body"),
}
MAX_PAGES = 600  # a listing of more than 60 000 records is an error, never a silent cut
SEARCH_CAP = 10_000  # rows one search query can reach
SEARCH_PER_SEC = 4
OVERLAP_MS = 5 * 60 * 1000  # covers the search index lag
MAX_BOUNDARY = 1000  # ids kept for the dedupe at a restart
MAX_IDS = 200  # `all_viewers` and `deny_users`
BODY_RAW = 200_000

ID_RE = re.compile(r"\d{1,20}")
PIPE_RE = re.compile(r"[A-Za-z0-9_.\-]{1,64}")
AFTER_RE = re.compile(r"[A-Za-z0-9_.=\-]{1,200}")
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{20,255}")
KEY_RE = re.compile(r"(deal|ticket|note|call|meeting):(\d{1,20})")
OWN = {"objects", "pipelines", "view_rules_confirmed", "team_view", "all_viewers", "deny_users"}

_mono = time.monotonic  # tests replace it: the search rate counter reads this clock only


# ---- config --------------------------------------------------------------------------------------


def _uid(v) -> str | None:
    """A HubSpot numeric id as a string, else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int) and v >= 0:
        v = str(v)
    return v if isinstance(v, str) and ID_RE.fullmatch(v) else None


def _ids(raw, name: str) -> list[str]:
    if not isinstance(raw, list) or len(raw) > MAX_IDS or any(_uid(x) is None for x in raw):
        raise ValueError(f"{name} is a list of up to {MAX_IDS} HubSpot user ids")
    return sorted({_uid(x) for x in raw})  # type: ignore[misc]


def _check_objects(objs) -> list[str]:
    """The listed object kinds, in the module's order; any other shape is refused."""
    if (
        not isinstance(objs, list)
        or not objs
        or len(set(map(str, objs))) != len(objs)
        or any(not isinstance(o, str) or o not in OBJECTS for o in objs)
    ):
        raise ValueError("objects is a list of deals, tickets, notes, calls and meetings")
    return [o for o in OBJECTS if o in objs]


def _check_pipelines(raw, parents: list[str]) -> dict[str, list[str]]:
    """The pipeline ids of each of `parents` (deals, tickets): 1 to 50 each, sorted."""
    if not isinstance(raw, dict) or set(raw) != set(parents):
        raise ValueError(
            "pipelines is an object of pipeline ids for each of deals and tickets "
            "that objects lists"
        )
    pipes: dict[str, list[str]] = {}
    for o in parents:
        ids = raw[o]
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 50
            or not all(isinstance(p, str) and PIPE_RE.fullmatch(p) for p in ids)
        ):
            raise ValueError("a pipelines entry is a list of 1 to 50 pipeline ids")
        pipes[o] = sorted(set(ids))
    return pipes


def check(rest: dict) -> dict:
    """The kind's own keys. `view_rules_confirmed` must be true and `pipelines` must name every one
    of `deals` and `tickets` that `objects` lists: no pipeline listed, nothing mirrored."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    if rest.get("view_rules_confirmed") is not True:
        raise ValueError(
            "view_rules_confirmed must be true: it states that the listed pipelines "
            "have no access restriction and the mirrored fields no field permission"
        )
    objs = _check_objects(rest.get("objects", list(DEFAULT_OBJECTS)))
    parents = [o for o in PARENTS if o in objs]
    if not parents:
        raise ValueError(
            "objects needs deals or tickets: notes, calls and meetings are mirrored "
            "only on their records"
        )
    pipes = _check_pipelines(rest.get("pipelines"), parents)
    if not isinstance(rest.get("team_view", False), bool):
        raise ValueError("team_view must be true or false")
    return {
        "objects": objs,
        "pipelines": pipes,
        "view_rules_confirmed": True,
        "team_view": rest.get("team_view", False),
        "all_viewers": _ids(rest.get("all_viewers", []), "all_viewers"),
        "deny_users": _ids(rest.get("deny_users", []), "deny_users"),
    }


def make(cfg: dict) -> HubSpot:
    """The connector for a checked config."""
    return HubSpot(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _ms(v) -> int:
    """An upstream time (ISO text or epoch ms) as epoch milliseconds, 0 when it is none."""
    if not isinstance(v, str):
        return 0
    if v.isdigit():
        return int(v)
    t = iso_time(v)
    return 0 if t is None else int(t.timestamp() * 1000)


def _plain(s: str) -> str:
    """HubSpot activity bodies are HTML: reduced to text, a line break at a block."""
    s = s[:BODY_RAW]
    s = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", s)
    s = re.sub(r"(?i)<(br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]*>", "", s))
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", s)).strip()


def _struct(obj: str) -> tuple[str, ...]:
    """The properties every call asks for: owner, time and pipeline. Never text."""
    return ("hubspot_owner_id", "hs_lastmodifieddate", *((PIPE[obj],) if obj in PIPE else ()))


def _rec(obj: str, row) -> dict | None:
    """One CRM object as the fields this module uses, or None for a malformed one."""
    if not isinstance(row, dict) or (i := _uid(row.get("id"))) is None:
        return None
    props = row.get("properties")
    props = (
        {k: v for k, v in props.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(props, dict)
        else {}
    )
    return {
        "obj": obj,
        "id": i,
        "owner": _uid(props.get("hubspot_owner_id")) or "",
        "pipe": props.get(PIPE.get(obj, ""), ""),
        "mod": props.get("hs_lastmodifieddate", ""),
        "props": props,
        "parents": tuple(dict.fromkeys(_parent_links(row))),
    }


def _parent_links(row: dict) -> list[tuple[str, str]]:
    """`(parent object, id)` of the deals and tickets a row is associated with. Only the first
    page of associations is read: narrower, never wider."""
    parents: list[tuple[str, str]] = []
    assoc = row.get("associations")
    for pobj in PARENTS:
        block = assoc.get(pobj) if isinstance(assoc, dict) else None
        res = block.get("results") if isinstance(block, dict) else None
        for x in res if isinstance(res, list) else ():
            if isinstance(x, dict) and (pid := _uid(x.get("id"))) is not None:
                parents.append((pobj, pid))
    return parents


def _cursor(raw, objects: tuple[str, ...]) -> dict:
    """`w` the watermark (ms) of each object's last finished walk, `i` the object being walked, `s`
    its query's lower bound (None: not started), `a` the search offset, `m` the newest time emitted
    and `b` the ids emitted at that time. Anything odd restarts the walk of that object."""
    d = load_cursor(raw)

    def num(v, hi=None):
        ok = isinstance(v, int) and not isinstance(v, bool) and v >= 0 and (hi is None or v <= hi)
        return v if ok else None

    w = d.get("w") if isinstance(d.get("w"), dict) else {}
    i, s = num(d.get("i")), num(d.get("s"))
    b = d.get("b") if isinstance(d.get("b"), list) else []
    out = {
        "w": {k: v for k, v in w.items() if k in objects and num(v) is not None},
        "i": i if i is not None and i < len(objects) else 0,
        "s": s,
    }
    if s is None:
        return {**out, "a": 0, "m": 0, "b": []}
    return {
        **out,
        "a": num(d.get("a"), SEARCH_CAP) or 0,
        "m": num(d.get("m")) or 0,
        "b": [x for x in b if isinstance(x, str) and ID_RE.fullmatch(x)][:MAX_BOUNDARY],
    }


# ---- the connector -------------------------------------------------------------------------------


class HubSpot:
    """The HubSpot connector: one scope and one item per mirrored record."""

    kind = "hubspot"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        want = set(cfg.get("objects", DEFAULT_OBJECTS))
        self.objects = tuple(o for o in OBJECTS if o in want)
        self.pipelines = {o: frozenset(v) for o, v in cfg.get("pipelines", {}).items()}
        self.team_view = cfg.get("team_view") is True
        self.all_viewers = frozenset(cfg.get("all_viewers", ()))
        self.deny = frozenset(cfg.get("deny_users", ()))
        # one turn's memos: nothing here outlives the instance
        self._recs: dict[tuple[str, str], dict | None] = {}  # (object, id) -> record
        self._full = False  # `_recs` holds the whole listing
        self._hits: dict[str, dict] = {}  # key -> a search hit this turn carried (with its text)
        self._users_memo: tuple | None = None
        self._owners_memo: dict | None = None
        self._teams_memo: dict | None = None
        self._keep: dict[str, tuple[str, ...]] = {}
        self._searched: list[float] = []

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: the HubSpot API host."""
        return (HOST,)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The private app token, checked before any request."""
        token = bearer_token(secret, TOKEN_RE)
        return {"Authorization": f"Bearer {token}"}

    # -- calls

    @staticmethod
    def _get(http, path: str, q: dict | None = None) -> dict:
        return json_object(http(f"{BASE}{path}" + (f"?{urlencode(q)}" if q else ""))[2])

    def _page(self, http, path: str, q: dict) -> list[dict]:
        """Every row of a paged list, or the call raises: a part is never returned."""
        rows: list[dict] = []
        after = None
        for _ in range(MAX_PAGES):
            d = self._get(http, path, {**q, **({"after": after} if after else {})})
            res = d.get("results")
            if not isinstance(res, list):
                raise SyncError("bad_answer")
            rows += [x for x in res if isinstance(x, dict)]
            nxt = d.get("paging")
            nxt = nxt.get("next") if isinstance(nxt, dict) else None
            after = nxt.get("after") if isinstance(nxt, dict) else None
            if not after:
                return rows
            if not isinstance(after, str) or not AFTER_RE.fullmatch(after):
                raise SyncError("bad_answer")
        raise SyncError("too_many_pages")

    # -- who is who: users, owners, teams (each once a turn, whole or raise)

    def _users(self, http) -> tuple[frozenset[str], frozenset[str], list[tuple[str, str]]]:
        """`(user ids, principals read on every record, (id, email) pairs)`. A declared id the
        answer lacks is a config error: nothing is granted."""
        if self._users_memo is None:
            ids, admins, mails = set(), set(), []
            for r in self._page(http, "/settings/v3/users", {"limit": 100}):
                if (i := _uid(r.get("id"))) is None:
                    continue
                ids.add(i)
                if r.get("superAdmin") is True:
                    admins.add(i)
                if isinstance(r.get("email"), str) and r["email"]:
                    mails.append((i, r["email"]))
            if (self.deny | self.all_viewers) - ids:
                raise SyncError("config_user")
            wide = frozenset(
                conn.principal(self.cid, "u", i) for i in (admins | self.all_viewers) - self.deny
            )
            self._users_memo = (frozenset(ids), wide, mails)
        return self._users_memo

    def _owners(self, http) -> dict[str, tuple[str, str]]:
        """Owner id -> `(user id, primary team id or "")` for each active owner with a user."""
        if self._owners_memo is None:
            out = {}
            for r in self._page(http, "/crm/v3/owners", {"limit": 500, "archived": "false"}):
                oid, uid = _uid(r.get("id")), _uid(r.get("userId"))
                if oid is None or uid is None or r.get("archived") is True:
                    continue
                primary = {
                    t
                    for x in r.get("teams") or ()
                    if isinstance(x, dict) and x.get("primary") is True and (t := _uid(x.get("id")))
                }
                out[oid] = (uid, next(iter(primary)) if len(primary) == 1 else "")
            self._owners_memo = out
        return self._owners_memo

    def _teams(self, http) -> dict[str, frozenset[str]]:
        """Team id -> its PRIMARY members (`userIds`; the secondary ones are left out)."""
        if self._teams_memo is None:
            rows = self._get(http, "/settings/v3/users/teams").get("results")
            if not isinstance(rows, list):
                raise SyncError("bad_answer")
            out = {}
            for r in rows:
                if isinstance(r, dict) and (t := _uid(r.get("id"))) is not None:
                    ids = r.get("userIds")
                    out[t] = (
                        frozenset(u for x in ids if (u := _uid(x)))
                        if isinstance(ids, list)
                        else frozenset()
                    )
            self._teams_memo = out
        return self._teams_memo

    def members(self, http) -> list[tuple[str, str]]:
        """The team closure: each team's primary members, when `team_view` is on."""
        if not self.team_view:
            return []
        known = self._users(http)[0]
        return sorted(
            (t, u)
            for t, us in self._teams(http).items()
            for u in us
            if u in known and u not in self.deny
        )

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Users by email, for the identity mapping."""
        return [(i, "email", m) for i, m in self._users(http)[2]]

    # -- properties: what may be read, and whether the listed pipelines exist

    def _schema(self, http, obj: str) -> tuple[str, ...]:
        """The text properties of `obj` this module may read: those the portal does not mark
        sensitive. For deals and tickets it also checks that every listed pipeline exists."""
        if obj not in self._keep:
            rows = self._get(http, f"/crm/v3/properties/{obj}").get("results")
            if not isinstance(rows, list):
                raise SyncError("bad_answer")
            defs = {
                r["name"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)
            }
            if obj in PIPE:
                opts = defs.get(PIPE[obj], {}).get("options")
                have = (
                    {o.get("value") for o in opts if isinstance(o, dict)}
                    if isinstance(opts, list)
                    else set()
                )
                if not self.pipelines[obj] <= have:
                    raise SyncError("unknown_pipeline")
            self._keep[obj] = tuple(
                p
                for p in PROPS[obj]
                if defs.get(p, {}).get("dataSensitivity") in (None, "non_sensitive")
            )
        return self._keep[obj]

    # -- records: the listing, one fetch, and whether a record is mirrored

    def _assoc(self) -> str:
        return ",".join(p for p in PARENTS if p in self.objects)

    def _listing(self, http) -> None:
        """Every record of every listed object, owner, pipeline and associations only, into the
        memo; whole or the call raises."""
        if self._full:
            return
        recs: dict[tuple[str, str], dict | None] = {}
        for obj in self.objects:
            self._schema(http, obj)
            q = {"limit": 100, "properties": ",".join(_struct(obj))}
            if obj in ACTIVITIES:
                q["associations"] = self._assoc()
            for row in self._page(http, f"/crm/v3/objects/{obj}", q):
                if (r := _rec(obj, row)) is not None:
                    recs[obj, r["id"]] = r
        self._recs, self._full = recs, True

    def _fetch(self, http, obj: str, i: str, text: bool) -> dict | None:
        keep = self._schema(http, obj)
        q = {"properties": ",".join(_struct(obj) + (keep if text else ()))}
        if obj in ACTIVITIES:
            q["associations"] = self._assoc()
        try:
            r = _rec(obj, self._get(http, f"/crm/v3/objects/{obj}/{i}", q))
        except NotFound:
            r = None  # archived or deleted
        self._recs[obj, i] = r
        return r

    def _light(self, http, p: tuple[str, str]) -> dict | None:
        """A parent record from the memo; asked for once when the listing was not read this turn."""
        if p in self._recs:
            return self._recs[p]
        if self._full or p[0] not in self.objects:
            return None
        return self._fetch(http, p[0], p[1], False)

    def _mirrored(self, http, r: dict | None) -> bool:
        if r is None or r["obj"] not in self.objects:
            return False
        if r["obj"] in PARENTS:
            return r["pipe"] in self.pipelines[r["obj"]]
        return any(
            p[0] in PARENTS and self._mirrored(http, self._light(http, p)) for p in r["parents"]
        )

    # -- scopes and who may read

    @staticmethod
    def _split(scope: str) -> tuple[str, str]:
        m = KEY_RE.fullmatch(scope) if isinstance(scope, str) else None
        if not m:
            raise NotFound
        return PLURAL[m[1]], m[2]

    def scopes(self, http) -> list[tuple[str, bool]]:
        """One scope per mirrored record, never public."""
        self._listing(http)
        return sorted(
            (f"{SINGULAR[o]}:{i}", False)
            for (o, i), r in self._recs.items()
            if self._mirrored(http, r)
        )

    def keys(self, http, scope: str) -> list[str]:
        """The record's own key while it is still mirrored, else nothing."""
        obj, i = self._split(scope)
        self._listing(http)
        return [scope] if self._mirrored(http, self._recs.get((obj, i))) else []

    def _readers(self, http, r: dict) -> frozenset[str]:
        """The readers of one mirrored deal or ticket (see the module docstring)."""
        _, wide, _ = self._users(http)
        out = set(wide)
        owner = self._owners(http).get(r["owner"]) if r["owner"] else None
        if owner and owner[0] in self._users(http)[0] and owner[0] not in self.deny:
            out.add(conn.principal(self.cid, "u", owner[0]))
            if self.team_view and owner[1]:
                if owner[1] not in self._teams(http):
                    raise SyncError("unknown_team")
                out.add(conn.principal(self.cid, "g", owner[1]))
        return frozenset(out)

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The record's readers: its owner and the wide readers, or its parents' readers."""
        obj, i = self._split(scope)
        self._listing(http)
        r = self._recs.get((obj, i))
        if not self._mirrored(http, r):
            raise NotFound  # gone, or out of the listed pipelines
        assert r is not None
        homes = (
            [r]
            if obj in PARENTS
            else [p for x in r["parents"] if self._mirrored(http, p := self._light(http, x))]
        )
        readers = frozenset().union(*(self._readers(http, h) for h in homes))  # type: ignore[arg-type]
        return conn.acl_unless_unchanged(scope, readers, etag, digest_of(*sorted(readers)))

    # -- changes

    def _throttle(self) -> None:
        now = _mono()
        self._searched = [t for t in self._searched if now - t < 1.0]
        if len(self._searched) >= SEARCH_PER_SEC:
            raise Stop("search_rate")  # the turn ends; the cursor resumes next tick
        self._searched.append(now)

    def changes(self, http, cursor: str | None, limit: int):
        """One search page of one object per call, objects in order. See the module docstring."""
        st = _cursor(cursor, self.objects)
        i = st["i"]
        obj = self.objects[i]
        keep = self._schema(http, obj)
        s = st["s"] if st["s"] is not None else max(0, st["w"].get(obj, 0) - OVERLAP_MS)
        n = min(200, limit if obj in PARENTS else max(1, limit // 4))  # an activity costs reads
        d = self._search(http, obj, since=s, after=st["a"], size=n, keep=keep)
        res = d.get("results")
        if not isinstance(res, list):
            raise SyncError("bad_answer")
        out, m, b = self._emit_rows(obj, res, st["m"], list(st["b"]))
        more = self._advance(st, d, s=s, n=n, m=m, b=b)
        return out, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _search(self, http, obj: str, *, since: int, after: int, size: int, keep) -> dict:
        """One search page of one object, oldest change first, from `since` (ms)."""
        flt = [{"propertyName": "hs_lastmodifieddate", "operator": "GTE", "value": str(since)}]
        if obj in PIPE:
            flt.append(
                {"propertyName": PIPE[obj], "operator": "IN", "values": sorted(self.pipelines[obj])}
            )
        self._throttle()
        return json_object(
            http(
                f"{BASE}/crm/v3/objects/{obj}/search",
                method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps(
                    {
                        "filterGroups": [{"filters": flt}],
                        "sorts": [
                            {"propertyName": "hs_lastmodifieddate", "direction": "ASCENDING"}
                        ],
                        "properties": [*_struct(obj), *keep],
                        "limit": size,
                        "after": str(after),
                    }
                ).encode(),
            )[2]
        )

    def _emit_rows(
        self, obj: str, res: list, m: int, b: list
    ) -> tuple[list[conn.Change], int, list]:
        """The changes of a search page, and the newest time `m` with the ids already emitted at
        it (`b`), so a restart at that time does not emit them again."""
        out: list[conn.Change] = []
        for row in res:
            if (r := _rec(obj, row)) is None:
                continue
            t = _ms(r["mod"])
            if t == m and r["id"] in b:
                continue  # already emitted before a restart at this time
            if t > m:
                m, b = t, []
            if t == m and len(b) < MAX_BOUNDARY:
                b.append(r["id"])
            if (ch := self._row_change(obj, r)) is not None:
                out.append(ch)
        return out, m, b

    def _row_change(self, obj: str, r: dict) -> conn.Change | None:
        """The change of one record; None for a deal or ticket outside the listed pipelines. A
        parent's record is kept so `text` need not fetch it again."""
        if obj in PARENTS and r["pipe"] not in self.pipelines[obj]:
            return None
        key = f"{SINGULAR[obj]}:{r['id']}"
        if obj in PARENTS:
            self._hits[key] = r
        return conn.Change(key, key, updated=r["mod"])

    def _advance(self, st: dict, d: dict, *, s: int, n: int, m: int, b: list) -> bool:
        """Move the cursor past the page just read; True while more objects or pages are left."""
        i = st["i"]
        obj = self.objects[i]
        nxt = d.get("paging")
        nxt = nxt.get("next") if isinstance(nxt, dict) else None
        after = nxt.get("after") if isinstance(nxt, dict) else None
        if after is not None:
            if not isinstance(after, str) or not after.isdigit():
                raise SyncError("bad_answer")
            st.update(s=s, a=int(after), m=m, b=b)
            if st["a"] + n > SEARCH_CAP:  # the next page is out of reach: start again at time m
                if m <= s:
                    raise SyncError("search_cap")  # more than the cap in one millisecond
                st.update(s=m, a=0)
            return True
        # this object is walked: its next walk starts from the newest time seen
        st["w"][obj] = max(st["w"].get(obj, 0), m)
        st.update(i=i + 1, s=None, a=0, m=0, b=[])
        more = i + 1 < len(self.objects)
        if not more:
            st["i"] = 0
        return more

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        """The record's text, or None when it is gone or not mirrored."""
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        obj, i = PLURAL[m[1]], m[2]
        if obj not in self.objects:
            return None
        r = self._hits.pop(key, None) or self._fetch(http, obj, i, True)
        if not self._mirrored(http, r):
            return None  # gone, in an unlisted pipeline, or with no mirrored parent
        assert r is not None
        p = r["props"]
        if obj == "deals":
            title = p.get("dealname", "")
            head = [
                f"Stage: {p['dealstage']}" if p.get("dealstage") else "",
                f"Close date: {p['closedate']}" if p.get("closedate") else "",
            ]
            body, origin = p.get("description", ""), "member"
        elif obj == "tickets":
            title, body, origin = p.get("subject", ""), p.get("content", ""), "external"
            head = [f"Stage: {p['hs_pipeline_stage']}" if p.get("hs_pipeline_stage") else ""]
        else:
            body = _plain(p.get(f"hs_{SINGULAR[obj]}_body", ""))
            title = (
                p.get(f"hs_{SINGULAR[obj]}_title")
                or body.partition("\n")[0][:80]
                or SINGULAR[obj].capitalize()
            )
            head, origin = [], "member"
        text = "\n".join([*(x for x in head if x), "", body]).strip()
        return conn.ItemText(key, key, SINGULAR[obj], title, text, "", "", origin, r["mod"])


conn.register(
    "hubspot", check, make, defaults={"reconcile_every_minutes": 60}, email_verified=False
)
