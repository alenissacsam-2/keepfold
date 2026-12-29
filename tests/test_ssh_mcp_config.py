"""`keepfold setup --print-mcp-config --ssh USER@HOST[:VAULT]` prints the ssh MCP entry (JSON and
Codex TOML) and writes nothing. The host and paths are trust-boundary input: an ssh option
smuggled in as a host must never reach the printed argv (CWE-88)."""

import json
import platform
import sys
import tomllib
from importlib.metadata import version as dist_version

import pytest
from typer.testing import CliRunner

from keepfold import clients, flags, update
from keepfold.ai_apps import files
from keepfold.cli import app
from keepfold.remote import REMOTE_PROTOCOL

runner = CliRunner()
BASE = ["setup", "--print-mcp-config"]
PREFIX = ["-T", "-o", "BatchMode=yes", "--"]


def _json_and_toml(out: str):
    """The two blocks: the JSON document, then the TOML after its comment line."""
    body, _, toml = out.partition("\n\n# Codex CLI")
    return json.loads(body), tomllib.loads(toml.split("\n", 1)[1])


def test_user_at_host_prints_the_ssh_entry_in_both_shapes(monkeypatch):
    monkeypatch.setattr(files, "write", _fail)
    r = runner.invoke(app, [*BASE, "--ssh", "alen@vps.example"])
    assert r.exit_code == 0, r.output
    js, toml = _json_and_toml(r.output)
    want = {
        "command": "ssh",
        "args": [*PREFIX, "alen@vps.example", "~/.local/bin/keepfold", "mcp"],
    }
    assert js == {"mcpServers": {"keepfold": want}}
    assert toml == {"mcp_servers": {"keepfold": want}}


def test_vault_after_the_colon_and_the_remote_keepfold_flag(monkeypatch):
    r = runner.invoke(
        app,
        [*BASE, "--ssh", "vps:~/Keepfold", "--remote-keepfold", "/opt/kf/bin/keepfold"],
    )
    assert r.exit_code == 0, r.output
    js, _ = _json_and_toml(r.output)
    assert js["mcpServers"]["keepfold"]["args"] == [
        *PREFIX,
        "vps",
        "/opt/kf/bin/keepfold",
        "mcp",
        "--vault",
        "~/Keepfold",
    ]


def test_vault_flag_is_the_remote_vault_when_no_colon():
    r = runner.invoke(app, [*BASE, "--ssh", "vps", "--vault", "/srv/kf"])
    assert r.exit_code == 0, r.output
    js, _ = _json_and_toml(r.output)
    assert js["mcpServers"]["keepfold"]["args"][-2:] == ["--vault", "/srv/kf"]


@pytest.mark.parametrize(
    "host",
    [
        "-oProxyCommand=touch /tmp/x",  # an ssh option, the CWE-88 case
        "-oProxyCommand=id@vps",
        "-l",  # a bare option
        "user@-vps",  # a leading dash after the user part
        "host;rm",
        "host|id",
        "host$(id)",
        "host`id`",
        "two words",
        "host\tx",
        "a@b@c",
        "",
    ],
)
def test_a_host_that_could_be_an_ssh_option_or_a_command_is_refused(host):
    r = runner.invoke(app, [*BASE, f"--ssh={host}"])  # the = form: the value is never an option
    assert r.exit_code == 2, r.output
    assert not r.stdout.strip(), "nothing printed for a refused host"
    assert "--ssh" in r.output


@pytest.mark.parametrize("host", ["-oProxyCommand=touch x", "host;rm", "two words", "-rf"])
def test_the_validator_itself_refuses_the_same_hosts(host):
    with pytest.raises(ValueError, match="not a host"):
        clients.ssh_entry(host)


# On Windows `--vault` is read as a local path first, so a backslash is a separator there and
# becomes "/" (as_posix); elsewhere it stays a character the remote shell would read.
_VAULTS = ["-x", "/a b", "/a;rm", "/a$HOME", "/a|b", "/a`b`"] + (
    [] if sys.platform == "win32" else ["/a\\b"]
)


@pytest.mark.parametrize("vault", _VAULTS)
def test_a_vault_with_a_metacharacter_or_leading_dash_is_refused(vault):
    r = runner.invoke(app, [*BASE, "--ssh", "vps", "--vault", vault])
    assert r.exit_code == 2, r.output
    assert not r.stdout.strip()


@pytest.mark.parametrize("spec", ["vps:", "vps:a:b", "vps:-rf"])
def test_a_bad_colon_vault_is_refused(spec):
    r = runner.invoke(app, [*BASE, "--ssh", spec])
    assert r.exit_code == 2, r.output


def test_the_vault_can_be_given_once_only():
    r = runner.invoke(app, [*BASE, "--ssh", "vps:~/A", "--vault", "/srv/b"])
    assert r.exit_code == 2, r.output


@pytest.mark.parametrize("path", ["-oProxyCommand=x", "/a b", "/a;id"])
def test_a_bad_remote_keepfold_path_is_refused(path):
    r = runner.invoke(app, [*BASE, "--ssh", "vps", "--remote-keepfold", path])
    assert r.exit_code == 2, r.output


def test_ssh_without_print_mcp_config_is_refused():
    r = runner.invoke(app, ["setup", "--ssh", "vps"])
    assert r.exit_code == 2, r.output
    assert "--print-mcp-config" in r.output


def test_the_entry_is_the_only_thing_printed_and_nothing_is_written(monkeypatch):
    monkeypatch.setattr(files, "write", _fail)
    monkeypatch.setattr(files, "edit_json", _fail)
    r = runner.invoke(app, [*BASE, "--ssh", "vps"])
    assert r.exit_code == 0, r.output
    assert "[mcp_servers.keepfold]" in r.output


def _fail(*a, **k):
    raise AssertionError("print-only: no client config may be written")


def test_version_json_has_its_keys(monkeypatch):
    monkeypatch.setattr(flags, "edition", lambda: "business")
    monkeypatch.setattr(update, "mode", lambda: "installer")
    r = runner.invoke(app, ["version", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == {
        "version": dist_version("keepfold"),
        "remote_protocol": REMOTE_PROTOCOL,
        "python": platform.python_version(),
        "edition": "business",
        "install_mode": "installer",
    }


def test_version_text_prints_one_line_per_key(monkeypatch):
    monkeypatch.setattr(flags, "edition", lambda: "student")
    monkeypatch.setattr(update, "mode", lambda: "dev")
    out = runner.invoke(app, ["version"]).output.splitlines()
    assert out[0] == f"version: {dist_version('keepfold')}"
    assert "edition: student" in out and "install_mode: dev" in out


def test_the_version_flag_help_says_what_it_does():
    assert "Print the version and exit." in runner.invoke(app, ["--help"]).output
