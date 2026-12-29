"""`keepfold remote join` and `leave` (RM-6), through the fake ssh (tests/remote_fake_ssh.py): the
server's `version --json` and `status --json` come from the real commands in the fake server home.
The AI app here is Gemini CLI, whose files live under the temp home; nothing reaches the real home
or the owner's app configs."""

import json
import os
import stat
from pathlib import Path

import pytest
from conftest_remote import fake_remote  # noqa: F401  (the fixture)
from remote_cfg import make_cfg
from typer.testing import CliRunner

from keepfold import clients, entry, mcp_server, remote, taint
from keepfold.cli import app, common
from keepfold.remote import config, join, transport

SETTINGS_TEXT = '{\n  "theme": "dark"\n}\n'
APP = ["--apps", "gemini-cli"]


@pytest.fixture
def env(home, fake_remote, monkeypatch):  # noqa: F811
    """A temp home with Gemini CLI's settings.json, a file standing in for ssh, and the fake ssh."""
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)
    monkeypatch.setattr(clients, "mcp_command", lambda: "keepfold-test")
    monkeypatch.setattr(common, "is_terminal", lambda: False)
    (home / ".gemini").mkdir()
    settings = home / ".gemini" / "settings.json"
    settings.write_bytes(SETTINGS_TEXT.encode())
    ssh = home / "ssh"
    ssh.write_text("", encoding="utf-8")
    assert str(remote.remote_json_path()).startswith(str(home))  # never the real home
    return type("Env", (), {"home": home, "fake": fake_remote, "settings": settings, "ssh": ssh})


def run(env, *args, **kw):
    return CliRunner().invoke(app, ["remote", *args], **kw)


def join_args(env, *extra):
    return ["join", "me@vps.example.com", "--ssh", str(env.ssh), *APP, *extra]


def test_join_shows_the_plan_asks_then_writes_everything(env, monkeypatch):
    monkeypatch.setattr(common, "is_terminal", lambda: True)
    r = run(env, *join_args(env), input="y\n")
    assert r.exit_code == 0, r.output
    assert r.output.index("Plan:") < r.output.index("Point these apps") < r.output.index("Done:")
    assert "Keepfold" in r.output and "names" in r.output and "hash" in r.output
    cfg = config.load()
    assert (cfg.host, cfg.user, cfg.label_mode) == ("vps.example.com", "me", "names")
    assert cfg.server_version and len(cfg.label_salt) == 64
    if os.name == "posix":
        assert stat.S_IMODE(remote.remote_json_path().stat().st_mode) == 0o600
    entry_ = json.loads(env.settings.read_text(encoding="utf-8"))["mcpServers"]["keepfold"]
    assert entry_ == {"command": "keepfold-test", "args": ["remote", "mcp"]}
    files = json.loads(join.record_path().read_text(encoding="utf-8"))["files"]
    assert any(f["file"] == str(env.settings) and f["backup"] for f in files)
    assert (env.home / ".gemini" / "GEMINI.md").is_file()
    calls = [c["argv"][-4:] for c in env.fake.log()]
    assert any("version" in c for c in calls) and any("status" in c for c in calls)


def test_a_no_answers_changes_nothing(env, monkeypatch):
    monkeypatch.setattr(common, "is_terminal", lambda: True)
    r = run(env, *join_args(env), input="n\n")
    assert r.exit_code == 1 and not remote.joined()
    assert env.settings.read_bytes() == SETTINGS_TEXT.encode()


def test_without_a_terminal_or_yes_it_exits_2_before_any_ssh(env):
    r = run(env, *join_args(env))
    assert r.exit_code == 2 and "--yes" in r.output
    assert env.fake.log() == [] and not remote.joined()


def test_dry_run_writes_nothing(env):
    r = run(env, *join_args(env, "--dry-run"))
    assert r.exit_code == 0 and "Plan:" in r.output, r.output
    assert not remote.joined() and not join.record_path().exists()
    assert env.settings.read_bytes() == SETTINGS_TEXT.encode()


@pytest.mark.parametrize("mode", ["hostkey", "noise", "fail255"])
def test_ssh_failures_stop_the_join_with_their_message(env, mode):
    env.fake.mode(mode)
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and not remote.joined()
    assert {"hostkey": "host key", "noise": "prints text", "fail255": "cannot reach"}[
        mode
    ] in r.output
    assert env.settings.read_bytes() == SETTINGS_TEXT.encode()


def test_an_incompatible_protocol_or_version_is_refused(env, monkeypatch):
    real = join.probe_version
    monkeypatch.setattr(join, "probe_version", lambda cfg: {**real(cfg), "remote_protocol": 99})
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and "protocol" in r.output and not remote.joined()
    monkeypatch.setattr(join, "probe_version", lambda cfg: {**real(cfg), "version": "9.0.0"})
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and "uv tool upgrade keepfold" in r.output and not remote.joined()


def test_compatible_rules():
    ok = {"remote_protocol": 1}
    assert join.compatible("0.9.3", {**ok, "version": "0.9.7"}) is None
    assert join.compatible("0.9.3", {**ok, "version": "0.10.0"})
    assert join.compatible("1.2.0", {**ok, "version": "1.9.0"}) is None
    assert join.compatible("1.2.0", {**ok, "version": "2.0.0"})
    assert join.compatible("0.9.3", {"version": "0.9.3"})  # no protocol


def test_an_unencrypted_server_disk_is_refused_unless_its_override_is_on(env, monkeypatch):
    status = {"vault": {"exists": True, "path": "/v"}, "disk_encryption": {"state": "off"}}
    monkeypatch.setattr(
        join,
        "probe_status",
        lambda cfg: {
            **status,
            "ssh_guard": {"over_ssh": True, "would_refuse": True, "override": False},
        },
    )
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and "allow_unencrypted_disk" in r.output and not remote.joined()
    monkeypatch.setattr(
        join,
        "probe_status",
        lambda cfg: {
            **status,
            "ssh_guard": {"over_ssh": True, "would_refuse": False, "override": True},
        },
    )
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 0 and "allowed by its config" in r.output and remote.joined()


def test_a_team_or_an_earlier_join_blocks_it(env):
    team = env.home / ".keepfold" / "team.json"
    team.parent.mkdir(exist_ok=True)
    team.write_text("{}", encoding="utf-8")
    assert taint.joined_team()
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and "business leave" in r.output and env.fake.log() == []
    team.unlink()
    assert run(env, *join_args(env, "--yes")).exit_code == 0
    r = run(env, *join_args(env, "--yes"))
    assert r.exit_code == 1 and "already uses vps.example.com" in r.output


@pytest.mark.parametrize(
    "bad",
    [["-oProxyCommand=x"], ["a b"], ["me@-host"], ["h", "--port", "0"], ["h", "--label-mode", "x"]],
)
def test_bad_values_exit_2(env, bad):
    r = run(env, "join", *bad, "--ssh", str(env.ssh), *APP, "--yes")
    assert r.exit_code == 2 and env.fake.log() == []


def test_leave_restores_the_apps_files_and_removes_all_state(env):
    gemini_md = env.home / ".gemini" / "GEMINI.md"
    assert run(env, *join_args(env, "--yes")).exit_code == 0
    assert env.settings.read_bytes() != SETTINGS_TEXT.encode() and gemini_md.is_file()
    r = run(env, "leave", "--yes")
    assert r.exit_code == 0, r.output
    assert env.settings.read_bytes() == SETTINGS_TEXT.encode()
    assert not gemini_md.exists()  # join created it
    assert not remote.joined() and not join.record_path().exists()
    assert not remote.state_dir().exists()


def test_leave_keeps_a_file_that_changed_and_warns(env):
    assert run(env, *join_args(env, "--yes")).exit_code == 0
    data = json.loads(env.settings.read_text(encoding="utf-8"))
    data["editor"] = "vim"
    env.settings.write_text(json.dumps(data), encoding="utf-8")
    r = run(env, "leave", "--yes")
    assert r.exit_code == 0 and "changed after the join" in r.output, r.output
    after = json.loads(env.settings.read_text(encoding="utf-8"))
    assert after["editor"] == "vim" and "keepfold" not in after.get("mcpServers", {})
    assert not remote.joined()


def test_leave_without_a_record_warns_and_leave_when_not_joined_is_fine(env):
    assert "not joined" in run(env, "leave").output and run(env, "leave").exit_code == 0
    config.write(make_cfg(ssh_path=str(env.ssh)))
    r = run(env, "leave", "--yes")
    assert r.exit_code == 0 and "apps were not touched" in r.output and not remote.joined()


def test_leave_asks_and_without_a_terminal_exits_2(env):
    config.write(make_cfg(ssh_path=str(env.ssh)))
    r = run(env, "leave")
    assert r.exit_code == 2 and remote.joined()


def test_stubs_exit_1(env):
    for name in ("status", "test", "app"):
        assert run(env, name).exit_code == 1


# ---- `keepfold mcp --role=owner` takes the typer path: it must hand over too ---------------
@pytest.fixture
def served(env, monkeypatch):
    calls = []

    def relay():
        calls.append("relay")
        raise SystemExit(0)

    monkeypatch.setattr(entry, "_relay_to_server", relay)
    monkeypatch.setattr(mcp_server, "main", lambda *a, **k: calls.append("local"))
    return calls


def mcp(*args):
    return CliRunner().invoke(app, ["mcp", *args])


def test_the_typer_mcp_path_hands_over_when_joined(env, served):
    config.write(make_cfg(ssh_path=str(env.ssh)))
    assert mcp("--role=owner").exit_code == 0 and served == ["relay"]


def test_the_typer_mcp_path_stays_local_when_asked_or_not_joined(
    env, served, tmp_path, monkeypatch
):
    mcp("--role=owner")
    assert served == ["local"]  # not joined
    config.write(make_cfg(ssh_path=str(env.ssh)))
    served.clear()
    mcp("--vault", str(tmp_path))
    mcp("--private")
    mcp("--remote-protocol", "1")
    assert served == ["local"] * 3
    served.clear()
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path))  # a project's env must not split memory
    mcp("--role=owner")
    assert served == ["relay"]


def test_probe_helpers_reject_non_json(env):
    env.fake.mode("noise")
    with pytest.raises(join.JoinError):
        join.probe_version(make_cfg(ssh_path=str(env.ssh)))
    assert Path(env.ssh).exists()
