"""Sign-in through the firm's OIDC provider: the authorization code flow with PKCE (S256),
`state` and `nonce`; the `id_token` checked with pyjwt against the
provider's JWKS; the person bound on (issuer, sub), never on an email alone.

A provider is one `oidc:` entry in team.yaml:

    oidc:
      - issuer: https://login.firm.example/realms/firm   # exactly the id_token's `iss`
        client_id: keepfold
        client_secret_file: server/oidc-secret.txt      # optional; relative to the team root
        name: Firm sign-in                              # optional, shown on the sign-in page
        domains: [firm.example]                         # optional: emails allowed at first bind
        groups_claim: groups  # optional: group sync

Every call out (discovery, JWKS, the code exchange) goes through `kb/egress.fetch`.

**Binding** (`bind`): a known (issuer, sub) is that user, whatever the email says now. A new one
binds only to a user an admin has already added (invited or active) with that exact email, when
the provider says the email is verified, the email's domain is allowed, and that user has no
identity bound yet, so the same email at a second provider binds nothing. No one is created by a
sign-in (shortcut: no self-service join by domain; add it if a firm asks)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode

import jwt

from keepfold_business import egress, local_auth
from keepfold_business.config import TeamConfig
from keepfold_business.policy import Denied
from keepfold_business.store import Store

ALGS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512")
KTY = {"R": "RSA", "P": "RSA", "E": "EC"}
LEEWAY = 60  # seconds of clock skew allowed on exp and iat
MAX_AGE = 600  # an id_token issued longer ago than this is refused
PENDING_SECONDS = 600
DISCOVERY_TTL = 3600
JWKS_REFRESH = 60  # an unknown `kid` refetches the keys at most this often


class OidcError(Exception):
    """A sign-in through a provider failed; the text is a reason word, never a token."""


@dataclass(frozen=True)
class Provider:
    """One `oidc:` entry of team.yaml."""

    id: str
    issuer: str
    client_id: str
    name: str
    secret_file: str
    domains: tuple[str, ...]
    groups_claim: str = ""  # the id_token claim holding the person's group values; "" = no sync


def providers(cfg: TeamConfig) -> list[Provider]:
    """The usable providers of team.yaml (an entry needs an issuer and a client_id)."""
    out = []
    for i, p in enumerate(cfg.oidc):
        if not isinstance(p, dict) or not p.get("issuer") or not p.get("client_id"):
            continue
        out.append(
            Provider(
                str(p.get("id") or i),
                str(p["issuer"]),
                str(p["client_id"]),
                str(p.get("name") or p["issuer"]),
                str(p.get("client_secret_file") or ""),
                tuple(str(d).lower() for d in p.get("domains") or ()),
                str(p.get("groups_claim") or ""),
            )
        )
    return out


def provider(cfg: TeamConfig, pid: str) -> Provider:
    """The provider with id `pid`; OidcError("unknown_provider") when there is none."""
    for p in providers(cfg):
        if p.id == pid:
            return p
    raise OidcError("unknown_provider")


# ---- discovery and keys (cached per process) ----------------------------------------------------

_lock = threading.Lock()
_docs: dict[str, tuple[float, dict]] = {}
_jwks: dict[str, tuple[float, dict]] = {}


def _get(url: str, cfg: TeamConfig, **kw) -> dict:
    try:
        return egress.fetch(url, zero_egress=cfg.zero_egress, **kw)
    except egress.EgressError as e:
        raise OidcError(f"fetch_{e}") from None


def discover(p: Provider, cfg: TeamConfig) -> dict:
    """The provider's OpenID configuration, kept for DISCOVERY_TTL; OidcError unless its issuer
    is exactly the configured one and its endpoints are https."""
    with _lock:
        hit = _docs.get(p.issuer)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    doc = _get(p.issuer.rstrip("/") + "/.well-known/openid-configuration", cfg)
    if doc.get("issuer") != p.issuer:  # OIDC Discovery section 4.3: exactly the configured issuer
        raise OidcError("issuer_mismatch")
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(doc.get(k), str) or not doc[k].startswith("https://"):
            raise OidcError("bad_discovery")
    with _lock:
        _docs[p.issuer] = (time.monotonic() + DISCOVERY_TTL, doc)
    return doc


def _keys(uri: str, cfg: TeamConfig, refresh: bool) -> dict:
    with _lock:
        hit = _jwks.get(uri)
    if hit and not (refresh and time.monotonic() - hit[0] > JWKS_REFRESH):
        return hit[1]
    keys = _get(uri, cfg)
    with _lock:
        _jwks[uri] = (time.monotonic(), keys)
    return keys


def _pick(jwks: dict, kid: str | None, alg: str):
    try:
        found = jwt.PyJWKSet.from_dict(jwks).keys
    except jwt.PyJWKSetError, jwt.InvalidKeyError, TypeError, ValueError:
        return None
    fits = [
        k
        for k in found
        if k.key_type == KTY[alg[0]]
        and (k.public_key_use in (None, "sig"))
        and (kid is None or k.key_id == kid)
    ]
    if kid is None and len(fits) != 1:
        return None
    return fits[0] if fits else None


def check_id_token(
    token: str,
    *,
    issuer: str,
    client_id: str,
    nonce: str,
    jwks_uri: str,
    cfg: TeamConfig,
    now: float | None = None,
) -> dict:
    """The claims of a valid id_token; OidcError otherwise. Checks the signature with an allowed
    asymmetric algorithm only (never `none`, never HS*), iss, aud (and azp with several
    audiences), exp, iat (not in the future, not older than MAX_AGE), sub and nonce."""
    try:
        head = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        raise OidcError("bad_token") from None
    alg, kid = head.get("alg"), head.get("kid")
    if alg not in ALGS:
        raise OidcError("bad_alg")
    key = _pick(_keys(jwks_uri, cfg, False), kid, alg) or _pick(
        _keys(jwks_uri, cfg, True), kid, alg
    )
    if key is None:
        raise OidcError("unknown_key")
    try:
        claims = jwt.decode(
            token,
            key=key.key,
            algorithms=[alg],
            audience=client_id,
            issuer=issuer,
            leeway=LEEWAY,
            options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
        )
    except jwt.InvalidTokenError as e:
        raise OidcError(type(e).__name__) from None
    t = time.time() if now is None else now
    if not isinstance(claims["iat"], int | float) or claims["iat"] < t - MAX_AGE - LEEWAY:
        raise OidcError("stale")
    if not hmac.compare_digest(str(claims["nonce"]), nonce):
        raise OidcError("bad_nonce")
    aud = claims["aud"]
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != client_id:
        raise OidcError("bad_azp")
    if not isinstance(claims["sub"], str) or not claims["sub"]:
        raise OidcError("bad_sub")
    return claims


# ---- the flow ------------------------------------------------------------------------------------

# state -> (expires, provider id, nonce, PKCE verifier, redirect_uri)
_pending: dict[str, tuple[float, str, str, str, str]] = {}


def start(cfg: TeamConfig, pid: str, redirect_uri: str) -> tuple[str, str]:
    """(the provider's authorization URL, the state). The state, nonce and PKCE verifier are kept
    here for PENDING_SECONDS (shortcut: in this process's memory; a restart drops sign-ins in
    flight); web_auth also puts the state in a short cookie so only this browser can finish."""
    p = provider(cfg, pid)
    doc = discover(p, cfg)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = local_auth.b64url(hashlib.sha256(verifier.encode()).digest())
    now = time.monotonic()
    with _lock:
        for k in [k for k, v in _pending.items() if v[0] <= now]:
            del _pending[k]
        if len(_pending) > 10_000:
            raise OidcError("busy")
        _pending[state] = (now + PENDING_SECONDS, p.id, nonce, verifier, redirect_uri)
    q = urlencode(
        {
            "response_type": "code",
            "client_id": p.client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    sep = "&" if "?" in doc["authorization_endpoint"] else "?"
    return doc["authorization_endpoint"] + sep + q, state


def _secret(root: Path, p: Provider) -> str | None:
    if not p.secret_file:
        return None
    path = Path(p.secret_file)
    path = path if path.is_absolute() else Path(root) / path
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        raise OidcError("no_client_secret") from None


def _take_pending(state: str, cookie_state: str | None, code: str) -> tuple[str, str, str, str]:
    """Check a callback's `state` against the browser's cookie and take the pending sign-in it
    names, once: (provider id, nonce, PKCE verifier, redirect_uri). OidcError("bad_state")."""
    if not (
        isinstance(state, str)
        and isinstance(cookie_state, str)
        and isinstance(code, str)
        and code
        and hmac.compare_digest(state.encode(), cookie_state.encode())
    ):
        raise OidcError("bad_state")
    with _lock:
        got = _pending.pop(state, None)
    if got is None or got[0] <= time.monotonic():
        raise OidcError("bad_state")
    return got[1:]


def _client_auth_headers(root: Path, p: Provider) -> dict[str, str]:
    """The `Authorization: Basic` header of a provider that has a client secret, else none."""
    secret = _secret(root, p)
    if not secret:
        return {}
    pair = f"{quote(p.client_id, safe='')}:{quote(secret, safe='')}"
    return {"Authorization": "Basic " + base64.b64encode(pair.encode()).decode()}


def finish(
    root: Path,
    cfg: TeamConfig,
    state: str,
    cookie_state: str | None,
    code: str,
    *,
    now: float | None = None,
) -> tuple[Provider, dict]:
    """The provider and the checked id_token claims for a callback's `state` and `code`. The
    state must match the browser's cookie and is used once."""
    pid, nonce, verifier, redirect_uri = _take_pending(state, cookie_state, code)
    p = provider(cfg, pid)
    doc = discover(p, cfg)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "client_id": p.client_id,
    }
    headers = _client_auth_headers(root, p)
    tok = _get(doc["token_endpoint"], cfg, data=form, headers=headers)
    if not isinstance(tok.get("id_token"), str):
        raise OidcError("no_id_token")
    claims = check_id_token(
        tok["id_token"],
        issuer=p.issuer,
        client_id=p.client_id,
        nonce=nonce,
        jwks_uri=doc["jwks_uri"],
        cfg=cfg,
        now=now,
    )
    return p, claims


# ---- binding -------------------------------------------------------------------------------------


def _bind_first_sign_in(
    st: Store, issuer: str, sub: str, email: str | None, *, email_verified: bool, domains
) -> dict:
    """Bind a new (issuer, sub) to the invited or active user who has that exact email and no
    identity yet; Denied("auth") for anything else."""
    email = (email or "").strip().lower()
    if email_verified is not True or "@" not in email:
        raise Denied("auth")
    if domains and email.rsplit("@", 1)[1] not in domains:
        raise Denied("auth")
    u = st.users_by_email(email)
    if u is None or u["status"] not in ("invited", "active") or st.identities_for(u["id"]):
        raise Denied("auth")
    try:
        st.identities_bind(issuer, sub, u["id"], email)
    except ValueError:  # bound by a sign-in running at the same moment
        raise Denied("auth") from None
    return u


def bind(
    st: Store,
    issuer: str,
    sub: str,
    email: str | None,
    *,
    email_verified: bool,
    domains: tuple[str, ...] = (),
) -> str:
    """The user id (issuer, sub) signs in as; Denied otherwise. See the module doc for the rules.
    An invited user becomes active (taking a seat) at their first sign-in."""
    if not issuer or not sub:
        raise Denied("auth")
    known = st.identities_get(issuer, sub)
    if known:
        u = st.users_get(known["user_id"])
    else:
        u = _bind_first_sign_in(
            st, issuer, sub, email, email_verified=email_verified, domains=domains
        )
    if u is None or u["status"] not in ("invited", "active"):
        raise Denied("disabled")
    if u["status"] == "invited":
        st.users_set(u["id"], status="active")  # Denied("license") when no seat is left
    return u["id"]


def sync_groups(root: Path, st: Store, p: Provider, user_id: str, claims: dict) -> None:
    """After `bind`: set the user's group memberships from the provider's `groups_claim`, when
    the provider config names one (see groups.sync). Never raises."""
    if p.groups_claim:
        from keepfold_business import groups  # lazy: groups imports the store and audit only

        groups.sync(root, st, p.issuer, p.groups_claim, user_id=user_id, claims=claims)


def verified(claims: dict) -> bool:
    """`email_verified` as providers send it: true, or the text "true"."""
    v = claims.get("email_verified")
    return v is True or (isinstance(v, str) and v.lower() == "true")
