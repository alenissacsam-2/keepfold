"""Checks against an independent age implementation. Skipped unless one is present: `pyrage`
importable, `age` or `rage` on PATH, or C2SP CCTV vector files in tests/fixtures/age/."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from keepfold import seal
from keepfold.vault import VaultError

VECTORS = Path(__file__).parent / "fixtures" / "age"
try:
    import pyrage
except ImportError:
    pyrage = None
CLI = shutil.which("age") or shutil.which("rage")


def parse_vector(raw: bytes) -> tuple[dict[str, list[str]], bytes]:
    """The CCTV `age` format: `key: value` lines, a blank line, then the file bytes."""
    head, _, body = raw.partition(b"\n\n")
    meta: dict[str, list[str]] = {}
    for line in head.decode().splitlines():
        k, _, v = line.partition(": ")
        meta.setdefault(k, []).append(v)
    return meta, body


def vector_files() -> list[Path]:
    return sorted(p for p in VECTORS.glob("*") if p.is_file() and p.suffix != ".md")


def test_parse_vector():
    meta, body = parse_vector(b"expect: success\nidentity: AGE-SECRET-KEY-1X\n\nage-encryption.org/v1\n")
    assert meta == {"expect": ["success"], "identity": ["AGE-SECRET-KEY-1X"]}
    assert body == b"age-encryption.org/v1\n"


@pytest.mark.skipif(not vector_files(),
                    reason="No C2SP CCTV age vectors in tests/fixtures/age/; add them to run this.")
@pytest.mark.parametrize("path", vector_files(), ids=lambda p: p.name)
def test_cctv_vector(path):
    meta, body = parse_vector(path.read_bytes())
    if meta.get("armored") == ["yes"]:
        pytest.skip("Armored vectors are out of scope: Keepfold writes and reads binary age only.")
    ids = [seal.X25519Identity.parse(i) for i in meta.get("identity", [])]
    ids += [seal.ScryptIdentity(p) for p in meta.get("passphrase", [])]
    if not ids:
        pytest.skip("This vector has an identity type Keepfold does not read.")
    if meta["expect"] == ["success"]:
        assert hashlib.sha256(seal.open_bytes(body, ids)).hexdigest() == meta["payload"][0]
    else:
        with pytest.raises(VaultError):
            seal.open_bytes(body, ids)


@pytest.mark.skipif(pyrage is None, reason="pyrage is not installed, so no independent age library to compare with.")
def test_pyrage_both_ways():
    ident = pyrage.x25519.Identity.generate()
    mine = seal.X25519Identity.generate()
    data = bytes(range(256)) * 600
    assert pyrage.decrypt(seal.seal_bytes(data, [seal.X25519Recipient.parse(str(ident.to_public()))]),
                          [ident]) == data
    assert seal.open_bytes(pyrage.encrypt(data, [pyrage.x25519.Recipient.from_str(str(mine.recipient()))]),
                           [mine]) == data
    assert pyrage.passphrase.decrypt(seal.seal_bytes(data, [seal.ScryptRecipient("pw", 12)]), "pw") == data
    assert seal.open_bytes(pyrage.passphrase.encrypt(data, "pw"), [seal.ScryptIdentity("pw")]) == data


@pytest.mark.skipif(CLI is None, reason="Neither age nor rage is on PATH, so no independent age tool to compare with.")
def test_cli_both_ways(tmp_path):
    mine = seal.X25519Identity.generate()
    key = tmp_path / "k.txt"
    key.write_text(mine.secret_string() + "\n")
    data = bytes(range(256)) * 600
    ours, theirs = tmp_path / "ours.age", tmp_path / "theirs.age"
    ours.write_bytes(seal.seal_bytes(data, [mine.recipient()]))
    out = subprocess.run([CLI, "-d", "-i", str(key), str(ours)], capture_output=True, check=True)
    assert out.stdout == data
    subprocess.run([CLI, "-r", str(mine.recipient()), "-o", str(theirs)], input=data, check=True)
    assert seal.open_bytes(theirs.read_bytes(), [mine]) == data
