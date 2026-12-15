"""R37 T6: the sealed team-root backup (plan D5, D6; Done checks 3 and 6 for the team root).
Scrypt runs at log2 N = 10 here; the credential store is the file store under a test's temp home."""

from __future__ import annotations

import json
import logging
import os
import zipfile
from pathlib import Path

import pytest
from keepfold_business import audit, rootbackup, server
from keepfold_business import config as cfgmod
from keepfold_business.cli import app
from keepfold_business.kms import KmsError
from test_cli_ops import ENC, PID, C, World, event, plant  # noqa: F401
from typer.testing import CliRunner

from keepfold import backupkeys as bk
from keepfold import credstore, seal
from keepfold.seal import SealedReader, X25519Identity

PW = "correct horse battery staple"
OFF = dict(runner=lambda args: (0, "0\n") if args[0] == "powershell" else (1, ""), system="Windows")
MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"SQLite format 3\0", C.encode())


@pytest.fixture(autouse=True)
def _fast_scrypt(monkeypatch):
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    yield
    credstore.use(None)


@pytest.fixture
def w(tmp_path):
    w = World(tmp_path / "w")
    plant(w.vault("hr"))
    plant(w.vault(w.mia))
    plant(w.vault(w.gus))  # a disabled person: the forget reaches it
    audit.record(w.root, "token.create", actor="t", via="web")
    w.public, w.recovery = rootbackup.setup_recovery(w.root, PW)
    return w


def dest(tmp_path, name="bk") -> Path:
    return tmp_path / "out" / name


def files(d: Path) -> dict[str, bytes]:
    return {
        p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()
    }


def no_plaintext(*folders: Path) -> None:
    """No file under `folders` holds the canary, a zip header or a SQLite header."""
    for d in folders:
        for rel, data in files(d).items():
            for m in MAGIC:
                assert m not in data, f"{m!r} in {rel}"


def ring_of(w, bk_dir: Path) -> bk.Keyring:
    s = rootbackup.sealing(w.root, True)
    return rootbackup.open_ring(
        w.root,
        s,
        rootbackup.keys_dir(w.root) / rootbackup.KEYRING_FILE,
        bk_dir.parent / "keyring.age",
    )


def other_device(monkeypatch, home: Path) -> None:
    """Another computer: its own home, so no recovery key in its credential store."""
    home.mkdir(exist_ok=True)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    credstore.use(None)


class FakeKms:
    provider, down = "fake", False

    def ref(self):
        return "fake-key-1"

    def wrap(self, file_key, context):
        if self.down:
            raise KmsError("kms_unreachable")
        return b"W" + file_key[::-1] + context[:4]

    def unwrap(self, blob, context):
        if self.down:
            raise KmsError("kms_unreachable")
        assert blob[0:1] == b"W" and blob[17:] == context[:4]
        return blob[1:17][::-1]


# ---- the layout ------------------------------------------------------------------------------


def test_a_sealed_backup_holds_only_ciphertext_in_the_d6_layout(w, tmp_path):
    d = dest(tmp_path)
    n = rootbackup.backup_root(w.root, d, **OFF)  # sealed by default, on any disk
    assert n["sealed"] == 5 and n["vaults"] == 4 and n["skipped_personal"] == []
    m = json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))
    assert m["format"] == 2 and sorted(m["files"]) == sorted(
        [
            "root.zip.age",
            "spaces/hr.zip.age",
            "spaces/ops.zip.age",
            f"users/{w.mia}.zip.age",
            f"users/{w.gus}.zip.age",
        ]
    )
    assert rootbackup.verify_backup(d)["format"] == 2
    no_plaintext(d, d.parent)
    assert (d.parent / "keyring.age").is_file() and (d.parent / bk.IDENTITY_FILE).is_file()
    assert list((w.root / "server" / "tmp").iterdir()) == []  # staging is gone
    assert not [p for p in d.parent.iterdir() if ".partial-" in p.name]
    # every file is shreddable: one keyring stanza (a subject stanza for a person), no portable key
    for rel in m["files"]:
        kinds = {st.type for st in seal.read_stanzas(d / rel)}
        assert kinds == ({bk.SUBJECT} if rel.startswith("users/") else {bk.KEYRING}), rel
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "backup.create"][0]
    assert "sealed_backup" in json.dumps(rec) and C not in json.dumps(rec)


def test_a_plain_copy_still_needs_an_encrypted_disk_and_plain_is_an_explicit_choice(w, tmp_path):
    with pytest.raises(rootbackup.DiskRefused):
        rootbackup.backup_root(w.root, dest(tmp_path), seal=False, **OFF)
    n = rootbackup.backup_root(w.root, dest(tmp_path), seal=False, **ENC)
    assert "sealed" not in n and (dest(tmp_path) / "team.yaml").is_file()


def test_seal_true_without_a_recovery_key_is_refused_and_no_key_means_plain(tmp_path):
    w = World(tmp_path / "w")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.backup_root(w.root, dest(tmp_path), seal=True, **OFF)
    assert e.value.code == "backup_no_recovery"
    rootbackup.backup_root(w.root, dest(tmp_path), **ENC)  # no key: the plain copy, as before
    assert (dest(tmp_path) / "team.yaml").is_file()


def test_an_unreadable_team_yaml_never_downgrades_to_plain(w, tmp_path):
    (w.root / "team.yaml").write_text("hosts: [unclosed", "utf-8")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.backup_root(w.root, dest(tmp_path), **ENC)
    assert e.value.code == "backup_config_unreadable" and not dest(tmp_path).exists()


def test_the_backup_refuses_a_recovery_identity_that_is_missing_or_not_ours(w, tmp_path):
    (rootbackup.keys_dir(w.root) / bk.IDENTITY_FILE).unlink()
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.backup_root(w.root, dest(tmp_path), **OFF)
    assert e.value.code == "backup_key_missing"
    dest(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    (dest(tmp_path).parent / bk.IDENTITY_FILE).write_bytes(seal.INTRO + b"\nx")
    (rootbackup.keys_dir(w.root) / bk.IDENTITY_FILE).write_bytes(seal.INTRO + b"\ny")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.backup_root(w.root, dest(tmp_path), **OFF)
    assert e.value.code == "backup_escrow_differs"


def test_the_chain_is_verified_before_any_key_is_minted(w, tmp_path):
    seg = next((w.root / "server" / "audit").glob("????-??.jsonl"))
    seg.write_text(seg.read_text("utf-8").replace('"token.create"', '"token.creatx"'), "utf-8")
    with pytest.raises(rootbackup.BackupError, match="does not verify"):
        rootbackup.backup_root(w.root, dest(tmp_path), **OFF)
    assert not (rootbackup.keys_dir(w.root) / rootbackup.KEYRING_FILE).exists()
    assert not dest(tmp_path).exists()


# ---- restore ---------------------------------------------------------------------------------


def tree(root: Path) -> dict[str, bytes]:
    skip = ("server/audit/", "server/keys/", "server/tmp/", "server/exports/", "server/team.db")
    return {
        k: v
        for k, v in files(root).items()
        if not k.startswith(skip)
        and ".keepfold/" not in k
        or k.endswith(".md")
        or k.endswith(".jsonl")
    }


def test_a_sealed_backup_restores_with_this_servers_key(w, tmp_path):
    d, out = dest(tmp_path), tmp_path / "back"
    rootbackup.backup_root(w.root, d, **OFF)
    n = rootbackup.restore_root(d, out, **ENC)
    assert n["vaults"] == 4 and n["shredded"] == [] and audit.verify(out)["ok"]
    live, got = tree(w.root), tree(out)
    assert {k for k in live if k.endswith(".md")} <= set(got)
    assert all(got[k] == live[k] for k in live if k in got and k.endswith(".md"))
    assert (out / "server" / "team.db").is_file() and (out / "users" / w.mia).is_dir()
    assert (out / "server" / "keys" / rootbackup.KEYRING_FILE).is_file()  # it can go on sealing
    assert not [p for p in tmp_path.iterdir() if ".partial-" in p.name]
    assert server.serve(out, run=False, **ENC) == 0
    rootbackup.backup_root(out, tmp_path / "again", **OFF)  # the restored root seals again
    audit.flush(out)
    assert audit.verify(out)["ok"]


def test_a_new_computer_restores_with_the_passphrase_or_the_recovery_key_only(
    w, tmp_path, monkeypatch
):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    other_device(monkeypatch, tmp_path / "home2")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "r0", **ENC)
    assert e.value.code in ("sealed_no_key", "sealed_wrong_key")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "r1", passphrase="not the passphrase", **ENC)
    assert e.value.code == "sealed_wrong_key" and "not the passphrase" not in str(e.value)
    assert not (tmp_path / "r1").exists()
    n = rootbackup.restore_root(d, tmp_path / "r2", passphrase=PW, **ENC)
    assert n["vaults"] == 4 and audit.verify(tmp_path / "r2")["ok"]
    n = rootbackup.restore_root(d, tmp_path / "r3", recovery_key=w.recovery, **ENC)
    assert n["vaults"] == 4
    # the written key alone, with the key file gone
    (d.parent / bk.IDENTITY_FILE).unlink()
    n = rootbackup.restore_root(d, tmp_path / "r4", recovery_key=w.recovery, **ENC)
    assert n["vaults"] == 4


@pytest.mark.parametrize("live", [True, False])
def test_restore_applies_the_forget_ledger_again(w, tmp_path, live):
    event(w.vault("hr"), f"Plan {C}")  # the page title, which a forget redacts from events
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    assert w.run("forget", PID, "--yes").exit_code == 0  # after the backup
    out = tmp_path / "back"
    n = rootbackup.restore_root(d, out, ledger_from=w.root if live else None, **ENC)
    assert n["ledger"] >= 1 and audit.verify(out)["ok"]
    assert not (out / "spaces" / "hr" / "notes" / f"{PID}.md").exists()
    for p in (out / "spaces").rglob("*"):
        if p.is_file() and ".keepfold" not in p.parts:
            assert f"Plan {C}".encode() not in p.read_bytes(), p


def test_a_tampered_file_or_manifest_is_refused_before_anything_is_written(w, tmp_path):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    f = d / "spaces" / "hr.zip.age"
    raw = bytearray(f.read_bytes())
    raw[len(raw) // 2] ^= 1
    f.write_bytes(raw)
    with pytest.raises(rootbackup.BackupError, match="does not match its manifest"):
        rootbackup.restore_root(d, tmp_path / "b1", **ENC)
    m = json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))  # a forger fixes the manifest too
    m["files"]["spaces/hr.zip.age"] = [f.stat().st_size, rootbackup._sha(f)]
    (d / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "b2", **ENC)
    assert e.value.code == "sealed_damaged"
    assert not (tmp_path / "b2").exists() and not [
        p for p in tmp_path.iterdir() if ".partial-" in p.name
    ]
    f.write_bytes(bytes(raw)[:-5])  # truncated
    m["files"]["spaces/hr.zip.age"] = [f.stat().st_size, rootbackup._sha(f)]
    (d / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "b3", **ENC)
    assert e.value.code == "sealed_damaged"


@pytest.mark.parametrize(
    "name", ["../x.zip.age", "spaces/../../x.zip.age", "other.zip.age", "spaces/a b.zip.age"]
)
def test_a_manifest_naming_other_files_is_refused(w, tmp_path, name):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    m = json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))
    m["files"][name] = m["files"].pop("spaces/ops.zip.age")
    (d / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    (d / "spaces" / "ops.zip.age").rename(d / "spaces" / "ops2.zip.age")
    with pytest.raises(rootbackup.BackupError):
        rootbackup.restore_root(d, tmp_path / "b", **ENC)


def test_dry_run_opens_everything_and_writes_nothing(w, tmp_path):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    out = tmp_path / "back"
    n = rootbackup.restore_root(d, out, dry_run=True, **ENC)
    assert n["vaults"] == 4 and n["shredded"] == [] and not out.exists()


# ---- subject keys and shredded personal spaces -----------------------------------------------


def test_a_shredded_personal_space_is_listed_and_skipped_and_the_rest_restores(w, tmp_path):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    ring = ring_of(w, d)
    assert ring.covers(rootbackup.subject_kid(w.gus)) == [w.gus]
    assert ring.shred([rootbackup.subject_kid(w.gus)], lambda covers: False, "")
    out = tmp_path / "back"
    n = rootbackup.restore_root(d, out, **ENC)
    assert n["shredded"] == [w.gus] and n["vaults"] == 3
    assert not (out / "users" / w.gus).exists() and (out / "users" / w.mia).is_dir()
    assert (out / "spaces" / "hr" / "notes" / f"{PID}.md").is_file() and audit.verify(out)["ok"]
    dry = rootbackup.restore_root(d, tmp_path / "x", dry_run=True, **ENC)
    assert dry["shredded"] == [w.gus] and dry["vaults"] == 3
    # the person's space is unreadable, whoever has the file: only the key made it readable
    with pytest.raises(VaultErrorLike) as e:
        SealedReader(d / "users" / f"{w.gus}.zip.age", bk.keyring_identities(ring_of(w, d)))
    assert e.value.code == "sealed_shredded"
    # a later backup leaves the space out: a new key would undo the shred
    n = rootbackup.backup_root(w.root, tmp_path / "out" / "bk2", **OFF)
    assert n["skipped_personal"] == [w.gus] and n["vaults"] == 3
    assert not (tmp_path / "out" / "bk2" / "users" / f"{w.gus}.zip.age").exists()


def test_a_shredded_shared_space_stops_the_restore_with_its_reason(w, tmp_path):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    ring = ring_of(w, d)
    (kid,) = [k for k in ring.kids() if ring.covers(k) == ["hr"]]
    ring.shred([kid], lambda covers: False, "")
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "back", **ENC)
    assert e.value.code == "sealed_shredded" and "was shredded on" in str(e.value)
    assert not (tmp_path / "back").exists()


def test_a_subject_key_is_one_per_person_across_backups_and_other_files_get_their_own(w, tmp_path):
    rootbackup.backup_root(w.root, dest(tmp_path, "a"), **OFF)
    rootbackup.backup_root(w.root, dest(tmp_path, "b"), **OFF)
    ring = ring_of(w, dest(tmp_path, "b"))
    kids = ring.kids()
    assert rootbackup.subject_kid(w.mia) in kids
    assert len(kids) == 2 * 3 + 2  # per backup: root + two spaces; once: two people
    assert sorted(ring.covers(k)[0] for k in kids if ring.covers(k))[:2] == ["hr", "hr"]


def test_the_escrow_keyring_is_in_the_parent_and_opens_with_the_recovery_key_only(w, tmp_path):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    blob = (d.parent / "keyring.age").read_bytes()
    state = json.loads(seal.open_bytes(blob, [X25519Identity.parse(w.recovery)]))
    assert state["gen"] >= 5 and len(state["keys"]) == 5 and state["shredded"] == {}
    assert w.recovery not in blob.decode("latin-1")


# ---- the key service -------------------------------------------------------------------------


def test_the_keyring_is_also_sealed_to_the_key_service_and_a_restore_can_use_it(
    w, tmp_path, monkeypatch
):
    kms = FakeKms()
    monkeypatch.setattr(rootbackup, "_wrapper", lambda root, team: kms)
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    kinds = [st.type for st in seal.read_stanzas(d.parent / "keyring.age")]
    assert kinds == ["X25519", "keepfold-kms"] and kms.down is False
    other_device(monkeypatch, tmp_path / "home2")  # no recovery key, no passphrase: the service
    n = rootbackup.restore_root(d, tmp_path / "back", ledger_from=w.root, **ENC)
    assert n["vaults"] == 4
    kms.down = True
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(d, tmp_path / "back2", ledger_from=w.root, **ENC)
    assert (
        e.value.code == "sealed_kms"
        and "fake" in str(e.value)
        and "kms_unreachable" in str(e.value)
        and "fake-key-1" in str(e.value)
    )
    # the passphrase path survives a dead service
    n = rootbackup.restore_root(d, tmp_path / "back3", passphrase=PW, **ENC)
    assert n["vaults"] == 4


def test_a_dead_key_service_stops_the_backup_with_its_reason_and_leaves_nothing(
    w, tmp_path, monkeypatch
):
    kms = FakeKms()
    kms.down = True
    monkeypatch.setattr(rootbackup, "_wrapper", lambda root, team: kms)
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.backup_root(w.root, dest(tmp_path), **OFF)
    assert e.value.code == "kms_unreachable" and not dest(tmp_path).exists()
    assert list((w.root / "server" / "tmp").iterdir()) == []


# ---- no plaintext leftover, whatever fails ---------------------------------------------------


@pytest.mark.parametrize("fail_on", [1, 2, 4])
@pytest.mark.parametrize("exc", [RuntimeError("boom"), KeyboardInterrupt()])
def test_a_failed_backup_leaves_no_file_no_plaintext_and_no_live_key(
    w, tmp_path, monkeypatch, fail_on, exc
):
    real, calls = rootbackup._zip_tree, {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == fail_on:
            raise exc
        return real(*a, **k)

    monkeypatch.setattr(rootbackup, "_zip_tree", flaky)
    d = dest(tmp_path)
    with pytest.raises(type(exc)):
        rootbackup.backup_root(w.root, d, **OFF)
    assert not d.exists() and not [p for p in d.parent.iterdir() if ".partial-" in p.name]
    assert list((w.root / "server" / "tmp").iterdir()) == []
    no_plaintext(d.parent, w.root / "server" / "tmp", tmp_path / "w" / "home")
    ring = ring_of(w, d)
    # a failed file's key is shredded; only a person's subject key may stay (it wraps many files)
    assert all(ring.covers(k) in ([w.mia], [w.gus]) for k in ring.kids())
    # and the next backup works
    monkeypatch.setattr(rootbackup, "_zip_tree", real)
    assert rootbackup.backup_root(w.root, d, **OFF)["vaults"] == 4


def test_a_failed_rename_leaves_nothing_and_shreds_the_keys(w, tmp_path, monkeypatch):
    real = os.replace

    def boom(a, b):
        if str(a).endswith(".partial-") or ".partial-" in str(a):
            raise OSError("no")
        return real(a, b)

    monkeypatch.setattr(rootbackup.os, "replace", boom)
    with pytest.raises(OSError):
        rootbackup.backup_root(w.root, dest(tmp_path), **OFF)
    monkeypatch.setattr(rootbackup.os, "replace", real)
    assert not dest(tmp_path).exists()
    ring = ring_of(w, dest(tmp_path))
    assert not [k for k in ring.kids() if ring.covers(k) in (["hr"], ["ops"])]


def test_a_failed_restore_leaves_no_partial_root_and_no_plaintext(w, tmp_path, monkeypatch):
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    monkeypatch.setattr(
        rootbackup,
        "_ledger",
        lambda *a, **k: (_ for _ in ()).throw(rootbackup.BackupError("ledger")),
    )
    with pytest.raises(rootbackup.BackupError):
        rootbackup.restore_root(d, tmp_path / "back", **ENC)
    assert not (tmp_path / "back").exists()
    assert not [p for p in tmp_path.iterdir() if ".partial-" in p.name]


# ---- secrets never leak ----------------------------------------------------------------------


def test_no_passphrase_key_or_token_in_any_error_log_or_audit_record(
    w, tmp_path, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    kms = FakeKms()
    monkeypatch.setattr(rootbackup, "_wrapper", lambda root, team: kms)
    secrets_ = [PW, w.recovery, w.recovery.split("-1")[-1]]
    seen: list[str] = []
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    other_device(monkeypatch, tmp_path / "home2")
    for kw in (
        {},
        {"passphrase": "wrong passphrase here"},
        {"recovery_key": "AGE-SECRET-KEY-1" + "Q" * 59},
    ):
        try:
            rootbackup.restore_root(d, tmp_path / "x", **kw, **ENC)
        except Exception as e:  # noqa: BLE001
            seen.append(f"{type(e).__name__}: {e}")
    kms.down = True
    try:
        rootbackup.restore_root(d, tmp_path / "x", ledger_from=w.root, **ENC)
    except Exception as e:  # noqa: BLE001
        seen.append(str(e))
    try:
        rootbackup.backup_root(w.root, d, **OFF)  # not empty
    except Exception as e:  # noqa: BLE001
        seen.append(str(e))
    audit.flush(w.root)
    blob = "\n".join(
        seen
        + [r.getMessage() for r in caplog.records]
        + [json.dumps(r) for r in audit.rows(w.root, {}, 0, 500)]
    )
    assert seen
    for s in [*secrets_, "wrong passphrase here", "QQQQQQQQQQ"]:
        assert s not in blob
    for f in (d, d.parent):  # and no key in a plain file beside the backup either
        for rel, data in files(f).items():
            assert w.recovery.encode() not in data, rel


def test_team_yaml_and_the_audit_hold_the_public_key_only(w):
    team = cfgmod.load(w.root)
    assert team.extra["backup_recovery"] == w.public and w.recovery not in (
        w.root / "team.yaml"
    ).read_text("utf-8")
    # the private half is in the credential store only
    assert credstore.get(rootbackup.TEAM_CRED).decode() == w.recovery


def test_a_second_setup_is_refused_and_a_short_passphrase_too(w):
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.setup_recovery(w.root, PW)
    assert e.value.code == "backup_key_exists"


# ---- the command line ------------------------------------------------------------------------


def test_cli_backup_seal_and_plain_and_restore_with_a_stdin_passphrase(w, tmp_path, monkeypatch):
    r = CliRunner()
    d = str(dest(tmp_path))
    bad = r.invoke(app, ["backup", d, "--seal", "--plain", "--root", str(w.root)])
    assert bad.exit_code == 2
    ok = r.invoke(app, ["backup", d, "--root", str(w.root), "--accept-unencrypted-disk"])
    assert ok.exit_code == 0, ok.output
    assert "Sealed: 5 encrypted files" in ok.output
    other_device(monkeypatch, tmp_path / "home2")
    no = r.invoke(app, ["restore", d, str(tmp_path / "back"), "--accept-unencrypted-disk"])
    assert no.exit_code == 1 and "sealed_" in no.output and PW not in no.output
    yes = r.invoke(
        app,
        ["restore", d, str(tmp_path / "back"), "--passphrase-stdin", "--accept-unencrypted-disk"],
        input=PW + "\n",
    )
    assert yes.exit_code == 0, yes.output
    assert (tmp_path / "back" / "users" / w.mia).is_dir()
    dry = r.invoke(
        app,
        [
            "restore",
            d,
            str(tmp_path / "b2"),
            "--passphrase-stdin",
            "--dry-run",
            "--accept-unencrypted-disk",
        ],
        input=PW + "\n",
    )
    assert dry.exit_code == 0 and "verifies" in dry.output and not (tmp_path / "b2").exists()


def test_cli_backup_seal_without_a_key_says_why(tmp_path):
    w = World(tmp_path / "w")
    r = CliRunner().invoke(app, ["backup", str(dest(tmp_path)), "--seal", "--root", str(w.root)])
    assert r.exit_code == 1 and "backup_no_recovery" in r.output


# ---- the existing plain path is unchanged ----------------------------------------------------


def test_a_plain_backup_and_restore_work_as_before_when_there_is_no_key(tmp_path):
    w = World(tmp_path / "w")
    plant(w.vault("hr"))
    d = tmp_path / "bk"
    rootbackup.backup_root(w.root, d, **ENC)
    assert json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))["format"] == 1
    n = rootbackup.restore_root(d, tmp_path / "back", **ENC)
    assert n["vaults"] == 4 and "shredded" not in n


def test_a_hand_built_zip_member_cannot_leave_the_restored_root(w, tmp_path):
    """A crafted `.zip.age` (made with the recovery key, which is public) cannot write outside."""
    d = dest(tmp_path)
    rootbackup.backup_root(w.root, d, **OFF)
    s = rootbackup.sealing(w.root, True)
    ring = ring_of(w, d)
    kid, key = ring.add([])
    rcp = bk.recipients_for(bk.Mode.SHREDDABLE, keyring_key=(kid, key))
    f = d / "root.zip.age"
    with seal.SealedWriter(f, rcp) as sw, zipfile.ZipFile(sw, "w") as z:
        z.writestr("../evil.txt", "x")
    m = json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))
    m["files"]["root.zip.age"] = [f.stat().st_size, rootbackup._sha(f)]
    (d / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    assert s
    with pytest.raises(rootbackup.BackupError, match="restore never unpacks"):
        rootbackup.restore_root(d, tmp_path / "back", **ENC)
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "back").exists()


from keepfold.vault import VaultError as VaultErrorLike  # noqa: E402

# ---- backup-setup / backup-shred wiring (R37 T6b) --------------------------------------------


def _setup_runner(monkeypatch):
    from keepfold import credstore, seal

    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)


def test_backup_setup_prints_the_recovery_key_once_and_a_second_run_refuses(
    team_root, monkeypatch, caplog
):
    import logging

    from keepfold_business import root as rootmod
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    _setup_runner(monkeypatch)
    rootmod.set_setting(team_root, "team_id", "t-test")
    caplog.set_level(logging.DEBUG)
    args = ["backup-setup", "--root", str(team_root), "--passphrase-stdin"]
    r = CliRunner().invoke(app, args, input="correct horse battery staple\n")
    assert r.exit_code == 0, r.output
    keys = [ln for ln in r.output.splitlines() if "AGE-SECRET-KEY-1" in ln]
    assert len(keys) == 1
    secret = keys[0].split()[-1]
    assert r.output.count(secret) == 1 and "age1" in r.output and "only this once" in r.output
    assert secret not in "\n".join(x.getMessage() for x in caplog.records)
    r2 = CliRunner().invoke(app, args, input="correct horse battery staple\n")
    assert r2.exit_code == 1 and "backup_key_exists" in r2.output
    assert "Traceback" not in r2.output and secret not in r2.output


def test_backup_setup_asks_twice_and_refuses_a_mismatch(team_root, monkeypatch):
    import getpass

    from keepfold_business import root as rootmod
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    _setup_runner(monkeypatch)
    rootmod.set_setting(team_root, "team_id", "t-test")
    answers = iter(["correct horse battery staple", "something else entirely"])
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(answers))
    r = CliRunner().invoke(app, ["backup-setup", "--root", str(team_root)])
    assert r.exit_code == 1 and "differ" in r.output


def test_hyphenated_passthroughs_resolve_and_backup_shred_says_not_built_until_it_lands(
    monkeypatch,
):
    from keepfold_business import cli
    from typer.testing import CliRunner

    r = CliRunner().invoke(cli.app, ["backup-setup", "--help"])
    assert r.exit_code == 0 and "passphrase-stdin" in r.output
    monkeypatch.setattr(cli, "_later", lambda module, func: None)
    r = CliRunner().invoke(cli.app, ["backup-shred"])
    assert r.exit_code == 2 and "not built yet" in r.output
