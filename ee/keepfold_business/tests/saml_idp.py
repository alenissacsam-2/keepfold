"""The in-suite SAML identity provider (R21): a self-signed certificate made with `cryptography`,
assertions signed with signxml's `XMLSigner`, and every attack shape a Response can take. No
socket: the "browser" is the test, and it carries the AuthnRequest and the Response by hand.

    idp = saml_idp.Idp()
    idp.write_cert(team_root, "server/saml.pem")      # the one key the server trusts
    cfg = TeamConfig(saml=(idp.entry(),))
    # GET /auth/saml/start?p=firm -> 302 to idp.sso_url?SAMLRequest=...
    rid = idp.request_id(location)
    body = idp.post_body(idp.response(rid, name_id="ann-1", email="ann@firm.test"))
    # POST /auth/saml/acs with that body

`response` takes `assertion=dict(...)` (the Assertion's fields) and `sign=` (what to sign);
`xsw(n, rid)` builds the eight signature-wrapping shapes; `sha1=` signs with SHA-1."""

from __future__ import annotations

import base64
import copy
import datetime as dt
import functools
import secrets
import time
import zlib
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLSigner

SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
DS = "http://www.w3.org/2000/09/xmldsig#"
EXC = "http://www.w3.org/2001/10/xml-exc-c14n#"
EXC_COMMENTS = "http://www.w3.org/2001/10/xml-exc-c14n#WithComments"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
PERSISTENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"
TRANSIENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:transient"
EMAIL_ATTR = "urn:test:email"
GROUPS_ATTR = "urn:test:groups"
HOST = "team.test"
ACS = f"https://{HOST}/auth/saml/acs"
EVIL = "admin@firm.test"


def q(ns: str, name: str) -> str:
    return f"{{{ns}}}{name}"


class Keys:
    def __init__(
        self, cn: str, *, ec_key: bool = False, valid_days: int = 365, start_days: int = -1
    ):
        self.key = (
            ec.generate_private_key(ec.SECP256R1())
            if ec_key
            else rsa.generate_private_key(public_exponent=65537, key_size=2048)
        )
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        now = dt.datetime.now(dt.UTC)
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now + dt.timedelta(days=start_days))
            .not_valid_after(now + dt.timedelta(days=start_days + valid_days))
            .sign(self.key, hashes.SHA256())
        )
        self.key_pem = self.key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        self.cert_pem = self.cert.public_bytes(serialization.Encoding.PEM).decode()


@functools.cache
def keys(name: str) -> Keys:
    """A key pair per name, made once per test process (RSA generation is the slow part)."""
    if name == "expired":
        return Keys("expired", valid_days=10, start_days=-400)
    return Keys(name, ec_key=(name == "ec"))


def _sub(parent, ns, name, text=None, **attrib):
    el = etree.SubElement(parent, q(ns, name), attrib)
    if text is not None:
        el.text = text
    return el


def _when(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class sha1_signer(XMLSigner):  # noqa: N801  (signxml refuses SHA-1 on its own: lift that, to attack)
    def check_deprecated_methods(self):
        pass


class Idp:
    def __init__(self, entity_id: str = "https://idp.test/saml", key: str = "idp"):
        self.entity_id, self.sso_url = entity_id, "https://idp.test/sso"
        self.keys = keys(key)
        self.sp_entity = f"https://{HOST}/auth/saml/metadata?p=firm"

    # ---- setup -------------------------------------------------------------------------------

    def write_cert(self, root: Path, rel: str = "server/saml-idp.pem", keys_: Keys | None = None):
        (Path(root) / rel).parent.mkdir(parents=True, exist_ok=True)
        (Path(root) / rel).write_text((keys_ or self.keys).cert_pem, encoding="ascii")
        return rel

    def entry(self, **over) -> dict:
        return {
            "id": "firm",
            "name": "Firm",
            "entity_id": self.entity_id,
            "sso_url": self.sso_url,
            "cert_file": "server/saml-idp.pem",
            "email_attribute": EMAIL_ATTR,
            "email_trusted": True,
            **over,
        }

    # ---- what the browser carries to the IdP -------------------------------------------------

    def request(self, location: str) -> etree._Element:
        """The AuthnRequest in the Redirect URL the server sent (HTTP-Redirect binding)."""
        u = urlsplit(location)
        assert f"{u.scheme}://{u.netloc}{u.path}" == self.sso_url, location
        packed = base64.b64decode(parse_qs(u.query)["SAMLRequest"][0])
        return etree.fromstring(zlib.decompress(packed, -15))

    def request_id(self, location: str) -> str:
        return self.request(location).get("ID")

    # ---- assertions and responses ------------------------------------------------------------

    def assertion(
        self,
        rid: str,
        *,
        now: float | None = None,
        sign: bool = True,
        signer_keys: Keys | None = None,
        name_id: str = "ann-1",
        name_format: str | None = PERSISTENT,
        email: str | None = "ann@firm.test",
        groups: list[str] | None = None,
        issuer: str | None = None,
        audience: str | list[str] | None = None,
        recipient: str = ACS,
        scd_irt: str | None = None,
        scd_noa: float | None = None,
        cond: bool = True,
        cond_nb: float | None = None,
        cond_noa: float | None = None,
        extra_condition: bool = False,
        aid: str | None = None,
        sig_alg: str = "rsa-sha256",
        digest: str = "sha256",
        c14n: str = EXC,
        sha1: str | None = None,
        attributes: dict | None = None,
        mutate=None,
    ) -> etree._Element:
        """One Assertion, signed (enveloped, after the Issuer) unless `sign=False`. `mutate(el)`
        edits it before signing; the other arguments are the fields a check reads."""
        t = time.time() if now is None else now
        k = signer_keys or self.keys
        a = etree.Element(
            q(SAML, "Assertion"),
            nsmap={"saml": SAML},
            ID=aid or "_" + secrets.token_hex(16),
            Version="2.0",
            IssueInstant=_when(t),
        )
        _sub(a, SAML, "Issuer", issuer or self.entity_id)
        if sign:
            etree.SubElement(a, q(DS, "Signature"), Id="placeholder", nsmap={"ds": DS})
        subj = _sub(a, SAML, "Subject")
        fmt = {"Format": name_format} if name_format else {}
        _sub(subj, SAML, "NameID", name_id, **fmt)
        sc = _sub(subj, SAML, "SubjectConfirmation", Method=BEARER)
        _sub(
            sc,
            SAML,
            "SubjectConfirmationData",
            Recipient=recipient,
            InResponseTo=rid if scd_irt is None else scd_irt,
            NotOnOrAfter=_when(t + 300 if scd_noa is None else scd_noa),
        )
        if cond:
            c = _sub(
                a,
                SAML,
                "Conditions",
                NotBefore=_when(t - 5 if cond_nb is None else cond_nb),
                NotOnOrAfter=_when(t + 300 if cond_noa is None else cond_noa),
            )
            auds = (
                [self.sp_entity]
                if audience is None
                else ([audience] if isinstance(audience, str) else audience)
            )
            ar = _sub(c, SAML, "AudienceRestriction")
            for x in auds:
                _sub(ar, SAML, "Audience", x)
            if extra_condition:
                _sub(c, SAML, "ProxyRestriction").tag = q(SAML, "Condition")
        st = _sub(a, SAML, "AuthnStatement", AuthnInstant=_when(t))
        _sub(
            _sub(st, SAML, "AuthnContext"),
            SAML,
            "AuthnContextClassRef",
            "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport",
        )
        attrs = dict(attributes or {})
        if email is not None:
            attrs.setdefault(EMAIL_ATTR, [email])
        if groups is not None:
            attrs.setdefault(GROUPS_ATTR, groups)
        if attrs:
            stmt = _sub(a, SAML, "AttributeStatement")
            for name, values in attrs.items():
                at = _sub(stmt, SAML, "Attribute", Name=name)
                for v in values:
                    _sub(at, SAML, "AttributeValue", v)
        if mutate:
            mutate(a)
        if not sign:
            return a
        if isinstance(k.key, ec.EllipticCurvePrivateKey):
            sig_alg = "ecdsa-sha256"
        # sha1: "sig", "digest" or "both" makes that part SHA-1 (signxml needs the subclass)
        make = sha1_signer if sha1 else XMLSigner
        signer = make(
            signature_algorithm="rsa-sha1" if sha1 in ("sig", "both") else sig_alg,
            digest_algorithm="sha1" if sha1 in ("digest", "both") else digest,
            c14n_algorithm=c14n,
        )
        return signer.sign(a, key=k.key_pem, cert=k.cert_pem)

    def response(
        self,
        rid: str | None,
        assertion: etree._Element | list | None = None,
        *,
        now: float | None = None,
        sign: bool = False,
        response_keys: Keys | None = None,
        destination: str | None = ACS,
        status: str = SUCCESS,
        response_issuer: str | None = None,
        irt_attr: bool = True,
        mutate=None,
        **assertion_args,
    ) -> etree._Element:
        """A Response (unsigned unless `sign=True`) around `assertion`, or a signed one made with
        `assertion_args`. `rid=None` is an unsolicited (IdP-initiated) Response."""
        t = time.time() if now is None else now
        if assertion is None:
            assertion = self.assertion(rid or "_unsolicited", now=t, **assertion_args)
        attrs = {"ID": "_" + secrets.token_hex(16), "Version": "2.0", "IssueInstant": _when(t)}
        if destination is not None:
            attrs["Destination"] = destination
        if rid and irt_attr:
            attrs["InResponseTo"] = rid
        r = etree.Element(q(SAMLP, "Response"), attrs, nsmap={"samlp": SAMLP, "saml": SAML})
        _sub(r, SAML, "Issuer", response_issuer or self.entity_id)
        if sign:
            etree.SubElement(r, q(DS, "Signature"), Id="placeholder", nsmap={"ds": DS})
        _sub(_sub(r, SAMLP, "Status"), SAMLP, "StatusCode", Value=status)
        for a in assertion if isinstance(assertion, list) else [assertion]:
            r.append(a)
        if mutate:
            mutate(r)
        if sign:
            k = response_keys or self.keys
            r = XMLSigner(c14n_algorithm=EXC).sign(r, key=k.key_pem, cert=k.cert_pem)
        return r

    def post_body(self, response: etree._Element | bytes, **fields) -> str:
        raw = response if isinstance(response, bytes) else etree.tostring(response)
        return (
            "SAMLResponse="
            + quote(base64.b64encode(raw).decode(), safe="")
            + "".join(f"&{k}={quote(v, safe='')}" for k, v in fields.items())
        )

    # ---- signature wrapping (XSW1 to XSW8) ---------------------------------------------------

    def xsw(self, n: int, rid: str, now: float | None = None) -> etree._Element:
        """Response shape XSW`n`: a legitimate signed element for ann is kept, moved, cloned or
        wrapped, and an unsigned Assertion for the admin sits where a careless reader looks.
        1 and 2 start from a signed Response, 3 to 8 from a signed Assertion."""
        evil = self.assertion(rid, now=now, sign=False, name_id=EVIL, email=EVIL)
        if n in (1, 2):  # a signed Response whose Assertion is not signed
            good = self.response(rid, self.assertion(rid, now=now, sign=False), now=now, sign=True)
            sig = good.find(q(DS, "Signature"))
            outer = etree.Element(good.tag, dict(good.attrib), nsmap=good.nsmap)
            for tag in (q(SAML, "Issuer"), q(SAMLP, "Status")):  # gets past the early checks
                outer.append(copy.deepcopy(good.find(tag)))
            if n == 1:  # the evil clone comes first, the signed original rides inside it
                outer.append(evil)
                outer.append(good)
            else:  # the signature detached from its Response, a copy of the evil one above it
                outer.append(copy.deepcopy(sig))
                outer.append(evil)
                outer.append(good)
            return outer
        good = self.assertion(rid, now=now)
        sig = good.find(q(DS, "Signature"))
        resp = self.response(rid, good, now=now)
        if n == 3:  # the evil Assertion before the signed one
            resp.insert(list(resp).index(good), evil)
        elif n == 4:  # the signed Assertion inside the evil one
            resp.remove(good)
            evil.append(good)
            resp.append(evil)
        elif n == 5:  # the evil Assertion carries a copy of the signature; the original moves
            resp.remove(good)
            evil.append(copy.deepcopy(sig))
            resp.append(evil)
            resp.append(good)
        elif n == 6:  # the signed Assertion inside the evil one's copy of the Signature
            resp.remove(good)
            holder = etree.SubElement(evil, q(DS, "Object"), nsmap={"ds": DS})
            holder.append(good)
            resp.append(evil)
        elif n == 7:  # the signed Assertion hidden in Extensions, the evil one in its place
            resp.remove(good)
            ext = etree.Element(q(SAMLP, "Extensions"))
            ext.append(good)
            resp.insert(1, ext)
            resp.append(evil)
        elif n == 8:  # the signed Assertion inside the evil one's Signature Object
            resp.remove(good)
            evil_sig = etree.SubElement(evil, q(DS, "Signature"), nsmap={"ds": DS})
            etree.SubElement(evil_sig, q(DS, "Object")).append(good)
            resp.append(evil)
        else:
            raise ValueError(n)
        return resp
