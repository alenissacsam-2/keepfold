"""kb/exports.py (B8): one-vault exports after a role check, in every license state."""

from __future__ import annotations

import logging
import os
import time
import zipfile

import kit
import pytest
from keepfold_business import access, audit, exports, policy, rootbackup, spaces
from keepfold_business import root as rootmod

from keepfold import backup, credstore, export_notes, seal, seams
from keepfold import backupkeys as bk

CANARY = "exportcanary9q"


def plant(vault, pid, text):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "{text}"\nkind: "note"\n---\n# {text}\n', "utf-8"
    )


class World:
    def __init__(self, root):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st = root, kit.store(root)
        self.admin = kit.user(self.st, "root", "admin")
        self.stew = kit.user(self.st, "sam")
        self.w = kit.user(self.st, "wes")  # write only
        self.gone = kit.user(self.st, "gus", status="disabled")
        hr = spaces.create(root, self.st, "hr", "HR", by=self.admin)
        spaces.create(root, self.st, "ops", "Ops", by=self.admin)
        self.st.grants_add("hr", self.stew, "steward", self.admin)
        self.st.grants_add("hr", self.w, "write", self.admin)
        plant(hr, "hr-page", f"HR page {CANARY}")
        plant(spaces.ensure_personal(root, self.w), "mine", "Wes private note wesprivate")
        plant(spaces.ensure_personal(root, self.gone), "gus-note", "Gus note gusprivate")
        plant(root / "spaces" / "ops", "ops-page", "Ops page opsonly")

    def view(self, uid):
        return policy.view_for(self.root, kit.principal(uid))


@pytest.fixture
def w(team_root):
    return World(team_root)


def text(z):
    with zipfile.ZipFile(z) as f:
        return "\n".join(f.read(n).decode("utf-8", "replace") for n in f.namelist()), f.namelist()


def test_a_steward_exports_their_space_and_only_that_one(w):
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    body, names = text(z)
    assert CANARY in body and "opsonly" not in body and "wesprivate" not in body
    assert z.parent.parent == w.root.resolve() / "server" / "exports"
    assert not any(n.startswith(("users/", "server/")) for n in names)


def test_an_admin_exports_any_space_and_the_record_says_so(w):
    exports.space(w.root, w.view(w.admin), "ops", w.admin)
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "export.space"][0]
    assert rec["actor"] == w.admin and rec["space"] == "ops" and rec["meta"] == {"admin": True}


@pytest.mark.parametrize(
    "who,sid",
    [
        ("w", "hr"),
        ("w", "ops"),
        ("stew", "ops"),
        ("stew", "nope"),
        ("stew", "../users"),
        ("stew", ""),
    ],
)
def test_everyone_else_is_refused_the_same_way(w, who, sid):
    with pytest.raises(policy.Denied) as e:
        exports.space(w.root, w.view(getattr(w, who)), sid, "x")
    assert str(e.value) == "policy"
    assert not exports.listing(w.root)


def test_a_viewer_with_a_steward_grant_is_not_a_steward(w):
    v = kit.user(w.st, "vic", "viewer")
    w.st.grants_add("hr", v, "steward", w.admin)
    with pytest.raises(policy.Denied):
        exports.space(w.root, w.view(v), "hr", v)


def test_a_user_exports_their_own_personal_space_and_no_one_elses(w):
    z = exports.personal(w.root, w.view(w.w), w.w, "")
    body, names = text(z)
    assert "wesprivate" in body and CANARY not in body and "gusprivate" not in body
    with pytest.raises(policy.Denied):
        exports.personal(w.root, w.view(w.stew), w.w, "because")
    with pytest.raises(policy.Denied):  # an admin never exports an active user's space ...
        exports.personal(w.root, w.view(w.admin), w.w, "because")
    with pytest.raises(policy.Denied):  # ... needs a typed reason ...
        exports.personal(w.root, w.view(w.admin), w.gone, " ")
    z = exports.personal(w.root, w.view(w.admin), w.gone, "offboarding")  # ... but a disabled one
    assert "gusprivate" in text(z)[0]
    with pytest.raises(policy.Denied):
        exports.personal(w.root, w.view(w.admin), "u-" + "0" * 26, "x")


def test_exports_work_with_the_license_expired(w, monkeypatch):
    monkeypatch.setattr(policy, "_shared_allowed", lambda root: False)
    v = w.view(w.stew)
    assert not v.read and not v.steward  # the View serves no shared space ...
    assert CANARY in text(exports.space(w.root, v, "hr", w.stew))[0]  # ... the export still works
    assert CANARY in text(exports.space(w.root, w.view(w.admin), "hr", w.admin))[0]
    assert "wesprivate" in text(exports.personal(w.root, w.view(w.w), w.w, ""))[0]
    with pytest.raises(policy.Denied):  # but an expired license does not make anyone a steward
        exports.space(w.root, w.view(w.w), "hr", w.w)


def test_the_gate_still_closes_the_vault_to_a_plain_view(w):
    # the export reads under the maintenance caller only: outside it the same vault is closed
    v = w.view(w.w)
    with seams.acting_as(policy.Caller(kit.principal(w.w), v)):
        with pytest.raises(Exception, match="not open to this caller"):
            from keepfold.vault import Vault

            Vault(w.root / "spaces" / "ops").note_paths("note")
            from keepfold import backup

            backup.backup(w.root / "spaces" / "ops", w.root / "x")


def test_exports_expire_after_seven_days(w):
    old = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    new = exports.space(w.root, w.view(w.admin), "ops", w.admin)
    t = time.time() - 8 * 86400
    os.utime(old.parent, (t, t))
    assert exports.expire(w.root) == 1
    assert exports.listing(w.root) == [new] and not old.exists()


# ---- sealed exports (R37 T6) -----------------------------------------------------------------

PW = "correct horse battery staple"
MAGIC = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"SQLite format 3\0",
    CANARY.encode(),
    b"wesprivate",
    b"gusprivate",
)


@pytest.fixture
def sealed(w, monkeypatch):
    """`w` with a team recovery key, so exports seal; scrypt at log2 N = 10."""
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    w.public, w.recovery = rootbackup.setup_recovery(w.root, PW)
    yield w
    credstore.use(None)


def sealed_text(root, z):
    with exports.open_zip(root, z) as f:
        return "\n".join(f.read(n).decode("utf-8", "replace") for n in f.namelist()), f.namelist()


def export_ring(w):
    s = rootbackup.sealing(w.root, True)
    return rootbackup.open_ring(
        w.root, s, rootbackup.keys_dir(w.root) / rootbackup.EXPORT_KEYRING_FILE
    )


def nothing_plain(w):
    for d in (w.root / "server" / "exports", w.root / "server" / "tmp", w.root / "server" / "keys"):
        for p in d.rglob("*") if d.is_dir() else ():
            if p.is_file():
                data = p.read_bytes()
                assert not any(m in data for m in MAGIC), p


def test_a_sealed_export_is_a_shreddable_age_file_with_its_own_key(sealed):
    w = sealed
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    assert z.name.endswith(".zip.age") and z in exports.listing(w.root)
    assert z.parent.parent == w.root.resolve() / "server" / "exports"
    body, names = sealed_text(w.root, z)
    assert CANARY in body and "opsonly" not in body and "wesprivate" not in body
    assert [st.type for st in seal.read_stanzas(z)] == [bk.KEYRING]  # no portable key in the file
    ring = export_ring(w)
    (kid,) = ring.kids()
    assert ring.covers(kid) == ["hr"]  # the space it holds, by id
    assert not [p for p in z.parent.iterdir() if p != z]  # no plain zip, no staging
    assert list((w.root / "server" / "tmp").iterdir()) == []
    nothing_plain(w)
    # without the server's keys the file stays shut: no keyring stanza identity
    with pytest.raises(Exception) as e:
        seal.SealedReader(z, [seal.X25519Identity.generate()])
    assert getattr(e.value, "code", "") in ("sealed_no_key", "sealed_wrong_key")


@pytest.mark.parametrize("fmt", ["zip", "okf", "mem"])
def test_every_format_seals_and_a_personal_export_covers_its_owner(sealed, fmt):
    w = sealed
    z = exports.personal(w.root, w.view(w.w), w.w, "", fmt)
    assert z.name.endswith(f"-{'manual' if fmt == 'zip' else fmt}.zip.age")
    body, _ = sealed_text(w.root, z)
    assert "wesprivate" in body and "opsonly" not in body
    ring = export_ring(w)
    assert [ring.covers(k) for k in ring.kids()] == [[w.w]]
    nothing_plain(w)


def test_the_export_key_never_reaches_the_backup_keyring_or_its_escrow(sealed, tmp_path):
    w = sealed
    exports.space(w.root, w.view(w.admin), "hr", w.admin)
    d = tmp_path / "out" / "bk"
    rootbackup.backup_root(w.root, d, runner=lambda a: (0, "0\n"), system="Windows")
    exports.space(w.root, w.view(w.admin), "ops", w.admin)
    ring = rootbackup.open_ring(
        w.root,
        rootbackup.sealing(w.root, True),
        rootbackup.keys_dir(w.root) / rootbackup.KEYRING_FILE,
        d.parent / "keyring.age",
    )
    exp = export_ring(w)
    assert not set(ring.kids()) & set(exp.kids()) and len(exp.kids()) == 2
    assert not (set(ring.shredded) & set(exp.kids()))
    # and a backup never carries exports: they hold a copy of a space under their own key
    with seal.SealedReader(d / "root.zip.age", bk.keyring_identities(ring)) as r:
        assert not [n for n in zipfile.ZipFile(r).namelist() if n.startswith("server/exports")]


def test_expiry_shreds_the_key_so_a_copy_that_left_the_folder_is_dead(sealed, tmp_path):
    w = sealed
    old = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    new = exports.space(w.root, w.view(w.admin), "ops", w.admin)
    copy = tmp_path / "taken-away.zip.age"
    copy.write_bytes(old.read_bytes())  # someone downloaded it
    t = time.time() - 8 * 86400
    os.utime(old.parent, (t, t))
    ring = export_ring(w)
    (kid,) = [k for k in ring.kids() if ring.covers(k) == ["hr"]]
    assert exports.expire(w.root) == 1
    assert exports.listing(w.root) == [new] and not old.exists()
    ring = export_ring(w)
    assert kid in ring.shredded and kid not in ring.kids()
    with pytest.raises(Exception) as e:
        seal.SealedReader(copy, bk.keyring_identities(ring))
    assert e.value.code == "sealed_shredded" and "was shredded on" in str(e.value)
    assert sealed_text(w.root, new)[0]  # the other export is untouched


def test_an_export_whose_key_cannot_be_shredded_stays_and_is_tried_again(sealed):
    w = sealed
    old = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    os.utime(old.parent, (time.time() - 8 * 86400,) * 2)
    secret = credstore.get(rootbackup.TEAM_CRED)
    credstore.delete(rootbackup.TEAM_CRED)  # this server cannot open its keyring now
    assert exports.expire(w.root) == 0 and old.exists()
    credstore.put(rootbackup.TEAM_CRED, secret)
    assert exports.expire(w.root) == 1 and not old.exists()


def test_a_forged_export_cannot_shred_another_files_key(sealed, tmp_path):
    w = sealed
    keep = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    ring = export_ring(w)
    (kid,) = ring.kids()
    folder = w.root / "server" / "exports" / "forged-1"
    folder.mkdir()
    forged = folder / "keepfold-20260101-000000-manual.zip.age"
    rcp = bk.recipients_for(bk.Mode.SHREDDABLE, keyring_key=(kid, os.urandom(32)))  # names kid
    forged.write_bytes(seal.seal_bytes(b"x", rcp))
    os.utime(folder, (time.time() - 9 * 86400,) * 2)
    assert exports.expire(w.root) == 1 and not folder.exists()
    ring = export_ring(w)
    assert kid in ring.kids() and kid not in ring.shredded and sealed_text(w.root, keep)[0]


@pytest.mark.parametrize("exc", [RuntimeError("boom"), KeyboardInterrupt()])
@pytest.mark.parametrize("fmt", ["zip", "okf"])
def test_a_failed_export_leaves_no_file_no_plaintext_and_no_key(sealed, monkeypatch, exc, fmt):
    w = sealed

    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(backup, "backup", boom)
    monkeypatch.setattr(export_notes, "export", boom)
    with pytest.raises(type(exc)):
        exports.space(w.root, w.view(w.stew), "hr", w.stew, fmt)
    assert exports.listing(w.root) == []
    assert not any((w.root / "server" / "exports").iterdir())
    assert list((w.root / "server" / "tmp").iterdir()) == []
    assert export_ring(w).kids() == []  # the key minted for it is shredded
    nothing_plain(w)


def test_seal_true_without_a_key_is_refused_and_no_key_means_the_plain_zip_as_before(w):
    with pytest.raises(rootbackup.BackupError) as e:
        exports.archive(w.root, w.root / "spaces" / "hr", "x", seal=True)
    assert e.value.code == "backup_no_recovery"
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    assert z.name.endswith(".zip") and zipfile.ZipFile(z).namelist()
    with exports.open_zip(w.root, z) as f:  # open_zip reads plain exports too
        assert f.namelist()


def test_the_export_keyring_is_also_sealed_to_the_key_service(sealed, monkeypatch):
    w = sealed

    class Kms:
        provider = "fake"

        def ref(self):
            return "k1"

        def wrap(self, fk, ctx):
            return b"W" + fk

        def unwrap(self, blob, ctx):
            return blob[1:]

    monkeypatch.setattr(rootbackup, "_wrapper", lambda root, team: Kms())
    exports.space(w.root, w.view(w.stew), "hr", w.stew)
    ring_file = w.root / "server" / "keys" / rootbackup.EXPORT_KEYRING_FILE
    assert [st.type for st in seal.read_stanzas(ring_file)] == ["X25519", "keepfold-kms"]


def test_no_key_or_passphrase_in_logs_errors_or_audit_for_exports(sealed, caplog):
    w = sealed
    caplog.set_level(logging.DEBUG)
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    os.utime(z.parent, (time.time() - 8 * 86400,) * 2)
    exports.expire(w.root)
    audit.flush(w.root)
    blob = "\n".join(r.getMessage() for r in caplog.records) + "\n".join(
        str(r) for r in audit.rows(w.root, {}, 0, 500)
    )
    assert w.recovery not in blob and PW not in blob and CANARY not in blob


def test_cli_export_says_a_sealed_export_is_encrypted_with_a_server_only_key(sealed):
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    r = CliRunner().invoke(app, ["export", "hr", "--root", str(sealed.root)])
    assert r.exit_code == 0, r.output
    assert "encrypted with a key only this server holds" in r.output and "plain zip" not in r.output


def test_the_team_key_is_not_the_cores_so_a_core_backup_on_the_server_stays_plain(sealed, tmp_path):
    """Core's backup() reads `backup-recovery` as "this person set up backups"; the team key sits
    under its own name, so nothing else on the server is sealed to it by accident."""
    assert credstore.get(bk.CRED_NAME) is None
    with seams.acting_as(access.SYSTEM):
        z = backup.backup(sealed.root / "spaces" / "hr", tmp_path / "plain")
    assert z.name.endswith(".zip") and zipfile.ZipFile(z).namelist()


def test_the_web_export_download_is_a_plain_zip_once_the_team_has_a_recovery_key(
    team_root, team_cfg, https_app, monkeypatch
):
    import io

    from gate_kit import build_world, sign_in_both
    from webkit import call

    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    rootbackup.setup_recovery(w.root, PW)
    r = call(w, "b", "POST", "/api/team/export")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment") and ".zip" in cd and ".age" not in cd
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    credstore.use(None)


def test_open_plain_yields_the_zip_bytes_of_a_sealed_and_a_plain_export(sealed, w):
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    assert z.name.endswith(".zip.age")
    with exports.open_plain(w.root, z) as f:
        data = f.read()
    assert data[:4] == b"PK\x03\x04"
    with seams.acting_as(access.SYSTEM):
        p = exports.archive(w.root, w.root / "spaces" / "hr", "plain", seal=False)
    with exports.open_plain(w.root, p) as f:
        assert f.read(4) == b"PK\x03\x04"


def test_cli_export_out_writes_a_plain_zip_and_says_to_protect_it(sealed, tmp_path):
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    out = tmp_path / "copy.zip"
    r = CliRunner().invoke(app, ["export", "hr", "--root", str(sealed.root), "--out", str(out)])
    assert r.exit_code == 0, r.output
    z = zipfile.ZipFile(out)
    assert CANARY in "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
    assert "plain, unencrypted zip" in r.output and "destroyed at expiry" in r.output
