"""Local accounts (the `local_creds` table): a password and a TOTP code, both required.

- **Passwords:** scrypt (stdlib), stored as `scrypt$N$r$p$salt$hash`. One scrypt call gives 64
  bytes: the first 32 are the stored verifier, the last 32 are never stored and are the key that
  seals the TOTP secret (AES-GCM, the user id as associated data). So team.db alone, or a copy of
  it, gives neither the password nor the TOTP secret.
- **TOTP:** RFC 6238 (SHA-1, 6 digits, 30 s, one step of drift either way). The secret is shown
  once, at `enroll`, as base32 text and an `otpauth://` link (shortcut: no QR image; add one in
  1.1 if asked). A code is accepted once: the last used time step is sealed with the secret.
- **Lockout:** LOCK_AFTER failures in a row lock the account for LOCK_MINUTES, even with the
  right password and code. **Per-IP limits:** `Limiter`, used by web_auth on every sign-in route.

Every refusal is the same `SignInFailed`, so a sign-in is no oracle for which accounts exist,
which part was wrong or whether the account is locked; the audit says which."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from keepfold_business.store import Store
from keepfold_business.tokens import audit

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1  # about 50-100 ms; tests may lower N
MIN_PW, MAX_PW = 12, 1024  # the cap stops a megabyte password from being a scrypt DoS
LOCK_AFTER, LOCK_MINUTES = 5, 15
STEP, DIGITS, DRIFT = 30, 6, 1
ISSUER = "Keepfold"


class SignInFailed(Exception):
    """A sign-in was refused. The text is always the same."""

    def __init__(self):
        super().__init__("sign-in failed")


class WeakPassword(ValueError):
    """A password outside the length rules."""


# ---- passwords -----------------------------------------------------------------------------------


def check_policy(password: str) -> None:
    """WeakPassword unless the password is MIN_PW to MAX_PW characters."""
    if not isinstance(password, str) or not MIN_PW <= len(password) <= MAX_PW:
        raise WeakPassword(f"a password is {MIN_PW} to {MAX_PW} characters")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=n, r=r, p=p, dklen=64, maxmem=256 * r * n * p
    )


def b64url(b: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> tuple[str, bytes]:
    """(the stored form, the sealing key) for a new password."""
    salt = secrets.token_bytes(16)
    out = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64url(salt)}${b64url(out[:32])}", out[32:]


def check_password(stored: str | None, password: str) -> bytes | None:
    """The sealing key when `password` matches `stored`; else None. A missing or unreadable
    `stored` still costs one scrypt, so timing does not tell an unknown account apart."""
    try:
        kind, n, r, p, salt, want = (stored or "").split("$")
        n, r, p = int(n), int(r), int(p)
        if kind != "scrypt" or not (2 <= n <= 2**20 and 1 <= r <= 32 and 1 <= p <= 16):
            raise ValueError
        salt, want = _unb64(salt), _unb64(want)
    except ValueError:
        _scrypt("x", b"0" * 16, SCRYPT_N, SCRYPT_R, SCRYPT_P)
        return None
    if not isinstance(password, str) or len(password) > MAX_PW:
        password = ""
    out = _scrypt(password, salt, n, r, p)
    return out[32:] if hmac.compare_digest(out[:32], want) else None


# ---- TOTP (RFC 6238) -----------------------------------------------------------------------------


def new_secret() -> str:
    """A new random TOTP secret, as base32 text."""
    return base64.b32encode(secrets.token_bytes(20)).decode()  # 32 characters, no padding


def totp(secret_b32: str, at: float, *, step: int = STEP, digits: int = DIGITS) -> str:
    """The TOTP code for a secret at time `at` (seconds since the epoch)."""
    return _code(base64.b32decode(secret_b32), int(at // step), digits)


def _code(key: bytes, counter: int, digits: int = DIGITS) -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = struct.unpack(">I", mac[off : off + 4])[0] & 0x7FFFFFFF
    return str(n % 10**digits).zfill(digits)


def match(secret_b32: str, code: str, last: int, now: float) -> int | None:
    """The time step `code` belongs to (within DRIFT), if it is later than `last`; else None."""
    if not (isinstance(code, str) and len(code) == DIGITS and code.isdigit()):
        return None
    key, t = base64.b32decode(secret_b32), int(now // STEP)
    hit = None
    for c in range(t - DRIFT, t + DRIFT + 1):  # all of them, so timing does not say which
        if hmac.compare_digest(_code(key, c), code) and c > last:
            hit = c
    return hit


def otpauth(email: str, secret_b32: str) -> str:
    """The `otpauth://` link an authenticator app reads to add the account."""
    label = quote(f"{ISSUER}:{email}", safe="@:")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}&issuer={ISSUER}"
        f"&algorithm=SHA1&digits={DIGITS}&period={STEP}"
    )


def _seal(key: bytes, user_id: str, secret_b32: str, last: int) -> str:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, f"{secret_b32}:{last}".encode(), user_id.encode())
    return "v1$" + b64url(nonce + ct)


def _open(key: bytes, user_id: str, sealed: str | None) -> tuple[str, int] | None:
    try:
        kind, blob = (sealed or "").split("$")
        raw = _unb64(blob)
        if kind != "v1":
            return None
        secret, last = AESGCM(key).decrypt(raw[:12], raw[12:], user_id.encode()).decode().split(":")
        return secret, int(last)
    except ValueError, InvalidTag:
        return None


# ---- enrolment and sign-in -----------------------------------------------------------------------


def enroll(st: Store, user_id: str, email: str, password: str) -> dict:
    """Set a user's password and a new TOTP secret (any earlier ones stop working; the lockout is
    cleared). Returns the secret and its `otpauth://` link: show them once, never store them."""
    check_policy(password)
    stored, key = hash_password(password)
    secret = new_secret()
    st.creds_set(
        user_id,
        pw=stored,
        totp_secret=_seal(key, user_id, secret, 0),
        totp_on=1,
        failures=0,
        locked_until=None,
    )
    return {"totp_secret": secret, "otpauth": otpauth(email, secret)}


_totp_lock = threading.Lock()  # a code's check and its use are one step in this process


def _stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def sign_in(
    st: Store,
    email: str,
    password: str,
    code: str,
    *,
    ip: str | None = None,
    now: float | None = None,
) -> str:
    """The user id for a right email, password and current TOTP code; SignInFailed otherwise.
    An invited user becomes active (taking a seat) at their first sign-in. Audited: auth.signin,
    auth.fail, auth.lockout."""
    now = time.time() if now is None else now
    t = datetime.fromtimestamp(now, UTC)
    u = st.users_by_email(email) if isinstance(email, str) and "@" in email else None
    c = st.creds_get(u["id"]) if u else None
    meta = {"method": "password", "ip": ip}
    if not c or not c["pw"] or not c["totp_on"]:
        check_password(None, "")
        raise _failed(st, u["id"] if u else None, "no_local_account", meta)
    uid = u["id"]
    if c["locked_until"] and c["locked_until"] > _stamp(t):
        check_password(None, "")
        raise _failed(st, uid, "locked", meta)
    key = check_password(c["pw"], password)
    with _totp_lock:
        why = _spend_code(st, uid, c, key, code, now=now, t=t, ip=ip)
        if why is not None:
            raise _failed(st, uid, why, meta)
    _require_usable(st, u, meta)
    audit(st.root, "auth.signin", uid, "web", **meta)
    return uid


def _failed(st: Store, uid: str | None, why: str, meta: dict) -> SignInFailed:
    """Audit a refused sign-in (auth.fail, with the real reason); the same SignInFailed always."""
    audit(st.root, "auth.fail", uid or "unknown", "web", reason=why, **meta)
    return SignInFailed()


def _spend_code(
    st: Store, uid: str, c: dict, key: bytes | None, code: str, *, now: float, t: datetime, ip
) -> str | None:
    """Inside `_totp_lock`: check `code` against the sealed secret and spend its time step.
    None when it was right; else the audit reason ("password" or "totp"), after counting the
    failure (LOCK_AFTER in a row lock the account)."""
    c = st.creds_get(uid) or c  # fresh: another sign-in may have used a code meanwhile
    opened = _open(key, uid, c["totp_secret"]) if key else None
    step = match(opened[0], code, opened[1], now) if opened else None
    if step is None:
        failures = (c["failures"] or 0) + 1
        if failures >= LOCK_AFTER:
            st.creds_set(uid, failures=0, locked_until=_stamp(t + timedelta(minutes=LOCK_MINUTES)))
            audit(st.root, "auth.lockout", uid, "web", minutes=LOCK_MINUTES, ip=ip)
        else:
            st.creds_set(uid, failures=failures)
        return "password" if key is None else "totp"
    st.creds_set(uid, totp_secret=_seal(key, uid, opened[0], step), failures=0, locked_until=None)
    return None


def _require_usable(st: Store, u: dict, meta: dict) -> None:
    """After a right password and code: an invited user becomes active (no seat left is refused
    like any other failure); a disabled one is refused."""
    uid = u["id"]
    if u["status"] == "invited":
        try:
            st.users_set(uid, status="active")
        except Exception:  # noqa: BLE001  (no seat left: refused like any other failure)
            raise _failed(st, uid, "no_seat", meta) from None
    elif u["status"] != "active":
        raise _failed(st, uid, "disabled", meta)


# ---- per-IP limits -------------------------------------------------------------------------------


class Limiter:
    """At most `limit` attempts per `window` seconds from one IP address. shortcut: in this
    process's memory; the team server is one process, so that is every attempt it sees."""

    def __init__(self, limit: int = 20, window: float = 300.0):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, ip: str | None, now: float | None = None) -> bool:
        """Count an attempt from `ip`; False when it has used up its `limit` for the window."""
        now = time.monotonic() if now is None else now
        key = ip or "-"
        with self._lock:
            if len(self._hits) > 10_000:  # forget idle addresses so memory stays bounded
                self._hits = {
                    k: q for k, q in self._hits.items() if q and q[-1] > now - self.window
                }
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True
