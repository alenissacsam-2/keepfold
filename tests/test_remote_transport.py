"""The ssh transport: the argv it builds (every option in one place), the allow-list on what the
server's shell will read, the classes ssh failures fall into, and the plumbing of run and
open_stream. No real ssh: tests that start a process replace `ssh_cmd` with a Python one-liner."""

import json
import re
import subprocess
import sys
import time

import pytest
from hypothesis import given
from hypothesis import strategies as st
from remote_cfg import make_cfg

from keepfold import remote
from keepfold.remote import config, transport
from keepfold.remote.transport import SshTransport

pytestmark = pytest.mark.usefixtures("home")
TOKENS = ["~/.local/bin/keepfold", "mcp", "--remote-protocol", "1"]
HEAD = [
    "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", "-o", "ForwardAgent=no",
    "-o", "ForwardX11=no", "-o", "PermitLocalCommand=no", "-o", "LogLevel=ERROR",
]  # fmt: skip


def _argv(cfg, tokens=TOKENS, **kw):
    return SshTransport(cfg).argv(tokens, **kw)


# --- argv -------------------------------------------------------------------------------------


@pytest.mark.parametrize("multiplex", [False, True])
@pytest.mark.parametrize("port", [None, 2222])
@pytest.mark.parametrize("user", [None, "alen"])
def test_argv_has_every_option_then_dash_dash_host_and_the_tokens(multiplex, port, user):
    cfg = make_cfg(multiplex=multiplex, port=port, user=user)
    want = [cfg.ssh_path, *HEAD, "-o", "ClearAllForwardings=yes"]
    if multiplex:
        control = f"{remote.state_dir()}/cm-%C"
        want += ["-o", "ControlMaster=auto", "-o", f"ControlPath={control}"]
        want += ["-o", "ControlPersist=120"]
    want += ["-p", "2222"] if port else []
    want += ["-l", "alen"] if user else []
    assert _argv(cfg) == [*want, "--", "vps.example.com", *TOKENS]


def test_user_and_port_are_separate_flags_never_user_at_host():
    got = _argv(make_cfg(user="alen", port=2200))
    assert "alen@vps.example.com" not in got
    assert got[got.index("--") + 1] == "vps.example.com"


def test_dash_dash_comes_right_before_the_host_even_for_a_hostile_host():
    got = _argv(make_cfg(host="-oProxyCommand=calc"), ["mcp"])  # config.validate refuses this host
    assert got[-3:] == ["--", "-oProxyCommand=calc", "mcp"]


def test_forwardings_are_cleared_everywhere_except_a_tunnel():
    cfg = make_cfg()
    assert "ClearAllForwardings=yes" in _argv(cfg)
    assert "-L" not in _argv(cfg)
    tun = _argv(cfg, forward=(5000, 5001))
    assert "ClearAllForwardings=yes" not in tun
    assert tun[tun.index("-L") + 1] == "127.0.0.1:5000:127.0.0.1:5001"
    assert "ExitOnForwardFailure=yes" in tun


@pytest.mark.parametrize("ports", [(80, 5000), (5000, 70000), (True, 5000), (0, 0)])
def test_a_tunnel_port_outside_1024_to_65535_raises(ports):
    with pytest.raises(ValueError):
        _argv(make_cfg(), forward=ports)


def test_the_options_that_protect_the_host_key_and_the_agent_are_always_there():
    got = _argv(make_cfg(multiplex=True))
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no"):
        assert got[got.index(option) - 1] == "-o"
    assert "-T" in got and "ForwardX11=no" in got


def test_control_op_talks_to_the_shared_connection():
    got = _argv(make_cfg(multiplex=True), [], connect_timeout=5, control_op="exit")
    assert got[got.index("-O") + 1] == "exit" and got[-2:] == ["--", "vps.example.com"]
    assert "ConnectTimeout=5" in got


def test_ssh_cmd_is_the_recorded_ssh_alone():
    assert transport.ssh_cmd(make_cfg(ssh_path="/x/ssh")) == ["/x/ssh"]


# --- the allow-list for what the server's shell reads ----------------------------------------


@pytest.mark.parametrize(
    "token",
    [
        "a b", "a;b", "a|b", "a&b", "$(id)", "`id`", "a'b", 'a"b', "a>b", "a<b", "a*b", "a?b",
        "a\\b", "a\nb", "a{b}", "a#b", "a!b", "a(b)", "", " ", "é", "-oProxyCommand=x", "--evil",
        "-", "--",
    ],
)  # fmt: skip
def test_a_remote_token_the_shell_could_read_raises(token):
    with pytest.raises(ValueError):
        _argv(make_cfg(), ["keepfold", token])


@pytest.mark.parametrize(
    "token",
    [
        "~/.local/bin/keepfold", "/opt/kf/bin/keepfold", "mcp", "--vault", "--remote-protocol",
        "--remote-label", "--remote-excluded", "--client", "--json", "--no-open", "--port", "1",
        "0123456789abcdef:my-repo,wt", "version", "remote-hook",
    ],
)  # fmt: skip
def test_the_tokens_keepfold_sends_pass(token):
    assert _argv(make_cfg(), [token])[-1] == token


@given(st.one_of(st.text(max_size=20), st.text(alphabet="ab-./~:,=+_ ;", max_size=8)))
def test_only_plain_tokens_pass_and_no_option_but_our_own(token):
    plain = re.fullmatch(r"[A-Za-z0-9._~/:,=+-]+", token) is not None
    ok = plain and (not token.startswith("-") or token in transport.FIXED_FLAGS)
    if ok:
        assert _argv(make_cfg(), [token])[-1] == token
    else:
        with pytest.raises(ValueError):
            _argv(make_cfg(), [token])


def test_a_label_from_the_label_module_always_passes():
    label = "0123456789abcdef:main-tree,repo-name,wt"
    assert _argv(make_cfg(), ["--remote-label", label])[-1] == label


# --- classify and message ---------------------------------------------------------------------

CASES = [
    (255, ["Host key verification failed."], "host_key"),
    (255, ["@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@"], "host_key"),
    (255, ["alen@vps: Permission denied (publickey)."], "auth"),
    (255, ["PERMISSION DENIED (publickey)"], "auth"),
    (255, ["ssh: Could not resolve hostname vps: No such host is known."], "network"),
    (255, ["ssh: connect to host x port 22: Connection refused"], "network"),
    (255, ["ssh: connect to host x port 22: Connection timed out"], "network"),
    (255, ["ssh: connect to host x port 22: Operation timed out"], "network"),
    (255, ["ssh: connect to host x port 22: No route to host"], "network"),
    (255, ["ssh: connect to host x port 22: Network is unreachable"], "network"),
    (255, ["Connection closed by 10.0.0.1 port 22"], "network"),
    (255, ["client_loop: send disconnect: Broken pipe"], "network"),
    (127, [], "not_found"),
    (127, ["bash: ~/.local/bin/keepfold: No such file or directory"], "not_found"),
    (1, ["zsh: command not found: keepfold"], "not_found"),
    (1, ["keepfold: refusing to start over ssh: this disk is not encrypted"], "guard"),
    (3, ["keepfold: remote protocol 2 is not supported by this server (it speaks 1)"], "protocol"),
    (3, [], "other"),
    (255, [], "other"),
    (1, ["something odd"], "other"),
    (transport.TIMED_OUT, [], "timeout"),
    (transport.TIMED_OUT, ["Connection refused"], "timeout"),
    (transport.NOT_STARTED, ["could not start ssh: FileNotFoundError"], "other"),
    (0, [], "ok"),
]


@pytest.mark.parametrize(("code", "tail", "want"), CASES)
def test_classify_names_each_failure(code, tail, want):
    assert transport.classify(code, tail) == want


def test_classify_reads_the_start_of_stdout_for_noise_only_after_a_clean_exit():
    assert transport.classify(0, [], b'Welcome to the server\n{"a": 1}') == "noise"
    assert transport.classify(0, [], 'last login: today\n{"a": 1}') == "noise"
    assert transport.classify(0, [], b'  \n{"a": 1}\n') == "ok"
    assert transport.classify(0, [], b"") == "ok"
    assert transport.classify(1, [], b"Welcome") == "other"


def test_classify_accepts_the_tail_as_one_string_or_any_iterable():
    assert transport.classify(255, "Permission denied (publickey).") == "auth"
    assert transport.classify(255, iter(["x", "Host key verification failed."])) == "host_key"


def test_every_class_has_a_message_that_fills_in():
    cfg = make_cfg(user="alen", port=2200)
    for cls in transport.MESSAGES:
        text = transport.message(cls, cfg, code=255, tail=["one", "two"])
        assert text and "{" not in text


def test_the_host_key_message_names_the_command_to_run_once_by_hand():
    text = transport.message("host_key", make_cfg(user="alen", port=2200))
    assert "`ssh -p 2200 alen@vps.example.com`" in text
    assert "`ssh [user@]host`" in transport.message("host_key")


def test_the_guard_and_network_messages_quote_the_line_that_gave_the_class():
    tail = ["keepfold: refusing to start over ssh: no disk encryption", "bash: logout"]
    assert transport.message("guard", tail=tail) == tail[0]
    got = transport.message("network", tail=["ssh: connect to x: Connection refused", "extra"])
    assert got == "cannot reach the server: ssh: connect to x: Connection refused"


def test_not_found_and_timeout_messages_fill_in_the_path_and_seconds():
    assert "at /opt/kf/keepfold;" in transport.message(
        "not_found", make_cfg(keepfold_path="/opt/kf/keepfold")
    )
    assert transport.message("timeout", seconds=20) == "the server did not answer in 20 s."
    assert transport.message("other", code=255, tail=["boom"]) == "ssh failed (exit 255): boom"


# --- find_ssh ---------------------------------------------------------------------------------


@pytest.fixture
def ssh_world(tmp_path, monkeypatch):
    """A fake Windows: System32's OpenSSH, an ssh on PATH and a Git ssh, all empty files."""
    sys32 = tmp_path / "Windows" / "System32" / "OpenSSH" / "ssh.exe"
    on_path = tmp_path / "bin" / "ssh.exe"
    git = tmp_path / "git" / "ssh.exe"
    for exe in (sys32, on_path, git):
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    monkeypatch.setattr(config, "is_windows", lambda: True)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    monkeypatch.setattr(transport.shutil, "which", lambda name: str(on_path))
    return {"sys32": sys32, "path": on_path, "git": git}


def test_find_ssh_prefers_the_explicit_path_then_system32_then_path(ssh_world):
    assert transport.find_ssh(str(ssh_world["git"])) == str(ssh_world["git"])
    assert transport.find_ssh() == str(ssh_world["sys32"])
    ssh_world["sys32"].unlink()
    assert transport.find_ssh() == str(ssh_world["path"])


def test_a_wrong_explicit_ssh_is_an_error_not_a_different_ssh(ssh_world, tmp_path):
    assert transport.find_ssh(str(tmp_path / "gone" / "ssh.exe")) is None
    assert transport.find_ssh("ssh") is None


def test_find_ssh_never_returns_a_batch_file_or_nothing(ssh_world, tmp_path, monkeypatch):
    ssh_world["sys32"].unlink()
    cmd = tmp_path / "bin" / "ssh.cmd"
    cmd.write_bytes(b"")
    monkeypatch.setattr(transport.shutil, "which", lambda name: str(cmd))
    assert transport.find_ssh() is None
    monkeypatch.setattr(transport.shutil, "which", lambda name: None)
    assert transport.find_ssh() is None


def test_on_posix_only_the_path_is_searched(ssh_world, monkeypatch):
    monkeypatch.setattr(config, "is_windows", lambda: False)
    assert transport.find_ssh() == str(ssh_world["path"])


# --- run, open_stream, close_master: a Python one-liner stands in for ssh ---------------------

ECHO = """
import json, sys
data = sys.stdin.buffer.read()
print(json.dumps({"argv": sys.argv[1:], "stdin": data.decode()}))
sys.stderr.write("first\\nConnection refused\\n")
sys.exit(7)
"""
SLEEP = "import time; time.sleep(60)"
UPPER = """
import sys
for line in sys.stdin.buffer:
    sys.stdout.buffer.write(line.upper())
    sys.stdout.buffer.flush()
sys.stderr.write("bye\\n")
"""


@pytest.fixture
def fake_ssh(monkeypatch):
    """Make `ssh_cmd` run the given Python source: it sees ssh's options and the tokens in argv."""

    def use(code: str) -> None:
        monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: [sys.executable, "-c", code])

    return use


def test_run_feeds_stdin_and_returns_code_stdout_and_the_stderr_tail(fake_ssh):
    fake_ssh(ECHO)
    got = transport.run(make_cfg(), ["keepfold", "remote-hook"], b"my prompt", 30)
    out = json.loads(got.stdout)
    assert got.code == 7 and got.stderr_tail == ["first", "Connection refused"]
    assert out["stdin"] == "my prompt"
    assert "my prompt" not in " ".join(out["argv"])  # the payload never rides in argv
    assert out["argv"][-4:] == ["--", "vps.example.com", "keepfold", "remote-hook"]
    assert transport.classify(got.code, got.stderr_tail) == "network"


def test_run_with_no_stdin_gives_the_command_an_empty_one(fake_ssh):
    fake_ssh(ECHO)
    got = transport.run(make_cfg(), ["version", "--json"], None, 30)
    assert json.loads(got.stdout)["stdin"] == ""


def test_run_derives_the_connect_timeout_from_the_cap(fake_ssh):
    fake_ssh(ECHO)
    short = json.loads(transport.run(make_cfg(), ["x"], None, remote.HOOK_CAP_S).stdout)["argv"]
    longer = json.loads(transport.run(make_cfg(), ["x"], None, 20).stdout)["argv"]
    assert "ConnectTimeout=3" in short and "ConnectTimeout=10" in longer


def test_run_kills_ssh_at_the_wall_clock_and_says_timed_out(fake_ssh):
    fake_ssh(SLEEP)
    start = time.monotonic()
    got = transport.run(make_cfg(), ["x"], None, 0.5)
    assert got.code == transport.TIMED_OUT and got.stdout == b""
    assert time.monotonic() - start < 10
    assert transport.classify(got.code, got.stderr_tail) == "timeout"


def test_run_stops_reading_and_ends_ssh_when_stdout_passes_the_cap(fake_ssh):
    fake_ssh("import sys\nwhile True: sys.stdout.buffer.write(b'x' * 65536)")  # never ends alone
    start = time.monotonic()
    got = transport.run(make_cfg(), ["x"], None, 30)
    assert got.code == transport.TOO_BIG and got.stdout == b""
    assert time.monotonic() - start < 15  # ended at the cap, not at the 30 s wall clock
    assert transport.classify(got.code, got.stderr_tail) == "too_big"
    assert "too_big" in transport.MESSAGES


def test_run_keeps_a_reply_just_under_the_cap(fake_ssh):
    fake_ssh(f"import sys; sys.stdout.buffer.write(b'y' * {transport.RUN_OUT_CAP})")
    got = transport.run(make_cfg(), ["x"], None, 30)
    assert got.code == 0 and len(got.stdout) == transport.RUN_OUT_CAP


def test_run_reports_an_ssh_that_cannot_start_instead_of_raising(monkeypatch, tmp_path):
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: [str(tmp_path / "nope" / "ssh")])
    got = transport.run(make_cfg(), ["x"], None, 5)
    assert got.code == transport.NOT_STARTED
    assert got.stderr_tail == ["could not start ssh: FileNotFoundError"]


def test_run_raises_before_starting_anything_for_a_bad_token(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("ssh was started"))
    with pytest.raises(ValueError):
        transport.run(make_cfg(), ["a;b"], None, 5)


def test_a_multiplexed_run_makes_the_state_folder_ssh_keeps_its_socket_in(fake_ssh):
    fake_ssh(ECHO)
    assert not remote.state_dir().exists()
    transport.run(make_cfg(multiplex=True), ["x"], None, 30)
    assert remote.state_dir().is_dir()


def test_open_stream_is_an_ssh_stream_the_relay_can_drive(fake_ssh):
    from keepfold.mcp_proxy import _Child

    fake_ssh(UPPER)
    stream = transport.open_stream(make_cfg(), ["keepfold", "mcp"])
    try:
        assert isinstance(stream, _Child) and type(stream) is transport.SshStream
        stream.settimeout(30)
        stream.sendall(b"hello\n")
        assert stream.readline() == b"HELLO\n"
        stream.shutdown(1)
        assert stream.readline() == b""
        for _ in range(100):  # the stderr thread is asynchronous
            if "bye" in stream.stderr_tail:
                break
            time.sleep(0.05)
        assert list(stream.stderr_tail) == ["bye"]
    finally:
        stream.close()


def test_the_stderr_tail_keeps_20_clean_lines_cut_to_300(fake_ssh, capsys):
    fake_ssh(
        "import sys\nfor i in range(30): sys.stderr.write(f'line {i}\\x1b[31m' + 'x' * 400 + '\\n')"
    )
    stream = transport.open_stream(make_cfg(), ["keepfold"])
    try:
        stream.settimeout(30)
        assert stream.readline() == b""
        shown = ""
        for _ in range(100):  # the stderr thread is asynchronous
            shown += capsys.readouterr().err
            if "ssh: line 29" in shown:
                break
            time.sleep(0.05)
        assert len(stream.stderr_tail) == 20 and all(len(t) <= 300 for t in stream.stderr_tail)
        assert not any("\x1b" in t for t in stream.stderr_tail)
        assert "ssh: line 29" in shown
    finally:
        stream.close()


def test_tunnel_stdin_is_an_unwritten_pipe_and_it_forwards_the_ports(fake_ssh):
    fake_ssh(ECHO)
    p = transport.tunnel(make_cfg(), 5000, 5000, ["keepfold", "app", "--no-open"])
    out, _ = p.communicate(timeout=30)
    assert "127.0.0.1:5000:127.0.0.1:5000" in json.loads(out)["argv"]
    assert json.loads(out)["stdin"] == ""


def test_close_master_ends_the_shared_connection_on_posix_only(monkeypatch):
    calls = []
    monkeypatch.setattr(transport.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    monkeypatch.setattr(config, "is_windows", lambda: False)
    transport.close_master(make_cfg(multiplex=False))
    assert calls == []
    transport.close_master(make_cfg(multiplex=True))
    argv, kw = calls[0]
    assert argv[argv.index("-O") + 1] == "exit" and argv[-1] == "vps.example.com"
    assert kw["stdin"] is subprocess.DEVNULL and kw["timeout"] == 5
    monkeypatch.setattr(config, "is_windows", lambda: True)
    transport.close_master(make_cfg(multiplex=True))
    assert len(calls) == 1


def test_close_master_ignores_errors(monkeypatch):
    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(transport.subprocess, "run", boom)
    monkeypatch.setattr(config, "is_windows", lambda: False)
    transport.close_master(make_cfg(multiplex=True))


def test_the_remote_package_imports_none_of_the_heavy_libraries():
    code = (
        "import sys, keepfold.remote.config, keepfold.remote.label, keepfold.remote.transport\n"
        "heavy = ('ruamel', 'mcp', 'typer', 'numpy', 'fastembed', 'keepfold.mcp_proxy',\n"
        "         'keepfold.prime_hook')\n"
        "print([m for m in heavy if m in sys.modules])"
    )
    got = subprocess.run(
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert got.stdout.strip() == "[]", got.stderr
