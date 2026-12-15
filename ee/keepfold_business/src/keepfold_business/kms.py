"""R37 D4/T5a, T5b: key-service adapters for sealed backups (BYOK). Four classes implement core's
`keepfold.backupkeys.KeyWrapper`, and `pyproject.toml` lists them under the entry-point group
`keepfold.kms`, so the core finds them without importing this package:

- `Vault`: HashiCorp Vault Transit, `encrypt` and `decrypt` with `X-Vault-Token`; the wrap context
  goes in `associated_data` (an AEAD key type: aes256-gcm96).
- `Aws`: AWS KMS `Encrypt` and `Decrypt` over JSON 1.1, SigV4 signed here with stdlib `hmac` and
  `hashlib`; the context is one `EncryptionContext` entry, and `Decrypt` names `KeyId`, so a blob
  from another key is refused by the service.

- `Azure`: Key Vault `wrapkey` and `unwrapkey` (api-version 7.4, RSA-OAEP-256) with a Microsoft
  Entra ID client-credentials token (v2.0 endpoint, scope `https://vault.azure.net/.default`).
  Key Vault wrapkey has no additional authenticated data, so the context is bound inside the
  wrapped bytes: `sha256(context) + file_key`, checked on unwrap (`kms_rejected` on mismatch).
  Docs: https://learn.microsoft.com/rest/api/keyvault/keys/wrap-key/wrap-key,
  .../unwrap-key/unwrap-key and
  https://learn.microsoft.com/entra/identity-platform/v2-oauth2-client-creds-grant-flow.
  `key` is the key's URL, `https://<vault>.vault.azure.net/keys/<name>[/<version>]`; optional
  `authority` (default `https://login.microsoftonline.com`) and `scope` for another cloud.
- `Gcp`: Cloud KMS `encrypt` and `decrypt` (v1 REST) with `additionalAuthenticatedData` for the
  context; a service-account JWT (RS256, signed with PyJWT and `cryptography`, as the GitHub
  connector signs its App JWT) is exchanged at the token endpoint for a one-hour access token.
  Docs: cloud.google.com/kms/docs/reference/rest/v1/projects.locations.keyRings.cryptoKeys/encrypt
  and https://developers.google.com/identity/protocols/oauth2/service-account#httprest.
  `key` is `projects/<p>/locations/<l>/keyRings/<r>/cryptoKeys/<k>`; optional `endpoint` and
  `token_endpoint` (a private Service Connect address). The token host is fixed (the file's
  `token_uri` is ignored), so a credential file cannot point Keepfold at another host.
A token is kept in memory per adapter until 60 s before it expires, never on disk.

team.yaml holds `backup_kms: {provider, key, endpoint?, region?, mount?}` and no secret. The
credential sits in `credstore` as `kms-<provider>`: the Vault token as text, the AWS keys as JSON
`{"access_key_id", "secret_access_key", "session_token"?}`, Azure `{"tenant_id", "client_id",
"client_secret"}`, GCP the service-account JSON file. The core calls the entry point with no
argument, so an adapter reads team.yaml from `$KEEPFOLD_TEAM_ROOT` (else the working folder).

Every call goes through `egress.fetch_raw` (only the one endpoint host). Under zero egress (the
default) a public host is refused with `kms_public_host`, which names the host: reach the service
through a private endpoint (VPC endpoint, Private Link, Vault on the LAN) or set `zero_egress:
false`. Errors are `KmsError`s whose `code` is a reason word and whose text is a fixed sentence:
never the token, a key, a signature, a URL or an answer. This module logs nothing."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from keepfold import credstore
from keepfold.vault import VaultError
from keepfold_business import config as cfgmod
from keepfold_business import egress

_MSG = {
    "kms_config": "team.yaml's backup_kms does not name this key service correctly.",
    "kms_no_credential": "The key service has no credential in the credential store.",
    "kms_bad_credential": "The key service credential in the credential store is unusable.",
    "kms_denied": "The key service refused the credential.",
    "kms_rejected": "The key service rejected the request (wrong key, context or blob).",
    "kms_unreachable": "The key service could not be reached or is busy.",
    "kms_bad_reply": "The key service answered in a form Keepfold does not understand.",
}
_NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,2048}")


class KmsError(VaultError):
    """`code` is a reason word (`_MSG`, or `kms_public_host`); the text never holds a secret."""

    def __init__(self, reason: str, message: str | None = None):
        super().__init__(reason, message or _MSG[reason])


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error, ValueError, TypeError:
        raise KmsError("kms_bad_reply") from None


def _origin(url) -> tuple[str, str]:
    """(netloc, host) of a bare https origin; `kms_config` for anything else."""
    u = urlsplit(url) if isinstance(url, str) else None
    if (
        not u
        or u.scheme != "https"
        or not u.hostname
        or u.username
        or u.password
        or u.path not in ("", "/")
        or u.query
        or u.fragment
    ):
        raise KmsError("kms_config")
    return u.netloc, u.hostname


class _Adapter:
    provider = ""

    def __init__(
        self,
        root: Path | None = None,
        *,
        cfg: dict | None = None,
        secret: bytes | None = None,
        fetch=egress.fetch_raw,
        private=None,
        zero_egress: bool | None = None,
        now=None,
    ):
        if cfg is None:
            root = Path(root or os.environ.get("KEEPFOLD_TEAM_ROOT") or Path.cwd())
            try:
                team = cfgmod.load(root)
            except cfgmod.ConfigError:
                raise KmsError("kms_config") from None
            cfg = team.backup_kms
            zero_egress = team.zero_egress if zero_egress is None else zero_egress
        if (
            cfg.get("provider") != self.provider
            or not isinstance(cfg.get("key"), str)
            or not _NAME.fullmatch(cfg["key"])
        ):
            raise KmsError("kms_config")
        self.cfg, self.key = cfg, cfg["key"]
        self._secret, self._fetch, self._private = secret, fetch, private
        self._zero = True if zero_egress is None else zero_egress
        self._now = now or (lambda: datetime.now(UTC))
        self.netloc, self.host = _origin(self._endpoint())
        self._token: tuple[str, datetime] | None = None  # in memory only, never written

    def ref(self) -> str:
        return self.key

    def _credential(self) -> bytes:
        if self._secret is not None:
            return self._secret
        try:
            got = credstore.get(f"kms-{self.provider}")
        except VaultError:
            raise KmsError("kms_unreachable") from None  # the store itself failed; no detail
        if not got:
            raise KmsError("kms_no_credential")
        return got

    def _endpoint(self) -> str:
        raise NotImplementedError

    def _bearer(self, fetch_token) -> str:
        """The cached access token until 60 s before it expires, else a fresh one:
        `fetch_token()` returns (token, lifetime in seconds)."""
        now = self._now()
        if self._token and now < self._token[1]:
            return self._token[0]
        tok, life = fetch_token()
        if (
            not isinstance(tok, str)
            or not re.fullmatch(r"[\x21-\x7e]+", tok)
            or isinstance(life, bool)
            or not isinstance(life, (int, float))
            or life <= 0
        ):
            raise KmsError("kms_bad_reply")
        self._token = (tok, now + timedelta(seconds=max(life - 60, 0)))
        return tok

    def _error(self, headers: dict, raw: bytes) -> str | None:
        """A reason word from the service's own error type, or None to go by the status."""
        return None

    def _post(self, url: str, headers: dict, body: bytes, *, token: bool = False) -> dict:
        """POST and read a JSON object. `token`: a sign-in call, where any 4xx but 429 is a
        refused credential."""
        host = urlsplit(url).hostname
        try:
            status, h, raw = self._fetch(
                url,
                hosts=(host,),
                method="POST",
                headers=headers,
                body=body,
                zero_egress=self._zero,
                private=self._private,
            )
        except egress.EgressError as e:
            if e.args[:1] == ("zero_egress",):
                raise KmsError(
                    "kms_public_host",
                    f"Zero egress is on and {host} is not a private-network host: "
                    "reach the key service through a private endpoint or set "
                    "zero_egress: false.",
                ) from None
            raise KmsError("kms_unreachable") from None
        if status != 200 and (why := self._error(h, raw)):
            raise KmsError(why)
        if status in (401, 403) or (token and 400 <= status < 500 and status != 429):
            raise KmsError("kms_denied")
        if status == 429 or status >= 500:
            raise KmsError("kms_unreachable")
        if status != 200:
            raise KmsError("kms_rejected")
        try:
            out = json.loads(raw)
        except ValueError:
            raise KmsError("kms_bad_reply") from None
        if not isinstance(out, dict):
            raise KmsError("kms_bad_reply")
        return out


class Vault(_Adapter):
    provider = "vault"

    def _endpoint(self) -> str:
        return self.cfg.get("endpoint") or ""  # a Vault has no default address

    def _call(self, op: str, body: dict) -> dict:
        mount = self.cfg.get("mount", "transit")
        if not isinstance(mount, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", mount):
            raise KmsError("kms_config")
        try:
            token = self._credential().decode("ascii").strip()
        except UnicodeDecodeError:
            raise KmsError("kms_bad_credential") from None
        if not token or any(c.isspace() or ord(c) < 33 for c in token):
            raise KmsError("kms_bad_credential")
        out = self._post(
            f"https://{self.netloc}/v1/{mount}/{op}/{quote(self.key, safe='')}",
            {"X-Vault-Token": token, "Content-Type": "application/json"},
            json.dumps(body).encode(),
        )
        data = out.get("data")
        if not isinstance(data, dict):
            raise KmsError("kms_bad_reply")
        return data

    def wrap(self, file_key: bytes, context: bytes) -> bytes:
        ct = self._call(
            "encrypt", {"plaintext": _b64(file_key), "associated_data": _b64(context)}
        ).get("ciphertext")
        if not isinstance(ct, str) or not ct.startswith("vault:v") or not ct.isascii():
            raise KmsError("kms_bad_reply")
        return ct.encode("ascii")

    def unwrap(self, blob: bytes, context: bytes) -> bytes:
        try:
            ct = bytes(blob).decode("ascii")
        except UnicodeDecodeError:
            raise KmsError("kms_rejected") from None
        return _unb64(
            self._call("decrypt", {"ciphertext": ct, "associated_data": _b64(context)}).get(
                "plaintext"
            )
        )


# ---- AWS: SigV4 by hand --------------------------------------------------------------------------


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sigv4(
    *,
    method: str,
    netloc: str,
    path: str = "/",
    query: str = "",
    headers: dict,
    payload: bytes,
    access_key: str,
    secret_key: str,
    region: str,
    service: str,
    amz_date: str,
) -> str:
    """The `Authorization` header value. `headers` are the ones to sign besides `host` and
    `x-amz-date` (which this adds); the caller sends them all. `query` is already canonical."""
    h = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    h["host"], h["x-amz-date"] = netloc, amz_date
    names = ";".join(sorted(h))
    canon = "\n".join(
        [
            method,
            path,
            query,
            "".join(f"{k}:{h[k]}\n" for k in sorted(h)),
            names,
            hashlib.sha256(payload).hexdigest(),
        ]
    )
    day = amz_date[:8]
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canon.encode()).hexdigest()]
    )
    k = _hmac(
        _hmac(_hmac(_hmac(("AWS4" + secret_key).encode(), day), region), service), "aws4_request"
    )
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={names}, Signature={sig}"
    )


_AWS_DENIED = {
    "AccessDeniedException",
    "UnrecognizedClientException",
    "InvalidSignatureException",
    "IncompleteSignature",
    "IncompleteSignatureException",
    "ExpiredTokenException",
    "ExpiredToken",
    "InvalidClientTokenId",
    "MissingAuthenticationToken",
    "NotAuthorized",
    "OptInRequired",
}
_AWS_BUSY = {
    "ThrottlingException",
    "KMSInternalException",
    "DependencyTimeoutException",
    "KeyUnavailableException",
    "InternalFailure",
    "ServiceUnavailable",
    "RequestTimeoutException",
}
_AWS_REJECTED = {
    "DisabledException",
    "NotFoundException",
    "KMSInvalidStateException",
    "InvalidCiphertextException",
    "IncorrectKeyException",
    "InvalidKeyUsageException",
    "InvalidGrantTokenException",
    "DryRunOperationException",
    "ValidationError",
}


class Aws(_Adapter):
    provider = "aws"

    def _error(self, headers: dict, raw: bytes) -> str | None:
        """JSON 1.1 sends most errors as HTTP 400 with the type in `x-amzn-ErrorType` or the
        body's `__type` (maybe `prefix#Name`, maybe `Name:url`). Only the type is read, never the
        `message`. An unknown type falls back to the status mapping."""
        t = headers.get("x-amzn-errortype")
        if not isinstance(t, str):
            try:
                t = json.loads(raw).get("__type")
            except ValueError, AttributeError:
                t = None
        if not isinstance(t, str):
            return None
        t = t.split("#")[-1].split(":")[0]
        return (
            "kms_denied"
            if t in _AWS_DENIED
            else "kms_unreachable"
            if t in _AWS_BUSY
            else "kms_rejected"
            if t in _AWS_REJECTED
            else None
        )

    _REGION = re.compile(r"[a-z]{2,4}(?:-[a-z]+)+-\d{1,2}")

    def _region(self) -> str:
        r = self.cfg.get("region")
        parts = self.key.split(":")
        if r is None and len(parts) > 3 and parts[0] == "arn":
            r = parts[3]
        if not isinstance(r, str) or not self._REGION.fullmatch(r):
            raise KmsError("kms_config")
        return r

    def _endpoint(self) -> str:
        return self.cfg.get("endpoint") or f"https://kms.{self._region()}.amazonaws.com"

    def _keys(self) -> tuple[str, str, str | None]:
        try:
            c = json.loads(self._credential())
            tok = c.get("session_token")
            keys = (c["access_key_id"], c["secret_access_key"])
        except ValueError, KeyError, AttributeError, TypeError:
            raise KmsError("kms_bad_credential") from None
        if not all(
            isinstance(v, str) and v.isascii() and v.strip() == v and v for v in keys
        ) or not (tok is None or isinstance(tok, str) and tok.isascii() and tok):
            raise KmsError("kms_bad_credential")
        return keys[0], keys[1], tok

    def _call(self, op: str, body: dict) -> dict:
        access, secret, token = self._keys()
        raw = json.dumps(body, separators=(",", ":")).encode()
        head = {"Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": f"TrentService.{op}"}
        if token:
            head["X-Amz-Security-Token"] = token
        stamp = self._now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        auth = sigv4(
            method="POST",
            netloc=self.netloc,
            headers=head,
            payload=raw,
            access_key=access,
            secret_key=secret,
            region=self._region(),
            service="kms",
            amz_date=stamp,
        )
        return self._post(
            f"https://{self.netloc}/", {**head, "X-Amz-Date": stamp, "Authorization": auth}, raw
        )

    def wrap(self, file_key: bytes, context: bytes) -> bytes:
        out = self._call(
            "Encrypt",
            {
                "KeyId": self.key,
                "Plaintext": _b64(file_key),
                "EncryptionContext": {"keepfold": _b64(context)},
            },
        )
        return _unb64(out.get("CiphertextBlob"))

    def unwrap(self, blob: bytes, context: bytes) -> bytes:
        out = self._call(
            "Decrypt",
            {
                "KeyId": self.key,
                "CiphertextBlob": _b64(bytes(blob)),
                "EncryptionContext": {"keepfold": _b64(context)},
            },
        )
        return _unb64(out.get("Plaintext"))


# ---- Azure Key Vault -----------------------------------------------------------------------------


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64u(text) -> bytes:
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", text):  # urlsafe_b64decode would skip bad bytes
            raise ValueError
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error, ValueError, TypeError:
        raise KmsError("kms_bad_reply") from None


class Azure(_Adapter):
    provider = "azure"
    _KEY = re.compile(r"/keys/([A-Za-z0-9-]{1,127})(?:/([A-Za-z0-9]{1,64}))?")
    API = "7.4"

    def _key_url(self):
        u = urlsplit(self.key)
        if not (m := self._KEY.fullmatch(u.path)) or u.query or u.fragment:
            raise KmsError("kms_config")
        return u, m

    def _endpoint(self) -> str:
        u, _ = self._key_url()
        return f"{u.scheme}://{u.netloc}"

    def _access(self) -> str:
        try:
            c = json.loads(self._credential())
            tenant, client, secret = c["tenant_id"], c["client_id"], c["client_secret"]
        except ValueError, KeyError, AttributeError, TypeError:
            raise KmsError("kms_bad_credential") from None
        if not (
            isinstance(tenant, str)
            and re.fullmatch(r"[A-Za-z0-9.-]{1,128}", tenant)
            and isinstance(client, str)
            and client.isascii()
            and client
            and isinstance(secret, str)
            and secret.isascii()
            and secret
        ):
            raise KmsError("kms_bad_credential")
        authority = self.cfg.get("authority", "https://login.microsoftonline.com")
        _origin(authority)
        scope = self.cfg.get("scope", "https://vault.azure.net/.default")

        def fresh():
            out = self._post(
                f"{authority.rstrip('/')}/{tenant}/oauth2/v2.0/token",
                {"Content-Type": "application/x-www-form-urlencoded"},
                urlencode(
                    {
                        "client_id": client,
                        "client_secret": secret,
                        "scope": scope,
                        "grant_type": "client_credentials",
                    }
                ).encode(),
                token=True,
            )
            return out.get("access_token"), out.get("expires_in")

        return self._bearer(fresh)

    def _call(self, op: str, value: bytes) -> bytes:
        u, m = self._key_url()
        path = f"/keys/{m[1]}" + (f"/{m[2]}" if m[2] else "")
        out = self._post(
            f"https://{u.netloc}{path}/{op}?api-version={self.API}",
            {"Authorization": f"Bearer {self._access()}", "Content-Type": "application/json"},
            json.dumps({"alg": "RSA-OAEP-256", "value": _b64u(value)}).encode(),
        )
        v = out.get("value")
        if not isinstance(v, str):
            raise KmsError("kms_bad_reply")
        return _unb64u(v)

    def wrap(self, file_key: bytes, context: bytes) -> bytes:
        return self._call("wrapkey", hashlib.sha256(context).digest() + file_key)

    def unwrap(self, blob: bytes, context: bytes) -> bytes:
        raw = self._call("unwrapkey", bytes(blob))
        if len(raw) <= 32 or not hmac.compare_digest(raw[:32], hashlib.sha256(context).digest()):
            raise KmsError("kms_rejected")
        return raw[32:]


# ---- Google Cloud KMS ----------------------------------------------------------------------------


class Gcp(_Adapter):
    provider = "gcp"
    _KEY = re.compile(
        r"projects/[a-z][a-z0-9:.-]{4,99}/locations/[a-z0-9-]{1,40}"
        r"/keyRings/[A-Za-z0-9_-]{1,63}/cryptoKeys/[A-Za-z0-9_-]{1,63}"
    )
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    SCOPE = "https://www.googleapis.com/auth/cloudkms"

    def _endpoint(self) -> str:
        if not self._KEY.fullmatch(self.key):
            raise KmsError("kms_config")
        return self.cfg.get("endpoint") or "https://cloudkms.googleapis.com"

    def _access(self) -> str:
        try:
            c = json.loads(self._credential())
            email, pem = c["client_email"], c["private_key"]
            key = serialization.load_pem_private_key(pem.encode(), password=None)
        except ValueError, KeyError, AttributeError, TypeError, UnsupportedAlgorithm:
            raise KmsError("kms_bad_credential") from None
        if (
            not isinstance(email, str)
            or not email.isascii()
            or not email
            or not isinstance(key, rsa.RSAPrivateKey)
            or key.key_size < 2048
        ):
            raise KmsError("kms_bad_credential")
        url = self.cfg.get("token_endpoint", self.TOKEN_URL)
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise KmsError("kms_config")

        def fresh():
            iat = int(self._now().timestamp())
            assertion = jwt.encode(
                {"iss": email, "scope": self.SCOPE, "aud": url, "iat": iat, "exp": iat + 3600},
                key,
                algorithm="RS256",
            )
            out = self._post(
                url,
                {"Content-Type": "application/x-www-form-urlencoded"},
                urlencode(
                    {
                        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                        "assertion": assertion,
                    }
                ).encode(),
                token=True,
            )
            return out.get("access_token"), out.get("expires_in")

        return self._bearer(fresh)

    def _call(self, op: str, body: dict) -> dict:
        return self._post(
            f"https://{self.netloc}/v1/{self.key}:{op}",
            {"Authorization": f"Bearer {self._access()}", "Content-Type": "application/json"},
            json.dumps(body).encode(),
        )

    def wrap(self, file_key: bytes, context: bytes) -> bytes:
        out = self._call(
            "encrypt", {"plaintext": _b64(file_key), "additionalAuthenticatedData": _b64(context)}
        )
        return _unb64(out.get("ciphertext"))

    def unwrap(self, blob: bytes, context: bytes) -> bytes:
        out = self._call(
            "decrypt",
            {"ciphertext": _b64(bytes(blob)), "additionalAuthenticatedData": _b64(context)},
        )
        return _unb64(out.get("plaintext"))
