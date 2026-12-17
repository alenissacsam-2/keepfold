"""The Microsoft Graph helper: the token, paging, directory and group code that the
SharePoint, Teams and Outlook connector kinds share, written and reviewed once. It registers no
kind. A kind builds a `Graph` from its config, delegates `hosts()` and `auth()` to it, and calls
`get`, `pages`, `directory`, `identities`, `members` and `download`.

Vendor docs this follows (read 10 Dec 2026, read only):
- client credentials with a certificate:
  https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow
- the client assertion (alg PS256 with PSS padding, `x5t#S256` header, claims, `aud` = the token
  endpoint, `nbf` to `exp` at most 5 to 10 minutes):
  https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials
- SharePoint app-only access takes a certificate and a token for the tenant's SharePoint host:
  https://learn.microsoft.com/en-us/sharepoint/dev/solution-guidance/security-apponly-azuread
- paging, `@odata.nextLink` used whole: https://learn.microsoft.com/en-us/graph/paging
- throttling, 429 with `Retry-After` (the framework's `_Http` already types it):
  https://learn.microsoft.com/en-us/graph/throttling
- users: https://learn.microsoft.com/en-us/graph/api/user-list?view=graph-rest-1.0
- domains (`isVerified`): https://learn.microsoft.com/en-us/graph/api/domain-list?view=graph-rest-1.0
- a flat transitive member list:
  https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0
- the pre-authenticated download URL needs no Authorization header (X3):
  https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0

Credential: the certificate's private key as DER (or PEM) in the credstore blob `conn-<cid>`. The
tenant, client id and the certificate's SHA-256 thumbprint are config, not secret. The assertion is
signed PS256 (RSA-PSS), the only algorithm the vendor page names for an assertion with the SHA-256
`x5t#S256` header (RS256 goes with the legacy SHA-1 `x5t`, which this helper never sends).

Tokens: one per resource (Graph, and the tenant's SharePoint host), in this process only, kept until
5 minutes before their own expiry and dropped at the first refusal. A token is only ever sent to
its own host: `get` refuses another host, and `@odata.nextLink` pointing off the Graph host is
refused. SharePoint calls go through `sp_get`, which passes `auth=False` and its own header, because
the framework would otherwise overwrite it with the kind's Graph token.

Identities: `(user id, "email", address)` only for an enabled Member whose mail (or, with no mail,
its UPN) is in a domain Entra marks verified. Guests, disabled users and unknown types give none.
Snapshots of users and domains are at most 10 minutes old (T27); a failed refresh raises, it never
serves an older one. Groups are flattened by Graph's `transitiveMembers` (cycles never reach us);
only user members count.

A pre-authenticated download URL is a bearer secret (T25): `download` sends no auth header, checks
the host first, and nothing here formats a URL into an error or a log. Every upstream string is
untrusted; every refusal is a reason word."""

from __future__ import annotations

import base64
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from keepfold_business import conn
from keepfold_business.conn_answer import json_value
from keepfold_business.conn_sync import (
    Denied,
    NotFound,
    SyncError,
    load_rsa_key,
    secret_digest,
)
from keepfold_business.conn_sync import credential_der as credential_der

ASSERTION_ALG = "PS256"
DEFAULT_AUTHORITY, DEFAULT_GRAPH = "login.microsoftonline.com", "graph.microsoft.com"
ASSERTION_LIFE, ASSERTION_SKEW = 240, 60  # s: nbf back-dated 60 s, so exp is 300 s after nbf
TOKEN_MARGIN = timedelta(minutes=5)  # never use a token within 5 minutes of its own expiry
TOKEN_MAX_S = 24 * 3600  # a claimed lifetime beyond a day is not believed
SNAPSHOT_LIFE = timedelta(minutes=10)  # T27: the directory is at most this old
PAGE_TOP = 999  # /users takes $top up to 999
MAX_PAGES = 1000  # a list longer than a thousand pages is an error, never a silent cut
FORM = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
USER_TYPE = "#microsoft.graph.user"
GUID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
TENANT_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,250}[A-Za-z0-9])?")
HEX256_RE = re.compile(r"[0-9A-Fa-f]{64}")
B64_RE = re.compile(r"[A-Za-z0-9_-]{43}")
ADDR_RE = re.compile(r"[^@\s:/\\]{1,64}@([A-Za-z0-9.-]{1,253})")
KEYS = {"tenant", "client_id", "thumbprint", "authority", "graph_host", "sharepoint_host"}

# (authority, tenant, client id, resource host) -> (hash of key and thumbprint, token, valid until)
_TOKENS: dict[tuple, tuple[bytes, str, datetime]] = {}
# (graph host, tenant, client id) -> (fetched at, snapshot)
_SNAPSHOTS: dict[tuple, tuple[datetime, Directory]] = {}


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- config --------------------------------------------------------------------------------------


def check(rest: dict, *, sharepoint: bool = False) -> dict:
    """Validate the helper's own keys out of a kind's config (`KEYS`; a kind adds them to its own
    key set and keeps the rest). `thumbprint` is the certificate's SHA-256 thumbprint, hex or
    base64url, stored as base64url; the SHA-1 one the portal shows first is refused, the header
    this helper sends is `x5t#S256`. The common tenant aliases are refused: an app-only token
    needs the one tenant. `sharepoint=True` makes `sharepoint_host` required."""
    out: dict = {}
    t = rest.get("tenant")
    if (
        not isinstance(t, str)
        or not TENANT_RE.fullmatch(t)
        or t.lower() in ("common", "organizations", "consumers")
    ):
        raise ValueError("tenant must be the directory (tenant) id or its domain name")
    out["tenant"] = t
    c = rest.get("client_id")
    if not isinstance(c, str) or not GUID_RE.fullmatch(c):
        raise ValueError("client_id must be the application (client) id")
    out["client_id"] = c.lower()
    out["thumbprint"] = _thumbprint(rest.get("thumbprint"))
    for k, default in (("authority", DEFAULT_AUTHORITY), ("graph_host", DEFAULT_GRAPH)):
        out[k] = conn.check_host(rest[k]) if rest.get(k) is not None else default
    if rest.get("sharepoint_host") is not None:
        out["sharepoint_host"] = conn.check_host(rest["sharepoint_host"])
    elif sharepoint:
        raise ValueError("sharepoint_host is required")
    return out


def _thumbprint(v) -> str:
    if isinstance(v, str) and HEX256_RE.fullmatch(v):
        return base64.urlsafe_b64encode(bytes.fromhex(v)).decode().rstrip("=")
    if isinstance(v, str) and B64_RE.fullmatch(v):
        return v
    raise ValueError("thumbprint must be the certificate's SHA-256 thumbprint")


# ---- the certificate key -------------------------------------------------------------------------


def _ok_id(v) -> str | None:
    return v.lower() if isinstance(v, str) and GUID_RE.fullmatch(v) else None


class User(NamedTuple):
    """One Entra user as the directory snapshot keeps it."""

    mail: str  # lower-case, "" when none
    upn: str
    member: bool  # userType is exactly Member
    enabled: bool  # accountEnabled is exactly true


class Directory:
    """A snapshot of the tenant's users and verified domains."""

    def __init__(self, users: dict[str, User], verified: frozenset[str]):
        self.users, self.verified = users, verified
        names: dict[str, str | None] = {}
        for oid, u in users.items():
            for n in {u.mail, u.upn} - {""}:
                names[n] = None if n in names and names[n] != oid else oid  # a shared name: no one
        self._names = names

    def oid_of(self, name) -> str | None:
        """The user id of a UPN or mail address, None for an unknown or shared one."""
        return self._names.get(name.strip().lower()) if isinstance(name, str) else None

    def identities(self) -> list[tuple[str, str, str]]:
        """`(user id, "email", address)` for each enabled Member with a verified-domain address."""
        out = []
        for oid, u in sorted(self.users.items()):
            addr = u.mail or u.upn
            m = ADDR_RE.fullmatch(addr)
            if u.member and u.enabled and m and m[1] in self.verified:
                out.append((oid, "email", addr))
        return out


# ---- the helper ----------------------------------------------------------------------------------


def _read_token(d, now: datetime) -> tuple[str, datetime]:
    """The access token of a token answer and the time to stop using it (its lifetime, cut at a
    day, less the margin). Any other shape is `bad_token`."""
    tok = d.get("access_token") if isinstance(d, dict) else None
    life = d.get("expires_in") if isinstance(d, dict) else None
    life = int(life) if isinstance(life, str) and life.isdigit() else life
    if (
        not isinstance(tok, str)
        or not tok.isascii()
        or not tok.strip()
        or str(d.get("token_type", "")).lower() != "bearer"
        or isinstance(life, bool)
        or not isinstance(life, int)
        or life <= 0
    ):
        raise Denied("bad_token")
    return tok, now + timedelta(seconds=min(life, TOKEN_MAX_S)) - TOKEN_MARGIN


class Graph:
    """One Entra app with a certificate: tokens, Graph and SharePoint calls, the directory."""

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.tenant, self.client_id, self.thumb = cfg["tenant"], cfg["client_id"], cfg["thumbprint"]
        self.authority = cfg.get("authority") or DEFAULT_AUTHORITY
        self.graph_host = cfg.get("graph_host") or DEFAULT_GRAPH
        self.sp_host = cfg.get("sharepoint_host")
        self.base = f"https://{self.graph_host}/v1.0"
        self._key: rsa.RSAPrivateKey | None = None
        self._fp = b""

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist: Graph, the login authority and the SharePoint host."""
        return tuple(h for h in (self.graph_host, self.authority, self.sp_host) if h)

    # -- tokens

    def _ck(self, host: str) -> tuple:
        return (self.authority, self.tenant, self.client_id, host)

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The kind's `auth` hook: the Graph token for this turn. Loads the key and keeps it (the
        object, not the bytes) for `sp_get`."""
        self._key = load_rsa_key(secret)
        self._fp = secret_digest(secret + self.thumb.encode())
        return {"Authorization": "Bearer " + self._token(http, self.graph_host)}

    def _token(self, http, host: str) -> str:
        if self._key is None:
            raise Denied("no_credential")
        ck, now = self._ck(host), _utcnow()
        if (cached := conn.cached_token(_TOKENS, ck, self._fp, now)) is not None:
            return cached
        endpoint = f"https://{self.authority}/{self.tenant}/oauth2/v2.0/token"
        body = urlencode(
            {
                "scope": f"https://{host}/.default",
                "client_id": self.client_id,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": self._assertion(endpoint, now),
                "grant_type": "client_credentials",
            }
        )
        _, _, raw = http(endpoint, method="POST", headers=FORM, body=body.encode(), auth=False)
        tok, until = _read_token(json_value(raw), now)
        _TOKENS[ck] = (self._fp, tok, until)  # a lifetime under the margin is used once, not kept
        return tok

    def _assertion(self, endpoint: str, now: datetime) -> str:
        """The signed client assertion (a short PS256 JWT) that proves the certificate's key."""
        iat = int(now.timestamp())
        return jwt.encode(
            {
                "aud": endpoint,
                "iss": self.client_id,
                "sub": self.client_id,
                "jti": str(uuid.uuid4()),
                "nbf": iat - ASSERTION_SKEW,
                "iat": iat,
                "exp": iat + ASSERTION_LIFE,
            },
            self._key,
            algorithm=ASSERTION_ALG,
            headers={"x5t#S256": self.thumb},
        )

    def _call(self, http, host: str, url: str, **kw):
        try:
            return http(url, **kw)
        except Denied:
            _TOKENS.pop(self._ck(host), None)  # a refused token is bought again next turn
            raise

    def _on(self, url: str, host: str) -> None:
        p = urlsplit(url)
        try:
            port = p.port
        except ValueError:
            port = -1
        if (
            p.scheme != "https"
            or p.hostname != host
            or p.username
            or p.password
            or port not in (None, 443)
        ):
            raise SyncError("bad_host")

    # -- calls

    def get(self, http, url: str, **kw):
        """A Graph call with the Graph token (the kind's auth header). A URL on any other host is
        refused: the token goes nowhere else."""
        self._on(url, self.graph_host)
        return self._call(http, self.graph_host, url, **kw)

    def sp_get(self, http, url: str, **kw):
        """A SharePoint call with the tenant's SharePoint token, on the SharePoint host only."""
        if not self.sp_host:
            raise SyncError("no_sharepoint")
        self._on(url, self.sp_host)
        h = {
            **(kw.pop("headers", None) or {}),
            "Authorization": "Bearer " + self._token(http, self.sp_host),
        }
        return self._call(http, self.sp_host, url, headers=h, auth=False, **kw)

    def download(self, http, url: str) -> bytes:
        """A pre-authenticated download URL (X3, T25): no auth header, only on one of this
        connector's hosts, and the URL is in no error."""
        p = urlsplit(url) if isinstance(url, str) else None
        if not p or p.scheme != "https" or p.hostname not in self.hosts() or p.username:
            raise SyncError("download_host")
        return http(url, auth=False)[2]

    def _link(self, v) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise SyncError("bad_answer")
        try:
            self._on(v, self.graph_host)
        except SyncError:
            raise SyncError("bad_next_link") from None  # a link off the Graph host: never followed
        return v

    def page(self, http, url: str) -> tuple[list[dict], str | None, str | None]:
        """One Graph page: `(items, nextLink, deltaLink)`; both links are host-checked."""
        d = json_value(self.get(http, url)[2])
        items = d.get("value") if isinstance(d, dict) else None
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise SyncError("bad_answer")
        return items, self._link(d.get("@odata.nextLink")), self._link(d.get("@odata.deltaLink"))

    def pages(self, http, url: str, *, gone_ok: bool = False) -> list[dict]:
        """Every item of a list or the call raises: a part is never returned. A repeated link is a
        loop. `gone_ok`: a 404 on the first page is an empty list (a deleted parent)."""
        out, seen = [], set()
        while url:
            if url in seen or len(seen) >= MAX_PAGES:
                raise SyncError("loop" if url in seen else "too_many_pages")
            seen.add(url)
            try:
                items, url, _ = self.page(http, url)
            except NotFound:
                if gone_ok and len(seen) == 1:
                    return []
                raise
            out += items
        return out

    # -- directory snapshot, identities, groups

    def directory(self, http) -> Directory:
        """The tenant's users and verified domains, never older than `SNAPSHOT_LIFE`."""
        ck, now = (self.graph_host, self.tenant, self.client_id), _utcnow()
        hit = _SNAPSHOTS.get(ck)
        if hit and now - hit[0] < SNAPSHOT_LIFE:
            return hit[1]
        _SNAPSHOTS.pop(ck, None)
        fields = "id,mail,userPrincipalName,userType,accountEnabled"
        users: dict[str, User] = {}
        for u in self.pages(http, f"{self.base}/users?$select={fields}&$top={PAGE_TOP}"):
            if (oid := _ok_id(u.get("id"))) is not None:
                users[oid] = User(
                    _low(u.get("mail")),
                    _low(u.get("userPrincipalName")),
                    u.get("userType") == "Member",
                    u.get("accountEnabled") is True,
                )
        verified = frozenset(
            d["id"].lower()
            for d in self.pages(http, f"{self.base}/domains")
            if d.get("isVerified") is True and isinstance(d.get("id"), str)
        )
        _SNAPSHOTS[ck] = (now, snap := Directory(users, verified))
        return snap

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Enabled member users whose mail is in a verified domain."""
        return self.directory(http).identities()

    def group_members(self, http, gid: str) -> frozenset[str]:
        """The user ids in a group, nested groups flattened by Graph. A group that is gone has no
        members (it grants nothing); any other failure raises."""
        if (g := _ok_id(gid)) is None:
            raise SyncError("bad_group")
        rows = self.pages(http, f"{self.base}/groups/{g}/transitiveMembers", gone_ok=True)
        return frozenset(
            i
            for r in rows
            if r.get("@odata.type") == USER_TYPE and (i := _ok_id(r.get("id"))) is not None
        )

    def members(self, http, group_ids) -> list[tuple[str, str]]:
        """The flat `(group, user)` closure for X1, whole or raising, sorted."""
        out: set[tuple[str, str]] = set()
        for gid in group_ids:
            g = _ok_id(gid)
            out |= {(g, u) for u in self.group_members(http, gid)}
        return sorted(out)


def _low(v) -> str:
    return v.strip().lower() if isinstance(v, str) else ""


def make(cfg: dict) -> Graph:
    """The Graph helper for a checked config."""
    return Graph(cfg)


class GraphHooks:
    """The framework hooks every Microsoft kind passes through to its `Graph` helper (`self.g`).
    Each kind writes its own `members`: what groups it reads differs."""

    g: Graph

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist of the Graph helper."""
        return self.g.hosts()

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The `auth` hook: the Graph token for this turn."""
        return self.g.auth(secret, http)

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Upstream identities from the Graph directory."""
        return self.g.identities(http)
