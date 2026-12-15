"""R37 T5a: the Vault Transit and AWS KMS adapters (kms.py). `fetch_raw` is faked everywhere: no
request leaves the test."""

from __future__ import annotations

import base64
import json
import logging
from importlib import metadata

import pytest
from keepfold_business import config as cfgmod
from keepfold_business import egress, kms

from keepfold import backupkeys, credstore

TOKEN = "hvs.TOKEN-SECRET-123"
AWS_CRED = {
    "access_key_id": "AKIAEXAMPLE0KEY",
    "secret_access_key": "SECRETKEY/abc+DEF",
    "session_token": "SESSIONTOKEN-xyz",
}
ARN = "arn:aws:kms:eu-west-1:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab"
SECRETS = [TOKEN, AWS_CRED["secret_access_key"], AWS_CRED["session_token"]]
CTX = b"keepfold-backup|file-key-id"


def test_sigv4_matches_the_aws_published_example():
    """AWS's own worked example: https://docs.aws.amazon.com/IAM/latest/UserGuide/
    reference_sigv-create-signed-request.html (GET iam ListUsers, 20150830T123600Z, region
    us-east-1, the documented example secret key) ends in this signature."""
    auth = kms.sigv4(
        method="GET",
        netloc="iam.amazonaws.com",
        path="/",
        query="Action=ListUsers&Version=2010-05-08",
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
        payload=b"",
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        service="iam",
        amz_date="20150830T123600Z",
    )
    assert auth == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/iam/aws4_request, "
        "SignedHeaders=content-type;host;x-amz-date, Signature="
        "5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7"
    )


class Fake:
    """A stand-in `fetch_raw`: records each call, answers from `reply(call)`."""

    def __init__(self, reply):
        self.calls, self.reply = [], reply

    def __call__(self, url, **kw):
        self.calls.append({"url": url, **kw})
        status, body, *h = self.reply(self.calls[-1])
        return (
            status,
            (h[0] if h else {}),
            (json.dumps(body).encode() if not isinstance(body, bytes) else body),
        )


def vault_service(call):
    body = json.loads(call["body"])
    if call["url"].endswith("/encrypt/team-key"):
        return 200, {
            "data": {"ciphertext": "vault:v1:" + body["plaintext"] + "." + body["associated_data"]}
        }
    ct = body["ciphertext"][len("vault:v1:") :]
    pt, _, aad = ct.partition(".")
    return (200, {"data": {"plaintext": pt}}) if aad == body["associated_data"] else (400, {})


def aws_service(call):
    body = json.loads(call["body"])
    op = call["headers"]["X-Amz-Target"]
    if op == "TrentService.Encrypt":
        blob = json.dumps([body["KeyId"], body["EncryptionContext"], body["Plaintext"]]).encode()
        return 200, {"CiphertextBlob": base64.b64encode(blob).decode()}
    key, ctx, pt = json.loads(base64.b64decode(body["CiphertextBlob"]))
    if (key, ctx) != (body["KeyId"], body["EncryptionContext"]):
        return 400, {"__type": "InvalidCiphertextException"}
    return 200, {"Plaintext": pt}


def vault(reply=vault_service, **kw):
    cfg = {"provider": "vault", "key": "team-key", "endpoint": "https://vault.lan:8200"}
    return kms.Vault(cfg=cfg, secret=TOKEN.encode(), fetch=Fake(reply), **kw)


def aws(reply=aws_service, secret=None, **cfg):
    cfg = {"provider": "aws", "key": ARN, **cfg}
    return kms.Aws(
        cfg=cfg,
        secret=json.dumps(secret or AWS_CRED).encode(),
        fetch=Fake(reply),
        now=lambda: __import__("datetime").datetime(
            2026, 12, 10, 12, 0, 0, tzinfo=__import__("datetime").UTC
        ),
    )


KEY = bytes(range(32))


@pytest.mark.parametrize("make", [vault, aws])
def test_round_trip_and_context_binding(make):
    k = make()
    blob = k.wrap(KEY, CTX)
    assert isinstance(blob, bytes) and KEY not in blob
    assert k.unwrap(blob, CTX) == KEY
    with pytest.raises(kms.KmsError) as e:
        k.unwrap(blob, b"another context")
    assert e.value.code == "kms_rejected"


def test_vault_request_shape():
    k = vault()
    k.wrap(KEY, CTX)
    c = k._fetch.calls[0]
    assert c["url"] == "https://vault.lan:8200/v1/transit/encrypt/team-key"
    assert c["method"] == "POST" and c["hosts"] == ("vault.lan",) and c["zero_egress"] is True
    assert c["headers"]["X-Vault-Token"] == TOKEN
    assert json.loads(c["body"]) == {
        "plaintext": base64.b64encode(KEY).decode(),
        "associated_data": base64.b64encode(CTX).decode(),
    }
    assert k.ref() == "team-key"


def test_aws_request_shape_and_signature():
    k = aws()
    k.wrap(KEY, CTX)
    c = k._fetch.calls[0]
    h = c["headers"]
    assert c["url"] == "https://kms.eu-west-1.amazonaws.com/" and c["hosts"] == (
        "kms.eu-west-1.amazonaws.com",
    )
    assert h["X-Amz-Target"] == "TrentService.Encrypt"
    assert h["Content-Type"] == "application/x-amz-json-1.1"
    assert h["X-Amz-Date"] == "20261210T120000Z" and h["X-Amz-Security-Token"]
    assert json.loads(c["body"]) == {
        "KeyId": ARN,
        "Plaintext": base64.b64encode(KEY).decode(),
        "EncryptionContext": {"keepfold": base64.b64encode(CTX).decode()},
    }
    again = kms.sigv4(
        method="POST",
        netloc="kms.eu-west-1.amazonaws.com",
        headers={
            "Content-Type": h["Content-Type"],
            "X-Amz-Target": h["X-Amz-Target"],
            "X-Amz-Security-Token": h["X-Amz-Security-Token"],
        },
        payload=c["body"],
        access_key=AWS_CRED["access_key_id"],
        secret_key=AWS_CRED["secret_access_key"],
        region="eu-west-1",
        service="kms",
        amz_date="20261210T120000Z",
    )
    assert h["Authorization"] == again and "x-amz-security-token" in again
    k.unwrap(k.wrap(KEY, CTX), CTX)
    assert json.loads(k._fetch.calls[-1]["body"])["KeyId"] == ARN  # Decrypt pins the key
    assert aws(endpoint="https://vpce-1.kms.eu-west-1.vpce.amazonaws.com").netloc.startswith("vpce")


def test_the_entry_points_load_and_a_fake_round_trips_through_the_core_lookup(monkeypatch):
    eps = {e.name: e.value for e in metadata.entry_points(group="keepfold.kms")}
    assert eps["vault"] == "keepfold_business.kms:Vault" and eps["aws"] == (
        "keepfold_business.kms:Aws"
    )

    class FakeKms:
        provider = "fake"

        def ref(self):
            return "fake-key"

        def wrap(self, k, c):
            return bytes(b ^ 0x5A for b in k + c)

        def unwrap(self, b, c):
            return bytes(x ^ 0x5A for x in b)[: -len(c)]

    class EP:
        name, load = "fake", staticmethod(lambda: FakeKms)

    monkeypatch.setattr(backupkeys, "entry_points", lambda group: [EP])
    w = backupkeys.kms("fake")
    assert w.unwrap(w.wrap(KEY, CTX), CTX) == KEY
    monkeypatch.setattr(backupkeys, "entry_points", lambda group: [])
    with pytest.raises(backupkeys.VaultError) as e:
        backupkeys.kms("fake")
    assert e.value.code == "sealed_kms"


def test_the_entry_point_adapter_reads_team_yaml_and_the_credential_store(tmp_path, monkeypatch):
    (tmp_path / "team.yaml").write_text(
        "zero_egress: false\nbackup_kms:\n  provider: vault\n  key: team-key\n"
        "  endpoint: https://vault.example.com\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(tmp_path))
    credstore.put("kms-vault", TOKEN.encode())
    k = kms.Vault()
    k._fetch = Fake(vault_service)
    assert k.unwrap(k.wrap(KEY, CTX), CTX) == KEY
    assert k._fetch.calls[0]["zero_egress"] is False
    credstore.delete("kms-vault")
    with pytest.raises(kms.KmsError) as e:
        kms.Vault().wrap(KEY, CTX)
    assert e.value.code == "kms_no_credential"


def test_zero_egress_refuses_a_public_host_by_name_and_allows_a_private_one():
    def public(url, **kw):
        assert kw["zero_egress"] is True
        raise egress.EgressError("zero_egress")

    k = kms.Aws(
        cfg={"provider": "aws", "key": ARN}, secret=json.dumps(AWS_CRED).encode(), fetch=public
    )
    with pytest.raises(kms.KmsError) as e:
        k.wrap(KEY, CTX)
    assert e.value.code == "kms_public_host" and "kms.eu-west-1.amazonaws.com" in str(e.value)
    assert "zero_egress: false" in str(e.value)
    # the real fetch_raw, zero egress, a host that is private: it passes the zero-egress gate
    seen = []
    k = kms.Vault(
        cfg={"provider": "vault", "key": "team-key", "endpoint": "https://vault.lan"},
        secret=TOKEN.encode(),
        fetch=lambda url, **kw: (
            seen.append(kw) or (200, {}, b'{"data": {"ciphertext": "vault:v1:x"}}')
        ),
        private=lambda u: True,
    )
    assert k.wrap(KEY, CTX) == b"vault:v1:x" and seen[0]["private"]("https://vault.lan")
    with pytest.raises(egress.EgressError, match="zero_egress"):  # and fetch_raw itself refuses
        host = "kms.eu-west-1.amazonaws.com"
        egress.fetch_raw(f"https://{host}/", hosts=(host,), private=lambda u: False)


@pytest.mark.parametrize(
    "status, code",
    [
        (401, "kms_denied"),
        (403, "kms_denied"),
        (404, "kms_rejected"),
        (400, "kms_rejected"),
        (429, "kms_unreachable"),
        (503, "kms_unreachable"),
    ],
)
def test_status_to_reason_word(status, code):
    with pytest.raises(kms.KmsError) as e:
        vault(lambda c: (status, {})).wrap(KEY, CTX)
    assert e.value.code == code


@pytest.mark.parametrize(
    "name, code",
    [
        ("AccessDeniedException", "kms_denied"),
        ("UnrecognizedClientException", "kms_denied"),
        ("InvalidSignatureException", "kms_denied"),
        ("IncompleteSignature", "kms_denied"),
        ("ExpiredTokenException", "kms_denied"),
        ("InvalidClientTokenId", "kms_denied"),
        ("MissingAuthenticationToken", "kms_denied"),
        ("NotAuthorized", "kms_denied"),
        ("ThrottlingException", "kms_unreachable"),
        ("KMSInternalException", "kms_unreachable"),
        ("DependencyTimeoutException", "kms_unreachable"),
        ("KeyUnavailableException", "kms_unreachable"),
        ("DisabledException", "kms_rejected"),
        ("NotFoundException", "kms_rejected"),
        ("KMSInvalidStateException", "kms_rejected"),
        ("InvalidCiphertextException", "kms_rejected"),
        ("IncorrectKeyException", "kms_rejected"),
        ("InvalidKeyUsageException", "kms_rejected"),
        ("SomethingNew", "kms_rejected"),
    ],
)
def test_aws_error_type_decides_the_reason_word(name, code):
    """The type names come from AWS's KMS API reference: Common Errors
    (https://docs.aws.amazon.com/kms/latest/APIReference/CommonErrors.html), and the Errors
    sections of Encrypt (.../API_Encrypt.html) and Decrypt (.../API_Decrypt.html). Common Errors
    spells the signature fault `IncompleteSignature` (no -Exception) and adds NotAuthorized and
    OptInRequired; InvalidSignatureException, InvalidClientTokenId and MissingAuthenticationToken
    are not on those pages but are what AWS JSON services return for them, so they stay.
    Everything comes as HTTP 400 here, as JSON 1.1 does; a `message` must never reach the error."""
    for typ in (name, f"com.amazonaws.kms#{name}", f"{name}:http://internal.amazon.com/x"):
        with pytest.raises(kms.KmsError) as e:
            aws(lambda c, typ=typ: (400, {"__type": typ, "message": "LEAK-ME SECRETKEY"})).wrap(
                KEY, CTX
            )
        assert e.value.code == code and "LEAK" not in str(e.value)


def test_aws_error_type_in_the_header_alone():
    for name, code in (
        ("AccessDeniedException", "kms_denied"),
        ("ThrottlingException", "kms_unreachable"),
        ("DisabledException", "kms_rejected"),
    ):
        with pytest.raises(kms.KmsError) as e:
            aws(lambda c, name=name: (400, b"", {"x-amzn-errortype": name + ":"})).wrap(KEY, CTX)
        assert e.value.code == code


def test_aws_unknown_type_keeps_the_status_mapping():
    with pytest.raises(kms.KmsError) as e:
        aws(lambda c: (503, {"__type": "Weird"})).wrap(KEY, CTX)
    assert e.value.code == "kms_unreachable"


@pytest.mark.parametrize(
    "answer",
    [b"not json", b"[1]", b'{"data": 3}', b'{"data": {}}', b'{"data": {"ciphertext": "plain"}}'],
)
def test_a_strange_answer_is_kms_bad_reply(answer):
    with pytest.raises(kms.KmsError) as e:
        vault(lambda c: (200, answer)).wrap(KEY, CTX)
    assert e.value.code == "kms_bad_reply"
    with pytest.raises(kms.KmsError) as e:
        aws(lambda c: (200, {"CiphertextBlob": "!!"})).wrap(KEY, CTX)
    assert e.value.code == "kms_bad_reply"


def test_a_transport_failure_is_kms_unreachable():
    def down(url, **kw):
        raise egress.EgressError("timeout")

    with pytest.raises(kms.KmsError) as e:
        kms.Vault(
            cfg={"provider": "vault", "key": "k", "endpoint": "https://v.lan"},
            secret=b"t",
            fetch=down,
        ).wrap(KEY, CTX)
    assert e.value.code == "kms_unreachable"


@pytest.mark.parametrize(
    "cfg",
    [
        {"provider": "aws", "key": ARN, "region": "nowhere"},
        {"provider": "aws", "key": "alias/x"},  # no region in a bare key id
        {"provider": "aws", "key": ARN, "endpoint": "http://kms.local"},
        {"provider": "aws", "key": ARN, "endpoint": "https://u:p@kms.local"},
        {"provider": "vault", "key": "k"},  # a Vault has no default address
        {"provider": "vault", "key": "k", "endpoint": "https://v.lan", "mount": "../x"},
        {"provider": "aws", "key": "bad key"},
    ],
)
def test_a_bad_config_is_kms_config(cfg):
    cls = kms.Vault if cfg["provider"] == "vault" else kms.Aws
    with pytest.raises(kms.KmsError) as e:
        cls(cfg=cfg, secret=json.dumps(AWS_CRED).encode(), fetch=Fake(aws_service)).wrap(KEY, CTX)
    assert e.value.code == "kms_config"


@pytest.mark.parametrize("secret", [b"", b"not json", b"{}", b'{"access_key_id": 1}'])
def test_a_bad_aws_credential(secret):
    with pytest.raises(kms.KmsError) as e:
        kms.Aws(cfg={"provider": "aws", "key": ARN}, secret=secret, fetch=Fake(aws_service)).wrap(
            KEY, CTX
        )
    assert e.value.code in ("kms_bad_credential", "kms_no_credential")


def test_no_credential_appears_in_any_error_or_log(caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    cases = [
        lambda: vault(lambda c: (403, {"errors": [TOKEN]})).wrap(KEY, CTX),
        lambda: vault(lambda c: (200, TOKEN.encode())).wrap(KEY, CTX),
        lambda: vault(lambda c: (400, {"errors": [TOKEN]})).unwrap(b"vault:v1:x", CTX),
        lambda: aws(lambda c: (403, {"message": json.dumps(AWS_CRED)})).wrap(KEY, CTX),
        lambda: aws(lambda c: (200, json.dumps(AWS_CRED).encode())).unwrap(b"x", CTX),
        lambda: aws(secret={**AWS_CRED, "access_key_id": 5}).wrap(KEY, CTX),
    ]
    sigs = []
    for case in cases:
        with pytest.raises(kms.KmsError) as e:
            case()
        seen += [str(e.value), repr(e.value), e.value.code]
        assert e.value.__cause__ is None and (
            e.value.__context__ is None or e.value.__suppress_context__
        )
    k = aws(lambda c: (403, {}))
    with pytest.raises(kms.KmsError):
        k.wrap(KEY, CTX)
    sigs.append(k._fetch.calls[0]["headers"]["Authorization"].rsplit("Signature=")[1])
    blob = "\n".join(seen + [r.getMessage() for r in caplog.records])
    assert not caplog.records
    for secret in SECRETS + sigs:
        assert secret not in blob


def test_team_yaml_backup_kms_is_checked():
    ok = {"backup_kms": {"provider": "vault", "key": "k", "endpoint": "https://v.lan"}}
    assert cfgmod.from_dict(ok).backup_kms["key"] == "k"
    assert cfgmod.from_dict({}).backup_kms == {}
    for bad in (
        {"provider": "nope", "key": "k"},
        {"provider": "aws"},
        {"provider": "aws", "key": "k", "token": "x"},
        {"provider": "aws", "key": "k", "secret_access_key": "x"},
    ):
        with pytest.raises(cfgmod.ConfigError):
            cfgmod.from_dict({"backup_kms": bad})


# ---- T5b: Azure Key Vault and Google Cloud KMS --------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402
from urllib.parse import parse_qs  # noqa: E402

import jwt  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

AZ_KEY = "https://team-vault.vault.azure.net/keys/backup-key"
AZ_CRED = {
    "tenant_id": "11111111-2222-3333-4444-555555555555",
    "client_id": "app-id-1",
    "client_secret": "AZ~CLIENT~SECRET",
}
GCP_KEY = "projects/my-proj/locations/europe-west1/keyRings/ring/cryptoKeys/backup"
_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
GCP_CRED = {
    "type": "service_account",
    "client_email": "svc@my-proj.iam.gserviceaccount.com",
    "token_uri": "https://evil.example/token",
    "private_key": _RSA.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode(),
}
SECRETS += [
    AZ_CRED["client_secret"],
    "AZ-ACCESS-TOKEN",
    "GCP-ACCESS-TOKEN",
    GCP_CRED["private_key"][40:80],
]
T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


def azure_service(call):
    if "oauth2/v2.0/token" in call["url"]:
        return 200, {"access_token": "AZ-ACCESS-TOKEN", "expires_in": 3599}
    assert call["headers"]["Authorization"] == "Bearer AZ-ACCESS-TOKEN"
    value = json.loads(call["body"])["value"]
    return 200, {"kid": AZ_KEY, "value": value[::-1]}  # a stand-in cipher: reversible


def gcp_service(call):
    if call["url"].startswith("https://oauth2.googleapis.com/"):
        return 200, {"access_token": "GCP-ACCESS-TOKEN", "expires_in": 3600}
    body = json.loads(call["body"])
    if call["url"].endswith(":encrypt"):
        ct = {"p": body["plaintext"], "a": body["additionalAuthenticatedData"]}
        return 200, {"ciphertext": base64.b64encode(json.dumps(ct).encode()).decode()}
    ct = json.loads(base64.b64decode(body["ciphertext"]))
    if ct["a"] != body["additionalAuthenticatedData"]:
        return 400, {"error": {"message": "decryption failed"}}
    return 200, {"plaintext": ct["p"]}


def azure(reply=azure_service, secret=None, clock=None, **cfg):
    return kms.Azure(
        cfg={"provider": "azure", "key": AZ_KEY, **cfg},
        secret=json.dumps(secret or AZ_CRED).encode(),
        fetch=Fake(reply),
        now=clock or Clock(),
    )


def gcp(reply=gcp_service, secret=None, clock=None, **cfg):
    return kms.Gcp(
        cfg={"provider": "gcp", "key": GCP_KEY, **cfg},
        secret=json.dumps(secret or GCP_CRED).encode(),
        fetch=Fake(reply),
        now=clock or Clock(),
    )


@pytest.mark.parametrize("make", [azure, gcp])
def test_azure_and_gcp_round_trip_and_context_binding(make):
    k = make()
    blob = k.wrap(KEY, CTX)
    assert k.unwrap(blob, CTX) == KEY
    with pytest.raises(kms.KmsError) as e:
        k.unwrap(blob, b"another context")
    assert e.value.code == "kms_rejected"


def test_azure_request_shapes_and_the_context_hash_inside_the_wrapped_bytes():
    import hashlib

    k = azure()
    blob = k.wrap(KEY, CTX)
    tok, wrap = k._fetch.calls
    assert tok["url"] == (
        "https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/oauth2/v2.0/token"
    )
    assert tok["hosts"] == ("login.microsoftonline.com",) and tok["method"] == "POST"
    assert {k_: v[0] for k_, v in parse_qs(tok["body"].decode()).items()} == {
        "client_id": "app-id-1",
        "client_secret": "AZ~CLIENT~SECRET",
        "scope": "https://vault.azure.net/.default",
        "grant_type": "client_credentials",
    }
    assert wrap["url"] == f"{AZ_KEY}/wrapkey?api-version=7.4"
    assert wrap["hosts"] == ("team-vault.vault.azure.net",)
    body = json.loads(wrap["body"])
    assert body["alg"] == "RSA-OAEP-256"
    sent = base64.urlsafe_b64decode(body["value"] + "==")
    assert sent == hashlib.sha256(CTX).digest() + KEY and "=" not in body["value"]
    k.unwrap(blob, CTX)
    assert k._fetch.calls[-1]["url"] == f"{AZ_KEY}/unwrapkey?api-version=7.4"
    assert k.ref() == AZ_KEY
    k = kms.Azure(
        cfg={
            "provider": "azure",
            "key": AZ_KEY + "/0123456789abcdef",
            "authority": "https://login.microsoftonline.us",
        },
        secret=json.dumps(AZ_CRED).encode(),
        fetch=Fake(azure_service),
        now=Clock(),
    )
    k.wrap(KEY, CTX)
    assert k._fetch.calls[0]["url"].startswith("https://login.microsoftonline.us/")
    assert k._fetch.calls[1]["url"].startswith(f"{AZ_KEY}/0123456789abcdef/wrapkey")


def test_gcp_request_shapes_and_the_signed_assertion():
    k = gcp()
    k.wrap(KEY, CTX)
    tok, enc = k._fetch.calls
    assert tok["url"] == "https://oauth2.googleapis.com/token"  # the file's token_uri is ignored
    assert tok["hosts"] == ("oauth2.googleapis.com",)
    form = {k_: v[0] for k_, v in parse_qs(tok["body"].decode()).items()}
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    claims = jwt.decode(
        form["assertion"],
        _RSA.public_key(),
        algorithms=["RS256"],
        audience="https://oauth2.googleapis.com/token",
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["iss"] == GCP_CRED["client_email"]
    assert claims["scope"] == "https://www.googleapis.com/auth/cloudkms"
    assert claims["exp"] - claims["iat"] == 3600 and claims["iat"] == int(T0.timestamp())
    assert enc["url"] == f"https://cloudkms.googleapis.com/v1/{GCP_KEY}:encrypt"
    assert enc["headers"]["Authorization"] == "Bearer GCP-ACCESS-TOKEN"
    assert json.loads(enc["body"]) == {
        "plaintext": base64.b64encode(KEY).decode(),
        "additionalAuthenticatedData": base64.b64encode(CTX).decode(),
    }
    k.unwrap(k.wrap(KEY, CTX), CTX)
    assert k._fetch.calls[-1]["url"].endswith(f"{GCP_KEY}:decrypt")
    assert k.ref() == GCP_KEY


@pytest.mark.parametrize("make", [azure, gcp])
def test_a_token_is_cached_until_60_seconds_before_it_expires(make):
    clock = Clock()
    k = make(clock=clock)
    for _ in range(3):
        k.wrap(KEY, CTX)
    assert sum("token" in c["url"] for c in k._fetch.calls) == 1
    life = 3599 if make is azure else 3600
    clock.t = T0 + timedelta(seconds=life - 61)
    k.wrap(KEY, CTX)
    assert sum("token" in c["url"] for c in k._fetch.calls) == 1
    clock.t = T0 + timedelta(seconds=life - 59)
    k.wrap(KEY, CTX)
    assert sum("token" in c["url"] for c in k._fetch.calls) == 2


@pytest.mark.parametrize("make", [azure, gcp])
@pytest.mark.parametrize(
    "status, code",
    [(400, "kms_denied"), (401, "kms_denied"), (429, "kms_unreachable"), (503, "kms_unreachable")],
)
def test_a_refused_sign_in_is_kms_denied(make, status, code):
    def reply(call):
        return (
            (status, {"error": "invalid_client", "error_description": "LEAK SECRET"})
            if "token" in call["url"]
            else (200, {})
        )

    with pytest.raises(kms.KmsError) as e:
        make(reply).wrap(KEY, CTX)
    assert e.value.code == code and "LEAK" not in str(e.value)


@pytest.mark.parametrize("make, svc", [(azure, azure_service), (gcp, gcp_service)])
@pytest.mark.parametrize(
    "status, code",
    [
        (401, "kms_denied"),
        (403, "kms_denied"),
        (404, "kms_rejected"),
        (429, "kms_unreachable"),
        (500, "kms_unreachable"),
    ],
)
def test_service_status_to_reason_word(make, svc, status, code):
    def reply(call):
        return svc(call) if "token" in call["url"] else (status, {"error": "x"})

    with pytest.raises(kms.KmsError) as e:
        make(reply).wrap(KEY, CTX)
    assert e.value.code == code


@pytest.mark.parametrize("make", [azure, gcp])
def test_a_strange_token_or_answer_is_kms_bad_reply(make):
    svc = azure_service if make is azure else gcp_service
    for bad in (
        {"access_token": "t"},
        {"access_token": 5, "expires_in": 5},
        {"access_token": "t", "expires_in": -1},
        {"access_token": "t y", "expires_in": 9},
    ):
        with pytest.raises(kms.KmsError) as e:
            make(lambda c, bad=bad: (200, bad) if "token" in c["url"] else svc(c)).wrap(KEY, CTX)
        assert e.value.code == "kms_bad_reply"
    for bad in ({}, {"value": 7, "ciphertext": 7}, {"value": "!!", "ciphertext": "!!"}):
        with pytest.raises(kms.KmsError) as e:
            make(lambda c, bad=bad: svc(c) if "token" in c["url"] else (200, bad)).wrap(KEY, CTX)
        assert e.value.code == "kms_bad_reply"


def test_azure_refuses_an_answer_whose_hash_prefix_is_short():
    k = azure(
        lambda c: (
            azure_service(c)
            if "token" in c["url"]
            else (200, {"value": base64.urlsafe_b64encode(b"short").decode().rstrip("=")})
        )
    )
    with pytest.raises(kms.KmsError) as e:
        k.unwrap(b"x", CTX)
    assert e.value.code == "kms_rejected"


@pytest.mark.parametrize("make", [azure, gcp])
def test_zero_egress_names_the_host_for_the_token_host_too(make):
    seen = []

    def fetch(url, **kw):
        seen.append(kw["hosts"])
        raise egress.EgressError("zero_egress")

    k = make()
    k._fetch = fetch
    with pytest.raises(kms.KmsError) as e:
        k.wrap(KEY, CTX)
    host = seen[0][0]
    assert e.value.code == "kms_public_host" and host in str(e.value)
    assert host in ("login.microsoftonline.com", "oauth2.googleapis.com")


@pytest.mark.parametrize(
    "cls, cfg",
    [
        (kms.Azure, {"provider": "azure", "key": "https://v.vault.azure.net/secrets/x"}),
        (kms.Azure, {"provider": "azure", "key": "http://v.vault.azure.net/keys/x"}),
        (kms.Azure, {"provider": "azure", "key": AZ_KEY, "authority": "http://login.local"}),
        (kms.Gcp, {"provider": "gcp", "key": "projects/p/locations/l/keyRings/r"}),
        (kms.Gcp, {"provider": "gcp", "key": GCP_KEY, "endpoint": "http://kms.local"}),
        (kms.Gcp, {"provider": "gcp", "key": GCP_KEY, "token_endpoint": "http://t.local"}),
    ],
)
def test_a_bad_azure_or_gcp_config_is_kms_config(cls, cfg):
    with pytest.raises(kms.KmsError) as e:
        cls(
            cfg=cfg,
            secret=json.dumps(AZ_CRED if cls is kms.Azure else GCP_CRED).encode(),
            fetch=Fake(azure_service),
            now=Clock(),
        ).wrap(KEY, CTX)
    assert e.value.code == "kms_config"


@pytest.mark.parametrize(
    "cls, key, secret",
    [
        (kms.Azure, AZ_KEY, b"nope"),
        (kms.Azure, AZ_KEY, b'{"tenant_id": "t"}'),
        (kms.Azure, AZ_KEY, json.dumps({**AZ_CRED, "tenant_id": "../x"}).encode()),
        (kms.Gcp, GCP_KEY, b"nope"),
        (kms.Gcp, GCP_KEY, b'{"client_email": "a"}'),
        (kms.Gcp, GCP_KEY, json.dumps({**GCP_CRED, "private_key": "-----BEGIN X-----"}).encode()),
    ],
)
def test_a_bad_azure_or_gcp_credential(cls, key, secret):
    with pytest.raises(kms.KmsError) as e:
        cls(
            cfg={"provider": cls.provider, "key": key},
            secret=secret,
            fetch=Fake(azure_service),
            now=Clock(),
        ).wrap(KEY, CTX)
    assert e.value.code == "kms_bad_credential"


def test_azure_and_gcp_entry_points_exist():
    eps = {e.name: e.value for e in metadata.entry_points(group="keepfold.kms")}
    assert eps["azure"] == "keepfold_business.kms:Azure" and eps["gcp"] == (
        "keepfold_business.kms:Gcp"
    )


def test_no_azure_or_gcp_credential_appears_in_any_error_or_log(caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    leak = json.dumps({"error": AZ_CRED["client_secret"], "access_token": "GCP-ACCESS-TOKEN"})
    cases = [
        lambda: azure(lambda c: (401, leak)).wrap(KEY, CTX),
        lambda: azure(lambda c: (200, leak.encode())).wrap(KEY, CTX),
        lambda: azure(lambda c: azure_service(c) if "token" in c["url"] else (403, leak)).unwrap(
            b"x", CTX
        ),
        lambda: azure(secret={**AZ_CRED, "client_id": 5}).wrap(KEY, CTX),
        lambda: gcp(lambda c: (400, leak)).wrap(KEY, CTX),
        lambda: gcp(lambda c: gcp_service(c) if "token" in c["url"] else (403, leak)).unwrap(
            b"x", CTX
        ),
        lambda: gcp(
            lambda c: gcp_service(c) if "token" in c["url"] else (200, leak.encode())
        ).unwrap(b"x", CTX),
        lambda: gcp(secret={**GCP_CRED, "private_key": GCP_CRED["private_key"][:-60]}).wrap(
            KEY, CTX
        ),
    ]
    for case in cases:
        with pytest.raises(kms.KmsError) as e:
            case()
        seen += [str(e.value), repr(e.value), e.value.code]
    blob = "\n".join(seen + [r.getMessage() for r in caplog.records])
    assert not caplog.records
    for secret in SECRETS:
        assert secret not in blob
    k = gcp()
    k.wrap(KEY, CTX)
    assert not [r for r in caplog.records]
