"""R37 T2 (keepfold.backupkeys): the passphrase rules, the recovery identity, the three custom
stanzas, rekey, the keyring (add, shred, hold, crash) and the KMS lookup. Scrypt runs at log2 N =
10 here (seal.SCRYPT_LOG2N); credstore is always the file store under the test's temp home."""

import logging
import os
import tempfile
import unicodedata
from datetime import date
from pathlib import Path
from unittest import mock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import backupkeys as bk
from keepfold import credstore, seal, taint
from keepfold.backupkeys import Keyring, Mode
from keepfold.seal import (
    ScryptIdentity,
    Stanza,
    X25519Identity,
    X25519Recipient,
    open_bytes,
    seal_bytes,
)
from keepfold.vault import VaultError

PW = "correct horse battery staple"
NEW_PW = "a different long passphrase!"
CANARY = "canary-passphrase-ZQ7-do-not-leak"
MESSAGES = {
    "A passphrase cannot be empty.",
    "A passphrase must be valid text.",
    "A passphrase needs at least 14 characters.",
    "A passphrase needs at least 6 different characters.",
    "A passphrase can be at most 1024 bytes.",
}
DATA = b"hello sealed world " * 10


@pytest.fixture(autouse=True)
def _fast_scrypt(monkeypatch):
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    assert credstore.is_file()
    yield
    credstore.use(None)


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "bk"


@pytest.fixture
def made(folder):
    """(public, secret, sealed identity bytes) from a fresh setup."""
    pub, secret = bk.setup(PW, folder=folder)
    return pub, secret, (folder / bk.IDENTITY_FILE).read_bytes()


def code(fn, *a, **k) -> VaultError:
    with pytest.raises(VaultError) as e:
        fn(*a, **k)
    return e.value


def portable(made, data=DATA):
    pub, _, sealed = made
    return seal_bytes(
        data,
        bk.recipients_for(
            Mode.PORTABLE, recovery=X25519Recipient.parse(pub), sealed_identity=sealed
        ),
    )


# ---- passphrase ------------------------------------------------------------------------------


def test_rules():
    assert code(bk.validate_passphrase, "abcdefghijklm").code == "invalid_argument"  # 13 chars
    assert bk.validate_passphrase("abcdefghijklmn") == "abcdefghijklmn"  # 14 chars
    assert code(bk.validate_passphrase, "").code == "invalid_argument"
    assert code(bk.validate_passphrase, "ab" * 9).code == "invalid_argument"  # 2 distinct
    assert code(bk.validate_passphrase, "abcde" * 6).code == "invalid_argument"  # 5 distinct
    assert bk.validate_passphrase("abcdef" * 3)  # 6 distinct
    assert code(bk.validate_passphrase, "abcdef" * 171).code == "invalid_argument"  # 1026 bytes
    assert bk.validate_passphrase("abcdef" * 170 + "abcd")  # exactly 1024 bytes
    assert code(bk.validate_passphrase, "abcdefghijklmn\ud800").code == "invalid_argument"
    assert code(bk.validate_passphrase, None).code == "invalid_argument"


def test_bytes_limit_is_utf8_not_characters():
    base = "abcdef" * 100  # 600 bytes
    assert bk.validate_passphrase(base + "é" * 212)  # 600 + 424 = 1024 bytes
    assert code(bk.validate_passphrase, base + "é" * 213)  # 1026 bytes, 813 characters


def test_nfc():
    composed, decomposed = "café au lait, s'il vous plait", "café au lait, s'il vous plait"
    assert composed != decomposed
    assert bk.validate_passphrase(decomposed) == bk.validate_passphrase(composed) == composed


def test_prompt(monkeypatch):
    answers = iter([PW, PW])
    monkeypatch.setattr(bk.getpass, "getpass", lambda *_: next(answers))
    assert bk.prompt_passphrase(True) == PW
    answers = iter([PW, NEW_PW])
    monkeypatch.setattr(bk.getpass, "getpass", lambda *_: next(answers))
    assert code(bk.prompt_passphrase, True).code == "invalid_argument"
    monkeypatch.setattr(bk.getpass, "getpass", lambda *_: "short")
    assert bk.prompt_passphrase(False) == "short"  # opening: no rules
    assert code(bk.prompt_passphrase, True).code == "invalid_argument"


def test_prompt_stdin(monkeypatch):
    class In:
        def readline(self):
            return PW + "\r\n"

    monkeypatch.setattr(bk.sys, "stdin", In())
    monkeypatch.setattr(bk.getpass, "getpass", lambda *_: pytest.fail("must not prompt"))
    assert bk.prompt_passphrase(True, stdin=True) == PW


def test_canary_never_leaks(folder, caplog):
    caplog.set_level(logging.DEBUG)
    texts = []

    def grab(fn, *a, **k):
        try:
            fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            texts.append(str(e))

    for bad in (CANARY[:8], CANARY + "é" * 600, unicodedata.normalize("NFD", CANARY[:9])):
        grab(bk.validate_passphrase, bad)
        grab(bk.setup, bad, folder=folder)
    pub, secret = bk.setup(CANARY, folder=folder)
    assert bk.check(CANARY, folder=folder)
    grab(bk.check, CANARY + "x", folder=folder)
    grab(bk.change_passphrase, CANARY + "x", NEW_PW, folder=folder)
    grab(bk.change_passphrase, CANARY, CANARY[:8], folder=folder)
    sealed = (folder / bk.IDENTITY_FILE).read_bytes()
    blob = seal_bytes(
        DATA,
        bk.recipients_for(
            Mode.PORTABLE, recovery=X25519Recipient.parse(pub), sealed_identity=sealed
        ),
    )
    grab(open_bytes, blob, bk.identities(passphrase=CANARY + "x"))
    credstore.delete(bk.CRED_NAME)
    grab(open_bytes, blob, bk.identities(passphrase=CANARY + "x", folder=folder))
    grab(bk.identities, None, CANARY)  # a malformed recovery key
    repr(bk.PassphraseIdentity(CANARY))
    assert open_bytes(blob, bk.identities(passphrase=CANARY)) == DATA
    assert texts and not any(CANARY in t or secret in t for t in texts)
    assert CANARY not in caplog.text and secret not in caplog.text


# ---- setup, check, identities ------------------------------------------------------------------


def test_setup(folder):
    pub, secret = bk.setup(PW, folder=folder)
    assert pub.startswith("age1") and secret.startswith("AGE-SECRET-KEY-1")
    assert credstore.is_file() and credstore.get(bk.CRED_NAME) == secret.encode()
    assert taint.config()["backup"]["recovery"] == pub
    # a standard scrypt age file: seal.py's own scrypt identity and the passphrase open it
    assert (
        open_bytes((folder / bk.IDENTITY_FILE).read_bytes(), [ScryptIdentity(PW)])
        == secret.encode()
    )
    assert str(X25519Identity.parse(secret).recipient()) == pub
    e = code(bk.setup, NEW_PW, folder=folder)  # never replaces a recovery key
    assert e.code == "backup_key_exists"
    assert credstore.get(bk.CRED_NAME) == secret.encode()


def test_setup_never_replaces_the_folders_identity_file(made, folder):
    """A second device (empty credstore) must not overwrite the folder's recovery-identity.age."""
    before = (folder / bk.IDENTITY_FILE).read_bytes()
    credstore.delete(bk.CRED_NAME)
    assert code(bk.setup, NEW_PW, folder=folder).code == "backup_key_exists"
    assert (folder / bk.IDENTITY_FILE).read_bytes() == before
    assert credstore.get(bk.CRED_NAME) is None


def test_setup_refuses_weak_passphrase_and_writes_nothing(folder):
    assert code(bk.setup, "short", folder=folder).code == "invalid_argument"
    assert credstore.get(bk.CRED_NAME) is None and not (folder / bk.IDENTITY_FILE).exists()


def test_check(folder, made):
    assert bk.check(PW, folder=folder) is True
    assert bk.check(NEW_PW, folder=folder) is False
    assert code(bk.check, PW, folder=folder / "nope").code == "sealed_no_key"


def test_portable_opens_with_key_or_passphrase(made, folder):
    pub, secret, sealed = made
    blob = portable(made)
    assert open_bytes(blob, [X25519Identity.parse(secret)]) == DATA  # the written recovery key
    assert open_bytes(blob, bk.identities(recovery_key=secret)) == DATA
    assert open_bytes(blob, bk.identities()) == DATA  # credstore, no prompt
    credstore.delete(bk.CRED_NAME)
    assert bk.identities() == []
    assert open_bytes(blob, bk.identities(passphrase=PW)) == DATA  # keepfold-identity stanza only
    assert open_bytes(blob, bk.identities(passphrase=PW, folder=folder)) == DATA  # the file route
    assert code(open_bytes, blob, bk.identities(passphrase=NEW_PW)).code == "sealed_wrong_key"
    assert (
        code(open_bytes, blob, bk.identities(passphrase=NEW_PW, folder=folder)).code
        == "sealed_wrong_key"
    )
    assert code(open_bytes, blob, []).code == "sealed_no_key"


def test_identity_stanza_shape(made):
    pub, secret, sealed = made
    sts, *_ = seal._parse_header(__import__("io").BytesIO(portable(made)))
    assert [s.type for s in sts] == ["X25519", "keepfold-identity"]
    assert len(sts[1].body) == 32 + len(sealed) < seal.MAX_BODY
    # the sealed tail is the stored file, byte for byte
    assert sts[1].body[32:] == sealed


def test_tampered_identity_stanza_is_damaged(made):
    blob = bytearray(portable(made))
    i = bytes(blob).index(b"keepfold-identity")
    blob[i + 200] ^= 1  # inside the stanza body text
    e = code(open_bytes, bytes(blob), bk.identities(passphrase=PW))
    assert e.code in {"sealed_damaged", "sealed_wrong_key"}


def test_change_passphrase_and_rekey(made, folder):
    pub, secret, sealed = made
    old = tmp_file = folder / "old.zip.age"
    payload = os.urandom(3 * seal.CHUNK + 5)
    old.write_bytes(portable(made, payload))
    before = old.read_bytes()

    bk.change_passphrase(PW, NEW_PW, folder=folder)
    assert bk.check(NEW_PW, folder=folder) and not bk.check(PW, folder=folder)
    assert code(bk.change_passphrase, PW, "zyxwvu" * 4, folder=folder).code == "sealed_wrong_key"
    assert code(bk.change_passphrase, NEW_PW, "short", folder=folder).code == "invalid_argument"
    # the old file still opens with the old passphrase, not the new
    credstore.delete(bk.CRED_NAME)
    assert open_bytes(before, bk.identities(passphrase=PW)) == payload
    assert code(open_bytes, before, bk.identities(passphrase=NEW_PW)).code == "sealed_wrong_key"

    new_sealed = (folder / bk.IDENTITY_FILE).read_bytes()
    bk.rekey_header(
        tmp_file, bk.identities(recovery_key=secret), X25519Recipient.parse(pub), new_sealed
    )
    after = tmp_file.read_bytes()
    assert open_bytes(after, bk.identities(passphrase=NEW_PW)) == payload
    assert code(open_bytes, after, bk.identities(passphrase=PW)).code == "sealed_wrong_key"
    assert open_bytes(after, bk.identities(recovery_key=secret)) == payload  # X25519 kept
    h0 = seal._parse_header(__import__("io").BytesIO(before))[3]
    h1 = seal._parse_header(__import__("io").BytesIO(after))[3]
    assert after[h1:] == before[h0:]  # nonce and payload unchanged
    assert not list(folder.glob(".old.zip.age.*"))  # no temp left


def test_rekey_refusals(made, folder):
    pub, secret, sealed = made
    p = folder / "x.age"
    p.write_bytes(portable(made))
    e = code(bk.rekey_header, p, [], X25519Recipient.parse(pub), sealed)
    assert e.code == "sealed_no_key"
    plain = folder / "k.age"  # shreddable file has no passphrase stanza
    ring = Keyring.load(
        folder / "r.age",
        None,
        identities=[X25519Identity.parse(secret)],
        recipients=[X25519Recipient.parse(pub)],
    )
    kid, key = ring.add(["s1"])
    plain.write_bytes(seal_bytes(DATA, bk.recipients_for(Mode.SHREDDABLE, keyring_key=(kid, key))))
    e = code(
        bk.rekey_header, plain, bk.keyring_identities(ring), X25519Recipient.parse(pub), sealed
    )
    assert e.code == "invalid_argument"


# ---- modes -----------------------------------------------------------------------------------


def test_mixed_modes_refused_before_any_byte(made, tmp_path):
    pub, _, sealed = made
    rec = X25519Recipient.parse(pub)
    key = (bk.new_kid(), os.urandom(32))
    bad = [
        {"mode": Mode.SHREDDABLE, "keyring_key": key, "recovery": rec},
        {"mode": Mode.SHREDDABLE, "keyring_key": key, "sealed_identity": sealed},
        {"mode": Mode.SHREDDABLE, "keyring_key": key, "extra": [rec]},
        {"mode": Mode.SHREDDABLE, "keyring_key": key, "subject_key": key},
        {"mode": Mode.SHREDDABLE},
        {"mode": Mode.PORTABLE, "recovery": rec, "sealed_identity": sealed, "keyring_key": key},
        {"mode": Mode.PORTABLE, "recovery": rec, "sealed_identity": sealed, "subject_key": key},
        {"mode": Mode.PORTABLE},
        {
            "mode": Mode.PORTABLE | Mode.SHREDDABLE,
            "recovery": rec,
            "sealed_identity": sealed,
            "keyring_key": key,
        },
        {"mode": Mode(0)},
    ]
    out = tmp_path / "f.zip.age"
    for kw in bad:
        with pytest.raises(VaultError) as e:
            seal.SealedWriter(out, bk.recipients_for(**kw))
        assert e.value.code == "invalid_argument"
        assert not out.exists() and not Path(str(out) + ".tmp").exists()


def test_recipients_validate_keys():
    assert code(bk.KeyringRecipient, "XYZ", os.urandom(32)).code == "invalid_argument"
    assert code(bk.KeyringRecipient, bk.new_kid(), b"short").code == "invalid_argument"
    assert code(bk.SubjectRecipient, bk.new_kid(), b"short").code == "invalid_argument"
    assert (
        code(bk.IdentityRecipient, X25519Identity.generate().recipient(), b"junk").code
        == "invalid_argument"
    )


# ---- keyring ---------------------------------------------------------------------------------


@pytest.fixture
def ring_parts(tmp_path):
    ident = X25519Identity.generate()
    return {
        "live": tmp_path / "keys" / "live.age",
        "escrow": tmp_path / "bak" / "keyring.age",
        "identities": [ident],
        "recipients": [ident.recipient()],
    }


def load(parts, **over):
    return Keyring.load(**{**parts, **over})


def test_add_get_reload(ring_parts):
    r = load(ring_parts)
    assert r.source == "new" and r.gen == 0
    kid, key = r.add(["s2", "s1"])
    assert len(key) == 32 and r.get(kid) == key and r.covers(kid) == ["s1", "s2"]
    for p in ("live", "escrow"):
        assert ring_parts[p].exists()
    r2 = load(ring_parts)
    assert r2.source == "live" and r2.get(kid) == key and r2.gen == 1
    assert ring_parts["live"].read_bytes().startswith(seal.INTRO)  # ciphertext, no key in clear
    assert key not in ring_parts["live"].read_bytes()


def test_add_refuses_existing_and_shredded(ring_parts):
    r = load(ring_parts)
    kid, _ = r.add([])
    assert code(r.add, [], kid=kid).code == "invalid_argument"
    r.shred([kid], lambda c: False, "no")
    assert code(r.add, [], kid=kid).code == "invalid_argument"
    assert code(r.add, [], kid="NOT-A-KID").code == "invalid_argument"


def test_shred_both_copies_and_open_errors(ring_parts):
    r = load(ring_parts)
    keep, kkey = r.add(["a"])
    gone, gkey = r.add(["b"])
    f_gone = seal_bytes(DATA, bk.recipients_for(Mode.SHREDDABLE, keyring_key=(gone, gkey)))
    f_keep = seal_bytes(DATA, bk.recipients_for(Mode.SHREDDABLE, keyring_key=(keep, kkey)))
    ids = bk.keyring_identities(r)
    assert open_bytes(f_gone, ids) == DATA
    assert r.shred([gone, "0" * 16], lambda c: False, "x") == [gone]
    for p in ("live", "escrow"):
        r2 = load(
            ring_parts,
            live=ring_parts["live"] if p == "live" else tmp_missing(ring_parts),
            escrow=ring_parts["escrow"] if p == "escrow" else None,
        )
        assert r2.kids() == [keep] and r2.shredded == {gone: date.today().isoformat()}
    e = code(open_bytes, f_gone, ids)
    assert e.code == "sealed_shredded" and date.today().isoformat() in str(e)
    assert open_bytes(f_keep, ids) == DATA
    other = bk.keyring_identities(
        load(ring_parts, live=ring_parts["live"].with_name("n.age"), escrow=None)
    )
    e = code(open_bytes, f_keep, other)
    assert e.code == "sealed_needs_keyring"


def tmp_missing(parts):
    return parts["live"].with_name("absent.age")


def test_hold_refusal_changes_nothing(ring_parts):
    r = load(ring_parts)
    a, _ = r.add(["free"])
    b, _ = r.add(["held-space"])
    before = (ring_parts["live"].read_bytes(), ring_parts["escrow"].read_bytes())
    seen = []

    def hold(covers):
        seen.append(covers)
        return covers == ["held-space"]

    e = code(r.shred, [a, b], hold, "Held by legal hold.")
    assert e.code == "held" and str(e) == "Held by legal hold."
    assert (ring_parts["live"].read_bytes(), ring_parts["escrow"].read_bytes()) == before
    assert r.kids() == sorted([a, b]) or set(r.kids()) == {a, b}
    assert r.shredded == {} and load(ring_parts).shredded == {}
    assert ["free"] in seen  # every kid is checked


def test_crash_between_copies(ring_parts):
    r = load(ring_parts)
    kid1, _ = r.add(["a"])
    real = Keyring._write
    calls = []

    def flaky(path, blob):
        calls.append(path)
        if path == ring_parts["escrow"]:
            raise OSError("disk gone")
        real(path, blob)

    with mock.patch.object(Keyring, "_write", staticmethod(flaky)), pytest.raises(OSError):
        r.add(["b"])
    assert calls[-1] == ring_parts["escrow"]
    live, escrow = load(ring_parts, escrow=None), load(ring_parts, live=tmp_missing(ring_parts))
    assert live.gen == 2 and escrow.gen == 1  # both loadable; live is newer
    both = load(ring_parts)
    assert both.source == "live" and both.gen == 2 and len(both.kids()) == 2
    # live lost: the escrow copy is used and says so
    ring_parts["live"].unlink()
    only = load(ring_parts)
    assert only.source == "escrow" and only.kids() == [kid1]
    # a damaged live copy does not hide a good escrow copy
    ring_parts["live"].write_bytes(b"garbage")
    assert load(ring_parts).source == "escrow"
    ring_parts["escrow"].write_bytes(b"garbage")
    assert code(load, ring_parts).code == "sealed_damaged"


def test_failed_live_write_keeps_old_state(ring_parts):
    r = load(ring_parts)
    r.add(["a"])
    with (
        mock.patch.object(Keyring, "_write", staticmethod(mock.Mock(side_effect=OSError))),
        pytest.raises(OSError),
    ):
        r.add(["b"])
    assert len(r.kids()) == 1 and r.gen == 1  # the key the caller never got is not recorded


def test_wrong_identity_cannot_load(ring_parts):
    load(ring_parts).add(["a"])
    assert code(load, ring_parts, identities=[X25519Identity.generate()]).code == "sealed_wrong_key"


def test_subject_key(ring_parts):
    r = load(ring_parts)
    uid, sk = r.add(["u-1"], kid=bk.new_kid())
    a = seal_bytes(b"A" * 100, bk.recipients_for(Mode.SHREDDABLE, subject_key=(uid, sk)))
    b = seal_bytes(b"B" * 100, bk.recipients_for(Mode.SHREDDABLE, subject_key=(uid, sk)))
    sts = [seal._parse_header(__import__("io").BytesIO(x))[0][0] for x in (a, b)]
    assert [s.type for s in sts] == ["keepfold-subject"] * 2 and sts[0].args[2] != sts[1].args[2]
    ids = bk.keyring_identities(r)
    assert open_bytes(a, ids) == b"A" * 100 and open_bytes(b, ids) == b"B" * 100
    r.shred([uid], lambda c: False, "x")
    assert code(open_bytes, a, ids).code == "sealed_shredded"
    assert code(open_bytes, b, ids).code == "sealed_shredded"
    # a keyring-type stanza and a subject-type stanza with the same kid are different types
    assert code(open_bytes, a, bk.keyring_identities(load(ring_parts))).code == "sealed_shredded"


# ---- KMS -------------------------------------------------------------------------------------


class FakeKms:
    provider = "fake"
    _k = ChaCha20Poly1305(bytes(range(32)))

    def ref(self) -> str:
        return "fake-key-1"

    def wrap(self, file_key: bytes, context: bytes) -> bytes:
        return self._k.encrypt(bytes(12), file_key, context)

    def unwrap(self, blob: bytes, context: bytes) -> bytes:
        return self._k.decrypt(bytes(12), blob, context)


class KmsRecipient:  # the stanza T5a will own; here it only proves the registry carries one
    def __init__(self, w):
        self.w = w

    def wrap(self, file_key):
        return Stanza(("keepfold-kms", self.w.provider, "ref"), self.w.wrap(file_key, b"ctx"))


class KmsIdentity:
    stanza_type = "keepfold-kms"

    def unwrap(self, st):
        return bk.kms(st.args[1]).unwrap(st.body, b"ctx")


def test_kms_needs_business():
    with mock.patch.object(bk, "entry_points", return_value=[]):
        e = code(bk.kms, "aws")
    assert e.code == "sealed_kms"
    assert str(e) == "This backup needs Keepfold Business to reach its key service."


def test_kms_fake_adapter_round_trip(made):
    ep = mock.Mock()
    ep.name = "fake"
    ep.load.return_value = FakeKms
    with mock.patch.object(bk, "entry_points", return_value=[ep]):
        assert isinstance(bk.kms("fake"), FakeKms)
        pub, secret, sealed = made
        rcp = bk.recipients_for(
            Mode.PORTABLE,
            recovery=X25519Recipient.parse(pub),
            sealed_identity=sealed,
            extra=[KmsRecipient(FakeKms())],
        )
        blob = seal_bytes(DATA, rcp)
        assert open_bytes(blob, [KmsIdentity()]) == DATA  # the KMS alone
        assert open_bytes(blob, [X25519Identity.parse(secret)]) == DATA  # or the recovery key
    with mock.patch.object(bk, "entry_points", return_value=[]):
        assert code(open_bytes, blob, [KmsIdentity()]).code == "sealed_kms"


# ---- properties ------------------------------------------------------------------------------


@given(st.text(max_size=1500))
def test_prop_validate_is_nfc_stable_and_rule_exact(p):
    try:
        v = bk.validate_passphrase(p)
    except VaultError as e:
        assert e.code == "invalid_argument" and str(e) in MESSAGES
        return
    n = unicodedata.normalize("NFC", p)
    assert v == n == bk.validate_passphrase(unicodedata.normalize("NFD", p))
    assert len(n) >= 14 and len(set(n)) >= 6 and len(n.encode()) <= 1024


@settings(max_examples=40, deadline=None)
@given(
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=32, max_size=32),
    st.sampled_from([bk.KeyringRecipient, bk.SubjectRecipient]),
)
def test_prop_stanza_round_trip(fk, key, cls):
    kid = bk.new_kid()
    ring = mock.Mock()
    ring.get.return_value = key
    st_ = cls(kid, key).wrap(fk)
    ident = bk.keyring_identities(ring)[0 if cls is bk.KeyringRecipient else 1]
    assert ident.unwrap(st_) == fk and ident.stanza_type == st_.type
    assert len(st_.body) == 32  # well under seal.py's stanza body limit


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.one_of(st.just(None), st.integers(0, 5)), max_size=12))
def test_prop_keyring_model(ops):
    """add (None) or shred the n-th live kid; a reload from either copy agrees with a model, and
    no key is ever both live and shredded."""
    ident = X25519Identity.generate()
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMP")) as d:
        d = Path(d)
        parts = {
            "live": d / "l.age",
            "escrow": d / "e.age",
            "identities": [ident],
            "recipients": [ident.recipient()],
        }
        r = Keyring.load(**parts)
        live: dict[str, bytes] = {}
        gone: set[str] = set()
        for op in ops:
            if op is None:
                kid, key = r.add(["s"])
                live[kid] = key
            elif live:
                kid = sorted(live)[op % len(live)]
                r.shred([kid], lambda c: False, "x")
                gone.add(kid)
                del live[kid]
        for p in ({"escrow": None}, {"live": d / "none.age"}):
            if not ops:
                break
            back = Keyring.load(**{**parts, **p})
            assert {k: back.get(k) for k in back.kids()} == live
            assert set(back.shredded) == gone and not set(back.kids()) & gone
