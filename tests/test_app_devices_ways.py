"""P6: the ways the computers meet, on the Devices routes (app/routes/devices.py): the rows in
GET /api/devices, Sync now, the same-network switches and pairing window, and the USB drive.
A real server on a temp vault; no socket opens on a real port and nothing leaves the machine."""

import threading

import pytest
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault
from _app_helpers import wait_job
from test_app_settings_os import set_up
from test_app_settings_os import world as world

from keepfold import devicekeys as dk
from keepfold import taint
from keepfold.sync import transports
from keepfold.sync.lan import server
from keepfold.sync.transports import Level, Line
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def quiet_listener(monkeypatch):
    """A listener takes any free port, not 47616, and never outlives the test."""
    monkeypatch.setattr(server, "DEFAULT_PORT", 0)
    yield
    server.stop()


def ways(app) -> dict:
    return call(app, "GET", "/api/devices")[1]["ways"]


def test_every_way_is_off_until_it_is_set_up(app, world):
    assert call(app, "GET", "/api/devices")[1]["ways"] is None  # not enrolled: no ways yet
    set_up(world)
    with world["a"].on():
        js = call(app, "GET", "/api/devices")[1]
        w = js["ways"]
        assert w["lan"] == {
            "listen": False,
            "overlay": False,
            "discover": False,
            "blocked_hint": False,
            "blocked_at": None,
            "listening": False,
            "addresses": [],
            "window": None,
            "peers": [],
        }
        assert w["usb"] == {"state": "not_set_up", "label": None, "foreign": False}
        assert w["git"] is None and w["folder"]["path"] == str(world["relay"])
        assert w["folder"]["exists"] is True and js["last_round"] is None


def test_a_git_remote_shows_its_host_only(app, world):
    set_up(world)
    remote = "https://alice:tok3n@github.com/private-owner/secret-repo.git"
    with world["a"].on():
        taint.write_config(lambda cfg: {"sync": {**cfg["sync"], "git": {"remote": remote}}})
        st, js, raw, _ = call(app, "GET", "/api/devices")
    assert st == 200 and js["ways"]["git"] == "github.com"
    for secret in (b"alice", b"tok3n", b"private-owner", b"secret-repo"):
        assert secret not in raw


def test_the_last_round_is_its_time_the_ways_and_the_first_problem(app, world):
    set_up(world)
    lines = [Line("usb", Level.INFO, "E:\\: 2 copied"), Line("git", Level.WARN, "git failed: x")]
    with world["a"].on():
        transports._save_last(lines)
        last = call(app, "GET", "/api/devices")[1]["last_round"]
    assert last["ways"] == ["usb"] and last["at"] > 0
    assert last["problem"] == {"way": "git", "text": "git failed: x", "error": False}


def test_sync_now_runs_a_job_and_says_busy_while_one_runs(app, world, monkeypatch):
    with world["a"].on():
        assert call(app, "POST", "/api/devices/sync-now", {})[0] == 400  # not set up
    set_up(world)
    gate, ran = threading.Event(), []
    monkeypatch.setattr(
        transports, "sync_all", lambda v: (ran.append(v), gate.wait(10), transports.AllReport())[2]
    )
    with world["a"].on():
        st, js, _, _ = call(app, "POST", "/api/devices/sync-now", {})
        assert st == 200 and js["job"] == "Syncing your computers"
        assert call(app, "POST", "/api/devices/sync-now", {})[0] == 409
        gate.set()
        assert wait_job(app)["error"] is None
    assert len(ran) == 1


def test_a_problem_in_the_round_fails_the_job(app, world, monkeypatch):
    set_up(world)
    bad = transports.AllReport([Line("usb", Level.ERROR, "a file failed its checks")])
    monkeypatch.setattr(transports, "sync_all", lambda v: bad)
    with world["a"].on():
        assert call(app, "POST", "/api/devices/sync-now", {})[0] == 200
        assert "failed its checks" in wait_job(app)["error"]


def test_the_listener_follows_the_switch_and_the_overlay_needs_it(app, world):
    set_up(world)
    with world["a"].on():
        refused = call(app, "POST", "/api/devices/lan/overlay", {"on": True})
        assert refused[0] == 400 and "Turn on Same network" in refused[1]["error"]
        assert call(app, "POST", "/api/devices/lan", {"on": "yes"})[0] == 400
        assert call(app, "POST", "/api/devices/lan", {"on": True})[1] == {
            "ok": True,
            "listening": True,
        }
        assert server.current() is not None
        lan = ways(app)["lan"]
        assert lan["listen"] is True and lan["listening"] is True and lan["overlay"] is False
        assert call(app, "POST", "/api/devices/lan/overlay", {"on": True})[1]["listening"] is True
        assert ways(app)["lan"]["overlay"] is True
        assert call(app, "POST", "/api/devices/lan", {"on": False})[1]["listening"] is False
        assert server.current() is None and ways(app)["lan"]["listen"] is False


def test_the_switch_needs_a_device_on_the_list(app, world):
    with world["a"].on():  # no sync set up: this computer is not on any list
        st, js, _, _ = call(app, "POST", "/api/devices/lan", {"on": True})
    assert st == 400 and js["error"] and server.current() is None


def test_the_pairing_window_opens_for_ten_minutes_with_this_computers_short_id(app, world):
    set_up(world)
    with world["a"].on():
        assert call(app, "POST", "/api/devices/lan/pair-window", {})[0] == 400  # listener off
        call(app, "POST", "/api/devices/lan", {"on": True})
        assert ways(app)["lan"]["window"] is None
        st, js, raw, _ = call(app, "POST", "/api/devices/lan/pair-window", {})
        me = dk.my_kid()
        shown = ways(app)["lan"]["window"]
    assert st == 200 and js["label"] == dk.label(me) and 595 <= js["left"] <= 600
    assert shown["label"] == dk.label(me) and shown["left"] > 0
    assert me.encode() not in raw  # a short ID only, never the kid


def test_a_usb_drive_is_set_up_from_its_path(app, world, tmp_path):
    set_up(world)
    drive = tmp_path / "stick"
    drive.mkdir()
    with world["a"].on():
        assert call(app, "POST", "/api/devices/usb/setup", {"path": ""})[0] == 400
        st, js, _, _ = call(app, "POST", "/api/devices/usb/setup", {"path": str(drive)})
        assert st == 200 and js["ok"] is True
        assert (drive / "Keepfold Sync" / "keepfold-relay.json").is_file()
        assert ways(app)["usb"]["state"] == "unplugged"  # set up, and not found as a drive
        inside = call(app, "POST", "/api/devices/usb/setup", {"path": str(world["vault"])})
    assert inside[0] == 400 and inside[1]["error"]


def test_a_refused_connect_in_the_last_round_is_the_blocked_hint(app, world):
    set_up(world)
    with world["a"].on():
        assert ways(app)["lan"]["blocked_hint"] is False
        transports._save_last([Line("lan", Level.WARN, "x", "lan_unreachable")])
        js = call(app, "GET", "/api/devices")[1]
        assert js["ways"]["lan"]["blocked_hint"] is True
        assert js["ways"]["lan"]["blocked_at"] == js["last_round"]["at"] > 0
        clean = Line("lan", Level.INFO, "Same network (10.0.0.9): 1 files in, 0 out.")
        transports._save_last([clean])
        lan = ways(app)["lan"]
        assert lan["blocked_hint"] is False and lan["blocked_at"] is None


def test_a_drive_set_up_by_the_cli_reads_not_plugged_in(app, world, tmp_path):
    set_up(world)
    drive = tmp_path / "stick"
    drive.mkdir()
    with world["a"].on():
        transports.set_up_usb(Vault(world["vault"]), drive, "Laptop")
        assert ways(app)["usb"]["state"] == "unplugged"
