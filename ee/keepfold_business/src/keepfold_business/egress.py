"""Every way the business package reaches out, in one place. The team server makes
outbound calls listed in REGISTRY below: the firm's OIDC provider, an AI app's client metadata
document (zero egress off), SIEM and webhook endpoints, connector upstreams, a backup key service
(keys only, never page text) and a memory tool's API. Every such
request goes through `fetch` here; `tests/test_egress_kb.py` fails when another module of this
package reaches the network.

`fetch` sends https only, never through a proxy, never follows a redirect, caps the answer at
1 MB and, under zero egress (the default), refuses a host that does not resolve to private
addresses only, before any connection (`serve`'s socket guard would refuse it again). Errors
name the type only: a URL or an answer can carry a code or a token.

`fetch_raw` is the same for a connector (conn.py): only the hosts the call names, the status and
a fixed list of answer headers come back, and every status is an answer, not an error."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

from keepfold import egress as core


class Egress(NamedTuple):
    """One entry of the egress registry: what the package sends, where, and when."""

    module: str  # path under kb/
    dest: str
    what: str
    when: str


REGISTRY: tuple[Egress, ...] = (
    Egress(
        "egress.py",
        "the firm's OIDC provider (an `oidc:` issuer in team.yaml)",
        "a request for its discovery document and signing keys (JWKS), and the one-time "
        "sign-in code with its PKCE verifier and the client id (and secret, when set)",
        "only when someone signs in to the team web through that provider",
    ),
    Egress(
        "egress.py",
        "an AI app's client metadata document (its https client id, oauth.py)",
        "a GET of that one document; nothing about the person or the team",
        "only when an AI app signs in by browser, and never while zero_egress is on",
    ),
    Egress(
        "egress.py",
        "the firm's own SIEM or webhook endpoints (`webhooks:` in team.yaml)",
        "a signed POST of one audit record (page ids hashed, no page text) or the daily "
        "chain head (seq and hash)",
        "only to endpoints an admin listed; under zero_egress only a private-network host",
    ),
    Egress(
        "egress.py",
        "the upstream system of a connector an admin added (its API host)",
        "read-only API requests with the connector's credential (never a member's name, "
        "query or token): lists of repositories, items and who may read them",
        "only while a connector is enabled and has a credential; under zero_egress only for a "
        "connector named in team.yaml, or a private-network host",
    ),
    Egress(
        "egress.py",
        "a memory tool's API host an admin fetches from (api.supermemory.ai)",
        "read-only list requests (POST, no page text sent) with the admin's key, typed at a "
        "prompt and never kept",
        "only when an admin runs `keepfold business import fetch`, on the admin's PC or the "
        "server machine; with zero_egress on only with --allow-host naming that host",
    ),
    Egress(
        "egress.py",
        "GitHub (api.github.com, or the GitHub Enterprise Server host an admin "
        "named) for a `github` connector",
        "read-only GET requests (and POST for the installation token and GraphQL) with a "
        "short-lived GitHub App token: lists of repositories, issues, comments, Markdown "
        "files, collaborators and members; never a member's name, query or token",
        "only while a github connector is enabled and has its App key; under zero_egress only "
        "when team.yaml names the connector, or for a private-network GHES host",
    ),
    Egress(
        "egress.py",
        "a HashiCorp Vault Transit endpoint (`backup_kms` in team.yaml)",
        "POST encrypt and decrypt requests with the Vault token: a 32-byte backup file key "
        "and its context, never page text",
        "only when a sealed backup or restore needs its key; under zero_egress only a "
        "private-network Vault",
    ),
    Egress(
        "egress.py",
        "AWS KMS (kms.<region>.amazonaws.com, or the VPC endpoint in `backup_kms`)",
        "SigV4-signed POST Encrypt and Decrypt requests: a 32-byte backup file key and its "
        "context, never page text",
        "only when a sealed backup or restore needs its key; under zero_egress only through a "
        "private endpoint",
    ),
    Egress(
        "egress.py",
        "Azure Key Vault (the vault host in `backup_kms`) and its Microsoft Entra "
        "ID sign-in host (login.microsoftonline.com, or the `authority` named there)",
        "a client-credentials token request (tenant, client id and secret), then POST wrapkey "
        "and unwrapkey with a 32-byte backup file key and a hash of its context, never page "
        "text",
        "only when a sealed backup or restore needs its key; under zero_egress only through a "
        "private endpoint",
    ),
    Egress(
        "egress.py",
        "Google Cloud KMS (cloudkms.googleapis.com, or the `endpoint` in "
        "`backup_kms`) and Google's token host (oauth2.googleapis.com)",
        "a service-account JWT sent for an access token, then POST encrypt and decrypt with a "
        "32-byte backup file key and its context, never page text",
        "only when a sealed backup or restore needs its key; under zero_egress only through "
        "private endpoints",
    ),
    Egress(
        "egress.py",
        "Slack (slack.com) for a `slack` connector",
        "read-only GET requests with the workspace's bot token: lists of channels, their "
        "members and threads, and of users with their confirmed email addresses; never a "
        "direct message, and never a member's name, query or token",
        "only while a slack connector is enabled and has its bot token, and at most "
        "`history_per_minute` history and replies calls a minute; under zero_egress only when "
        "team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Linear (api.linear.app) for a `linear` connector",
        "one POST for an app token (the OAuth app's client id and secret), then read-only "
        "GraphQL POST queries with that token: teams, their members, users with their emails, "
        "and issues with their comments; never a member's name, query or token",
        "only while a linear connector is enabled and has its OAuth app credential; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Notion (api.notion.com) for a `notion` connector",
        "read-only requests with the workspace's integration token (GET, and POST only to read "
        "the rows of a database): the pages under the roots an admin declared, their blocks as "
        "text, and the workspace's users with their email addresses; never a member's name, "
        "query or token",
        "only while a notion connector is enabled and has its token; under zero_egress only "
        "when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Microsoft Entra ID (login.microsoftonline.com, or the `authority` an "
        "admin named), Microsoft Graph (graph.microsoft.com, or the `graph_host` named) and the "
        "tenant's SharePoint host for a `sharepoint` connector",
        "token requests signed with the app certificate's key (tenant and client id), then "
        "read-only GET requests with the short-lived tokens: sites, drives, files and who may "
        "read them, group members, users with their verified-domain emails, SharePoint "
        "site-group users, and the files' bytes from their download links; never a member's "
        "name, query or token",
        "only while a sharepoint connector is enabled and has its certificate key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Google (www.googleapis.com, admin.googleapis.com and the token host "
        "oauth2.googleapis.com) for a `gdrive` connector",
        "read-only GET requests, and a POST of a signed service-account JWT for a short-lived "
        "read-only access token: lists of the listed shared drives' files and their "
        "permissions, exported file text, and the Directory's users, groups, group members and "
        "verified domains; never a member's name, query or token",
        "only while a gdrive connector is enabled and has its service-account key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Atlassian Cloud (api.atlassian.com and auth.atlassian.com) for a `confluence` connector",
        "a client-credentials token request (client id and secret), then read-only GET "
        "requests with the service account's token: pages, their restrictions and space "
        "permissions, groups and their members, and the organization's managed accounts with "
        "their emails (with an org API key, when set); never a member's name, query or token",
        "only while a confluence connector is enabled and has its credential; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Atlassian Cloud (api.atlassian.com and auth.atlassian.com) for a `jira` connector",
        "a client-credentials token request (client id and secret), then read-only requests "
        "with the service account's token (GET, and POST for the JQL issue search): projects, "
        "issues with their comments, permission schemes, project roles, groups and their "
        "members, and the organization's managed accounts with their emails (with an org API "
        "key, when set); never a member's name, query or token",
        "only while a jira connector is enabled and has its credential; under zero_egress only "
        "when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Microsoft Entra ID (login.microsoftonline.com, or the `authority` an "
        "admin named) and Microsoft Graph (graph.microsoft.com, or the `graph_host` named) for "
        "a `teams` connector",
        "token requests signed with the app certificate's key (tenant and client id), then "
        "read-only GET requests with the short-lived token: teams, channels, who is in them, "
        "channel messages and replies (never a chat), and users with their verified-domain "
        "emails; never a member's name, query or token",
        "only while a teams connector is enabled and has its certificate key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Microsoft Entra ID (login.microsoftonline.com, or the `authority` an "
        "admin named) and Microsoft Graph (graph.microsoft.com, or the `graph_host` named) for "
        "an `outlook` connector",
        "token requests signed with the app certificate's key (tenant and client id), then "
        "read-only GET requests with the short-lived token: the Inbox and Sent Items messages "
        "(subject, text, sender name, time and link) of only the mailboxes an admin listed, "
        "those mailboxes' own user records, group members, and users with their "
        "verified-domain emails; never a member's name, query or token",
        "only while an outlook connector is enabled and has its certificate key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Google (gmail.googleapis.com, admin.googleapis.com and the token host "
        "oauth2.googleapis.com) for a `gmail` connector",
        "read-only GET requests, and a POST of a signed service-account JWT for a short-lived "
        "access token per listed mailbox: the mailbox's threads and their text, who it has "
        "accepted as delegates (a gmail.settings.basic token, only if Gmail refuses "
        "gmail.readonly for that list), and the Directory's users and verified domains; never "
        "a member's name, query or token",
        "only while a gmail connector is enabled and has its service-account key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "HubSpot (api.hubapi.com) for a `hubspot` connector",
        "read-only requests with the private app token (searches are POSTs): the deals and "
        "tickets in the pipelines an admin listed (a fixed set of fields), their notes, and the "
        "portal's owners, users and teams; never a member's name, query or token",
        "only while a hubspot connector is enabled and has its token; under zero_egress only "
        "when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Zoom (api.zoom.us and the token host zoom.us) for a `zoom` connector",
        "read-only GET requests, and a POST of the app's client id and secret for a short-lived "
        "account token: the account's active users and its AI Companion meeting summaries "
        "(topic, time, host and summary text); never a member's name, query or token",
        "only while a zoom connector is enabled and has its client secret; under zero_egress "
        "only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Google (meet.googleapis.com, www.googleapis.com, admin.googleapis.com and "
        "the token host oauth2.googleapis.com) for a `gmeet` connector",
        "read-only GET requests, and a POST of a signed service-account JWT for a short-lived "
        "access token per listed organizer: that organizer's conference records, the transcript "
        "and Gemini notes Docs they own (their text and sharing), and the Directory's users, "
        "groups and verified domains; never a member's name, query or token",
        "only while a gmeet connector is enabled and has its service-account key; under "
        "zero_egress only when team.yaml names the connector",
    ),
    Egress(
        "egress.py",
        "Salesforce (the org's My Domain host and login.salesforce.com or "
        "test.salesforce.com) for a `salesforce` connector",
        "read-only queries (Composite batches are POSTs), and a POST of a signed JWT for a "
        "short-lived token: the Opportunities and Cases of the objects an admin listed (a fixed "
        "set of fields), their notes, comments and case emails, which mapped users may read "
        "each record, field permissions, active users, restriction rules and API limits; "
        "never a member's name, query or token",
        "only while a salesforce connector is enabled and has its private key; under "
        "zero_egress only when team.yaml names the connector",
    ),
)

MAX_BYTES = 1_000_000
TIMEOUT = 10.0
_OPENER = core.opener()


class EgressError(Exception):
    """A refused or failed outbound call; the text is a reason word, never the URL or answer."""


def _private(url: str) -> bool:
    from keepfold_business.server import issuer_is_private

    return issuer_is_private(url)


def _drain(r, max_bytes: int, deadline: float) -> bytes:
    """Read an answer through TIMEOUT-bounded socket reads and one total deadline (read1: one
    socket read at most, so a server that trickles a byte cannot hold the thread). More than
    `max_bytes` is an error."""
    raw = b""
    while len(raw) <= max_bytes:
        if time.monotonic() > deadline:
            raise EgressError("timeout")
        if not (chunk := r.read1(max_bytes + 1 - len(raw))):
            break
        raw += chunk
    if len(raw) > max_bytes:
        raise EgressError("too_large")
    return raw


def fetch(
    url: str,
    *,
    data: dict | None = None,
    headers: dict | None = None,
    zero_egress: bool = True,
    private: Callable[[str], bool] | None = None,
    public_only: bool = False,
    max_bytes: int = MAX_BYTES,
    body: bytes | None = None,
    expect_json: bool = True,
) -> dict:
    """GET `url` (or POST `data` form-encoded) and return its JSON object. `public_only` (a URL an
    outsider chose: SSRF) refuses a host with any loopback, private or reserved address. The
    opener pins each connection to an address that passed `core.denied` (a NAT64 or IPv4-mapped
    address counts as the IPv4 inside), so a DNS rebind cannot slip between check and connect;
    link-local (cloud metadata) is refused for every fetch, public_only or not. `body` (bytes) is
    POSTed as is instead of `data`; `expect_json=False` (webhooks) takes any 2xx answer and
    returns {} (a non-2xx answer raises)."""
    _require_https(url)
    _require_private(url, zero_egress, private)
    if body is None and data is not None:
        body = urlencode(data).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Accept": "application/json", **(headers or {})}
    )
    req.policy = core.Policy(public_only=public_only)
    # TIMEOUT bounds each socket wait; the deadline bounds the whole answer, so a server that
    # trickles a byte every few seconds cannot hold the thread (read1: one socket read at most)
    deadline = time.monotonic() + TIMEOUT
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            raw = _drain(r, max_bytes, deadline)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise _denial(e) from None
    return {} if not expect_json else _json_object(raw)


def _require_https(url: str):
    """The split `url`, or EgressError("https_only") unless it is https with a host and no
    credentials."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise EgressError("https_only")
    return parts


def _require_private(url: str, zero_egress: bool, private: Callable[[str], bool] | None) -> None:
    """Under zero egress the host must be on the private network (`private`, else the OS-resolver
    check); EgressError("zero_egress") when it is not."""
    if zero_egress and not (private or _private)(url):
        raise EgressError("zero_egress")


def _denial(e: Exception) -> EgressError:
    """The EgressError for a failed request: a refused address names its reason word (not_public,
    link_local ...), anything else the exception's type."""
    why = e if isinstance(e, core.EgressDenied) else getattr(e, "reason", None)
    return EgressError(why.reason if isinstance(why, core.EgressDenied) else type(e).__name__)


def _json_object(raw: bytes) -> dict:
    """`raw` as a JSON object; EgressError("not_json") for anything else."""
    try:
        out = json.loads(raw)
    except ValueError:
        raise EgressError("not_json") from None
    if not isinstance(out, dict):
        raise EgressError("not_json")
    return out


# ---- connectors (conn.py) -------------------------------------------------------------------

KEEP_HEADERS = (
    "etag",
    "link",
    "retry-after",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "content-type",
)  # the only answer headers a connector sees


def fetch_raw(
    url: str,
    *,
    hosts: tuple[str, ...],
    method: str = "GET",
    headers: dict | None = None,
    body: bytes | None = None,
    max_bytes: int = MAX_BYTES,
    zero_egress: bool = True,
    private: Callable[[str], bool] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """One request for a connector: `(status, headers, body)`. https only, no redirect (a 3xx other
    than 304 is an error), and only a host in `hosts` (checked here and again at each connect).
    Any other status comes back as a status, 304 and the 4xx and 5xx answers a rate limiter must
    read included; `headers` holds only KEEP_HEADERS (lower-case names). Under zero egress (the
    default) the host must be private (`private`, else the OS-resolver check `fetch` uses) and its
    addresses may then be private; otherwise every address must be public. Link-local is refused
    always. Errors name a reason word, never the URL, a header or the answer."""
    parts = _require_https(url)
    if method not in ("GET", "POST") or (body is not None and method != "POST"):
        raise EgressError("method")
    if not core.host_allowed(parts.hostname, tuple(hosts)):
        raise EgressError("host_not_allowed")
    _require_private(url, zero_egress, private)
    req = urllib.request.Request(
        url, data=body, method=method, headers={"Accept": "application/json", **(headers or {})}
    )
    req.policy = core.Policy(public_only=not zero_egress, hosts=tuple(hosts))
    deadline = time.monotonic() + TIMEOUT
    try:
        status, got, raw = _open_raw(req, max_bytes, deadline)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise _denial(e) from None
    return status, {k: v for k in KEEP_HEADERS if (v := got.get(k)) is not None}, raw


def _open_raw(req, max_bytes: int, deadline: float):
    """Send `req`: (status, all headers, body). A 4xx or 5xx is an answer, not an error; a
    redirect (3xx other than 304) is EgressError("redirect")."""
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            return r.status, r.headers, _drain(r, max_bytes, deadline)
    except urllib.error.HTTPError as e:  # an answer with a status: 304, 403, 429, 502 ...
        if 300 <= e.code < 400 and e.code != 304:
            raise EgressError("redirect") from None
        with e:
            return e.code, e.headers, _drain(e, max_bytes, deadline)
