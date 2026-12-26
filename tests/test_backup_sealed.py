"""T3: sealed backups and restores (Done checks 2, 3, 4 and the core half of 5). Scrypt runs at
log2 N = 10 here; the credstore is always the file store under a test's temp home."""

import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from conftest import has_plain_magic
from typer.testing import CliRunner

from keepfold import backup, credstore, forget, seal, taint, tombstone, vault_format
from keepfold import backupkeys as bk
from keepfold.cli import app
from keepfold.seal import ScryptIdentity, X25519Identity, open_bytes
from keepfold.vault import Vault, VaultError

PW = "correct horse battery staple"
CANARY = "ZEBRA-CANARY-91"
TEXTS = (CANARY.encode(),)


@pytest.fixture(autouse=True)
def _fast_scrypt(monkeypatch):
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    yield
    credstore.use(None)


def _device(monkeypatch, home: Path) -> None:
    """Another device of the user's: its own home, so no recovery key and no redaction keys."""
    home.mkdir(exist_ok=True)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    credstore.use(None)


def _seed(root: Path) -> None:
    """A page and a SQLite store that hold the canary, so the whole snapshot path runs."""
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, f"# Zebra\n\n{CANARY}\n")
    db = root / ".keepfold" / "night.sqlite"
    db.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(db)) as c:
        c.execute("create table t (x text)")
        c.execute("insert into t values (?)", (CANARY,))
        c.commit()


def _setup(root: Path) -> tuple[str, str]:
    return bk.setup(PW, folder=backup.base(root))


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and (p.suffix == ".md" or "events" in p.parts)
    }


def _plain_zip(path: Path) -> Path:
    """What `age -d -i recovery-identity.age FILE` gives, with this module's own primitives."""
    sealed = path.read_bytes()
    folder = path.parent
    secret = open_bytes((folder / bk.IDENTITY_FILE).read_bytes(), [ScryptIdentity(PW)])
    out = path.with_suffix("")
    out.write_bytes(open_bytes(sealed, [X25519Identity.parse(secret.decode())]))
    return out


def _code(fn, *a, **k) -> VaultError:
    with pytest.raises(VaultError) as e:
        fn(*a, **k)
    return e.value


def _bad_files(*dirs: Path) -> list[str]:
    out = []
    for d in dirs:
        for p in Path(d).rglob("*") if Path(d).exists() else ():
            if p.is_file():
                data = p.read_bytes()
                if has_plain_magic(data, *TEXTS):
                    out.append(str(p))
    return out


# ---- Done check 2: restore with the stored key, the passphrase, the recovery key -------------


def test_sealed_backup_restores_with_the_stored_key(root, tmp_path):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    assert zp.name.endswith(".zip.age") and backup.ZIP_RE.fullmatch(zp.name)
    assert zp.read_bytes().startswith(seal.INTRO)
    assert zp.parent == backup.folder(root) and (zp.parent / bk.IDENTITY_FILE).is_file()
    assert not [p for p in zp.parent.iterdir() if p.name.endswith(".tmp")]
    dest = backup.restore(zp, tmp_path / "restored")
    assert _tree(dest).keys() >= _tree(root).keys()
    assert {k: v for k, v in _tree(dest).items() if not k.startswith("events/")} == {
        k: v for k, v in _tree(root).items() if not k.startswith("events/")
    }
    with closing(sqlite3.connect(dest / ".keepfold" / "night.sqlite")) as c:
        assert c.execute("select x from t").fetchone() == (CANARY,)
    assert not (dest / backup.SEALED_DIR).exists()  # never unpacked into the vault
    assert backup.last(root) == zp and backup.zips(zp.parent) == [zp]


def test_sealed_backup_restores_on_a_new_device_with_only_the_passphrase(
    root, tmp_path, monkeypatch
):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    _device(monkeypatch, tmp_path / "other")
    assert _code(backup.restore, zp, tmp_path / "r0").code == "sealed_no_key"
    assert (
        _code(backup.restore, zp, tmp_path / "r0", passphrase="not the passphrase").code
        == "sealed_wrong_key"
    )
    assert not (tmp_path / "r0").exists()
    dest = backup.restore(zp, tmp_path / "r1", passphrase=PW)
    assert CANARY in (dest / "notes" / "zebra.md").read_text(encoding="utf-8")


def test_sealed_backup_restores_with_only_the_recovery_key(root, tmp_path, monkeypatch):
    _seed(root)
    _pub, secret = _setup(root)
    zp = backup.backup(root)
    _device(monkeypatch, tmp_path / "other")
    assert (
        _code(
            backup.restore,
            zp,
            tmp_path / "r0",
            recovery_key=X25519Identity.generate().secret_string(),
        ).code
        == "sealed_wrong_key"
    )
    dest = backup.restore(zp, tmp_path / "r1", recovery_key=secret)
    assert (dest / "notes" / "zebra.md").is_file()


def test_age_d_then_a_plain_zip_restore(root, tmp_path):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    plain = _plain_zip(zp)
    assert plain.read_bytes().startswith(b"PK\x03\x04") and plain.name.endswith(".zip")
    dest = backup.restore(plain, tmp_path / "restored")
    assert (dest / "notes" / "zebra.md").is_file()


def test_redaction_keys_travel_inside_and_a_forgotten_canary_stays_gone(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, "# Bike\n\nI ride a Royal Enfield Hunter.\n")
    forget.forget(v, "bike", also=("Royal Enfield Hunter",))
    (key,) = tombstone.keys()
    _setup(root)
    zp = backup.backup(root)
    assert tombstone.export_keys() not in zp.read_bytes()
    _device(monkeypatch, tmp_path / "other")
    assert tombstone.keys() == ()
    warned: list[str] = []
    dest = backup.restore(zp, tmp_path / "r", passphrase=PW, warn=warned)
    assert warned == [] and tombstone.keys() == (key,)  # the key arrived: no key_missing
    held = [
        p
        for p in dest.rglob("*")
        if p.is_file()
        and b"enfield" in p.read_bytes().lower()
        and ".git" not in p.relative_to(dest).parts
    ]
    assert held == []
    assert not (dest / ".keepfold-sealed").exists()


# ---- plain backups stay as they were ---------------------------------------------------------


def test_before_setup_backups_are_plain_zips_without_a_key_member(root):
    _seed(root)
    zp = backup.backup(root)
    assert zp.name.endswith(".zip") and zp.read_bytes().startswith(b"PK\x03\x04")
    with zipfile.ZipFile(zp) as z:
        assert not [n for n in z.namelist() if n.startswith(".keepfold-sealed")]
    assert not (backup.folder(root) / bk.IDENTITY_FILE).exists()


def test_a_plain_zip_with_a_sealed_member_is_refused_as_crafted(root, tmp_path):
    zp = tmp_path / "keepfold-20261201-000000-manual.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("concepts/ok.md", "# ok\n")
        z.writestr(".keepfold-sealed/redaction-keys", b"k" * 32)
    e = _code(backup.restore, zp, tmp_path / "out")
    assert e.code == "invalid_argument" and "crafted" in str(e)
    assert not (tmp_path / "out").exists() and not list(tmp_path.glob("out.partial-*"))
    assert tombstone.keys() == ()


def test_a_non_backup_file_is_refused_in_plain_words(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello there")
    e = _code(backup.restore, f, tmp_path / "out")
    assert "neither a Keepfold backup zip nor an encrypted Keepfold backup" in str(e)


def test_a_sealed_file_with_other_members_in_the_sealed_folder_is_refused(root, tmp_path):
    _setup(root)
    rec, sealed = backup._sealing(root, backup.folder(root))
    zp = tmp_path / "keepfold-20261201-000000-manual.zip.age"
    with (
        seal.SealedWriter(
            zp, bk.recipients_for(bk.Mode.PORTABLE, recovery=rec, sealed_identity=sealed)
        ) as w,
        zipfile.ZipFile(w, "w") as z,
    ):
        z.writestr("concepts/ok.md", "# ok\n")
        z.writestr(".keepfold-sealed/extra", b"x")
    e = _code(backup.restore, zp, tmp_path / "out")
    assert e.code == "invalid_argument" and "crafted" in str(e)


# ---- Done check 4: every sealed_* sentence is produced, and holds no secret ------------------


def test_sealed_errors(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    raw = zp.read_bytes()
    texts = []

    bad = tmp_path / "keepfold-20261201-000001-manual.zip.age"  # one flipped payload byte
    bad.write_bytes(raw[:-40] + bytes([raw[-40] ^ 1]) + raw[-39:])
    e = _code(backup.restore, bad, tmp_path / "b")
    assert e.code == "sealed_damaged"
    texts.append(str(e))
    cut = tmp_path / "keepfold-20261201-000002-manual.zip.age"  # truncated
    cut.write_bytes(raw[:-100])
    assert _code(backup.restore, cut, tmp_path / "c").code == "sealed_damaged"
    assert not (tmp_path / "b").exists() and not (tmp_path / "c").exists()
    assert not list(tmp_path.glob("*.partial-*"))

    only_kms = tmp_path / "keepfold-20261201-000003-manual.zip.age"
    only_kms.write_bytes(seal.seal_bytes(b"x", [_KmsRecipient()]))
    monkeypatch.setattr(bk, "entry_points", lambda group: [])  # core alone: no Business adapters
    e = _code(backup.restore, only_kms, tmp_path / "d")
    assert e.code == "sealed_kms" and "Keepfold Business" in str(e)
    texts.append(str(e))

    _device(monkeypatch, tmp_path / "other")
    e = _code(backup.restore, zp, tmp_path / "f")
    assert e.code == "sealed_no_key"
    texts.append(str(e))
    e = _code(backup.restore, zp, tmp_path / "a", passphrase="wrong passphrase here")
    assert e.code == "sealed_wrong_key"
    texts.append(str(e))
    for t in texts:
        assert PW not in t and "AGE-SECRET-KEY" not in t and str(tmp_path) not in t


class _KmsRecipient:
    def wrap(self, file_key):
        return seal.Stanza(("keepfold-kms", "aws", "YXJu"), file_key)


# ---- shreddable backups and core shred (Done check 5, core half) -----------------------------


def _shreddable(monkeypatch):
    taint.write_config({"backup": {**(taint.config().get("backup") or {}), "shreddable": True}})


def test_shreddable_backup_restores_with_its_keyring_on_a_new_device(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    old = backup.backup(root)
    folder = backup.folder(root)
    assert old.name.endswith(".zip.age") and (folder / "keyring.age").is_file()
    ring = bk.Keyring.load(identities=bk.identities(), recipients=[])
    vid = vault_format.state(root).stamp["vault_id"]
    assert len(ring.kids()) == 1 and ring.covers(ring.kids()[0]) == [vid]
    assert (backup.restore(old, tmp_path / "r0") / "notes" / "zebra.md").is_file()

    # another device: only the passphrase, the file and keyring.age beside it
    _device(monkeypatch, tmp_path / "other")
    stick = tmp_path / "stick"
    stick.mkdir()
    for name in (old.name, "keyring.age", bk.IDENTITY_FILE):
        shutil.copy(folder / name, stick / name)
    assert (
        backup.restore(stick / old.name, tmp_path / "r1", passphrase=PW) / "notes" / "zebra.md"
    ).is_file()
    (stick / "keyring.age").unlink()
    e = _code(backup.restore, stick / old.name, tmp_path / "r2", passphrase=PW)
    assert e.code == "sealed_needs_keyring"


def test_shred_by_date_makes_files_unreadable_and_clears_both_keyring_copies(
    root, tmp_path, monkeypatch
):
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    old = backup.backup(root)
    new = backup.backup(root, reason="update")
    folder = backup.folder(root)
    got = backup.shred_before(root, date(2999, 1, 1))
    assert len(got["shredded"]) == 2 and got["portable"] == []
    for zp in (old, new):
        e = _code(backup.restore, zp, tmp_path / "r3")
        assert e.code == "sealed_shredded" and date.today().isoformat() in str(e)
    assert not (tmp_path / "r3").exists()
    for live, escrow in ((bk.default_live(), None), (folder / "keyring.age", None)):
        ring = bk.Keyring.load(live, escrow, identities=bk.identities(), recipients=[])
        assert ring.kids() == [] and len(ring.shredded) == 2
    assert backup.shred_before(root, date(2999, 1, 1))["shredded"] == []


def test_shred_by_date_keeps_newer_and_portable_files(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    portable = backup.backup(root)
    _shreddable(monkeypatch)
    shred = backup.backup(root, reason="update")
    other = backup.folder(root) / "keepfold-20200101-000000-manual.zip.age"
    shutil.copy(shred, other)  # an old-looking copy of a shreddable file: same key
    got = backup.shred_before(root, date(2020, 1, 2))
    assert len(got["shredded"]) == 1 and got["files"] == [other.name]
    assert (backup.restore(portable, tmp_path / "r0") / "notes" / "zebra.md").is_file()
    got = backup.shred_before(root, date(2999, 1, 1))
    assert got["shredded"] == [] and got["portable"] == [portable.name]  # named, never shredded
    assert got["files"] == [other.name, shred.name]
    assert (backup.restore(portable, tmp_path / "r1") / "notes" / "zebra.md").is_file()


def test_shred_by_date_reaches_the_folder_the_vault_was_restored_from(root, tmp_path, monkeypatch):
    """B37: a restored vault has a new vault_id, so its backup folder is a new one; the old
    folder's shreddable files are still this vault's history and shred with it."""
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    old = backup.backup(root)
    restored = backup.restore(old, tmp_path / "r0")
    assert backup.folder(restored) != backup.folder(root)
    got = backup.shred_before(restored, date(2999, 1, 1))
    assert got["shredded"] == [backup._kid(old)] and got["files"] == [old.name]
    assert _code(backup.restore, old, tmp_path / "r1").code == "sealed_shredded"


def test_a_failed_shreddable_backup_leaves_no_usable_key(root, monkeypatch):
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    monkeypatch.setattr(backup, "_add", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        backup.backup(root)
    ring = bk.Keyring.load(identities=bk.identities(), recipients=[])
    assert ring.kids() == [] and len(ring.shredded) == 1
    assert not list(backup.folder(root).glob("keepfold-*"))


# ---- headless automatic backups --------------------------------------------------------------


def test_an_update_backup_is_sealed_without_a_prompt(root, monkeypatch):
    _setup(root)

    def no_prompt(*a, **k):
        raise AssertionError("an automatic backup must never prompt")

    monkeypatch.setattr("getpass.getpass", no_prompt)
    monkeypatch.setattr("builtins.input", no_prompt)
    monkeypatch.setattr("sys.stdin", None)
    zp = backup.backup(root, reason="update")
    assert zp.name.endswith("-update.zip.age")
    zp = backup.backup(root, reason="migrate", private=False)
    assert zp.name.endswith("-migrate.zip.age")


def test_a_missing_recovery_file_stops_the_backup_instead_of_writing_plain(root, monkeypatch):
    _setup(root)
    (backup.base(root) / bk.IDENTITY_FILE).unlink()
    e = _code(backup.backup, root)
    assert e.code == "backup_key_missing" and "keepfold backup setup" not in str(e).lower()
    assert not list(backup.folder(root).glob("keepfold-*"))


def test_pruning_counts_sealed_and_plain_zips_together(root, monkeypatch):
    monkeypatch.setitem(backup.KEEP, "update", 2)
    vault_format.write_stamp(Vault(root))
    d = backup.folder(root)
    d.mkdir(parents=True)
    for i, ext in enumerate(("zip", "zip.age", "zip.age")):
        (d / f"keepfold-2026010{i + 1}-000000-update.{ext}").write_bytes(b"x")
    assert [p.name for p in backup.zips(d, "update")] == [
        "keepfold-20260101-000000-update.zip",
        "keepfold-20260102-000000-update.zip.age",
        "keepfold-20260103-000000-update.zip.age",
    ]
    _seed(root)
    backup.backup(root, reason="update")
    assert len(backup.zips(d, "update")) == 2


# ---- Done check 3: no plaintext left, also after a failure -----------------------------------


def _scan_dirs(root: Path) -> list[Path]:
    return [backup.folder(root), Path(tempfile.gettempdir()), Path.home() / ".keepfold" / "tmp"]


def _before(root: Path) -> set[Path]:
    return set((root / ".keepfold").rglob("*"))


def test_no_plaintext_left_after_a_sealed_backup_and_restore(root, tmp_path):
    _seed(root)
    _setup(root)
    before = _before(root)
    zp = backup.backup(root)
    backup.restore(zp, tmp_path / "restored")
    assert _bad_files(*_scan_dirs(root)) == []
    assert not [
        p for p in _before(root) - before if p.is_file() and has_plain_magic(p.read_bytes(), *TEXTS)
    ]
    assert list((Path.home() / ".keepfold" / "tmp").glob("backup-snap-*")) == []
    assert _bad_files(backup.folder(root)) == [] and zp.stat().st_size > 0


def _boom(monkeypatch, what):
    if what == "member":
        monkeypatch.setattr(backup, "_add", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    elif what == "interrupt":
        monkeypatch.setattr(backup, "_add", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    elif what == "snapshot":
        monkeypatch.setattr(
            backup, "sqlite_ro_uri", lambda *a: (_ for _ in ()).throw(RuntimeError("snap"))
        )
    else:  # rename
        real = os.replace

        def replace(src, dst, *a, **k):
            if str(dst).endswith((".zip", ".zip.age")):
                raise OSError("rename")
            return real(src, dst, *a, **k)

        monkeypatch.setattr(os, "replace", replace)


@pytest.mark.parametrize("what", ["member", "snapshot", "rename", "interrupt"])
@pytest.mark.parametrize("sealed", [True, False])
def test_no_plaintext_left_after_a_failed_backup(root, monkeypatch, what, sealed):
    _seed(root)
    if sealed:
        _setup(root)
    before = _before(root)
    with monkeypatch.context() as m:
        _boom(m, what)
        with pytest.raises((OSError, RuntimeError, KeyboardInterrupt)) as e:
            backup.backup(root)
    assert isinstance(e.value, (OSError, RuntimeError, KeyboardInterrupt))
    assert _bad_files(*_scan_dirs(root)) == []
    assert not [
        p for p in _before(root) - before if p.is_file() and has_plain_magic(p.read_bytes(), *TEXTS)
    ]
    assert not list(backup.folder(root).glob("keepfold-*"))


@pytest.mark.parametrize("what", ["copy", "rename", "interrupt"])
def test_no_plaintext_left_after_a_failed_restore(root, tmp_path, monkeypatch, what):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    with monkeypatch.context() as m:
        if what == "copy":
            m.setattr(shutil, "copyfileobj", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
        elif what == "interrupt":
            m.setattr(
                shutil, "copyfileobj", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
            )
        else:
            real = os.replace
            m.setattr(
                os,
                "replace",
                lambda s, d, *a, **k: (
                    (_ for _ in ()).throw(OSError("rename"))
                    if ".partial-" in str(s)
                    else real(s, d, *a, **k)
                ),
            )
        with pytest.raises((OSError, KeyboardInterrupt)):
            backup.restore(zp, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob("restored.partial-*"))
    assert (
        _bad_files(
            backup.folder(root), Path(tempfile.gettempdir()), Path.home() / ".keepfold" / "tmp"
        )
        == []
    )


def test_stale_snapshots_are_swept_and_fresh_ones_kept():
    d = Path.home() / ".keepfold" / "tmp"
    d.mkdir(parents=True)
    old, fresh, other = d / "backup-snap-old.db", d / "backup-snap-new.db", d / "update-1"
    for p in (old, fresh, other):
        p.write_bytes(b"x")
    long_ago = time.time() - 2 * 86400
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert backup.sweep_snapshots() == 1
    assert not old.exists() and fresh.exists() and other.exists()


# ---- status, forget's left, doctor -----------------------------------------------------------


def test_status_counts_sealed_backups(root):
    from keepfold.app import status

    _setup(root)
    backup.backup(root)
    v = status.vault(root)
    assert v["backups"] == 1 and v["last_backup"]


def _left(root) -> str:
    v = Vault(root)
    v.create_note("note", "tmp-page", {"title": "T"}, "# T\n\nx\n")
    r = forget.forget(v, "tmp-page")
    return "\n".join(r["left"]) if isinstance(r, dict) else "\n".join(r.left)


def test_forget_left_counts_plain_portable_and_shreddable(root, monkeypatch):
    plain = _left(root)
    assert "Backups: 0 zips" in plain and "encrypted" not in plain
    _setup(root)
    backup.backup(root)
    _shreddable(monkeypatch)
    backup.backup(root, reason="update")
    left = _left(root)
    assert "Backups: 2 files" in left
    assert "1 encrypted and portable" in left and "1 encrypted and shreddable" in left
    assert "keepfold backup shred --before" in left


def _enc_rows(doctor, root):  # The "Last backup" and "Free space" rows have their own tests
    return [r for r in doctor.check_backups(root) if r[1] not in ("Last backup", "Free space")]


def test_doctor_rows(root):
    from keepfold import doctor

    rows = _enc_rows(doctor, root)
    assert [(r[0], r[1]) for r in rows] == [("WARN", "Backup encryption")]
    assert "backups are not encrypted" in rows[0][2]
    _setup(root)
    rows = _enc_rows(doctor, root)
    assert [r[0] for r in rows] == ["PASS", "WARN", "WARN"] and "never" in rows[1][2]
    taint.write_config(
        {"backup": {**taint.config()["backup"], "checked": date.today().isoformat()}}
    )
    rows = _enc_rows(doctor, root)
    assert [r[0] for r in rows] == ["PASS", "PASS", "WARN"] and "0 days ago" in rows[1][2]


def test_doctor_sweeps_stale_snapshots(root):
    from keepfold import doctor

    d = Path.home() / ".keepfold" / "tmp"
    d.mkdir(parents=True)
    old = d / "backup-snap-x.db"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    doctor.check_backups(root)
    assert not old.exists()


# ---- the CLI ---------------------------------------------------------------------------------


def _run(args, stdin=None, root=None):
    return CliRunner().invoke(app, args + (["--vault", str(root)] if root else []), input=stdin)


def test_cli_setup_check_backup_restore(root, tmp_path, monkeypatch):
    _seed(root)
    r = _run(["backup", "setup", "--passphrase-stdin"], stdin="short\n", root=root)
    assert r.exit_code == 1 and "at least 14" in r.output and credstore.get(bk.CRED_NAME) is None
    r = _run(["backup", "setup", "--passphrase-stdin"], stdin=PW + "\n", root=root)
    assert r.exit_code == 0, r.output
    key = [ln for ln in r.output.splitlines() if ln.startswith("AGE-SECRET-KEY-1")]
    assert len(key) == 1 and PW not in r.output
    assert "no one" in r.output.lower() or "nobody" in r.output.lower()  # the lost-passphrase line
    assert (
        _run(["backup", "setup", "--passphrase-stdin"], stdin=PW + "\n", root=root).exit_code == 1
    )  # never replaces it

    r = _run(["backup", "check", "--passphrase-stdin"], stdin="not the passphrase!!\n", root=root)
    assert r.exit_code == 1 and "does not open" in r.output
    r = _run(["backup", "check", "--passphrase-stdin"], stdin=PW + "\n", root=root)
    assert r.exit_code == 0 and taint.config()["backup"]["checked"] == date.today().isoformat()

    r = _run(["backup"], root=root)  # the bare command still backs up
    assert r.exit_code == 0 and ".zip.age" in r.output
    zp = backup.last(root)
    _device(monkeypatch, tmp_path / "other")
    out = tmp_path / "restored"
    r = _run(["restore", str(zp), str(out), "--passphrase-stdin"], stdin="wrong wrong wrong!!\n")
    assert r.exit_code == 1 and "sealed_wrong_key" in r.output and not out.exists()
    r = _run(["restore", str(zp), str(out), "--passphrase-stdin"], stdin=PW + "\n")
    assert r.exit_code == 0, r.output
    assert (out / "notes" / "zebra.md").is_file()
    out2 = tmp_path / "restored2"
    r = _run(["restore", str(zp), str(out2), "--passphrase-stdin"], stdin=key[0] + "\n")
    assert r.exit_code == 0, r.output  # a recovery key on the same line works too


def test_cli_restore_prompts_when_this_device_cannot_open_it(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    _device(monkeypatch, tmp_path / "other")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": PW)
    r = _run(["restore", str(zp), str(tmp_path / "out")])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "out" / "notes" / "zebra.md").is_file()


def test_cli_shred_before(root, monkeypatch):
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    zp = backup.backup(root)
    r = _run(["backup", "shred", "--before", "not-a-date"], root=root)
    assert r.exit_code != 0
    r = _run(["backup", "shred", "--before", "2000-01-01"], root=root)
    assert r.exit_code == 0 and "Shredded 0" in r.output
    r = _run(["backup", "shred", "--before", "2999-01-01"], root=root)
    assert r.exit_code == 0 and "Shredded 1" in r.output
    assert _code(backup.restore, zp, Path(tempfile.mkdtemp()) / "x").code == "sealed_shredded"


def test_cli_rekey_makes_the_old_passphrase_stop_opening_old_backups(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    new = "another long passphrase!"
    r = _run(["backup", "rekey", "--passphrase-stdin"], stdin=f"{PW}\n{new}\n", root=root)
    assert r.exit_code == 0, r.output
    assert (backup.folder(root) / bk.IDENTITY_FILE).read_bytes() == (
        backup.base(root) / bk.IDENTITY_FILE
    ).read_bytes()
    _device(monkeypatch, tmp_path / "other")
    assert _code(backup.restore, zp, tmp_path / "r0", passphrase=PW).code == "sealed_wrong_key"
    assert (backup.restore(zp, tmp_path / "r1", passphrase=new) / "notes" / "zebra.md").is_file()


def test_no_secret_in_logs_or_config(root, caplog, tmp_path):
    _seed(root)
    _pub, secret = _setup(root)
    with caplog.at_level("DEBUG"):
        zp = backup.backup(root)
        backup.restore(zp, tmp_path / "r")
    blob = json.dumps(caplog.text) + (Path.home() / ".keepfold" / "config.yaml").read_text("utf-8")
    assert secret not in blob and PW not in blob
    assert "recovery" in taint.config()["backup"]


# ---- return round 1: review fixes ------------------------------------------------------------


def test_a_broken_config_stops_the_backup_instead_of_writing_plain(root):
    _seed(root)
    _setup(root)
    taint._config_path().write_text("backup: [unclosed\n", encoding="utf-8")
    assert taint.config_error()
    e = _code(backup.backup, root, reason="update")
    assert e.code == "config_unreadable" and "config.yaml" in str(e)
    assert not list(backup.folder(root).glob("keepfold-*"))


def test_a_stored_recovery_key_counts_as_set_up_when_config_lost_its_key(root):
    _seed(root)
    _setup(root)
    taint._config_path().write_text("version: 1\n", encoding="utf-8")
    assert taint.config().get("backup") is None and not taint.config_error()
    zp = backup.backup(root, reason="update")
    assert zp.name.endswith(".zip.age") and zp.read_bytes().startswith(seal.INTRO)
    assert (backup.restore(zp, Path(tempfile.mkdtemp()) / "r") / "notes" / "zebra.md").is_file()


def _dot_zip(root: Path, path: Path, sealed: bool, name: str, data: bytes = b"k" * 32) -> Path:
    def fill(z):
        z.writestr("concepts/ok.md", "# ok\n")
        z.writestr(name, data)

    if not sealed:
        with zipfile.ZipFile(path, "w") as z:
            fill(z)
        return path
    rec, sl = backup._sealing(root, path.parent)
    with (
        seal.SealedWriter(
            path, bk.recipients_for(bk.Mode.PORTABLE, recovery=rec, sealed_identity=sl)
        ) as w,
        zipfile.ZipFile(w, "w") as z,
    ):
        fill(z)
    return path


@pytest.mark.parametrize("sealed", [False, True])
@pytest.mark.parametrize(
    "name",
    [
        "./.keepfold-sealed/redaction-keys",
        "./.keepfold-sealed/x",
        "a/../.keepfold-sealed/redaction-keys",
        ".//.keepfold-sealed/redaction-keys",
    ],
)
def test_dot_segments_cannot_hide_a_sealed_member(root, tmp_path, sealed, name):
    _setup(root)
    vault_format.write_stamp(Vault(root))
    folder = backup.folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(backup.base(root) / bk.IDENTITY_FILE, folder / bk.IDENTITY_FILE)
    zp = _dot_zip(
        root,
        folder / ("keepfold-20261201-000000-manual.zip" + (".age" if sealed else "")),
        sealed,
        name,
    )
    e = _code(backup.restore, zp, tmp_path / "out")
    assert e.code == "invalid_argument"
    assert not (tmp_path / "out").exists() and not list(tmp_path.glob("out.partial-*"))
    assert tombstone.keys() == ()
    assert not (tmp_path / "out" / ".keepfold-sealed").exists()


@pytest.mark.parametrize("data", [b"k" * (2 << 20), b"k" * 33, b""])
def test_the_keys_member_is_capped_and_a_multiple_of_the_key_size(root, tmp_path, data):
    _setup(root)
    vault_format.write_stamp(Vault(root))
    folder = backup.folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(backup.base(root) / bk.IDENTITY_FILE, folder / bk.IDENTITY_FILE)
    zp = _dot_zip(
        root, folder / "keepfold-20261201-000000-manual.zip.age", True, backup.KEYS_MEMBER, data
    )
    e = _code(backup.restore, zp, tmp_path / "out")
    assert e.code == "invalid_argument" and "redaction keys" in str(e)
    assert not (tmp_path / "out").exists() and tombstone.keys() == ()


def test_pruning_a_shreddable_backup_shreds_its_key(root, monkeypatch):
    monkeypatch.setitem(backup.KEEP, "update", 1)
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    first = backup.backup(root, reason="update")
    old = first.with_name("keepfold-20200101-000000-update.zip.age")
    first.rename(old)
    kid = backup._kid(old)
    new = backup.backup(root, reason="update")
    assert not old.exists() and new.exists()
    ring = bk.Keyring.load(identities=bk.identities(), recipients=[])
    assert kid in ring.shredded and kid not in ring.kids() and len(ring.kids()) == 1
    assert (backup.restore(new, Path(tempfile.mkdtemp()) / "r") / "notes" / "zebra.md").is_file()


def test_no_private_backups_carry_no_redaction_keys(root, tmp_path):
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, "# Bike\n\nI ride a Royal Enfield Hunter.\n")
    forget.forget(v, "bike", also=("Royal Enfield Hunter",))
    assert tombstone.export_keys()
    _setup(root)
    private = _plain_zip(backup.backup(root, reason="manual"))
    with zipfile.ZipFile(private) as z:
        assert backup.KEYS_MEMBER in z.namelist()
    private.unlink()
    open_ = _plain_zip(backup.backup(root, reason="update", private=False))
    with zipfile.ZipFile(open_) as z:
        assert not [n for n in z.namelist() if n.startswith(".keepfold-sealed")]


def test_shred_trusts_only_a_kid_that_opens_under_the_keyring(root, monkeypatch):
    _seed(root)
    _setup(root)
    _shreddable(monkeypatch)
    real = backup.backup(root)
    kid = backup._kid(real)
    forged = real.with_name("keepfold-20200101-000000-manual.zip.age")
    forged.write_bytes(seal.seal_bytes(b"x", [bk.KeyringRecipient(kid, os.urandom(32))]))
    got = backup.shred_before(root, date.today())
    assert got["shredded"] == [] and got["skipped"] == [forged.name]
    ring = bk.Keyring.load(identities=bk.identities(), recipients=[])
    assert ring.kids() == [kid]
    assert (backup.restore(real, Path(tempfile.mkdtemp()) / "r") / "notes" / "zebra.md").is_file()


def test_to_folder_never_overwrites_another_computers_escrow_files(root, tmp_path, monkeypatch):
    _seed(root)
    _setup(root)
    stick = tmp_path / "stick"
    stick.mkdir()
    other = stick / bk.IDENTITY_FILE
    other.write_bytes(seal.seal_bytes(b"AGE-SECRET-KEY-1OTHER", [ScryptIdentity_rcp()]))
    before = other.read_bytes()
    e = _code(backup.backup, root, stick)
    assert e.code == "backup_escrow_differs" and "recovery-identity.age" in str(e)
    assert other.read_bytes() == before and not list(stick.glob("keepfold-*"))
    other.unlink()
    _shreddable(monkeypatch)
    ring_file = stick / "keyring.age"
    ring_file.write_bytes(seal.seal_bytes(b"{}", [X25519Identity.generate().recipient()]))
    before = ring_file.read_bytes()
    e = _code(backup.backup, root, stick)
    assert e.code == "backup_escrow_differs" and "keyring.age" in str(e)
    assert ring_file.read_bytes() == before and not list(stick.glob("keepfold-*"))


def ScryptIdentity_rcp():
    return seal.ScryptRecipient("another passphrase entirely", log2n=10)


def test_read_stanzas_is_public(root):
    _setup(root)
    zp = backup.backup(root)
    assert [s.type for s in seal.read_stanzas(zp)] == ["X25519", "keepfold-identity"]
