"""The age v1 container (keepfold.seal): round trips, tamper and truncation, hostile limits, the
three error codes, Bech32 keys, and the zipfile path that backups use."""

import io
import os
import random
import time
import zipfile
from unittest import mock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import seal
from keepfold.seal import (
    CHUNK,
    CT,
    ScryptIdentity,
    ScryptRecipient,
    SealedReader,
    SealedWriter,
    Stanza,
    X25519Identity,
    X25519Recipient,
    open_bytes,
    seal_bytes,
    verify,
)
from keepfold.vault import VaultError

BOUNDARY_SIZES = [0, 1, 65535, 65536, 65537, 2 * 65536, 3 * 65536 + 1]
PASSPHRASE = "correct horse battery staple"


def data_of(n: int) -> bytes:
    return random.Random(n).randbytes(n)


def code_of(fn, *a) -> str:
    with pytest.raises(VaultError) as e:
        fn(*a)
    return e.value.code


def xpair():
    ident = X25519Identity.generate()
    return ident, ident.recipient()


def build(stanzas, file_key, chunks):
    """A container with a chosen header and chunks [(plaintext, last_flag)]: for hostile files."""
    nonce = os.urandom(16)
    aead = ChaCha20Poly1305(seal._hkdf(file_key, nonce, b"payload"))
    body = b"".join(
        aead.encrypt(seal._nonce(i, last), pt, None) for i, (pt, last) in enumerate(chunks)
    )
    return seal._header(stanzas, file_key) + nonce + body


# ---- round trips ------------------------------------------------------------------------------


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.one_of(st.sampled_from(BOUNDARY_SIZES), st.integers(0, 3 * 65536 + 1)))
def test_round_trip_x25519(n):
    ident, rec = xpair()
    other_ident, other_rec = xpair()
    data = data_of(n)
    assert open_bytes(seal_bytes(data, [rec]), [ident]) == data
    blob = seal_bytes(data, [rec, other_rec])  # several recipients: either identity opens it
    assert open_bytes(blob, [ident]) == data
    assert open_bytes(blob, [other_ident]) == data


@settings(max_examples=12, deadline=None)
@given(st.one_of(st.sampled_from(BOUNDARY_SIZES), st.integers(0, 3 * 65536 + 1)))
def test_round_trip_scrypt(n):
    data = data_of(n)
    blob = seal_bytes(data, [ScryptRecipient(PASSPHRASE, log2n=10)])
    assert open_bytes(blob, [ScryptIdentity(PASSPHRASE)]) == data
    assert (
        open_bytes(
            seal_bytes(data, [ScryptRecipient(PASSPHRASE.encode(), 10)]),
            [ScryptIdentity(PASSPHRASE)],
        )
        == data
    )


def test_scrypt_default_is_18():
    assert seal.SCRYPT_LOG2N == 18
    seen = []

    def fake(pw, salt, log2n):
        seen.append(log2n)
        return bytes(32)

    with mock.patch.object(seal, "_scrypt", fake):
        blob = seal_bytes(b"", [ScryptRecipient("p")])
    assert seen == [18]
    assert blob.split(b"\n")[1].endswith(b" 18")


@settings(max_examples=25, deadline=None)
@given(
    st.lists(st.integers(0, 3 * CHUNK), max_size=6), st.sampled_from([bytes, bytearray, memoryview])
)
def test_piecewise_writes_match_one_shot(sizes, kind):
    """Writes of any size and buffer type (the encoder seals from the caller's buffer) give the same
    plaintext as one write, and a chunk that must wait is never sealed as non-last."""
    ident, rec = xpair()
    parts = [data_of(n + 1000 * i) for i, n in enumerate(sizes)]
    out: list[bytes] = []
    enc = seal._Encoder([rec], out.append)
    for p in parts:
        enc.write(kind(p))
    enc.finish()
    assert open_bytes(b"".join(out), [ident]) == b"".join(parts)


def test_full_size_last_chunk_is_flagged_last():
    ident, rec = xpair()
    blob = seal_bytes(data_of(CHUNK), [rec])
    hdr = seal._parse_header(io.BytesIO(blob))[3]
    assert len(blob) == hdr + 16 + CT  # one full chunk, nothing after it
    assert open_bytes(blob, [ident]) == data_of(CHUNK)


def test_file_key_and_nonce_are_fresh():
    ident, rec = xpair()
    a, b = seal_bytes(b"same", [rec]), seal_bytes(b"same", [rec])
    assert a != b
    assert open_bytes(a, [ident]) == open_bytes(b, [ident]) == b"same"


# ---- truncation and tampering -----------------------------------------------------------------


def sealed_3chunks():
    ident, rec = xpair()
    data = data_of(2 * CHUNK + 100)
    return ident, data, seal_bytes(data, [rec])


def test_every_truncation_is_refused_with_no_plaintext(tmp_path):
    ident, data, blob = sealed_3chunks()
    hdr = seal._parse_header(io.BytesIO(blob))[3]
    cuts = set(range(0, hdr + 40)) | {len(blob) - 1, len(blob) - 17, len(blob) - 100}
    for k in range(1, 3):  # at and around each chunk boundary
        edge = hdr + 16 + k * CT
        cuts |= {edge - 2, edge - 1, edge, edge + 1, edge + 15, edge + 16, edge + 17}
    cuts |= set(random.Random(1).sample(range(len(blob)), 40))
    cuts = {c for c in cuts if 0 <= c < len(blob)}
    p = tmp_path / "t.age"
    for c in sorted(cuts):
        assert code_of(open_bytes, blob[:c], [ident]) == "sealed_damaged", c
    for c in (0, 10, hdr + 5, hdr + 16 + CT, hdr + 16 + 2 * CT):
        p.write_bytes(blob[:c])
        with pytest.raises(VaultError) as e:  # fails at open: no reader exists to return a byte
            SealedReader(p, [ident])
        assert e.value.code == "sealed_damaged"


def test_flips_in_every_part_are_refused():
    ident, data, blob = sealed_3chunks()
    hdr, nl = seal._parse_header(io.BytesIO(blob))[3], blob.index(b"\n---")
    pos = {
        "header": list(range(0, nl + 4)),
        "mac": list(range(nl + 5, hdr)),
        "nonce": list(range(hdr, hdr + 16)),
    }
    for name, where in pos.items():
        for i in where:
            bad = bytearray(blob)
            bad[i] ^= 0x01
            with pytest.raises(VaultError) as e:
                open_bytes(bytes(bad), [ident])
            assert e.value.code.startswith("sealed_"), (name, i)
            if name != "header":
                assert e.value.code == "sealed_damaged", (name, i)
    for k in range(3):
        start = hdr + 16 + k * CT
        end = start + (CT if k < 2 else 116)
        for i in (start, start + 1, start + 5000, end - 1):
            if i >= end:
                continue
            bad = bytearray(blob)
            bad[i] ^= 0x80
            assert code_of(open_bytes, bytes(bad), [ident]) == "sealed_damaged", (k, i)


def test_swapped_dropped_appended_chunks():
    ident, data, blob = sealed_3chunks()
    hdr = seal._parse_header(io.BytesIO(blob))[3] + 16
    c0, c1, c2 = blob[hdr : hdr + CT], blob[hdr + CT : hdr + 2 * CT], blob[hdr + 2 * CT :]
    for bad in (
        blob[:hdr] + c1 + c0 + c2,  # swapped pair
        blob[:hdr] + c0 + c2,  # dropped middle
        blob + b"\x00",  # bytes after the last chunk
        blob + c0,
    ):
        assert code_of(open_bytes, bad, [ident]) == "sealed_damaged"


def test_empty_last_chunk_after_full_chunk_is_refused():
    fk = os.urandom(16)
    ident, rec = xpair()
    st_ = [rec.wrap(fk)]
    assert (
        code_of(open_bytes, build(st_, fk, [(b"x" * CHUNK, False), (b"", True)]), [ident])
        == "sealed_damaged"
    )
    assert (
        code_of(open_bytes, build(st_, fk, [(b"", False), (b"abc", True)]), [ident])
        == "sealed_damaged"
    )
    assert open_bytes(build(st_, fk, [(b"", True)]), [ident]) == b""  # an empty payload is fine
    assert open_bytes(build(st_, fk, [(b"x" * CHUNK, True)]), [ident]) == b"x" * CHUNK


# ---- hostile headers --------------------------------------------------------------------------


def test_scrypt_must_be_alone():
    with pytest.raises(VaultError) as e:
        seal_bytes(b"x", [ScryptRecipient("p", 10), xpair()[1]])
    assert e.value.code == "invalid_argument"
    with pytest.raises(VaultError):
        seal_bytes(b"x", [xpair()[1], ScryptRecipient("p", 10)])
    fk = os.urandom(16)
    ident, rec = xpair()
    sc = Stanza(("scrypt", seal._b64e(os.urandom(16)).decode(), "10"), os.urandom(32))
    blob = build([sc, rec.wrap(fk)], fk, [(b"x", True)])
    assert code_of(open_bytes, blob, [ident, ScryptIdentity("p")]) == "sealed_damaged"


@pytest.mark.parametrize("log2n", ["9", "23", "0", "010", "99999", "x", "-1"])
def test_scrypt_work_factor_refused_before_scrypt_runs(log2n):
    fk = os.urandom(16)
    sc = Stanza(("scrypt", seal._b64e(os.urandom(16)).decode(), log2n), os.urandom(32))
    blob = build([sc], fk, [(b"x", True)])
    with mock.patch.object(seal, "_scrypt") as kdf:
        assert code_of(open_bytes, blob, [ScryptIdentity("p")]) == "sealed_damaged"
    kdf.assert_not_called()


def test_scrypt_limits_inclusive():
    for n in (10, 22):  # accepted: the KDF is reached
        fk = os.urandom(16)
        sc = Stanza(("scrypt", seal._b64e(os.urandom(16)).decode(), str(n)), os.urandom(32))
        with mock.patch.object(seal, "_scrypt", return_value=bytes(32)) as kdf:
            assert (
                code_of(open_bytes, build([sc], fk, [(b"x", True)]), [ScryptIdentity("p")])
                == "sealed_wrong_key"
            )
        kdf.assert_called_once()
    for n in (9, 23):
        with pytest.raises(VaultError):
            ScryptRecipient("p", n)


def test_header_limits():
    fk, (ident, rec) = os.urandom(16), xpair()
    many = [Stanza((f"t{i}",), b"") for i in range(33)]
    assert (
        code_of(open_bytes, build(many + [rec.wrap(fk)], fk, [(b"x", True)]), [ident])
        == "sealed_damaged"
    )
    just = [Stanza((f"t{i}",), b"") for i in range(31)]
    assert open_bytes(build(just + [rec.wrap(fk)], fk, [(b"x", True)]), [ident]) == b"x"
    big = Stanza(("x" * (65 * 1024),), b"")
    assert (
        code_of(open_bytes, build([big, rec.wrap(fk)], fk, [(b"x", True)]), [ident])
        == "sealed_damaged"
    )
    body = Stanza(("fat",), os.urandom(70 * 1024))
    assert (
        code_of(open_bytes, build([body, rec.wrap(fk)], fk, [(b"x", True)]), [ident])
        == "sealed_damaged"
    )


def test_unknown_stanza_types_are_skipped():
    fk, (ident, rec) = os.urandom(16), xpair()
    unknown = Stanza(("future-thing", "arg"), os.urandom(50))
    blob = build([unknown, rec.wrap(fk)], fk, [(b"hello", True)])
    assert open_bytes(blob, [ident]) == b"hello"
    assert code_of(open_bytes, build([unknown], fk, [(b"x", True)]), [ident]) == "sealed_no_key"


def test_strict_base64():
    assert seal._b64d(b"") == b"" and seal._b64d("QQ") == b"A"
    for bad in (b"QQ==", b"QR", b"Q", b"QQ=", b"Q Q", b"QQ-_", b"QQ\n"):
        assert code_of(seal._b64d, bad) == "sealed_damaged", bad
    ident, rec = xpair()
    blob = seal_bytes(b"x", [rec])
    line = blob.split(b"\n")[1]  # '-> X25519 <share>': pad the share
    assert code_of(open_bytes, blob.replace(line, line + b"="), [ident]) == "sealed_damaged"


def test_unwrapped_key_must_pass_the_header_mac():
    fk, (ident, rec) = os.urandom(16), xpair()
    blob = build([rec.wrap(fk)], fk, [(b"x", True)])
    mac_at = blob.index(b"\n--- ") + 5
    bad = blob[:mac_at] + (b"A" if blob[mac_at : mac_at + 1] != b"A" else b"B") + blob[mac_at + 1 :]
    assert code_of(open_bytes, bad, [ident]) == "sealed_damaged"


def test_custom_stanza_type_plugs_in():
    class Rec:
        def wrap(self, file_key):
            return Stanza(("keepfold-test", "a"), bytes(a ^ 0x5A for a in file_key))

    class Ident:
        stanza_type = "keepfold-test"

        def unwrap(self, st_):
            return bytes(a ^ 0x5A for a in st_.body)

    assert open_bytes(seal_bytes(b"plug", [Rec()]), [Ident()]) == b"plug"


# ---- error codes ------------------------------------------------------------------------------


def test_error_codes_and_no_secrets_in_messages():
    ident, rec = xpair()
    other, _ = xpair()
    x_blob = seal_bytes(b"x", [rec])
    s_blob = seal_bytes(b"x", [ScryptRecipient(PASSPHRASE, 10)])
    secrets = [PASSPHRASE, "wrong-pass-123", ident.secret_string(), other.secret_string()]
    cases = [
        (x_blob, [other], "sealed_wrong_key"),
        (x_blob, [], "sealed_no_key"),
        (x_blob, [ScryptIdentity("wrong-pass-123")], "sealed_no_key"),
        (s_blob, [ScryptIdentity("wrong-pass-123")], "sealed_wrong_key"),
        (s_blob, [other], "sealed_no_key"),
        (s_blob[:-1], [ScryptIdentity(PASSPHRASE)], "sealed_damaged"),
    ]
    for blob, ids, want in cases:
        with pytest.raises(VaultError) as e:
            open_bytes(blob, ids)
        assert e.value.code == want
        text = str(e.value) + repr(e.value.args)
        assert all(s not in text for s in secrets)
        assert ("restore FILE" in text) == (want == "sealed_no_key")
    assert ident.secret_string() not in repr(ident)
    assert PASSPHRASE not in (
        repr(ScryptIdentity(PASSPHRASE)) + repr(ScryptRecipient(PASSPHRASE, 10))
    )


# ---- Bech32 -----------------------------------------------------------------------------------


def test_bech32_known_vector_and_keys():
    assert seal._bech_encode("a", b"") == "a12uel5l"  # BIP 173 test vector
    assert seal._bech_decode("A12UEL5L", "a") == b""
    ident, rec = xpair()
    s = ident.secret_string()
    assert s.startswith("AGE-SECRET-KEY-1") and s == s.upper()
    assert str(rec).startswith("age1") and str(rec) == str(rec).lower()
    assert str(X25519Identity.parse(s).recipient()) == str(rec)
    assert X25519Identity.parse(s.lower()).secret_string() == s
    assert str(X25519Recipient.parse(str(rec))) == str(rec)
    blob = seal_bytes(b"k", [X25519Recipient.parse(str(rec))])
    assert open_bytes(blob, [X25519Identity.parse(s)]) == b"k"


def test_bech32_refusals():
    ident, rec = xpair()
    r = str(rec)
    flipped = r[:10] + ("q" if r[10] != "q" else "p") + r[11:]
    for bad in (
        flipped,
        r[:-1],
        r.upper()[:5] + r[5:],
        "age1",
        "",
        "bc1" + r[4:],
        str(rec).replace("age1", "AGE1", 1),
    ):
        with pytest.raises(VaultError):
            X25519Recipient.parse(bad)
    s = ident.secret_string()
    with pytest.raises(VaultError):
        X25519Identity.parse(s[:-2] + ("QQ" if not s.endswith("QQ") else "PP"))
    with pytest.raises(VaultError):
        X25519Identity.parse(str(rec))


def test_all_zero_shared_secret_is_refused():
    ident, rec = xpair()
    zero_pub = X25519Recipient(bytes(32))  # a low-order point gives an all-zero secret
    with pytest.raises((VaultError, ValueError)):
        zero_pub.wrap(bytes(16))
    st_ = Stanza(("X25519", seal._b64e(bytes(32)).decode()), bytes(32))
    with pytest.raises(VaultError):
        ident.unwrap(st_)


# ---- file objects and zip ---------------------------------------------------------------------


def test_writer_is_not_seekable(tmp_path):
    _, rec = xpair()
    with SealedWriter(tmp_path / "w.age", [rec]) as w:
        assert not w.seekable() and not w.readable() and w.writable()
        with pytest.raises(io.UnsupportedOperation):
            w.seek(0)
        with pytest.raises(io.UnsupportedOperation):
            w.tell()
        w.write(b"abc")
    assert not (tmp_path / "w.age.tmp").exists() and (tmp_path / "w.age").exists()
    assert w.closed
    w.close()  # idempotent


def test_failure_in_with_leaves_nothing(tmp_path):
    _, rec = xpair()
    p = tmp_path / "gone.age"
    with pytest.raises(RuntimeError):
        with SealedWriter(p, [rec]) as w:
            w.write(os.urandom(3 * CHUNK))  # chunks already flushed to the .tmp
            raise RuntimeError("boom")
    assert not p.exists() and not p.with_name("gone.age.tmp").exists()
    p.write_bytes(b"old")  # a failed rewrite keeps the old file
    with pytest.raises(RuntimeError):
        with SealedWriter(p, [rec]):
            raise RuntimeError("boom")
    assert p.read_bytes() == b"old"
    with pytest.raises(VaultError):  # a refused recipient list leaves no .tmp either
        SealedWriter(tmp_path / "n.age", [])
    assert not (tmp_path / "n.age.tmp").exists()
    w = SealedWriter(tmp_path / "a.age", [rec])
    w.abort()
    assert not (tmp_path / "a.age").exists() and not (tmp_path / "a.age.tmp").exists()


def test_zip_through_writer_and_reader(tmp_path):
    ident, rec = xpair()
    p = tmp_path / "b.age"
    big = data_of(3 * CHUNK + 12345)
    members = {"a.txt": b"hello" * 100, "dir/big.bin": big, "empty": b"", "z.md": data_of(70000)}
    with SealedWriter(p, [rec]) as w:
        with zipfile.ZipFile(w, "w") as z:
            for name, blob in members.items():
                z.writestr(
                    name,
                    blob,
                    compress_type=zipfile.ZIP_STORED
                    if name == "dir/big.bin"
                    else zipfile.ZIP_DEFLATED,
                )
    verify(p, [ident])
    with SealedReader(p, [ident]) as r:
        assert r.seekable() and r.tell() == 0
        with zipfile.ZipFile(r) as z:
            assert z.testzip() is None
            for name in reversed(list(members)):  # random access, not in write order
                assert z.read(name) == members[name]
            with z.open("dir/big.bin") as f:
                f.seek(2 * CHUNK + 7)
                assert f.read(50) == big[2 * CHUNK + 7 : 2 * CHUNK + 57]
    with SealedReader(p, [ident]) as r:
        n = r._d.length
        assert r.seek(-10, os.SEEK_END) == n - 10 and len(r.read()) == 10 and r.read(5) == b""
        assert r.seek(CHUNK - 3) == CHUNK - 3 and len(r.read(6)) == 6 and r.tell() == CHUNK + 3
        with pytest.raises(ValueError):
            r.seek(-1)
    raw = bytearray(p.read_bytes())
    raw[len(raw) // 2] ^= 1
    p.write_bytes(raw)
    assert code_of(verify, p, [ident]) == "sealed_damaged"


def test_reader_refuses_wrong_key_at_open(tmp_path):
    ident, rec = xpair()
    p = tmp_path / "k.age"
    p.write_bytes(seal_bytes(b"x", [rec]))
    assert code_of(SealedReader, p, [xpair()[0]]) == "sealed_wrong_key"
    assert code_of(SealedReader, p, []) == "sealed_no_key"
    p.write_bytes(b"not an age file at all\n")
    assert code_of(SealedReader, p, [ident]) == "sealed_damaged"


def _raw_chacha_mb_s(mb: int = 64) -> tuple[float, float]:
    """The machine's ChaCha20-Poly1305 rate on 64 KiB chunks (encrypt, decrypt), measured now."""
    aead, pt = ChaCha20Poly1305(os.urandom(32)), os.urandom(CHUNK)
    ct, n = aead.encrypt(bytes(12), pt, None), mb * 16
    t0 = time.perf_counter()
    for i in range(n):
        aead.encrypt(i.to_bytes(12, "big"), pt, None)
    t1 = time.perf_counter()
    for _ in range(n):
        aead.decrypt(bytes(12), ct, None)
    return mb / (t1 - t0), mb / (time.perf_counter() - t1)


@pytest.mark.perf
def test_perf_256mb_through_zip(tmp_path):
    """Reports seal and open MB/s through zip next to the raw cipher rate measured in the same run,
    so the ratio holds under load. No absolute floor here: the lead sets it from a quiet run."""
    ident, rec = xpair()
    p = tmp_path / "big.age"
    block = data_of(1 << 20)
    mb = 256
    raw_enc, raw_dec = _raw_chacha_mb_s()
    t0 = time.perf_counter()
    with SealedWriter(p, [rec]) as w, zipfile.ZipFile(w, "w", zipfile.ZIP_STORED) as z:
        with z.open("big", "w", force_zip64=True) as f:
            for _ in range(mb):
                f.write(block)
    t1 = time.perf_counter()
    got = 0
    with SealedReader(p, [ident]) as r, zipfile.ZipFile(r) as z, z.open("big") as f:
        while chunk := f.read(1 << 20):
            got += len(chunk)
    t2 = time.perf_counter()
    assert got == mb << 20
    seal_rate, open_rate = mb / (t1 - t0), mb / (t2 - t1)
    print(
        f"\nseal {seal_rate:.0f} MB/s ({seal_rate / raw_enc:.2f} of raw {raw_enc:.0f}), "
        f"open {open_rate:.0f} MB/s ({open_rate / raw_dec:.2f} of raw {raw_dec:.0f})"
    )
    # catches a pathological slowdown only
    assert seal_rate > 0.05 * raw_enc and open_rate > 0.05 * raw_dec
