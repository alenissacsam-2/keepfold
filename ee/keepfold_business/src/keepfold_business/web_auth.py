"""Web sign-in and sessions (design §1.4, §8 B4): the `/login` and `/auth/*` routes, the session
cookie, CSRF, and `require(request, need)`, which every team web handler calls first.

- **Session:** cookie `kf_session` (Secure, HttpOnly, SameSite=Strict, Path=/), 256 random bits;
  team.db keeps only its SHA-256. A sign-in always makes a new session and ends the one the
  browser brought (no fixation). Idle after `session_idle_minutes`, over after `session_hours`.
  Disabling a user deletes their sessions (store.users_set), and `require` re-reads the user on
  every request, so a session never outlives its user.
- **CSRF:** every request that is not GET/HEAD/OPTIONS needs `Content-Type: application/json`
  (else 415), an `Origin` equal to this server's (else 403) and, once signed in, the session's
  token in `X-Keepfold-CSRF` (else 403). Sign-in and bootstrap posts get the first two.
- **`need`:** `signed_in`, `admin`, or `steward:<space-id>`; anything else is refused.
- **Bootstrap:** `keepfold business init` prints `/auth/bootstrap#<code>`; the code is in the
  fragment, so it never reaches a log. It works once, within 72 hours, and makes the first admin
  (a password + TOTP account, or one who will sign in through OIDC).
- **Sign-in links:** with local accounts, an admin's new person, or one who lost their phone or
  password, gets `/auth/invite#<code>` (`invite_code`, from web_admin). Like the bootstrap code it
  sits in the fragment, works once, within 72 hours, and only its hash is kept (settings row
  `invite:<user-id>`, so a new link for that person voids the old one). Spending it sets a new
  password and TOTP secret (`local_auth.enroll`); an invited person takes a seat only at their
  first sign-in after that.
- **AI app sign-in:** `/login?next=/oauth/consent?id=…` (oauth.py) lands back on that consent
  view after a local or OIDC sign-in; any other `next` lands on HOME.

Refusals are plain 401/403/415/429 with fixed text; sign-in failures all read the same."""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from keepfold_business import local_auth, oidc
from keepfold_business.config import TeamConfig
from keepfold_business.policy import Denied, Principal, View, can, view_for
from keepfold_business.store import Store
from keepfold_business.tokens import audit

COOKIE = "kf_session"
OIDC_COOKIE = "kf_oidc"
NEXT_COOKIE = "kf_next"  # an AI app's consent view to come back to after an OIDC sign-in
NEXT_RE = re.compile(r"^/oauth/consent\?id=[A-Za-z0-9_-]{16,128}$")
CSRF_HEADER = "x-keepfold-csrf"
HOME = "/team/"  # where a sign-in lands: the team web pages (B9)
SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
TOUCH_EVERY = 60  # seconds between last_seen writes for one session
BOOTSTRAP_HOURS = 72
INVITE_HOURS = 72
INVITE = "invite:"  # settings key prefix: invite:<user-id> -> "<sha256 of the code> <expires>"
INVITE_FAILED = "This sign-in link is used, expired or wrong. Ask your admin for a new one."
ASSETS = Path(__file__).parent / "assets"

limiter = local_auth.Limiter()


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _cfg(request: Request) -> TeamConfig:
    return request.app.state.cfg


def _store(request: Request) -> Store:
    return Store(request.app.state.root)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# ---- sessions ------------------------------------------------------------------------------------

def new_session(store: Store, user_id: str, ip: str | None = None, *, old: str | None = None,
                cfg: TeamConfig | None = None) -> tuple[str, str]:
    """(the raw session id for the cookie, its CSRF token) for a user who just signed in. `old`,
    the session id the browser brought, is ended first: each sign-in rotates the session."""
    if old:
        store.sessions_remove(id_hash=_h(old))
    raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    hours = (cfg or TeamConfig()).session_hours
    store.sessions_add(_h(raw), user_id, csrf, _stamp(datetime.now(UTC) + timedelta(hours=hours)),
                       ip)
    return raw, csrf


def _session(request: Request) -> dict | None:
    """The live session row of this request's cookie; an expired or idle one is deleted."""
    raw = request.cookies.get(COOKIE, "")
    if not raw or len(raw) > 128:
        return None
    st = _store(request)
    s = st.sessions_get(_h(raw))
    if s is None:
        return None
    now = datetime.now(UTC)
    idle = _stamp(now - timedelta(minutes=_cfg(request).session_idle_minutes))
    if s["expires"] <= _stamp(now) or s["last_seen"] < idle:
        st.sessions_remove(id_hash=s["id_hash"])
        return None
    if s["last_seen"] < _stamp(now - timedelta(seconds=TOUCH_EVERY)):
        st.sessions_touch(s["id_hash"])
    return s


def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin", "")
    want = f"https://{request.headers.get('host', '')}"
    return bool(origin) and hmac.compare_digest(origin.encode(), want.encode())


def check_post(request: Request, csrf: str | None = None) -> None:
    """The CSRF checks for a state-changing request (see the module doc)."""
    if request.method in SAFE:
        return
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype != "application/json":
        raise HTTPException(415, "Send JSON.")
    if not _origin_ok(request):
        raise HTTPException(403, "Forbidden.")
    if csrf is not None:
        got = request.headers.get(CSRF_HEADER, "")
        if not got or not hmac.compare_digest(got.encode(), csrf.encode()):
            raise HTTPException(403, "Forbidden.")


def require(request: Request, need: str = "signed_in") -> tuple[Principal, View]:
    """Who is asking and what they may see, or an HTTPException: 401 when not signed in (or the
    user is no longer active), 415/403 for a failed CSRF check, 403 when `need` is not met."""
    s = _session(request)
    if s is None:
        raise HTTPException(401, "Sign in first.")
    check_post(request, s["csrf"])
    p = Principal(s["user_id"], "web", None, "web")
    try:
        view = view_for(request.app.state.root, p)
    except Denied:
        _store(request).sessions_remove(user_id=s["user_id"])
        raise HTTPException(401, "Sign in first.") from None
    request.state.user_id = p.user_id  # the server's access log line
    request.state.csrf = s["csrf"]
    if need == "signed_in":
        ok = True
    elif need == "admin":
        ok = view.role == "admin"
    elif need.startswith("steward:"):
        ok = can(view, "steward", need.split(":", 1)[1])
    else:
        ok = False  # an unknown need is a bug: fail closed
    if not ok:
        raise HTTPException(403, "Forbidden.")
    return p, view


def next_page(raw) -> str:
    """Where a sign-in lands: an AI app's consent view (oauth.py) when asked for, else HOME."""
    return raw if isinstance(raw, str) and NEXT_RE.fullmatch(raw) else HOME


def _signed_in(request: Request, user_id: str, next_: str = HOME) -> JSONResponse:
    cfg = _cfg(request)
    raw, csrf = new_session(_store(request), user_id, _ip(request),
                            old=request.cookies.get(COOKIE) or None, cfg=cfg)
    r = JSONResponse({"ok": True, "csrf": csrf, "next": next_})
    _set_session(r, raw, cfg)
    return r


def _set_session(r: Response, raw: str, cfg: TeamConfig) -> None:
    r.set_cookie(COOKIE, raw, max_age=cfg.session_hours * 3600, path="/", secure=True,
                 httponly=True, samesite="strict")


# ---- the bootstrap code --------------------------------------------------------------------------

def bootstrap_code(root: Path, hours: int = BOOTSTRAP_HOURS) -> str:
    """A new single-use bootstrap code (the one before it stops working), as `init` makes."""
    code = secrets.token_urlsafe(24)
    st = Store(root)
    with st.tx() as con:
        con.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", [
            ("bootstrap_hash", _h(code)),
            ("bootstrap_expires", _stamp(datetime.now(UTC) + timedelta(hours=hours)))])
    return code


def use_bootstrap(st: Store, code: str, email: str, name: str = "", *,
                  ip: str | None = None) -> str:
    """Spend the bootstrap code (once, before it expires) to make `email` an active admin; their
    user id. An existing user with that email is made an active admin. Denied("auth") for a wrong,
    used or expired code."""
    email = (email or "").strip().lower()
    if not isinstance(code, str) or not code or "@" not in email:
        raise Denied("auth")
    with st.tx() as con:
        row = dict(con.execute("SELECT key, value FROM settings WHERE key IN "
                               "('bootstrap_hash', 'bootstrap_expires')").fetchall())
        good = (row.get("bootstrap_hash") and row.get("bootstrap_expires")
                and hmac.compare_digest(row["bootstrap_hash"], _h(code))
                and row["bootstrap_expires"] > _stamp(datetime.now(UTC)))
        if good:
            con.execute("DELETE FROM settings WHERE key IN ('bootstrap_hash', 'bootstrap_expires')")
    if not good:
        audit(st.root, "auth.fail", "unknown", "web", method="bootstrap", ip=ip)
        raise Denied("auth")
    u = st.users_by_email(email)
    if u:
        st.users_set(u["id"], role="admin", status="active")
        uid = u["id"]
    else:
        uid = st.users_add(email, name, "admin", "active")
    audit(st.root, "auth.bootstrap", uid, "web", ip=ip)
    return uid


# ---- sign-in links -------------------------------------------------------------------------------

def invite_code(st: Store, user_id: str, *, by: str, reset: bool = False,
                hours: int = INVITE_HOURS, via: str = "web") -> str:
    """A new single-use sign-in link code for `user_id` (their earlier one stops working). Their
    password and TOTP are cleared and their web sessions end, in the same transaction; their AI app
    tokens stay. Audited as auth.invite by `by`, never with the code."""
    code = secrets.token_urlsafe(24)  # 192 bits
    expires = _stamp(datetime.now(UTC) + timedelta(hours=hours))
    with st.tx() as con:
        con.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)",
                    (INVITE + user_id, f"{_h(code)} {expires}"))
        con.execute("DELETE FROM local_creds WHERE user_id=?", (user_id,))
        con.execute("DELETE FROM web_sessions WHERE user_id=?", (user_id,))
    audit(st.root, "auth.invite", by, via, user=user_id, reset=reset)
    return code


def use_invite(st: Store, code: str, password: str, *, ip: str | None = None) -> dict:
    """Spend a sign-in link (once, before it expires) to set its person's password and a new TOTP
    secret: enroll's answer. WeakPassword before the code is spent; Denied("auth") for a wrong,
    used or expired code, or a person who is no longer invited or active."""
    local_auth.check_policy(password)
    uid = None
    if isinstance(code, str) and 16 <= len(code) <= 128:
        want, now = _h(code), _stamp(datetime.now(UTC))
        with st.tx() as con:
            gone = []
            for key, value in con.execute("SELECT key, value FROM settings WHERE key LIKE ?",
                                          (INVITE + "%",)).fetchall():
                h, _, expires = value.partition(" ")
                if expires <= now:
                    gone.append(key)
                elif hmac.compare_digest(h, want):
                    uid = key[len(INVITE):]
                    gone.append(key)
            con.executemany("DELETE FROM settings WHERE key=?", [(k,) for k in gone])
    u = st.users_get(uid) if uid else None
    if u is None or u["status"] not in ("invited", "active"):
        audit(st.root, "auth.fail", uid or "unknown", "web", method="invite", ip=ip)
        raise Denied("auth")
    out = local_auth.enroll(st, uid, u["email"], password)
    audit(st.root, "auth.enroll", uid, "web", ip=ip)
    return out


# ---- routes --------------------------------------------------------------------------------------

def _limited(request: Request) -> None:
    if not limiter.allow(_ip(request)):
        raise HTTPException(429, "Too many attempts. Wait a few minutes.")


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Send JSON.") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "Send JSON.")
    return body


def _page(request: Request) -> HTMLResponse:
    return HTMLResponse((ASSETS / "login.html").read_text(encoding="utf-8"))


def _script(request: Request) -> Response:
    return Response((ASSETS / "login.js").read_text(encoding="utf-8"),
                    media_type="text/javascript; charset=utf-8")


def _providers(request: Request) -> JSONResponse:
    return JSONResponse([{"id": p.id, "name": p.name} for p in oidc.providers(_cfg(request))])


async def _login(request: Request) -> Response:
    check_post(request)
    _limited(request)
    b = await _json(request)
    try:
        uid = await run_in_threadpool(  # scrypt: off the event loop
            local_auth.sign_in, _store(request), b.get("email"), b.get("password"),
            b.get("code"), ip=_ip(request))
    except local_auth.SignInFailed:
        return JSONResponse({"ok": False, "error": "Sign-in failed."}, 401)
    return _signed_in(request, uid, next_page(b.get("next")))


async def _logout(request: Request) -> Response:
    p, _ = require(request)
    _store(request).sessions_remove(id_hash=_h(request.cookies[COOKIE]))
    audit(request.app.state.root, "auth.signout", p.user_id, "web")
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return r


def _whoami(request: Request) -> JSONResponse:
    p, view = require(request)
    return JSONResponse({"user_id": p.user_id, "role": view.role, "csrf": request.state.csrf})


async def _bootstrap(request: Request) -> Response:
    check_post(request)
    _limited(request)
    b = await _json(request)
    password = b.get("password")
    if password is not None:
        try:
            local_auth.check_policy(password)
        except local_auth.WeakPassword as e:  # before the code is spent
            return JSONResponse({"ok": False, "error": str(e)}, 400)
    st = _store(request)
    try:
        uid = use_bootstrap(st, b.get("code"), b.get("email"), str(b.get("name") or "")[:80],
                            ip=_ip(request))
    except Denied:
        return JSONResponse({"ok": False, "error": "This setup link is used, expired or wrong. "
                                                   "Run `keepfold business init` again."}, 401)
    except ValueError:
        return JSONResponse({"ok": False, "error": "That email cannot be used."}, 400)
    out: dict = {"ok": True}
    if password is not None:
        out |= await run_in_threadpool(local_auth.enroll, st, uid, st.users_get(uid)["email"],
                                       password)
    return JSONResponse(out)


async def _invite(request: Request) -> Response:
    check_post(request)
    _limited(request)
    b = await _json(request)
    try:
        out = await run_in_threadpool(use_invite, _store(request), b.get("code"),  # scrypt
                                      b.get("password"), ip=_ip(request))
    except local_auth.WeakPassword as e:
        return JSONResponse({"ok": False, "error": str(e)}, 400)
    except Denied:
        return JSONResponse({"ok": False, "error": INVITE_FAILED}, 401)
    return JSONResponse({"ok": True, **out})


def _redirect_uri(request: Request) -> str:
    return f"https://{request.headers['host']}/auth/oidc/callback"


def _oidc_start(request: Request) -> Response:
    _limited(request)
    try:
        url, state = oidc.start(_cfg(request), request.query_params.get("p", ""),
                                _redirect_uri(request))
    except oidc.OidcError as e:
        audit(request.app.state.root, "auth.fail", "unknown", "web", method="oidc",
              reason=str(e)[:40], ip=_ip(request))
        raise HTTPException(502, "The sign-in provider cannot be reached.") from None
    r = RedirectResponse(url, 302)
    # Lax, not Strict: it must come back on the provider's cross-site redirect to the callback
    r.set_cookie(OIDC_COOKIE, state, max_age=oidc.PENDING_SECONDS, path="/auth/oidc/",
                 secure=True, httponly=True, samesite="lax")
    if (nxt := next_page(request.query_params.get("next"))) != HOME:
        r.set_cookie(NEXT_COOKIE, nxt, max_age=oidc.PENDING_SECONDS, path="/auth/oidc/",
                     secure=True, httponly=True, samesite="lax")
    return r


def _oidc_callback(request: Request) -> Response:
    _limited(request)
    q, root = request.query_params, request.app.state.root
    uid = None
    try:
        if q.get("error"):
            raise oidc.OidcError("provider_error")
        p, claims = oidc.finish(root, _cfg(request), q.get("state", ""),
                                request.cookies.get(OIDC_COOKIE), q.get("code", ""))
        uid = oidc.bind(_store(request), p.issuer, claims["sub"], claims.get("email"),
                        email_verified=oidc.verified(claims), domains=p.domains)
        oidc.sync_groups(root, _store(request), p, uid, claims)
    except (oidc.OidcError, Denied) as e:
        why = e.code if isinstance(e, Denied) else str(e)[:40]
        audit(root, "auth.fail", "unknown", "web", method="oidc", reason=why, ip=_ip(request))
        r: Response = HTMLResponse("<!doctype html><title>Keepfold</title>"
                                   "<p>Sign-in failed. <a href=\"/login\">Try again</a>.</p>", 401)
    else:
        audit(root, "auth.signin", uid, "web", method="oidc", ip=_ip(request))
        cfg = _cfg(request)
        raw, _ = new_session(_store(request), uid, _ip(request),
                             old=request.cookies.get(COOKIE) or None, cfg=cfg)
        # a same-origin page moves on, so the browser sends the Strict cookie on the next request
        # (a redirect from here would still count as the provider's cross-site navigation)
        to = html.escape(next_page(request.cookies.get(NEXT_COOKIE)))
        r = HTMLResponse(f'<!doctype html><title>Keepfold</title><meta http-equiv="refresh" '
                         f'content="0;url={to}"><p><a href="{to}">Continue</a></p>')
        _set_session(r, raw, cfg)
    for c in (OIDC_COOKIE, NEXT_COOKIE):
        r.delete_cookie(c, path="/auth/oidc/", secure=True, httponly=True, samesite="lax")
    return r


def routes() -> list:
    return [Route("/login", _page, methods=["GET"]),
            Route("/auth/bootstrap", _page, methods=["GET"]),
            Route("/auth/bootstrap", _bootstrap, methods=["POST"]),
            Route("/auth/invite", _page, methods=["GET"]),
            Route("/auth/invite", _invite, methods=["POST"]),
            Route("/auth/login.js", _script, methods=["GET"]),
            Route("/auth/providers", _providers, methods=["GET"]),
            Route("/auth/login", _login, methods=["POST"]),
            Route("/auth/logout", _logout, methods=["POST"]),
            Route("/auth/session", _whoami, methods=["GET"]),
            Route("/auth/oidc/start", _oidc_start, methods=["GET"]),
            Route("/auth/oidc/callback", _oidc_callback, methods=["GET"])]


def purge(root: Path, cfg: TeamConfig) -> int:
    """Delete expired and idle sessions; how many."""
    now = datetime.now(UTC)
    idle = _stamp(now - timedelta(minutes=cfg.session_idle_minutes))
    with Store(root).tx() as con:
        return con.execute("DELETE FROM web_sessions WHERE expires <= ? OR last_seen < ?",
                           (_stamp(now), idle)).rowcount


def team_parts(root: Path, cfg: TeamConfig) -> tuple[list, list]:
    from keepfold_business.server import Job
    return routes(), [Job("auth.sessions", lambda: purge(root, cfg), every=600)]
