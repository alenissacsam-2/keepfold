"""Self-test of tests/remote_fake_ssh.py: every mode, the exit 98 and exit 97 refusals."""

import subprocess
import sys

import pytest
from conftest_remote import FAKE

pytestmark = pytest.mark.slow  # each run-mode call starts `python -m keepfold` (about 67 s in all)

OPTS = [
    "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
    "-o", "ForwardAgent=no",
]  # fmt: skip


def ssh(*tokens, opts=OPTS, host="me@box", stdin=b"", timeout=60):
    argv = [sys.executable, str(FAKE), *opts, "--", host, *tokens]
    return subprocess.run(argv, input=stdin, capture_output=True, timeout=timeout, check=False)


def test_run_executes_keepfold_with_server_home(fake_remote):
    r = ssh("~/.local/bin/keepfold", "--version")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip()
    assert fake_remote.log()[0]["argv"][-2:] == ["~/.local/bin/keepfold", "--version"]


@pytest.mark.parametrize(
    ("mode", "text", "code"),
    [
        ("fail255", "Connection refused", 255),
        ("hostkey", "Host key verification failed.", 255),
        ("auth", "Permission denied (publickey).", 255),
        ("notfound", "No such file or directory", 127),
    ],
)
def test_error_modes(fake_remote, mode, text, code):
    fake_remote.mode(mode)
    r = ssh("keepfold", "version")
    assert r.returncode == code
    assert text in r.stderr.decode()


def test_noise_prints_banner_then_runs(fake_remote):
    fake_remote.mode("noise")
    r = ssh("keepfold", "--version")
    assert r.stdout.startswith(b"Welcome to the server")
    assert r.returncode == 0


def test_hang_sleeps(fake_remote):
    fake_remote.mode("hang")
    with pytest.raises(subprocess.TimeoutExpired):
        ssh("keepfold", "version", timeout=2)


def test_die_after_relays_n_lines_then_255(fake_remote):
    fake_remote.mode("die_after:1")
    r = ssh("keepfold", "--help")
    assert r.returncode == 255
    assert len(r.stdout.splitlines()) == 1


def test_hook_stdin_is_hashed_not_logged(fake_remote):
    ssh("keepfold", "remote-hook", "ping", stdin=b"secret prompt")
    entry = fake_remote.log()[0]
    assert len(entry["stdin_sha256"]) == 64
    assert "secret" not in str(entry)


def test_unset_server_home_exits_98(fake_remote, monkeypatch):
    monkeypatch.delenv("FAKE_SSH_SERVER_HOME")
    assert ssh("keepfold", "--version").returncode == 98


def test_server_home_equal_to_client_home_exits_98(fake_remote, monkeypatch, tmp_path):
    h = tmp_path / "samehome"
    h.mkdir()
    for var in ("FAKE_SSH_SERVER_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    assert ssh("keepfold", "--version").returncode == 98


@pytest.mark.parametrize(
    "kw",
    [
        {"opts": [o for o in OPTS if o != "-T"]},
        {"opts": [o for o in OPTS if o != "ForwardAgent=no"]},
        {"host": "-oProxyCommand=x"},
        {"tokens": ("keepfold", "a b")},
        {"tokens": ("keepfold", "$(id)")},
        {"tokens": ()},
    ],
)
def test_bad_argv_exits_97(fake_remote, kw):
    tokens = kw.pop("tokens", ("keepfold", "version"))
    r = ssh(*tokens, **kw)
    assert r.returncode == 97
    assert b"fake-ssh:" in r.stderr
    assert fake_remote.log() == []


def test_missing_double_dash_exits_97(fake_remote):
    r = subprocess.run(
        [sys.executable, str(FAKE), *OPTS, "box", "keepfold"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    assert r.returncode == 97
