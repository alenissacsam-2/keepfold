"""(T8): device keys, the signed device list and the sync envelope. Two simulated devices
are two temp HOMEs with credstore's file store, one shared temp vault. No real credential store,
no real ~/.keepfold."""

import base64
import contextlib
import json
import logging
from pathlib import Path
from unittest import mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import credstore, seal, tombstone
from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError

N, R = bytes(range(32)), bytes(range(32, 64))  # a fixed challenge nonce and reveal


class Device:
    def __init__(self, home: Path):
        self.home = home
        home.mkdir(parents=True)

    @contextlib.contextmanager
    def on(self):
        with mock.patch.object(Path, "home", classmethod(lambda cls: self.home)):
            credstore.use(None)
            assert credstore.is_file()
            try:
                yield self
            finally:
                credstore.use(None)

    def secrets(self) -> list[bytes]:
        with self.on():
            return [credstore.get(n) for n in (dk.SIGN_NAME, dk.SEAL_NAME)]

    def sign_key(self) -> Ed25519PrivateKey:
        with self.on():
            return Ed25519PrivateKey.from_private_bytes(credstore.get(dk.SIGN_NAME))


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "vault").mkdir()
    return Vault(tmp_path / "vault")


@pytest.fixture
def pair(tmp_path, vault):
    """(A, B): A is the vault's first device, B is approved by A with the code both show."""
    a, b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    with a.on():
        ea = dk.enrol(vault, "Laptop")
    with b.on():
        eb = dk.enrol(vault, "Phone")
        code_b = dk.pairing_code2(eb, ea, N, R)
    with a.on():
        dk.approve(vault, eb, code_b, N, R)
    return a, b, ea, eb


def _kid(e):
    return e["kid"]


def _write(vault, recs):
    (vault.root / ".keepfold" / "devices.json").write_text(
        json.dumps({"v": 1, "records": recs}), encoding="utf-8"
    )


def _records(vault):
    return json.loads((vault.root / ".keepfold" / "devices.json").read_text("utf-8"))["records"]


def _outsider(tmp_path, name):
    """A device of another vault: (the device, its public entry)."""
    c = Device(tmp_path / "homeC")
    (tmp_path / "other").mkdir()
    with c.on():
        return c, dk.enrol(Vault(tmp_path / "other"), name)


def _resign(key, rec):
    rec = {k: v for k, v in rec.items() if k != "sig"}
    return dk._signed(key, rec)


# ---- enrolment ---------------------------------------------------------------------------------


def test_the_first_device_signs_its_own_entry(tmp_path, vault):
    a = Device(tmp_path / "homeA")
    with a.on():
        e = dk.enrol(vault, "  Laptop  ")
        devs = dk.devices(vault)
        again = dk.enrol(vault, "Laptop")
    assert again == e and e["name"] == dk.label(e["kid"])
    assert devs[0]["name"] == "Laptop"  # the name given stays on this computer
    assert len(devs) == 1 and devs[0]["kid"] == e["kid"] == dk.kid_of(e["sign_pub"])
    assert devs[0]["added_by"] == e["kid"] and devs[0]["revoked_at"] is None
    assert len(e["kid"]) == 16 and len(bytes.fromhex(e["seal_pub"])) == 32
    assert len(_records(vault)) == 1


def test_a_second_device_is_pending_until_approved_with_the_matching_code(tmp_path, vault):
    a, b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    with a.on():
        ea = dk.enrol(vault, "Laptop")
    with b.on():
        eb = dk.enrol(vault, "Phone")
        assert [d["kid"] for d in dk.devices(vault)] == [_kid(ea)]  # B writes nothing
        code = dk.pairing_code2(eb, ea, N, R)
    with a.on():
        assert dk.pairing_code2(eb, ea, N, R) == code
        rec = dk.approve(vault, eb, code, N, R)
        devs = dk.devices(vault)
    assert rec["added_by"] == _kid(ea) and [d["kid"] for d in devs] == [_kid(ea), _kid(eb)]
    with b.on():
        assert [d["name"] for d in dk.devices(vault)] == [dk.label(_kid(ea)), "Phone"]


def test_a_wrong_code_is_refused_and_writes_nothing(tmp_path, vault):
    a, b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    with a.on():
        ea = dk.enrol(vault, "Laptop")
    with b.on():
        eb = dk.enrol(vault, "Phone")
    before = (vault.root / ".keepfold" / "devices.json").read_bytes()
    good = dk.pairing_code2(eb, ea, N, R)
    bad = f"{(int(good) + 1) % 10**6:06d}"
    with a.on():
        for code in (bad, "", "12345", good + "0"):
            with pytest.raises(VaultError) as e:
                dk.approve(vault, eb, code, N, R)
            assert e.value.code == "pairing_code"
    assert (vault.root / ".keepfold" / "devices.json").read_bytes() == before


def test_an_entry_that_is_not_one_is_refused(tmp_path, vault):
    a = Device(tmp_path / "homeA")
    with a.on():
        ea = dk.enrol(vault, "Laptop")
        with pytest.raises(VaultError) as e:
            dk.approve(vault, {**ea, "kid": "0" * 16}, "000000", N, R)
        assert e.value.code == "invalid_argument"


def test_the_list_is_written_through_the_vault(tmp_path, vault):
    a = Device(tmp_path / "homeA")
    with (
        a.on(),
        mock.patch.object(Vault, "write_text", autospec=True, side_effect=Vault.write_text) as w,
    ):
        dk.enrol(vault, "Laptop")
    w.assert_called_once()


# ---- bundles -----------------------------------------------------------------------------------


def test_a_bundle_for_two_devices_opens_on_each(pair, vault):
    a, b, ea, eb = pair
    with a.on():
        blob, sig = dk.seal_for_devices(vault, b"hello pages", "pages")
        assert dk.open_from_device(vault, blob, sig, _kid(ea), "pages") == b"hello pages"
    with b.on():
        assert dk.open_from_device(vault, blob, sig, _kid(ea), "pages") == b"hello pages"
        blob2, sig2 = dk.seal_for_devices(vault, b"from b", "events")
    with a.on():
        assert dk.open_from_device(vault, blob2, sig2, _kid(eb), "events") == b"from b"


def test_a_revoked_device_cannot_open_a_later_bundle_but_keeps_an_earlier_one(pair, vault):
    a, b, ea, eb = pair
    with a.on():
        early, early_sig = dk.seal_for_devices(vault, b"before", "events")
        dk.revoke(vault, _kid(eb))
        late, late_sig = dk.seal_for_devices(vault, b"after", "events")
        assert dk.open_from_device(vault, late, late_sig, _kid(ea), "events") == b"after"
        assert [d["revoked_at"] is None for d in dk.devices(vault)] == [True, False]
    with b.on():
        with pytest.raises(VaultError) as e:
            dk.open_from_device(vault, late, late_sig, _kid(ea), "events")
        assert e.value.code == "sealed_wrong_key"
        # the stated limit: revocation does not reach back
        assert dk.open_from_device(vault, early, early_sig, _kid(ea), "events") == b"before"
        with pytest.raises(VaultError) as e:  # and it can no longer seal for the others
            dk.seal_for_devices(vault, b"x", "events")
        assert e.value.code == "device_not_enrolled"


def test_a_revocation_is_a_new_record_and_the_last_device_stays(pair, vault):
    a, b, ea, eb = pair
    before = _records(vault)
    with a.on():
        dk.revoke(vault, _kid(eb))
        after = _records(vault)
        assert after[:2] == before and len(after) == 3  # nothing edited
        for kid in (_kid(eb), "f" * 16):
            with pytest.raises(VaultError) as e:
                dk.revoke(vault, kid)
            assert e.value.code == "invalid_argument"
        with pytest.raises(VaultError) as e:  # A is the last unrevoked device
            dk.revoke(vault, _kid(ea))
        assert e.value.code == "invalid_argument"
        with pytest.raises(VaultError) as e:  # B cannot come back with the same keys
            dk.approve(vault, eb, dk.pairing_code2(eb, ea, N, R), N, R)
        assert e.value.code == "device_revoked"


def test_a_forged_unknown_or_revoked_signer_or_wrong_kind_is_refused_before_decryption(
    pair, vault, tmp_path
):
    a, b, ea, eb = pair
    c = Device(tmp_path / "homeC")  # never enrolled
    with c.on():
        stranger = dk.enrol(vault, "Stranger")
        c_sign = c.sign_key()
    with a.on():
        blob, sig = dk.seal_for_devices(vault, b"data", "pages")
        forged = bytes([sig[0] ^ 1]) + sig[1:]
        digest = dk._digest("pages", blob)
        with mock.patch.object(seal, "open_bytes") as opened:
            for bad_blob, bad_sig, kid, kind, code in [
                (blob, forged, _kid(ea), "pages", "bundle_signature"),
                (blob, sig[:-1], _kid(ea), "pages", "bundle_signature"),
                (blob + b"x", sig, _kid(ea), "pages", "bundle_signature"),
                (blob, sig, _kid(ea), "events", "bundle_signature"),  # kind mismatch
                (blob, c_sign.sign(digest), _kid(stranger), "pages", "bundle_signer"),
                (blob, sig, "0" * 16, "pages", "bundle_signer"),
            ]:
                with pytest.raises(VaultError) as e:
                    dk.open_from_device(vault, bad_blob, bad_sig, kid, kind)
                assert e.value.code == code
            with pytest.raises(VaultError) as e:
                dk.open_from_device(vault, blob, sig, _kid(ea), "nonsense")
            assert e.value.code == "invalid_argument"
            opened.assert_not_called()
        assert dk.open_from_device(vault, blob, sig, _kid(ea), "pages") == b"data"
    with b.on():
        b_blob, b_sig = dk.seal_for_devices(vault, b"from b", "pages")
    with a.on():
        dk.revoke(vault, _kid(eb))
        with mock.patch.object(seal, "open_bytes") as opened:
            with pytest.raises(VaultError) as e:
                dk.open_from_device(vault, b_blob, b_sig, _kid(eb), "pages")
            assert e.value.code == "bundle_signer"
            opened.assert_not_called()


# ---- the list refuses what does not verify -----------------------------------------------------


def _refused(vault):
    with pytest.raises(VaultError) as e:
        dk.devices(vault)
    assert e.value.code == "devices_damaged"
    with pytest.raises(VaultError) as e:
        dk.seal_for_devices(vault, b"x", "pages")
    assert e.value.code == "devices_damaged"


def test_a_tampered_entry_refuses_the_whole_list(pair, vault):
    recs = _records(vault)
    for i, field, value in [
        (1, "name", "Evil"),
        (0, "name", "Evil"),
        (1, "added_by", "0" * 16),
        (1, "revoked_at", "2030-01-01T00:00:00Z"),
        (1, "seal_pub", "1" * 64),
        (1, "sig", "0" * 128),
    ]:
        bad = [dict(r) for r in recs]
        bad[i][field] = value
        _write(vault, bad)
        _refused(vault)
    bad = [dict(r) for r in recs]
    bad[1]["extra"] = 1
    _write(vault, bad)
    _refused(vault)
    _write(vault, recs[1:])  # the first device is missing: B's signer is unknown
    _refused(vault)
    (vault.root / ".keepfold" / "devices.json").write_text("{not json", encoding="utf-8")
    _refused(vault)
    _write(vault, recs)
    assert len(dk.devices(vault)) == 2


def test_an_entry_signed_by_an_unknown_device_refuses_the_list(tmp_path, pair, vault):
    a, b, ea, eb = pair
    c, ec = _outsider(tmp_path, "Stranger")
    c_sign = c.sign_key()
    rec = {**ec, "added_by": _kid(ec), "added_at": "2030-01-01T00:00:00Z", "revoked_at": None}
    _write(vault, [*_records(vault), dk._signed(c_sign, rec)])
    _refused(vault)


def test_an_entry_signed_by_a_device_revoked_earlier_refuses_the_list(tmp_path, pair, vault):
    a, b, ea, eb = pair
    with a.on():
        dk.revoke(vault, _kid(eb))
    c, ec = _outsider(tmp_path, "Third")
    rec = {**ec, "added_by": _kid(eb), "added_at": "2030-01-01T00:00:00Z", "revoked_at": None}
    _write(vault, [*_records(vault), dk._signed(b.sign_key(), rec)])
    _refused(vault)
    # the same entry signed by A, before B's revocation record, is fine; after it, B is not
    recs = _records(vault)[:-1]
    ok = [*recs[:2], dk._signed(b.sign_key(), rec), recs[2]]
    _write(vault, ok)
    assert [d["kid"] for d in dk.devices(vault)] == [_kid(ea), _kid(eb), _kid(ec)]


def test_a_device_added_twice_or_a_revoke_that_changes_a_field_refuses_the_list(pair, vault):
    a, b, ea, eb = pair
    recs = _records(vault)
    with a.on():
        dup = _resign(a.sign_key(), {**recs[1], "added_by": _kid(ea)})
    _write(vault, [*recs, dup])
    _refused(vault)
    with a.on():
        rev = _resign(
            a.sign_key(),
            {
                **recs[1],
                "added_by": _kid(ea),
                "name": "Renamed",
                "revoked_at": "2030-01-01T00:00:00Z",
            },
        )
    _write(vault, [*recs, rev])
    _refused(vault)


# ---- the keys bundle ---------------------------------------------------------------------------


def test_a_keys_bundle_imports_the_redaction_keys(pair, vault):
    a, b, ea, eb = pair
    with a.on():
        tombstone._mint()
        mine = tombstone.keys()
        blob, sig = dk.send_keys(vault)
    assert len(mine) == 1 and mine[0] not in blob
    with b.on():
        assert tombstone.keys() == ()
        ids = dk.receive_keys(vault, blob, sig, _kid(ea))
        assert tombstone.keys() == mine and ids == [tombstone.key_id(mine[0])]
        # a bundle of another kind does not import as keys
        pb, ps = dk.seal_for_devices(vault, b"x" * tombstone.KEY_BYTES, "pages")
        with pytest.raises(VaultError):
            dk.receive_keys(vault, pb, ps, _kid(eb))
        assert tombstone.keys() == mine


def test_a_device_without_keys_has_nothing_to_send(pair, vault):
    a, *_ = pair
    with a.on(), pytest.raises(VaultError) as e:
        dk.send_keys(vault)
    assert e.value.code == "no_keys"


# ---- properties --------------------------------------------------------------------------------

HEX = st.binary(min_size=32, max_size=32).map(bytes.hex)
ENTRY = st.fixed_dictionaries({"sign_pub": HEX, "seal_pub": HEX})


@settings(suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(ENTRY, ENTRY)
def test_the_pairing_code_is_always_six_digits(g, h):
    code = dk.pairing_code2(g, h, N, R)
    assert len(code) == 6 and code.isdigit()


def test_the_pairing_code_depends_on_every_byte_of_the_nonce_and_the_reveal(tmp_path):
    g = {"sign_pub": "11" * 32, "seal_pub": "22" * 32}
    h = {"sign_pub": "33" * 32, "seal_pub": "44" * 32}
    base = dk.pairing_code2(g, h, N, R)
    seen = {base}
    for i in range(32):
        n2, r2 = bytearray(N), bytearray(R)
        n2[i] ^= 1
        r2[i] ^= 1
        seen |= {dk.pairing_code2(g, h, bytes(n2), R), dk.pairing_code2(g, h, N, bytes(r2))}
    assert len(seen) > 60  # 65 inputs, 6 digits each: a handful of collisions at most
    assert dk.pairing_code2(g, h, N, R) != dk.pairing_code2(h, g, N, R)  # roles matter
    for k in ("sign_pub", "seal_pub"):
        assert dk.pairing_code2({**g, k: "55" * 32}, h, N, R) != base


def test_the_commitment_binds_the_entry_name_and_keys_and_the_secret():
    e = {"kid": "a" * 16, "sign_pub": "11" * 32, "seal_pub": "22" * 32, "name": "Phone"}
    base = dk.pairing_commit(e, R)
    assert len(base) == 64 and int(base, 16) >= 0
    assert dk.pairing_commit({**e, "name": "Phones"}, R) != base
    assert dk.pairing_commit({**e, "seal_pub": "23" * 32}, R) != base
    assert dk.pairing_commit(e, bytes(32)) != base


JSON = st.recursive(
    st.none() | st.booleans() | st.integers(-(10**9), 10**9) | st.text(),
    lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(), c, max_size=3),
    max_leaves=10,
)


@settings(suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(st.dictionaries(st.text(), JSON, max_size=6))
def test_the_canonical_form_round_trips_and_ignores_key_order(d):
    raw = dk.canonical(d)
    assert json.loads(raw.decode("utf-8")) == d
    assert dk.canonical(dict(reversed(list(d.items())))) == raw


def test_the_canonical_form_is_sorted_compact_utf8():
    assert dk.canonical({"b": 1, "a": ["é", None]}) == '{"a":["é",null],"b":1}'.encode()


# ---- no private bytes anywhere -----------------------------------------------------------------


def test_no_private_key_in_the_list_an_error_or_a_log(pair, vault, tmp_path, caplog):
    a, b, ea, eb = pair
    caplog.set_level(logging.DEBUG)
    texts = [(vault.root / ".keepfold" / "devices.json").read_bytes()]
    with a.on():
        tombstone._mint()
        red = tombstone.keys()[0]
        blob, sig = dk.seal_for_devices(vault, b"payload-plaintext", "pages")
        kblob, ksig = dk.send_keys(vault)
        texts += [blob, kblob]
        for call in (
            lambda: dk.open_from_device(vault, blob, sig, "0" * 16, "pages"),
            lambda: dk.open_from_device(vault, blob, sig, _kid(ea), "keys"),
            lambda: dk.approve(vault, eb, "000000", N, R),
            lambda: dk.revoke(vault, "f" * 16),
        ):
            with pytest.raises(VaultError) as e:
                call()
            texts.append(str(e.value).encode())
    with b.on(), pytest.raises(VaultError) as e:
        dk.open_from_device(vault, kblob, ksig, _kid(ea), "pages")
    texts.append(str(e.value).encode())
    texts.append(caplog.text.encode())
    secrets = [*a.secrets(), *b.secrets(), red, b"payload-plaintext"]
    texts.append((vault.root / ".keepfold" / "devices.json").read_bytes())
    for s in secrets:
        for t in texts:
            assert s not in t and s.hex().encode() not in t and base64.b64encode(s) not in t
