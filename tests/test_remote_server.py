"""`keepfold mcp --remote-*` (RM-2): the server side of the folder label. A client on another
computer sends a label (or that its folder is excluded there); the server uses it only to ADD
exposure or refusal, never to remove either, and keeps it across a failover."""

import functools
import json
import os
import subprocess
import time
import types
from pathlib import Path

import pytest
from brain_transport import brain_up
from test_mcp_brain import Wire
from typer.testing import CliRunner

from keepfold import brain_mcp, entry, mcp_proxy, mcp_server, taint
from keepfold.cli import app
from keepfold.remote import REMOTE_EXCLUDED
from keepfold.remote.label import RemoteArgs
from keepfold.session import SessionManager
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

KEY = "0123456789abcdef"
OTHER = "fedcba9876543210"
LABEL = f"{KEY}:my-project"


@pytest.fixture
def brain_env(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_BRAIN", "1")
    monkeypatch.delenv("KEEPFOLD_NO_BRAIN", raising=False)


def exclude_in_config(home, folder):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"exclude:\n  - {folder.as_posix()}\n", encoding="utf-8"
    )


# -- the flags ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args, want",
    [
        (["--remote-protocol", "1"], RemoteArgs(None, False)),
        (["--remote-protocol", "1", "--remote-label", LABEL], RemoteArgs(LABEL, False)),
        (["--remote-label", KEY, "--remote-protocol", "1"], RemoteArgs(KEY, False)),
        (["--remote-protocol", "1", "--remote-excluded"], RemoteArgs(None, True)),
    ],
)
def test_mcp_options_accept_the_remote_flags(monkeypatch, args, want):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    got = entry._mcp_options(["--vault", "v", *args])
    assert got == {"vault": Path("v"), "role": "owner", "private": False, "remote": want}


def test_mcp_options_without_the_flags_have_no_remote_entry(monkeypatch):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    assert "remote" not in entry._mcp_options(["--vault", "v", "--private"])


@pytest.mark.parametrize(
    "args, code, words",
    [
        (["--remote-protocol", "1", "--remote-label", "not-a-label"], 2, "bad --remote-label"),
        (["--remote-protocol", "1", "--remote-label", KEY.upper()], 2, "bad --remote-label"),
        (["--remote-protocol", "1", "--remote-label", "../../" + KEY], 2, "bad --remote-label"),
        (["--remote-label", LABEL], 2, "--remote-protocol is required"),
        (["--remote-excluded"], 2, "--remote-protocol is required"),
        (["--remote-protocol", "2"], 3, "not supported by this server"),
        (["--remote-protocol", "x"], 3, "not supported by this server"),
        (["--remote-protocol", "1", "--remote-excluded", "--remote-label", LABEL], 2, "exclude"),
        (["--remote-protocol", "1", "--private"], 2, "--private"),
    ],
)
def test_mcp_options_refuse_bad_remote_flags_loudly(monkeypatch, capsys, args, code, words):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    with pytest.raises(SystemExit) as e:
        entry._mcp_options(["--vault", "v", *args])
    assert e.value.code == code and words in capsys.readouterr().err


def test_a_repeated_or_dash_remote_flag_falls_to_the_cli(monkeypatch):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    assert entry._mcp_options(["--remote-protocol", "1", "--remote-protocol", "1"]) is None
    assert entry._mcp_options(["--remote-protocol", "1", "--remote-label", "-x"]) is None


def test_the_typer_command_takes_the_same_flags_and_hides_them(root):
    out = CliRunner().invoke(app, ["mcp", "--help"]).output
    assert "--vault" in out and "remote" not in out
    for args in (["--remote-protocol", "2"], ["--remote-protocol", "1", "--remote-label", "x"]):
        r = CliRunner().invoke(app, ["mcp", "--vault", str(root), *args])
        assert r.exit_code == (3 if args[1] == "2" else 2), r.output


# -- the preamble ---------------------------------------------------------------------------


def test_the_preamble_carries_the_remote_only_when_there_is_one():
    assert "remote" not in mcp_proxy.preamble("owner")
    got = mcp_proxy.preamble("owner", RemoteArgs(LABEL, False))
    assert got["remote"] == {"label": LABEL, "excluded": False}
    got = mcp_proxy.preamble("owner", RemoteArgs(None, True))
    assert got["remote"] == {"label": None, "excluded": True}


def frame(**more):
    return {"op": "mcp", "role": "owner", "version": "1", "code": "c", **more}


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        [],
        {},
        {"label": LABEL},
        {"label": LABEL, "excluded": False, "extra": 1},
        {"label": "nope", "excluded": False},
        {"label": 5, "excluded": False},
        {"label": LABEL, "excluded": 1},
        {"label": LABEL, "excluded": True},  # a label and an exclusion exclude each other
        {"label": "/home/me/project", "excluded": False},
        {"label": KEY + ":" + "a" * 70, "excluded": False},
    ],
)
def test_parse_preamble_rejects_a_bad_remote(bad):
    assert brain_mcp.parse_preamble(frame(remote=bad)) is None


def test_parse_preamble_reads_a_good_remote():
    for remote, want in (
        (None, None),
        ({"label": LABEL, "excluded": False}, RemoteArgs(LABEL, False)),
        ({"label": None, "excluded": True}, RemoteArgs(None, True)),
    ):
        assert brain_mcp.parse_preamble(frame(remote=remote)).remote == want
    assert brain_mcp.parse_preamble(frame()).remote is None


# -- a label can only add exposure ----------------------------------------------------------


def _marker(root, sid, **fields):
    """A taint marker as the hooks write it, newer than any server started before this call."""
    path = root / taint.MARKER_DIR / sid
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"ts": time.time(), "session_id": sid, **fields}), encoding="utf-8")
    soon = time.time() + 60  # a file time can trail the clock: clearly after the server's start
    os.utime(path, (soon, soon))
    return path


def _server(root, folder, key=None):
    return SessionManager(Vault(root), cwd=str(folder), remote_key=key)


def _marker_state(root):
    base = root / taint.MARKER_DIR
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in base.iterdir()}


def test_a_label_marker_exposes_the_session_with_that_key_only(root, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _marker(root, "chat-a", label=KEY)  # no folder: what a remote hook forwards
    mine, other, local = (
        _server(root, elsewhere, KEY),
        _server(root, elsewhere, OTHER),
        _server(root, elsewhere),
    )
    assert mine.require("patch").exposed
    assert not other.require("patch").exposed  # a different key is not exposed by it
    assert not local.require("patch").exposed  # nor is a client with no label


def test_a_forged_label_cannot_clear_exposure(root, tmp_path):
    """The vault-wide marker and the folder marker still expose a session whatever label it
    claims, and no call deletes or back-dates a marker."""
    here, elsewhere = tmp_path / "here", tmp_path / "elsewhere"
    here.mkdir(), elsewhere.mkdir()
    wide = root / taint.MARKER
    wide.parent.mkdir(parents=True, exist_ok=True)
    wide.write_text(json.dumps({"ts": time.time()}), encoding="utf-8")
    soon = time.time() + 60
    os.utime(wide, (soon, soon))
    _marker(root, "chat-a", label=KEY)
    _marker(root, "chat-b", cwd=str(here))
    before = _marker_state(root)
    # B's key does not match chat-a's marker, but the vault-wide one exposes it
    assert _server(root, elsewhere, OTHER).require("patch").exposed
    assert _server(root, elsewhere, None).require("patch").exposed
    assert _marker_state(root) == before and wide.is_file()
    # a folder marker keeps exposing the session in that folder, label or not
    wide.unlink()
    for key in (None, OTHER, KEY):
        assert _server(root, here, key).require("patch").exposed, key
    assert not _server(root, elsewhere, OTHER).require("patch").exposed  # clean: no marker fits
    assert _marker_state(root) == before


def test_marker_times_takes_a_label_as_a_union_with_the_folder_rule(root, tmp_path):
    here = tmp_path / "here"
    here.mkdir()
    by_label = _marker(root, "one", label=KEY)
    by_folder = _marker(root, "two", cwd=str(here))
    folder_only = [by_folder.stat().st_mtime]
    for label in (None, OTHER):  # a label marker adds nothing without its key
        assert taint.marker_times(root, here, label) == folder_only
    got = taint.marker_times(root, here, KEY)
    assert sorted(got) == sorted([by_label.stat().st_mtime, *folder_only])


# -- --remote-excluded and the server's own exclude list ------------------------------------


def served(root, monkeypatch, remote):
    """What main_inproc hands `serve`: (excluded, the keyword arguments)."""
    seen = []
    monkeypatch.setattr(
        mcp_server, "serve", lambda v, role, excluded, **k: seen.append((excluded, k))
    )
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    mcp_server.main_inproc(root, "owner", False, remote)
    return seen.pop()


def test_in_process_remote_excluded_gives_the_refusing_reader(root, monkeypatch):
    assert served(root, monkeypatch, RemoteArgs(None, True)) == (
        REMOTE_EXCLUDED,
        {"private": False, "remote": RemoteArgs(None, True)},
    )
    # and the reader it builds refuses every tool with a message that names no path
    server = mcp_server.build_server(Vault(root), "owner", REMOTE_EXCLUDED)
    out = server.keepfold._call("keepfold_find", server.keepfold.keepfold_find, {"query": "x"})
    assert out["error"] == "role_refused" and out["message"].startswith(REMOTE_EXCLUDED)


def test_in_process_without_a_remote_is_called_as_before(root, monkeypatch):
    assert served(root, monkeypatch, None) == (None, {"private": False})
    assert served(root, monkeypatch, RemoteArgs(LABEL, False)) == (
        None,
        {"private": False, "remote": RemoteArgs(LABEL, False)},
    )


def test_the_servers_own_exclude_list_still_applies_with_a_remote(
    root, monkeypatch, home, tmp_path
):
    bad = tmp_path / "server-secret"
    bad.mkdir()
    exclude_in_config(home, bad)
    monkeypatch.chdir(bad)
    for remote in (None, RemoteArgs(LABEL, False), RemoteArgs(None, False)):
        assert served(root, monkeypatch, remote)[0] == str(bad.resolve()), remote
    # and the client's own claim wins over it: still a refusal, with the remote wording
    assert served(root, monkeypatch, RemoteArgs(None, True))[0] == REMOTE_EXCLUDED


def test_a_label_never_lifts_the_servers_exclusion_in_the_brain(root, brain_env, home, tmp_path):
    bad = tmp_path / "server-secret"
    bad.mkdir()
    exclude_in_config(home, bad)
    with brain_up(root):
        with Wire(root, cwd=str(bad), remote={"label": LABEL, "excluded": False}) as w:
            assert w.ok["excluded"] == str(bad.resolve())
        with Wire(root, cwd=str(tmp_path), remote={"label": None, "excluded": True}) as w:
            assert w.ok["excluded"] == REMOTE_EXCLUDED
            w.handshake()
            out = w.call("keepfold_find", {"query": "pointers"})
            assert out.get("error") or not out.get("hits"), out
        with Wire(root, cwd=str(tmp_path), remote={"label": LABEL, "excluded": False}) as w:
            assert w.ok["excluded"] is None  # a clean folder with a label is served


def test_a_bad_remote_in_the_preamble_is_refused_by_the_brain(root, brain_env):
    with brain_up(root), Wire(root, remote={"label": "/etc/passwd", "excluded": False}) as w:
        assert w.ok == {"ok": False, "why": "preamble"}


def test_the_brain_gives_a_clients_session_its_key(root, brain_env, tmp_path, monkeypatch):
    seen = []
    real = mcp_server.Keepfold.keepfold_find

    @functools.wraps(real)  # the tool's signature is read from it
    def find(self, *a, **kw):
        seen.append((self.sessions.remote_key, self.sessions.cwd))
        return real(self, *a, **kw)

    monkeypatch.setattr(mcp_server.Keepfold, "keepfold_find", find)
    with brain_up(root):
        for remote in ({"label": LABEL, "excluded": False}, None):
            with Wire(root, cwd=str(tmp_path), remote=remote) as w:
                w.handshake()
                w.call("keepfold_find", {"query": "q"})
    assert seen == [(KEY, str(tmp_path)), (None, str(tmp_path))]


# -- the failover keeps the label -----------------------------------------------------------


@pytest.fixture
def children(monkeypatch):
    """The argv of every child server `mcp_proxy._child` starts (no process is started)."""
    cmds = []

    def popen(cmd, **kw):
        cmds.append(cmd)
        assert kw["stdin"] is subprocess.PIPE  # a child never inherits the proxy's stdin
        return object()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(mcp_proxy, "_Child", lambda p: p)
    return cmds


@pytest.mark.parametrize("remote", [RemoteArgs(LABEL, False), RemoteArgs(None, True)])
def test_a_child_server_carries_the_remote_flags(root, children, remote):
    mcp_proxy._child(root, "owner", remote)
    mcp_proxy.reopen_for(root, "owner", False, True, remote)  # the failover's own way in
    assert len(children) == 2 and children[0] == children[1]
    argv = children[0][children[0].index("mcp") + 1 :]
    assert argv[-len(remote.to_args()) :] == remote.to_args()
    # the child reads its flags back as the same remote
    flags = argv[argv.index("--remote-protocol") :]
    assert entry._mcp_options(["--vault", "v", *flags])["remote"] == remote


def test_a_child_server_without_a_remote_has_no_remote_flags(root, children):
    mcp_proxy._child(root, "owner")
    mcp_proxy.reopen_for(root, "owner", False, True)
    assert all(not a.startswith("--remote") for c in children for a in c)


def test_a_brain_that_did_not_apply_the_exclusion_is_refused(root, monkeypatch):
    """The proxy's belt and braces: an ok frame with no `excluded` for a client that asked for
    one means an old brain ignored the flag, so this proxy serves in-process instead."""
    closed = []
    conn = types.SimpleNamespace(
        close=lambda: closed.append(1), s=types.SimpleNamespace(settimeout=lambda t: None)
    )
    ours = mcp_proxy.version("keepfold")
    ok = {"ok": True, "app": ours}
    monkeypatch.setattr(mcp_proxy, "_brain_root", lambda *a: root)
    monkeypatch.setattr(mcp_proxy, "_dial", lambda *a: conn)
    monkeypatch.setattr(mcp_proxy, "_greet", lambda *a: dict(ok))
    wanted = RemoteArgs(None, True)
    assert mcp_proxy._connect(root, "owner", False, wanted) == "refused" and closed == [1]
    monkeypatch.setattr(mcp_proxy, "_greet", lambda *a: {**ok, "excluded": REMOTE_EXCLUDED})
    assert mcp_proxy._connect(root, "owner", False, wanted) == (
        conn,
        {**ok, "excluded": REMOTE_EXCLUDED},
    )
    monkeypatch.setattr(mcp_proxy, "_greet", lambda *a: dict(ok))
    assert mcp_proxy._connect(root, "owner", False, RemoteArgs(LABEL, False)) == (conn, ok)
