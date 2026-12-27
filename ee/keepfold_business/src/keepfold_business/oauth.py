"""OAuth 2.1 sign-in for AI apps (MCP authorization, spec 2026-07-28): an app that supports
it signs in through the browser instead of a pasted `kft_` token.

This is the team server's own small authorization server, on its existing web sign-in (not the
SDK's legacy embedded one). The MCP mount stays the resource server: it checks the token's hash
with `tokens.Verifier`, the SDK `TokenVerifier`, as for every token.

Discovery: a 401 from `/mcp` names `/.well-known/oauth-protected-resource/mcp` (RFC 9728), which
names this server as the issuer; `/.well-known/oauth-authorization-server` (RFC 8414). Both are
built per request from the Host header (the server answers to every name in team.yaml `hosts`).

Clients:
- **Client ID Metadata Documents** (the main way): the client_id is an https URL of a JSON
  document, fetched at `/authorize` through `egress.fetch` (https only, public addresses only,
  DOC_MAX bytes, a total deadline, no redirects) in at most FETCH_SLOTS threads of its own. Its
  `client_id` must be that URL. Under zero egress (the default) nothing is fetched, so these
  clients are refused: turn on `oauth_dcr`, or turn zero egress off.
- **Dynamic registration** (RFC 7591, deprecated): `/register`, only with team.yaml
  `oauth_dcr: true`; `application_type` (web or native) is required; limited per address.
Every client is public: PKCE is the proof, and there is no client secret to keep. Redirect URIs
are https, or http on localhost (the spec allows nothing else; an app with only its own scheme
uses a team token), at most MAX_URIS of MAX_URI characters. They match exactly, except that a
loopback http URI matches on any port (OAuth 2.1 section 8.4.2).

The flow:
1. `/authorize` checks the client, the redirect URI, PKCE (S256 only) and `resource` (RFC 8707:
   this server's `/mcp`; missing, the `/mcp` of the Host asked), keeps the request (its hash,
   REQUEST_S) and sends the browser to `/oauth/consent?id=…`, the sign-in page's consent view.
   Any refusal before that is a 400 page, never a redirect: nobody is signed in yet (OAuth 2.1
   section 7.12.2). Not signed in, the view goes to the usual `/login` (local + TOTP, or OIDC),
   which comes back to it. The view shows the app's name (control and format characters stripped),
   the site of its document, the redirect host in punycode, and a warning for a localhost one.
2. Allow (`/oauth/approve`, a signed-in JSON post with the CSRF token) spends the request and
   sends the browser to the redirect URI with a single-use code (CODE_S), `state` and `iss` (RFC
   9207); Deny sends `error=access_denied`.
3. `/token` swaps code + PKCE verifier for an access token and a refresh token. The access token
   is an ordinary `kft_` row in `tokens` (label `oauth-<app>`, ACCESS_S) whose `resource` is the
   bound `/mcp` URL: `/mcp` checks it exactly as a CLI token (same user, no scopes of its own,
   `policy.view_for` and the access filter on every call; revoke, a disabled user and the kill
   switch refuse it), and refuses it at the server's other endpoints (the hook relay).
4. A refresh rotates both: the same `tokens` row gets a new hash (one row per app sign-in, so
   the Apps and tokens page and `token revoke` see one entry), and the old refresh token is spent.
   A sign-in lasts at most team.yaml `token_ttl_days` from its first code, refreshes or not.

Only SHA-256 hashes of requests, codes and tokens are stored (`oauth_codes`). A spent code or
refresh token presented again revokes the sign-in made from it (`oauth.reuse`). Revoking the
`tokens` row (web page, CLI, `/revoke`) ends its refresh token too; the kill switch refuses both
while it is on. Audited, with the caller's address: oauth.register, oauth.approve, oauth.deny,
oauth.grant, oauth.refresh, oauth.reuse, oauth.fail (a refused client, redirect URI or PKCE
verifier; one per FAIL_EVERY s), and token.revoke (via `oauth`) for `/revoke`."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import anyio
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route, request_response
from ulid import ULID

from keepfold_business import egress, local_auth, tokens, web_auth
from keepfold_business.mcp_mount import HOST_RE, MCP_PATH, PRM_PATH
from keepfold_business.store import Store, now

ACCESS_S = 3600
REFRESH_DAYS = 30
CODE_S = 120
REQUEST_S = 600
DOC_MAX = 10_000  # bytes of a client metadata document
FETCH_SLOTS = 4  # client document fetches at once: their own threads, not the shared pool
MAX_URIS, MAX_URI = 10, 512  # redirect URIs a client may name, and the length of each
FAIL_EVERY = 10.0  # seconds between two oauth.fail records (one per burst, as auth.fail)
AS_PATH = "/.well-known/oauth-authorization-server"
PKCE_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")  # a verifier, and an S256 challenge
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
LOCAL_WARNING = "This app runs on this computer. Allow only if you started it here."
fetches = local_auth.Limiter(limit=30, window=300.0)  # /authorize calls per address
registers = local_auth.Limiter(limit=20, window=3600.0)  # /register calls per address
_fails: dict[Path, float] = {}


def _later(seconds: float) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def redirect_ok(uri: str) -> bool:
    """https anywhere or http on loopback (the spec allows nothing else); never a fragment, and
    a host that has an IDNA form (shown that way on the consent view)."""
    if not isinstance(uri, str) or len(uri) > MAX_URI:
        return False
    p = urlsplit(uri)
    try:
        p.port  # noqa: B018  (raises on a bad port)
        (p.hostname or "").encode("idna")
    except ValueError, UnicodeError:
        return False
    if p.fragment or p.username or p.password or not p.hostname:
        return False
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in LOOPBACK)


def uris_ok(uris) -> bool:
    """Is `uris` a non-empty list of at most MAX_URIS acceptable redirect URIs?"""
    return (
        isinstance(uris, list) and 0 < len(uris) <= MAX_URIS and all(redirect_ok(u) for u in uris)
    )


def redirect_matches(given: str, registered: list[str]) -> bool:
    """Exact, except that a loopback http URI matches on any port (OAuth 2.1 section 8.4.2: a native
    app gets a free port when it starts)."""
    if given in registered:
        return True
    g = urlsplit(given)
    if g.scheme != "http" or g.hostname not in LOOPBACK or not redirect_ok(given):
        return False
    return any(
        (r.scheme, r.hostname, r.path, r.query) == (g.scheme, g.hostname, g.path, g.query)
        for r in map(urlsplit, registered)
    )


def clean_name(raw) -> str:
    """An app's self-chosen name, without control or format characters (no right-to-left
    override or zero-width tricks on the consent view)."""
    return "".join(ch for ch in str(raw or "") if not unicodedata.category(ch).startswith("C"))[
        :80
    ].strip()


def shown(uri: str) -> str:
    """scheme://host[:port] of a redirect URI, the host in its IDNA (punycode) form."""
    p = urlsplit(uri)
    host = p.hostname.encode("idna").decode()
    host = f"[{host}]" if ":" in host else host
    return f"{p.scheme}://{host}" + (f":{p.port}" if p.port else "")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "-"


def fail(root: Path, why: str, ip: str, client: str | None = None) -> None:
    """One oauth.fail record per FAIL_EVERY s and team root (a burst writes one line)."""
    t = time.monotonic()
    if t - _fails.get(root, -FAIL_EVERY) >= FAIL_EVERY:
        _fails[root] = t
        tokens.audit(root, "oauth.fail", "-", "oauth", why=why, ip=ip, client=client)


def with_query(uri: str, **params: str | None) -> str:
    """`uri` with `params` added to its query string; a parameter that is None is left out."""
    p = urlsplit(uri)
    q = parse_qsl(p.query) + [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit(p._replace(query=urlencode(q)))


def s256(verifier: str) -> str:
    """The PKCE S256 challenge of a code verifier."""
    return local_auth.b64url(hashlib.sha256(verifier.encode()).digest())


def _err(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status)


class _Refused(Exception):
    """A token request refused inside a transaction (rolled back); an `invalid_grant` outside."""


class Server:
    """The authorization server's state on team.db."""

    def __init__(self, root: Path, cfg):
        self.st, self.cfg = Store(root), cfg
        self.hosts = {h.lower() for h in cfg.hosts}

    # ---- clients -------------------------------------------------------------------------------

    def client(self, client_id: str) -> dict | None:
        """{client_id, client_name, redirect_uris} of a client metadata document or a registered
        client; None when unknown, unreachable or refused."""
        if client_id.startswith("https://"):
            p = urlsplit(client_id)
            if self.cfg.zero_egress or p.path in ("", "/") or p.fragment or len(client_id) > 512:
                return None
            try:
                doc = egress.fetch(
                    client_id, zero_egress=False, public_only=True, max_bytes=DOC_MAX
                )
            except egress.EgressError:
                return None
            uris = doc.get("redirect_uris")
            if (
                doc.get("client_id") != client_id
                or not uris_ok(uris)
                or doc.get("token_endpoint_auth_method", "none") != "none"
            ):
                return None
            return {
                "client_id": client_id,
                "redirect_uris": uris,
                "site": p.hostname,
                "client_name": clean_name(doc.get("client_name")) or p.hostname,
            }
        if not self.cfg.oauth_dcr:
            return None
        row = self.st._one("SELECT info FROM oauth_clients WHERE id=?", client_id)
        return json.loads(row["info"]) if row else None

    def register(self, body, ip: str = "-") -> tuple[int, dict]:
        """RFC 7591 for a public client; (status, answer). The caller limits calls per address."""
        bad = (400, {"error": "invalid_client_metadata"})
        if not isinstance(body, dict):
            return bad
        uris, app = body.get("redirect_uris"), body.get("application_type")
        grants = body.get("grant_types", ["authorization_code"])
        if app not in ("web", "native"):
            return 400, {
                **bad[1],
                "error_description": "application_type (web or native) is required.",
            }
        if (
            not isinstance(grants, list)
            or "authorization_code" not in grants
            or set(grants) - {"authorization_code", "refresh_token"}
            or body.get("response_types", ["code"]) != ["code"]
        ):
            return bad
        if not uris_ok(uris) or (
            app == "web"
            and any(urlsplit(u).scheme != "https" or urlsplit(u).hostname in LOOPBACK for u in uris)
        ):
            return 400, {
                "error": "invalid_redirect_uri",
                "error_description": f"At most {MAX_URIS} URIs of at most {MAX_URI} characters: "
                f"https, or "
                "http on localhost for a native app.",
            }
        info = {
            "client_id": f"kfc-{secrets.token_urlsafe(16)}",
            "client_id_issued_at": int(time.time()),
            "client_name": clean_name(body.get("client_name")),
            "redirect_uris": uris,
            "application_type": app,
            "grant_types": grants,
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }  # public, whatever was asked
        with self.st.tx() as con:
            con.execute(
                "INSERT INTO oauth_clients VALUES (?, ?, ?)",
                (info["client_id"], json.dumps(info), now()),
            )
        tokens.audit(self.st.root, "oauth.register", "-", "oauth", client=info["client_id"], ip=ip)
        return 201, info

    def resource(self, raw: str) -> str | None:
        """The canonical form of a `resource` naming this server's /mcp; None for anything else."""
        p = urlsplit(raw)
        if (
            p.scheme != "https"
            or (p.hostname or "") not in self.hosts
            or p.username
            or p.password
            or p.query
            or p.fragment
            or p.path.rstrip("/") != MCP_PATH
        ):
            return None
        return f"https://{p.netloc.lower()}{MCP_PATH}"

    # ---- requests, codes, refresh tokens (hashes only) ----------------------------------------

    def put(
        self,
        kind: str,
        raw: str,
        client_id: str,
        data: dict,
        seconds: float,
        *,
        user_id: str | None = None,
        token_id: str | None = None,
        con=None,
    ) -> None:
        """Store the hash of a request, code or refresh token (`raw`) with its data and
        lifetime; inside the transaction `con` when one is given."""
        sql = (
            "INSERT INTO oauth_codes (hash, kind, client_id, user_id, token_id, data, "
            "expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
        )
        args = (
            tokens._hash(raw),
            kind,
            client_id,
            user_id,
            token_id,
            json.dumps(data),
            _later(seconds),
        )
        if con is not None:
            con.execute(sql, args)
            return
        with self.st.tx() as c:
            c.execute(sql, args)

    def row(self, kind: str, raw) -> dict | None:
        """The oauth_codes row of a raw request id, code or refresh token of this `kind`; None
        when the value is malformed or unknown."""
        if not isinstance(raw, str) or not 16 <= len(raw) <= 128:
            return None
        return self.st._one(
            "SELECT * FROM oauth_codes WHERE hash=? AND kind=?", tokens._hash(raw), kind
        )

    def take_request(self, rid) -> dict | None:
        """Spend a live consent request (once); its row, or None."""
        if self.row("request", rid) is None:
            return None
        with self.st.tx() as con:
            t = now()
            if (
                con.execute(
                    "UPDATE oauth_codes SET used_at=? WHERE hash=? AND kind='request' AND "
                    "used_at IS NULL AND expires_at > ?",
                    (t, tokens._hash(rid), t),
                ).rowcount
                != 1
            ):
                return None
            return dict(
                con.execute(
                    "SELECT * FROM oauth_codes WHERE hash=?", (tokens._hash(rid),)
                ).fetchone()
            )

    def reused(self, row: dict, ip: str = "-") -> None:
        """A spent code or refresh token came back: someone else may hold it. End that sign-in."""
        if row["token_id"]:
            tokens.revoke(self.st, token_id=row["token_id"], by="oauth", via="oauth")
        tokens.audit(
            self.st.root,
            "oauth.reuse",
            row["user_id"] or "-",
            "oauth",
            client=row["client_id"],
            token=row["token_id"],
            kind=row["kind"],
            ip=ip,
        )

    def spend(
        self, kind: str, raw: str, client_id: str, name: str = "", ip: str = "-"
    ) -> tuple[dict, dict]:
        """Spend a code or refresh token (checked by the caller) once, atomically, for new
        tokens: (its row, the token answer). A sign-in lasts at most token_ttl_days from its
        first code, however often it refreshes. Raises _Refused."""
        h, again = tokens._hash(raw), None
        with self.st.tx() as con:
            row = con.execute(
                "SELECT * FROM oauth_codes WHERE hash=? AND kind=?", (h, kind)
            ).fetchone()
            if row is None or row["client_id"] != client_id or row["expires_at"] <= now():
                raise _Refused(f"The {kind} is unknown or expired.")
            row = dict(row)
            if row["used_at"]:
                again = row
            else:
                out = self._mint(con, kind, row, h, client_id=client_id, name=name)
        if again is not None:
            self.reused(again, ip)
            raise _Refused(f"The {kind} was used already.")
        return row, out

    def _mint(self, con, kind: str, row: dict, h: str, *, client_id: str, name: str) -> dict:
        """Inside `spend`'s transaction: issue the access and refresh tokens for an unspent code
        or refresh token and mark it spent (its `row` gets the token id). Raises _Refused."""
        _require_active(con, row["user_id"])
        d = json.loads(row["data"])
        resource, since = d["resource"], d.get("since") or now()
        _require_young(since, self.cfg.token_ttl_days)
        access, refresh = (tokens.PREFIX + secrets.token_urlsafe(32) for _ in range(2))
        tid = row["token_id"] if kind == "refresh" else f"t-{str(ULID()).lower()}"
        if kind == "code":
            _insert_access(con, tid, access, row["user_id"], name=name, resource=resource)
        else:
            _rotate_access(con, tid, access)
        self.put(
            "refresh",
            refresh,
            client_id,
            {"resource": resource, "since": since},
            REFRESH_DAYS * 86400,
            user_id=row["user_id"],
            token_id=tid,
            con=con,
        )
        con.execute("UPDATE oauth_codes SET used_at=?, token_id=? WHERE hash=?", (now(), tid, h))
        row["token_id"] = tid
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": ACCESS_S,
            "refresh_token": refresh,
        }


def _require_active(con, user_id: str) -> None:
    """Refuse (_Refused) unless the user is active and the kill switch is off."""
    u = con.execute("SELECT status FROM users WHERE id=?", (user_id,)).fetchone()
    k = con.execute("SELECT value FROM settings WHERE key='kill'").fetchone()
    if u is None or u["status"] != "active" or (k is not None and k[0] == "1"):
        raise _Refused("Access is off for this account.")


def _require_young(since: str, ttl_days: int) -> None:
    """Refuse (_Refused) a sign-in whose first code is older than `ttl_days`."""
    if datetime.fromisoformat(since) + timedelta(days=ttl_days) <= datetime.now(UTC):
        raise _Refused("This sign-in is too old. Sign in again.")


def _insert_access(con, tid: str, access: str, user_id: str, *, name: str, resource: str) -> None:
    """The `tokens` row of a new app sign-in (one per sign-in, labelled `oauth-<app>`)."""
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-.")[:30] or "app"
    con.execute(
        "INSERT INTO tokens (id, hash, user_id, label, created_at, "
        "created_by, expires_at, resource) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tid,
            tokens._hash(access),
            user_id,
            f"oauth-{label}",
            now(),
            user_id,
            _later(ACCESS_S),
            resource,
        ),
    )


def _rotate_access(con, tid: str, access: str) -> None:
    """Give the sign-in's `tokens` row its new hash; _Refused when it was revoked."""
    rotated = con.execute(
        "UPDATE tokens SET hash=?, expires_at=? WHERE id=? AND revoked_at IS NULL",
        (tokens._hash(access), _later(ACCESS_S), tid),
    ).rowcount
    if rotated != 1:
        raise _Refused("This sign-in was revoked.")


# ---- the endpoints -------------------------------------------------------------------------------


def _cors(endpoint) -> CORSMiddleware:
    """For browser-based apps (MCP Inspector): any origin, never cookies. Only the metadata,
    /token, /revoke and /register: they act on what the app sends, not on a session."""
    return CORSMiddleware(
        request_response(endpoint),
        allow_origins=["*"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
        allow_credentials=False,
    )


def _issuer(request: Request) -> str:
    host = request.headers.get("host", "")
    if not HOST_RE.fullmatch(host):
        raise HTTPException(400, "Bad Host.")
    return f"https://{host.lower()}"


async def _form(request: Request) -> dict:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


_GRANT_KINDS = {"authorization_code": "code", "refresh_token": "refresh"}


class _Endpoints:
    """The HTTP handlers of one team root, bound to its `Server`."""

    def __init__(self, root: Path, cfg):
        self.srv = Server(root, cfg)
        self.cfg = cfg
        self.slots: list = []  # the fetch limiter, made in the app's own event loop on first use

    def as_metadata(self, request: Request) -> Response:
        """RFC 8414 authorization server metadata, built from the Host header."""
        iss = _issuer(request)
        m = OAuthMetadata(
            issuer=iss,
            authorization_endpoint=iss + "/authorize",
            token_endpoint=iss + "/token",
            revocation_endpoint=iss + "/revoke",
            registration_endpoint=iss + "/register" if self.cfg.oauth_dcr else None,
            response_types_supported=["code"],
            grant_types_supported=["authorization_code", "refresh_token"],
            code_challenge_methods_supported=["S256"],
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
            client_id_metadata_document_supported=True,
            authorization_response_iss_parameter_supported=True,
        )
        return JSONResponse(m.model_dump(mode="json", exclude_none=True))

    def resource_metadata(self, request: Request) -> Response:
        """RFC 9728 protected resource metadata for this server's /mcp."""
        iss = _issuer(request)
        m = ProtectedResourceMetadata(
            resource=iss + MCP_PATH,
            authorization_servers=[iss],
            resource_name="Keepfold team server",
        )
        return JSONResponse(m.model_dump(mode="json", exclude_none=True))

    async def authorize(self, request: Request) -> Response:
        """Every refusal here is a 400 page: nobody is signed in yet, so the browser is never
        sent on (OAuth 2.1 section 7.12.2). Error redirects come only from /oauth/approve."""
        q, iss, ip = request.query_params, _issuer(request), _ip(request)
        cid, to = q.get("client_id", ""), q.get("redirect_uri", "")
        refusal = self._screen_client_id(cid, ip)
        if refusal is not None:
            return refusal
        if not self.slots:
            self.slots.append(anyio.CapacityLimiter(FETCH_SLOTS))
        c = (
            await anyio.to_thread.run_sync(self.srv.client, cid, limiter=self.slots[0])
            if cid
            else None
        )  # may fetch
        refusal = self._screen_client(c, cid, to, ip)
        if refusal is not None:
            return refusal
        refusal = _screen_request(q)
        if refusal is not None:
            return refusal
        resource = self.srv.resource(q.get("resource") or iss + MCP_PATH)
        if resource is None:
            return _err("invalid_target", "This server serves only its own /mcp.")
        rid = secrets.token_urlsafe(32)
        data = {
            "client_name": c["client_name"],
            "site": c.get("site"),
            "redirect_uri": to,
            "code_challenge": q["code_challenge"],
            "state": q.get("state"),
            "resource": resource,
            "iss": iss,
        }
        self.srv.put("request", rid, cid, data, REQUEST_S)
        return RedirectResponse(f"/oauth/consent?id={rid}", 302)

    def _screen_client_id(self, cid: str, ip: str) -> JSONResponse | None:
        """The refusals that need no fetch: too many calls, a non-ASCII id, no egress."""
        if not fetches.allow(ip):  # unsigned callers make the server work (and maybe fetch)
            return _err(
                "temporarily_unavailable", "Too many sign-ins from here. Wait a little.", 429
            )
        if not cid.isascii():  # a look-alike client id on the consent view
            return _err("invalid_request", "client_id must be plain ASCII.")
        if cid.startswith("https://") and self.cfg.zero_egress:
            return _err(
                "invalid_request",
                "This team server makes no outside connections "
                "(zero_egress), so it cannot check this app. Use a team token.",
            )
        return None

    def _screen_client(self, c: dict | None, cid: str, to: str, ip: str) -> JSONResponse | None:
        """Refuse an unknown or unchecked client, or a redirect URI that is not one of its own."""
        root = self.srv.st.root
        if c is None:
            fail(root, "client", ip, cid[:64])
            return _err("invalid_request", "This AI app is unknown or cannot be checked.")
        if not redirect_matches(to, c["redirect_uris"]):  # never toward an unchecked URI
            fail(root, "redirect_uri", ip, cid[:64])
            return _err("invalid_request", "redirect_uri is not one of the app's.")
        return None

    def pending(self, request: Request) -> Response:
        """What the consent view shows about a live request: the app's name, the redirect host,
        a warning for a localhost one, and the CSRF token. Signed-in people only."""
        web_auth.require(request)
        row = self.srv.row("request", request.query_params.get("id"))
        if row is None or row["used_at"] or row["expires_at"] <= now():
            return JSONResponse({"error": "gone"}, 404)
        d = json.loads(row["data"])
        # the name is the app's own claim; the site that serves its document is not (spec: show it)
        name = f"{d['client_name']} ({d['site']})" if d.get("site") else d["client_name"]
        local = urlsplit(d["redirect_uri"]).hostname in LOOPBACK
        return JSONResponse(
            {
                "client": name,
                "to": shown(d["redirect_uri"]),
                "warning": LOCAL_WARNING if local else "",
                "csrf": request.state.csrf,
            }
        )

    async def approve(self, request: Request) -> Response:
        """Allow or deny a request (a signed-in JSON post); the answer holds the redirect URI the
        browser goes to."""
        p, _ = web_auth.require(request)
        b = await web_auth._json(request)
        row = self.srv.take_request(b.get("id"))
        if row is None:
            return JSONResponse({"error": "gone"}, 404)
        d = json.loads(row["data"])
        root, ip = self.srv.st.root, _ip(request)
        if b.get("allow") is not True:
            tokens.audit(root, "oauth.deny", p.user_id, "web", client=row["client_id"], ip=ip)
            return JSONResponse(
                {
                    "redirect": with_query(
                        d["redirect_uri"], error="access_denied", state=d["state"], iss=d["iss"]
                    )
                }
            )
        code = secrets.token_urlsafe(32)
        self.srv.put("code", code, row["client_id"], d, CODE_S, user_id=p.user_id)
        tokens.audit(root, "oauth.approve", p.user_id, "web", client=row["client_id"], ip=ip)
        return JSONResponse(
            {"redirect": with_query(d["redirect_uri"], code=code, state=d["state"], iss=d["iss"])}
        )

    async def token(self, request: Request) -> Response:
        """The /token endpoint: swap an authorization code and its PKCE verifier, or a refresh
        token, for a new access and refresh token."""
        f, ip = await _form(request), _ip(request)
        cid = f.get("client_id")
        if not cid:
            return _err("invalid_client", "client_id is required.", 401)
        kind = _GRANT_KINDS.get(f.get("grant_type") or "")
        if kind is None:
            return _err("unsupported_grant_type", "authorization_code or refresh_token.")
        raw = f.get("code" if kind == "code" else "refresh_token")
        row = self._grant_row(kind, raw, cid, ip)
        if isinstance(row, JSONResponse):
            return row
        d = json.loads(row["data"])
        refusal = self._check_grant_params(kind, f, d, cid, ip)
        if refusal is not None:
            return refusal
        try:
            row, out = self.srv.spend(kind, raw, cid, d.get("client_name", ""), ip)
        except _Refused as e:
            return _err("invalid_grant", str(e))
        tokens.audit(
            self.srv.st.root,
            "oauth.grant" if kind == "code" else "oauth.refresh",
            row["user_id"],
            "oauth",
            client=cid,
            token=row["token_id"],
            ip=ip,
        )
        return JSONResponse(out)

    def _grant_row(self, kind: str, raw, cid: str, ip: str) -> dict | JSONResponse:
        """The live row of this client's code or refresh token, else the refusal to send. A token
        of another client is audited; one spent already is reuse and ends its sign-in."""
        row = self.srv.row(kind, raw)
        if row is not None and row["client_id"] != cid:
            fail(self.srv.st.root, "client", ip, cid[:64])
        if row is None or row["client_id"] != cid or row["expires_at"] <= now():
            return _err("invalid_grant", f"The {kind} is unknown or expired.")
        if row["used_at"]:
            self.srv.reused(row, ip)
            return _err("invalid_grant", f"The {kind} was used already.")
        return row

    def _check_grant_params(
        self, kind: str, f: dict, d: dict, cid: str, ip: str
    ) -> JSONResponse | None:
        """The request's `resource`, and for a code its redirect URI and PKCE verifier, against
        what the sign-in was approved for."""
        root = self.srv.st.root
        if f.get("resource") and self.srv.resource(f["resource"]) != d["resource"]:
            return _err("invalid_target", "The resource differs from the one signed in for.")
        if kind != "code":
            return None
        if f.get("redirect_uri") != d["redirect_uri"]:
            fail(root, "redirect_uri", ip, cid[:64])
            return _err("invalid_grant", "redirect_uri differs from the authorization's.")
        verifier = f.get("code_verifier", "")
        if not PKCE_RE.fullmatch(verifier):
            return _err("invalid_request", "code_verifier is required.")
        if not hmac.compare_digest(s256(verifier), d["code_challenge"]):
            fail(root, "pkce", ip, cid[:64])
            return _err("invalid_grant", "code_verifier does not match.")
        return None

    async def revoke(self, request: Request) -> Response:
        """RFC 7009: always 200; ends the sign-in a refresh or access token of this client is of."""
        f = await _form(request)
        raw, cid = f.get("token"), f.get("client_id")
        tid = None
        if (row := self.srv.row("refresh", raw)) is not None and row["client_id"] == cid:
            tid = row["token_id"]
        elif isinstance(raw, str) and tokens.TOKEN_RE.fullmatch(raw):
            hit = self.srv.st._one(
                "SELECT t.id FROM tokens t JOIN oauth_codes c ON c.token_id = t.id "
                "AND c.kind = 'refresh' AND c.client_id = ? WHERE t.hash = ? LIMIT 1",
                cid,
                tokens._hash(raw),
            )
            tid = hit["id"] if hit else None
        if tid:
            user = self.srv.st._one("SELECT user_id FROM tokens WHERE id=?", tid)["user_id"]
            tokens.revoke(self.srv.st, token_id=tid, by=user, via="oauth")
        return Response(status_code=200)

    async def register(self, request: Request) -> Response:
        """The /register endpoint (RFC 7591 dynamic registration), limited per address."""
        if not registers.allow(ip := _ip(request)):  # per address: one outsider blocks only itself
            return _err("temporarily_unavailable", "Too many new apps from here this hour.", 429)
        try:
            body = await request.json()
        except ValueError:
            body = None
        status, out = self.srv.register(body, ip)
        return JSONResponse(out, status)


def _screen_request(q) -> JSONResponse | None:
    """The refusals about the authorization request itself: response type, PKCE, state."""
    if q.get("response_type") != "code":
        return _err("unsupported_response_type", "Only response_type=code.")
    if q.get("code_challenge_method") != "S256" or not PKCE_RE.fullmatch(
        q.get("code_challenge", "")
    ):
        return _err("invalid_request", "PKCE with code_challenge_method=S256 is required.")
    state = q.get("state")
    if state is not None and len(state) > 1024:
        return _err("invalid_request", "state is too long.")
    return None


def routes(root: Path, cfg) -> list:
    """The OAuth and discovery routes of one team root (the register route only with oauth_dcr)."""
    ep = _Endpoints(Path(root), cfg)
    meta, post = ["GET", "OPTIONS"], ["POST", "OPTIONS"]
    return [
        Route(PRM_PATH, _cors(ep.resource_metadata), methods=meta),
        Route(PRM_PATH + MCP_PATH, _cors(ep.resource_metadata), methods=meta),
        Route(AS_PATH, _cors(ep.as_metadata), methods=meta),
        Route("/authorize", ep.authorize, methods=["GET"]),  # a browser navigation: no CORS
        Route("/token", _cors(ep.token), methods=post),
        Route("/revoke", _cors(ep.revoke), methods=post),
        Route("/oauth/consent", web_auth._page, methods=["GET"]),
        Route("/oauth/pending", ep.pending, methods=["GET"]),
        Route("/oauth/approve", ep.approve, methods=["POST"]),
        *([Route("/register", _cors(ep.register), methods=post)] if cfg.oauth_dcr else []),
    ]


def purge(root: Path) -> None:
    """Drop expired requests, codes and refresh tokens, and registered clients a day old that
    hold none."""
    day = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with Store(root).tx() as con:
        con.execute("DELETE FROM oauth_codes WHERE expires_at <= ?", (now(),))
        con.execute(
            "DELETE FROM oauth_clients WHERE created_at <= ? AND id NOT IN "
            "(SELECT client_id FROM oauth_codes)",
            (day,),
        )


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); one purge job."""
    from keepfold_business.server import Job

    return routes(Path(root), cfg), [Job("oauth.purge", lambda: purge(Path(root)), every=600)]
