"""SCIM 2.0 provisioning (RFC 7643/7644) on the team server: `/scim/v2/*`, so a sign-in provider
(Entra, Okta, ...) can add, update and deprovision people and keep groups in step.

Only the subset below is served; everything else is refused with the SCIM error for it.
- Users and Groups: list (filter, paging), create, read, replace (PUT), PATCH, delete. Bulk: 501.
  Static `ServiceProviderConfig`, `ResourceTypes` and `Schemas` say what is supported.
- Filters are `attr eq "value"` only (see `parse_filter`); anything else is 400 `invalidFilter`.
  Filtering is done in Python over the rows, never by building SQL from the filter.

What SCIM cannot do, by design:
- **Erase.** A DELETE of a user, or `active: false`, *deprovisions*: the user is disabled, every
  token of theirs is revoked, and a zip of their personal space is written to server/exports (the
  normal 7-day expiry) for an admin to hand over. The personal space is never removed here; erasure
  stays an admin action (`keepfold business users remove` / the team page, which honours legal
  hold). `active: true` enables a SCIM-deprovisioned user again (their tokens stay revoked); an
  admin-disabled user stays disabled and is refused with 409.
- **Set a role.** A new user is a `member`; role is admin-set. The last active admin is never
  deprovisioned through SCIM.
- **Touch local or sign-in-mapped groups.** A SCIM group is a group with `source = "scim"` and
  `external_id` = the IdP's `externalId` (or its own id). Only those are visible here; another
  group's id answers 404. Changes go through the group methods, so access follows at the next
  call.

A SCIM token (`kfs_` + 43 characters, shown once, hashed in its own table `scim_tokens`) is valid
only here. It is not in `tokens`, so `/mcp`, `/api/v1` and the web pages can never accept it, and a
member, OAuth or CLI token (`kft_`) is refused here. The kill switch refuses it too. Each request
checks the token against team.db; nothing is cached, so a revoke applies on the next call.

SCIM values are untrusted input: length-capped, validated before anything is changed, never echoed
in an error (the detail names at most the attribute), never logged. Audit records carry ids and
counts only."""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from keepfold import seams
from keepfold_business import audit, exports, local_auth, tokens
from keepfold_business.policy import Caller, Denied, Principal, View
from keepfold_business.store import GROUP_RE, USER_RE, Store, now
from keepfold_business.tokens import LABEL_RE, MAX_DAYS, ROOT, cli_store

log = logging.getLogger("keepfold_business.server")

BASE = "/scim/v2"
PREFIX = "kfs_"
TOKEN_RE = re.compile(r"^kfs_[A-Za-z0-9_-]{43}$")
TTL_DAYS = 365
MEDIA = "application/scim+json"
RATE_PER_MIN = 600  # requests per SCIM token per minute (key "scim:<token id>")
MAX_COUNT = 200  # filter.maxResults, and the page size cap
DEFAULT_COUNT = 100
MAX_MEMBERS = 1000  # member values in one group request
MAX_OPS = 100
LIMITS = {"userName": 254, "name": 256, "externalId": 256, "displayName": 256}
GROUP_NAME = 80  # store.groups_add's cap
AUTH_FAIL_EVERY = 60.0  # seconds between `auth.fail` records (one per minute is a flood signal)

S_USER = "urn:ietf:params:scim:schemas:core:2.0:User"
S_GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
S_LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
S_ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
S_SPC = "urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"
S_RT = "urn:ietf:params:scim:schemas:core:2.0:ResourceType"
S_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Schema"

USER_ATTRS = ("username", "externalid", "displayname", "id")
GROUP_ATTRS = ("displayname", "externalid", "id")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")
# the whole filter grammar: `attr eq "value"`; \" and \\ are the only escapes, no control character
FILTER_RE = re.compile(r'([A-Za-z]{1,20})[ ]+(?i:eq)[ ]+"((?:[^"\\\x00-\x1f]|\\["\\]){0,256})"')
WORK_RE = re.compile(r'emails\[type eq "work"\]\.value')
MEMBER_RE = re.compile(r'members\[value eq "([^"\\\x00-\x1f]{1,64})"\]')
_fails: dict[Path, float] = {}


class ScimError(Exception):
    """A refusal, answered as the SCIM error. `detail` is fixed text (at most an attribute name)."""

    def __init__(self, status: int, scim_type: str | None, detail: str):
        super().__init__(detail)
        self.status, self.scim_type, self.detail = status, scim_type, detail


def _respond(body: dict, status: int = 200, **headers) -> Response:
    return JSONResponse(body, status, headers=headers or None, media_type=MEDIA)


def _base(request: Request) -> str:
    """The scheme and host the request came to, for the `location` links."""
    return str(request.base_url).rstrip("/")


def _skips_members(request: Request) -> bool:
    """Did the caller ask (`excludedAttributes=members`) for groups without their member lists?"""
    return "members" in request.query_params.get("excludedAttributes", "").lower().split(",")


def error_response(e: ScimError) -> Response:
    """The SCIM error answer for a `ScimError`."""
    body = {"schemas": [S_ERROR], "status": str(e.status), "detail": e.detail}
    if e.scim_type:
        body["scimType"] = e.scim_type
    return _respond(body, e.status)


NOT_FOUND = ScimError(404, None, "Resource not found.")


# ---- the filter -------------------------------------------------------------------------------


def parse_filter(text: str, allowed: tuple[str, ...]) -> tuple[str, str]:
    """(attribute in lower case, value) of `attr eq "value"` with the attribute in `allowed`, else
    ScimError 400 `invalidFilter`. Never raises anything else and never builds a query."""
    if not isinstance(text, str) or len(text) > 400:
        raise ScimError(400, "invalidFilter", 'Only attr eq "value" filters are supported.')
    m = FILTER_RE.fullmatch(text.strip())
    if not m or m.group(1).lower() not in allowed:
        raise ScimError(
            400,
            "invalidFilter",
            'Only attr eq "value" filters are supported, on ' + ", ".join(allowed) + ".",
        )
    return m.group(1).lower(), re.sub(r"\\(.)", r"\1", m.group(2))


def _page(request: Request) -> tuple[int, int]:
    q = request.query_params

    def num(key: str, default: int, low: int, high: int) -> int:
        v = q.get(key)
        if v is None:
            return default
        if not (v.isascii() and v.lstrip("-").isdigit() and len(v) < 10):
            raise ScimError(400, "invalidValue", f"{key} is a whole number.")
        return max(low, min(high, int(v)))

    return num("startIndex", 1, 1, 10**9), num("count", DEFAULT_COUNT, 0, MAX_COUNT)


def _listing(items: list[dict], start: int, count: int) -> Response:
    page = items[start - 1 : start - 1 + count]
    return _respond(
        {
            "schemas": [S_LIST],
            "totalResults": len(items),
            "startIndex": start,
            "itemsPerPage": len(page),
            "Resources": page,
        }
    )


# ---- value checks -----------------------------------------------------------------------------


def _text(v, attr: str, *, empty: bool = False, n: int | None = None) -> str:
    """A string within its cap, printable; None or "" gives "" where `empty` is allowed."""
    if v is None or v == "":
        if empty:
            return ""
        raise ScimError(400, "invalidValue", f"{attr} needs a value.")
    n = n or LIMITS["name" if attr.startswith("name") else attr]
    if not isinstance(v, str) or len(v) > n or not v.isprintable():
        raise ScimError(400, "invalidValue", f"{attr} is not a valid value.")
    return v.strip()


def _email(v) -> str:
    v = _text(v, "userName").lower()
    if not EMAIL_RE.fullmatch(v):
        raise ScimError(400, "invalidValue", "userName is an email address.")
    return v


def _active(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.lower() in ("true", "false"):  # some Entra versions
        return v.lower() == "true"
    raise ScimError(400, "invalidValue", "active is true or false.")


def _emails(v) -> str:
    """The work email out of an `emails` list (work, else primary, else the first)."""
    if not isinstance(v, list) or not v or not all(isinstance(x, dict) for x in v):
        raise ScimError(400, "invalidValue", "emails is a list of objects.")
    pick = next(
        (x for x in v if str(x.get("type", "")).lower() == "work"),
        next((x for x in v if x.get("primary") is True), v[0]),
    )
    return _email(pick.get("value"))


def _json(body: bytes) -> dict:
    try:
        got = json.loads(body or b"")
    except ValueError, RecursionError:
        got = None
    if not isinstance(got, dict):
        raise ScimError(400, "invalidSyntax", "Send a JSON object.")
    return got


def _members(v, op: str) -> list[str]:
    """User ids of a `members` value: a list of {"value": "u-..."}."""
    if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
        raise ScimError(400, "invalidValue", "members is a list of objects with a value.")
    if len(v) > MAX_MEMBERS:
        raise ScimError(400, "tooMany", f"At most {MAX_MEMBERS} members in one request.")
    out = [x.get("value") for x in v]
    if not all(isinstance(i, str) and USER_RE.fullmatch(i) for i in out):
        raise ScimError(400, "invalidValue", "A member value is a user id.")
    return out


# ---- users: path handling shared by POST, PUT and PATCH ---------------------------------------

USER_PATHS = {
    "active",
    "username",
    "displayname",
    "externalid",
    "name.formatted",
    "name.givenname",
    "name.familyname",
    "emails.work",
}
READ_ONLY = {"id", "meta", "groups"}  # 400 mutability
PREFIXES = (S_USER.lower() + ":", S_GROUP.lower() + ":")


def _canon(path: str, known: set[str], *, groups: bool = False) -> str:
    """The canonical (lower-case) name of a PATCH path, else a SCIM error."""
    if not isinstance(path, str) or not path.strip() or len(path) > 100:
        raise ScimError(400, "invalidPath", "The path is not valid.")
    p = path.strip().lower()
    for pre in PREFIXES:
        p = p.removeprefix(pre)
    if not groups and WORK_RE.fullmatch(p):
        return "emails.work"
    if p in known:
        return p
    if p.split(".")[0] in READ_ONLY:
        raise ScimError(400, "mutability", "That attribute is read-only.")
    if any(c in p for c in '[]" '):
        raise ScimError(400, "invalidPath", "The path is not valid.")
    raise ScimError(400, "noTarget", "That attribute is not supported.")


def _set_user(w: dict, key: str, v, remove: bool) -> None:
    """Fold one attribute change into the working dict `w` (nothing is stored yet)."""
    if key == "emails.work" and not remove and isinstance(v, str):
        w["email_work"] = _email(v)
    elif key == "username" and not remove:
        w["email"] = _email(v)
    elif key == "active" and not remove:
        w["active"] = _active(v)
    elif key in ("username", "active", "emails.work"):
        raise ScimError(400, "mutability", "That attribute is required.")
    else:
        _set_optional_user(w, key, v, remove)


def _set_optional_user(w: dict, key: str, v, remove: bool) -> None:
    """The attributes of a user that may be cleared: externalId, displayName and the name parts."""
    if key == "externalid":
        w["external_id"] = None if remove or v in (None, "") else _text(v, "externalId")
    elif key == "displayname":
        w["display"] = "" if remove else _text(v, "displayName", empty=True)
    elif key.startswith("name."):
        # key is name.formatted, name.givenname or name.familyname
        w[key[5:]] = "" if remove else _text(v, "name", empty=True)
    else:
        raise ScimError(400, "invalidValue", "The value is not valid.")


def _object(w: dict, value: dict, prefix: str = "") -> None:
    """A path-less value (or a body): each key is a path; `name` and `emails` expand."""
    for k, v in value.items():
        key = f"{prefix}{k}"
        if key.lower() == "name" and isinstance(v, dict):
            _object(w, v, "name.")
        elif key.lower() == "emails":
            w["email_work"] = _emails(v)
        else:
            _set_user(w, _canon(key, USER_PATHS), v, False)


def _body_fields(body: dict) -> dict:
    """The writable user attributes of a POST or PUT body; unknown ones (schemas, extensions,
    roles, groups, meta, id) are ignored, as RFC 7644 allows for read-only and extension data."""
    w: dict = {}
    for k in ("userName", "externalId", "displayName", "active"):
        if k in body:
            _set_user(w, k.lower(), body[k], False)
    if isinstance(body.get("name"), dict):
        _object(
            w,
            {
                k: v
                for k, v in body["name"].items()
                if k in ("formatted", "givenName", "familyName")
            },
            "name.",
        )
    if "emails" in body:
        w["email_work"] = _emails(body["emails"])
    return w


def _patch_user(ops, w: dict) -> None:
    for op, path, value in _ops(ops):
        if path is None:
            if op == "remove" or not isinstance(value, dict):
                raise ScimError(400, "noTarget", "A path is needed.")
            _object(w, value)
        elif path.strip().lower().replace(" ", "") == "name" and isinstance(value, dict):
            _object(w, value, "name.")
        else:
            _set_user(w, _canon(path, USER_PATHS), value, op == "remove")


def _ops(ops) -> list[tuple[str, str | None, object]]:
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        raise ScimError(400, "invalidSyntax", "Operations is a list of operations.")
    if len(ops) > MAX_OPS:
        raise ScimError(400, "tooMany", f"At most {MAX_OPS} operations in one request.")
    out = []
    for o in ops:
        op = o.get("op")
        if not isinstance(op, str) or op.lower() not in ("add", "replace", "remove"):
            raise ScimError(400, "invalidSyntax", "op is add, replace or remove.")
        path = o.get("path")
        if path is not None and not isinstance(path, str):
            raise ScimError(400, "invalidPath", "The path is not valid.")
        out.append((op.lower(), path, o.get("value")))
    return out


def _name_of(current: str, w: dict) -> str | None:
    """The new full name from the working dict: formatted, else given and family, else
    displayName; None when nothing about the name changed."""
    if "formatted" in w:
        return w["formatted"]
    if "givenname" in w or "familyname" in w:
        first, _, rest = current.partition(" ")
        return f"{w.get('givenname', first)} {w.get('familyname', rest.strip())}".strip()
    return w.get("display")


# ---- groups: PATCH operations -----------------------------------------------------------------

GROUP_PATHS = {"displayname", "externalid", "members"}


@dataclass
class _GroupChange:
    """What the PATCH operations so far ask of one group: a new name and external id (None: keep)
    and the member set it will have. `seen` counts the member values given, against MAX_MEMBERS."""

    group_id: str
    members: set[str]
    name: str | None = None
    ext: str | None = None
    seen: int = 0


def _group_items(op: str, path: str | None, value) -> list[tuple[str, object]]:
    """The (path, value) pairs of one operation; a path-less one carries them as an object."""
    if path is None:
        if op == "remove" or not isinstance(value, dict):
            raise ScimError(400, "noTarget", "A path is needed.")
        return list(value.items())
    return [(path, value)]


def _apply_group_op(change: _GroupChange, op: str, key: str, v) -> None:
    """Fold one (path, value) of an operation into `change`; nothing is stored yet."""
    if (m := MEMBER_RE.fullmatch(key.strip())) and op == "remove":
        if not USER_RE.fullmatch(m.group(1)):
            raise ScimError(400, "invalidPath", "The path is not valid.")
        change.members.discard(m.group(1))
        return
    k = _canon(key, GROUP_PATHS, groups=True)
    if k == "members":
        _patch_members(change, op, v)
    elif k == "displayname":
        if op == "remove":
            raise ScimError(400, "mutability", "displayName is required.")
        change.name = _text(v, "displayName", n=GROUP_NAME)
    else:
        change.ext = (
            change.group_id
            if op == "remove"
            else (_text(v, "externalId", empty=True) or change.group_id)
        )


def _patch_members(change: _GroupChange, op: str, v) -> None:
    """Add, replace or remove members; a `remove` with no value empties the group."""
    if op == "remove" and v is None:
        change.members = set()
        return
    ids = _members(v, op)
    change.seen += len(ids)
    if change.seen > MAX_MEMBERS:
        raise ScimError(400, "tooMany", f"At most {MAX_MEMBERS} members in one request.")
    if op == "remove":
        change.members = change.members - set(ids)
    elif op == "replace":
        change.members = set(ids)
    else:
        change.members = change.members | set(ids)


# ---- the resources ----------------------------------------------------------------------------


def _meta(kind: str, created: str, modified: str, location: str) -> dict:
    return {
        "resourceType": kind,
        "created": created,
        "lastModified": modified,
        "location": location,
    }


def user_doc(u: dict, base: str) -> dict:
    """A user as the SCIM User resource; `base` is the scheme and host of its `location` link."""
    first, _, rest = (u["name"] or "").partition(" ")
    doc = {
        "schemas": [S_USER],
        "id": u["id"],
        "userName": u["email"],
        "name": {"formatted": u["name"], "givenName": first, "familyName": rest.strip()},
        "displayName": u["name"],
        "active": u["status"] != "disabled",
        "emails": [{"value": u["email"], "type": "work", "primary": True}],
        "meta": _meta(
            "User",
            u["created_at"],
            u["disabled_at"] or u["created_at"],
            f"{base}{BASE}/Users/{u['id']}",
        ),
    }
    if u.get("external_id"):
        doc["externalId"] = u["external_id"]
    return doc


def group_doc(g: dict, base: str, members: bool = True) -> dict:
    """A group as the SCIM Group resource, with its member list unless `members` is False."""
    doc = {
        "schemas": [S_GROUP],
        "id": g["id"],
        "displayName": g["name"],
        "externalId": g["external_id"] or g["id"],
        "meta": _meta("Group", g["created_at"], g["created_at"], f"{base}{BASE}/Groups/{g['id']}"),
    }
    if members:
        doc["members"] = [{"value": i, "type": "User"} for i in g.get("member_ids", [])]
    return doc


def _attr(name, typ="string", *, mut="readWrite", req=False, multi=False, sub=None, unique="none"):
    a = {
        "name": name,
        "type": typ,
        "multiValued": multi,
        "required": req,
        "caseExact": False,
        "mutability": mut,
        "returned": "default",
        "uniqueness": unique,
    }
    if sub:
        a["subAttributes"] = sub
    return a


def static_docs(base: str) -> dict[str, dict]:
    """ServiceProviderConfig, ResourceTypes and Schemas: what is and is not supported."""
    loc = lambda p: f"{base}{BASE}{p}"  # noqa: E731
    return {
        "ServiceProviderConfig": _service_provider_config(loc),
        "ResourceTypes": _list_of(_resource_types(loc)),
        "Schemas": _list_of(_schemas(loc)),
    }


def _list_of(items: list[dict]) -> dict:
    """A static ListResponse holding all of `items`."""
    return {
        "schemas": [S_LIST],
        "totalResults": len(items),
        "startIndex": 1,
        "itemsPerPage": len(items),
        "Resources": items,
    }


def _service_provider_config(loc) -> dict:
    return {
        "schemas": [S_SPC],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_COUNT},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "SCIM bearer token",
                "primary": True,
                "description": "A SCIM token made by an admin (keepfold business scim token new).",
                "specUri": "https://www.rfc-editor.org/info/rfc6750",
            }
        ],
        "meta": {
            "resourceType": "ServiceProviderConfig",
            "location": loc("/ServiceProviderConfig"),
        },
    }


def _resource_types(loc) -> list[dict]:
    return [
        {
            "schemas": [S_RT],
            "id": n,
            "name": n,
            "endpoint": f"/{n}s",
            "schema": s,
            "meta": {"resourceType": "ResourceType", "location": loc(f"/ResourceTypes/{n}")},
        }
        for n, s in (("User", S_USER), ("Group", S_GROUP))
    ]


def _schemas(loc) -> list[dict]:
    user = {
        "id": S_USER,
        "name": "User",
        "description": "A person on the team server.",
        "attributes": [
            _attr("userName", req=True, unique="server"),
            _attr("externalId"),
            _attr("displayName"),
            _attr(
                "name", "complex", sub=[_attr("formatted"), _attr("givenName"), _attr("familyName")]
            ),
            _attr(
                "emails",
                "complex",
                multi=True,
                sub=[_attr("value"), _attr("type"), _attr("primary", "boolean")],
            ),
            _attr("active", "boolean"),
        ],
    }
    group = {
        "id": S_GROUP,
        "name": "Group",
        "description": "A group of people.",
        "attributes": [
            _attr("displayName", req=True),
            _attr("externalId"),
            _attr(
                "members",
                "complex",
                multi=True,
                sub=[_attr("value", mut="immutable"), _attr("type", mut="immutable")],
            ),
        ],
    }
    return [
        {
            "schemas": [S_SCHEMA],
            **s,
            "meta": {"resourceType": "Schema", "location": loc(f"/Schemas/{s['id']}")},
        }
        for s in (user, group)
    ]


# ---- tokens -----------------------------------------------------------------------------------


def issue(
    store: Store, label: str, days: int = TTL_DAYS, *, by: str, via: str = "cli"
) -> tuple[str, str]:
    """(id, raw token) of a new SCIM token. Only the hash is kept; show the raw token once."""
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label) or not 1 <= days <= MAX_DAYS:
        raise ValueError(f"a label is 1-40 letters, digits, . _ or -; days are 1-{MAX_DAYS}")
    raw = PREFIX + secrets.token_urlsafe(32)
    tid = f"s-{secrets.token_hex(13)}"
    expires = (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    store.scim_tokens_add(tid, tokens._hash(raw), label, by, expires)
    audit.record(store.root, "scim.token.issue", actor=by, via=via, meta={"token": tid})
    return tid, raw


def revoke(store: Store, token_id: str, *, by: str, via: str = "cli") -> bool:
    """Revoke a SCIM token; True when there was a live one."""
    ok = store.scim_tokens_revoke(token_id, by)
    if ok:
        audit.record(store.root, "scim.token.revoke", actor=by, via=via, meta={"token": token_id})
    return ok


def verify(store: Store, raw: str) -> dict:
    """The row of a live SCIM token, else Denied: auth (unknown, revoked, expired, malformed, or
    a token of another kind), killed (the kill switch), policy (team.db unreadable)."""
    if not isinstance(raw, str) or not TOKEN_RE.fullmatch(raw):
        raise Denied("auth")
    h = tokens._hash(raw)
    try:
        row = store.scim_tokens_check(h)
    except sqlite3.Error as e:
        raise Denied("policy") from e
    if row is None or not hmac.compare_digest(row["hash"], h):
        raise Denied("auth")
    t = now()
    if row["revoked_at"] or row["expires_at"] <= t:
        raise Denied("auth")
    if row["kill"] == "1":
        raise Denied("killed")
    tokens.note_use(row, t, store.scim_tokens_used)
    return row


# ---- the service ------------------------------------------------------------------------------


def _operator(root: Path) -> Caller:
    """The caller `exports.personal` needs for a deprovision export: an admin named `scim`."""
    view = View(
        "scim",
        "admin",
        Path(root).resolve() / "users" / "scim",
        frozenset(),
        frozenset(),
        frozenset(),
        0,
    )
    return Caller(Principal("scim", "scim", None, "scim"), view)


class Scim:
    """The SCIM service of one team root: the token gate and one handler per route."""

    def __init__(self, root: Path, store: Store):
        self.root, self.store = Path(root).resolve(), store
        self.rate = local_auth.Limiter(limit=RATE_PER_MIN, window=60.0)

    # -- the gate: a SCIM token only, rate limited -------------------------------------------

    def gate(self, request: Request) -> dict | Response:
        """The token row of a request that may go on, or the 401 / 429 / 500 to send."""
        raw = None
        for k, v in request.scope.get("headers", ()):
            if k == b"authorization":
                scheme, _, rest = v.decode("latin-1").partition(" ")
                raw = rest.strip() if scheme.lower() == "bearer" and rest.strip() else None
        try:
            row = verify(self.store, raw or "")
        except Denied as d:
            if d.code == "policy":  # team.db unreadable: fail closed, change nothing
                return error_response(ScimError(500, None, "The server cannot check the token."))
            self._failed(d.code)
            r = error_response(ScimError(401, None, "A valid SCIM token is needed."))
            r.headers["WWW-Authenticate"] = 'Bearer realm="keepfold-scim"'
            return r
        request.scope.setdefault("state", {})["user_id"] = row["id"]  # for the access log
        if not self.rate.allow(f"scim:{row['id']}"):
            r = error_response(ScimError(429, None, "Too many requests. Wait a minute."))
            r.headers["Retry-After"] = "60"
            return r
        return row

    def _failed(self, code: str) -> None:
        t = time.monotonic()
        if t - _fails.get(self.root, -AUTH_FAIL_EVERY) >= AUTH_FAIL_EVERY:
            _fails[self.root] = t
            try:
                audit.record(
                    self.root,
                    "auth.fail",
                    actor="-",
                    via="scim",
                    result="error",
                    meta={"code": code},
                )
            except Exception as e:  # noqa: BLE001
                log.error("audit record failed: %s", type(e).__name__)

    def _rec(self, action: str, token: dict, result: str = "ok", **meta) -> None:
        audit.record(self.root, action, actor=token["id"], via="scim", result=result, meta=meta)

    # -- users -------------------------------------------------------------------------------

    def _user(self, uid: str) -> dict:
        u = self.store.users_get(uid) if USER_RE.fullmatch(uid) else None
        if u is None or u["status"] == "deleted":
            raise NOT_FOUND
        return u

    def users_list(self, request, token, params, body):
        """GET /Users: the users, filtered by `userName`, `externalId`, `displayName` or `id`,
        paged."""
        st, text = self.store, request.query_params.get("filter")
        rows = [u for u in st.users_list() if u["status"] != "deleted"]
        if text:
            attr, val = parse_filter(text, USER_ATTRS)
            rows = [
                u
                for u in rows
                if {
                    "username": u["email"] == val.lower(),
                    "externalid": u["external_id"] == val,
                    "displayname": u["name"].casefold() == val.casefold(),
                    "id": u["id"] == val,
                }[attr]
            ]
        base, (start, count) = _base(request), _page(request)
        return _listing([user_doc(u, base) for u in rows], start, count)

    def user_get(self, request, token, params, body):
        """GET /Users/{id}."""
        return _respond(user_doc(self._user(params["id"]), _base(request)))

    def user_create(self, request, token, params, body):
        """POST /Users: a new invited user, or a user SCIM deprovisioned earlier, back."""
        w = _body_fields(_json(body))
        email = w.get("email") or w.get("email_work")
        if not email:
            raise ScimError(400, "invalidValue", "userName is required.")
        st, base = self.store, _base(request)
        name = _name_of("", w) or ""
        active, ext = w.get("active", True), w.get("external_id")
        old = st.users_by_email(email)
        if old is not None and old["status"] != "disabled":
            raise ScimError(409, "uniqueness", "A user with that userName exists.")
        if old is not None:  # disabled earlier: only re-enable if SCIM itself deprovisioned them
            uid = self._return_user(old, name, active, ext, token)
        else:
            uid = self._add_user(email, name, active, ext, token)
        return _respond(
            user_doc(st.users_get(uid), base), 201, location=f"{base}{BASE}/Users/{uid}"
        )

    def _return_user(self, old: dict, name: str, active: bool, ext, token: dict) -> str:
        """A user SCIM deprovisioned earlier comes back: new details, and active again when asked.
        One an admin disabled stays disabled (409)."""
        st = self.store
        if old["disabled_by"] != "scim":
            if active:
                self._rec("scim.user.reactivate", token, result="refused", user=old["id"])
                raise ScimError(409, None, "user was disabled by an admin; re-enable in Keepfold")
            raise ScimError(409, "uniqueness", "A user with that userName exists.")
        fields = {**({"external_id": ext} if ext else {}), **({"name": name} if name else {})}
        if fields:
            self._store(lambda: st.users_update(old["id"], **fields))
        if active:
            self._activate(old["id"])
            self._rec("scim.user.reactivate", token, user=old["id"])
        return old["id"]

    def _add_user(self, email: str, name: str, active: bool, ext, token: dict) -> str:
        """A new user: invited, or disabled when the provider sends `active: false`."""
        st = self.store
        uid = self._store(
            lambda: st.users_add(
                email,
                name,
                "member",
                "invited" if active else "disabled",
                disabled_by=None if active else "scim",
            )
        )
        if ext:
            st.users_update(uid, external_id=ext)
        self._rec("scim.user.create", token, user=uid)
        return uid

    def user_put(self, request, token, params, body):
        """PUT /Users/{id}: replace the user's writable attributes."""
        doc = _json(body)
        u = self._user(params["id"])
        if "id" in doc and doc["id"] != u["id"]:
            raise ScimError(400, "mutability", "id cannot change.")
        w = _body_fields(doc)
        if "email" not in w and "email_work" not in w:
            raise ScimError(400, "invalidValue", "userName is required.")
        return self._update(request, token, u, w)

    def user_patch(self, request, token, params, body):
        """PATCH /Users/{id}: add, replace or remove attributes."""
        doc = _json(body)
        u = self._user(params["id"])
        w: dict = {}
        _patch_user(doc.get("Operations"), w)
        return self._update(request, token, u, w)

    def _update(self, request, token, u: dict, w: dict) -> Response:
        """Apply the working dict: fields first, then the active flag."""
        st, base = self.store, _base(request)
        fields: dict = {}
        if (email := w.get("email") or w.get("email_work")) and email != u["email"]:
            fields["email"] = email
        if (name := _name_of(u["name"], w)) is not None and name != u["name"]:
            fields["name"] = name
        if "external_id" in w and w["external_id"] != u["external_id"]:
            fields["external_id"] = w["external_id"]
        deprovisioned = "active" in w and not w["active"] and u["status"] != "disabled"
        reactivated = "active" in w and w["active"] and u["status"] == "disabled"
        if deprovisioned:
            self._guard_admin(u)  # before anything changes
        if reactivated and u["disabled_by"] != "scim":  # fail closed: NULL counts as admin
            self._rec("scim.user.reactivate", token, result="refused", user=u["id"])
            raise ScimError(409, None, "user was disabled by an admin; re-enable in Keepfold")
        if fields:
            self._store(lambda: st.users_update(u["id"], **fields))
            self._rec("scim.user.update", token, user=u["id"], fields=len(fields))
        if deprovisioned:
            self._deprovision(u, token)
        elif reactivated:
            self._activate(u["id"])
            self._rec("scim.user.reactivate", token, user=u["id"])
        return _respond(user_doc(st.users_get(u["id"]), base))

    def user_delete(self, request, token, params, body):
        """DELETE /Users/{id}: deprovision (disable, revoke tokens, export); never an erase."""
        u = self._user(params["id"])
        if u["status"] != "disabled":
            self._guard_admin(u)
            self._deprovision(u, token)
        return Response(status_code=204)

    def _guard_admin(self, u: dict) -> None:
        if (
            u["role"] == "admin"
            and u["status"] == "active"
            and not any(
                x["role"] == "admin" and x["status"] == "active" and x["id"] != u["id"]
                for x in self.store.users_list()
            )
        ):
            raise ScimError(403, None, "The last active admin cannot be deprovisioned here.")

    def _activate(self, uid: str) -> None:
        try:
            self.store.users_set(uid, status="active")
        except Denied:
            raise ScimError(
                403, None, "No seat is free; the license's seats are all taken."
            ) from None

    def _deprovision(self, u: dict, token: dict) -> None:
        """Disable, revoke every token, zip the personal space. Never removes it."""
        st = self.store
        st.users_set(u["id"], status="disabled", disabled_by="scim")  # access ends first
        revoked = tokens.revoke(st, user_id=u["id"], by="scim", via="scim")
        zipped = False
        try:
            with seams.acting_as(_operator(self.root)):
                exports.personal(self.root, _operator(self.root).view, u["id"], "scim deprovision")
            zipped = True
        except Denied:
            pass  # no personal space yet (never signed in): nothing to hand over
        except Exception as e:  # noqa: BLE001  (the account is already off; the type only)
            log.error("a SCIM deprovision export failed: %s", type(e).__name__)
        self._rec("scim.user.deprovision", token, user=u["id"], tokens=len(revoked), export=zipped)

    @staticmethod
    def _store(fn):
        try:
            return fn()
        except ValueError:
            raise ScimError(409, "uniqueness", "A user with that userName exists.") from None

    # -- groups ------------------------------------------------------------------------------

    def _group(self, gid: str) -> dict:
        g = self.store.groups_get(gid) if GROUP_RE.fullmatch(gid) else None
        if g is None or g["source"] != "scim":
            raise NOT_FOUND  # a local or sign-in-mapped group is not here
        return next(x for x in self.store.groups_list() if x["id"] == gid)

    def groups_list(self, request, token, params, body):
        """GET /Groups: the SCIM groups, filtered and paged; `excludedAttributes=members` leaves
        the member lists out."""
        rows = [g for g in self.store.groups_list() if g["source"] == "scim"]
        if text := request.query_params.get("filter"):
            attr, val = parse_filter(text, GROUP_ATTRS)
            rows = [
                g
                for g in rows
                if {
                    "displayname": g["name"].casefold() == val.casefold(),
                    "externalid": (g["external_id"] or g["id"]) == val,
                    "id": g["id"] == val,
                }[attr]
            ]
        base, (start, count) = _base(request), _page(request)
        skip = _skips_members(request)
        return _listing([group_doc(g, base, not skip) for g in rows], start, count)

    def group_get(self, request, token, params, body):
        """GET /Groups/{id}."""
        skip = _skips_members(request)
        return _respond(group_doc(self._group(params["id"]), _base(request), not skip))

    def _check_ids(self, ids) -> None:
        for i in ids:
            u = self.store.users_get(i)
            if u is None or u["status"] == "deleted":
                raise ScimError(400, "invalidValue", "A member is not a known user.")

    def group_create(self, request, token, params, body):
        """POST /Groups."""
        doc, st = _json(body), self.store
        name = _text(doc.get("displayName"), "displayName", n=GROUP_NAME)
        ext = _text(doc.get("externalId"), "externalId", empty=True) or None
        ids = _members(doc["members"], "add") if doc.get("members") is not None else []
        self._check_ids(ids)
        try:
            gid = st.groups_add(name, token["id"], "scim", ext)
        except ValueError:
            raise ScimError(
                409, "uniqueness", "A group with that displayName or externalId exists."
            ) from None
        if ext is None:
            st.groups_map(gid, "scim", gid)  # externalId is the group's own id when none is sent
        for i in dict.fromkeys(ids):
            st.groups_member(gid, i, token["id"], True)
        self._rec("scim.group.create", token, group=gid, members=len(set(ids)))
        base = _base(request)
        return _respond(
            group_doc(self._group(gid), base), 201, location=f"{base}{BASE}/Groups/{gid}"
        )

    def group_put(self, request, token, params, body):
        """PUT /Groups/{id}: replace the name, external id and members."""
        doc, g = _json(body), self._group(params["id"])
        if "id" in doc and doc["id"] != g["id"]:
            raise ScimError(400, "mutability", "id cannot change.")
        name = _text(doc.get("displayName"), "displayName", n=GROUP_NAME)
        ext = (
            _text(doc.get("externalId"), "externalId", empty=True) or g["id"]
            if "externalId" in doc
            else None
        )
        want = set(_members(doc.get("members") or [], "replace"))
        return self._group_apply(request, token, g, name=name, ext=ext, want=want)

    def group_patch(self, request, token, params, body):
        """PATCH /Groups/{id}: add, replace or remove the name, external id and members."""
        doc, g = _json(body), self._group(params["id"])
        change = _GroupChange(g["id"], set(g["member_ids"]))
        for op, path, value in _ops(doc.get("Operations")):
            for key, v in _group_items(op, path, value):
                _apply_group_op(change, op, key, v)
        return self._group_apply(
            request, token, g, name=change.name, ext=change.ext, want=change.members
        )

    def _group_apply(self, request, token, g, *, name, ext, want: set[str]) -> Response:
        """Change a group to `name` (None: keep), `ext` (None: keep) and exactly `want` members.
        Every value is checked before anything changes."""
        st = self.store
        have = set(g["member_ids"])
        self._check_ids(want - have)
        changed = {
            "name": name is not None and name != g["name"],
            "ext": ext is not None and ext != (g["external_id"] or g["id"]),
        }
        try:
            if changed["name"]:
                st.groups_rename(g["id"], name)
            if changed["ext"]:
                st.groups_map(g["id"], "scim", ext)
        except ValueError:
            raise ScimError(
                409, "uniqueness", "A group with that displayName or externalId exists."
            ) from None
        for i in sorted(want - have):
            st.groups_member(g["id"], i, token["id"], True)
        for i in sorted(have - want):
            st.groups_member(g["id"], i, token["id"], False)
        if any(changed.values()) or want != have:
            self._rec(
                "scim.group.update",
                token,
                group=g["id"],
                added=len(want - have),
                removed=len(have - want),
                renamed=changed["name"],
            )
        return _respond(group_doc(self._group(g["id"]), _base(request)))

    def group_delete(self, request, token, params, body):
        """DELETE /Groups/{id}: delete the group with its grants and memberships."""
        g = self._group(params["id"])
        gone = self.store.groups_delete(g["id"])
        self._rec(
            "scim.group.delete",
            token,
            group=g["id"],
            grants=gone[0] if gone else 0,
            members=gone[1] if gone else 0,
        )
        return Response(status_code=204)

    # -- the rest ----------------------------------------------------------------------------

    def static(self, name: str):
        """The handler that answers one of the static discovery documents."""

        def get(request, token, params, body):
            return _respond(static_docs(_base(request))[name])

        return get

    def bulk(self, request, token, params, body):
        """Bulk operations are not supported: 501."""
        raise ScimError(501, None, "Bulk operations are not supported.")

    # -- one request: gate, body, work in a thread, SCIM errors ------------------------------

    def endpoint(self, work):
        """A route handler around `work`: the token gate first, then the body, then the work in a
        thread; a ScimError becomes its SCIM answer."""

        async def handler(request: Request) -> Response:
            # the token is checked before the body is read or parsed
            got = await run_in_threadpool(self.gate, request)
            if isinstance(got, Response):
                return got
            body = await request.body() if request.method in ("POST", "PUT", "PATCH") else b""
            return await run_in_threadpool(self._work, work, request, got, body)

        return handler

    @staticmethod
    def _work(work, request, token, body) -> Response:
        try:
            return work(request, token, request.path_params, body)
        except ScimError as e:
            return error_response(e)
        except Exception as e:  # noqa: BLE001  (nothing is echoed: the type only)
            log.error("a SCIM request failed: %s", type(e).__name__)
            return error_response(ScimError(500, None, "The request failed."))


def routes(root, store: Store) -> list:
    """The /scim/v2 routes of one team root."""
    s = Scim(root, store)
    g, po = ["GET"], ["POST"]
    table = [
        ("/ServiceProviderConfig", g, s.static("ServiceProviderConfig")),
        ("/ResourceTypes", g, s.static("ResourceTypes")),
        ("/Schemas", g, s.static("Schemas")),
        ("/Users", g, s.users_list),
        ("/Users", po, s.user_create),
        ("/Users/{id}", g, s.user_get),
        ("/Users/{id}", ["PUT"], s.user_put),
        ("/Users/{id}", ["PATCH"], s.user_patch),
        ("/Users/{id}", ["DELETE"], s.user_delete),
        ("/Groups", g, s.groups_list),
        ("/Groups", po, s.group_create),
        ("/Groups/{id}", g, s.group_get),
        ("/Groups/{id}", ["PUT"], s.group_put),
        ("/Groups/{id}", ["PATCH"], s.group_patch),
        ("/Groups/{id}", ["DELETE"], s.group_delete),
        ("/Bulk", po, s.bulk),
    ]
    return [Route(BASE + path, s.endpoint(work), methods=m) for path, m, work in table]


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); no jobs."""
    return routes(root, Store(Path(root))), []


# ---- the CLI (`keepfold business scim token new|list|revoke`) ---------------------------------


def cli_scim(args: list[str]) -> int:
    """Run `keepfold business scim ...`; the exit code."""
    a = _scim_parser().parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.cmd == "new":
        return _cli_token_new(store, a)
    if a.cmd == "list":
        return _cli_token_list(store)
    return _cli_token_revoke(store, a)


def _scim_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business scim",
        description="SCIM provisioning for your sign-in provider.",
    )
    top = ap.add_subparsers(dest="what", required=True)
    tp = top.add_parser("token", help="SCIM tokens: valid on /scim/v2 only.", parents=[ROOT])
    sub = tp.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="Make a SCIM token; it is shown once.", parents=[ROOT])
    p.add_argument("--label", default="idp", help="Where it will be used, e.g. entra.")
    p.add_argument("--days", type=int, default=TTL_DAYS)
    sub.add_parser("list", help="List SCIM tokens (never the tokens themselves).", parents=[ROOT])
    p = sub.add_parser("revoke", help="Revoke a SCIM token.", parents=[ROOT])
    p.add_argument("token_id", help="The token's id (s-...).")
    return ap


def _cli_token_new(store: Store, a: argparse.Namespace) -> int:
    try:
        tid, raw = issue(store, a.label, a.days, by="cli")
    except ValueError as e:
        print(f"Not issued: {e}.")
        return 1
    print(f"SCIM token {tid} ({a.label}), valid {a.days} days. It works on /scim/v2 only.")
    print("It is shown this once; paste it into your provider's SCIM settings now:")
    print(raw)
    return 0


def _cli_token_list(store: Store) -> int:
    t = now()
    for r in store.scim_tokens_list():
        state = "revoked" if r["revoked_at"] else "expired" if r["expires_at"] <= t else "live"
        print(
            f"{r['id']}  {r['label']:<16} {state:<8} expires {r['expires_at'][:10]}  "
            f"last used {(r['last_used_at'] or '-')[:16]}"
        )
    return 0


def _cli_token_revoke(store: Store, a: argparse.Namespace) -> int:
    if not revoke(store, a.token_id, by="cli"):
        print(f"No live SCIM token {a.token_id!r}.")
        return 1
    print("Revoked 1 SCIM token.")
    return 0
