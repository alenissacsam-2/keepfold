"""The Google Drive connector (R47, plan 2.1): the files of the shared drives an admin lists, read
through a service account with domain-wide delegation (`conn_google.Google`), mirrored under
Drive's own sharing rules, failing closed. My Drive is out of 1.0 (L1).

What it mirrors: one item per file, key and scope `file:<fileId>` (the id is immutable), from the
listed shared drives only (`drives`). Text by type: Docs and Slides export as `text/plain`, Sheets
as `text/csv` (the first sheet), plain text and Markdown are read with `alt=media`, docx, pptx and
xlsx go through `conn_text.office`. Any other type, a file over 4 MB, an export Drive refuses and
an `alt=media` answer that redirects are not mirrored. At most `max_files` files (the oldest by
creation time: a new file never displaces an old one); the scopes pass refuses to add more.

Who may read a file (the ACL), from `permissions.list` (all pages, or the call raises):
- `user`: `u:<Directory user id>`, found by `emailAddress` in the Directory snapshot (an external or
  deleted account is not there and grants nothing); `group`: `g:<Directory group id>` (members come
  from the X1 `members` hook); `domain` with `allowFileDiscovery` for a domain the Directory marks
  verified: `d:<domain>`;
- nothing: `anyone`, a link-only domain permission, a target audience, `view=published` or
  `view=metadata`, a deleted account, an unknown type or role. `public` is never set, so `*` is
  never written (T23);
- direct and inherited permissions are one list. A file under a folder with
  `inheritedPermissionsDisabled` (limited access), or itself limited, is NOT mirrored; so is a file
  whose parent chain cannot be resolved up to a listed drive (a missing or odd parent, a cycle).

The subject is a Workspace user who is a Manager of each listed drive (so the permission lists are
whole) and holds read-only Directory roles; every token is limited to `drive.readonly` and the
Directory read scopes, so nothing can be written upstream.

Sync: the scopes pass lists the files of every drive (one `files.list`, folders included, so one
snapshot gives both the files and the folder map) and the folder chain is walked with a per-turn
memo, `files.get` for a folder the listing lacks. Changes: per drive, a first pass emits the
listing in file-id order (keyset, so an insert or a delete in between loses nothing) while the
start page token taken BEFORE the listing is kept, then `changes.list` from that token. A removed,
trashed, moved-out, unsupported or newly limited file is a deletion at once. A stale or refused
page token starts the drive over. Sharing edits may not show in `changes.list` (undocumented), so
the ACL pass re-reads every file each `acl_every_minutes` and a file not re-verified within
`stale_after_minutes` is invisible. Reconcile: a scope's key list is its own key while the file is
still listed and mirrorable; else empty.

Rate limits: Drive signals them with a 403 whose body names a rate reason (X2,
`conn_google.limited`).
A 403 on a file's export or download that is not a limit (export too large, download restricted)
skips that file when its metadata still reads; if the metadata is refused too, it is a real
`Denied`.

shortcut: the ACL pass costs one request per file per `acl_every_minutes`; 5000 files take about
nine 600-request turns, during which the changes pass waits (plan 2.1). The oversize and unsupported
files are fetched again at each reconcile heal; no memo is kept.

Drive's docs read for this module (10 Dec 2026):
- https://developers.google.com/workspace/drive/api/reference/rest/v3/files  (File fields)
- https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list
- https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export
- https://developers.google.com/workspace/drive/api/reference/rest/v3/permissions/list
- https://developers.google.com/workspace/drive/api/reference/rest/v3/changes/list
- https://developers.google.com/workspace/drive/api/reference/rest/v3/changes/getStartPageToken
- https://developers.google.com/workspace/drive/api/guides/limited-expansive-access
- https://developers.google.com/workspace/drive/api/guides/about-shareddrives
- https://developers.google.com/workspace/drive/api/guides/handle-errors

Every upstream string is untrusted: the framework strips and caps it. Errors are reason words; this
module never logs and never formats a URL, a token or an answer into a message."""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import quote, urlencode

from keepfold_business import conn, conn_google, conn_text
from keepfold_business.conn_google import Google
from keepfold_business.conn_sync import ANSWER_MAX, Denied, NotFound, SyncError, Transient

API = "https://www.googleapis.com/drive/v3"
HOSTS = (*conn_google.HOSTS, "www.googleapis.com")
LIST_PAGE = 1000
PERM_PAGE = 100
MAX_PAGES = 200  # a list longer than this many pages is an error, never a silent cut
MAX_CHAIN = 100  # folder levels walked up from a file
PER = 50  # the framework's changes page

DRIVE_RE = re.compile(r"[A-Za-z0-9_\-]{8,64}")
FILE_RE = re.compile(r"[A-Za-z0-9_\-]{1,128}")
SCOPE_RE = re.compile(r"file:([A-Za-z0-9_\-]{1,128})")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z")

FOLDER = "application/vnd.google-apps.folder"
EXPORT = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.presentation": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
}
PLAIN = frozenset({"text/plain", "text/markdown", "text/x-markdown"})
OFFICE = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}
READ_ROLES = frozenset({"owner", "organizer", "fileOrganizer", "writer", "commenter", "reader"})
SKIP_FETCH = frozenset({"too_large", "redirect"})  # `Transient` words that mean "not this file"

FILE_FIELDS = (
    "id,name,mimeType,parents,size,modifiedTime,createdTime,webViewLink,trashed,"
    "driveId,inheritedPermissionsDisabled,lastModifyingUser(emailAddress)"
)


# ---- config ------------------------------------------------------------------------------------

OWN = conn_google.ACCOUNT_KEYS | {"drives", "max_files"}


def check(rest: dict) -> dict:
    """The kind's own keys: the service account (`conn_google.check_account`), `drives` (1 to 50
    shared drive ids, required: no drive listed, nothing mirrored) and `max_files` (up to 5000)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_google.check_account(
        {k: v for k, v in rest.items() if k in conn_google.ACCOUNT_KEYS}
    )
    drives = rest.get("drives")
    if (
        not isinstance(drives, list)
        or not 1 <= len(drives) <= 50
        or not all(isinstance(d, str) and DRIVE_RE.fullmatch(d) for d in drives)
    ):
        raise ValueError("drives is a list of 1 to 50 shared drive ids")
    out["drives"] = sorted(set(drives))
    out["max_files"] = conn._int("max_files", rest.get("max_files", 5000), 1, 5000)
    return out


def make(cfg: dict) -> Drive:
    return Drive(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _obj(raw: bytes) -> dict:
    try:
        d = json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None
    if not isinstance(d, dict):
        raise SyncError("bad_answer")
    return d


def _tok(v) -> str:
    if not isinstance(v, str) or not TOKEN_RE.fullmatch(v):
        raise SyncError("bad_answer")
    return v


def _stamp(s) -> str:
    return s if isinstance(s, str) and TIME_RE.fullmatch(s) else ""


def _fid(key) -> str | None:
    m = SCOPE_RE.fullmatch(key) if isinstance(key, str) else None
    return m[1] if m else None


def _row(f) -> dict | None:
    """One File resource as the fields this module uses, or None for a malformed one."""
    if not isinstance(f, dict):
        return None
    fid, mime, name = f.get("id"), f.get("mimeType"), f.get("name")
    if not (isinstance(fid, str) and FILE_RE.fullmatch(fid) and isinstance(mime, str)):
        return None
    parents, size = f.get("parents"), f.get("size")
    who = f.get("lastModifyingUser")
    mail = who.get("emailAddress") if isinstance(who, dict) else None
    link = f.get("webViewLink")
    drive = f.get("driveId")
    return {
        "id": fid,
        "mime": mime,
        "name": name if isinstance(name, str) else "",
        "parents": parents
        if isinstance(parents, list)
        and all(isinstance(p, str) and FILE_RE.fullmatch(p) for p in parents)
        else [],
        "size": int(size) if isinstance(size, str) and size.isdigit() else None,
        "modified": _stamp(f.get("modifiedTime")),
        "created": _stamp(f.get("createdTime")),
        "link": link if isinstance(link, str) and link.startswith("https://") else "",
        "trashed": f.get("trashed") is True,
        "limited": f.get("inheritedPermissionsDisabled") is True,
        "drive": drive if isinstance(drive, str) else "",
        "by": mail.lower() if isinstance(mail, str) else "",
    }


def _how(r: dict) -> str | None:
    """How a file's text is read, or None when the file is not mirrored (type or size)."""
    m, big = r["mime"], (r["size"] or 0) > ANSWER_MAX
    if m in EXPORT:
        return "export"
    if m in OFFICE and not big:
        return "office"
    return "media" if m in PLAIN and not big else None


def _folder_info(r: dict) -> tuple[str, bool] | None:
    """`(parent id or "", limited)` of a live folder row; None for anything else or a folder with
    more than one parent (a shared drive has one)."""
    ok = r["mime"] == FOLDER and not r["trashed"] and len(r["parents"]) <= 1
    return (r["parents"][0] if r["parents"] else "", r["limited"]) if ok else None


def _cursor(raw) -> dict:
    """`{"p": position in this round, "d": {drive: {"t": page token} | {"i": start token, "a":
    last listed file id}}}`: anything odd is dropped, which only restarts that drive."""
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    out: dict = {}
    for k, v in (d["d"] if isinstance(d.get("d"), dict) else {}).items():
        if not (isinstance(k, str) and DRIVE_RE.fullmatch(k) and isinstance(v, dict)):
            continue
        t, i, a = v.get("t"), v.get("i"), v.get("a")
        if isinstance(t, str) and TOKEN_RE.fullmatch(t):
            out[k] = {"t": t}
        elif isinstance(i, str) and TOKEN_RE.fullmatch(i):
            out[k] = {"i": i, "a": a if isinstance(a, str) and FILE_RE.fullmatch(a) else ""}
    return {
        "p": d["p"] if isinstance(d.get("p"), int) and not isinstance(d["p"], bool) else 0,
        "d": out,
    }


# ---- the connector ---------------------------------------------------------------------------


class Drive:
    kind = "gdrive"

    def __init__(self, cfg: dict):
        self.cid, self.g = cfg["cid"], Google(cfg)
        self.drives = tuple(sorted(cfg["drives"]))
        self.max_files = cfg.get("max_files", 5000)
        self._list: list[dict] | None = None  # this turn's mirrorable files, by file id
        self._folders: dict[str, tuple[str, bool] | None] = {}  # folder -> (parent, limited)
        self._meta: dict[str, dict] = {}  # items a changes page already carried

    def hosts(self) -> tuple[str, ...]:
        return HOSTS

    # -- the helper's hooks

    def auth(self, secret: bytes, http) -> dict[str, str]:
        return self.g.auth(secret, http)

    def limited(self, status: int, body: bytes) -> bool:
        return conn_google.limited(status, body)

    def members(self, http) -> list[tuple[str, str]]:
        return self.g.members(http)

    def identities(self, http) -> list[tuple[str, str, str]]:
        return self.g.identities(http)

    # -- calls

    def _call(self, http, path: str, q: dict) -> bytes:
        return self.g.request(http, f"{API}/{path}?{urlencode(q)}", scopes=conn_google.DRIVE_READ)[
            2
        ]

    def _all(self, http, path: str, key: str, q: dict) -> list[dict]:
        """Every row of a paged list or the call raises: a part is never returned (D6 rule 2)."""
        out: list[dict] = []
        token = None
        for _ in range(MAX_PAGES):
            d = _obj(self._call(http, path, {**q, **({"pageToken": token} if token else {})}))
            rows = d.get(key, [])
            if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
                raise SyncError("bad_answer")
            out += rows
            token = d.get("nextPageToken")
            if not token:
                return out
            _tok(token)
        raise SyncError("too_many_pages")

    def _meta_of(self, http, fid: str) -> dict | None:
        return _row(
            _obj(
                self._call(
                    http, f"files/{fid}", {"supportsAllDrives": "true", "fields": FILE_FIELDS}
                )
            )
        )

    # -- the folder chain (limited access)

    def _folder(self, http, fid: str) -> tuple[str, bool] | None:
        """`(parent id or "", limited)` of a folder, or None when it cannot be read as a live
        folder. Remembered for the turn; the listing fills it, `files.get` fills the gaps."""
        if fid not in self._folders:
            try:
                r = self._meta_of(http, fid)
            except NotFound:
                r = None
            self._folders[fid] = _folder_info(r) if r else None
        return self._folders[fid]

    def _chain_ok(self, http, parents: list[str]) -> bool:
        """Does the parent chain reach a listed drive through folders none of which is limited? An
        unreadable, odd or looping chain is not ok: the file is not mirrored."""
        cur = parents[0] if len(parents) == 1 else ""
        seen: set[str] = set()
        while cur:
            if cur in self.drives:
                return True
            if cur in seen or len(seen) >= MAX_CHAIN:
                return False
            seen.add(cur)
            info = self._folder(http, cur)
            if info is None or info[1]:
                return False
            cur = info[0]
        return False

    def _mirrored(self, http, r: dict) -> bool:
        return bool(
            r["drive"] in self.drives
            and not r["trashed"]
            and not r["limited"]
            and _how(r)
            and self._chain_ok(http, r["parents"])
        )

    # -- the files of the listed drives

    def _listing(self, http) -> list[dict]:
        """Every mirrorable file of every listed drive, by file id, cut at `max_files`; or the call
        raises (a drive that will not list whole gives no listing, never a part)."""
        if self._list is None:
            rows: dict[str, dict] = {}
            for d in self.drives:
                for f in self._all(
                    http,
                    "files",
                    "files",
                    {
                        "corpora": "drive",
                        "driveId": d,
                        "includeItemsFromAllDrives": "true",
                        "supportsAllDrives": "true",
                        "q": "trashed = false",
                        "pageSize": LIST_PAGE,
                        "fields": f"nextPageToken,files({FILE_FIELDS})",
                    },
                ):
                    if (r := _row(f)) is not None and r["drive"] == d:
                        rows[r["id"]] = r
            for r in rows.values():  # the whole folder map first: a chain never meets a gap
                if r["mime"] == FOLDER:
                    self._folders[r["id"]] = _folder_info(r)
            keep = sorted(
                (r for r in rows.values() if self._mirrored(http, r)),
                key=lambda r: (r["created"], r["id"]),
            )[: self.max_files]
            self._list = sorted(keep, key=lambda r: r["id"])
        return self._list

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"file:{r['id']}", False) for r in self._listing(http)]

    def keys(self, http, scope: str) -> list[str]:
        fid = _fid(scope)
        if fid is None:
            raise NotFound
        return [scope] if any(r["id"] == fid for r in self._listing(http)) else []

    # -- who may read

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        fid = _fid(scope)
        if fid is None:
            raise NotFound
        snap = self.g.snapshot(http)
        readers: set[str] = set()
        for p in self._all(
            http,
            f"files/{fid}/permissions",
            "permissions",
            {
                "supportsAllDrives": "true",
                "includePermissionsForView": "published",
                "pageSize": PERM_PAGE,
                "fields": "nextPageToken,permissions(id,type,emailAddress,domain,"
                "allowFileDiscovery,deleted,view,role)",
            },
        ):
            if (who := self._reader(snap, p)) is not None:
                readers.add(who)
        digest = hashlib.blake2b("\0".join(sorted(readers)).encode(), digest_size=16).hexdigest()
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    def _reader(self, snap, p: dict) -> str | None:
        """The principal one permission grants, or None (see the module docstring)."""
        if p.get("deleted") is True or p.get("view") or p.get("role") not in READ_ROLES:
            return None
        typ = p.get("type")
        try:
            if typ == "user" and (uid := snap.user_id(p.get("emailAddress"))):
                return conn.principal(self.cid, "u", uid)
            if typ == "group" and (gid := snap.group_id(p.get("emailAddress"))):
                return conn.principal(self.cid, "g", gid)
            if (
                typ == "domain"
                and p.get("allowFileDiscovery") is True
                and snap.verified(p.get("domain"))
            ):
                return conn.principal(self.cid, "d", p["domain"].lower())
        except ValueError:  # a name that does not fit a principal grants nothing
            return None
        return None

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One page of one drive per call, drives in id order. The cursor is JSON, see `_cursor`."""
        self._meta.clear()
        st = _cursor(cursor)
        pos = st["p"] if 0 <= st["p"] < len(self.drives) else 0
        drive = self.drives[pos]
        ds = st["d"].setdefault(drive, {})
        if "t" in ds:
            got, done = self._tail(http, drive, ds, limit)
        elif "i" in ds:
            got, done = self._first(http, drive, ds, limit)
        else:  # the token comes BEFORE the listing, so a change in between is replayed
            tok = _obj(
                self._call(
                    http, "changes/startPageToken", {"driveId": drive, "supportsAllDrives": "true"}
                )
            ).get("startPageToken")
            ds.update(i=_tok(tok), a="")
            got, done = [], False
        pos += done
        more = pos < len(self.drives)
        st["p"] = pos if more else 0
        st["d"] = {d: v for d, v in st["d"].items() if d in self.drives}
        return got, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _first(self, http, drive: str, ds: dict, limit: int):
        """The listing, in file-id order after the last id given (a keyset: an insert or a delete
        between two calls loses no file), then the page token from the start of it."""
        todo = [r for r in self._listing(http) if r["drive"] == drive and r["id"] > ds["a"]]
        out = []
        for r in todo[:limit]:
            self._meta[f"file:{r['id']}"] = r
            out.append(conn.Change(f"file:{r['id']}", f"file:{r['id']}", updated=r["modified"]))
        if len(todo) > limit:
            ds["a"] = todo[limit - 1]["id"]
            return out, False
        tok = ds["i"]
        ds.clear()
        ds["t"] = tok
        return out, True

    def _tail(self, http, drive: str, ds: dict, limit: int):
        try:
            d = _obj(
                self._call(
                    http,
                    "changes",
                    {
                        "pageToken": ds["t"],
                        "driveId": drive,
                        "includeItemsFromAllDrives": "true",
                        "supportsAllDrives": "true",
                        "includeRemoved": "true",
                        "pageSize": limit,
                        "fields": f"nextPageToken,newStartPageToken,changes(changeType,fileId,remov"
                        f"ed,"
                        f"file({FILE_FIELDS}))",
                    },
                )
            )
        except Denied as e:
            if e.reason != "rejected":
                raise
            ds.clear()  # the token is refused (a 400): start the drive over, from a new listing
            return [], False
        rows = d.get("changes", [])
        if not isinstance(rows, list):
            raise SyncError("bad_answer")
        out = [ch for c in rows if (ch := self._change(http, c)) is not None]
        if d.get("nextPageToken"):
            ds["t"] = _tok(d["nextPageToken"])
            return out, False
        ds["t"] = _tok(d.get("newStartPageToken"))
        return out, True

    def _change(self, http, c) -> conn.Change | None:
        fid = c.get("fileId") if isinstance(c, dict) else None
        if not (isinstance(fid, str) and FILE_RE.fullmatch(fid)) or c.get("changeType") not in (
            None,
            "file",
        ):
            return None  # a change of the drive itself, not of a file
        key = f"file:{fid}"
        r = None if c.get("removed") is True else _row(c.get("file"))
        if r is None or r["id"] != fid or not self._mirrored(http, r):
            return conn.Change(key, key, deleted=True)  # gone, trashed, moved out, unsupported,
        self._meta[key] = r  # or under limited access: it must not stay
        return conn.Change(key, key, updated=r["modified"])

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        fid = _fid(key)
        if fid is None or key != f"file:{fid}":
            return None
        r = self._meta.pop(key, None) or self._meta_of(http, fid)
        if r is None or r["id"] != fid or not self._mirrored(http, r):
            return None
        body = self._body(http, r)
        if body is None:
            return None
        member = bool(r["by"] and self.g.snapshot(http).verified(r["by"].rpartition("@")[2]))
        return conn.ItemText(
            key,
            key,
            "file",
            r["name"] or fid,
            body,
            r["link"],
            "",
            "member" if member else "external",
            r["modified"],
        )

    def _body(self, http, r: dict) -> str | None:
        how, fid = _how(r), quote(r["id"], safe="")
        url = (
            f"{API}/files/{fid}/export?{urlencode({'mimeType': EXPORT[r['mime']]})}"
            if how == "export"
            else f"{API}/files/{fid}?alt=media&supportsAllDrives=true"
        )
        try:
            raw = self.g.request(http, url, scopes=conn_google.DRIVE_READ)[2]
        except Denied:
            self._meta_of(http, r["id"])  # a real refusal raises here too; if the metadata reads,
            return None  # only this file's content is refused (too big to export, download barred)
        except Transient as e:
            if e.reason in SKIP_FETCH:
                return None
            raise
        if how == "office":
            return conn_text.office("f" + OFFICE[r["mime"]], raw)
        return raw.decode("utf-8", "replace").lstrip("\ufeff")


conn.register("gdrive", check, make)
