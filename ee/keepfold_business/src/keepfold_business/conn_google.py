"""The Google helper: what the `gdrive`, `gmail` and `gmeet` kinds share. It registers no
kind. A kind builds one `Google` per turn (`make` runs every turn) and delegates to it:

- `auth(secret, http)`: loads the service-account key for this turn and returns no header. Every
  call below adds its own `Authorization`, because a token belongs to a (subject, scopes) pair and
  Gmail uses one subject per mailbox. The kind's hosts are `HOSTS` plus its own API host;
- `request(http, url, subject=, scopes=)`: one call with a delegated token (never the kind's
  default header: `auth=False`), the token dropped when the answer is `Denied`;
- `snapshot(http)`: the Directory's users, groups and verified domains, never older than 10 min,
  whole or not at all;
- `members(http)`: the X1 hook's answer, every (group id, user id) pair flat, nested groups
  expanded, cycles ended; `identities(http)`: `(Directory user id, "email", primaryEmail)`;
- `limited(status, body)`: the X2 hook, which tells Google's rate-limit 403 from a real one.

Authentication (service account with domain-wide delegation, the JWT bearer grant): an RS256 JWT
(`iss` the service account, `sub` the delegated user, `scope`, `aud` the token URL, `iat`, `exp`
within the one hour Google allows; `kid` the key id) is POSTed form-encoded with grant type
`urn:ietf:params:oauth:grant-type:jwt-bearer`; the answer's `access_token` is kept in this
process only, at most 50 minutes and less when `expires_in` says so, and dropped at the first
`Denied`. A super admin must authorize the client id and scopes for delegation (it can take up to
24 hours). Every scope this module will request is read-only except Gmail's `settings.basic`
(delegates), which is used only for the delegate listing: nothing else can be
asked for, and nothing is ever written upstream.

Identities and groups: only an active user (not suspended, not archived) is mapped, and only a
primary email in a domain the Directory marks `verified`. Aliases, verified domain aliases,
`CUSTOMER` (everyone) and `EXTERNAL` members are left out: they grant less, never more. A user
or group id is the Directory's immutable id; an email is looked up in the snapshot, never trusted.

Errors are reason words (`Denied("bad_token")`, `SyncError("bad_answer")`): no key, token,
assertion or answer text is in any message, and this module never logs.

Google's docs read for this module (10 Dec 2026):
- https://developers.google.com/identity/protocols/oauth2/service-account  (JWT, token request)
- https://developers.google.com/workspace/drive/api/guides/handle-errors  (403 and 429 reasons)
- https://developers.google.com/workspace/admin/directory/v1/limits  (Directory rate limits)
- https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list
- https://developers.google.com/workspace/admin/directory/reference/rest/v1/groups/list
- https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/list
- https://developers.google.com/workspace/admin/directory/reference/rest/v1/members  (Member type)
- https://developers.google.com/workspace/admin/directory/reference/rest/v1/domains/list
- https://developers.google.com/workspace/admin/directory/v1/guides/authorizing  (scopes)
- https://developers.google.com/workspace/gmail/api/auth/scopes  (Gmail scopes)
- https://developers.google.com/workspace/gmail/api/reference/quota  (a 403 "User rate limit")"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from keepfold_business import conn
from keepfold_business.conn_answer import json_object, json_value
from keepfold_business.conn_sync import (
    Denied,
    NotFound,
    SyncError,
    load_rsa_key,
    secret_digest,
)
from keepfold_business.conn_sync import credential_der as credential_der

TOKEN_URL = "https://oauth2.googleapis.com/token"
DIRECTORY = "https://admin.googleapis.com/admin/directory/v1"
HOSTS = ("oauth2.googleapis.com", "admin.googleapis.com")  # a kind adds its own API host
GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"

_AUTH = "https://www.googleapis.com/auth/"
DIR_USERS = _AUTH + "admin.directory.user.readonly"
DIR_GROUPS = _AUTH + "admin.directory.group.readonly"  # groups.list takes no narrower scope
DIR_MEMBERS = _AUTH + "admin.directory.group.member.readonly"
DIR_DOMAINS = _AUTH + "admin.directory.domain.readonly"
DIRECTORY_SCOPES = (DIR_USERS, DIR_GROUPS, DIR_MEMBERS, DIR_DOMAINS)
DRIVE_READ = _AUTH + "drive.readonly"
GMAIL_READ = _AUTH + "gmail.readonly"
GMAIL_SETTINGS = _AUTH + "gmail.settings.basic"  # not read-only: delegates.list only
MEET_READ = _AUTH + "meetings.space.readonly"
ALLOWED_SCOPES = frozenset((*DIRECTORY_SCOPES, DRIVE_READ, GMAIL_READ, GMAIL_SETTINGS, MEET_READ))

TOKEN_LIFE = timedelta(minutes=50)  # the plan's cap; Google's own is an hour
TOKEN_MARGIN = timedelta(minutes=5)  # never use a token within 5 minutes of its own expiry
JWT_LIFE, JWT_SKEW = 300, 60  # seconds: a short assertion, back-dated for clock drift
SNAP_LIFE = timedelta(minutes=10)  # T27: a Directory snapshot is never older than this
MAX_PAGES = 200  # a list longer than this many pages is an error, never a silent cut
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")  # a page or start token: printable ASCII, no space
USER_PAGE, GROUP_PAGE = 500, 200  # the Directory's page sizes (members and groups: 200 at most)

EMAIL_RE = re.compile(r"[a-z0-9._%+\-']{1,64}@[a-z0-9](?:[a-z0-9.\-]{0,253}[a-z0-9])?")
KEY_ID_RE = re.compile(r"[A-Za-z0-9_\-]{8,64}")
CUSTOMER_RE = re.compile(r"my_customer|C[0-9a-z]{3,20}")
RATE_REASONS = frozenset(
    {
        "rateLimitExceeded",
        "userRateLimitExceeded",
        "quotaExceeded",
        "dailyLimitExceeded",
        "RATE_LIMIT_EXCEEDED",
    }
)

# (client email, subject, scopes) -> (hash of the key, token, valid until); memory only
_TOKENS: dict[tuple, tuple[bytes, str, datetime]] = {}
# (cid, customer) -> the snapshot; memory only, never older than SNAP_LIFE
_SNAPS: dict[tuple, Directory] = {}


def page_token(value) -> str:
    """A page or start token from an answer, or `bad_answer`: it goes into the next request."""
    if not isinstance(value, str) or not TOKEN_RE.fullmatch(value):
        raise SyncError("bad_answer")
    return value


def page_all(fetch: Callable[[dict], bytes], key: str, params: dict) -> list[dict]:
    """Every row of a `nextPageToken` list, or the call raises: a part is never returned.
    `fetch(query)` makes one call with the page token added to `params` and returns the answer."""
    out: list[dict] = []
    token = None
    for _ in range(MAX_PAGES):
        d = json_object(fetch({**params, **({"pageToken": token} if token else {})}))
        rows = d.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise SyncError("bad_answer")
        out += rows
        token = d.get("nextPageToken")
        if not token:
            return out
        page_token(token)
    raise SyncError("too_many_pages")


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- config ------------------------------------------------------------------------------------

ACCOUNT_KEYS = {"client_email", "key_id", "admin", "customer"}


def check_account(rest: dict) -> dict:
    """The service-account keys every Google kind has (the kind's own `check` merges them): the
    service account's email and key id (not secret), `admin` (the delegated user for the
    Directory and, for Drive, the shared-drive manager) and the optional `customer` id."""
    out: dict = {}
    for k in ("client_email", "admin"):
        v = rest.get(k)
        if not isinstance(v, str) or not EMAIL_RE.fullmatch(v.lower()):
            raise ValueError(f"{k} must be an email address")
        out[k] = v.lower()
    if not out["client_email"].endswith(".gserviceaccount.com"):
        raise ValueError("client_email must be a service account address")
    kid = rest.get("key_id")
    if not isinstance(kid, str) or not KEY_ID_RE.fullmatch(kid):
        raise ValueError("key_id must be the service account key id")
    out["key_id"] = kid
    cust = rest.get("customer", "my_customer")
    if not isinstance(cust, str) or not CUSTOMER_RE.fullmatch(cust):
        raise ValueError("customer must be my_customer or a Google customer id")
    out["customer"] = cust
    return out


# ---- X2: tell a rate-limit 403 from a real one -------------------------------------------------


def limited(status: int, body: bytes) -> bool:
    """The kind's `limited` hook. Google signals a limit with a 403 (rarely a 400) whose JSON body
    names a rate `reason` (`error.errors[].reason`, or `error.details[].reason` in the newer
    shape), or status `RESOURCE_EXHAUSTED`. A permission 403 (`insufficientFilePermissions`,
    `forbidden`, `domainPolicy`, ...), an unreadable or cut body and any other status are not a
    limit: the framework then types them as usual. The caller passes at most 4 KB; the text is
    never kept."""
    if status not in (400, 403):
        return False
    try:
        d = json.loads(body)
    except ValueError:
        return False
    err = d.get("error") if isinstance(d, dict) else None
    if not isinstance(err, dict):
        return False
    rows = [r for k in ("errors", "details") if isinstance(err.get(k), list) for r in err[k]]
    return err.get("status") == "RESOURCE_EXHAUSTED" or any(
        isinstance(r, dict) and r.get("reason") in RATE_REASONS for r in rows
    )


# ---- the Directory snapshot --------------------------------------------------------------------


@dataclass(frozen=True)
class Directory:
    """A snapshot of the Workspace Directory: active users, groups and verified domains."""

    at: datetime  # when the fetch began: the snapshot is at least this old
    users: Mapping[str, str]  # Directory user id -> primary email (lower case); active users only
    by_email: Mapping[str, str]  # primary email -> user id
    groups: Mapping[str, str]  # Directory group id -> group email (lower case)
    by_group_email: Mapping[str, str]
    domains: frozenset[str]  # verified domains of the customer

    def user_id(self, email) -> str | None:
        """The Directory user id of an email, or None."""
        return self.by_email.get(email.lower()) if isinstance(email, str) else None

    def group_id(self, email) -> str | None:
        """The Directory group id of a group email, or None."""
        return self.by_group_email.get(email.lower()) if isinstance(email, str) else None

    def verified(self, domain) -> bool:
        """Is `domain` one of the account's verified domains?"""
        return isinstance(domain, str) and domain.lower() in self.domains


def _domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def flatten(direct: Mapping[str, Iterable[tuple]], users: Iterable[str]) -> list[tuple[str, str]]:
    """Every (group, user) pair of nested groups, flat. `direct` is group id -> its direct members
    as `(type, id)`; only a `USER` in `users` counts and only a `GROUP` in `direct` is entered
    (`CUSTOMER`, `EXTERNAL` and unknown ids are left out). A group reached twice, or itself, is
    entered once, so a cycle ends. Sorted, so equal inputs give equal answers."""
    live, out = set(users), []
    for g in sorted(direct):
        seen, todo, found = {g}, [g], set()
        while todo:
            for typ, mid in direct.get(todo.pop(), ()):
                if typ == "USER" and mid in live:
                    found.add(mid)
                elif typ == "GROUP" and mid in direct and mid not in seen:
                    seen.add(mid)
                    todo.append(mid)
        out += [(g, u) for u in sorted(found)]
    return out


# ---- the helper --------------------------------------------------------------------------------


class Google:
    """One service account with domain-wide delegation: tokens, requests and the Directory."""

    def __init__(self, cfg: dict):
        """`cfg` is the kind's checked config plus `cid` (from `make`)."""
        self.cid = cfg["cid"]
        self.client_email, self.key_id = cfg["client_email"], cfg["key_id"]
        self.admin, self.customer = cfg["admin"], cfg.get("customer", "my_customer")
        self._key: rsa.RSAPrivateKey | None = None
        self._fp = b""

    # -- tokens

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The kind's `auth` hook: loads the key for this turn (a bad one is `bad_credential` at
        once) and returns no header: a token is per (subject, scopes), see `request`."""
        self._key = load_rsa_key(secret)
        self._fp = secret_digest(secret)
        return {}

    def _ck(self, subject: str, scopes: tuple[str, ...]) -> tuple:
        return (self.client_email, subject, scopes)

    @staticmethod
    def _norm(subject, scopes) -> tuple[str, tuple[str, ...]]:
        scopes = (scopes,) if isinstance(scopes, str) else tuple(scopes)
        if not scopes or not set(scopes) <= ALLOWED_SCOPES:
            raise Denied("bad_scope")  # nothing outside the allow-list is ever asked for
        if not isinstance(subject, str) or not EMAIL_RE.fullmatch(subject.lower()):
            raise Denied("bad_subject")
        return subject.lower(), tuple(sorted(set(scopes)))

    def token(self, http, subject: str, scopes) -> str:
        """An access token for `subject` with `scopes`: from memory while valid (at most 50
        minutes), else from the token endpoint through `http` (the framework's, so it is counted
        and typed). The cache key holds a hash of the key, so a rotated key buys a new token."""
        if self._key is None:
            raise Denied("no_credential")
        subject, scopes = self._norm(subject, scopes)
        ck, now = self._ck(subject, scopes), _utcnow()
        if (cached := conn.cached_token(_TOKENS, ck, self._fp, now)) is not None:
            return cached
        iat = int(now.timestamp())
        signed = jwt.encode(
            {
                "iss": self.client_email,
                "sub": subject,
                "scope": " ".join(scopes),
                "aud": TOKEN_URL,
                "iat": iat - JWT_SKEW,
                "exp": iat + JWT_LIFE,
            },
            self._key,
            algorithm="RS256",
            headers={"kid": self.key_id},
        )
        _, _, raw = http(
            TOKEN_URL,
            method="POST",
            auth=False,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urlencode({"grant_type": GRANT, "assertion": signed}).encode(),
        )
        d = json_value(raw)
        tok, life = (
            (d.get("access_token"), d.get("expires_in")) if isinstance(d, dict) else (None, None)
        )
        if (
            not isinstance(tok, str)
            or not tok.isascii()
            or not tok.strip()
            or str(d.get("token_type", "")).lower() != "bearer"
            or not isinstance(life, int)
            or isinstance(life, bool)
            or life <= 0
        ):
            raise Denied("bad_token")  # the length of a token is never assumed
        _TOKENS[ck] = (self._fp, tok, now + min(TOKEN_LIFE, timedelta(seconds=life) - TOKEN_MARGIN))
        return tok

    def request(
        self,
        http,
        url: str,
        *,
        scopes,
        subject: str | None = None,
        method: str = "GET",
        headers: dict | None = None,
        body: bytes | None = None,
    ):
        """One upstream call as `subject` (default: the configured admin). The kind's own auth
        header is not sent (`auth=False`); a refusal drops this token, so the next call buys a
        new one."""
        subject, scopes = self._norm(subject or self.admin, scopes)
        tok = self.token(http, subject, scopes)
        try:
            return http(
                url,
                method=method,
                auth=False,
                body=body,
                headers={
                    **(headers or {}),
                    "Accept": "application/json",
                    "Authorization": f"Bearer {tok}",
                },
            )
        except Denied:
            _TOKENS.pop(self._ck(subject, scopes), None)
            raise

    # -- Directory lists

    def _pages(self, http, path: str, key: str, params: dict, scopes) -> list[dict]:
        """Every row of a paged Directory list, or the call raises: a part is never returned."""
        out: list[dict] = []
        token = None
        for _ in range(MAX_PAGES):
            q = {**params, **({"pageToken": token} if token else {})}
            _, _, raw = self.request(http, f"{DIRECTORY}/{path}?{urlencode(q)}", scopes=scopes)
            d = json_value(raw)
            rows = d.get(key) if isinstance(d, dict) else None
            rows = [] if rows is None and isinstance(d, dict) else rows
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise SyncError("bad_answer")
            out += rows
            token = d.get("nextPageToken")
            if not token:
                return out
            if not isinstance(token, str):
                raise SyncError("bad_answer")
        raise SyncError("too_many_pages")

    def snapshot(self, http) -> Directory:
        """Users, groups and verified domains, at most 10 minutes old (T27). Built whole or not
        at all: a failure leaves the older snapshot (itself under 10 minutes) or raises."""
        ck, t0 = (self.cid, self.customer), _utcnow()
        hit = _SNAPS.get(ck)
        if hit and t0 - hit.at < SNAP_LIFE:
            return hit
        _SNAPS.pop(ck, None)
        c = self.customer
        users = self._directory_users(http, c)
        groups = self._directory_groups(http, c)
        domains = self._verified_domains(http, c)
        snap = Directory(
            t0,
            users,
            {m: i for i, m in users.items()},
            groups,
            {m: i for i, m in groups.items()},
            domains,
        )
        _SNAPS[ck] = snap
        return snap

    def _directory_users(self, http, customer: str) -> dict[str, str]:
        """Active users by id to their lowercased primary email. An email two ids claim maps to
        nobody."""
        users, seen, dup = {}, set(), set()
        for u in self._pages(
            http,
            "users",
            "users",
            {
                "customer": customer,
                "maxResults": USER_PAGE,
                "showDeleted": "false",
                "fields": "nextPageToken,users(id,primaryEmail,suspended,archived)",
            },
            DIRECTORY_SCOPES,
        ):
            uid, mail = u.get("id"), u.get("primaryEmail")
            if u.get("suspended", False) is not False or u.get("archived", False) is not False:
                continue  # an odd value is as good as "suspended": it grants nothing
            if not (
                isinstance(uid, str)
                and conn.EXT_RE.fullmatch(uid)
                and isinstance(mail, str)
                and EMAIL_RE.fullmatch(mail.lower())
            ):
                continue
            mail = mail.lower()
            if mail in seen:
                dup.add(mail)  # one email, two ids: ambiguous, so it maps to nobody
            seen.add(mail)
            users[uid] = mail
        return {i: m for i, m in users.items() if m not in dup}

    def _directory_groups(self, http, customer: str) -> dict[str, str]:
        """Groups by id to their lowercased email."""
        groups = {}
        for g in self._pages(
            http,
            "groups",
            "groups",
            {
                "customer": customer,
                "maxResults": GROUP_PAGE,
                "fields": "nextPageToken,groups(id,email)",
            },
            DIRECTORY_SCOPES,
        ):
            gid, mail = g.get("id"), g.get("email")
            if (
                isinstance(gid, str)
                and conn.EXT_RE.fullmatch(gid)
                and isinstance(mail, str)
                and EMAIL_RE.fullmatch(mail.lower())
            ):
                groups[gid] = mail.lower()
        return groups

    def _verified_domains(self, http, customer: str) -> frozenset[str]:
        """The customer's verified domain names, lowercased."""
        _, _, raw = self.request(
            http,
            f"{DIRECTORY}/customer/{quote(customer, safe='')}/domains",
            scopes=DIRECTORY_SCOPES,
        )
        d = json_value(raw)
        rows = d.get("domains") if isinstance(d, dict) else None
        if not isinstance(rows, list):
            raise SyncError("bad_answer")
        return frozenset(
            r["domainName"].lower()
            for r in rows
            if isinstance(r, dict)
            and r.get("verified") is True
            and isinstance(r.get("domainName"), str)
        )

    # -- the framework hooks

    def members(self, http) -> list[tuple[str, str]]:
        """X1: every (group id, user id), flat. A group the Directory no longer knows (404 between
        the list and the call) has no members; any other failure raises, so the closure is
        replaced whole or not at all."""
        snap = self.snapshot(http)
        direct: dict[str, list[tuple]] = {}
        for gid in sorted(snap.groups):
            try:
                rows = self._pages(
                    http,
                    f"groups/{quote(gid, safe='')}/members",
                    "members",
                    {
                        "maxResults": GROUP_PAGE,
                        "includeDerivedMembership": "false",
                        "fields": "nextPageToken,members(id,type)",
                    },
                    DIRECTORY_SCOPES,
                )
            except NotFound:
                rows = []
            direct[gid] = [(r.get("type"), r.get("id")) for r in rows]
        return flatten(direct, snap.users)

    def identities(self, http) -> list[tuple[str, str, str]]:
        """`(Directory user id, "email", primaryEmail)` for an active user whose primary email
        is in a verified domain. Only the Directory says which domains are verified."""
        snap = self.snapshot(http)
        return [
            (uid, "email", mail)
            for uid, mail in sorted(snap.users.items())
            if _domain(mail) in snap.domains
        ]


class GoogleHooks:
    """The framework hooks every Google kind passes through to its `Google` helper (`self.g`). A
    kind adds `members` only when its ACLs have group grants (see `GoogleGroupHooks`): the
    framework runs a members pass for any kind that has the method."""

    g: Google

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """The `auth` hook: load the service-account key for this turn."""
        return self.g.auth(secret, http)

    def limited(self, status: int, body: bytes) -> bool:
        """The `limited` hook: is this answer a Google rate limit?"""
        return limited(status, body)

    def identities(self, http) -> list[tuple[str, str, str]]:
        """Active Directory users whose primary email is in a verified domain."""
        return self.g.identities(http)


class GoogleGroupHooks(GoogleHooks):
    """`GoogleHooks` and the group closure, for a kind whose ACLs name Google groups."""

    def members(self, http) -> list[tuple[str, str]]:
        """The flat group closure: every (group id, user id) pair."""
        return self.g.members(http)
