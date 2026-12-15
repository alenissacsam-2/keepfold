"""The operator's commands on the server machine: `backup`, `export` and `forget` (B8's CLI twins
of the pages). They run the engines the pages run, as the admin named `cli`."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path

import kit
import pytest
from keepfold_business import access, audit, cascade, exports, policy, rootbackup, server, spaces
from keepfold_business import root as rootmod
from keepfold_business.cli import app
from typer.testing import CliRunner

from keepfold import seams
from keepfold.events import EventLog
from keepfold.vault import Vault

C = "clicanary5k"
PID = "merger-plan"


def fde(on: bool):
    """A Windows probe: BitLocker 1 (on) or 0 (off) for any drive."""
    return lambda args: (0, "1\n" if on else "0\n") if args[0] == "powershell" else (1, "")


ENC = dict(runner=fde(True), system="Windows")


def plant(vault: Path, pid=PID, text=C):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "Plan {text}"\nkind: "note"\n---\n# Plan {text}\n', "utf-8"
    )
    event(vault, f"saved {text}")


def event(vault: Path, text: str):
    with seams.acting_as(access.SYSTEM):
        EventLog(Vault(vault)).append(
            session="cli", kind="log", source="self", fields={"payload": {"text": text}}
        )


class World:
    def __init__(self, tmp_path):
        self.root = (tmp_path / "team").resolve()
        assert rootmod.init_root(self.root, hosts=["localhost"]) == 0
        self.st = kit.store(self.root)
        self.admin = kit.user(self.st, "root", "admin")
        self.mia = kit.user(self.st, "mia")
        self.gus = kit.user(self.st, "gus", status="disabled")
        for sid in ("hr", "ops"):
            spaces.create(self.root, self.st, sid, sid.upper(), by=self.admin)
        self.pm = spaces.ensure_personal(self.root, self.mia)
        self.pg = spaces.ensure_personal(self.root, self.gus)

    def vault(self, key: str) -> Path:
        return self.root / ("users" if key.startswith("u-") else "spaces") / key

    def run(self, *args, input=None):
        return CliRunner().invoke(app, [*args, "--root", str(self.root)], input=input)

    def rows(self, action: str) -> list[dict]:
        audit.flush(self.root)
        return [r for r in audit.rows(self.root, {}, 0, 500) if r["action"] == action]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


# ---- backup ----------------------------------------------------------------------------------


def vault_lines(vault: Path) -> list[str]:
    return [
        ln
        for p in sorted(vault.rglob("*.jsonl"))
        for ln in p.read_text("utf-8").splitlines()
        if ln.strip()
    ]


def test_a_backup_taken_while_the_server_writes_is_whole(w, tmp_path):
    plant(w.vault("hr"))
    plant(w.vault(w.mia))
    audit.hid(w.root, "hr", PID)  # makes the audit key, which the copy must hold too
    stop, errors, made = threading.Event(), [], {"n": 0}

    def writer():  # events in a vault, rows in team.db and records in the audit, all at once
        try:
            with seams.acting_as(access.SYSTEM):
                log = EventLog(Vault(w.vault("hr")))
                while not stop.is_set():
                    log.append(
                        session="cli",
                        kind="log",
                        source="self",
                        fields={"payload": {"text": f"line {made['n']}"}},
                    )
                    w.st.users_add(f"w{made['n']}@firm.test", "W", "member", "invited")
                    audit.record(
                        w.root, "token.create", actor="writer", via="web", meta={"n": made["n"]}
                    )
                    made["n"] += 1
                    time.sleep(0.002)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=writer)
    t.start()
    while made["n"] < 5:
        time.sleep(0.01)
    live_before = len(vault_lines(w.vault("hr")))
    dest = tmp_path / "bk"
    counts = rootbackup.backup_root(w.root, dest, **ENC)
    stop.set()
    t.join()
    assert not errors, errors
    assert made["n"] > 5 and counts["vaults"] == 4  # hr, ops, mia's and gus's
    assert not [p for p in dest.rglob("lock")]  # no lock file is carried over
    # the audit chain verifies on the copy, and the team.db opens whole
    assert audit.verify(dest)["ok"]
    with closing(sqlite3.connect(dest / "server" / "team.db")) as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("SELECT count(*) FROM users").fetchone()[0] >= 3 + 1
    # every line of a vault's events is whole, and the copy holds what was there before it began
    lines = vault_lines(dest / "spaces" / "hr")
    assert len(lines) >= live_before and all(json.loads(ln) for ln in lines)
    # the vault's files match the live ones (the writer only appends events), page for page
    for p in (w.vault("hr") / "notes").glob("*.md"):
        assert (dest / "spaces" / "hr" / "notes" / p.name).read_bytes() == p.read_bytes()
    assert (dest / "team.yaml").read_bytes() == (w.root / "team.yaml").read_bytes()
    assert (dest / "server" / "audit" / "key").read_bytes() == (
        w.root / "server" / "audit" / "key"
    ).read_bytes()
    assert not [p for p in dest.rglob("*") if p.name.endswith(("-wal", "-shm", ".tmp"))]
    assert not [p for p in tmp_path.iterdir() if ".partial-" in p.name]
    # the server starts on the copy
    assert server.serve(dest, run=False, **ENC) == 0
    # and one record says it was made, with counts and no path
    (rec,) = w.rows("backup.create")
    assert rec["actor"] == "cli" and rec["via"] == "cli"
    assert rec["meta"]["vaults"] == 4 and rec["meta"]["unencrypted_disk"] is False
    assert str(dest) not in json.dumps(rec) and C not in json.dumps(rec)


def test_a_backup_is_refused_inside_the_root_or_into_a_full_folder(w, tmp_path):
    with pytest.raises(rootbackup.BackupError, match="inside the team root"):
        rootbackup.backup_root(w.root, w.root / "server" / "bk", **ENC)
    full = tmp_path / "full"
    full.mkdir()
    (full / "x.txt").write_text("x")
    with pytest.raises(rootbackup.BackupError, match="not an empty folder"):
        rootbackup.backup_root(w.root, full, **ENC)
    empty = tmp_path / "empty"
    empty.mkdir()
    rootbackup.backup_root(w.root, empty, **ENC)  # an empty one is fine
    assert (empty / "server" / "team.db").is_file()
    assert len(w.rows("backup.create")) == 1  # the refused ones wrote no record


def test_a_backup_needs_an_encrypted_disk_unless_accepted_and_audited(w, tmp_path):
    dest = tmp_path / "bk"
    off = dict(runner=fde(False), system="Windows")
    with pytest.raises(rootbackup.DiskRefused, match="not on an encrypted disk"):
        rootbackup.backup_root(w.root, dest, **off)
    assert not dest.exists() and not w.rows("backup.create")
    unknown = dict(runner=lambda a: (127, ""), system="Windows")  # unknown counts as off
    with pytest.raises(rootbackup.DiskRefused):
        rootbackup.backup_root(w.root, dest, **unknown)
    rootbackup.backup_root(w.root, dest, accept_unencrypted_disk=True, **off)
    assert dest.is_dir() and w.rows("backup.create")[0]["meta"]["unencrypted_disk"] is True


def test_a_chain_that_does_not_verify_leaves_no_backup(w, tmp_path):
    audit.record(w.root, "token.create", actor="x", via="web")
    seg = sorted((w.root / "server" / "audit").glob("????-??.jsonl"))[-1]
    seg.write_text(seg.read_text("utf-8").replace('"token.create"', '"token.revoke"', 1), "utf-8")
    dest = tmp_path / "bk"
    with pytest.raises(rootbackup.BackupError, match="does not verify"):
        rootbackup.backup_root(w.root, dest, **ENC)
    assert not dest.exists() and not [p for p in tmp_path.iterdir() if ".partial-" in p.name]
    assert not w.rows("backup.create")


def test_the_backup_command(w, tmp_path, monkeypatch):
    dest = tmp_path / "bk"
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: "not encrypted")
    r = w.run("backup", str(dest))
    assert r.exit_code == 3 and "Not backed up" in r.output and not dest.exists()
    r = w.run("backup", str(dest), "--accept-unencrypted-disk")
    assert r.exit_code == 0, r.output
    assert "audit chain verifies" in r.output and "stop the server" in r.output
    assert w.run("backup", str(w.root / "inside")).exit_code == 1
    assert w.run("backup", str(dest)).exit_code == 1  # now it is not empty
    monkeypatch.setattr(rootmod, "disk_problem", lambda *a, **k: None)
    assert (
        CliRunner()
        .invoke(
            app,
            ["backup", str(tmp_path / "nope")],
            env={"KEEPFOLD_TEAM_ROOT": str(tmp_path / "not-a-root")},
        )
        .exit_code
        == 2
    )


def test_the_closed_audit_list_has_backup_create():
    assert "backup.create" in audit.ACTIONS


# ---- export ----------------------------------------------------------------------------------


def names(zp: Path) -> str:
    with zipfile.ZipFile(zp) as z:
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def zip_in(out: str) -> Path:
    return Path(out.split("Exported to ", 1)[1].splitlines()[0].strip())


def test_export_a_space_and_copy_it_out(w, tmp_path):
    plant(w.vault("hr"))
    plant(w.vault("ops"), "other", "opsonly")
    r = w.run("export", "hr")
    assert r.exit_code == 0, r.output
    z = zip_in(r.output)
    assert z.is_file() and z.parent.parent == w.root / "server" / "exports"
    assert C in names(z) and "opsonly" not in names(z)
    out = tmp_path / "hr.zip"
    r = w.run("export", "hr", "--out", str(out))
    assert r.exit_code == 0 and out.is_file() and zipfile.is_zipfile(out)
    assert w.run("export", "hr", "--out", str(out)).exit_code == 1  # never over a file
    rec = w.rows("export.space")[0]
    assert (rec["actor"], rec["via"], rec["space"], rec["meta"]) == (
        "cli",
        "cli",
        "hr",
        {"admin": True},
    )
    assert w.run("export", "nope").exit_code == 1
    assert w.run("export", "../users").exit_code == 1


def test_export_a_personal_space_needs_a_gone_person_and_a_reason(w):
    plant(w.vault(w.gus), "gus-note", "gusprivate")
    plant(w.vault(w.mia), "mia-note", "miaprivate")
    assert w.run("export", "gus@firm.test").exit_code == 1  # no reason
    assert w.run("export", "mia@firm.test", "--reason", "audit").exit_code == 1  # still active
    r = w.run("export", "gus@firm.test", "--reason", "offboarding")
    assert r.exit_code == 0 and "gusprivate" in names(zip_in(r.output))
    assert w.run("export", w.gus, "--reason", "by id").exit_code == 0
    assert w.run("export", "nobody@firm.test", "--reason", "x").exit_code == 1
    rec = w.rows("export.personal")[0]
    assert (rec["actor"], rec["via"], rec["meta"]) == ("cli", "cli", {"owner": False})


def test_export_works_in_every_license_state(w, monkeypatch):
    plant(w.vault("hr"))
    monkeypatch.setattr(policy, "_shared_allowed", lambda root: False)
    r = w.run("export", "hr")
    assert r.exit_code == 0 and C in names(zip_in(r.output))


# ---- forget ----------------------------------------------------------------------------------


def test_forget_with_yes_removes_the_page_everywhere_and_prints_the_receipt(w):
    for key in ("hr", "ops", w.gus):
        plant(w.vault(key))
    plant(w.vault(w.mia))  # an active person's personal space is never reached
    r = w.run("forget", PID, "--yes")
    assert r.exit_code == 0, r.output
    assert "hr (space)" in r.output and "ops (space)" in r.output and "Forgotten from" in r.output
    assert "Backups of the team root" in r.output and "keepfold business backup" in r.output
    assert C not in r.output
    assert not (w.vault("hr") / "notes" / f"{PID}.md").exists()
    assert not (w.vault(w.gus) / "notes" / f"{PID}.md").exists()
    assert (w.vault(w.mia) / "notes" / f"{PID}.md").exists()
    rows = w.rows("forget.page")
    assert sorted(r["space"] for r in rows) == sorted(["hr", "ops", w.gus])
    assert all(r["actor"] == "cli" and r["via"] == "cli" for r in rows)
    assert C not in json.dumps(rows) and audit.verify(w.root)["ok"]


def test_forget_asks_for_the_ref_and_a_space_ref_limits_it(w):
    for key in ("hr", "ops"):
        plant(w.vault(key))
    r = w.run("forget", f"@hr/{PID}", input="wrong\n")
    assert r.exit_code == 1 and "Not confirmed" in r.output and "hr (space)" in r.output
    assert (w.vault("hr") / "notes" / f"{PID}.md").exists()
    assert w.run("forget", f"@hr/{PID}", input="").exit_code == 1  # nothing typed
    r = w.run("forget", f"@hr/{PID}", input=f"@hr/{PID}\n")
    assert r.exit_code == 0 and "ops" not in r.output.split("Forgotten from")[1].splitlines()[0]
    assert not (w.vault("hr") / "notes" / f"{PID}.md").exists()
    assert (w.vault("ops") / "notes" / f"{PID}.md").exists()


def test_forget_of_a_page_that_is_nowhere_changes_nothing(w):
    plant(w.vault("hr"), "other", "keep")
    r = w.run("forget", "no-such-page", "--yes")
    assert r.exit_code == 1 and "Nothing to forget" in r.output
    assert w.run("forget", "@nospace/page", "--yes").exit_code == 1
    assert not w.rows("forget.page")
    assert (w.vault("hr") / "notes" / "other.md").exists()


def test_the_operator_view_reads_no_shared_space(w):
    v = exports.operator(w.root).view
    assert v.role == "admin" and not (v.read or v.write or v.steward)
    assert cascade.find_everywhere(w.root, v, PID) == []
