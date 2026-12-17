"""The Atlassian helper: the token grant, paging, group closure and identities that the
Confluence and Jira kinds share. It registers no kind. A kind subclasses `Atlassian`, sets `product`
(`confluence` or `jira`) and keeps its own scopes, changes, text and ACL.

Upstream docs (read 10 Dec 2026):
- service account OAuth 2.0 client credentials, one POST to auth.atlassian.com, a 60 minute token:
  https://support.atlassian.com/user-management/docs/create-oauth-2-0-credential-for-service-accounts/
- calls go through `api.atlassian.com/ex/<product>/<cloudId>` (same page); the cloud id is also in
  `https://<site>/_edge/tenant_info`
- Confluence v2 cursor paging, `_links.next` is a path-only URL with a `cursor` query:
  https://developer.atlassian.com/cloud/confluence/openapi-v2.v3.json
- Confluence v1 groups and `membersByGroupId` (`start`, `limit`, `results`, `size`):
  https://developer.atlassian.com/cloud/confluence/rest/v1/api-group-group/
- Jira `group/bulk` and `group/member` (`startAt`, `maxResults`, `values`, `isLast`):
  https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json
- organization admin API, `GET /admin/v1/orgs/{orgId}/users` (managed accounts, scope
  `read:accounts:admin`), org API key as Bearer, `links.next` cursor:
  https://developer.atlassian.com/cloud/admin/organization/rest/api-group-users/
  https://developer.atlassian.com/cloud/admin/organization/rest/intro/
- rate limits (429, integer `Retry-After`, ISO 8601 `X-RateLimit-Reset`; the admin API names no
  `Retry-After`, so `conn_sync` waits its default 60 s):
  https://developer.atlassian.com/cloud/confluence/rate-limiting/

Credential (one credstore blob `conn-<cid>`, JSON): `{"client_id", "client_secret"}` and an optional
`"org_api_key"`. Under 2560 bytes: client id and secret are short, the org key is a short token.
The id and secret buy a token; the org key is sent only to the admin API (`auth=False` plus its own
header), the token only to the product API. Neither goes anywhere else, and neither is ever put in
an error, a log line or a return value.

Authentication: a token lasts at most the 60 minutes Atlassian gives (`expires_in` is respected),
is used until 5 minutes before its own expiry, is kept in this process only, and is dropped at the
first refusal of the product API (401 or 403), so the next turn buys a new one.

Identities (`identities`): `(account id as ext, "email", email)` from the org admin API, for active
`atlassian` accounts of the organization (managed accounts: the admin API lists no others, and a
managed account's email is in a domain the organization verified). Without `org_api_key` and
`org_id` there are no email identities: only admin mappings work.

The accountId ext: an accountId may hold colons (`712020:...`), which `conn.EXT_RE` forbids. The ext
holds each colon as a dot (`account_ext`) and `account_id` maps it back. That is exact because an
accountId never holds a dot; one that does, or whose ext would not pass `conn.EXT_RE`, is refused
(`ValueError`): such a user is left out of the closure and of the identities (only less is granted).

Group closure (`members`, the X1 hook): Atlassian cloud groups do not nest, so
"flat" is every group's direct members, listed page by page, each user once per group, never a
customer (service desk) or an inactive user. A listing that does not finish raises: a part of a
closure is never returned.

Every upstream string is untrusted. This module never imports a network library: `http` is the
framework's, bound to `hosts()`."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from keepfold_business import conn
from keepfold_business.conn_answer import json_value, rows_of
from keepfold_business.conn_sync import Denied, SyncError, secret_digest

API_HOST, AUTH_HOST = "api.atlassian.com", "auth.atlassian.com"
TOKEN_URL = f"https://{AUTH_HOST}/oauth/token"
TOKEN_LIFE = timedelta(minutes=60)  # what Atlassian gives; `expires_in` may only shorten it
TOKEN_MARGIN = timedelta(minutes=5)  # never use a token within 5 minutes of its own expiry
LIST_PER = 100  # asked per page; a server may give fewer (its own `limit` is then used)
MAX_PAGES = 200  # a list longer than 20 000 pages is an error, never a silent cut
ACCEPT = {"Accept": "application/json"}

KEYS = {"cloud_id", "org_id", "site"}  # the config keys `check_site` owns
PRODUCTS = ("confluence", "jira")
CLOUD_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ORG_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
SECRET_RE = re.compile(r"[\x21-\x7e]{1,4096}")  # printable ASCII, no space: header- and form-safe
PATH_RE = re.compile(r"/[A-Za-z0-9._~%@:=+/-]{1,400}")
GROUP_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}")
ID_RE = re.compile(r"[0-9]{1,18}")  # a Confluence or Jira numeric id
CURSOR_RE = re.compile(r"[A-Za-z0-9_.~=%-]{1,512}")  # a bare next-page cursor (the admin API)

# (start parameter, limit parameter) of the two offset-paged APIs
CONF, JIRA = ("start", "limit"), ("startAt", "maxResults")

# product -> (groups path, rows key, id key, paging); members path, rows key, paging
GROUPS = {
    "confluence": ("/wiki/rest/api/group", "results", "id", CONF),
    "jira": ("/rest/api/3/group/bulk", "values", "groupId", JIRA),
}
MEMBERS = {
    "confluence": ("/wiki/rest/api/group/{}/membersByGroupId", "results", CONF),
    "jira": ("/rest/api/3/group/member", "values", JIRA),
}

# the access token, in memory only: client id -> (hash of the whole credential, token, valid until)
_TOKENS: dict[str, tuple[bytes, str, datetime]] = {}


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- config ----------------------------------------------------------


def check_site(rest: dict) -> dict:
    """The shared config keys: `cloud_id` (the site's UUID, required), `org_id` (for identities,
    optional) and `site` (the site's host name, optional: a kind builds item links from it). Keys
    that are not these are the kind's own: left alone, never passed on."""
    out: dict = {}
    cloud = rest.get("cloud_id")
    if not isinstance(cloud, str) or not CLOUD_RE.fullmatch(cloud.strip().lower()):
        raise ValueError("cloud_id must be the site's cloud id (a UUID)")
    out["cloud_id"] = cloud.strip().lower()
    if rest.get("org_id") is not None:
        org = rest["org_id"]
        if not isinstance(org, str) or not ORG_RE.fullmatch(org):
            raise ValueError("org_id must be the Atlassian organization id")
        out["org_id"] = org
    if rest.get("site") is not None:
        site = conn.check_host(rest["site"])
        if not site.endswith(".atlassian.net"):
            raise ValueError("site must be a name under atlassian.net")
        out["site"] = site
    return out


class Cred(NamedTuple):
    """The parsed credential: client id, client secret and the optional admin API key."""

    client_id: str
    client_secret: str
    org_key: str | None


def parse_credential(secret: bytes) -> Cred:
    """The credstore blob. One reason word on any fault, never a part of the blob."""
    try:
        d = json.loads(secret)
    except ValueError:  # incl. a blob that is not UTF-8
        raise Denied("bad_credential") from None
    if not isinstance(d, dict) or set(d) - {"client_id", "client_secret", "org_api_key"}:
        raise Denied("bad_credential")
    org = d.get("org_api_key")
    parts = (d.get("client_id"), d.get("client_secret"), org)
    if not all(isinstance(p, str) and SECRET_RE.fullmatch(p) for p in parts[:2]) or not (
        org is None or (isinstance(org, str) and SECRET_RE.fullmatch(org))
    ):
        raise Denied("bad_credential")
    return Cred(parts[0], parts[1], org)


# ---- the accountId ext ----------------------------------------------------------


def account_ext(account_id) -> str:
    """The ext of a principal for an accountId: each colon becomes a dot. `ValueError` for an id
    holding a dot (the mapping back would be ambiguous) or one `conn.EXT_RE` refuses."""
    if not isinstance(account_id, str) or "." in account_id:
        raise ValueError("account id")
    ext = account_id.replace(":", ".")
    if not conn.EXT_RE.fullmatch(ext):
        raise ValueError("account id")
    return ext


def account_id(ext: str) -> str:
    """The accountId of an ext made by `account_ext`: every dot is a colon."""
    return ext.replace(".", ":")


def numeric_id(v) -> str | None:
    """An Atlassian numeric id (an int or its decimal text) as text, else None."""
    v = str(v) if isinstance(v, int) and not isinstance(v, bool) else v
    return v if isinstance(v, str) and ID_RE.fullmatch(v) else None


def group_ext(v) -> str | None:
    """A group id as an ext, or None (such a group is left out: only less is granted)."""
    return v if isinstance(v, str) and GROUP_RE.fullmatch(v) and conn.EXT_RE.fullmatch(v) else None


def user_ext(v) -> str | None:
    """An accountId as an ext, or None when it has none (such a user is left out)."""
    try:
        return account_ext(v)
    except ValueError:
        return None


def seg(value) -> str:
    """One path segment from an upstream id: percent-encoded, never `.` or `..` or empty."""
    if not isinstance(value, str) or value in ("", ".", ".."):
        raise SyncError("bad_path")
    return quote(value, safe="")


# ---- small parsers ----------------------------------------------------------


def _buy_token(http, cred: Cred) -> tuple[str, int]:
    """Exchange the client credentials for a bearer token: (token, lifetime in seconds)."""
    body = urlencode(
        {
            "grant_type": "client_credentials",
            "client_id": cred.client_id,
            "client_secret": cred.client_secret,
        }
    ).encode()
    _, _, raw = http(
        TOKEN_URL,
        method="POST",
        body=body,
        auth=False,
        headers={**ACCEPT, "Content-Type": "application/x-www-form-urlencoded"},
    )
    d = json_value(raw)
    token = d.get("access_token") if isinstance(d, dict) else None
    kind = d.get("token_type", "Bearer") if isinstance(d, dict) else None
    life = d.get("expires_in") if isinstance(d, dict) else None
    if (
        not isinstance(token, str)
        or not SECRET_RE.fullmatch(token)
        or not (isinstance(kind, str) and kind.lower() == "bearer")
    ):
        raise Denied("bad_token")  # the length of a token is never assumed
    if isinstance(life, int) and not isinstance(life, bool) and life > 0:
        return token, life
    return token, int(TOKEN_LIFE.total_seconds())


def _link(d: dict):
    for k in ("_links", "links"):  # Confluence v2 and the admin API
        if isinstance(d.get(k), dict) and d[k].get("next"):
            return d[k]["next"]
    return None


# ---- the helper ----------------------------------------------------------


class Atlassian:
    """What the Confluence and Jira kinds share: auth, paging, the group closure."""

    product = ""  # "confluence" or "jira": the kind sets it

    def __init__(self, cfg: dict):
        if self.product not in PRODUCTS:
            raise ValueError("product")
        self.cid, self.cloud = cfg["cid"], cfg["cloud_id"]
        self.org, self.site = cfg.get("org_id"), cfg.get("site")
        self.root = f"/ex/{self.product}/{self.cloud}"
        self._client: str | None = None  # key of this connector's token
        self._org_key: str | None = None  # in this object only, for the length of one turn

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: the Atlassian API and token hosts."""
        return (API_HOST, AUTH_HOST)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """A token for this turn: cached in memory, until 5 minutes before it expires. The cache
        holds a hash of the credential, so a rotated secret buys a new token at once."""
        cred = parse_credential(secret)
        self._client, self._org_key = cred.client_id, cred.org_key
        fp, now = secret_digest(secret), _utcnow()
        token = conn.cached_token(_TOKENS, cred.client_id, fp, now)
        if token is None:
            token, secs = _buy_token(http, cred)
            until = now + min(timedelta(seconds=secs), TOKEN_LIFE) - TOKEN_MARGIN
            if until > now:
                _TOKENS[cred.client_id] = (
                    fp,
                    token,
                    until,
                )  # shorter than that: used once, not kept
        return {"Authorization": f"Bearer {token}"}

    def _call(self, http: Callable, url: str, *, org: bool = False):
        """One GET, parsed. A product answer of 401 or 403 drops the token (bought again next turn);
        an admin API refusal is the org key's, so it leaves the token alone."""
        if org:
            if not self._org_key:
                raise Denied("no_org_key")
            _, _, raw = http(
                url, auth=False, headers={**ACCEPT, "Authorization": f"Bearer {self._org_key}"}
            )
        else:
            try:
                _, _, raw = http(url, headers=ACCEPT)
            except Denied:
                _TOKENS.pop(self._client or "", None)
                raise
        return json_value(raw)

    # -- calls and paging

    def _url(self, path: str, params: dict | None, org: bool) -> str:
        full = path if org else self.root + path
        if (
            not path.startswith("/")
            or not PATH_RE.fullmatch(full)
            or "//" in full
            or ".." in full.split("/")
        ):
            raise SyncError("bad_path")
        return f"https://{API_HOST}{full}" + (f"?{urlencode(params)}" if params else "")

    def get(self, http, path: str, params: dict | None = None):
        """One product call, parsed JSON. `path` starts with `/`; ids in it go through `seg`."""
        return self._call(http, self._url(path, params, False))

    def cursor_all(
        self,
        http,
        path: str,
        params: dict | None = None,
        key: str = "results",
        *,
        org: bool = False,
    ) -> list[dict]:
        """Every row of a cursor-paged list (Confluence v2, the admin API), or the call raises. The
        next link may point only at the same endpoint on `api.atlassian.com`: a page of an upstream
        cannot send the token anywhere else. `org=True` is the admin API (the org key)."""
        url, seen, out = self._url(path, params, org), set(), []
        for _ in range(MAX_PAGES):
            if url in seen:
                raise SyncError("bad_link")
            seen.add(url)
            d = self._call(http, url, org=org)
            out += rows_of(d, key)
            if (link := _link(d)) is None:
                return out
            url = self._follow(link, url, "" if org else self.root)
        raise SyncError("too_many_pages")

    @staticmethod
    def _follow(link, url: str, root: str) -> str:
        """The next page's URL. A bare token is a cursor for the same call; a URL or path may only
        continue the same endpoint on `api.atlassian.com`."""
        if not isinstance(link, str) or len(link) > 2000 or "\\" in link:
            raise SyncError("bad_link")
        cur = urlsplit(url)
        if CURSOR_RE.fullmatch(link):  # no `/`, `?`, `#` or `\`: it can only be a cursor value
            q = [(k, v) for k, v in parse_qsl(cur.query) if k != "cursor"] + [("cursor", link)]
            return f"https://{API_HOST}{cur.path}?{urlencode(q, quote_via=quote)}"
        p = urlsplit(link)
        if p.netloc and not (p.scheme == "https" and p.netloc == API_HOST):
            raise SyncError("bad_link")
        path = p.path if p.netloc or p.path.startswith(("/ex/", "/admin/")) else root + p.path
        if unquote(path) != unquote(cur.path) or not p.query:
            raise SyncError("bad_link")
        return f"https://{API_HOST}{path}?{p.query}"

    def offset_all(
        self, http, path: str, params: dict | None, key: str, style: tuple[str, str]
    ) -> list[dict]:
        """Every row of an offset-paged list, or the call raises. It ends at `isLast` (Jira), at an
        empty page, or (Confluence v1) at a page shorter than the limit the server reports."""
        start_p, limit_p = style
        out, start = [], 0
        for _ in range(MAX_PAGES):
            d = self.get(http, path, {**(params or {}), start_p: start, limit_p: LIST_PER})
            rows = rows_of(d, key)
            out += rows
            if not rows or d.get("isLast") is True:
                return out
            if "isLast" not in d:
                lim = d.get("limit")
                if len(rows) < (lim if isinstance(lim, int) and lim > 0 else LIST_PER):
                    return out
            start += len(rows)
        raise SyncError("too_many_pages")

    # -- the group closure (X1)

    def groups(self, http) -> list[str]:
        """Every group id of the site, sorted; an id that cannot be an ext is left out (no reader
        is made from it)."""
        path, key, idk, style = GROUPS[self.product]
        ids = {
            g[idk]
            for g in self.offset_all(http, path, None, key, style)
            if isinstance(g.get(idk), str)
            and GROUP_RE.fullmatch(g[idk])
            and conn.EXT_RE.fullmatch(g[idk])
        }
        return sorted(ids)

    def group_users(self, http, group_id: str) -> list[str]:
        """The ext of every active, non-customer member of one group, sorted. A user whose id
        `account_ext` refuses is left out."""
        path, key, style = MEMBERS[self.product]
        if self.product == "confluence":
            rows = self.offset_all(http, path.format(seg(group_id)), None, key, style)
        else:
            rows = self.offset_all(
                http, path, {"groupId": group_id, "includeInactiveUsers": "false"}, key, style
            )
        out = set()
        for u in rows:
            if u.get("active") is False or u.get("accountType") == "customer":
                continue
            try:
                out.add(account_ext(u.get("accountId")))
            except ValueError:
                continue
        return sorted(out)

    def members(self, http) -> list[tuple[str, str]]:
        """X1: `(group ext, user ext)` for every group, flat, whole or raise."""
        return [(g, u) for g in self.groups(http) for u in self.group_users(http, g)]

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        """`(account id ext, "email", email)` of the organization's active managed accounts. Empty
        without `org_api_key` and `org_id`. A refused org key raises `Denied`: the pass fails and
        the last good mappings stand."""
        if not (self._org_key and self.org):
            return []
        out = []
        for u in self.cursor_all(
            http, f"/admin/v1/orgs/{seg(self.org)}/users", None, "data", org=True
        ):
            email = u.get("email")
            if (
                u.get("account_type") != "atlassian"
                or u.get("account_status") != "active"
                or not isinstance(email, str)
                or "@" not in email
            ):
                continue
            try:
                out.append((account_ext(u.get("account_id")), "email", email))
            except ValueError:
                continue
        return out
