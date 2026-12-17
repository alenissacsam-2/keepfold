"""The Salesforce connector: Opportunities and Cases of one org with their notes, case
comments and case emails, mirrored under Salesforce's own record access.

What it mirrors (scope and item key are one: `opp:<id>`, `case:<id>`, `note:<id>`, `cnote:<id>`,
`email:<id>`, always the 18-character id):
- Opportunity: Name, StageName, CloseDate, NextStep, Description (no Amount);
- Case: Subject, Status, Description and its CaseComment rows (in the Case item);
- a classic Note that is not private, a ContentNote linked to a mirrored record, and
  (`emails: true`) an EmailMessage whose parent is a mirrored Case. Tasks, Events, Accounts,
  Contacts, Leads, files and custom objects are never read.

Who may read a record (the ACL). Keepfold does not rebuild Salesforce sharing. For every Keepfold
member that is mapped to a Salesforce user (the Y2 hint `self.mapped`, set by `conn_sync`) it asks
`UserRecordAccess.HasReadAccess`, which already folds in sharing rules, the role hierarchy,
territories, teams and View All. A user nobody mapped is never asked about. The answer is then
narrowed to users who hold read on the object and on every mirrored field: `FieldPermissions` and
`ObjectPermissions` joined to the user's own permission-set assignments. An assignment through a
permission set group is ignored, so muting can only narrow. A Note, a Case email and a ContentNote
take the readers of their mirrored parents (Y5, the union for a ContentNote); an activity with no
mirrored parent is not mirrored. A principal is `c:<cid>:u:<Salesforce user id>`.

Fail closed:
- `RestrictionRule` (Tooling) is read each turn. A rule that targets a mirrored object stops that
  object (a restriction rule narrows what `UserRecordAccess` still allows). An unreadable list stops
  the sync;
- the token answer's `instance_url` must equal `https://<host>`; otherwise the run fails and no
  request goes anywhere else;
- a Composite answer with one failed subrequest writes no ACL for its 200 records;
- under 20 percent of the daily API requests left, or a REQUEST_LIMIT_EXCEEDED answer: pause one
  hour, no partial write.

Authentication: the OAuth 2.0 JWT bearer flow (RS256, 2 minute assertion). Salesforce has no
read-only OAuth scope, so read-only is the integration user's own permissions. A token lives one
turn and is never kept. Every upstream string is untrusted: the framework strips and caps it. This
module never imports a network library: `http` is the framework's, bound to this connector's
hosts."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import NamedTuple
from urllib.parse import quote, urlencode

import jwt

from keepfold_business import conn
from keepfold_business.conn_answer import digest_of, json_value, load_cursor
from keepfold_business.conn_sync import (
    Denied,
    NotFound,
    RateLimited,
    SyncError,
    http_now,
    load_rsa_key,
)

API = "v62.0"  # the one pinned REST version
JWT_LIFE = 120  # seconds the assertion lives (Salesforce allows 3 minutes)
QUOTA_PAUSE = timedelta(hours=1)
QUOTA_FLOOR = 0.2  # pause when less than this share of the daily API requests is left
PER = 50  # changes per call: the framework's page size
URA_CHUNK = 200  # records per UserRecordAccess query
COMPOSITE_QUERIES = 5  # Composite allows 5 query subrequests
MAX_PAGES = 60  # queryMore pages (2000 rows each) one query may follow
COMMENTS_MAX = 100  # newest case comments in a Case item
LOGIN_HOSTS = ("login.salesforce.com", "test.salesforce.com")
GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"

ID_RE = re.compile(r"[A-Za-z0-9]{18}")
KEY_RE = re.compile(r"(opp|case|note|cnote|email):([A-Za-z0-9]{18})")
HOST_RE = re.compile(r"[a-z0-9]([a-z0-9\-]*[a-z0-9])?(\.[a-z0-9\-]+)*\.my\.salesforce\.com")
CLIENT_RE = re.compile(r"[A-Za-z0-9._\-]{8,200}")
USER_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,200}")
LIT_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")  # a SOQL dateTime literal
NEXT_RE = re.compile(r"/services/data/v\d+\.\d/(tooling/)?query/[A-Za-z0-9\-]{10,64}")

SOBJ = {
    "opp": "Opportunity",
    "case": "Case",
    "note": "Note",
    "cnote": "ContentNote",
    "email": "EmailMessage",
}
FIELDS = {
    "opp": ("StageName", "CloseDate", "NextStep", "Description"),  # the fields with FLS
    "case": ("Subject", "Status", "Description"),
}
COLS = {
    "opp": "Id, Name, StageName, CloseDate, NextStep, Description, SystemModstamp",
    "case": "Id, CaseNumber, Subject, Status, Description, SystemModstamp",
    "cc": "Id, ParentId, SystemModstamp",
    "note": "Id, ParentId, Title, Body, IsPrivate, SystemModstamp",
    "cnote": "Id, Title, SystemModstamp",
    "email": "Id, ParentId, Subject, TextBody, FromName, MessageDate, SystemModstamp",
}
TABLE = {**SOBJ, "cc": "CaseComment"}
STREAMS = ("opp", "case", "cc", "note", "cnote", "email", "del")
DELETABLE = ("opp", "case", "note", "cnote", "email")
# a restriction rule on one of these entities stops this kind (a comment hangs on its Case)
BLOCKS = {
    "Opportunity": "opp",
    "Case": "case",
    "CaseComment": "case",
    "Note": "note",
    "ContentNote": "cnote",
    "EmailMessage": "email",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _now(http) -> datetime:
    """The turn's clock (injected in tests), else the wall clock."""
    return http_now(http, _utcnow)


# ---- config --------------------------------------------------------------------------------------

OWN = {"host", "login_host", "client_id", "username", "objects", "notes", "emails", "max_records"}


def check(rest: dict) -> dict:
    """The kind's own keys. `host` is the org's My Domain name. `make` gets the connector's own id
    as `cid` from `conn_sync`, never from the admin's config."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    host = conn.check_host(rest.get("host"))
    if not HOST_RE.fullmatch(host):
        raise ValueError("host must be the org's My Domain name, ending in .my.salesforce.com")
    login = rest.get("login_host", LOGIN_HOSTS[0])
    if login not in LOGIN_HOSTS:
        raise ValueError("login_host must be login.salesforce.com or test.salesforce.com")
    client, user = rest.get("client_id"), rest.get("username")
    if not isinstance(client, str) or not CLIENT_RE.fullmatch(client):
        raise ValueError("client_id must be the consumer key of the connected app")
    if not isinstance(user, str) or not USER_RE.fullmatch(user):
        raise ValueError("username must be the integration user's username")
    objs = rest.get("objects", ["opportunity", "case"])
    if (
        not isinstance(objs, list)
        or not objs
        or not all(isinstance(o, str) for o in objs)
        or not set(objs) <= {"opportunity", "case"}
    ):
        raise ValueError("objects is a list of opportunity and case")
    out = {
        "host": host,
        "login_host": login,
        "client_id": client,
        "username": user,
        "objects": sorted(set(objs)),
    }
    for key, default in (("notes", True), ("emails", False)):
        v = rest.get(key, default)
        if not isinstance(v, bool):
            raise ValueError(f"{key} must be true or false")
        out[key] = v
    out["max_records"] = conn._int("max_records", rest.get("max_records", 5000), 1, 50_000)
    return out


def make(cfg: dict) -> Salesforce:
    """The connector for a checked config."""
    return Salesforce(cfg)


# ---- the integration user's key ------------------------------------------------------------------


# ---- small parsers -------------------------------------------------------------------------------


def _ts(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(s)
    except ValueError, TypeError:
        return None
    return t.astimezone(UTC) if t.tzinfo else None


def _lit(t: datetime) -> str:
    """A SOQL dateTime literal: UTC, millisecond precision (Salesforce's own)."""
    t = t.astimezone(UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _id(v) -> str | None:
    return v if isinstance(v, str) and ID_RE.fullmatch(v) else None


def _text(v) -> str:
    return v if isinstance(v, str) else ""


def _quoted(ids) -> str:
    return ",".join(f"'{i}'" for i in ids)  # only 18-character ids ever get here


def _chunks(seq, n):
    seq = list(seq)
    return [seq[i : i + n] for i in range(0, len(seq), n)]


def _html(raw: bytes) -> str:
    """The text of a ContentNote's HTML body: tags dropped, entities left to the framework."""
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw.decode("utf-8", "replace"))
    s = re.sub(r"(?i)<(br|/p|/div|/li|/h\d)\s*/?>", "\n", s)
    s = re.sub(r"<[^>]*>", "", s)
    return "\n".join(ln.strip() for ln in s.replace("&nbsp;", " ").splitlines() if ln.strip())


class Rec(NamedTuple):
    """One mirrored record: its kind, id, modification time and parents."""

    kind: str
    id: str
    ts: datetime
    parents: tuple[str, ...] = ()  # scope keys of the mirrored parents (activities only)


def _cursor(raw) -> dict:
    d = load_cursor(raw)
    s = d.get("s") if isinstance(d.get("s"), dict) else {}
    return {
        "p": d["p"] if isinstance(d.get("p"), int) else 0,
        "s": {k: v for k, v in s.items() if k in STREAMS and isinstance(v, dict)},
    }


# ---- the connector -------------------------------------------------------------------------------


class Salesforce:
    """The Salesforce connector: opportunities and cases with their activities."""

    kind = "salesforce"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.host, self.login_host = cfg["host"], cfg.get("login_host", LOGIN_HOSTS[0])
        self.client_id, self.username = cfg["client_id"], cfg["username"]
        self.objs = {
            "opp" if o == "opportunity" else "case"
            for o in cfg.get("objects", ["opportunity", "case"])
        }
        self.notes, self.emails = cfg.get("notes", True), cfg.get("emails", False)
        self.max_records = cfg.get("max_records", 5000)
        self.base = f"https://{self.host}/services/data/{API}"
        # Y2 hints from `conn_sync` (a kind that never gets them grants nobody)
        self.due: tuple[str, ...] = ()
        self.mapped: frozenset[str] = frozenset()
        # per-turn memos: this object is made again every turn
        self._checked = False
        self._idx: dict[str, Rec] | None = None
        self._active_users: dict[str, dict] | None = None
        self._asg: dict[str, set[str]] | None = None
        self._fls_memo: dict[str, set[str]] = {}
        self._ura: dict[tuple[str, str], bool] = {}
        self._bad: set[str] = set()
        self._texts: dict[str, conn.ItemText] = {}

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: the login host and the org host."""
        return (self.login_host, self.host)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """A token for this turn (never kept). The answer's `instance_url` must be this config's
        `host`: a token for another org is refused before any request is made with it."""
        iat = int(_now(http).timestamp())
        signed = jwt.encode(
            {
                "iss": self.client_id,
                "sub": self.username,
                "aud": f"https://{self.login_host}",
                "exp": iat + JWT_LIFE,
            },
            load_rsa_key(secret),
            algorithm="RS256",
        )
        _, _, raw = http(
            f"https://{self.login_host}/services/oauth2/token",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urlencode({"grant_type": GRANT, "assertion": signed}).encode(),
        )
        d = json_value(raw)
        d = d if isinstance(d, dict) else {}
        token, inst = d.get("access_token"), d.get("instance_url")
        if not isinstance(token, str) or not token.isascii() or not token.strip():
            raise Denied("bad_token")
        if not isinstance(inst, str) or inst.rstrip("/").lower() != f"https://{self.host}":
            raise SyncError("instance_mismatch")
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    @staticmethod
    def limited(status: int, body: bytes) -> bool:
        """X2: Salesforce says a quota or concurrency limit in a 403 body."""
        if status != 403:
            return False
        try:
            rows = json.loads(body)
        except ValueError:
            return False
        rows = rows if isinstance(rows, list) else [rows]
        return any(
            isinstance(r, dict) and r.get("errorCode") == "REQUEST_LIMIT_EXCEEDED" for r in rows
        )

    def _call(self, http, url: str, **kw):
        try:
            return http(url, **kw)
        except RateLimited as e:  # a quota resets over hours: never retry every minute
            raise RateLimited(max(e.until, _now(http) + QUOTA_PAUSE)) from None

    # -- queries

    def _soql(self, http, q: str, tooling: bool = False) -> list[dict]:
        """Every row of a query or the call raises: a part is never returned."""
        url = f"{self.base}/{'tooling/' if tooling else ''}query?q={quote(q, safe='')}"
        out: list[dict] = []
        for _ in range(MAX_PAGES):
            _, _, raw = self._call(http, url)
            d = json_value(raw)
            rows = d.get("records") if isinstance(d, dict) else None
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise SyncError("bad_answer")
            out += rows
            if d.get("done") is True:
                return out
            nxt = d.get("nextRecordsUrl")
            if not isinstance(nxt, str) or not NEXT_RE.fullmatch(nxt):
                raise SyncError("bad_answer")
            url = f"https://{self.host}{nxt}"  # the path only: never another host
        raise SyncError("too_many_pages")

    # -- the per-turn guard: quota, restriction rules

    def _guard(self, http) -> None:
        if self._checked:
            return
        _, _, raw = self._call(http, f"{self.base}/limits")
        d = json_value(raw)
        daily = d.get("DailyApiRequests") if isinstance(d, dict) else None
        mx, left = (
            (daily.get("Max"), daily.get("Remaining")) if isinstance(daily, dict) else (None, None)
        )
        if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in (mx, left)):
            raise SyncError("bad_answer")
        if mx and left < mx * QUOTA_FLOOR:
            raise RateLimited(_now(http) + QUOTA_PAUSE)
        try:
            rules = self._soql(
                http, "SELECT Id, TargetEntity, EnforcementType FROM RestrictionRule", tooling=True
            )
        except Denied, NotFound:
            raise Denied("rules_unreadable") from None
        self.objs -= {
            BLOCKS[r.get("TargetEntity")] for r in rules if r.get("TargetEntity") in BLOCKS
        }
        self._checked = True

    def _on(self, stream: str) -> bool:
        return {
            "opp": "opp" in self.objs,
            "case": "case" in self.objs,
            "cc": "case" in self.objs,
            "note": self.notes and bool(self.objs),
            "cnote": self.notes and bool(self.objs),
            "email": self.emails and "case" in self.objs,
            "del": bool(self.objs),
        }[stream]

    # -- the mirrored set

    def _index(self, http) -> dict[str, Rec]:
        """Scope key -> record, every mirrored record of this turn: the newest `max_records` of each
        object, and the activities that hang on a mirrored record. Complete, or the call raises."""
        if self._idx is not None:
            return self._idx
        self._guard(http)
        n, idx, by_id = self.max_records, {}, {}
        newest = "ORDER BY SystemModstamp DESC, Id DESC LIMIT " + str(n)
        for kind in sorted(self.objs):
            for r in self._soql(http, f"SELECT Id, SystemModstamp FROM {SOBJ[kind]} {newest}"):
                if (i := _id(r.get("Id"))) and (t := _ts(r.get("SystemModstamp"))):
                    idx[f"{kind}:{i}"] = Rec(kind, i, t)
                    by_id[i] = f"{kind}:{i}"
        if self._on("note"):
            types = _quoted(sorted(SOBJ[k] for k in self.objs))
            rows = self._soql(
                http,
                "SELECT Id, ParentId, SystemModstamp FROM Note WHERE "
                f"IsPrivate = false AND Parent.Type IN ({types}) {newest}",
            )
            self._activity(idx, by_id, "note", rows, lambda r: [r.get("ParentId")])
            rows = self._soql(http, f"SELECT Id, SystemModstamp FROM ContentNote {newest}")
            links: dict[str, list] = {}
            for chunk in _chunks((i for r in rows if (i := _id(r.get("Id")))), URA_CHUNK):
                for r in self._soql(
                    http,
                    "SELECT ContentDocumentId, LinkedEntityId FROM "
                    "ContentDocumentLink WHERE ContentDocumentId IN "
                    f"({_quoted(chunk)})",
                ):
                    links.setdefault(_text(r.get("ContentDocumentId")), []).append(
                        r.get("LinkedEntityId")
                    )
            self._activity(idx, by_id, "cnote", rows, lambda r: links.get(_text(r.get("Id")), []))
        if self._on("email"):
            rows = self._soql(
                http, f"SELECT Id, ParentId, SystemModstamp FROM EmailMessage {newest}"
            )
            self._activity(idx, by_id, "email", rows, lambda r: [r.get("ParentId")], only="case")
        self._idx = idx
        return idx

    @staticmethod
    def _activity(idx, by_id, kind, rows, parents, *, only: str | None = None) -> None:
        for r in rows:
            i, t = _id(r.get("Id")), _ts(r.get("SystemModstamp"))
            ps = sorted(
                {
                    by_id[p]
                    for p in parents(r)
                    if isinstance(p, str)
                    and p in by_id
                    and (only is None or by_id[p].startswith(only + ":"))
                }
            )
            if i and t and ps:  # no verified mirrored parent: not mirrored at all (Y5)
                idx[f"{kind}:{i}"] = Rec(kind, i, t, tuple(ps))

    def scopes(self, http) -> list[tuple[str, bool]]:
        """One scope per opportunity, case or activity, never public."""
        return [(k, False) for k in sorted(self._index(http))]  # never public

    def keys(self, http, scope: str) -> list[str]:
        """The record's own key; NotFound when it is no longer mirrored."""
        if scope not in self._index(http):
            raise NotFound
        return [scope]

    # -- who may read

    def _active(self, http) -> dict[str, dict]:
        """Active Standard users by id: a portal, community, guest or integration user is never a
        reader, and a mapped user who turns inactive drops out at the next ACL pass."""
        if self._active_users is None:
            rows = self._soql(
                http,
                "SELECT Id, Username, Email, FederationIdentifier FROM User "
                "WHERE IsActive = true AND UserType = 'Standard'",
            )
            self._active_users = {i: r for r in rows if (i := _id(r.get("Id")))}
        return self._active_users

    def _mapped_users(self, http) -> list[str]:
        return sorted(u for u in self.mapped if _id(u) and u in self._active(http))

    def _assignments(self, http, users: list[str]) -> dict[str, set[str]]:
        """User -> permission sets assigned to them directly or by profile. An assignment that came
        through a permission set group is dropped (muting could otherwise widen)."""
        if self._asg is None:
            self._asg = {u: set() for u in users}
            for chunk in _chunks(users, 100):
                for r in self._soql(
                    http,
                    "SELECT AssigneeId, PermissionSetId, "
                    "PermissionSetGroupId FROM PermissionSetAssignment "
                    f"WHERE AssigneeId IN ({_quoted(chunk)})",
                ):
                    u, ps = r.get("AssigneeId"), _id(r.get("PermissionSetId"))
                    if u in self._asg and ps and r.get("PermissionSetGroupId") is None:
                        self._asg[u].add(ps)
        return self._asg

    def _fls(self, http, kind: str) -> set[str]:
        """Mapped users with read on the object and on every mirrored field of it (T42)."""
        if kind not in self._fls_memo:
            sobj, users = SOBJ[kind], self._mapped_users(http)
            asg = self._assignments(http, users)
            obj_ps = {
                r.get("ParentId")
                for r in self._soql(
                    http,
                    "SELECT ParentId FROM ObjectPermissions WHERE "
                    f"SobjectType = '{sobj}' AND PermissionsRead = true",
                )
            }
            fields = [f"{sobj}.{f}" for f in FIELDS[kind]]
            field_ps: dict[str, set] = {f: set() for f in fields}
            for r in self._soql(
                http,
                "SELECT ParentId, Field FROM FieldPermissions WHERE "
                f"SobjectType = '{sobj}' AND PermissionsRead = true AND "
                f"Field IN ({_quoted(fields)})",
            ):
                if r.get("Field") in field_ps:
                    field_ps[r["Field"]].add(r.get("ParentId"))
            self._fls_memo[kind] = {
                u
                for u in users
                if asg.get(u, set()) & obj_ps
                and all(asg.get(u, set()) & field_ps[f] for f in fields)
            }
        return self._fls_memo[kind]

    def _fill(self, http, ids: list[str], users: list[str]) -> None:
        """`UserRecordAccess` for every mapped user over `ids`, in chunks of 200 records, five
        queries to a Composite request. On the first miss the chunk is topped up from the scopes
        this pass is about to walk (`self.due`). One failed subrequest fails its whole chunk:
        nothing of it is kept, and a scope that needs a failed chunk gets no ACL (T45)."""
        need = sorted({i for i in ids if any((u, i) not in self._ura for u in users)})
        if not need:
            return
        if self._bad & set(need):  # this chunk failed earlier this turn: no second try
            raise SyncError("partial_composite")
        chunks = self._fill_chunks(need, users)
        got, failed = self._run_composite(http, _ura_subrequests(chunks, users))
        for n, chunk in enumerate(chunks):
            if n in failed:
                self._bad |= set(chunk)
                continue
            for u in users:
                for rid in chunk:
                    self._ura[u, rid] = got.get((u, rid), False)  # not answered: no access
        if self._bad & set(need):
            raise SyncError("partial_composite")

    def _fill_chunks(self, need: list[str], users: list[str]) -> list[list[str]]:
        """The ids to ask about, in chunks: those needed, topped up from the scopes this pass is
        about to walk (`self.due`) so the first miss pays for the next ones too."""
        due = [k.partition(":")[2] for k in self.due if k.startswith(("opp:", "case:"))]
        extra = [
            i
            for i in due
            if i not in need and i not in self._bad and any((u, i) not in self._ura for u in users)
        ]
        return _chunks(need + extra[: max(0, URA_CHUNK - len(need))], URA_CHUNK)

    def _run_composite(self, http, subs: list) -> tuple[dict, set[int]]:
        """Send the subrequests five queries to a Composite request. Returns the `(user, record)`
        pairs that can read, and the chunk numbers with a failed subrequest."""
        got: dict[tuple[str, str], bool] = {}
        failed: set[int] = set()
        for batch in _chunks(subs, COMPOSITE_QUERIES):
            body = json.dumps({"allOrNone": False, "compositeRequest": [s for _, _, s in batch]})
            _, _, raw = self._call(
                http,
                f"{self.base}/composite",
                method="POST",
                headers={"Content-Type": "application/json"},
                body=body.encode(),
            )
            d = json_value(raw)
            rs = d.get("compositeResponse") if isinstance(d, dict) else None
            if not isinstance(rs, list) or len(rs) != len(batch):
                failed |= {n for n, _, _ in batch}
                continue
            _read_composite(batch, rs, got, failed)
        return got, failed

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        """The mapped users who may see the record, or all its parents, under record access."""
        m = KEY_RE.fullmatch(scope)
        rec = self._index(http).get(scope) if m else None
        if rec is None:
            raise NotFound
        parents = [scope] if rec.kind in ("opp", "case") else list(rec.parents)
        users = self._mapped_users(http)
        readers: set[str] = set()
        if users:
            idx = self._index(http)
            self._fill(http, [idx[p].id for p in parents], users)
            for p in parents:
                pr = idx[p]
                ok = self._fls(http, pr.kind)
                readers |= {u for u in users if u in ok and self._ura.get((u, pr.id))}
        return conn.acl_unless_unchanged(
            scope,
            (conn.principal(self.cid, "u", u) for u in readers),
            etag,
            digest_of(*sorted(readers)),
        )

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One stream page per call, the streams in a fixed order. The cursor is JSON: the position
        in this round and, per stream, the `(SystemModstamp, Id)` last seen (or, for deletions, the
        window). A stream with nothing still moves the position."""
        idx = self._index(http)
        streams = [s for s in STREAMS if self._on(s)]
        if not streams:
            return [], None, False
        st = _cursor(cursor)
        pos = st["p"] if 0 <= st["p"] < len(streams) else 0
        name = streams[pos]
        ss = st["s"].setdefault(name, {})
        n = max(1, min(PER, limit))
        got, done = (self._deleted if name == "del" else self._stream)(http, name, ss, n, idx)
        pos += done
        more = pos < len(streams)
        st["p"] = pos if more else 0
        return got, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _stream(self, http, name: str, ss: dict, n: int, idx: dict[str, Rec]):
        mine = [r for r in idx.values() if r.kind == ("case" if name == "cc" else name)]
        if not self._stream_start(http, name, ss, mine):
            return [], 1
        t, i = ss["t"], ss["i"]
        rows = self._soql(
            http,
            f"SELECT {COLS[name]} FROM {TABLE[name]} WHERE (SystemModstamp > "
            f"{t} OR (SystemModstamp = {t} AND Id > '{i}')) "
            f"ORDER BY SystemModstamp, Id LIMIT {n}",
        )
        comments = self._comments(http, rows) if name == "case" else {}
        out = self._stream_changes(name, rows, ss, idx, comments)
        return list(out.values()), 0 if len(rows) >= n else 1

    def _stream_start(self, http, name: str, ss: dict, mine: list[Rec]) -> bool:
        """Make sure the stream has a valid `(time, id)` start. False: nothing to read yet (no
        mirrored parent to start from)."""
        if LIT_RE.fullmatch(str(ss.get("t", ""))) and (ss.get("i") == "" or _id(ss.get("i"))):
            return True
        ss.clear()
        if name == "cc":  # comments before this sync are in the Case items it reads
            ss["t"], ss["i"] = _lit(_now(http)), ""
        elif mine:
            ss["t"], ss["i"] = _lit(min(r.ts for r in mine)), ""
        else:
            return False
        return True

    def _stream_changes(
        self, name: str, rows: list[dict], ss: dict, idx: dict[str, Rec], comments: dict
    ) -> dict[str, conn.Change]:
        """The changes of a page of rows, by key; moves the stream's `(time, id)` past each row."""
        out: dict[str, conn.Change] = {}
        for r in rows:
            rid, mod = _id(r.get("Id")), _ts(r.get("SystemModstamp"))
            if rid is None or mod is None:
                continue
            ss["t"], ss["i"] = _lit(mod), rid
            key = f"{name}:{rid}"
            if name == "cc":
                key = f"case:{_text(r.get('ParentId'))}"
            if key not in idx:
                continue
            if name in ("opp", "case", "note", "email"):
                self._texts[key] = self._item(name, r, comments.get(rid, []))
            out[key] = conn.Change(key, key, updated=mod.isoformat())
        return out

    def _comments(self, http, cases: list[dict]) -> dict[str, list[dict]]:
        ids = [i for r in cases if (i := _id(r.get("Id")))]
        out: dict[str, list[dict]] = {}
        if ids:
            for r in self._soql(
                http,
                "SELECT Id, ParentId, CommentBody, CreatedDate FROM "
                f"CaseComment WHERE ParentId IN ({_quoted(ids)}) "
                "ORDER BY CreatedDate ASC, Id ASC",
            ):
                out.setdefault(_text(r.get("ParentId")), []).append(r)
        return {k: v[-COMMENTS_MAX:] for k, v in out.items()}

    def _item(self, kind: str, r: dict, comments: list[dict]) -> conn.ItemText:
        rid, url = r["Id"], f"https://{self.host}/{r['Id']}"
        mod = (_ts(r.get("SystemModstamp")) or _utcnow()).isoformat()
        author, origin = "", "member"
        if kind == "opp":
            title = _text(r.get("Name"))
            body = _lines(
                ("Stage", r.get("StageName")),
                ("Close date", r.get("CloseDate")),
                ("Next step", r.get("NextStep")),
            ) + _desc(r)
        elif kind == "case":
            title, origin = _text(r.get("Subject")), "external"
            body = _lines(("Case", r.get("CaseNumber")), ("Status", r.get("Status"))) + _desc(r)
            for c in comments:
                body += "\n\nComment: " + _text(c.get("CommentBody"))
        elif kind == "note":
            title, body = _text(r.get("Title")), _text(r.get("Body"))
        else:  # an email: its sender is outside the team
            title, origin, author = _text(r.get("Subject")), "external", _text(r.get("FromName"))
            body = _text(r.get("TextBody"))
        return conn.ItemText(
            f"{kind}:{rid}",
            f"{kind}:{rid}",
            kind,
            title or "(no title)",
            body,
            url,
            author,
            origin,
            mod,
        )

    def _deleted(self, http, name: str, ss: dict, n: int, idx: dict[str, Rec]):
        """Deletions since the last window, from `getDeleted`. The window is fixed while its list is
        paged, so a long list is read in slices and nothing is lost between two calls."""
        win = _deleted_window(ss, _now(http))
        if win is None:
            return [], 1
        keys = self._deleted_keys(http, win)
        off = ss.get("o") if isinstance(ss.get("o"), int) else 0
        out = [conn.Change(k, "", deleted=True) for k in keys[off : off + n]]
        if off + n < len(keys):
            ss["o"] = off + n
            return out, 0
        ss["e"] = win[1]
        ss.pop("w", None)
        ss.pop("o", None)
        return out, 1

    def _deleted_keys(self, http, win: list[str]) -> list[str]:
        """The keys of the records deleted inside the window, sorted."""
        keys: list[str] = []
        for kind in DELETABLE:
            if not self._on(kind):
                continue
            _, _, raw = self._call(
                http,
                f"{self.base}/sobjects/{SOBJ[kind]}/deleted/?start="
                f"{quote(win[0])}&end={quote(win[1])}",
            )
            d = json_value(raw)
            rows = d.get("deletedRecords") if isinstance(d, dict) else None
            if not isinstance(rows, list):
                raise SyncError("bad_answer")
            keys += [f"{kind}:{i}" for r in rows if isinstance(r, dict) and (i := _id(r.get("id")))]
        return sorted(set(keys))

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        """The record's text, or None when it is gone or not mirrored."""
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        self._guard(http)
        if not m or not self._on(m[1]):
            return None
        kind, rid = m[1], m[2]
        if kind == "cnote":
            rows = self._soql(http, f"SELECT {COLS[kind]} FROM ContentNote WHERE Id = '{rid}'")
            if not rows:
                return None
            if rows[0].get("Id") != rid:
                raise SyncError("bad_answer")
            _, _, raw = self._call(http, f"{self.base}/sobjects/ContentNote/{rid}/Content")
            return conn.ItemText(
                key,
                key,
                "cnote",
                _text(rows[0].get("Title")) or "(no title)",
                _html(raw),
                f"https://{self.host}/{rid}",
                "",
                "member",
                (_ts(rows[0].get("SystemModstamp")) or _utcnow()).isoformat(),
            )
        rows = self._soql(http, f"SELECT {COLS[kind]} FROM {SOBJ[kind]} WHERE Id = '{rid}'")
        if not rows or (kind == "note" and rows[0].get("IsPrivate") is not False):
            return None  # gone upstream, or a private note: never stored
        if rows[0].get("Id") != rid:
            raise SyncError("bad_answer")
        comments = self._comments(http, rows).get(rid, []) if kind == "case" else []
        return self._item(kind, rows[0], comments)

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Active users by username and email, for the identity mapping."""
        out: list[tuple[str, str, str]] = []
        for i, r in sorted(self._active(http).items()):
            for how, field in (
                ("login", "Username"),
                ("email", "Email"),
                ("idp", "FederationIdentifier"),
            ):
                if isinstance(v := r.get(field), str) and v.strip():
                    out.append((i, how, v))
        return out


def _deleted_window(ss: dict, now: datetime) -> list[str] | None:
    """The `[start, end]` window the deletions are read for, fixed while its list is paged. None:
    nothing to read this call (the first call, or less than a minute since the last window)."""
    win = ss.get("w")
    if isinstance(win, list) and len(win) == 2 and all(_ts(x) for x in win):
        return win
    end = _ts(ss.get("e"))
    if end is None:  # first call: nothing is stored yet, so nothing can have been deleted
        ss["e"] = _lit(now)
        return None
    start = max(end, now - timedelta(days=29))
    if now - start < timedelta(minutes=1):
        return None
    ss["w"], ss["o"] = [_lit(start), _lit(now)], 0
    return ss["w"]


def _ura_subrequests(chunks: list[list[str]], users: list[str]) -> list[tuple[int, str, dict]]:
    """One `UserRecordAccess` query per (chunk, user), as `(chunk number, user, subrequest)`."""
    subs: list[tuple[int, str, dict]] = []
    for n, chunk in enumerate(chunks):
        for u in users:
            q = (
                "SELECT RecordId, HasReadAccess FROM UserRecordAccess WHERE UserId = "
                f"'{u}' AND RecordId IN ({_quoted(chunk)})"
            )
            subs.append(
                (
                    n,
                    u,
                    {
                        "method": "GET",
                        "referenceId": f"q{len(subs)}",
                        "url": f"/services/data/{API}/query?q=" + quote(q, safe=""),
                    },
                )
            )
    return subs


def _read_composite(batch: list, rs: list, got: dict, failed: set[int]) -> None:
    """Add the readable `(user, record)` pairs of one Composite answer to `got`, and the chunk of
    each failed subrequest to `failed`."""
    by_ref = {r.get("referenceId"): r for r in rs if isinstance(r, dict)}
    for n, u, s in batch:
        r = by_ref.get(s["referenceId"]) or {}
        answer = r.get("body") if isinstance(r.get("body"), dict) else {}
        if r.get("httpStatusCode") != 200 or not isinstance(answer.get("records"), list):
            failed.add(n)
            continue
        for x in answer["records"]:
            if (
                isinstance(x, dict)
                and (rid := _id(x.get("RecordId")))
                and x.get("HasReadAccess") is True
            ):
                got[u, rid] = True


def _lines(*pairs) -> str:
    return "\n".join(f"{k}: {v}" for k, v in pairs if isinstance(v, str) and v.strip())


def _desc(r: dict) -> str:
    d = r.get("Description")
    return f"\n\n{d}" if isinstance(d, str) and d.strip() else ""


conn.register(
    "salesforce",
    check,
    make,
    defaults={"acl_every_minutes": 30, "reconcile_every_minutes": 60},
    email_verified=False,
)
