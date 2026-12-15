"""R32: `restore` puts a backup into an empty root, checks it first, applies the forget ledger again
(nothing forgotten after the backup comes back), and the admin Status page shows the server's
health."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from gate_kit import build_world, leaks, sign_in_both
from keepfold_business import audit, rootbackup, server
from keepfold_business import root as rootmod
from keepfold_business.cli import app
from test_cli_ops import ENC, PID, C, World, event, plant
from typer.testing import CliRunner
from webkit import call

A = "/api/team/admin/"
T = f"Plan {C}"  # the title of the planted page: the phrase a forget takes out of events


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != "lock"
    }


def made(w, tmp_path, name="bk") -> Path:
    plant(w.vault("hr"))
    plant(w.vault(w.gus))  # a disabled person: the forget reaches it
    audit.record(w.root, "token.create", actor="t", via="web")
    dest = tmp_path / name
    rootbackup.backup_root(w.root, dest, **ENC)
    return dest


def test_restore_onto_empty_root_roundtrip(w, tmp_path):
    bk = made(w, tmp_path)
    (w.vault("hr") / ".keepfold").mkdir(exist_ok=True)
    out = tmp_path / "back"
    n = rootbackup.restore_root(bk, out, **ENC)
    assert n["vaults"] == 4 and n["records"] >= 1 and n["ledger"] == 0
    assert audit.verify(out)["ok"]
    got, want = tree(out), tree(bk)
    want.pop(rootbackup.MANIFEST)
    got.pop(rootbackup.MANIFEST, None)

    def no_audit(t):
        return {k: v for k, v in t.items() if not k.startswith("server/audit/")}

    assert no_audit(got) == no_audit(want)  # nothing added, nothing lost (no cache in the backup)
    assert audit.verify(out)["records"] == n["records"] + 1  # plus the restore.create record
    assert not [p for p in tmp_path.iterdir() if ".partial-" in p.name]
    assert server.serve(out, run=False, **ENC) == 0  # the server starts on it
    empty = tmp_path / "empty"
    empty.mkdir()
    rootbackup.restore_root(bk, empty, **ENC)  # an empty folder is fine
    assert (empty / "team.yaml").is_file()


def test_restore_leaves_the_caches_to_rebuild(w, tmp_path):
    plant(w.vault("hr"))
    kf = w.vault("hr") / ".keepfold"
    kf.mkdir(exist_ok=True)
    (kf / "index-snapshot.json").write_text("{}", "utf-8")
    (kf / "vectors").mkdir(exist_ok=True)
    (kf / "vectors" / "a.bin").write_bytes(b"x")
    bk = tmp_path / "bk"
    rootbackup.backup_root(w.root, bk, **ENC)
    out = tmp_path / "back"
    rootbackup.restore_root(bk, out, **ENC)
    assert not (out / "spaces" / "hr" / ".keepfold" / "vectors").exists()
    assert not (out / "spaces" / "hr" / ".keepfold" / "index.db").exists()


def test_a_backup_never_holds_the_fold_checkpoints(w, tmp_path):
    """R72 T6: `.keepfold/folds` holds question text and is never backed up (the privacy page)."""
    plant(w.vault("hr"))
    d = w.vault("hr") / ".keepfold" / "folds"
    d.mkdir(parents=True, exist_ok=True)
    (d / "levels-latest.json.z").write_bytes(b"slot")
    bk = tmp_path / "bk"
    rootbackup.backup_root(w.root, bk, **ENC)
    assert not [p for p in bk.rglob("*") if "folds" in p.parts or p.name.endswith(".json.z")]
    assert rootbackup._cache("spaces/hr/.keepfold/folds/levels-latest.json.z")  # an older backup


def test_restore_refuses_non_empty_target(w, tmp_path):
    bk = made(w, tmp_path)
    full = tmp_path / "full"
    full.mkdir()
    (full / "keep.txt").write_text("mine", "utf-8")
    with pytest.raises(rootbackup.BackupError, match="not an empty folder"):
        rootbackup.restore_root(bk, full, **ENC)
    assert [p.name for p in full.iterdir()] == ["keep.txt"]
    with pytest.raises(rootbackup.BackupError, match="not an empty folder"):
        rootbackup.restore_root(bk, w.root, **ENC)  # never over a live root
    with pytest.raises(rootbackup.BackupError, match="inside each other"):
        rootbackup.restore_root(bk, bk / "sub", **ENC)
    assert not [p for p in tmp_path.iterdir() if ".partial-" in p.name]


@pytest.mark.parametrize("how", ["edit", "delete", "add", "no_manifest", "link"])
def test_restore_refuses_tampered_backup(w, tmp_path, how):
    bk = made(w, tmp_path)
    page = bk / "spaces" / "hr" / "notes" / f"{PID}.md"
    if how == "edit":
        page.write_text(page.read_text("utf-8") + "\nedited", "utf-8")
    elif how == "delete":
        page.unlink()
    elif how == "add":
        (bk / "extra.txt").write_text("x", "utf-8")
    elif how == "no_manifest":
        (bk / rootbackup.MANIFEST).unlink()
    else:
        try:
            (bk / "ln").symlink_to(page)
        except OSError:
            pytest.skip("no symlinks here")
    out = tmp_path / "back"
    with pytest.raises(rootbackup.BackupError, match="not restored"):
        rootbackup.restore_root(bk, out, **ENC)
    assert not out.exists() and not [p for p in tmp_path.iterdir() if ".partial-" in p.name]


def test_restore_refuses_a_manifest_path_outside_the_backup(w, tmp_path):
    bk = made(w, tmp_path)
    m = json.loads((bk / rootbackup.MANIFEST).read_text("utf-8"))
    m["files"]["../evil"] = [1, "0" * 64]
    (bk / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    with pytest.raises(rootbackup.BackupError, match="outside the backup"):
        rootbackup.restore_root(bk, tmp_path / "back", **ENC)


def test_restore_refuses_a_broken_audit_chain(w, tmp_path):
    bk = made(w, tmp_path)
    seg = sorted((bk / "server" / "audit").glob("*.jsonl"))[0]
    seg.write_text(seg.read_text("utf-8").replace('"ok"', '"no"', 1), "utf-8")
    m = json.loads((bk / rootbackup.MANIFEST).read_text("utf-8"))  # a forger fixes the manifest too
    rel = seg.relative_to(bk).as_posix()
    m["files"][rel] = [seg.stat().st_size, rootbackup._sha(seg)]
    (bk / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")
    with pytest.raises(rootbackup.BackupError, match="audit chain does not verify"):
        rootbackup.restore_root(bk, tmp_path / "back", **ENC)
    assert not (tmp_path / "back").exists()


def raw_hits(root: Path, text: str) -> list[str]:
    return [
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and text.encode() in p.read_bytes()
    ]


@pytest.mark.parametrize("live", [True, False])
def test_restore_reapplies_redaction_ledger(w, tmp_path, live):
    plant(w.vault("hr"))
    event(w.vault("hr"), T)  # the page title, which a forget redacts from events
    bk = made(w, tmp_path)
    assert raw_hits(bk, T)  # the backup holds the text
    r = w.run("forget", PID, "--yes")  # after the backup
    assert r.exit_code == 0, r.output
    out = tmp_path / "back"
    n = rootbackup.restore_root(bk, out, ledger_from=w.root if live else None, **ENC)
    # with the live root: its ledger. Without it: this device's own record of the forget
    assert n["ledger"] >= 1
    assert raw_hits(w.root, T) == []  # the live forget got it all, so the restore must too
    assert raw_hits(out, T) == []
    assert not (out / "spaces" / "hr" / "notes" / f"{PID}.md").exists()
    assert audit.verify(out)["ok"]


def test_restore_refuses_a_forget_it_cannot_apply(w, tmp_path, monkeypatch):
    from keepfold import tombstone

    bk = made(w, tmp_path)
    assert w.run("forget", PID, "--yes").exit_code == 0
    monkeypatch.setattr(tombstone, "keys", lambda: ())  # this device lost the forget key
    with pytest.raises(rootbackup.BackupError, match="nothing was restored|cannot be applied"):
        rootbackup.restore_root(bk, tmp_path / "back", ledger_from=w.root, **ENC)
    assert not (tmp_path / "back").exists()


def test_restore_cli_dry_run(w, tmp_path, monkeypatch):
    bk = made(w, tmp_path)
    out = tmp_path / "back"
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: None)
    r = CliRunner().invoke(app, ["restore", str(bk), str(out), "--dry-run"])
    assert r.exit_code == 0 and "Nothing was written" in r.output, r.output
    assert not out.exists()
    r = CliRunner().invoke(app, ["restore", str(bk), str(out)])
    assert r.exit_code == 0 and "audit chain verifies" in r.output, r.output
    assert (out / "team.yaml").is_file()
    again = CliRunner().invoke(app, ["restore", str(bk), str(out)])
    assert again.exit_code == 1 and "Not restored" in again.output  # not empty now
    (bk / "team.yaml").write_text("x", "utf-8")
    bad = CliRunner().invoke(app, ["restore", str(bk), str(tmp_path / "b2"), "--dry-run"])
    assert bad.exit_code == 1 and "manifest" in bad.output
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: "not encrypted")
    r = CliRunner().invoke(app, ["restore", str(bk), str(tmp_path / "b3")])
    assert r.exit_code in (1, 3)  # the tampered backup is refused first; a good one hits the disk


def test_restore_cli_refuses_an_unencrypted_disk(w, tmp_path, monkeypatch):
    bk = made(w, tmp_path)
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: "not encrypted")
    r = CliRunner().invoke(app, ["restore", str(bk), str(tmp_path / "back")])
    assert r.exit_code == 3 and not (tmp_path / "back").exists()


def test_restore_records_restore_create_with_counts(w, tmp_path):
    bk = made(w, tmp_path)
    out = tmp_path / "back"
    rootbackup.restore_root(bk, out, dry_run=True, **ENC)
    assert not out.exists()  # a dry run writes no root, so no record
    n = rootbackup.restore_root(bk, out, **ENC)
    (rec,) = audit.rows(out, {"action": "restore.create"})
    assert rec["meta"] == n and rec["actor"] == "system" and rec["via"] == "cli"
    assert audit.verify(out)["ok"]


def test_a_failed_restore_record_is_reported_never_not_restored(w, tmp_path, monkeypatch):
    bk = made(w, tmp_path)
    out = tmp_path / "back"
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: None)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(rootbackup.audit, "record", boom)
    r = CliRunner().invoke(app, ["restore", str(bk), str(out)])
    assert r.exit_code == 0 and "Not restored" not in r.output, r.output
    assert "restore.create audit record was not" in r.output and (out / "team.yaml").is_file()


# ---- the status page ----------------------------------------------------------------------


@pytest.fixture
def web(team_root, team_cfg, https_app, tmp_path):
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    app = w.client.app  # team.yaml names the folder the server looks in
    app.state.cfg = replace(app.state.cfg, backup_dir=str(tmp_path / "backups"))
    return w


def test_status_page_admin_only_and_escaped(web, tmp_path):
    assert call(web, None, "GET", A + "status").status_code == 401
    assert call(web, "b", "GET", A + "status").status_code == 403
    assert call(web, "admin", "POST", A + "status").status_code == 405
    s = call(web, "admin", "GET", A + "status")
    assert s.status_code == 200
    d = s.json()
    assert d["backup"]["made"] is None  # none yet
    assert d["audit"]["ok"] is True and isinstance(d["audit"]["head"], int | type(None))
    assert d["disk"]["free"] > 0 and d["counts"]["users"] >= 2 and "spaces" in d["counts"]
    assert d["store"]["team_db"] == "ok"
    assert not leaks(s.text)
    # a backup the server knows (team.yaml backup_dir) shows its time and size; a hostile folder
    # name is never shown
    bk = tmp_path / "backups" / "mon&amp;day"
    rootbackup.backup_root(web.root, bk, **ENC)
    d = call(web, "admin", "GET", A + "status").json()
    assert d["backup"]["made"] and d["backup"]["bytes"] > 0 and d["backup"]["source"] == "manifest"
    assert "amp" not in json.dumps(d) and str(tmp_path) not in json.dumps(d)
    js = (Path(rootbackup.__file__).parent / "assets" / "team" / "admin.js").read_text("utf-8")
    assert '"status"' in js and "innerHTML" not in js.split('"status"', 1)[1]
