"""`keepfold remote app` (RM-8), through the fake ssh (tests/remote_fake_ssh.py): the fake prints a
link (mode `applink:`) and sleeps, so no real app starts and no real server is reached. The opener
is replaced; nothing opens a browser."""

import re

import pytest
from conftest_remote import fake_remote  # noqa: F401  (the fixture)
from remote_cfg import make_cfg
from typer.testing import CliRunner

from keepfold import remote
from keepfold.app.server import opener
from keepfold.cli import app
from keepfold.remote import config, transport

LINK = "http://127.0.0.1:{port}/?t=secretkey123"


@pytest.fixture
def env(home, fake_remote, monkeypatch):  # noqa: F811
    ssh = home / "ssh"
    ssh.write_text("", encoding="utf-8")
    config.write(make_cfg(vault="/srv/vault", ssh_path=str(ssh)))
    assert str(remote.remote_json_path()).startswith(str(home))
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)
    opened, procs = [], []
    monkeypatch.setattr(opener, "_open", opened.append)
    real = transport.tunnel

    def spy(*a, **k):
        procs.append(real(*a, **k))
        return procs[-1]

    monkeypatch.setattr(transport, "tunnel", spy)
    yield type("Env", (), {"fake": fake_remote, "opened": opened, "procs": procs})
    for p in procs:  # no orphan, whatever the test did
        if p.poll() is None:
            p.kill()


def run(*args):
    return CliRunner().invoke(app, ["remote", "app", *args])


def forward_of(env, n=-1):
    argv = env.fake.log()[n]["argv"]
    return argv[argv.index("-L") + 1], argv


def test_the_server_link_is_parsed_and_opened_locally_with_its_token(env):
    env.fake.mode("applinkexit:" + LINK)
    r = run()
    assert r.exit_code == 0, r.output
    (url,) = env.opened
    port = int(re.search(r":(\d+)/", url).group(1))
    assert url == LINK.format(port=port)  # the local port and the server's key
    assert "secretkey123" not in r.output  # not echoed when the browser is opened for us
    assert "stopped" in r.output
    forward, argv = forward_of(env)
    assert forward == f"127.0.0.1:{port}:127.0.0.1:{port}"
    assert "ClearAllForwardings=yes" not in argv and "ExitOnForwardFailure=yes" in argv
    tokens = argv[argv.index("--") + 2 :]
    assert tokens[1:] == [
        "app",
        "--no-open",
        "--exit-with-stdin",
        "--port",
        str(port),
        "--vault",
        "/srv/vault",
    ]


def test_no_open_prints_the_link_and_opens_nothing(env):
    env.fake.mode("applinkexit:" + LINK)
    r = run("--no-open", "--port", "5123")
    assert r.exit_code == 0, r.output
    assert "http://127.0.0.1:5123/?t=secretkey123" in r.output
    assert env.opened == []
    assert forward_of(env)[0] == "127.0.0.1:5123:127.0.0.1:5123"


def test_not_joined_exits_3(home, monkeypatch):
    r = run()
    assert r.exit_code == 3
    assert "keepfold remote join" in r.output


@pytest.mark.parametrize("port", ["80", "70000"])
def test_a_port_outside_the_range_is_a_usage_error(env, port):
    assert run("--port", port).exit_code == 2


def test_a_server_refusal_shows_its_line_and_exits_1(env):
    env.fake.mode("guard")
    r = run()
    assert r.exit_code == 1
    assert "refusing to start over SSH" in r.output
    assert env.opened == []


def test_busy_port_is_retried_three_times_unless_one_was_picked(env):
    env.fake.mode("appbusy")
    assert run().exit_code == 1
    assert len(env.fake.log()) == 3
    assert run("--port", "5123").exit_code == 1
    assert len(env.fake.log()) == 4  # a picked port is tried once


@pytest.mark.parametrize(
    "link", ["http://evil.example/?t=k", "https://127.0.0.1:{port}/", "http://u@127.0.0.1:{port}/"]
)
def test_a_link_to_another_place_is_refused_and_not_opened(env, link):
    env.fake.mode("applinkexit:" + link)
    r = run("--port", "5124")
    assert r.exit_code == 1 and "not a local one" in r.output
    assert env.opened == []


def test_a_server_app_on_another_port_says_which(env):
    env.fake.mode("applinkexit:http://127.0.0.1:5999/?t=k")
    r = run("--port", "5124")
    assert r.exit_code == 1
    assert "keepfold remote app --port 5999" in r.output
    assert env.opened == []


def test_ctrl_c_stops_the_tunnel_process(env, monkeypatch):
    env.fake.mode("applink:" + LINK)

    def interrupt(url):
        raise KeyboardInterrupt

    monkeypatch.setattr(opener, "_open", interrupt)
    run()
    (proc,) = env.procs
    assert proc.poll() is not None  # terminated, not left sleeping for its 60 s


def test_ending_the_tunnel_ends_the_server_app(env, monkeypatch):
    """The server's app gets EOF on stdin (the flag) and exits; no wait for its idle rule."""
    env.fake.mode("applink:" + LINK)
    monkeypatch.setattr(opener, "_open", lambda url: (_ for _ in ()).throw(KeyboardInterrupt))
    monkeypatch.setattr(transport.subprocess.Popen, "terminate", lambda self: None)  # EOF only
    run()
    (proc,) = env.procs
    assert proc.stdin.closed
    assert proc.wait(15) == 0  # the fake app saw EOF and stopped by itself


def test_the_link_is_never_in_the_log(env, caplog):
    env.fake.mode("applinkexit:" + LINK)
    caplog.set_level(0)
    run()
    assert "secretkey123" not in caplog.text
