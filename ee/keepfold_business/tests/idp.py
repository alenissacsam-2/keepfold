"""The in-suite OIDC provider (design §9, B4): discovery, JWKS and a token endpoint behind a fake
urllib opener, so sign-in runs with no socket at all.

    p = idp.Idp()                                   # issuer https://idp.test
    monkeypatch.setattr(egress, "_OPENER", p)       # every business outbound call lands here
    code = p.authorize(params_of_the_redirect, sub="s-1", email="ann@firm.test")
    # then GET /auth/oidc/callback?code=...&state=...

`token_claims` / `token_header` / `sign_with` change the next id_token, to test each check."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import time
import urllib.error
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ISSUER = "https://idp.test"
CLIENT = "keepfold-test"


def _jwk(key, kid: str) -> dict:
    alg = "ES256" if isinstance(key, ec.EllipticCurvePrivateKey) else "RS256"
    d = json.loads(jwt.algorithms.get_default_algorithms()[alg].to_jwk(key.public_key()))
    return {**d, "kid": kid, "use": "sig", "alg": alg}


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Idp:
    def __init__(self, issuer: str = ISSUER, client_id: str = CLIENT, secret: str | None = None):
        self.issuer, self.client_id, self.secret = issuer, client_id, secret
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "k1"
        self.extra_keys: list[dict] = []
        self.codes: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []  # (method, url) of every request it answered
        self.token_claims: dict = {}  # merged into the next id_tokens (None deletes a claim)
        self.token_header: dict = {}
        self.sign_with = None  # (key, alg) to sign with instead of self.key / RS256
        self.discovery_extra: dict = {}

    # ---- what the browser would do at the provider ------------------------------------------

    def authorize(
        self,
        url_or_params,
        *,
        sub: str = "sub-1",
        email: str = "ann@firm.test",
        email_verified=True,
    ) -> str:
        q = url_or_params
        if isinstance(q, str):
            assert q.startswith(self.issuer + "/authorize?"), q
            q = {k: v[0] for k, v in parse_qs(urlsplit(q).query).items()}
        assert q["response_type"] == "code" and q["client_id"] == self.client_id
        assert q["code_challenge_method"] == "S256" and "openid" in q["scope"].split()
        code = f"code-{len(self.codes)}"
        self.codes[code] = {**q, "sub": sub, "email": email, "email_verified": email_verified}
        return code

    # ---- the opener egress.fetch calls --------------------------------------------------------

    def open(self, req, timeout=None):
        url = req.full_url
        self.calls.append((req.get_method(), url))
        if url == self.issuer + "/.well-known/openid-configuration":
            return self._json(
                {
                    "issuer": self.issuer,
                    "authorization_endpoint": self.issuer + "/authorize",
                    "token_endpoint": self.issuer + "/token",
                    "jwks_uri": self.issuer + "/jwks",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    **self.discovery_extra,
                }
            )
        if url == self.issuer + "/jwks":
            return self._json({"keys": [_jwk(self.key, self.kid), *self.extra_keys]})
        if url == self.issuer + "/token" and req.data is not None:
            return self._token(req)
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    def _json(self, obj) -> _Resp:
        return _Resp(json.dumps(obj).encode())

    def _fail(self, req, why: str):
        raise urllib.error.HTTPError(req.full_url, 400, why, {}, None)

    def _token(self, req):
        form = {k: v[0] for k, v in parse_qs(req.data.decode()).items()}
        got = self.codes.pop(form.get("code", ""), None)  # a code works once
        if got is None or form.get("grant_type") != "authorization_code":
            self._fail(req, "invalid_grant")
        if (form.get("redirect_uri"), form.get("client_id")) != (
            got["redirect_uri"],
            self.client_id,
        ):
            self._fail(req, "invalid_grant")
        verifier = form.get("code_verifier", "")
        want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode()
        if want.rstrip("=") != got["code_challenge"]:
            self._fail(req, "invalid_grant")  # PKCE
        if self.secret is not None:
            auth = req.get_header("Authorization") or ""
            pair = base64.b64encode(f"{self.client_id}:{self.secret}".encode()).decode()
            if auth != "Basic " + pair:
                self._fail(req, "invalid_client")
        return self._json(
            {"access_token": "at", "token_type": "Bearer", "id_token": self.id_token(got)}
        )

    def id_token(self, got: dict) -> str:
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": self.client_id,
            "sub": got["sub"],
            "email": got["email"],
            "email_verified": got["email_verified"],
            "nonce": got["nonce"],
            "iat": now,
            "exp": now + 300,
        }
        for k, v in self.token_claims.items():
            if v is None:
                claims.pop(k, None)
            else:
                claims[k] = v
        key, alg = self.sign_with or (self.key, "RS256")
        return jwt.encode(
            claims, key, algorithm=alg, headers={"kid": self.kid, **self.token_header}
        )


def other_rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def ec_key():
    return ec.generate_private_key(ec.SECP256R1())
