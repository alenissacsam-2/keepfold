"""The Google Meet connector (R51 half A, plan 2.2): the transcripts and Gemini notes of the
meetings the listed organizers held, which Meet saves as Google Docs in the organizer's Drive.
Read through a service account with domain-wide delegation (`conn_google.Google`), one delegated
token per organizer, mirrored under the Doc's own Drive permissions, failing closed.

What it mirrors: one item per Doc, key and scope `doc:<Drive file id>`: the Doc's text (Drive
export, `text/plain`) under a header with the meeting code and the start and end time. Not
mirrored: recordings (MP4), transcript entries (the API deletes them after 30 days), chat and
participant lists. `organizers` lists 1 to 500 Directory emails; an organizer the Directory does
not know as an active user is skipped (nothing of it is mirrored, and its items go), and so is one
whose Meet or Drive access is refused (`Denied` when its records are listed). `notes` (default
false) also mirrors Gemini notes: plan 6 leaves open whether `smartNotes` is generally available in
v2, so the fail-closed reading is that it is off until an admin turns it on; a 404 on its list is
"no notes".

Which Docs: for each organizer, `conferenceRecords.list` (`end_time` within the horizon, 365 days
or `max_age_days`), then `transcripts.list` (and `smartNotes.list`) per record. An artifact counts
when its `state` is `FILE_GENERATED` and it names a Drive file in `docsDestination.document`. That
file is read with `files.get` AS the organizer and kept only when it is a Google Doc, not trashed
and has exactly one owner, the organizer (a file in a shared drive has no owner, so it is left out).
The owner check also drops a record an organizer only attended: the Doc is the host's, and it is
mirrored under the host if the host is listed.

Who may read a Doc (the ACL): its own Drive `permissions.list`, read as its owner so the list is
whole (all pages, or the call raises, so a partial list writes nothing, T37), mapped by
`conn_gdrive.Drive._reader` (imported, not copied): a user with a Directory id as `u:`, a group as
`g:` (members come from the X1 hook), a verified discoverable domain as `d:`. Anyone, anyone with
the link, a link-only domain, a deleted account and an outside user grant nobody. `public` is never
set. The ACL pass reads the file again, so a trashed Doc or one whose owner changed is gone (T36).

Sync. The records of an organizer are resolved once and a finished record is remembered in this
process (`_FINAL`): a restart only costs a relist. A record whose artifacts are `STARTED` or
`ENDED` is not finished: it is kept in the cursor's pending list (200 at most) and asked again until
it is, or for 7 days; a record with no artifact at all is asked again for 2 hours after it ended.
The cursor is JSON, `{"p": position, "o": {Directory user id: {"e": end of the last record handed
out, "n": its name, "p": {pending record: [end, doc ids already handed out]}, "d": Drive changes
page token}}}`: records are handed out in (end, name) order, so none is lost or repeated. The
Drive token is taken BEFORE the first listing, so an edit in between is replayed. Edits and
deletions of a mirrored Doc come from `changes.list` of its organizer, filtered to mirrored Doc
ids (a trashed or removed Doc is deleted at once); a refused token starts over. Reconcile keeps
the default 1440 minutes: the Drive feed reports deletes.

Auth: the helper's service account. Meet calls ask for `meetings.space.readonly` only, Drive calls
for `drive.readonly` only, each as the organizer; the Directory calls use the configured admin.

Rate limits: Meet and Drive answer 429, or 403 with a rate reason in the body
(`conn_google.limited`, X2).

shortcut: a restart forgets finished records, so the first turns after it spend requests listing
and resolving them again (a record costs two to four requests); the budget ends the turn and the
memo keeps what was done.
shortcut: a Doc trashed and then restored stays out until the next restart (`_DEAD`); an edit made
while a refused Drive token started over is picked up when the Doc is next fetched.

Google's docs read for this module (11 Dec 2026):
developers.google.com/workspace/meet/api/guides/artifacts, .../authenticate-authorize,
.../reference/rest/v2/conferenceRecords/list, .../conferenceRecords.transcripts/list,
.../drive/api/reference/rest/v3/files/get, .../files/export, .../permissions/list,
.../changes/list, .../changes/getStartPageToken.
Every upstream string is untrusted: the framework strips and caps it. Errors are reason words;
this module never logs and never formats a URL, a token, an address or an answer into a message."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

from keepfold_business import conn, conn_gdrive, conn_google
from keepfold_business.conn_answer import digest_of, json_object, load_cursor
from keepfold_business.conn_google import Google
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient, http_now

MEET_API = "https://meet.googleapis.com/v2"
DRIVE_API = "https://www.googleapis.com/drive/v3"
HOSTS = (*conn_google.HOSTS, "meet.googleapis.com", "www.googleapis.com")
LIST_PAGE = 100  # conferenceRecords.list: at most 100 a page
PERM_PAGE = 100
MAX_PAGES = 200  # a list longer than this many pages is an error, never a silent cut
HORIZON_DAYS = 365
PENDING_DAYS = 7  # a record with an unfinished artifact is asked again this long
GRACE = timedelta(hours=2)  # a record with no artifact yet may still get one this long
MAX_PENDING = 200
READY = "FILE_GENERATED"
OPEN_STATES = frozenset({"STARTED", "ENDED"})
GOOGLE_DOC = "application/vnd.google-apps.document"
SKIP_FETCH = frozenset({"too_large", "redirect"})  # `Transient` words that mean "not this Doc"

REC_RE = re.compile(r"conferenceRecords/[A-Za-z0-9_\-]{1,64}")
SPACE_RE = re.compile(r"spaces/[A-Za-z0-9_\-]{1,64}")
DOC_RE = re.compile(r"[A-Za-z0-9_\-]{1,128}")
SCOPE_RE = re.compile(r"doc:([A-Za-z0-9_\-]{1,128})")
CODE_RE = re.compile(r"[a-z0-9\-]{1,32}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")

# (cid, Directory user id, notes) -> record name -> finished entry; memory only
_FINAL: dict[tuple[str, str, bool], dict[str, dict]] = {}
# (cid, Doc id) of Docs found trashed, moved or not owned any more; memory only
_DEAD: set[tuple[str, str]] = set()


# ---- config ------------------------------------------------------------------------------------

OWN = conn_google.ACCOUNT_KEYS | {"organizers", "notes"}


def check(rest: dict) -> dict:
    """The kind's own keys: the service account (`conn_google.check_account`), `organizers` (1 to
    500 Directory emails, required: no organizer listed, nothing mirrored) and `notes` (true or
    false, default false: also mirror Gemini notes)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_google.check_account(
        {k: v for k, v in rest.items() if k in conn_google.ACCOUNT_KEYS}
    )
    orgs = rest.get("organizers")
    if (
        not isinstance(orgs, list)
        or not 1 <= len(orgs) <= 500
        or not all(isinstance(o, str) and conn_google.EMAIL_RE.fullmatch(o.lower()) for o in orgs)
    ):
        raise ValueError("organizers is a list of 1 to 500 email addresses")
    out["organizers"] = sorted({o.lower() for o in orgs})
    notes = rest.get("notes", False)
    if not isinstance(notes, bool):
        raise ValueError("notes must be true or false")
    out["notes"] = notes
    return out


def make(cfg: dict) -> Meet:
    return Meet(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _str(v) -> str:
    return v if isinstance(v, str) else ""


def _tok(v) -> str:
    if not isinstance(v, str) or not TOKEN_RE.fullmatch(v):
        raise SyncError("bad_answer")
    return v


def _stamp(s) -> str:
    """A fixed-width UTC stamp, so strings compare as times; "" for anything that is not one."""
    try:
        t = datetime.fromisoformat(s)
    except ValueError, TypeError:
        return ""
    return (
        (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp)


def _fid(key) -> str | None:
    m = SCOPE_RE.fullmatch(key) if isinstance(key, str) else None
    return m[1] if m else None


def _pending_ok(val) -> bool:
    """Is this a saved pending record: `[end stamp, [Doc ids already handed out]]`?"""
    return bool(
        isinstance(val, list)
        and len(val) == 2
        and isinstance(val[0], str)
        and _stamp(val[0]) == val[0]
        and isinstance(val[1], list)
        and all(isinstance(i, str) and DOC_RE.fullmatch(i) for i in val[1])
    )


def _organizer_place(v: dict) -> dict:
    """One organizer's saved place, with whatever of it is odd dropped."""
    e, n, p, t = v.get("e"), v.get("n"), v.get("p"), v.get("d")
    ok = (
        isinstance(e, str)
        and (e == "" or _stamp(e) == e)
        and isinstance(n, str)
        and (n == "" or REC_RE.fullmatch(n))
    )
    pend = {
        name: val
        for name, val in (p if isinstance(p, dict) else {}).items()
        if REC_RE.fullmatch(name) and _pending_ok(val)
    }
    return {
        "e": e if ok else "",
        "n": n if ok else "",
        "p": dict(list(pend.items())[:MAX_PENDING]),
        **({"d": t} if isinstance(t, str) and TOKEN_RE.fullmatch(t) else {}),
    }


def _cursor(raw) -> dict:
    """`{"p": position, "o": {user id: {"e", "n", "p", "d"}}}`: anything odd is dropped, which
    only restarts that organizer (a damaged keyset restarts the records, never loses one)."""
    d = load_cursor(raw)
    out: dict = {}
    for k, v in (d["o"] if isinstance(d.get("o"), dict) else {}).items():
        if isinstance(k, str) and conn.EXT_RE.fullmatch(k) and isinstance(v, dict):
            out[k] = _organizer_place(v)
    pos = d.get("p")
    return {"p": pos if isinstance(pos, int) and not isinstance(pos, bool) else 0, "o": out}


# ---- the connector ---------------------------------------------------------------------------


class Meet(conn_google.GoogleGroupHooks):
    kind = "gmeet"

    def __init__(self, cfg: dict):
        self.cid, self.g = cfg["cid"], Google(cfg)
        self.organizers = tuple(sorted(cfg["organizers"]))
        self.notes = cfg.get("notes", False)
        self.horizon = timedelta(days=cfg.get("max_age_days") or HORIZON_DAYS)
        self._rec_memo: dict[str, list[dict]] = {}  # this turn's record listings, by user id
        self._res_memo: dict[tuple[str, str], dict] = {}  # this turn's resolved records
        self._org_memo: dict[str, list[dict]] = {}
        self._docs_memo: dict[str, dict] | None = None

    def hosts(self) -> tuple[str, ...]:
        return HOSTS

    # -- calls (each as the organizer, with the one scope that call needs)

    def _meet(self, http, email: str, path: str, q: dict | None = None) -> bytes:
        url = f"{MEET_API}/{path}" + (f"?{urlencode(q)}" if q else "")
        return self.g.request(http, url, scopes=conn_google.MEET_READ, subject=email)[2]

    def _drive(self, http, email: str, path: str, q: dict | None = None) -> bytes:
        url = f"{DRIVE_API}/{path}" + (f"?{urlencode(q)}" if q else "")
        return self.g.request(http, url, scopes=conn_google.DRIVE_READ, subject=email)[2]

    @staticmethod
    def _all(fetch: Callable[[dict], bytes], key: str, q: dict) -> list[dict]:
        """Every row of a paged list or the call raises: a part is never returned (D6 rule 2)."""
        out: list[dict] = []
        token = None
        for _ in range(MAX_PAGES):
            d = json_object(fetch({**q, **({"pageToken": token} if token else {})}))
            rows = d.get(key, [])
            if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
                raise SyncError("bad_answer")
            out += rows
            token = d.get("nextPageToken")
            if not token:
                return out
            _tok(token)
        raise SyncError("too_many_pages")

    # -- the organizers, their records and their Docs

    def _orgs(self, http) -> list[tuple[str, str]]:
        """`(Directory user id, email)` of each listed organizer the Directory knows as an active
        user, in id order."""
        snap = self.g.snapshot(http)
        return sorted((i, e) for e in self.organizers if (i := snap.user_id(e)))

    def _recs(self, http, org: tuple[str, str]) -> list[dict]:
        """The organizer's records that ended within the horizon, by (end, name)."""
        oid, email = org
        if oid not in self._rec_memo:
            since = _stamp((http_now(http) - self.horizon).isoformat())
            rows: dict[str, dict] = {}
            for d in self._all(
                lambda q: self._meet(http, email, "conferenceRecords", q),
                "conferenceRecords",
                {"filter": f'end_time>="{since}"', "pageSize": LIST_PAGE},
            ):
                name, end, space = d.get("name"), _stamp(d.get("endTime")), d.get("space")
                if isinstance(name, str) and REC_RE.fullmatch(name) and end:
                    rows[name] = {
                        "name": name,
                        "end": end,
                        "start": _stamp(d.get("startTime")),
                        "space": space
                        if isinstance(space, str) and SPACE_RE.fullmatch(space)
                        else "",
                    }
            self._rec_memo[oid] = sorted(rows.values(), key=lambda r: (r["end"], r["name"]))
        return self._rec_memo[oid]

    def _verify(self, http, email: str, doc: str) -> dict | None:
        """The Doc as the organizer sees it, or None unless it is a Google Doc, not trashed, with
        exactly one owner, the organizer. A Doc the organizer cannot read is not theirs."""
        try:
            d = json_object(
                self._drive(
                    http,
                    email,
                    f"files/{quote(doc, safe='')}",
                    {
                        "supportsAllDrives": "true",
                        "fields": "id,name,mimeType,trashed,modifiedTime,webViewLink,"
                        "owners(emailAddress)",
                    },
                )
            )
        except NotFound, Denied:
            return None
        owners = d.get("owners")
        if not (
            d.get("id") == doc
            and d.get("mimeType") == GOOGLE_DOC
            and d.get("trashed") is False
            and isinstance(owners, list)
            and len(owners) == 1
            and isinstance(owners[0], dict)
            and _str(owners[0].get("emailAddress")).lower() == email
        ):
            return None
        link = _str(d.get("webViewLink"))
        return {
            "name": _str(d.get("name")),
            "modified": _stamp(d.get("modifiedTime")),
            "link": link if link.startswith("https://") else "",
        }

    def _artifacts(self, http, email: str, record: str, *, path: str, key: str, kind: str):
        """`(ready Doc ids, any artifact seen, any still open)` of one artifact list."""
        try:
            rows = self._all(
                lambda q: self._meet(http, email, f"{record}/{path}", q),
                key,
                {"pageSize": LIST_PAGE},
            )
        except NotFound:  # a record gone, or a notes API that is not there: nothing to mirror
            return [], False, False
        docs, opened = [], False
        for r in rows:
            state, dest = r.get("state"), r.get("docsDestination")
            doc = dest.get("document") if isinstance(dest, dict) else None
            if state == READY and isinstance(doc, str) and DOC_RE.fullmatch(doc):
                docs.append((doc, kind))
            opened = opened or state in OPEN_STATES
        return docs, bool(rows), opened

    def _code(self, http, email: str, space: str) -> str:
        """The space's meeting code, best effort: a space the organizer cannot read has none."""
        if not space:
            return ""
        try:
            code = json_object(self._meet(http, email, space)).get("meetingCode")
        except NotFound, Denied:
            return ""
        return code if isinstance(code, str) and CODE_RE.fullmatch(code) else ""

    def _resolve(self, http, org: tuple[str, str], row: dict) -> dict:
        """One record as `{"final", "docs": [...]}`; a finished one is remembered in `_FINAL`."""
        oid, email = org
        done = _FINAL.get((self.cid, oid, self.notes), {}).get(row["name"])
        if done:
            return done
        if (oid, row["name"]) in self._res_memo:
            return self._res_memo[oid, row["name"]]
        found, seen, opened = self._artifacts(
            http, email, row["name"], path="transcripts", key="transcripts", kind="transcript"
        )
        if self.notes:
            more = self._artifacts(
                http, email, row["name"], path="smartNotes", key="smartNotes", kind="notes"
            )
            found, seen, opened = found + more[0], seen or more[1], opened or more[2]
        docs = []
        for doc, kind in found:
            if (meta := self._verify(http, email, doc)) is not None:
                docs.append({"id": doc, "kind": kind, "name": meta["name"], "link": meta["link"]})
        age = http_now(http) - _when(row["end"])
        final = age > timedelta(days=PENDING_DAYS) or (not opened and (seen or age > GRACE))
        code = self._code(http, email, row["space"]) if docs else ""
        entry = {
            "final": final,
            "start": row["start"],
            "end": row["end"],
            "code": code,
            "docs": docs,
        }
        if final:
            _FINAL.setdefault((self.cid, oid, self.notes), {})[row["name"]] = entry
        self._res_memo[oid, row["name"]] = entry
        return entry

    def _org_docs(self, http, org: tuple[str, str]) -> list[dict]:
        """Every Doc the organizer owns that a record of the horizon names; whole or raises. An
        organizer whose Meet access is refused has none."""
        oid, email = org
        if oid not in self._org_memo:
            out: list[dict] = []
            try:
                for row in self._recs(http, org):
                    e = self._resolve(http, org, row)
                    out += [
                        {
                            **d,
                            "oid": oid,
                            "email": email,
                            "start": e["start"],
                            "end": e["end"],
                            "code": e["code"],
                        }
                        for d in e["docs"]
                    ]
            except Denied:
                out = []
            self._org_memo[oid] = out
        return self._org_memo[oid]

    def _docs(self, http) -> dict[str, dict]:
        if self._docs_memo is None:
            out: dict[str, dict] = {}
            for org in self._orgs(http):
                for d in self._org_docs(http, org):
                    if (self.cid, d["id"]) not in _DEAD:
                        out.setdefault(d["id"], d)
            self._docs_memo = out
        return self._docs_memo

    # -- scopes, keys, ACL

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"doc:{d}", False) for d in sorted(self._docs(http))]

    def keys(self, http, scope: str) -> list[str]:
        fid = _fid(scope)
        if fid is None:
            raise NotFound
        return [scope] if fid in self._docs(http) else []

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        fid = _fid(scope)
        info = self._docs(http).get(fid) if fid else None
        if info is None:
            raise NotFound
        if self._verify(http, info["email"], fid) is None:  # trashed, moved or not theirs now
            _DEAD.add((self.cid, fid))
            raise NotFound
        snap = self.g.snapshot(http)
        readers: set[str] = set()
        for p in self._all(
            lambda q: self._drive(
                http, info["email"], f"files/{quote(fid, safe='')}/permissions", q
            ),
            "permissions",
            {
                "supportsAllDrives": "true",
                "includePermissionsForView": "published",
                "pageSize": PERM_PAGE,
                "fields": "nextPageToken,permissions(id,type,emailAddress,domain,"
                "allowFileDiscovery,deleted,view,role)",
            },
        ):
            if (who := conn_gdrive.Drive._reader(self, snap, p)) is not None:  # noqa: SLF001
                readers.add(who)
        digest = digest_of(*sorted(readers))
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One organizer per call, in id order: its new records, then its Drive changes."""
        st = _cursor(cursor)
        orgs = self._orgs(http)
        if not orgs:
            return [], json.dumps({"p": 0, "o": {}}), False
        pos = st["p"] if 0 <= st["p"] < len(orgs) else 0
        org = orgs[pos]
        ost = st["o"].setdefault(org[0], {"e": "", "n": "", "p": {}})
        try:
            got, done = self._step(http, org, ost, limit)
        except Denied:  # this organizer's access is refused: nothing of it, the others go on
            got, done = [], True
        pos += done
        more = pos < len(orgs)
        st["p"] = pos if more else 0
        st["o"] = {i: v for i, v in st["o"].items() if i in {o[0] for o in orgs}}
        return got, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _step(self, http, org: tuple[str, str], ost: dict, limit: int):
        out: list[conn.Change] = []
        if "d" not in ost:  # the token comes BEFORE the listing, so a change in between is replayed
            ost["d"] = self._start_token(http, org[1])
        if not self._records_step(http, org, ost, limit, out):
            return list({c.key: c for c in out}.values()), False
        done = self._drive_step(http, org, ost, max(limit - len(out), 1), out)
        return list({c.key: c for c in out}.values()), done

    @staticmethod
    def _change(doc: str, deleted: bool = False, updated: str = "") -> conn.Change:
        return conn.Change(f"doc:{doc}", f"doc:{doc}", deleted=deleted, updated=updated)

    def _start_token(self, http, email: str) -> str:
        """The Drive changes token for "now" (the next call lists what changes after it)."""
        answer = self._drive(http, email, "changes/startPageToken", {"supportsAllDrives": "true"})
        return _tok(json_object(answer).get("startPageToken"))

    def _records_step(self, http, org, ost: dict, limit: int, out: list) -> bool:
        """Pending records again, then the records after the keyset, in (end, name) order, while a
        page holds them. False: more are left, the cursor stays on the last one handed out."""
        if not self._pending_step(http, org, ost, out, limit):
            return False
        if not self._new_records_step(http, org, ost, out, limit):
            return False
        pend = ost["p"]
        for name in sorted(pend, key=lambda n: (pend[n][0], n))[: max(len(pend) - MAX_PENDING, 0)]:
            del pend[name]  # shortcut: the oldest pending record is let go past 200
        return True

    def _pending_step(self, http, org, ost: dict, out: list, limit: int) -> bool:
        """Pending records again: the Docs that became ready since. False: the page is full."""
        by = {r["name"]: r for r in self._recs(http, org)}
        pend = ost["p"]
        for name in sorted(pend, key=lambda n: (pend[n][0], n)):
            row = by.get(name)
            if row is None:
                del pend[name]
                continue
            ent = self._resolve(http, org, row)
            new = [d for d in ent["docs"] if d["id"] not in pend[name][1]]
            if out and len(out) + len(new) > limit:
                return False
            out += [self._change(d["id"], updated=ent["end"]) for d in new]
            if ent["final"]:
                del pend[name]
            else:
                pend[name] = [pend[name][0], [*pend[name][1], *(d["id"] for d in new)]]
        return True

    def _new_records_step(self, http, org, ost: dict, out: list, limit: int) -> bool:
        """The records after the keyset, in (end, name) order. False: the page is full."""
        pend = ost["p"]
        for row in self._recs(http, org):
            if (row["end"], row["name"]) <= (ost["e"], ost["n"]):
                continue
            ent = self._resolve(http, org, row)
            if out and len(out) + len(ent["docs"]) > limit:
                return False
            out += [self._change(d["id"], updated=ent["end"]) for d in ent["docs"]]
            ost["e"], ost["n"] = row["end"], row["name"]
            if not ent["final"]:
                pend[row["name"]] = [row["end"], [d["id"] for d in ent["docs"]]]
        return True

    def _drive_step(self, http, org, ost: dict, limit: int, out: list) -> bool:
        """One page of the organizer's Drive changes, filtered to mirrored Docs: True at the end."""
        email = org[1]
        mirrored = {d["id"] for d in self._org_docs(http, org)}
        try:
            d = json_object(
                self._drive(
                    http,
                    email,
                    "changes",
                    {
                        "pageToken": ost["d"],
                        "includeRemoved": "true",
                        "supportsAllDrives": "true",
                        "pageSize": min(limit, 100),
                        "fields": "nextPageToken,newStartPageToken,changes(fileId,removed,"
                        "file(id,trashed,modifiedTime))",
                    },
                )
            )
        except Denied as e:
            if e.reason != "rejected":
                raise
            ost["d"] = self._start_token(http, email)  # a refused token: start over
            return True
        rows = d.get("changes", [])
        if not isinstance(rows, list):
            raise SyncError("bad_answer")
        self._mirrored_changes(rows, mirrored, out)
        if d.get("nextPageToken"):
            ost["d"] = _tok(d["nextPageToken"])
            return False
        ost["d"] = _tok(d.get("newStartPageToken"))
        return True

    def _mirrored_changes(self, rows: list, mirrored: set[str], out: list) -> None:
        """Add a change for each row of the Drive changes page that is a mirrored Doc."""
        for c in rows:
            fid = c.get("fileId") if isinstance(c, dict) else None
            if not (isinstance(fid, str) and fid in mirrored):
                continue
            f = c.get("file") if isinstance(c.get("file"), dict) else {}
            if c.get("removed") is True or f.get("trashed") is True:
                _DEAD.add((self.cid, fid))
                out.append(self._change(fid, deleted=True))
            else:
                _DEAD.discard((self.cid, fid))
                out.append(self._change(fid, updated=_stamp(f.get("modifiedTime"))))

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        fid = _fid(key)
        info = self._docs(http).get(fid) if fid else None
        if info is None or key != f"doc:{fid}":
            return None
        meta = self._verify(http, info["email"], fid)
        if meta is None:
            return None
        url = f"{DRIVE_API}/files/{quote(fid, safe='')}/export?" + urlencode(
            {"mimeType": "text/plain"}
        )
        try:
            raw = self.g.request(http, url, scopes=conn_google.DRIVE_READ, subject=info["email"])[2]
        except Denied:  # the Doc reads (`_verify`), so only its export is refused (too big)
            return None
        except Transient as e:
            if e.reason in SKIP_FETCH:
                return None
            raise
        head = [f"Meeting code: {info['code']}"] if info["code"] else []
        head += [f"Started: {info['start']}", f"Ended: {info['end']}", ""]
        body = "\n".join(head) + raw.decode("utf-8", "replace").lstrip("﻿")
        return conn.ItemText(
            key,
            key,
            info["kind"],
            meta["name"] or fid,
            body,
            meta["link"],
            "",
            "external",
            meta["modified"],
        )


conn.register("gmeet", check, make)
