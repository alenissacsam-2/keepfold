"""Sign-in through the firm's SAML 2.0 identity provider (Entra ID, Okta, Google Workspace,
Keycloak), as safely as the OIDC path (oidc.py). Our own thin service provider on top of `signxml`
(signature checks) and `lxml` (parsing); no pysaml2, no python3-saml.

A provider is one `saml:` entry in team.yaml (config.py checks it):

    saml:
      - id: firm                         # 1-40 letters, digits, - or _; the `p` of the sign-in URLs
        name: Firm sign-in               # optional, shown on the sign-in page
        entity_id: https://sts.firm.example/adfs/services/trust   # the IdP's, exactly its Issuer
        sso_url: https://sts.firm.example/adfs/ls/               # the IdP's HTTP-Redirect endpoint
        cert_file: server/saml-firm.pem  # the IdP's signing certificate (PEM, inside the team root)
        email_attribute: http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress
        groups_attribute: http://schemas.microsoft.com/ws/2008/06/identity/claims/groups
        domains: [firm.example]          # optional: emails allowed at first bind
        email_trusted: true              # the IdP's email attribute counts as verified

**Flow.** SP-initiated only. `start` sends an AuthnRequest by HTTP-Redirect and keeps its id in
`saml_pending` (provider, next page, a hash of a browser cookie, 10 minutes, used once). The IdP
posts the Response to the ACS URL; `finish` takes the pending row by the Response's `InResponseTo`
(so an unsolicited, IdP-initiated Response finds nothing and is refused), then checks it. The ACS
POST is cross-site: a SameSite=Lax cookie is not sent with it, so web_auth sets the browser cookie
`SameSite=None; Secure; HttpOnly` on the start redirect and `finish` needs it (no login CSRF: a
Response meant for another browser's request is refused).

**What is trusted.** The XML is parsed with entities, DTDs and the network off. The signature is
checked by signxml against the one configured certificate only; the KeyInfo in the message is
never trusted. Everything that decides who signs in (Issuer, NameID, attributes, Audience,
times) is read from `signed_xml`, the element signxml returns as signed, never from the original
tree. The original tree is only checked for shape (one Assertion, no stray Signature, no
duplicate ID, no comment, no EncryptedAssertion) so no signature-wrapping shape gets through.
The Assertion itself must be signed (a signed Response around an unsigned Assertion is refused);
a Response signature, if there is one, must verify too. SHA-1 is refused.

Binding is `oidc.bind` (issuer = the IdP's entity id, sub = the NameID): see oidc.py. Nobody is
created by a sign-in."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import time
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from cryptography import x509
from lxml import etree
from signxml import DigestAlgorithm, SignatureConfiguration, SignatureMethod, XMLVerifier

from keepfold_business.config import TeamConfig
from keepfold_business.store import Store

SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
DS = "http://www.w3.org/2000/09/xmldsig#"
MD = "urn:oasis:names:tc:SAML:2.0:metadata"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
TRANSIENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:transient"
PERSISTENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"
UNSPECIFIED = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"
POST_BINDING = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
OVERAGE = "http://schemas.microsoft.com/claims/groups.link"  # Entra: the list was too long

PENDING_SECONDS = 600
SKEW = 120  # seconds of clock skew allowed on Conditions
MAX_BYTES = 512 * 1024  # a decoded Response larger than this is refused
SIGNATURE_METHODS = frozenset(
    getattr(SignatureMethod, n)
    for n in (
        "RSA_SHA256",
        "RSA_SHA384",
        "RSA_SHA512",
        "ECDSA_SHA256",
        "ECDSA_SHA384",
        "ECDSA_SHA512",
    )
)
DIGEST_ALGORITHMS = frozenset(
    (DigestAlgorithm.SHA256, DigestAlgorithm.SHA384, DigestAlgorithm.SHA512)
)  # never SHA-1 (nor SHA-224)


def _qname(ns: str, name: str) -> str:
    """The `{namespace}name` form lxml uses for a tag."""
    return f"{{{ns}}}{name}"


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        collect_ids=False,
    )


class SamlError(Exception):
    """A sign-in through a SAML provider failed; the text is a reason word, never XML or a name."""


@dataclass(frozen=True)
class Provider:
    """One `saml:` entry of team.yaml."""

    id: str
    name: str
    entity_id: str  # the IdP's: the Issuer, and the `issuer` of the identity this binds
    sso_url: str
    cert_file: str
    email_attribute: str = ""
    groups_attribute: str = ""
    domains: tuple[str, ...] = ()
    email_trusted: bool = False


@dataclass(frozen=True)
class Identity:
    """What a verified Response says about the person (all of it read from the signed element)."""

    provider: Provider
    name_id: str
    email: str | None
    groups: list[str] | None  # the groups_attribute's values; None: not set, or not in the response
    overage: bool  # the IdP says the group list was too long to send (Entra)
    next: str
    assertion_id: str


def providers(cfg: TeamConfig) -> list[Provider]:
    """The SAML providers of team.yaml."""
    return [
        Provider(
            e["id"],
            str(e.get("name") or e["id"]),
            e["entity_id"],
            e["sso_url"],
            e["cert_file"],
            e.get("email_attribute") or "",
            e.get("groups_attribute") or "",
            tuple(str(d).lower() for d in e.get("domains") or ()),
            e.get("email_trusted") is True,
        )
        for e in cfg.saml
    ]


def provider(cfg: TeamConfig, pid: str) -> Provider:
    """The provider with id `pid`; SamlError("unknown_provider") when there is none."""
    for p in providers(cfg):
        if p.id == pid:
            return p
    raise SamlError("unknown_provider")


def sp_entity_id(host: str, p: Provider) -> str:
    """Our service provider entity id for a provider on this host: the Audience the IdP must
    name."""
    return f"https://{host}/auth/saml/metadata?p={quote(p.id, safe='')}"


def acs_url(host: str) -> str:
    """Our assertion consumer service URL: where the IdP posts the Response."""
    return f"https://{host}/auth/saml/acs"


def _stamp(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---- the request ---------------------------------------------------------------------------------


def start(
    st: Store, cfg: TeamConfig, pid: str, host: str, next_: str, *, now: float | None = None
) -> tuple[str, str]:
    """(the IdP's HTTP-Redirect URL with the AuthnRequest, the browser cookie value). The request
    id is kept for PENDING_SECONDS and used once. The request is not signed (no SP key in 1.0;
    the metadata says so)."""
    p = provider(cfg, pid)
    t = time.time() if now is None else now
    rid = "_" + secrets.token_hex(20)  # an xs:ID may not start with a digit
    browser = secrets.token_urlsafe(32)
    attrs = {
        "ID": rid,
        "Version": "2.0",
        "IssueInstant": _stamp(t),
        "Destination": p.sso_url,
        "ProtocolBinding": POST_BINDING,
        "AssertionConsumerServiceURL": acs_url(host),
    }
    root = etree.Element(_qname(SAMLP, "AuthnRequest"), attrs, nsmap={"samlp": SAMLP, "saml": SAML})
    etree.SubElement(root, _qname(SAML, "Issuer")).text = sp_entity_id(host, p)
    etree.SubElement(root, _qname(SAMLP, "NameIDPolicy"), AllowCreate="false")
    z = zlib.compressobj(9, zlib.DEFLATED, -15)  # raw deflate, as the Redirect binding says
    packed = z.compress(etree.tostring(root, encoding="utf-8")) + z.flush()
    if not st.saml_pending_add(rid, p.id, next_, _h(browser), _stamp(t + PENDING_SECONDS)):
        raise SamlError("busy")
    sep = "&" if "?" in p.sso_url else "?"
    return p.sso_url + sep + urlencode({"SAMLRequest": base64.b64encode(packed).decode()}), browser


def metadata(host: str, p: Provider) -> bytes:
    """Our SP metadata for one provider: entity id, ACS URL, NameID formats; no signing key."""
    root = etree.Element(
        _qname(MD, "EntityDescriptor"), nsmap={"md": MD}, entityID=sp_entity_id(host, p)
    )
    sp = etree.SubElement(
        root,
        _qname(MD, "SPSSODescriptor"),
        AuthnRequestsSigned="false",
        WantAssertionsSigned="true",
        protocolSupportEnumeration=SAMLP,
    )
    for fmt in (PERSISTENT, UNSPECIFIED):
        etree.SubElement(sp, _qname(MD, "NameIDFormat")).text = fmt
    etree.SubElement(
        sp,
        _qname(MD, "AssertionConsumerService"),
        Binding=POST_BINDING,
        Location=acs_url(host),
        index="0",
        isDefault="true",
    )
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


# ---- parsing and shape ---------------------------------------------------------------------------


def parse(xml: bytes) -> etree._Element:
    """The document's root; SamlError for anything that is not plain XML: a DOCTYPE or an entity
    (billion laughs, XXE), an encoding lxml cannot read, too much text. Nothing is fetched."""
    if len(xml) > MAX_BYTES:
        raise SamlError("too_large")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:  # the cheap refusal; the checks below catch
        raise SamlError("dtd")  # the same thing in an encoding this line cannot read (UTF-16)
    try:
        root = etree.fromstring(xml, parser=_parser())
    except etree.XMLSyntaxError, ValueError:
        raise SamlError("bad_xml") from None
    info = root.getroottree().docinfo
    if info.doctype or info.internalDTD is not None or info.externalDTD is not None:
        raise SamlError("dtd")
    for _ in root.iter(etree.Entity):
        raise SamlError("entity")
    return root


def shape(root: etree._Element) -> etree._Element:
    """The one Assertion of a Response, after the checks that need no signature: a Response root,
    exactly one Assertion and it a direct child (so no moved, cloned or wrapped copy), no
    EncryptedAssertion, no comment or processing instruction inside the Assertion, no
    Signature but the Assertion's own and the Response's, no ID used twice."""
    a = _only_assertion(root)
    _check_unique_ids(root)
    _check_signature_places(root, a)
    return a


def _only_assertion(root: etree._Element) -> etree._Element:
    """The Response's single plain Assertion, a direct child of the root."""
    if root.tag != _qname(SAMLP, "Response") or root.get("Version") != "2.0" or not root.get("ID"):
        raise SamlError("not_a_response")
    # (`any()` over elements would miss an empty one: an element with no children is falsy)
    if next(root.iter(_qname(SAML, "EncryptedAssertion")), None) is not None:
        raise SamlError("encrypted_assertion")  # not in 1.0
    found = list(root.iter(_qname(SAML, "Assertion")))
    if len(found) != 1:
        raise SamlError("assertion_count")
    a = found[0]
    if a.getparent() is not root or not a.get("ID") or a.get("Version") != "2.0":
        raise SamlError("assertion_place")
    for el in a.iter():
        if not isinstance(el.tag, str):  # a comment or processing instruction
            raise SamlError("comment")
    return a


def _check_unique_ids(root: etree._Element) -> None:
    """No `ID`, `Id` or `id` value is used twice in the document (an ID-confusion wrapping)."""
    seen: set[str] = set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for k in ("ID", "Id", "id"):
            v = el.get(k)
            if v is not None:
                if v in seen:
                    raise SamlError("duplicate_id")
                seen.add(v)


def _check_signature_places(root: etree._Element, assertion: etree._Element) -> None:
    """The Assertion carries its own Signature; the only other one allowed is the Response's."""
    sigs = list(root.iter(_qname(DS, "Signature")))
    own = [s for s in sigs if s.getparent() is assertion]
    top = [s for s in sigs if s.getparent() is root]
    if len(own) != 1:
        raise SamlError("unsigned_assertion")
    if len(own) + len(top) != len(sigs) or len(top) > 1:
        raise SamlError("stray_signature")


def _verify(
    root: etree._Element, where: str, cert: x509.Certificate, tag: str, want_id: str
) -> etree._Element:
    """The element signed by the Signature at `where` (an XPath prefix under the root), checked
    against `cert` alone; SamlError unless that element is the `tag` with ID `want_id`."""
    config = SignatureConfiguration(
        require_x509=True,
        location=where,
        expect_references=1,
        signature_methods=SIGNATURE_METHODS,
        digest_algorithms=DIGEST_ALGORITHMS,
    )
    try:
        got = XMLVerifier().verify(root, x509_cert=cert, expect_config=config, parser=_parser())
    except Exception:  # noqa: BLE001  (signxml, lxml and base64 raise many types: all mean no)
        raise SamlError("bad_signature") from None
    signed = got.signed_xml
    if signed is None or signed.tag != tag or signed.get("ID") != want_id:
        raise SamlError("wrong_signed_element")
    return signed


def _cert(root: Path, p: Provider) -> x509.Certificate:
    base = Path(root).resolve()
    path = (base / p.cert_file).resolve()
    try:
        if not path.is_relative_to(base) or path.stat().st_size > 64 * 1024:
            raise SamlError("cert")
        certs = x509.load_pem_x509_certificates(path.read_bytes())
    except OSError, ValueError:
        raise SamlError("cert") from None
    if len(certs) != 1:
        raise SamlError("cert")  # one key is trusted, not a list
    return certs[0]


# ---- reading the signed element ------------------------------------------------------------------


def _text(el: etree._Element) -> str:
    """The full text of an element that holds only text (never a comment or a child)."""
    if len(el) or el.text is None:
        raise SamlError("bad_text")
    return el.text


def _time(value: str | None) -> float:
    try:
        d = datetime.fromisoformat(value or "")
    except ValueError:
        raise SamlError("bad_time") from None
    if d.tzinfo is None:
        raise SamlError("bad_time")
    return d.timestamp()


def _one(parent: etree._Element, ns: str, name: str) -> etree._Element:
    found = parent.findall(_qname(ns, name))
    if len(found) != 1:
        raise SamlError(f"bad_{name.lower()}")
    return found[0]


CONDITION_TAGS = (
    _qname(SAML, "AudienceRestriction"),
    _qname(SAML, "OneTimeUse"),
    _qname(SAML, "ProxyRestriction"),
)  # the Conditions an Assertion may carry; any other cannot be met


def _identity(
    signed: etree._Element, p: Provider, t: float, *, rid: str, acs: str, sp_id: str
) -> tuple[str, list[float]]:
    """(the NameID, the times the assertion stays good until), after every check on the signed
    Assertion: Issuer, Audience, Conditions, the bearer confirmation (Recipient, InResponseTo,
    NotOnOrAfter), and a NameID that is not transient."""
    if _text(_one(signed, SAML, "Issuer")) != p.entity_id:
        raise SamlError("bad_issuer")
    limit = _check_conditions(_one(signed, SAML, "Conditions"), sp_id, t)
    subject = _one(signed, SAML, "Subject")
    name_id = _name_id(_one(subject, SAML, "NameID"))
    good = _bearer_expiry(subject, rid=rid, acs=acs, t=t)
    return name_id, [good, limit]


def _check_conditions(cond: etree._Element, sp_id: str, t: float) -> float:
    """Check the Conditions (known kinds only, time window, our Audience); the NotOnOrAfter."""
    for child in cond:
        if child.tag not in CONDITION_TAGS:
            raise SamlError("bad_condition")  # an unknown condition cannot be met
    limit = _time(cond.get("NotOnOrAfter"))
    if cond.get("NotBefore") is not None and t < _time(cond.get("NotBefore")) - SKEW:
        raise SamlError("not_yet")
    if t >= limit + SKEW:
        raise SamlError("expired")
    restrictions = cond.findall(_qname(SAML, "AudienceRestriction"))
    if not restrictions or not all(
        sp_id in [_text(a) for a in r.findall(_qname(SAML, "Audience"))] for r in restrictions
    ):
        raise SamlError("bad_audience")
    return limit


def _name_id(name: etree._Element) -> str:
    """The NameID text: not transient, not empty, no padding, at most 256 characters, no control
    characters."""
    if name.get("Format") == TRANSIENT:
        raise SamlError("transient_nameid")
    name_id = _text(name)
    if (
        not name_id
        or name_id != name_id.strip()
        or len(name_id) > 256
        or any(ord(c) < 32 for c in name_id)
    ):
        raise SamlError("bad_nameid")
    return name_id


def _bearer_expiry(subject: etree._Element, *, rid: str, acs: str, t: float) -> float:
    """The NotOnOrAfter of the first bearer confirmation made for our ACS URL and request id,
    still good at `t`; SamlError("bad_confirmation") when there is none."""
    for sc in subject.findall(_qname(SAML, "SubjectConfirmation")):
        data = sc.findall(_qname(SAML, "SubjectConfirmationData"))
        if sc.get("Method") != BEARER or len(data) != 1:
            continue
        d = data[0]
        if (
            d.get("Recipient") == acs
            and d.get("InResponseTo") == rid
            and d.get("NotBefore") is None
            and t < _time(d.get("NotOnOrAfter"))
        ):
            return _time(d.get("NotOnOrAfter"))
    raise SamlError("bad_confirmation")


def _attribute(signed: etree._Element, name: str) -> list[str] | None:
    """The values of attribute `name` over all its Attribute elements; None when it is absent."""
    if not name:
        return None
    out: list[str] | None = None
    for a in signed.iterfind(f"{{{SAML}}}AttributeStatement/{{{SAML}}}Attribute"):
        if a.get("Name") == name:
            out = (out or []) + [
                v for v in (_text(x) for x in a.findall(_qname(SAML, "AttributeValue"))) if v
            ]
    return out


# ---- the response --------------------------------------------------------------------------------


def finish(
    root: Path,
    st: Store,
    cfg: TeamConfig,
    saml_response: str,
    cookie: str | None,
    *,
    host: str,
    now: float | None = None,
) -> Identity:
    """Check a posted `SAMLResponse` (base64) and return who it says; SamlError otherwise, and a
    request id is spent either way (it is used once, so a retry starts a new sign-in)."""
    t = time.time() if now is None else now
    tree = _parse_response(saml_response)
    rid, row = _take_pending(st, tree, cookie, t)
    p = provider(cfg, row["provider"])
    acs, sp_id = acs_url(host), sp_entity_id(host, p)
    _check_envelope(tree, p, acs)
    signed = _verified_assertion(root, tree, p)
    # from here on only `signed` is read: it alone is what the IdP's key vouches for
    name_id, until = _identity(signed, p, t, rid=rid, acs=acs, sp_id=sp_id)
    mail = _attribute(signed, p.email_attribute)
    groups = _attribute(signed, p.groups_attribute)
    overage = bool(p.groups_attribute) and _attribute(signed, OVERAGE) is not None
    key = _h(p.entity_id + "\0" + signed.get("ID"))
    if not st.saml_seen_add(key, _stamp(max(until) + SKEW), _stamp(t)):
        raise SamlError("replay")
    return Identity(
        p,
        name_id,
        mail[0] if mail and len(mail) == 1 else None,
        groups,
        overage,
        row["next"],
        signed.get("ID"),
    )


def _parse_response(saml_response: str) -> etree._Element:
    """The Response's root element from its base64 text."""
    try:
        xml = base64.b64decode(saml_response, validate=True)
    except binascii.Error, ValueError, TypeError:
        raise SamlError("bad_base64") from None
    return parse(xml)


def _take_pending(
    st: Store, tree: etree._Element, cookie: str | None, t: float
) -> tuple[str, dict]:
    """Spend the request the Response answers: (its id, the pending row). Refused when the
    Response is unsolicited, the request is unknown, expired or used, or the browser differs."""
    rid = tree.get("InResponseTo")
    if not rid or len(rid) > 128:  # an IdP-initiated Response has none: refused
        raise SamlError("unsolicited")
    row = st.saml_pending_take(rid, _stamp(t))
    if row is None:
        raise SamlError("no_pending")  # unknown, expired, or already used: a replay
    if not (
        isinstance(cookie, str)
        and cookie
        and hmac.compare_digest(_h(cookie).encode(), row["browser"].encode())
    ):
        raise SamlError("bad_browser")
    return rid, row


def _check_envelope(tree: etree._Element, p: Provider, acs: str) -> None:
    """The Response's own Destination, Issuer and Status (Success), before any signature work."""
    if tree.get("Destination") not in (None, acs):
        raise SamlError("bad_destination")
    if [_text(i) for i in tree.findall(_qname(SAML, "Issuer"))] not in ([], [p.entity_id]):
        raise SamlError("bad_issuer")  # the Response's own Issuer, if it has one
    status = _one(tree, SAMLP, "Status")
    if _one(status, SAMLP, "StatusCode").get("Value") != SUCCESS:
        raise SamlError("not_success")


def _verified_assertion(root: Path, tree: etree._Element, p: Provider) -> etree._Element:
    """The Assertion element the IdP's certificate vouches for: the shape checks, the Response's
    signature if it has one, then the Assertion's own."""
    assertion = shape(tree)
    cert = _cert(root, p)
    if tree.find(_qname(DS, "Signature")) is not None:  # a direct child: shape allowed no other
        _verify(tree, "./", cert, _qname(SAMLP, "Response"), tree.get("ID"))
    return _verify(
        tree, f"./{{{SAML}}}Assertion/", cert, _qname(SAML, "Assertion"), assertion.get("ID")
    )


def sync_groups(root: Path, st: Store, who: Identity, user_id: str) -> None:
    """After `oidc.bind`: set the person's memberships from the provider's `groups_attribute`, if
    it names one, through the same path OIDC uses (groups.sync). An absent attribute or an
    overage leaves memberships as they are. Never raises."""
    p = who.provider
    if p.groups_attribute:
        from keepfold_business import groups  # lazy: groups imports the store and audit only

        claims = (
            {"hasgroups": True}
            if who.overage
            else {}
            if who.groups is None
            else {p.groups_attribute: who.groups}
        )
        groups.sync(root, st, p.entity_id, p.groups_attribute, user_id=user_id, claims=claims)
