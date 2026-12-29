"""P5 of the sync transports: `keepfold.sync.transports` (`sync_all`) and the `keepfold sync
usb|git` commands. Devices are temp homes (`sync_world`), each with its own local relay; the USB
drive is a temp folder with a marker; the git remote is a bare repository reached as `file://`.
No real ~/.keepfold, no network."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sync_world import commit, event_ids, log_event, pair
from typer.testing import CliRunner

from keepfold import devicekeys as dk
from keepfold import egress, routines, taint
from keepfold.cli import app
from keepfold.session.git_run import git_exe
from keepfold.sync import drives, transports
from keepfold.sync.transports import Level, Line
from keepfold.vault import Vault, VaultError

SECRET = "SECRETTOKEN-4f1c9"
runner = CliRunner()


class Pair:
    """Devices a and b, each with a local relay as `sync.folder` in its own home."""

    def __init__(self, w, base):
        self.w = w
        self.usb = base / "usb"
        self.usb.mkdir()
        for who in ("a", "b"):
            rel = base / f"rel{who}"
            rel.mkdir()
            with w.on(who):
                taint.write_config({"sync": {"folder": str(rel)}})

    def all(self, who):
        with self.w.on(who):
            return transports.sync_all(self.w.vault(who))

    def family(self):
        with self.w.on("a"):
            return dk.devices(self.w.vault("a"))[0]["kid"]

    def event(self, who, text):
        with self.w.on(who):
            return log_event(self.w.vault(who), text)["id"]

    def has(self, who, eid):
        return eid in event_ids(self.w.paths[who])


@pytest.fixture
def duo(tmp_path, root, monkeypatch):
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, "# Zebra\n\nstripes\n")
    commit(root)
    w = pair(tmp_path / "world", root)
    commit(w.paths["b"])
    p = Pair(w, tmp_path)
    monkeypatch.setattr(drives, "candidate_roots", lambda env=None: [p.usb])
    return p


def test_a_usb_drive_carries_events_between_two_computers(duo):
    drives.setup_drive(duo.usb, duo.family())
    eid = duo.event("a", "from a")
    first = duo.all("a")
    assert [ln.way for ln in first.lines] == ["usb", "usb"] and all(ln.ok for ln in first.lines)
    duo.all("b")
    assert duo.has("b", eid)
    back = duo.event("b", "from b")
    duo.all("b")
    duo.all("a")
    assert duo.has("a", back)
    assert not duo.all("a").problems


def test_no_drive_and_no_remote_means_no_lines(duo):
    done = duo.all("a")
    assert done.lines == [] and done.problems == []


def test_a_drive_of_another_vault_is_named_and_left_alone(duo):
    drives.setup_drive(duo.usb, "0123456789abcdef")
    before = sorted(p.name for p in duo.usb.rglob("*"))
    done = duo.all("a")
    assert [ln.text for ln in done.lines if ln.way == "usb"] == [
        "a Keepfold drive of another vault was left alone"
    ]
    assert sorted(p.name for p in duo.usb.rglob("*")) == before


def test_usb_auto_off_leaves_the_drive_alone(duo):
    drives.setup_drive(duo.usb, duo.family())
    with duo.w.on("a"):
        taint.write_config(
            lambda cfg: {"sync": {**cfg["sync"], "usb": {"auto": False}}},
        )
    assert duo.all("a").lines == []


def _failing(ctx):
    def boom(c):
        raise RuntimeError(f"disk exploded {SECRET}")

    return transports.Way("fake", boom, boom)


def test_a_failing_way_is_a_line_and_the_round_still_runs(duo, monkeypatch):
    monkeypatch.setattr(transports, "WAY_BUILDERS", [("fake", _failing)])
    duo.event("a", "x")
    done = duo.all("a")
    assert [(ln.way, ln.ok) for ln in done.lines] == [("fake", False), ("fake", False)]
    assert done.round.sent >= 1 and done.problems  # the engine wrote a bundle for b anyway
    assert SECRET not in repr(done)  # only the exception's type is reported


@pytest.mark.parametrize(
    ("code", "level"),
    [
        ("git_failed", Level.WARN),  # offline, DNS, timeout, auth refused: git did not answer
        ("git_missing", Level.WARN),
        ("devices_diverged", Level.ERROR),  # the carrier's device list is not ours
        ("relay_file_too_big", Level.ERROR),  # hostile content
    ],
)
def test_a_way_error_is_classified_by_its_code(duo, monkeypatch, code, level):
    def way(ctx):
        def step(c):
            raise VaultError(code, "text")

        return transports.Way("fake", step, step)

    monkeypatch.setattr(transports, "WAY_BUILDERS", [("fake", way)])
    done = duo.all("a")
    assert {ln.level for ln in done.lines} == {level}
    assert bool(done.problems) is (level is Level.ERROR) and bool(done.warnings) is (
        level is Level.WARN
    )


def test_an_os_error_in_a_way_is_a_warning(duo, monkeypatch):
    def way(ctx):
        def step(c):
            raise PermissionError(SECRET)  # a drive pulled out or locked

        return transports.Way("fake", step, step)

    monkeypatch.setattr(transports, "WAY_BUILDERS", [("fake", way)])
    done = duo.all("a")
    assert done.problems == [] and done.warnings == ["fake: failed (PermissionError)"] * 2


def test_a_builder_that_raises_is_a_line_too(duo, monkeypatch):
    def broken(ctx):
        raise ValueError(SECRET)

    monkeypatch.setattr(transports, "WAY_BUILDERS", [("fake", broken)])
    done = duo.all("a")
    assert done.lines == [transports.Line("fake", Level.ERROR, "failed (ValueError)")]
    assert done.round is not None


def test_a_full_drive_stops_the_push_and_only_warns(duo, monkeypatch):
    drives.setup_drive(duo.usb, duo.family())
    monkeypatch.setattr(drives, "check_room", lambda path, need, largest=None: "The drive is full.")
    duo.event("a", "x")
    done = duo.all("a")
    assert any("The drive is full." in ln.text and ln.level is Level.WARN for ln in done.lines)
    assert done.round.sent >= 1 and done.problems == []


def test_the_last_result_is_kept_on_this_computer(duo):
    drives.setup_drive(duo.usb, duo.family())
    duo.all("a")
    with duo.w.on("a"):
        last = transports.last_result()
    assert last and last["lines"] and last["at"].endswith("Z")


def test_the_routine_survives_an_offline_remote_and_fails_on_an_error(duo, monkeypatch):
    class App:
        root = duo.w.paths["a"]

    with duo.w.on("a"):
        url = (duo.usb / "missing.git").as_uri()
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": url}}})
        assert routines._sync(App, {})["sent"] >= 0  # warns, does not raise
        real = transports.sync_all

        def broken(vault):
            r = real(vault)
            r.round.problems.append("a bundle failed its signature")
            return r

        monkeypatch.setattr(transports, "sync_all", broken)
        with pytest.raises(RuntimeError, match="signature"):
            routines._sync(App, {})


def test_the_routine_calls_sync_all(duo, monkeypatch):
    seen = []

    def fake(vault):
        seen.append(vault.root)
        return transports.AllReport()

    monkeypatch.setattr(transports, "sync_all", fake)

    class App:
        root = duo.w.paths["a"]

    with duo.w.on("a"):
        assert routines._sync(App, {})["sent"] == 0
    assert seen == [duo.w.paths["a"]]


# ---- configuration ------------------------------------------------------------------------------


@pytest.mark.usefixtures("home")
def test_every_switch_is_off_or_empty_by_default():
    cfg = transports.settings()
    assert cfg["lan"]["listen"] is False and cfg["lan"]["discover"] is False
    assert cfg["lan"]["overlay"] is False and cfg["lan"]["pair_overlay"] is False
    assert cfg["lan"]["allow"] == [] and cfg["lan"]["port"] == 47616
    assert cfg["git"] == {"remote": "", "branch": "main"}
    assert cfg["usb"] == {"auto": True}  # it only matters once a drive carries our marker
    assert egress.allowed("sync/gitrelay.py") is False


@pytest.mark.usefixtures("home")
def test_a_wrong_type_in_the_config_falls_back_to_the_default():
    taint.write_config({"sync": {"git": {"remote": 5, "branch": ["x"]}, "usb": "yes"}})
    cfg = transports.settings()
    assert cfg["git"] == {"remote": "", "branch": "main"} and cfg["usb"] == {"auto": True}


@pytest.mark.usefixtures("home")
def test_the_git_egress_switch_is_on_only_with_a_remote():
    taint.write_config({"sync": {"git": {"remote": "https://example.com/r.git"}}})
    assert egress.allowed("sync/gitrelay.py") is True
    taint.write_config({"sync": {"git": {"remote": "  "}}})
    assert egress.allowed("sync/gitrelay.py") is False


def test_the_remote_host_is_shown_without_user_or_path():
    for remote, host in [
        ("https://tok@github.com/me/r.git", "github.com"),
        ("git@github.com:me/r.git", "github.com"),
        ("ssh://git@host.example:2222/r.git", "host.example"),
        ("file:///srv/r.git", "a folder on this computer"),
    ]:
        assert transports.remote_host(remote) == host


# ---- git ----------------------------------------------------------------------------------------

needs_git = pytest.mark.skipif(git_exe() is None, reason="git is not installed")


@needs_git
def test_a_git_remote_carries_events_between_two_computers(duo, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(
        [git_exe(), "init", "--bare", "-q", "--initial-branch=main", str(remote)], check=True
    )
    for who in ("a", "b"):
        with duo.w.on(who):
            taint.write_config(
                lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": remote.as_uri()}}}
            )
    eid = duo.event("a", "over git")
    done = duo.all("a")
    assert [(ln.way, ln.ok) for ln in done.lines] == [("git", True)] * 2, done.lines
    duo.all("b")
    assert duo.has("b", eid)


@needs_git
def test_an_unreachable_remote_is_a_line_and_no_credential_leaks(duo, tmp_path):
    url = (tmp_path / "missing.git").as_uri()
    with duo.w.on("a"):
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": url}}})
    eid = duo.event("a", "offline")
    done = duo.all("a")
    assert [ln.level for ln in done.lines if ln.way == "git"] == [Level.WARN] * 2
    assert done.round.sent >= 1 and not duo.has("b", eid)
    assert done.problems == []  # an offline remote never fails the run


# ---- the commands -------------------------------------------------------------------------------


def run(root, *args):
    return runner.invoke(app, ["sync", *args, "--vault", str(root)])


@pytest.mark.usefixtures("home")
def test_usb_setup_makes_the_marker_and_a_local_relay(root, tmp_path):
    usb = tmp_path / "stick"
    usb.mkdir()
    r = run(root, "usb", "setup", str(usb))
    assert r.exit_code == 0, r.output
    assert (usb / drives.FOLDER / drives.MARKER).is_file()
    folder = taint.config()["sync"]["folder"]
    assert "relay" in folder and Vault(root).root.as_posix() not in folder
    again = run(root, "usb", "setup", str(usb))
    assert again.exit_code == 0, again.output


@pytest.mark.usefixtures("home")
def test_usb_setup_marks_the_drive_set_up_as_the_devices_page_does(root, tmp_path):
    usb = tmp_path / "stick"
    usb.mkdir()
    assert run(root, "usb", "setup", str(usb)).exit_code == 0
    assert taint.config()["sync"]["usb"]["set_up"] is True


@pytest.mark.usefixtures("home")
def test_usb_setup_refuses_a_drive_of_another_vault(root, tmp_path):
    usb = tmp_path / "stick"
    usb.mkdir()
    drives.setup_drive(usb, "0123456789abcdef")
    r = run(root, "usb", "setup", str(usb))
    assert r.exit_code == 2 and "another vault" in r.output


@needs_git
@pytest.mark.usefixtures("home")
def test_git_setup_stores_the_remote_and_prints_only_the_host(root):
    r = run(root, "git", "setup", "https://x-access@git.example.org/me/relay.git")
    assert r.exit_code == 0, r.output
    assert "git.example.org" in r.output and "x-access" not in r.output
    assert "relay.git" not in r.output
    assert taint.config()["sync"]["git"]["remote"].endswith("/me/relay.git")


@needs_git
@pytest.mark.usefixtures("home")
@pytest.mark.parametrize(
    "remote",
    [f"https://me:{SECRET}@git.example.org/r.git", "ext::sh -c evil", "--upload-pack=x", "/tmp/x"],
)
def test_git_setup_refuses_a_password_and_odd_addresses(root, remote):
    r = run(root, "git", "setup", remote)
    assert r.exit_code != 0
    assert SECRET not in r.output
    assert "git" not in (taint.config().get("sync") or {})


def test_status_lists_the_ways_and_the_last_result(duo, monkeypatch):
    drives.setup_drive(duo.usb, duo.family())
    duo.all("a")
    with duo.w.on("a"):
        r = run(duo.w.paths["a"], "status")
    assert r.exit_code == 0, r.output
    assert "git: not set up" in r.output
    assert "usb:" in r.output and "last sync with the ways above" in r.output


@needs_git
def test_sync_now_with_an_offline_remote_warns_and_exits_0(duo, tmp_path):
    url = (tmp_path / "missing.git").as_uri()
    with duo.w.on("a"):
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": url}}})
        r = run(duo.w.paths["a"], "now")
    assert r.exit_code == 0, r.output
    assert "warning: git:" in r.output


def test_sync_now_with_no_drive_exits_0(duo):
    with duo.w.on("a"):
        r = run(duo.w.paths["a"], "now")
    assert r.exit_code == 0, r.output
    assert "warning" not in r.output and "problem" not in r.output


def test_sync_now_with_a_tampered_relay_exits_1(duo):
    eid = duo.event("b", "from b")
    duo.all("b")
    with duo.w.on("b"):
        kid_b = dk.my_kid()
    rel_a = taint_folder(duo, "a")
    shutil.copytree(taint_folder(duo, "b"), rel_a, dirs_exist_ok=True)
    bundle = next((rel_a / kid_b).glob("*.bundle"))
    data = bytearray(bundle.read_bytes())
    data[len(data) // 2] ^= 0xFF  # one flipped byte: the signature no longer holds
    bundle.write_bytes(bytes(data))
    with duo.w.on("a"):
        r = run(duo.w.paths["a"], "now")
    assert r.exit_code == 1 and "problem:" in r.output, r.output
    assert not duo.has("a", eid)  # nothing from a bundle that fails its check is applied


def taint_folder(duo, who):
    with duo.w.on(who):
        return Path(taint.config()["sync"]["folder"])


def test_sync_now_reports_a_failing_way_and_exits_1(duo, monkeypatch):
    monkeypatch.setattr(transports, "WAY_BUILDERS", [("fake", _failing)])
    with duo.w.on("a"):
        r = run(duo.w.paths["a"], "now")
    assert r.exit_code == 1 and "fake:" in r.output and SECRET not in r.output


# ---- the same-network way ------------------------------------------------------------------------


def test_the_lan_way_exists_only_while_discover_is_on(duo, monkeypatch):
    from keepfold.sync.lan import client

    seen = []
    monkeypatch.setattr(client, "sync_peers", lambda v, folder=None: seen.append(1) or [])
    assert duo.all("a").lines == []  # off: no way, no call
    assert seen == []
    with duo.w.on("a"):
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "lan": {"discover": True}}})
    duo.all("a")
    assert seen == [1]


def test_an_unreachable_lan_peer_is_a_warning(duo, monkeypatch):
    from keepfold.sync.lan import client

    line = "10.0.0.9:47616: could not be reached (ConnectionRefusedError)."
    monkeypatch.setattr(client, "sync_peers", lambda v, folder=None: [line])
    with duo.w.on("a"):
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "lan": {"discover": True}}})
    rep = duo.all("a")
    assert [(ln.way, ln.level) for ln in rep.lines] == [("lan", Level.WARN)]
    assert not rep.problems


def test_a_refused_lan_connect_is_a_warning_with_the_blocked_code(duo, monkeypatch):
    from keepfold.sync.lan import client

    line = f"10.0.0.9:47616: {client.REFUSED_TEXT}."
    monkeypatch.setattr(client, "sync_peers", lambda v, folder=None: [line])
    with duo.w.on("a"):
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "lan": {"discover": True}}})
    rep = duo.all("a")
    assert [(ln.way, ln.level, ln.code) for ln in rep.lines] == [
        ("lan", Level.WARN, "lan_unreachable")
    ]
    assert not rep.problems


def test_a_connect_with_no_answer_is_the_blocked_line(monkeypatch):
    from types import SimpleNamespace

    from keepfold.sync.lan import client

    def silent(*args, **kwargs):
        raise client.ConnectTimeout("timed out")

    monkeypatch.setattr(client, "connect", silent)
    cfg = SimpleNamespace(port=47616)
    lines = client._visit_listed(
        None, "10.0.0.9:47616", cfg, where=Path("."), me="x", seen=set(), local=frozenset()
    )
    assert lines == [f"10.0.0.9:47616: {client.REFUSED_TEXT}."]


def test_connect_turns_only_a_connect_timeout_into_connect_timeout(monkeypatch):
    import socket

    from keepfold.sync.lan import client

    class Sock:
        def __init__(self, *a):
            pass

        def settimeout(self, t):
            pass

        def close(self):
            pass

        def connect(self, addr):
            raise self.exc

    monkeypatch.setattr(client.srv, "address_ok", lambda *a, **k: True)  # cfg is never read
    monkeypatch.setattr(socket, "socket", Sock)
    Sock.exc = TimeoutError("timed out")
    with pytest.raises(client.ConnectTimeout):
        client.connect("127.0.0.1", 47616, None)
    Sock.exc = ConnectionRefusedError("refused")
    with pytest.raises(ConnectionRefusedError) as got:
        client.connect("127.0.0.1", 47616, None)
    assert not isinstance(got.value, client.ConnectTimeout)


@pytest.mark.parametrize(
    "exc", [ConnectionRefusedError("refused"), TimeoutError("mid-talk"), OSError("no such host")]
)
def test_any_other_connect_failure_is_not_the_blocked_line(monkeypatch, exc):
    from types import SimpleNamespace

    from keepfold.sync.lan import client

    def gone(*args, **kwargs):
        raise exc

    monkeypatch.setattr(client, "connect", gone)
    cfg = SimpleNamespace(port=47616)
    lines = client._visit_listed(
        None, "10.0.0.9:47616", cfg, where=Path("."), me="x", seen=set(), local=frozenset()
    )
    assert len(lines) == 1 and "could not be reached" in lines[0]
    assert client.REFUSED_TEXT not in lines[0]


@pytest.mark.usefixtures("home")
def test_the_last_result_keeps_the_code_and_reads_an_older_file():
    lines = [Line("lan", Level.WARN, "x", "lan_unreachable"), Line("usb", Level.INFO, "E: 1")]
    transports._save_last(lines)
    assert transports.last_result()["lines"] == lines
    old = {"at": "2026-12-29T10:00:00Z", "lines": [["usb", "info", "E: 1 copied"]]}
    transports._last_path().write_text(json.dumps(old), encoding="utf-8")
    assert transports.last_result()["lines"] == [Line("usb", Level.INFO, "E: 1 copied")]


def lan(*args):
    return runner.invoke(app, ["sync", "lan", *args])


@pytest.mark.usefixtures("home")
def test_lan_peer_remembers_the_address_and_turns_discover_on():
    r = lan("peer", "0123456789abcdef", "192.168.1.8")
    assert r.exit_code == 0, r.output
    assert taint.config()["sync"]["lan"]["discover"] is True
    from keepfold.sync.lan import client

    assert client.load_peers()["0123456789abcdef"]["addr"] == "192.168.1.8:47616"
    assert lan("on").exit_code == 0
    assert taint.config()["sync"]["lan"]["listen"] is True
    assert lan("off").exit_code == 0
    assert taint.config()["sync"]["lan"]["listen"] is False
