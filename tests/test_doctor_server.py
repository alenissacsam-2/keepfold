"""`keepfold doctor` rows for a Linux server: linger and the non-interactive PATH. The probes
(`server._run`), `shutil.which` and the platform are faked; no systemctl or shell runs."""

from __future__ import annotations

import pytest

from keepfold import doctor
from keepfold.doctor import server


def fake(monkeypatch, answers: dict[str, tuple[bool, str]], which=True):
    seen = []

    def run(args):
        seen.append(args)
        return answers.get(args[0], (False, ""))

    monkeypatch.setattr(server, "_run", run)
    monkeypatch.setattr(server.shutil, "which", lambda n: f"/bin/{n}" if which else None)
    monkeypatch.setattr(server.getpass, "getuser", lambda: "ana")
    return seen


def test_linger_off_with_an_enabled_unit_warns(monkeypatch):
    fake(
        monkeypatch,
        {"systemctl": (True, "keepfold-night.timer enabled"), "loginctl": (True, "Linger=no\n")},
    )
    [(status, _, detail, fix)] = server.check_linger()
    assert status == "WARN" and "stops when you log out" in detail
    assert fix == "Run `loginctl enable-linger ana`."


def test_linger_on_passes(monkeypatch):
    fake(
        monkeypatch,
        {"systemctl": (True, "keepfold-night.timer enabled"), "loginctl": (True, "Linger=yes\n")},
    )
    assert server.check_linger()[0][0] == "PASS"


@pytest.mark.parametrize("units", [(True, ""), (False, "")])
def test_no_enabled_unit_or_no_systemctl_adds_no_row(monkeypatch, units):
    seen = fake(monkeypatch, {"systemctl": units})
    assert server.check_linger() == []
    assert all(a[0] != "loginctl" for a in seen)


def test_loginctl_failing_adds_no_row(monkeypatch):
    fake(monkeypatch, {"systemctl": (True, "keepfold-night.timer enabled")})
    assert server.check_linger() == []


def test_path_missing_in_a_non_interactive_shell_warns(monkeypatch):
    fake(monkeypatch, {"bash": (True, ""), "sh": (True, "/home/ana/.local/bin/keepfold")})
    [(status, _, detail, fix)] = server.check_ssh_path()
    assert status == "WARN" and "`bash -lc`" in detail and "`sh -c`" not in detail
    assert "full path" in fix and "~/.profile" in fix


def test_path_found_by_both_passes(monkeypatch):
    fake(monkeypatch, {"bash": (True, "/x/keepfold"), "sh": (True, "/x/keepfold")})
    assert server.check_ssh_path()[0][0] == "PASS"


def test_path_row_skipped_when_keepfold_is_not_here(monkeypatch):
    fake(monkeypatch, {}, which=False)
    assert server.check_ssh_path() == []


def test_rows_apply_only_on_linux(monkeypatch):
    fake(monkeypatch, {"bash": (True, ""), "sh": (True, "")})
    monkeypatch.setattr(server.sys, "platform", "win32")
    assert server.check_server() == []
    monkeypatch.setattr(server.sys, "platform", "linux")
    assert doctor.check_server()[0][0] == "WARN"
