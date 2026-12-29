"""`keepfold mcp` and `keepfold app` started inside an SSH session refuse an unencrypted disk,
once at start, with one stderr line and nothing on stdout; `remote.allow_unencrypted_disk` is
the override. Local use is never checked. fde.status runs on a faked command runner."""

import pytest
from typer.testing import CliRunner

from keepfold import entry, fde, remote_guard

pytestmark = pytest.mark.usefixtures("home")  # Path.home() is a temp folder, never the real one

SSH = {"SSH_CONNECTION": "10.0.0.2 50000 10.0.0.9 22"}
OVERRIDE = {"remote": {"allow_unencrypted_disk": True}}


def fake(table):
    return lambda args: table.get(args[0], (127, ""))


PLAIN = fake({"findmnt": (0, "/dev/sda1 ext4\n"), "lsblk": (0, "part\ndisk\n")})
LUKS = fake({"findmnt": (0, "/dev/mapper/r ext4\n"), "lsblk": (0, "crypt\npart\ndisk\n")})
NO_TOOLS = fake({})  # unknown counts as off


def probe(runner):
    return lambda path: fde.status(path, runner=runner, system="Linux")


@pytest.mark.parametrize("runner", [PLAIN, NO_TOOLS], ids=["off", "unknown"])
def test_ssh_with_an_unencrypted_disk_refuses_on_stderr_only(tmp_path, capsys, runner):
    with pytest.raises(SystemExit) as stop:
        remote_guard.enforce(tmp_path, env=SSH, cfg={}, probe=probe(runner))
    out, err = capsys.readouterr()
    assert stop.value.code == 1 and out == ""  # stdout stays clean for the MCP protocol
    assert err.count("\n") == 1 and "refusing to start over SSH" in err
    assert fde.how_to() in err and "remote.allow_unencrypted_disk" in err
    assert str(tmp_path) in err and f"({'off' if runner is PLAIN else 'unknown'})" in err


def test_ssh_with_an_encrypted_disk_starts_silently(tmp_path, capsys):
    remote_guard.enforce(tmp_path, env=SSH, cfg={}, probe=probe(LUKS))
    assert capsys.readouterr() == ("", "")


def test_the_override_starts_and_names_the_risk(tmp_path, capsys):
    remote_guard.enforce(tmp_path, env=SSH, cfg=OVERRIDE, probe=probe(PLAIN))
    out, err = capsys.readouterr()
    assert out == "" and "allow_unencrypted_disk is on" in err and "hands over your notes" in err


@pytest.mark.parametrize("value", ["yes", 1, None, {}])
def test_only_a_true_override_counts(tmp_path, value):
    cfg = {"remote": {"allow_unencrypted_disk": value}}
    with pytest.raises(SystemExit):
        remote_guard.enforce(tmp_path, env=SSH, cfg=cfg, probe=probe(PLAIN))


def asked(path):
    raise AssertionError("the disk was checked")


@pytest.mark.parametrize("env", [{}, {"SSH_CONNECTION": ""}, {"TERM": "xterm"}])
def test_no_ssh_variable_never_checks(tmp_path, env):
    remote_guard.enforce(tmp_path, env=env, cfg={}, probe=asked)


def test_ssh_client_alone_counts(tmp_path):
    with pytest.raises(SystemExit):
        remote_guard.enforce(
            tmp_path, env={"SSH_CLIENT": "10.0.0.2 50000 22"}, cfg={}, probe=probe(PLAIN)
        )


def test_the_fix_line_is_the_running_systems(tmp_path, monkeypatch, capsys):
    import platform

    for system, word in (("Darwin", "FileVault"), ("Windows", "BitLocker"), ("Linux", "LUKS")):
        monkeypatch.setattr(platform, "system", lambda s=system: s)
        with pytest.raises(SystemExit):
            remote_guard.enforce(tmp_path, env=SSH, cfg={}, probe=probe(PLAIN))
        assert word in capsys.readouterr().err


def test_the_state_folders_disk_is_checked_too_when_it_is_another_volume(
    tmp_path, home, monkeypatch, capsys
):
    vault = tmp_path / "vault"
    vault.mkdir()
    seen = []

    def per_volume(path):
        seen.append(path)
        return fde.Status("on", "x", "") if path == vault else fde.Status("off", "", "")

    monkeypatch.setattr(remote_guard, "_same_volume", lambda a, b: False)
    with pytest.raises(SystemExit) as stop:
        remote_guard.enforce(vault, env=SSH, cfg={}, probe=per_volume)
    err = capsys.readouterr().err
    assert stop.value.code == 1 and seen == [vault, home / ".keepfold"]
    assert str(home / ".keepfold") in err and str(vault) not in err  # names the one that failed
    all_on = remote_guard.allowed(vault, env=SSH, cfg={}, probe=lambda p: LUKS_OK)
    assert all_on == (True, "")  # both encrypted: starts
    assert remote_guard.allowed(vault, env=SSH, cfg=OVERRIDE, probe=per_volume)[0] is True


def test_one_volume_means_one_probe(tmp_path, home, monkeypatch):
    seen = []
    monkeypatch.setattr(remote_guard, "_same_volume", lambda a, b: True)
    remote_guard.allowed(tmp_path, env=SSH, cfg={}, probe=lambda p: seen.append(p) or LUKS_OK)
    assert seen == [tmp_path]


LUKS_OK = fde.Status("on", "LUKS/dm-crypt", "")


def test_allowed_decides_without_exiting_or_printing(tmp_path, capsys):
    assert remote_guard.allowed(tmp_path, env={}, cfg={}, probe=asked) == (True, "")
    assert remote_guard.allowed(tmp_path, env=SSH, cfg={}, probe=probe(LUKS)) == (True, "")
    ok, line = remote_guard.allowed(tmp_path, env=SSH, cfg={}, probe=probe(PLAIN))
    assert ok is False and "refusing to start over SSH" in line
    ok, line = remote_guard.allowed(tmp_path, env=SSH, cfg=OVERRIDE, probe=probe(PLAIN))
    assert ok is True and "hands over your notes" in line
    assert capsys.readouterr() == ("", "")  # it never prints; enforce does


def test_no_vault_leaves_the_start_to_its_own_error(home, monkeypatch):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    remote_guard.enforce(None, env=SSH, cfg={}, probe=asked)


@pytest.fixture
def ssh_off(monkeypatch):
    """An SSH session on a disk that is not encrypted, as the OS tells it."""
    real = fde.status
    for k, v in SSH.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(fde, "status", lambda path, **kw: real(path, runner=PLAIN, system="Linux"))


def test_the_mcp_start_refuses_before_serving(tmp_path, home, ssh_off, capsys, monkeypatch):
    from keepfold import mcp_server

    monkeypatch.setattr(mcp_server, "main", asked)
    with pytest.raises(SystemExit) as stop:
        entry._serve_mcp({"vault": tmp_path, "role": "owner", "private": False})
    out, err = capsys.readouterr()
    assert stop.value.code == 1 and out == "" and "refusing to start over SSH" in err


def test_the_cli_mcp_and_app_commands_refuse_too(tmp_path, home, ssh_off, monkeypatch):
    from keepfold import mcp_server
    from keepfold.app import server
    from keepfold.cli import app as cli

    monkeypatch.setattr(mcp_server, "main", asked)
    monkeypatch.setattr(server, "run", asked)
    for args in (["mcp", "--vault", str(tmp_path)], ["app", "--vault", str(tmp_path)]):
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 1, args


def test_the_mcp_start_without_ssh_never_checks(tmp_path, home, monkeypatch):
    from keepfold import mcp_server

    monkeypatch.setattr(fde, "status", asked)
    monkeypatch.setattr(mcp_server, "main", lambda **kw: None)
    entry._serve_mcp({"vault": tmp_path, "role": "owner", "private": False})
