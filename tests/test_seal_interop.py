"""Checks against independent age implementations: the C2SP CCTV vectors in tests/fixtures/age/,
`pyrage` (dev group), and an `age` or `rage` binary on PATH. Each is skipped, with a reason, when
absent."""

import hashlib
import shutil
import subprocess
import zlib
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
DATA = bytes(range(256)) * 600


def parse_vector(raw: bytes) -> tuple[dict[str, list[str]], bytes]:
    """The CCTV `age` format: `key: value` lines, a blank line, then the file bytes."""
    head, _, body = raw.partition(b"\n\n")
    meta: dict[str, list[str]] = {}
    for line in head.decode().splitlines():
        k, _, v = line.partition(": ")
        meta.setdefault(k, []).append(v)
    if meta.get("compressed") == ["zlib"]:
        body = zlib.decompress(body)
    return meta, body


def vector_files() -> list[Path]:
    return sorted(p for p in VECTORS.glob("*") if p.is_file() and not p.suffix and p.name[0] != ".")


def test_parse_vector():
    raw = b"expect: success\nidentity: AGE-SECRET-KEY-1X\n\nage-encryption.org/v1\n"
    meta, body = parse_vector(raw)
    assert meta == {"expect": ["success"], "identity": ["AGE-SECRET-KEY-1X"]}
    assert body == b"age-encryption.org/v1\n"
    meta, body = parse_vector(b"compressed: zlib\n\n" + zlib.compress(b"abc"))
    assert body == b"abc"


@pytest.mark.skipif(not vector_files(),
                    reason="No C2SP CCTV age vectors in tests/fixtures/age/; add them to run this.")
@pytest.mark.parametrize("path", vector_files(), ids=lambda p: p.name)
def test_cctv_vector(path):
    meta, body = parse_vector(path.read_bytes())
    if meta.get("armored") == ["yes"]:
        pytest.skip("Armored vectors are out of scope: Keepfold writes and reads binary age only.")
    idents = []
    for i in meta.get("identity", []):
        if not i.startswith("AGE-SECRET-KEY-1"):
            pytest.skip("This vector has an identity type Keepfold does not read.")
        idents.append(seal.X25519Identity.parse(i))
    idents += [seal.ScryptIdentity(p) for p in meta.get("passphrase", [])]
    expect = meta["expect"][0]
    if expect == "success":
        assert hashlib.sha256(seal.open_bytes(body, idents)).hexdigest() == meta["payload"][0]
        return
    with pytest.raises(VaultError) as e:
        seal.open_bytes(body, idents)
    # "no match" may also be "no key" when the vector's only stanzas are of a type we do not hold
    want = {"no match": {"sealed_wrong_key", "sealed_no_key"}}.get(expect, {"sealed_damaged"})
    assert e.value.code in want, expect


@pytest.mark.skipif(
    pyrage is None,
    reason="pyrage is not installed, so no independent age library to compare with.",
)
def test_pyrage_both_ways():
    ident = pyrage.x25519.Identity.generate()
    mine = seal.X25519Identity.generate()
    ours = seal.seal_bytes(DATA, [seal.X25519Recipient.parse(str(ident.to_public()))])
    assert pyrage.decrypt(ours, [ident]) == DATA
    theirs = pyrage.encrypt(DATA, [pyrage.x25519.Recipient.from_str(str(mine.recipient()))])
    assert seal.open_bytes(theirs, [mine]) == DATA
    assert pyrage.passphrase.decrypt(seal.seal_bytes(DATA, [seal.ScryptRecipient("pw", 12)]),
                                     "pw") == DATA
    assert seal.open_bytes(pyrage.passphrase.encrypt(DATA, "pw"),
                           [seal.ScryptIdentity("pw")]) == DATA


@pytest.mark.skipif(CLI is None, reason="Neither age nor rage is on PATH, so no independent "
                                        "age tool to compare with.")
def test_cli_both_ways(tmp_path):
    mine = seal.X25519Identity.generate()
    key = tmp_path / "k.txt"
    key.write_text(mine.secret_string() + "\n")
    ours, theirs = tmp_path / "ours.age", tmp_path / "theirs.age"
    ours.write_bytes(seal.seal_bytes(DATA, [mine.recipient()]))
    out = subprocess.run([CLI, "-d", "-i", str(key), str(ours)], capture_output=True, check=True)
    assert out.stdout == DATA
    subprocess.run([CLI, "-r", str(mine.recipient()), "-o", str(theirs)], input=DATA, check=True)
    assert seal.open_bytes(theirs.read_bytes(), [mine]) == DATA
