"""`keepfold export proof` signs its file and `keepfold verify-proof` checks it offline: a round
trip for md and html, one changed byte, a swapped or unexpected key, private topics still out, and
the exit codes (0 valid, 1 invalid, 2 unreadable)."""

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from typer.testing import CliRunner

from keepfold import credstore, devicekeys, proof_sign
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()


@pytest.fixture(autouse=True)
def _file_credstore():
    credstore.use(None)  # under pytest: a file store in the test's home, never the real one
    yield
    credstore.use(None)


def _grade(root, concept):
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="external",
        fields={"object": f"concept:{concept}", "verdict": "correct", "hints": 0},
    )


def _export(root, tmp_path, fmt):
    out = tmp_path / "work" / f"proof.{fmt}"
    out.parent.mkdir(exist_ok=True)
    r = runner.invoke(
        app, ["export", "proof", "--format", fmt, "--out", str(out), "--vault", str(root)]
    )
    assert r.exit_code == 0, r.output
    return out


def _verify(path, *extra):
    return runner.invoke(app, ["verify-proof", str(path), *extra])


@pytest.mark.parametrize("fmt", ["md", "html"])
def test_round_trip(root, tmp_path, fmt):
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, fmt)
    r = _verify(out, "--kid", devicekeys.my_kid())
    assert r.exit_code == 0, r.output
    assert "valid" in r.output and devicekeys.my_kid() in r.output
    assert "does not show the learning is real" in r.output
    if fmt == "html":
        assert "default-src 'none'" in out.read_text("utf-8") and "<script" not in out.read_text()


@pytest.mark.parametrize("fmt", ["md", "html"])
def test_any_changed_byte_in_the_signed_content_fails(root, tmp_path, fmt):
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, fmt)
    data = out.read_bytes()
    body_end = data.rfind(proof_sign.MARK)
    for i in (0, data.index(b"Two pointers"), body_end - 1):  # first, middle, last content byte
        bad = bytearray(data)
        bad[i] ^= 1
        out.write_bytes(bytes(bad))
        assert _verify(out).exit_code == 1, i
    out.write_bytes(data + b"x")  # text after the block
    assert _verify(out).exit_code == 1
    out.write_bytes(data.replace(b"checked passes 1", b"checked passes 9"))
    assert _verify(out).exit_code == 1


def test_a_tampered_block_fails(root, tmp_path):
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, "md")
    data = out.read_bytes()
    for old, new in ((b'"created":"2', b'"created":"3'), (b'"version":"', b'"version":"9')):
        assert old in data
        out.write_bytes(data.replace(old, new))
        assert _verify(out).exit_code == 1


def test_a_swapped_key_fails_and_an_unexpected_key_is_named(root, tmp_path):
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, "md")
    data = out.read_bytes()
    other = Ed25519PrivateKey.generate()
    pub = other.public_key().public_bytes_raw()
    mine = devicekeys.my_kid()
    forged = data.replace(
        devicekeys.own_sign_key().public_key().public_bytes_raw().hex().encode(), pub.hex().encode()
    ).replace(mine.encode(), devicekeys.kid_of(pub).encode())
    out.write_bytes(forged)
    assert _verify(out).exit_code == 1  # the signature is not by that key
    # someone re-signs an edited proof with a key of their own: valid alone, refused by --kid
    body = data[: data.rfind(proof_sign.MARK)].replace(b"Two pointers", b"Everything")
    out.write_bytes(proof_sign.sign(body.decode(), other, "1.0.1"))
    assert _verify(out).exit_code == 0
    r = _verify(out, "--kid", mine)
    assert r.exit_code == 1 and devicekeys.kid_of(pub) in r.output


def test_private_topics_stay_out_of_a_signed_proof(root, tmp_path):
    _grade(root, "secret-diary")
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, "md")
    text = out.read_text("utf-8")
    assert "secret-diary" not in text and "Private concept" not in text
    assert "## Two pointers" in text and _verify(out).exit_code == 0


def test_exit_codes(root, tmp_path):
    assert _verify(tmp_path / "missing.md").exit_code == 2
    plain = tmp_path / "plain.md"
    plain.write_text("# Proof of practice\n", encoding="utf-8")
    assert _verify(plain).exit_code == 1
    assert "not signed by Keepfold" in _verify(plain).output
    junk = tmp_path / "junk.md"
    junk.write_bytes(proof_sign.MARK + b"{not json} -->\n")
    assert _verify(junk).exit_code == 1


def test_verify_needs_no_vault_or_key(root, tmp_path):
    _grade(root, "two-pointers")
    out = _export(root, tmp_path, "md")
    assert proof_sign.verify(out.read_bytes()).valid  # the bytes alone: no vault, no key store
