"""R37 T4: `keepfold export notes --encrypt` and `keepfold export open`. Round trip, every format;
the private-page and forgotten-text rules hold inside the sealed file; no redaction key goes in; no
plaintext is left (Done check 3, for exports, also after a failure and a Ctrl-C); a wrong passphrase
gives `sealed_wrong_key`; a hostile archive is refused by `export open`; an existing DEST is never
overwritten. Scrypt runs at log2 N = 10 here."""

import io
import os
import stat
import warnings
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import has_plain_magic
from typer.testing import CliRunner

from keepfold import backup, export_notes, seal, tombstone
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
PW = "correct horse battery staple"
CANARY = "ZEBRA-CANARY-91"
FORGOT = "Quokka-7h3k-zzy"
NOW = datetime(2026, 12, 10, 9, tzinfo=UTC)
FORMATS = ("folder", "okf", "mem", "memrec")
TEXTS = (CANARY.encode(), FORGOT.encode())


@pytest.fixture(autouse=True)
def _fast_scrypt(monkeypatch):
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)


def _page(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _setup(root) -> Vault:
    _page(root, "notes/diary.md", f"---\nprivate: true\n---\n# Diary\n{CANARY}\n")
    _page(root, "notes/open.md", f"---\ntitle: Open note\n---\nPublic line.\nThe {FORGOT} line.\n")
    _page(root, "archive/chats/chat-one.md", "---\ntitle: A chat\n---\nChat words.\n")
    v = Vault(root)
    tombstone.add(v, tombstone.phrases([FORGOT], [FORGOT]))
    return v


def _events(v):
    return list(EventLog(v).iter_events())


def _sealed(v, dest, fmt="folder", **kw):
    return export_notes.export_sealed(v, dest, _events(v), NOW, PW, fmt=fmt, **kw)


def _files(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}


def _code(fn, *a, **k) -> VaultError:
    with pytest.raises(VaultError) as e:
        fn(*a, **k)
    return e.value


def _leaks(*dirs: Path, skip: tuple[Path, ...] = ()) -> list[str]:
    """Files under `dirs` that hold a plain-zip or SQLite magic, or the canary text."""
    bad = []
    for d in dirs:
        for p in d.rglob("*"):
            if p.is_file() and not any(p.is_relative_to(s) for s in skip):
                data = p.read_bytes()
                if has_plain_magic(data, *TEXTS):
                    bad.append(str(p))
    return bad


def _crafted(path: Path, build) -> Path:
    """A sealed file (this module's own scrypt passphrase) whose zip `build(zipfile)` makes."""
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # a name twice is what one test wants
        with zipfile.ZipFile(buf, "w") as z:
            build(z)
    path.write_bytes(seal.seal_bytes(buf.getvalue(), [seal.ScryptRecipient(PW, 10)]))
    return path


# ---- round trip, rules inside the file ----------------------------------------------------------


@pytest.mark.parametrize("fmt", FORMATS)
def test_round_trip_matches_the_plain_export(root, tmp_path, fmt):
    v = _setup(root)
    plain = tmp_path / "plain"
    export_notes.export(v, plain, _events(v), NOW, fmt=fmt)
    got = _sealed(v, tmp_path / "out" / "notes", fmt)
    out = Path(got["dest"])
    assert out == (tmp_path / "out" / "notes.zip.age").resolve() and out.is_file()
    unpacked = export_notes.open_sealed(out, tmp_path / "open", PW)
    assert _files(unpacked) == _files(plain) and _files(plain)
    blob = b"".join(_files(unpacked).values())
    assert CANARY.encode() not in blob and FORGOT.encode() not in blob  # private, forgotten
    assert not (unpacked / "notes" / "diary.md").exists()
    raw = out.read_bytes()
    assert raw.startswith(seal.INTRO) and not has_plain_magic(raw, *TEXTS)


def test_one_scrypt_stanza_and_no_redaction_key(root, tmp_path):
    v = _setup(root)
    out = Path(_sealed(v, tmp_path / "e")["dest"])
    assert [s.type for s in seal.read_stanzas(out)] == ["scrypt"]  # standard age, scrypt only
    keys = tombstone.export_keys()
    assert keys
    z = zipfile.ZipFile(io.BytesIO(seal.open_bytes(out.read_bytes(), [seal.ScryptIdentity(PW)])))
    assert z.testzip() is None
    assert not any(n.startswith(backup.SEALED_DIR) for n in z.namelist())
    assert all(
        keys[i : i + 32] not in z.read(n) for n in z.namelist() for i in range(0, len(keys), 32)
    )


def test_independent_age_reads_it(root, tmp_path):
    pyrage = pytest.importorskip("pyrage")
    out = Path(_sealed(_setup(root), tmp_path / "e")["dest"])
    plain = pyrage.passphrase.decrypt(out.read_bytes(), PW)
    assert zipfile.ZipFile(io.BytesIO(plain)).testzip() is None


def test_include_private_keeps_them_inside(root, tmp_path):
    v = _setup(root)
    out = Path(_sealed(v, tmp_path / "e", include_private=True)["dest"])
    got = export_notes.open_sealed(out, tmp_path / "o", PW)
    assert CANARY in (got / "notes" / "diary.md").read_text(encoding="utf-8")
    assert FORGOT not in (got / "notes" / "open.md").read_text(encoding="utf-8")


# ---- no plaintext left (Done check 3, exports) --------------------------------------------------


def _vault_state(root: Path) -> set[str]:
    """The vault's own files: an export adds none to it (its search store is the vault's, not a
    leftover, so only the file list is compared)."""
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if ".git" not in p.parts}


def _tmp_empty():
    return not list(backup.tmp_dir().iterdir())


def test_no_plaintext_left_after_success(root, tmp_path, home):
    v = _setup(root)
    dest = tmp_path / "dest"
    dest.mkdir()
    _sealed(v, dest / "e")  # the first read may create the vault's own store
    before = _vault_state(root)
    _sealed(v, dest / "e2")
    assert sorted(p.name for p in dest.iterdir()) == ["e.zip.age", "e2.zip.age"]
    assert _tmp_empty() and _vault_state(root) == before
    export_notes.open_sealed(dest / "e.zip.age", tmp_path / "opened", PW)
    assert _tmp_empty()
    assert _leaks(dest, home) == []


def _fail_first_member(mp):
    def boom(self, *a, **k):
        raise OSError("disk full")

    mp.setattr(zipfile.ZipFile, "write", boom)


def _interrupt(mp):
    def boom(self, *a, **k):
        raise KeyboardInterrupt

    mp.setattr(zipfile.ZipFile, "write", boom)


def _stage_write(mp):
    def boom(path, data):
        raise OSError("disk full")

    mp.setattr(export_notes, "_write", boom)


def _rename(mp):
    real = os.replace

    def boom(src, dst, *a, **k):
        if str(dst).endswith(".zip.age"):
            raise PermissionError("held")
        return real(src, dst, *a, **k)

    mp.setattr(os, "replace", boom)


@pytest.mark.parametrize(
    "inject, exc",
    [
        (_stage_write, OSError),
        (_fail_first_member, OSError),
        (_rename, PermissionError),
        (_interrupt, KeyboardInterrupt),
    ],
)
@pytest.mark.parametrize("fmt", ["folder", "okf"])
def test_no_plaintext_left_after_failure(root, tmp_path, home, monkeypatch, inject, exc, fmt):
    v = _setup(root)
    dest = tmp_path / "dest"
    dest.mkdir()
    _sealed(v, tmp_path / "warm")  # the first read may create the vault's own store
    before = _vault_state(root)
    with monkeypatch.context() as mp:
        inject(mp)
        with pytest.raises(exc):
            _sealed(v, dest / "e", fmt)
    assert list(dest.iterdir()) == []  # no .zip.age, no .tmp
    assert _tmp_empty() and not list(dest.parent.glob(".*-stage-*"))
    assert _leaks(dest, home) == [] and _vault_state(root) == before


# ---- a wrong passphrase, a damaged file ---------------------------------------------------------


def test_wrong_passphrase(root, tmp_path):
    out = Path(_sealed(_setup(root), tmp_path / "e")["dest"])
    for bad in ("another long passphrase", PW + " ", ""):
        e = _code(export_notes.open_sealed, out, tmp_path / "o", bad)
        assert e.code == "sealed_wrong_key" and bad not in str(e) if bad else True
    assert not (tmp_path / "o").exists() and not list(tmp_path.glob("o.partial-*"))


def test_damaged_and_foreign_files(root, tmp_path):
    out = Path(_sealed(_setup(root), tmp_path / "e")["dest"])
    raw = out.read_bytes()
    cases = {
        "flip": raw[:-40] + bytes([raw[-40] ^ 1]) + raw[-39:],
        "cut": raw[:-50],
        "extra": raw + b"x",
    }
    for name, data in cases.items():
        p = tmp_path / f"{name}.zip.age"
        p.write_bytes(data)
        assert _code(export_notes.open_sealed, p, tmp_path / name, PW).code == "sealed_damaged"
        assert not (tmp_path / name).exists()
    plain = tmp_path / "plain.zip"
    plain.write_bytes(b"PK\x03\x04 not an export")
    assert _code(export_notes.open_sealed, plain, tmp_path / "p", PW).code == "invalid_argument"
    assert (
        _code(export_notes.open_sealed, tmp_path / "gone", tmp_path / "p", PW).code
        == "invalid_argument"
    )


# ---- hostile archives ---------------------------------------------------------------------------


def _symlink(z):
    i = zipfile.ZipInfo("link")
    i.external_attr = (stat.S_IFLNK | 0o777) << 16
    z.writestr(i, "../../etc/passwd")


def _named(name: str) -> zipfile.ZipInfo:
    i = zipfile.ZipInfo("x")
    i.filename = name  # ZipInfo's constructor would turn a Windows backslash into a slash
    return i


HOSTILE = {
    "traversal": lambda z: z.writestr("../evil.txt", "x"),
    "nested traversal": lambda z: z.writestr("a/../../evil.txt", "x"),
    "absolute": lambda z: z.writestr("/abs/evil.txt", "x"),
    "drive": lambda z: z.writestr("C:evil.txt", "x"),
    "symlink": _symlink,
    "twice": lambda z: (z.writestr("a.txt", "1"), z.writestr("A.TXT", "2")),
    "sealed member": lambda z: z.writestr(backup.KEYS_MEMBER, b"k" * 32),
    "reserved name": lambda z: z.writestr("CON", "x"),
    "reserved with extension": lambda z: z.writestr("sub/nul.txt", "x"),
}


if os.name != "nt":  # on Windows zipfile reads a backslash back as a slash: a plain nested file
    HOSTILE["backslash"] = lambda z: z.writestr(_named("a\\b.txt"), "x")


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_archive_refused(tmp_path, name):
    src = _crafted(tmp_path / "evil.zip.age", HOSTILE[name])
    dest = tmp_path / "work" / "dest"
    dest.parent.mkdir()
    before = set(tmp_path.rglob("*"))
    e = _code(export_notes.open_sealed, src, dest, PW)
    assert e.code == "invalid_argument"
    assert not dest.exists() and not list(dest.parent.iterdir())  # no .partial left
    assert set(tmp_path.rglob("*")) == before  # nothing written anywhere, evil.txt included


def test_oversize_member_and_zip_bomb_refused(tmp_path, monkeypatch):
    big = _crafted(tmp_path / "big.zip.age", lambda z: z.writestr("a.txt", b"x" * 100))
    monkeypatch.setattr(backup, "MAX_MEMBER", 50)
    assert _code(export_notes.open_sealed, big, tmp_path / "o1", PW).code == "invalid_argument"
    monkeypatch.setattr(backup, "MAX_MEMBER", 8 << 30)
    monkeypatch.setattr(backup, "RATIO_FROM", 10)
    bomb = _crafted(
        tmp_path / "bomb.zip.age",
        lambda z: z.writestr(zipfile.ZipInfo("b.txt"), b"\0" * 100_000, zipfile.ZIP_DEFLATED),
    )
    assert _code(export_notes.open_sealed, bomb, tmp_path / "o2", PW).code == "invalid_argument"
    monkeypatch.setattr(backup, "MAX_TOTAL", 10)
    assert _code(export_notes.open_sealed, big, tmp_path / "o3", PW).code == "invalid_argument"
    assert not any((tmp_path / n).exists() for n in ("o1", "o2", "o3"))


# ---- DEST handling ------------------------------------------------------------------------------


def test_existing_dest_is_never_overwritten(root, tmp_path):
    v = _setup(root)
    taken = tmp_path / "e.zip.age"
    taken.write_bytes(b"precious")
    for name in ("e", "e.zip.age"):  # with and without the suffix
        assert _code(_sealed, v, tmp_path / name).code == "invalid_argument"
    assert taken.read_bytes() == b"precious" and _tmp_empty()
    full = tmp_path / "full"
    out = Path(_sealed(v, tmp_path / "ok.zip.age")["dest"])  # a name with the suffix is kept
    assert out.name == "ok.zip.age"
    full.mkdir()
    (full / "mine.txt").write_text("mine")
    assert _code(export_notes.open_sealed, out, full, PW).code == "invalid_argument"
    assert [p.name for p in full.iterdir()] == ["mine.txt"]
    (full / "mine.txt").unlink()  # an empty existing folder is fine
    export_notes.open_sealed(out, full, PW)
    assert (full / "README.txt").is_file()
    file_as_dest = tmp_path / "afile"
    file_as_dest.write_text("x")
    assert _code(export_notes.open_sealed, out, file_as_dest, PW).code == "invalid_argument"


def test_dest_in_the_vault_is_refused(root, tmp_path):
    v = _setup(root)
    assert _code(_sealed, v, root / "notes" / "e").code == "invalid_argument"
    assert not list(root.rglob("*.age"))


def test_short_passphrase_refused_before_any_work(root, tmp_path):
    v = _setup(root)
    e = _code(export_notes.export_sealed, v, tmp_path / "e", _events(v), NOW, "short")
    assert e.code == "invalid_argument" and "short" not in str(e).replace("short passphrase", "")
    assert not list(tmp_path.glob("e*")) and _tmp_empty()


# ---- the commands -------------------------------------------------------------------------------


def _run(*args, pw=PW + "\n"):
    return CliRunner().invoke(app, list(args), input=pw)


def test_cli_round_trip(root, tmp_path):
    _setup(root)
    r = _run(
        "export",
        "notes",
        "--vault",
        str(root),
        str(tmp_path / "e"),
        "--encrypt",
        "--passphrase-stdin",
        "--format",
        "okf",
    )
    assert r.exit_code == 0, r.output
    assert "e.zip.age" in r.output and PW not in r.output
    assert (tmp_path / "e.zip.age").is_file() and not (tmp_path / "e").exists()
    r = _run(
        "export", "open", str(tmp_path / "e.zip.age"), str(tmp_path / "o"), "--passphrase-stdin"
    )
    assert r.exit_code == 0, r.output
    assert (tmp_path / "o" / "index.md").is_file() and PW not in r.output
    assert CANARY.encode() not in b"".join(_files(tmp_path / "o").values())
    assert _tmp_empty()


def test_cli_refusals_never_echo_the_passphrase(root, tmp_path):
    _setup(root)
    e = tmp_path / "e"
    base = ["export", "notes", "--vault", str(root), str(e)]
    r = _run(*base, "--passphrase-stdin")  # no --encrypt
    assert r.exit_code == 1 and "--encrypt" in r.output and not e.exists()
    r = _run(*base, "--encrypt", "--passphrase-stdin", pw="short\n")
    assert r.exit_code == 1 and "at least 14" in r.output and not list(tmp_path.glob("e*"))
    assert _run(*base, "--encrypt", "--passphrase-stdin").exit_code == 0
    r = _run(*base, "--encrypt", "--passphrase-stdin")  # DEST exists: refused before the prompt
    assert r.exit_code == 1 and "already exists" in r.output
    r = _run(
        "export",
        "open",
        str(tmp_path / "e.zip.age"),
        str(tmp_path / "o"),
        "--passphrase-stdin",
        pw="wrong wrong wrong wrong\n",
    )
    assert r.exit_code == 1 and "sealed_wrong_key" in r.output
    assert "wrong wrong" not in r.output and not (tmp_path / "o").exists()


def test_the_magic_check_flags_plain_files_and_not_chance_bytes():
    one_file = io.BytesIO()
    with zipfile.ZipFile(one_file, "w") as z:
        z.writestr("a.txt", "x")
    assert has_plain_magic(one_file.getvalue())  # a local header and an end record
    assert has_plain_magic(b"SQLite format 3\0" + bytes(100))
    assert has_plain_magic(b"xx" + CANARY.encode() + b"yy", *TEXTS)
    noise = os.urandom(4096)
    while b"PK" in noise:
        noise = os.urandom(4096)
    assert not has_plain_magic(noise[:100] + b"PK\x03\x04" + noise[100:])  # one chance hit
    assert not has_plain_magic(noise, *TEXTS)
