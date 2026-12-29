"""`keepfold remote status` and `test` (RM-7), through the fake ssh (tests/remote_fake_ssh.py): the
server's `status --json`, `remote-hook ping` and `mcp` are the real commands in the fake server
home. The temp home holds remote.json and the app files; nothing reaches the real home."""

import json
import time

import pytest
from conftest_remote import fake_remote  # noqa: F401  (the fixture)
from remote_cfg import make_cfg
from typer.testing import CliRunner

from keepfold import remote
from keepfold.cli import app
from keepfold.remote import config, join, status, transport

TOP_KEYS = [
    "joined", "config", "clash_team", "reachable", "rtt_ms", "error", "server", "compatible",
    "hooks", "apps", "this_folder",
]  # fmt: skip
SERVER_KEYS = [
    "version", "remote_protocol", "vault_ok", "brain", "index", "disk_encryption", "ssh_guard",
]  # fmt: skip


@pytest.fixture
def env(home, fake_remote, monkeypatch):  # noqa: F811
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)
    ssh = home / "ssh"
    ssh.write_text("", encoding="utf-8")
    assert str(remote.remote_json_path()).startswith(str(home))  # never the real home
    return type("Env", (), {"home": home, "fake": fake_remote, "ssh": ssh})


def join_now(env, **changes):
    from keepfold import update

    cfg = make_cfg(ssh_path=str(env.ssh), server_version=update.current(), **changes)
    config.write(cfg)
    return cfg


def run(*args):
    return CliRunner().invoke(app, ["remote", *args])


def test_not_joined_exits_3_with_the_hint(env):
    r = run("status")
    assert r.exit_code == 3 and "keepfold remote join" in r.output
    data = json.loads(run("status", "--json").output)
    assert list(data) == TOP_KEYS and data["joined"] is False
    assert run("test").exit_code == 3


def test_status_joined_and_server_ok(env):
    join_now(env)
    r = run("status", "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)  # stdout is the one object and nothing else
    assert list(data) == TOP_KEYS
    assert list(data["server"]) == SERVER_KEYS
    assert data["reachable"] is True and data["compatible"] is True and data["error"] is None
    assert data["server"]["vault_ok"] is True and data["rtt_ms"] >= 0
    assert "label_salt" not in data["config"] and data["config"]["host"] == "vps.example.com"
    assert list(data["hooks"]) == ["plugin_enabled", "last_taint_forward", "last_taint_failure"]
    assert run("status").exit_code == 0


@pytest.mark.parametrize(
    ("mode", "needle"),
    [
        ("hostkey", "host key"),
        ("auth", "refused this computer's ssh key"),
        ("notfound", "not found"),
    ],
)
def test_ssh_failures_exit_1_with_the_message(env, mode, needle):
    join_now(env)
    env.fake.mode(mode)
    r = run("status")
    assert r.exit_code == 1 and needle in r.output
    assert json.loads(run("status", "--json").output)["error"]["class"] in {
        "host_key", "auth", "not_found",
    }  # fmt: skip


def test_hang_is_bounded_and_exits_75(env, monkeypatch):
    join_now(env)
    env.fake.mode("hang")
    monkeypatch.setattr(join, "PROBE_S", 1)
    start = time.monotonic()
    r = run("status", "--json")
    assert time.monotonic() - start < 20
    assert r.exit_code == 75 and json.loads(r.stdout)["error"]["class"] == "timeout"


def test_drift_when_an_app_file_stops_pointing_at_remote_mcp(env):
    join_now(env)
    good, bad = env.home / "good.json", env.home / "bad.json"
    good.write_text('{"mcpServers": {"keepfold": {"args": ["remote", "mcp"]}}}', encoding="utf-8")
    bad.write_text('{"mcpServers": {"keepfold": {"args": ["mcp"]}}}', encoding="utf-8")
    files = [{"app": "a", "file": str(good)}, {"app": "b", "file": str(bad)}]
    join.record_path().write_text(json.dumps({"host": "h", "files": files}), encoding="utf-8")
    r = run("status", "--json")
    assert [a["points_here"] for a in json.loads(r.stdout)["apps"]] == [True, False]
    assert "WARN b no longer point" in run("status").output


def test_test_passes_both_round_trips(env, monkeypatch):
    monkeypatch.setattr(status, "HOOK_CAP_S", 30)  # a loaded runner starts python slowly
    join_now(env)
    r = run("test", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert list(out) == ["status", "mcp", "hook"]
    assert out["mcp"]["ok"] and out["mcp"]["tools"] > 0 and out["mcp"]["error"] is None
    assert out["hook"]["ok"] and out["hook"]["guard"] == "ok"
    text = run("test").output
    assert "PASS mcp round trip" in text and "hook round trip" in text


def test_test_stops_at_a_failed_status(env):
    join_now(env)
    env.fake.mode("auth")
    r = run("test", "--json")
    out = json.loads(r.stdout)
    assert r.exit_code == 1 and out["mcp"] is None and out["hook"] is None


def test_mcp_round_trip_is_bounded(env, monkeypatch):
    cfg = join_now(env)
    env.fake.mode("hang")
    monkeypatch.setattr(status, "MCP_S", 1)
    start = time.monotonic()
    res = status.mcp_round_trip(cfg)
    assert time.monotonic() - start < 20
    assert not res["ok"] and res["error"]["class"] == "timeout"


def test_probe_is_the_public_server_block_with_its_own_cap(env):
    cfg = join_now(env)
    server, error, ms = status.probe(cfg)
    assert error is None and list(server) == SERVER_KEYS and ms >= 0
    env.fake.mode("hang")
    start = time.monotonic()
    server, error, ms = status.probe(cfg, 1)  # the shell's cap, not join.PROBE_S
    assert time.monotonic() - start < 15 and server == {}
    assert error["class"] == "timeout" and ms >= 1000
