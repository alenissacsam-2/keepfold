"""`keepfold ssh-gate` and `remote join --print-authorized-key` (RM-10): the allow-list, the real
client shapes through the gate (fake ssh in gate mode), and the authorized_keys line. Nothing
reaches the real home or a real server."""

import json
import os
import re
import subprocess
import sys

import pytest
from conftest_remote import fake_remote  # noqa: F401  (the fixture)
from remote_cfg import make_cfg
from typer.testing import CliRunner

from keepfold import clients, entry, remote
from keepfold.app.server import opener
from keepfold.cli import app
from keepfold.remote import config, gate, status, transport
from keepfold.remote.label import KEY_LEN

_PK = "PRIVATE" + " KEY"  # split: a whole key header in a tracked file trips test_no_private_keys

LABEL = "0" * KEY_LEN + ":proj,notes"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl me@laptop"

ALLOWED = [
    ["mcp"],
    ["mcp", "--vault", "/srv/vault"],
    ["mcp", "--vault", "~/Keepfold", "--remote-protocol", "1", "--remote-label", LABEL],
    ["mcp", "--remote-protocol", "1", "--remote-excluded"],
    ["remote-hook", "prime", "--client", "codex", "--remote-protocol", "1"],
    ["remote-hook", "taint", "--remote-protocol", "1", "--remote-label", LABEL],
    ["remote-hook", "skill", "--remote-protocol", "1"],
    ["remote-hook", "ping", "--remote-protocol", "1"],
    ["remote-hook", "home", "--remote-protocol", "1"],
    ["remote-hook", "recall", "--remote-protocol", "1"],
    ["version", "--json"],
    ["status", "--json"],
    ["status", "--json", "--vault", "/srv/vault"],
    ["app", "--no-open", "--port", "5123"],
    ["app", "--no-open", "--port", "5123", "--vault", "/srv/vault"],
    ["app", "--no-open", "--exit-with-stdin", "--port", "5123"],
    ["app", "--no-open", "--exit-with-stdin", "--port", "5123", "--vault", "/srv/vault"],
]
REFUSED = [
    [],  # a login
    ["keepfold"],
    ["bash"],
    ["sh", "-c", "id"],
    ["ls"],
    ["remote", "join", "me@host"],
    ["remote", "mcp"],
    ["forget", "--all"],
    ["mcp", "serve"],  # an extra subcommand
    ["mcp", "--role", "admin"],
    ["mcp", "--private"],
    ["mcp", "--vault"],  # no value
    ["mcp", "--vault", "--json"],
    ["mcp", "--vault=/x"],
    ["mcp", "--vault", "/a", "--vault", "/b"],  # repeated
    ["mcp", "--vault", "../x"],
    ["mcp", "--vault", "/srv/../etc"],
    ["mcp", "--remote-protocol", "x"],
    ["mcp", "--remote-label", "nothex"],
    ["remote-hook"],
    ["remote-hook", "forget"],
    ["remote-hook", "ping", "--remote-excluded"],
    ["remote-hook", "recall", "dynamic", "programming"],  # a query is never argv
    ["remote-hook", "recall", "--query", "x"],
    ["remote-hook", "recall", "--remote-protocol", "1", "a b"],
    ["remote-hook", "recall", "--remote-protocol", "1", "$(id)"],
    ["recall", "x", "--json"],  # the plain CLI is not on the allow-list
    ["tui-data", "--json"],
    ["remote-hook", "prime", "--client", "Bad_Client"],
    ["version"],
    ["version", "--json", "--vault", "/x"],
    ["status"],
    ["status", "--json", "extra"],
    ["app", "--port", "5123"],  # would open a browser
    ["app", "--no-open"],
    ["app", "--exit-with-stdin", "--port", "5123"],  # would open a browser
    ["mcp", "--exit-with-stdin"],
    ["app", "--no-open", "--exit-with-stdin", "--exit-with-stdin", "--port", "5123"],
    ["app", "--no-open", "--port", "80"],
    ["app", "--no-open", "--port", "70000"],
    ["app", "--no-open", "--port", "5123x"],
    ["mcp;", "id"],
    ["mcp", ";", "id"],
    ["mcp", "&&", "id"],
    ["mcp", "$(id)"],
    ["mcp", "`id`"],
    ["mcp", "|", "cat"],
    ["mcp", ">", "/tmp/x"],
    ["mcp", "--vault", "/x;id"],
    ["mcp", "--vault", "/x\\y"],
    ["mcp", "--vault", "$HOME"],
    ["../keepfold", "mcp"],
    ["/srv/../bin/keepfold", "mcp"],
    ["/bin/sh/keepfold-evil", "mcp"],
    ["~/.local/bin/sh", "mcp"],
]


@pytest.mark.parametrize("tokens", ALLOWED)
def test_every_client_shape_passes(tokens):
    assert gate.check(tokens) == tokens
    for prog in ("keepfold", "~/.local/bin/keepfold", "/home/me/.local/bin/keepfold"):
        assert gate.check([prog, *tokens]) == tokens  # the program word is dropped


@pytest.mark.parametrize("tokens", REFUSED)
def test_everything_else_is_refused(tokens):
    with pytest.raises(gate.Refused):
        gate.check(tokens)
    with pytest.raises(gate.Refused):
        gate.check(["keepfold", *tokens])


def test_the_command_is_split_on_whitespace_and_never_read_by_a_shell():
    assert gate.check("  keepfold\tversion   --json\n".split()) == ["version", "--json"]
    with pytest.raises(gate.Refused):
        gate.check("keepfold version --json;id".split())  # `;` is not on the allow-list


def run_gate(command: str | None, tmp_path, stdin=b""):
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    env.pop("SSH_ORIGINAL_COMMAND", None)
    if command is not None:
        env["SSH_ORIGINAL_COMMAND"] = command
    argv = [sys.executable, "-m", "keepfold", "ssh-gate"]
    return subprocess.run(argv, env=env, input=stdin, capture_output=True, timeout=120, check=False)


@pytest.mark.slow
@pytest.mark.parametrize(
    "command", [None, "", "   ", "bash", "keepfold mcp; id", "keepfold forget"]
)
def test_the_process_refuses_with_126_and_one_line(command, tmp_path):
    r = run_gate(command, tmp_path)
    assert r.returncode == gate.REFUSED == 126 and r.stdout == b""
    lines = r.stderr.decode().splitlines()
    assert len(lines) == 1 and lines[0].startswith("keepfold ssh-gate: refused")
    assert "forget" not in lines[0] and "bash" not in lines[0]  # the command is never echoed


@pytest.mark.slow
def test_the_process_runs_an_allowed_command_and_keeps_its_exit_code(tmp_path):
    r = run_gate("~/.local/bin/keepfold version --json", tmp_path)
    assert r.returncode == 0, r.stderr
    assert "version" in json.loads(r.stdout)
    assert run_gate("keepfold mcp --remote-protocol 99", tmp_path).returncode == 3  # the server's


def test_main_routes_ssh_gate_before_the_cli(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["keepfold", "ssh-gate"])
    monkeypatch.setattr(gate, "main", lambda: 126)
    with pytest.raises(SystemExit) as e:
        entry.main()
    assert e.value.code == 126


# every shape the real client code sends, through the fake ssh in gate mode (sshd's way)


@pytest.fixture
def env(home, fake_remote, monkeypatch):  # noqa: F811
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)
    monkeypatch.setenv("FAKE_SSH_GATE", "1")
    ssh = home / "ssh"
    ssh.write_text("", encoding="utf-8")
    assert str(remote.remote_json_path()).startswith(str(home))
    return type("Env", (), {"fake": fake_remote, "ssh": ssh})


@pytest.mark.slow
def test_remote_test_works_through_the_gate(env, monkeypatch):
    from keepfold import update

    monkeypatch.setattr(status, "HOOK_CAP_S", 30)
    config.write(make_cfg(ssh_path=str(env.ssh), server_version=update.current()))
    r = CliRunner().invoke(app, ["remote", "test", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["mcp"]["ok"] and out["hook"]["ok"] and out["status"]["server"]["version"]
    sent = [x["argv"][x["argv"].index("--") + 2 :] for x in env.fake.log()]
    assert {t[1] for t in sent} == {"status", "mcp", "remote-hook"}
    for tokens in sent:
        assert gate.check(tokens)


def test_app_and_vault_shapes_the_client_sends_pass(env, monkeypatch):
    config.write(make_cfg(vault="/srv/vault", ssh_path=str(env.ssh)))
    monkeypatch.setattr(opener, "_open", lambda url: None)
    env.fake.mode("applinkexit:http://127.0.0.1:{port}/?t=k")
    r = CliRunner().invoke(app, ["remote", "app", "--no-open", "--port", "5123"])
    assert r.exit_code == 0, r.output
    argv = env.fake.log()[-1]["argv"]
    tokens = argv[argv.index("--") + 2 :]
    assert tokens[1:3] == ["app", "--no-open"] and gate.check(tokens)


def test_join_probes_pass_the_gate(env):
    cfg = make_cfg(vault="/srv/vault", ssh_path=str(env.ssh))
    for tokens in (
        [cfg.keepfold_path, "version", "--json"],
        [cfg.keepfold_path, "status", "--json", "--vault", cfg.vault],
    ):
        assert gate.check(tokens)


# the authorized_keys line


@pytest.fixture
def abs_keepfold(monkeypatch):
    monkeypatch.setattr(clients, "mcp_command", lambda: "/home/me/.local/bin/keepfold")


def test_the_line_locks_the_key_to_the_gate(abs_keepfold):
    line = gate.authorized_key_line(KEY + "\n")
    assert line == (
        'restrict,port-forwarding,permitopen="127.0.0.1:*",'
        'command="/home/me/.local/bin/keepfold ssh-gate" ' + KEY
    )
    assert "\n" not in line


@pytest.mark.parametrize(
    "text",
    [
        f"-----BEGIN OPENSSH {_PK}-----\nb3BlbnNzaC1rZXk=\n-----END OPENSSH {_PK}-----",
        f"-----BEGIN RSA {_PK}-----\nabc\n",
        KEY + "\n" + KEY,  # two keys: not one line
        "",
        "ssh-ed25519\n",
        "ssh-ed25519 not*base64 me\n",
        "ssh-dsa AAAAB3NzaC1kc3M= me\n",
        'command="id" ' + KEY,  # already has options
        KEY + "\nssh-rsa AAAA",  # a second line smuggled after the comment
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMq me\x07bell\n",
    ],
)
def test_the_line_refuses_what_is_not_one_public_key(text, abs_keepfold):
    with pytest.raises(ValueError):
        gate.authorized_key_line(text)


def test_a_keepfold_path_sshd_could_not_carry_is_refused(monkeypatch):
    for exe in ("/home/a b/keepfold", '/home/me/kee"pfold', r"C:\keepfold.exe", "keepfold"):
        monkeypatch.setattr(clients, "mcp_command", lambda exe=exe: exe)
        with pytest.raises(ValueError):
            gate.authorized_key_line(KEY)


def test_join_prints_the_line_and_nothing_else(home, abs_keepfold, tmp_path):
    pub = tmp_path / "id.pub"
    pub.write_text(KEY + "\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["remote", "join", "--print-authorized-key", str(pub)])
    assert r.exit_code == 0, r.output
    assert r.stdout == gate.authorized_key_line(KEY) + "\n"
    assert not remote.remote_json_path().exists()


def test_join_refuses_a_private_key_a_missing_file_and_no_server(home, abs_keepfold, tmp_path):
    priv = tmp_path / "id"
    priv.write_text(f"-----BEGIN OPENSSH {_PK}-----\nSECRETBYTES\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["remote", "join", "--print-authorized-key", str(priv)])
    assert r.exit_code == 2 and "private key" in r.output
    assert "SECRETBYTES" not in r.output and "SECRETBYTES" not in r.stdout
    r = CliRunner().invoke(app, ["remote", "join", "--print-authorized-key", str(tmp_path / "no")])
    assert r.exit_code == 2 and "cannot be read" in r.output
    r = CliRunner().invoke(app, ["remote", "join", "--yes"])
    assert r.exit_code == 2 and "missing the server" in r.output
    assert re.search(r"authorized", CliRunner().invoke(app, ["remote", "join", "--help"]).output)
