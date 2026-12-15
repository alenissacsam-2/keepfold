"""The Jira Cloud connector (R50, plan 2.8): one site's issues, mirrored under the browse rules of
each project's permission scheme. Built on `conn_atlassian.Atlassian` (service account OAuth 2.0
client credentials, `api.atlassian.com/ex/jira/<cloud id>`, offset paging, the group closure,
identities).

What it mirrors: issues (key `issue:<numeric issue id>`, which survives a move; the issue key does
not) of the live projects the service account can browse (scope `project:<numeric project id>`,
never public). The text is the summary (title), the description (ADF reduced to text) and the last
50 comments. A comment with a visibility restriction (a role or a group) or an internal Service
Management comment (`jsdPublic` false) is left out: the ACL is the project's, not the comment's.

Who may read a project (the ACL). It is COMPUTED from the project's permission scheme, never asked
of Jira's per-user search (it stops at a 1000-user window): the `BROWSE_PROJECTS` grants of `GET
/project/{id}/permissionscheme` and `GET /permissionscheme/{id}/permission?expand=all` are
- `group`: `g:<groupId>` (its members come from the helper's group closure, the framework's X1);
- `user`: `u:<accountId>`;
- `projectRole`: the actors of `GET /project/{id}/role/{role id}`: users `u:`, groups `g:`;
- `projectLead`: `u:<lead accountId>`.

Grants nobody (narrower than Jira, lead decision L3): `anyone`, `applicationRole`, `reporter`,
`assignee`, `userCustomField`, `groupCustomField`, every holder type this module does not know, a
holder whose id fields disagree, and an id `conn.EXT_RE` refuses. Ignoring holders only narrows: a
scheme is a union of grants. Jira has no deny. Issue security (a level on one issue) is the
per-issue holder that makes the verdict "partial": see below. A project the listing no longer
holds is "gone" (the framework deletes the scope); a 404 on its scheme or a role is the reason
`missing`, which fails that scope only (a team-managed project has no scheme, so it stays hidden)
and never deletes.

Issues with an issue security level are never mirrored. Every read asks for `security`, and the
issue is mirrored only when the field is present and null: a level, a missing field or any other
shape skips it. `changes` turns such an issue into a deletion, and so does `keys` (the reconcile
listing leaves it out), so a level added later, which has no signal of its own, goes at the next
pass. The reconcile default is hourly (X6).

Sync: `changes` is `POST /search/jql` with `updated >= -<N>m ORDER BY updated DESC`, paged by
`nextPageToken`. JQL reads an absolute time in the account's profile time zone, which Jira's own
written offset need not match, so the bound is RELATIVE and no zone is ever named: N is the
minutes from the newest `updated` seen (the cursor keeps it as Jira wrote it, with its offset) to
now on the job clock, rounded up, plus a 10 minute overlap that also absorbs a clock skew between
this server and Jira. Only the first round, which has no newest time, uses an absolute date far in
the past. A round keeps its query text while it pages (a token belongs to its query), so the
relative window's far end slides later as the round runs; newest first means that end, inside
the overlap the last round read, is where rows drop off, and an issue edited mid-round moves to
the front (read twice, or next round), never past an unread row. A page token Jira refuses (a
400) restarts the round from its start. There is no
deletion feed: `keys` lists the ids of one project (`fields=id,security`, 1000 a page) and a
vanished id is deleted by the reconcile. An issue moved to another project is a `Change` with the
new scope.

Identities: from the helper (the organization admin API, managed accounts only). Without
`org_api_key` and `org_id` only admin mappings work.

Credentials (a service account; the token is limited to read scopes, but the account needs Browse
Projects on every project to mirror and Administer Jira, for the schemes and the role actors: a
broad identity, said in the setup docs and the threat model, T33): `read:jira-work`,
`read:jira-user`, `read:permission-scheme:jira` and `read:project-role:jira`, plus the helper's
group and admin names.

Upstream docs (10 Dec 2026). The reference pages are scripts the fetch tool could not read, and the
OpenAPI file is too large to read whole, so the field names below are from the published v3 shapes
as known and are unverified against a live site:
- https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json (search/jql,
  project/search, permission schemes and their holders, project roles and actors, issue and
  comment shapes)
- https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/ (ADF, paging)
- https://developer.atlassian.com/cloud/jira/platform/rate-limiting/ (the helper's page)

Every upstream string is untrusted: the framework strips and caps it. This module never imports a
network library: `http` is the framework's, bound to `hosts()`."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import UTC, datetime

from keepfold_business import conn, conn_atlassian
from keepfold_business.conn_atlassian import (
    ACCEPT,
    GROUP_RE,
    JIRA,
    Atlassian,
    account_ext,
)
from keepfold_business.conn_sync import Denied, NotFound, SyncError

PER = 50  # items per changes call: the framework's page size
KEYS_PER = 1000  # ids asked per page of the reconcile listing
MAX_PAGES = 200
COMMENTS = 50  # the last comments kept
OVERLAP_MIN = 10  # minutes re-read before the newest time: minute granularity and clock skew
ADF_MAX = 400_000  # characters of one ADF document read
ADF_DEPTH = 40
FIRST = "1990-01-01 00:00"  # search/jql refuses an unbounded query: the first round starts here

SEARCH = "/rest/api/3/search/jql"
FIELDS = ["summary", "description", "security", "project", "updated", "comment", "reporter"]
SCOPE_RE = re.compile(r"project:([0-9]{1,18})")
KEY_RE = re.compile(r"issue:([0-9]{1,18})")
ID_RE = re.compile(r"[0-9]{1,18}")
ISSUE_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,254}-[0-9]{1,18}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,2000}")
BOUND_RE = re.compile(r"-\d{1,9}m")  # a round's pinned relative bound
OWN = {"cloud_id", "org_id", "site"}
BLOCKS = {
    "paragraph",
    "heading",
    "blockquote",
    "codeBlock",
    "bulletList",
    "orderedList",
    "listItem",
    "table",
    "tableRow",
    "rule",
    "panel",
    "expand",
    "taskList",
    "taskItem",
    "decisionList",
    "decisionItem",
}
ATTR_TEXT = {"mention", "emoji", "status"}  # nodes whose words sit in `attrs.text`


# ---- config ----------------------------------------------------------------------------------


def check(rest: dict) -> dict:
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    return conn_atlassian.check_site(rest)


def make(cfg: dict) -> Jira:
    return Jira(cfg)


# ---- small parsers -----------------------------------------------------------------------------


def _json(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None


def _id(v) -> str | None:
    v = str(v) if isinstance(v, int) and not isinstance(v, bool) else v
    return v if isinstance(v, str) and ID_RE.fullmatch(v) else None


def _t(s) -> datetime | None:
    """A Jira time (`2026-12-10T18:03:11.123+0530`) with its own offset; naive means UTC."""
    try:
        t = datetime.fromisoformat(s)
    except ValueError, TypeError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _now(http) -> datetime:
    """The job's clock when the connector runs under it (so a fake clock drives the bound)."""
    run = getattr(http, "run", None)
    return run.clock() if run is not None and hasattr(run, "clock") else datetime.now(UTC)


def _gext(v) -> str | None:
    """A group id as an ext, or None (such a group is left out: only less is granted)."""
    return v if isinstance(v, str) and GROUP_RE.fullmatch(v) and conn.EXT_RE.fullmatch(v) else None


def _uext(v) -> str | None:
    try:
        return account_ext(v)
    except ValueError:
        return None


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _rows(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _digest(readers) -> str:
    return hashlib.blake2b("\0".join(sorted(readers)).encode(), digest_size=16).hexdigest()


def adf_text(doc) -> str:
    """An Atlassian Document Format tree (or a plain string) as text: text runs, line breaks, the
    words of mentions and emoji; links, media and cards give nothing. Bounded in depth and size."""
    if isinstance(doc, str):
        return doc[:ADF_MAX].strip()
    out: list[str] = []
    size = 0

    def walk(n, depth):
        nonlocal size
        if depth > ADF_DEPTH or size > ADF_MAX or not isinstance(n, dict):
            return
        t = n.get("type")
        if t == "text":
            s = n.get("text")
            if isinstance(s, str):
                out.append(s)
                size += len(s)
        elif t == "hardBreak":
            out.append("\n")
        elif t in ATTR_TEXT:
            s = _dict(n.get("attrs")).get("text")
            if isinstance(s, str):
                out.append(s)
                size += len(s)
        elif isinstance(n.get("content"), list):
            for c in n["content"]:
                walk(c, depth + 1)
        if t in BLOCKS:
            out.append("\n")

    walk(doc, 0)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(out))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:ADF_MAX]


def _cursor(raw) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}

    def s(k, ok):
        return d[k] if isinstance(d.get(k), str) and ok(d[k]) else ""

    return {
        "s": s("s", lambda v: _t(v) is not None),
        "m": s("m", lambda v: _t(v) is not None),
        "t": s("t", TOKEN_RE.fullmatch),
        "b": s("b", BOUND_RE.fullmatch),
    }


def _dump(st: dict) -> str:
    """The cursor as JSON; an unset pinned bound is left out."""
    return json.dumps(
        {k: v for k, v in st.items() if k != "b" or v}, separators=(",", ":"), sort_keys=True
    )


# ---- the connector -----------------------------------------------------------------------------


class Jira(Atlassian):
    kind = "jira"
    product = "jira"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self._projects: dict[str, dict] | None = None  # the project listing of this turn
        self._texts: dict[str, conn.ItemText] = {}  # items a changes page already carried

    # -- calls: a 404 on anything but the project or the issue itself is a reason word

    def _sub(self, http, path: str, params: dict | None = None):
        try:
            return self.get(http, path, params)
        except NotFound:
            raise SyncError("missing") from None

    def _post(self, http, path: str, payload: dict):
        """One POST with a JSON body, parsed. As `Atlassian._call`: a refused product call drops the
        token, which is bought again next turn."""
        try:
            _, _, raw = http(
                self._url(path, None, False),
                method="POST",
                body=json.dumps(payload).encode(),
                headers={**ACCEPT, "Content-Type": "application/json"},
            )
        except Denied:
            conn_atlassian._TOKENS.pop(self._client or "", None)
            raise
        return _json(raw)

    # -- projects: scopes

    def projects(self, http) -> dict[str, dict]:
        """The live projects the account can browse, by id; whole or it raises."""
        if self._projects is None:
            rows = self.offset_all(
                http,
                "/rest/api/3/project/search",
                {"status": "live", "expand": "lead"},
                "values",
                JIRA,
            )
            self._projects = {pid: r for r in rows if (pid := _id(r.get("id"))) is not None}
        return self._projects

    def scopes(self, http) -> list[tuple[str, bool]]:
        # never public
        return [(f"project:{p}", False) for p in sorted(self.projects(http), key=int)]

    # -- who may read

    def _role_readers(self, http, pid: str, role) -> set[str]:
        rid = _id(role)
        if rid is None:
            return set()
        d = self._sub(
            http, f"/rest/api/3/project/{pid}/role/{rid}", {"excludeInactiveUsers": "true"}
        )
        out: set[str] = set()
        for a in _rows(_dict(d).get("actors")):
            if a.get("type") == "atlassian-user-role-actor" and (
                u := _uext(_dict(a.get("actorUser")).get("accountId"))
            ):
                out.add(conn.principal(self.cid, "u", u))
            elif a.get("type") == "atlassian-group-role-actor" and (
                g := _gext(_dict(a.get("actorGroup")).get("groupId"))
            ):
                out.add(conn.principal(self.cid, "g", g))
        return out

    def _holder_readers(self, http, pid: str, lead, h: dict) -> set[str]:
        typ, value = h.get("type"), h.get("value")
        if typ == "group":
            seen = _dict(h.get("group")).get("groupId")  # with `expand=all`: it must agree
            ok = _gext(value) if seen in (None, value) else None
            return {conn.principal(self.cid, "g", ok)} if ok else set()
        if typ == "user":
            seen = _dict(h.get("user")).get("accountId")
            ok = _uext(value) if seen in (None, value) else None
            return {conn.principal(self.cid, "u", ok)} if ok else set()
        if typ == "projectRole":
            seen = _dict(h.get("projectRole")).get("id")
            if seen is not None and _id(seen) != _id(value):
                return set()
            return self._role_readers(http, pid, value)
        if typ == "projectLead":
            ok = _uext(lead)
            return {conn.principal(self.cid, "u", ok)} if ok else set()
        return set()  # anyone, applicationRole, reporter, assignee, custom fields, unknown words

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        m = SCOPE_RE.fullmatch(scope)
        if not m:
            raise NotFound
        pid = m[1]
        proj = self.projects(http).get(pid)  # not a live, browsable project any more: gone
        if proj is None:
            raise NotFound
        got = self._sub(http, f"/rest/api/3/project/{pid}/permissionscheme")
        scheme = _id(_dict(got).get("id"))
        if scheme is None:
            raise SyncError("bad_answer")
        perms = self._sub(
            http, f"/rest/api/3/permissionscheme/{scheme}/permission", {"expand": "all"}
        )
        grants = _dict(perms).get("permissions")
        if not isinstance(grants, list):
            raise SyncError("bad_answer")
        lead = _dict(proj.get("lead")).get("accountId")
        readers: set[str] = set()
        for p in _rows(grants):
            if p.get("permission") == "BROWSE_PROJECTS":
                readers |= self._holder_readers(http, pid, lead, _dict(p.get("holder")))
        digest = _digest(readers)
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    # -- search

    def _search(self, http, jql: str, fields: list[str], n: int, token: str):
        body = {"jql": jql, "fields": fields, "maxResults": n}
        if token:
            body["nextPageToken"] = token
        d = self._post(http, SEARCH, body)
        if (
            not isinstance(d, dict)
            or not isinstance(d.get("issues"), list)
            or not all(isinstance(x, dict) for x in d["issues"])
        ):
            raise SyncError("bad_answer")
        nxt = d.get("nextPageToken")
        if nxt is None or d.get("isLast") is True:
            return d["issues"], ""
        if not isinstance(nxt, str) or not TOKEN_RE.fullmatch(nxt):
            raise SyncError("bad_answer")
        return d["issues"], nxt

    @staticmethod
    def _secured(issue: dict) -> bool:
        """Mirrored only when `security` is present and null: any level, any other shape, or a field
        Jira did not send, skips the issue (fail closed)."""
        f = _dict(issue.get("fields"))
        return "security" not in f or f["security"] is not None

    def keys(self, http, scope: str) -> list[str]:
        """Every mirrored issue key of one project, or an error: a listing that does not finish
        deletes nothing. An issue with a security level is left out, so the reconcile removes it."""
        m = SCOPE_RE.fullmatch(scope)
        if not m:
            raise NotFound
        out: set[str] = set()
        token = ""
        for _ in range(MAX_PAGES):
            rows, token = self._search(
                http, f"project = {m[1]}", ["id", "security"], KEYS_PER, token
            )
            out |= {f"issue:{i}" for r in rows if (i := _id(r.get("id"))) and not self._secured(r)}
            if not token:
                return sorted(out)
        raise SyncError("too_many_pages")

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One page of the round per call. The cursor: `s` the newest `updated` of the last whole
        round (as Jira wrote it), `m` the newest of this round, `t` the next page token, `b` the
        round's relative bound, kept while it pages (a token belongs to its query)."""
        self._texts.clear()
        st = _cursor(cursor)
        since = _t(st["s"])
        if st["t"] and st["b"]:
            bound = st["b"]  # a round pages with the JQL it began with: the token is the query's
        elif since is None:
            bound = f'"{FIRST}"'
        else:  # relative: no time zone is named, so none can be wrong
            late = (_now(http) - since.astimezone(UTC)).total_seconds()
            bound = f"-{max(0, math.ceil(late / 60)) + OVERLAP_MIN}m"
        st["b"] = bound if BOUND_RE.fullmatch(bound) else ""
        jql = f"updated >= {bound} ORDER BY updated DESC"  # newest first: see the docstring
        try:
            rows, token = self._search(http, jql, FIELDS, max(1, min(limit, PER)), st["t"])
        except Denied as e:
            if e.reason != "rejected" or not st["t"]:
                raise
            st["t"] = st["b"] = ""  # a refused page token: the round starts again (upserts)
            return [], _dump(st), True
        out: list[conn.Change] = []
        newest = _t(st["m"])
        for r in rows:
            f = _dict(r.get("fields"))
            iid, pid = _id(r.get("id")), _id(_dict(f.get("project")).get("id"))
            if iid is None or pid is None:
                continue
            key, scope = f"issue:{iid}", f"project:{pid}"
            at = _t(f.get("updated"))
            if at is not None and (newest is None or at > newest):
                newest, st["m"] = at, f["updated"]
            if self._secured(r):
                out.append(conn.Change(key, scope, deleted=True))
                continue
            it = self._item(http, r)
            if it is not None:
                self._texts[key] = it
                out.append(conn.Change(key, scope, updated=it.updated))
        if token:
            st["t"] = token
        else:  # the round is whole: its newest time is the next round's `since`
            st = {"s": st["m"] or st["s"], "m": "", "t": "", "b": ""}
        return out, _dump(st), bool(token)

    # -- one item

    def _comments(self, http, issue: dict) -> list[dict]:
        c = _dict(_dict(issue.get("fields")).get("comment"))
        rows, total = _rows(c.get("comments")), c.get("total")
        if (
            isinstance(total, int)
            and not isinstance(total, bool)
            and total > len(rows)
            and (iid := _id(issue.get("id")))
        ):  # the embedded list is a cut: fetch the tail
            d = self._sub(
                http,
                f"/rest/api/3/issue/{iid}/comment",
                {"startAt": max(0, total - COMMENTS), "maxResults": COMMENTS, "orderBy": "created"},
            )
            rows = _rows(_dict(d).get("comments"))
        return [x for x in rows if not x.get("visibility") and x.get("jsdPublic") is not False][
            -COMMENTS:
        ]

    def _item(self, http, issue: dict) -> conn.ItemText | None:
        """The item of an issue answer; None: not an issue we may mirror."""
        f = _dict(issue.get("fields"))
        iid, pid = _id(issue.get("id")), _id(_dict(f.get("project")).get("id"))
        if iid is None or pid is None or self._secured(issue):
            return None
        parts = [adf_text(f.get("description"))]
        parts += [t for c in self._comments(http, issue) if (t := adf_text(c.get("body")))]
        who = _dict(f.get("reporter"))
        return conn.ItemText(
            f"issue:{iid}",
            f"project:{pid}",
            "issue",
            f.get("summary"),
            "\n\n".join(p for p in parts if p),
            self._url_of(issue),
            who.get("displayName") or "",
            "external" if who.get("accountType") == "customer" else "member",
            f.get("updated") if _t(f.get("updated")) else "",
        )

    def _url_of(self, issue: dict) -> str:
        key = issue.get("key")
        if self.site and isinstance(key, str) and ISSUE_KEY_RE.fullmatch(key):
            return f"https://{self.site}/browse/{key}"
        return ""

    def text(self, http, key: str) -> conn.ItemText | None:
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        d = self.get(http, f"/rest/api/3/issue/{m[1]}", {"fields": ",".join(FIELDS)})  # 404: gone
        if not isinstance(d, dict) or _id(d.get("id")) != m[1]:
            raise SyncError("bad_answer")
        return self._item(http, d)  # None (a security level): the framework deletes it


conn.register("jira", check, make, defaults={"reconcile_every_minutes": 60})
