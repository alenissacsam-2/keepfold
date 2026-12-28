"""SAML 2.0 sign-in against the in-suite IdP (saml_idp.py): the sign-in end to end through
the Starlette test client, and one test per attack in the verification list, each of which must
be refused: XML bombs and XXE, wrong or missing signatures, SHA-1, the XSW1 to XSW8 wrapping
shapes, every claim check, replay, comment injection in a NameID, an IdP-initiated Response.
No sockets: the server makes no outbound call at all, and a test proves it."""

from __future__ import annotations

import base64
import socket
import time
import zlib
from urllib.parse import parse_qs, urlsplit

import kit
import pytest
import saml_idp as sx
from keepfold_business import audit, egress, saml, web_auth
from keepfold_business import config as cfgmod
from keepfold_business.config import TeamConfig
from lxml import etree

CT = {"content-type": "application/x-www-form-urlencoded"}


def b64(x) -> str:
    return base64.b64encode(x if isinstance(x, bytes) else etree.tostring(x)).decode()


@pytest.fixture
def idp(team_root):
    i = sx.Idp()
    i.write_cert(team_root)
    return i


@pytest.fixture
def team_cfg(idp):
    return TeamConfig(hosts=(sx.HOST, "localhost"), saml=(idp.entry(),))


@pytest.fixture(autouse=True)
def _fresh_limiter(monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", web_auth.local_auth.Limiter())


class Rig:
    """Unit level: start a sign-in, hand a Response to `saml.finish`, with a clock we move."""

    def __init__(self, root, cfg, idp):
        self.root, self.cfg, self.idp, self.st = root, cfg, idp, kit.store(root)
        self.t0 = time.time()

    def begin(self, next_="/team/"):
        url, browser = saml.start(self.st, self.cfg, "firm", sx.HOST, next_, now=self.t0)
        return self.idp.request_id(url), browser

    def finish(self, resp, browser, at=0.0):
        return saml.finish(
            self.root, self.st, self.cfg, b64(resp), browser, host=sx.HOST, now=self.t0 + at
        )

    def go(self, at=0.0, **kw):
        """A full round trip with fields `kw` on the Response (and its Assertion)."""
        rid, browser = self.begin()
        return self.finish(self.idp.response(rid, now=self.t0, **kw), browser, at)

    def refused(self, why=None, at=0.0, **kw):
        with pytest.raises(saml.SamlError) as e:
            self.go(at, **kw)
        if why:
            assert str(e.value) == why
        return str(e.value)


@pytest.fixture
def rig(team_root, team_cfg, idp):
    return Rig(team_root, team_cfg, idp)


def test_the_test_idp_signs_a_member_in(rig):
    who = rig.go(groups=["eng"])
    assert (who.name_id, who.email, who.groups, who.next) == (
        "ann-1",
        "ann@firm.test",
        None,
        "/team/",
    )  # no groups_attribute set: groups unread
    assert who.provider.entity_id == rig.idp.entity_id and who.assertion_id.startswith("_")


# ---- the XML parser: entities, DTDs, the network -------------------------------------------------

BOMB = (
    b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
    b'<!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
    b'<!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">'
    b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
    b'<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol">&lol3;'
    b"</samlp:Response>"
)


def xxe(path) -> bytes:
    return (
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///'
        + str(path).encode()
        + b'">]><samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol">&x;'
        b"</samlp:Response>"
    )


def utf16(doc: bytes) -> bytes:  # the byte filter cannot read this: the parser checks must
    return doc.decode().encode("utf-16")


@pytest.mark.parametrize("doc", [BOMB, utf16(BOMB)], ids=["utf8", "utf16"])
def test_billion_laughs_is_refused(doc):
    with pytest.raises(saml.SamlError):
        saml.parse(doc)


@pytest.mark.parametrize("wrap", [bytes, utf16], ids=["utf8", "utf16"])
def test_xxe_is_refused_and_reads_no_file(tmp_path, wrap):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET-CONTENT", encoding="ascii")
    with pytest.raises(saml.SamlError) as e:
        saml.parse(wrap(xxe(secret.as_posix())))
    assert "TOP-SECRET" not in str(e.value)
    # even the bare parser, with the checks after it left out, expands nothing and fetches nothing
    root = etree.fromstring(utf16(xxe(secret.as_posix())), parser=saml._parser())
    assert "TOP-SECRET" not in etree.tostring(root, method="text", encoding="unicode")
    assert next(root.iter(etree.Entity), None) is not None  # a node left in the tree, not expanded


@pytest.mark.parametrize("wrap", [bytes, utf16], ids=["utf8", "utf16"])
def test_a_dtd_with_an_outside_address_is_refused(wrap):
    doc = (
        b'<?xml version="1.0"?><!DOCTYPE r SYSTEM "http://127.0.0.1:9/x.dtd">'
        b'<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"/>'
    )
    with pytest.raises(saml.SamlError):
        saml.parse(wrap(doc))


def test_a_bomb_posted_as_a_response_is_refused_and_spends_its_request(rig):
    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError):
        rig.finish(BOMB, browser)
    assert rig.st.saml_pending_take(rid) is not None  # refused before it was looked up at all


def test_a_huge_response_is_refused():
    with pytest.raises(saml.SamlError, match="too_large"):
        saml.parse(b"<a>" + b"x" * (saml.MAX_BYTES + 1) + b"</a>")


@pytest.mark.parametrize("raw", ["not base64!!", "", "AAAA"])
def test_a_bad_form_value_is_refused(rig, raw):
    _, browser = rig.begin()
    with pytest.raises(saml.SamlError):
        saml.finish(rig.root, rig.st, rig.cfg, raw, browser, host=sx.HOST, now=rig.t0)


# ---- signatures ----------------------------------------------------------------------------------


def test_a_signed_assertion_is_enough_and_a_signed_response_may_come_with_it(rig):
    assert rig.go().name_id == "ann-1"
    assert rig.go(sign=True).name_id == "ann-1"  # signed Response and signed Assertion
    assert (
        rig.go(sign=True, signer_keys=None, sig_alg="rsa-sha512", digest="sha512").name_id
        == "ann-1"
    )


def test_an_unsigned_assertion_is_refused_in_an_unsigned_response(rig):
    rid, browser = rig.begin()
    resp = rig.idp.response(rid, rig.idp.assertion(rid, now=rig.t0, sign=False), now=rig.t0)
    with pytest.raises(saml.SamlError, match="unsigned_assertion"):
        rig.finish(resp, browser)


def test_an_unsigned_assertion_inside_a_signed_response_is_refused(rig):
    rid, browser = rig.begin()
    resp = rig.idp.response(
        rid, rig.idp.assertion(rid, now=rig.t0, sign=False), now=rig.t0, sign=True
    )
    assert resp.find(sx.q(sx.DS, "Signature")) is not None  # the Response signature is good
    with pytest.raises(saml.SamlError, match="unsigned_assertion"):
        rig.finish(resp, browser)


def test_a_signature_by_another_key_is_refused_whatever_the_keyinfo_says(rig, idp):
    evil = sx.keys("evil")
    assert rig.refused(signer_keys=evil) == "bad_signature"  # its own certificate in KeyInfo
    rid, browser = rig.begin()  # and the trusted certificate planted in KeyInfo instead
    a = idp.assertion(rid, now=rig.t0, signer_keys=evil)
    cert = a.find(f".//{{{sx.DS}}}X509Certificate")
    cert.text = "".join(idp.keys.cert_pem.splitlines()[1:-1])
    with pytest.raises(saml.SamlError, match="bad_signature"):
        rig.finish(idp.response(rid, a, now=rig.t0), browser)


def test_a_signature_made_with_a_key_the_server_was_not_given_never_passes(rig, idp):
    # a good signature of the trusted key on one document, moved onto a different Assertion
    rid, browser = rig.begin()
    a = idp.assertion(rid, now=rig.t0)
    a.find(f".//{{{sx.SAML}}}NameID").text = sx.EVIL  # changed after signing
    with pytest.raises(saml.SamlError, match="bad_signature"):
        rig.finish(idp.response(rid, a, now=rig.t0), browser)


def test_a_bad_response_signature_refuses_even_with_a_good_assertion(rig, idp):
    rid, browser = rig.begin()
    resp = idp.response(rid, now=rig.t0, sign=True)
    resp.set("IssueInstant", "2020-01-01T00:00:00Z")  # not what was signed, and no check reads it
    with pytest.raises(saml.SamlError, match="bad_signature"):
        rig.finish(resp, browser)


@pytest.mark.parametrize("sha1", ["sig", "digest", "both"])
def test_sha1_is_refused(rig, sha1):
    assert rig.refused(sha1=sha1) == "bad_signature"


def test_an_expired_idp_certificate_is_refused(team_root, team_cfg, idp):
    idp.write_cert(team_root, keys_=sx.keys("expired"))
    r = Rig(team_root, team_cfg, idp)
    assert r.refused(signer_keys=sx.keys("expired")) == "bad_signature"


def test_the_cert_file_must_hold_exactly_one_certificate_inside_the_team_root(rig, team_root, idp):
    both = idp.keys.cert_pem + sx.keys("evil").cert_pem
    (team_root / "server" / "saml-idp.pem").write_text(both, encoding="ascii")
    assert rig.refused() == "cert"
    (team_root / "server" / "saml-idp.pem").write_text("not a certificate", encoding="ascii")
    assert rig.refused() == "cert"
    (team_root / "server" / "saml-idp.pem").unlink()
    assert rig.refused() == "cert"


def test_a_cert_file_that_links_out_of_the_team_root_is_refused(rig, team_root, tmp_path, idp):
    outside = tmp_path / "outside.pem"
    outside.write_text(idp.keys.cert_pem, encoding="ascii")
    link = team_root / "server" / "saml-idp.pem"
    link.unlink()
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("no symlinks here")
    assert rig.refused() == "cert"


# ---- the shape: one Assertion, no wrapping -------------------------------------------------------


def test_two_assertions_are_refused(rig, idp):
    rid, browser = rig.begin()
    two = [idp.assertion(rid, now=rig.t0), idp.assertion(rid, now=rig.t0, name_id=sx.EVIL)]
    with pytest.raises(saml.SamlError, match="assertion_count"):
        rig.finish(idp.response(rid, two, now=rig.t0), browser)


def test_an_encrypted_assertion_is_refused_with_a_clear_reason(rig, idp):
    def add(r):
        etree.SubElement(r, sx.q(sx.SAML, "EncryptedAssertion"))

    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError, match="encrypted_assertion"):
        rig.finish(idp.response(rid, now=rig.t0, mutate=add), browser)


def test_an_assertion_that_is_not_a_child_of_the_response_is_refused(rig, idp):
    rid, browser = rig.begin()
    a = idp.assertion(rid, now=rig.t0)
    holder = etree.Element(sx.q(sx.SAMLP, "Extensions"))
    holder.append(a)
    with pytest.raises(saml.SamlError, match="assertion_place"):
        rig.finish(idp.response(rid, holder, now=rig.t0), browser)


def test_a_signature_that_signs_something_else_is_refused(rig, idp):
    # the Assertion's own Signature points at the Response's ID: signxml says it is fine, the
    # element it signed is not the Assertion
    rid, browser = rig.begin()
    resp = idp.response(rid, now=rig.t0, sign=False)
    a = idp.assertion(rid, now=rig.t0, sign=False)
    a.insert(1, etree.Element(sx.q(sx.DS, "Signature"), Id="placeholder", nsmap={"ds": sx.DS}))
    resp.append(a)
    signed = sx.XMLSigner(c14n_algorithm=sx.EXC).sign(
        resp, key=idp.keys.key_pem, cert=idp.keys.cert_pem, reference_uri="#" + resp.get("ID")
    )
    with pytest.raises(saml.SamlError) as e:
        rig.finish(signed, browser)
    assert str(e.value) in STRUCTURE


def test_a_duplicate_id_is_refused(rig, idp):
    rid, browser = rig.begin()
    a = idp.assertion(rid, now=rig.t0)
    resp = idp.response(rid, a, now=rig.t0)
    resp.find(f"{{{sx.SAML}}}Issuer").set("ID", a.get("ID"))  # an element with the same ID
    with pytest.raises(saml.SamlError, match="duplicate_id"):
        rig.finish(resp, browser)


def test_a_stray_signature_is_refused(rig, idp):
    def stray(r):
        ext = etree.SubElement(r, sx.q(sx.SAMLP, "Extensions"))
        etree.SubElement(ext, sx.q(sx.DS, "Signature"), nsmap={"ds": sx.DS})

    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError, match="stray_signature"):
        rig.finish(idp.response(rid, now=rig.t0, mutate=stray), browser)


STRUCTURE = {
    "assertion_count",
    "assertion_place",
    "stray_signature",
    "duplicate_id",
    "unsigned_assertion",
    "bad_signature",
    "wrong_signed_element",
}


@pytest.mark.parametrize("n", range(1, 9))
def test_signature_wrapping_xsw(n, rig, idp):
    rid, browser = rig.begin()
    doc = idp.xsw(n, rid, now=rig.t0)
    assert sx.EVIL.encode() in etree.tostring(doc)  # the evil Assertion is in there, unsigned
    with pytest.raises(saml.SamlError) as e:
        rig.finish(doc, browser)
    assert str(e.value) in STRUCTURE  # refused for its shape, not by an early check by chance
    assert rig.st.identities_get(idp.entity_id, "ann-1") is None


def test_identity_is_read_only_from_the_signed_element(rig, idp):
    """XSW3 with the shape check taken away: signxml still finds the signed original, and what
    this code reads is that element's NameID, not the first one in the document."""
    rid, _ = rig.begin()
    doc = idp.xsw(3, rid, now=rig.t0)
    assert doc.find(f".//{{{sx.SAML}}}NameID").text == sx.EVIL  # what a careless reader takes
    cert = saml._cert(rig.root, saml.provider(rig.cfg, "firm"))
    signed_id = doc.findall(f"{{{sx.SAML}}}Assertion")[1].get("ID")
    signed = saml._verify(
        doc, f"./{{{sx.SAML}}}Assertion/", cert, sx.q(sx.SAML, "Assertion"), signed_id
    )
    assert saml._text(signed.find(f".//{{{sx.SAML}}}NameID")) == "ann-1"


# ---- comment injection in a NameID ---------------------------------------------------------------


def _comment_in_name(a):
    n = a.find(f".//{{{sx.SAML}}}NameID")
    n.text = "user@good.com"
    c = etree.Comment("")
    c.tail = ".evil.com"
    n.append(c)


@pytest.mark.parametrize("c14n", [sx.EXC, sx.EXC_COMMENTS], ids=["without", "with-comments"])
def test_a_comment_inside_a_nameid_is_refused(rig, c14n):
    assert rig.refused("comment", name_id="x", mutate=_comment_in_name, c14n=c14n) == "comment"


@pytest.mark.parametrize("c14n", [sx.EXC, sx.EXC_COMMENTS], ids=["without", "with-comments"])
def test_a_nameid_is_its_full_text_even_when_the_comment_was_not_signed(rig, idp, c14n):
    """Without our shape check: signxml drops the comment before it digests (XMLDSig 4.4.3.3),
    which leaves one text node, the whole `user@good.com.evil.com`, never the `user@good.com`
    a reader of the raw tree gets first."""
    rid, _ = rig.begin()
    doc = idp.response(
        rid, idp.assertion(rid, now=rig.t0, mutate=_comment_in_name, c14n=c14n), now=rig.t0
    )
    raw = doc.find(f".//{{{sx.SAML}}}NameID")
    assert raw.text == "user@good.com"  # the naive read
    cert = saml._cert(rig.root, saml.provider(rig.cfg, "firm"))
    a = doc.find(f"{{{sx.SAML}}}Assertion")
    signed = saml._verify(
        doc, f"./{{{sx.SAML}}}Assertion/", cert, sx.q(sx.SAML, "Assertion"), a.get("ID")
    )
    assert saml._text(signed.find(f".//{{{sx.SAML}}}NameID")) == "user@good.com.evil.com"


# ---- the claims ----------------------------------------------------------------------------------


def test_the_issuer_must_be_the_configured_entity_id(rig):
    rig.refused("bad_issuer", issuer="https://other-idp.test/saml")  # the Assertion's
    rig.refused("bad_issuer", response_issuer="https://other-idp.test/saml")  # the Response's


@pytest.mark.parametrize("aud", ["https://elsewhere.test/sp", [], ["a", "b"]])
def test_the_audience_must_be_our_sp_entity_id(rig, aud):
    rig.refused("bad_audience", audience=aud)


def test_an_assertion_without_conditions_is_refused(rig):
    rig.refused("bad_conditions", cond=False)


def test_one_audience_among_several_is_enough(rig, idp):
    assert rig.go(audience=["https://other.test/sp", idp.sp_entity]).name_id == "ann-1"


def test_an_unknown_condition_is_refused(rig):
    rig.refused("bad_condition", extra_condition=True)


def test_the_recipient_must_be_our_acs_url(rig):
    rig.refused("bad_confirmation", recipient="https://team.test/auth/saml/other")


def test_the_signed_in_response_to_must_be_the_pending_request(rig):
    rig.refused("bad_confirmation", scd_irt="_another-request")


def test_the_subject_confirmation_must_not_have_run_out(rig):
    t = rig.t0
    rig.refused("bad_confirmation", scd_noa=t - 1)
    assert rig.go(scd_noa=t + 30).name_id == "ann-1"
    rig.refused("bad_confirmation", at=400)  # five minutes of life, the clock moved on


def test_conditions_allow_two_minutes_of_clock_skew_and_no_more(rig):
    t = rig.t0
    assert rig.go(cond_noa=t - 100).name_id == "ann-1"  # IdP clock 100 s behind: fine
    rig.refused("expired", cond_noa=t - 130)
    assert rig.go(cond_nb=t + 100).name_id == "ann-1"  # IdP clock 100 s ahead: fine
    rig.refused("not_yet", cond_nb=t + 130)


def test_the_destination_must_be_the_acs_url_when_there_is_one(rig):
    rig.refused("bad_destination", destination="https://team.test/auth/saml/elsewhere")
    assert rig.go(destination=None).name_id == "ann-1"


def test_a_failed_status_is_refused(rig):
    rig.refused("not_success", status="urn:oasis:names:tc:SAML:2.0:status:Responder")


def test_a_transient_nameid_is_refused_and_persistent_and_others_are_fine(rig):
    rig.refused("transient_nameid", name_format=sx.TRANSIENT)
    for fmt in (sx.PERSISTENT, None, "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"):
        assert rig.go(name_format=fmt).name_id == "ann-1"


@pytest.mark.parametrize("nid", [" ann-1", "ann-1 ", "", "a\nb", "x" * 300])
def test_an_odd_nameid_is_refused(rig, nid):
    assert rig.refused(name_id=nid) in ("bad_nameid", "bad_text")


def test_an_unsigned_response_attribute_does_not_decide_who_signs_in(rig, idp):
    """The Response-level InResponseTo, Destination and Status are checked, but the person is
    what the signed Assertion says: change the unsigned parts of a good Response and it fails
    or changes nothing."""
    rid, browser = rig.begin()
    resp = idp.response(rid, now=rig.t0)
    resp.set("InResponseTo", rid)
    assert rig.finish(resp, browser).name_id == "ann-1"


# ---- the request: unsolicited, unknown, used once, replay, browser -------------------------------


def test_an_idp_initiated_response_is_refused(rig):
    rid, browser = rig.begin()
    resp = rig.idp.response(None, now=rig.t0)  # no InResponseTo
    with pytest.raises(saml.SamlError, match="unsolicited"):
        rig.finish(resp, browser)
    assert rig.st.saml_pending_take(rid) is not None  # and the real request is not spent by it


def test_a_response_to_a_request_we_never_made_is_refused(rig, idp):
    _, browser = rig.begin()
    with pytest.raises(saml.SamlError, match="no_pending"):
        rig.finish(idp.response("_never-made", now=rig.t0), browser)


def test_a_request_is_good_for_ten_minutes_and_one_response(rig, idp):
    rid, browser = rig.begin()
    assert rig.finish(idp.response(rid, now=rig.t0), browser).name_id == "ann-1"
    with pytest.raises(saml.SamlError, match="no_pending"):  # the same request again
        rig.finish(idp.response(rid, now=rig.t0), browser)
    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError, match="no_pending"):  # eleven minutes later
        rig.finish(idp.response(rid, now=rig.t0), browser, at=saml.PENDING_SECONDS + 1)


def test_a_replayed_assertion_is_refused_until_it_has_run_out(rig, idp):
    rid, browser = rig.begin()
    assert rig.finish(idp.response(rid, now=rig.t0, aid="_one-assertion"), browser).name_id
    rid2, browser2 = rig.begin()  # a second sign-in, its own request, the same Assertion ID
    with pytest.raises(saml.SamlError, match="replay"):
        rig.finish(idp.response(rid2, now=rig.t0, aid="_one-assertion"), browser2)
    assert rig.st.saml_seen_add(saml._h(idp.entity_id + "\0_other"), "2999-01-01T00:00:00Z")
    # a different Assertion ID is fine, and a seen ID is forgotten once it has run out
    rid3, browser3 = rig.begin()
    assert rig.finish(idp.response(rid3, now=rig.t0, aid="_two"), browser3).name_id
    key = saml._h(idp.entity_id + "\0_two")
    assert not rig.st.saml_seen_add(key, "2999-01-01T00:00:00Z", saml._stamp(rig.t0))
    assert rig.st.saml_seen_add(key, "2999-01-01T00:00:00Z", "2998-01-01T00:00:00Z")


def test_the_replay_table_is_bounded_and_fails_closed(rig):
    assert rig.st.saml_seen_add("k1", "2999-01-01T00:00:00Z", cap=1)
    assert not rig.st.saml_seen_add("k2", "2999-01-01T00:00:00Z", cap=1)


def test_the_response_must_come_with_this_browsers_cookie(rig, idp):
    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError, match="bad_browser"):
        rig.finish(idp.response(rid, now=rig.t0), "another-browsers-cookie")
    rid, _ = rig.begin()
    with pytest.raises(saml.SamlError, match="bad_browser"):
        rig.finish(idp.response(rid, now=rig.t0), None)


def test_a_response_from_another_idp_for_this_provider_is_refused(rig, team_root):
    other = sx.Idp(entity_id="https://other-idp.test/saml", key="evil")
    rid, browser = rig.begin()
    with pytest.raises(saml.SamlError):  # its own signature, its own Issuer: not this provider's
        rig.finish(other.response(rid, now=rig.t0), browser)


# ---- the server's own request and metadata -------------------------------------------------------


@pytest.fixture
def client(https_app):
    return https_app([web_auth.routes()])


def begin_web(client, idp, query=""):
    r = client.get("/auth/saml/start?p=firm" + query, follow_redirects=False)
    assert r.status_code == 302, r.text
    return r, idp.request_id(r.headers["location"])


def post_acs(client, body, headers=CT):
    return client.post("/auth/saml/acs", content=body, headers=headers)


def whoami(client):
    r = client.get("/auth/session")
    return r.json()["user_id"] if r.status_code == 200 else None


def test_start_sends_an_authnrequest_by_redirect_and_a_cross_site_cookie(client, idp):
    r, rid = begin_web(client, idp)
    req = idp.request(r.headers["location"])
    assert req.tag == sx.q(sx.SAMLP, "AuthnRequest") and req.get("ID") == rid
    assert req.get("Destination") == idp.sso_url
    assert req.get("AssertionConsumerServiceURL") == sx.ACS
    assert req.find(f"{{{sx.SAML}}}Issuer").text == idp.sp_entity
    assert req.find(f"{{{sx.DS}}}Signature") is None  # no SP key in 1.0
    cookie = r.headers["set-cookie"].lower()
    assert "kf_saml=" in cookie and "samesite=none" in cookie and "secure" in cookie
    assert "httponly" in cookie and "path=/auth/saml/" in cookie
    assert "SAMLRequest" in parse_qs(urlsplit(r.headers["location"]).query)


def test_start_refuses_an_unknown_provider_and_the_old_id_never_comes_back(client, idp):
    assert client.get("/auth/saml/start?p=nope", follow_redirects=False).status_code == 404
    assert client.get("/auth/saml/start", follow_redirects=False).status_code == 404
    _, a = begin_web(client, idp)
    _, b = begin_web(client, idp)
    assert a != b and len(a) > 30


def test_metadata_has_the_entity_id_the_acs_url_and_no_key(client, idp):
    r = client.get("/auth/saml/metadata?p=firm")
    assert r.status_code == 200 and r.headers["content-type"].startswith(
        "application/samlmetadata+xml"
    )
    root = etree.fromstring(r.content)
    assert root.get("entityID") == idp.sp_entity
    md = "urn:oasis:names:tc:SAML:2.0:metadata"
    acs = root.find(f".//{{{md}}}AssertionConsumerService")
    assert acs.get("Location") == sx.ACS and acs.get("Binding").endswith("HTTP-POST")
    assert root.find(f".//{{{md}}}SPSSODescriptor").get("AuthnRequestsSigned") == "false"
    assert b"KeyDescriptor" not in r.content and b"PRIVATE" not in r.content
    assert client.get("/auth/saml/metadata?p=nope").status_code == 404


def test_the_provider_list_names_both_kinds(https_app, idp, team_root):
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    cfg = TeamConfig(
        hosts=(sx.HOST,),
        saml=(idp.entry(),),
        oidc=({"issuer": "https://idp.test", "client_id": "c", "name": "O"},),
    )
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as c:
        got = c.get("/auth/providers").json()
    assert {(p["kind"], p["id"], p["name"]) for p in got} == {
        ("oidc", "0", "O"),
        ("saml", "firm", "Firm"),
    }


def test_the_login_page_script_sends_each_kind_to_its_own_start():
    js = (web_auth.ASSETS / "login.js").read_text(encoding="utf-8")
    assert '"/auth/saml/start?p="' in js and '"/auth/oidc/start?p="' in js
    assert "innerHTML" not in js


# ---- end to end through the server ---------------------------------------------------------------


@pytest.fixture
def ann(team_root):
    st = kit.store(team_root)
    return st, kit.user(st, "ann")


def sign_in(client, idp, *, query="", **kw):
    _, rid = begin_web(client, idp, query)
    return post_acs(client, idp.post_body(idp.response(rid, **kw)))


def test_sign_in_end_to_end_binds_the_invited_person_and_starts_a_session(
    client, idp, ann, team_root
):
    st, uid = ann
    r = sign_in(client, idp)  # no Origin header: the ACS is the one route that needs none
    assert r.status_code == 200 and 'http-equiv="refresh"' in r.text
    assert 'url=/team/"' in r.text and "samesite=strict" in r.headers["set-cookie"].lower()
    assert whoami(client) == uid
    assert st.identities_get(idp.entity_id, "ann-1")["user_id"] == uid
    audit.flush(team_root)
    rows = audit.rows(team_root, {}, 0, 50)
    assert [x["meta"]["method"] for x in rows if x["action"] == "auth.signin"] == ["saml"]
    # the cookie is spent: a second sign-in needs a new request
    assert "kf_saml" not in client.cookies or client.cookies.get("kf_saml") in ("", None)


def test_the_next_page_survives_and_only_an_oauth_consent_view_does(client, idp, ann):
    nxt = "/oauth/consent?id=" + "a" * 20
    r = sign_in(client, idp, query="&next=" + nxt.replace("?", "%3F").replace("=", "%3D"))
    assert f'url={nxt}"' in r.text
    r = sign_in(client, idp, query="&next=https://evil.test/")
    assert 'url=/team/"' in r.text


def test_a_second_sign_in_ends_the_session_the_browser_brought(client, idp, ann):
    sign_in(client, idp)
    old = client.cookies.get(web_auth.COOKIE)
    sign_in(client, idp)
    assert client.cookies.get(web_auth.COOKIE) != old and whoami(client)


def test_the_acs_takes_only_a_form_and_only_one_response(client, idp, ann):
    _, rid = begin_web(client, idp)
    body = idp.post_body(idp.response(rid))
    assert client.post("/auth/saml/acs", json={"SAMLResponse": "x"}).status_code == 415
    assert post_acs(client, "SAMLResponse=é".encode("latin-1")).status_code in (400, 401)
    assert post_acs(client, body + "&" + body).status_code == 401  # two responses: refused
    assert whoami(client) is None
    assert client.get("/auth/saml/acs").status_code == 405


def test_an_idp_initiated_response_creates_no_session(client, idp, ann):
    r = post_acs(client, idp.post_body(idp.response(None)))
    assert r.status_code == 401 and whoami(client) is None


def test_a_response_posted_without_the_browsers_cookie_is_refused(client, idp, ann):
    _, rid = begin_web(client, idp)
    client.cookies.clear()  # another browser, the one a login-CSRF would use
    r = post_acs(client, idp.post_body(idp.response(rid)))
    assert r.status_code == 401 and whoami(client) is None


def test_a_response_is_refused_once_it_has_been_used(client, idp, ann):
    _, rid = begin_web(client, idp)
    body = idp.post_body(idp.response(rid))
    cookie = client.cookies.get("kf_saml")
    assert post_acs(client, body).status_code == 200
    client.cookies.clear()
    client.cookies.set("kf_saml", cookie, domain=sx.HOST, path="/auth/saml/")
    assert post_acs(client, body).status_code == 401  # replayed by someone who has it all


@pytest.mark.parametrize("n", range(1, 9))
def test_xsw_through_the_server_signs_nobody_in(n, client, idp, ann):
    st, _ = ann
    st.users_add(sx.EVIL, "Admin", "admin", "active")
    _, rid = begin_web(client, idp)
    r = post_acs(client, idp.post_body(idp.xsw(n, rid)))
    assert r.status_code == 401 and whoami(client) is None


def test_every_failure_reads_the_same_and_is_audited_with_a_reason_only(
    client, idp, ann, team_root
):
    r = sign_in(client, idp, issuer="https://other-idp.test/saml")
    assert r.status_code == 401 and "Sign-in failed" in r.text
    audit.flush(team_root)
    fails = [x for x in audit.rows(team_root, {}, 0, 50) if x["action"] == "auth.fail"]
    assert fails[0]["meta"]["method"] == "saml" and fails[0]["meta"]["reason"] == "bad_issuer"
    assert "ann" not in str(fails[0]) and "idp.test" not in str(fails[0]["meta"])


def test_a_signin_makes_no_outbound_connection(client, idp, ann, monkeypatch):
    def no(*a, **k):
        raise AssertionError("an outbound call")

    monkeypatch.setattr(egress, "fetch", no)
    monkeypatch.setattr(egress, "_OPENER", None)
    monkeypatch.setattr(socket.socket, "connect", no)
    assert sign_in(client, idp).status_code == 200


# ---- who signs in: oidc.bind, unchanged ----------------------------------------------------------


def test_nobody_is_created_by_a_signin(client, idp, team_root):
    st = kit.store(team_root)
    assert sign_in(client, idp).status_code == 401
    assert st.users_by_email("ann@firm.test") is None and whoami(client) is None


def test_a_first_signin_needs_the_provider_to_say_the_email_is_trusted(
    team_root, idp, https_app, ann, team_cfg
):
    st, uid = ann
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    cfg = TeamConfig(hosts=(sx.HOST,), saml=(idp.entry(email_trusted=False),))
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as c:
        assert sign_in(c, idp).status_code == 401
    assert st.identities_get(idp.entity_id, "ann-1") is None


def test_an_email_domain_the_provider_does_not_allow_is_refused(team_root, idp, ann):
    st, uid = ann
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    cfg = TeamConfig(hosts=(sx.HOST,), saml=(idp.entry(domains=["other.test"]),))
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as c:
        assert sign_in(c, idp).status_code == 401


def test_a_person_with_no_email_attribute_cannot_first_sign_in_but_a_bound_one_can(
    client, idp, ann
):
    st, uid = ann
    assert sign_in(client, idp, email=None).status_code == 401  # unknown NameID, no email
    assert sign_in(client, idp).status_code == 200  # binds
    assert sign_in(client, idp, email="changed@else.test").status_code == 200  # known: by NameID
    assert sign_in(client, idp, email=None).status_code == 200


def test_two_email_values_count_as_no_email(client, idp, ann):
    assert (
        sign_in(
            client, idp, email=None, attributes={sx.EMAIL_ATTR: ["ann@firm.test", "boss@firm.test"]}
        ).status_code
        == 401
    )


def test_a_disabled_person_cannot_sign_in(client, idp, ann):
    st, uid = ann
    assert sign_in(client, idp).status_code == 200
    st.users_set(uid, status="disabled")
    assert sign_in(client, idp).status_code == 401


def test_the_same_nameid_at_another_provider_is_a_different_identity(team_root, idp, ann):
    st, uid = ann
    st.identities_bind("https://other-idp.test/saml", "ann-1", kit.user(st, "bob"), "bob@firm.test")
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    cfg = TeamConfig(hosts=(sx.HOST,), saml=(idp.entry(),))
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as c:
        assert sign_in(c, idp).status_code == 200
        assert whoami(c) == uid  # not bob


# ---- groups --------------------------------------------------------------------------------------


def test_groups_follow_the_groups_attribute_through_the_same_path_as_oidc(team_root, idp, ann):
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    st, uid = ann
    eng = st.groups_add("Eng", "kit", idp.entity_id, "eng")
    ops = st.groups_add("Ops", "kit", idp.entity_id, "ops")
    cfg = TeamConfig(hosts=(sx.HOST,), saml=(idp.entry(groups_attribute=sx.GROUPS_ATTR),))
    mine = lambda: set(st.principal_rows(uid)[0])  # noqa: E731
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as c:
        assert sign_in(c, idp, groups=["eng", "unknown"]).status_code == 200
        assert mine() == {eng}
        assert sign_in(c, idp).status_code == 200  # no attribute: memberships stay
        assert mine() == {eng}
        over = {"http://schemas.microsoft.com/claims/groups.link": ["https://graph.test/x"]}
        assert sign_in(c, idp, groups=["ops"], attributes=over).status_code == 200  # overage
        assert mine() == {eng}
        assert sign_in(c, idp, groups=["ops"]).status_code == 200
        assert mine() == {ops}


def test_a_provider_with_no_groups_attribute_never_syncs(client, idp, ann, team_root):
    st, uid = ann
    gid = st.groups_add("Eng", "kit", idp.entity_id, "eng")
    st.groups_member(gid, uid, "kit")
    assert sign_in(client, idp, groups=[]).status_code == 200
    audit.flush(team_root)
    assert set(st.principal_rows(uid)[0]) == {gid}
    assert "group.sync" not in [x["action"] for x in audit.rows(team_root, {}, 0, 50)]


# ---- team.yaml -----------------------------------------------------------------------------------

GOOD = {
    "id": "firm",
    "entity_id": "https://idp.test/saml",
    "sso_url": "https://idp.test/sso",
    "cert_file": "server/saml-idp.pem",
    "domains": ["firm.test"],
}


def test_a_good_saml_entry_is_read_and_kept_on_save(tmp_path):
    cfg = cfgmod.from_dict({"saml": [{**GOOD, "domains": ["Firm.Test"], "email_trusted": True}]})
    (p,) = saml.providers(cfg)
    assert (p.id, p.name, p.domains, p.email_trusted) == ("firm", "firm", ("firm.test",), True)
    cfgmod.save(tmp_path, cfg)
    assert cfgmod.load(tmp_path).saml == cfg.saml


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "firm"},  # missing keys
        {**GOOD, "id": "has space"},
        {**GOOD, "id": "../x"},
        {**GOOD, "sso_url": "http://idp.test/sso"},
        {**GOOD, "sso_url": "https://user:pw@idp.test/sso"},
        {**GOOD, "sso_url": "https://idp.test/sso#frag"},
        {**GOOD, "sso_url": "javascript:alert(1)"},
        {**GOOD, "cert_file": "/etc/ssl/idp.pem"},
        {**GOOD, "cert_file": "../outside.pem"},
        {**GOOD, "cert_file": "server/../../outside.pem"},
        {**GOOD, "email_trusted": "yes"},
        {**GOOD, "domains": "firm.test"},
        {**GOOD, "email_trust": True},  # a typo is an error, not a default
        {**GOOD, "entity_id": " "},
        "not a mapping",
    ],
)
def test_a_bad_saml_entry_is_refused(bad):
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.from_dict({"saml": [bad]})


def test_saml_ids_must_be_unique_and_saml_must_be_a_list():
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.from_dict({"saml": [GOOD, GOOD]})
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.from_dict({"saml": GOOD})
    with pytest.raises(cfgmod.ConfigError):  # a wildcard Host would pick the audience
        cfgmod.from_dict({"saml": [GOOD], "hosts": ["*"]})
    assert cfgmod.from_dict({"saml": [GOOD], "hosts": ["team.firm.test"]}).saml


def test_a_provider_without_allowed_domains_is_refused_naming_the_key():
    oidc = {"issuer": "https://idp.test", "client_id": "kf"}
    why = r"entry 1 has no allowed email domains.*domains:"
    for bad in (
        {"saml": [{**GOOD, "domains": []}]},
        {"oidc": [oidc]},
        {"oidc": [{**oidc, "domains": []}]},
    ):
        with pytest.raises(cfgmod.ConfigError, match=why):
            cfgmod.from_dict(bad)
    assert cfgmod.from_dict({"oidc": [{**oidc, "domains": ["firm.test"]}]}).oidc
    assert cfgmod.from_dict({"oidc": [{"issuer": "https://idp.test"}]})  # not a provider: skipped


def test_doctor_fails_a_provider_without_allowed_domains(tmp_path):
    from keepfold_business import root as rootmod

    (tmp_path / "team.yaml").write_text(
        "hosts: [team.firm.test]\noidc:\n  - issuer: https://idp.test\n    client_id: kf\n", "utf-8"
    )
    row = rootmod.doctor_rows(tmp_path)[0]
    assert row[0] == "FAIL" and "no allowed email domains" in row[2]


def test_the_authnrequest_is_deflated_not_gzipped_and_escapes_what_it_carries(rig, idp):
    url, _ = saml.start(rig.st, rig.cfg, "firm", 'team.test"><x', "/team/", now=rig.t0)
    packed = base64.b64decode(parse_qs(urlsplit(url).query)["SAMLRequest"][0])
    req = etree.fromstring(zlib.decompress(packed, -15))  # still well-formed XML
    assert req.find(f"{{{sx.SAML}}}Issuer").text.startswith('https://team.test"><x/')
