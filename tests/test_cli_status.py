"""`keepfold status [--json]`: the stable key set, exit 3 with no vault, read-only, the remote
design's keys with injected probes, and `version --json`'s `remote_protocol`."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import app_running, fde, taint
from keepfold.cli import app
from keepfold.gpu import detect
from keepfold.night import schedule

runner = CliRunner()
FIXTURES = Path(__file__).parent / "fixtures"
KEYS = {
    "version", "remote_protocol", "vault", "format", "brain", "index", "model", "gpu",
    "local_llm", "last_sync", "app_running", "night_schedule", "linger", "disk_encryption",
    "ssh_guard",
}  # fmt: skip


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_CLIENT", raising=False)
    monkeypatch.setattr(
        detect, "state", lambda *a, **k: {"name": None, "usable": False, "pack": None}
    )
    monkeypatch.setattr(fde, "cached", lambda *a, **k: fde.Status("off", "", ""))
    monkeypatch.setattr(schedule, "status", lambda: {"on": False, "kind": "cron"})
    monkeypatch.setattr(app_running, "running_url", lambda: None)
    return root


def _status(vault, *extra):
    r = runner.invoke(app, ["status", "--json", "--vault", str(vault), *extra])
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)


def _tree(root):
    return {str(p): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}


def test_json_keys_are_the_stable_set(vault):
    got = _status(vault)
    assert set(got) == KEYS
    assert set(got["vault"]) == {"path", "exists"}
    assert set(got["brain"]) == {"running", "pid"}
    assert set(got["index"]) == {"state", "pages"}


def test_text_form_is_one_screen(vault):
    r = runner.invoke(app, ["status", "--vault", str(vault)])
    assert r.exit_code == 0 and len(r.stdout.splitlines()) <= 14


def test_no_vault_exits_3_with_a_hint(monkeypatch, tmp_path):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    r = runner.invoke(app, ["status"])
    assert r.exit_code == 3
    assert "keepfold setup" in r.output


def test_status_changes_nothing_in_the_vault(vault):
    before = _tree(vault)
    _status(vault)
    assert _tree(vault) == before


def test_the_remote_keys_with_injected_probes(vault, monkeypatch):
    got = _status(vault)
    assert got["remote_protocol"] == 1
    assert got["disk_encryption"] == {"state": "off", "method": ""}
    assert got["ssh_guard"] == {"over_ssh": False, "would_refuse": False, "override": False}
    monkeypatch.setenv("SSH_CONNECTION", "1.2.3.4 1 5.6.7.8 22")
    monkeypatch.setattr(fde, "cached", lambda *a, **k: fde.Status("on", "LUKS/dm-crypt", ""))
    got = _status(vault)
    assert got["disk_encryption"] == {"state": "on", "method": "LUKS/dm-crypt"}
    assert got["ssh_guard"]["over_ssh"] and not got["ssh_guard"]["would_refuse"]
    monkeypatch.setattr(fde, "cached", lambda *a, **k: fde.Status("off", "", ""))
    assert _status(vault)["ssh_guard"]["would_refuse"] is True
    monkeypatch.setattr(taint, "config", lambda: {"remote": {"allow_unencrypted_disk": True}})
    got = _status(vault)["ssh_guard"]
    assert got["override"] is True and got["would_refuse"] is False


def test_version_json_has_remote_protocol():
    r = runner.invoke(app, ["version", "--json"])
    assert json.loads(r.stdout)["remote_protocol"] == 1


def test_brain_state_is_what_status_prints(vault):
    import os

    from keepfold import brain_proto

    assert brain_proto.state(vault) == {"running": False, "pid": None} == _status(vault)["brain"]
    files = brain_proto.paths(brain_proto.vault_key(vault))
    files.json.parent.mkdir(parents=True, exist_ok=True)
    files.json.write_text(json.dumps({"v": 2, "pid": os.getpid()}), encoding="utf-8")
    live = {"running": True, "pid": os.getpid()}
    assert brain_proto.state(vault) == live == _status(vault)["brain"]
    files.json.write_text("not json", encoding="utf-8")  # a damaged file reads as off
    assert brain_proto.state(vault) == {"running": False, "pid": None}
    assert brain_proto.state(str(vault.parent / "other")) == {"running": False, "pid": None}
