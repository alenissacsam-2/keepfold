# ruff: noqa: F811
"""A new computer joins over the network from the app (routes/devices.py, sync/lan/joining.py): look
for the open pairing windows, join one as a job, the session code, then the joined code typed in.
In one process: a listener on 127.0.0.1 (port 0) is the first computer A; the app under test is the
new computer C. `Path.home` answers by thread: the listener's threads and the `host` thread see A's
home, everything else (the test, the app's server and job threads) sees C's. Nothing leaves the
machine and no real home or port is used."""

import contextlib
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from _app_helpers import _serve, app, call, fakes, vault, wait_job  # noqa: F401  (fixtures)
from test_app_settings_os import set_up, world  # noqa: F401  (world is a fixture)
from test_devicekeys import Device

from keepfold import credstore, taint
from keepfold import devicekeys as dk
from keepfold.sync import pairing
from keepfold.sync.lan import discover, joining
from keepfold.sync.lan import server as srv
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

JOIN, CODE, LOOK = "/api/devices/lan/join", "/api/devices/lan/join/code", "/api/devices/lan/look"


def other(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


@pytest.fixture
def net(tmp_path, root, monkeypatch):
    """Listener A (its vault is `root`), and the app of a new computer C with no notes folder."""
    monkeypatch.setattr(srv, "GUEST_GAP", 0.0)
    monkeypatch.setattr(joining, "POLL", 0.05)
    dev_a, dev_c = Device(tmp_path / "homeA"), Device(tmp_path / "homeC")
    state = {"a": False}

    def is_a() -> bool:
        name = threading.current_thread().name
        mine = state["a"] and threading.get_ident() == test_thread
        return mine or name.startswith(("keepfold-lan", "host")) or "(_session)" in name

    test_thread = threading.get_ident()

    def home(cls):
        return dev_a.home if is_a() else dev_c.home

    @contextlib.contextmanager
    def as_a():
        state["a"] = True
        try:
            yield
        finally:
            state["a"] = False

    with mock.patch.object(Path, "home", classmethod(home)):
        credstore.use(None)
        vault, folder = Vault(root), tmp_path / "relayA"
        with as_a():
            pairing.setup(vault, folder, "Laptop")
        with as_a():
            listener = srv.Server(
                vault, port=0, host="127.0.0.1", folder=folder, inbox=tmp_path / "inbox"
            ).start()
        server, app = _serve(None)
        try:
            yield SimpleNamespace(
                listener=listener,
                vault=vault,
                folder=folder,
                app=app,
                tmp=tmp_path,
                as_a=as_a,
                host=f"127.0.0.1:{listener.port}",
                dest=dev_c.home / "Keepfold",
            )
        finally:
            server.shutdown()
            server.server_close()
            listener.stop()
            credstore.use(None)


def view(net) -> dict:
    return call(net.app, "GET", JOIN)[1]


def until(net, state: str) -> dict:
    for _ in range(400):
        v = view(net)
        if v["state"] == state:
            return v
        time.sleep(0.05)
    raise AssertionError(f"never {state}: {view(net)}")


def start(net) -> dict:
    net.listener.open_pair_window()
    st, js, _, _ = call(net.app, "POST", JOIN, {"host": net.host})
    assert st == 200 and js["job"] == "Joining a computer", js
    return until(net, "code")


def approve(net, *, answer=True) -> dict:
    """The person at A: approve the guest of the session with the code A shows; {joined}."""
    out: dict = {}

    def host():
        for _ in range(200):
            if net.listener.guest_codes:
                break
            time.sleep(0.05)
        kid, code = next(iter(net.listener.guest_codes.items()))
        for _ in range(100):  # the entry reaches the relay when the guest is done
            try:
                out["joined"] = pairing.approve(net.vault, net.folder, kid, code)["joined_code"]
                return
            except VaultError:
                time.sleep(0.05)

    t = threading.Thread(target=host, name="host", daemon=True)
    t.start()
    t.join(30)
    return out


# ---- look --------------------------------------------------------------------------------------


def test_look_turns_discovery_on_says_so_and_answers_short_ids_and_addresses_only(net, monkeypatch):
    found = [("192.168.1.20", 47616, "device-1a2b3c4d")]
    monkeypatch.setattr(discover, "find_pair_windows", lambda port, **kw: found)
    assert srv.settings().discover is False
    st, js, raw, _ = call(net.app, "POST", LOOK, {})
    assert st == 200 and js == {
        "discover_turned_on": True,
        "found": [{"label": "device-1a2b3c4d", "host": "192.168.1.20:47616"}],
    }
    assert srv.settings().discover is True and taint.config()["sync"]["lan"]["discover"] is True
    assert call(net.app, "POST", LOOK, {})[1]["discover_turned_on"] is False  # already on


def test_look_and_join_are_refused_under_local_model_only_and_send_nothing(net, monkeypatch):
    monkeypatch.setattr("keepfold.taint.local_model_only", lambda cfg=None: True)
    monkeypatch.setattr(discover, "find_pair_windows", mock.Mock(side_effect=AssertionError))
    st, js, _, _ = call(net.app, "POST", LOOK, {})
    assert st == 400 and "Local model only" in js["error"]
    st, js, _, _ = call(net.app, "POST", JOIN, {"host": net.host})
    assert st == 400 and "Local model only" in js["error"]
    assert srv.settings().discover is False and not net.listener.guest_codes


def test_an_empty_window_list_is_an_empty_answer(net, monkeypatch):
    monkeypatch.setattr(discover, "find_pair_windows", lambda port, **kw: [])
    assert call(net.app, "POST", LOOK, {})[1]["found"] == []


def test_a_computer_already_on_the_list_neither_looks_nor_joins(app, world):
    set_up(world)
    with world["a"].on():
        st, js, _, _ = call(app, "POST", LOOK, {})
        assert st == 400 and "already on your list" in js["error"]
        st, js, _, _ = call(app, "POST", JOIN, {"host": "127.0.0.1:1"})
    assert st == 400 and "already on your list" in js["error"]


def test_a_join_is_never_restored_over_notes(app, monkeypatch):
    """The app's own notes folder has files in it: refused before anything is asked of A."""
    monkeypatch.setattr(joining, "ask", mock.Mock(side_effect=AssertionError))
    st, js, _, _ = call(app, "POST", JOIN, {"host": "127.0.0.1:1"})
    assert st == 400 and "never restored over" in js["error"]


def test_join_needs_an_address(net):
    for body in ({}, {"host": 5}, {"host": "not an address!"}):
        assert call(net.app, "POST", JOIN, body)[0] == 400


# ---- join --------------------------------------------------------------------------------------


def test_the_join_shows_both_codes_counts_a_wrong_one_and_restores_into_the_app_folder(net):
    shown = start(net)
    kid = next(iter(net.listener.guest_codes))
    # the session code on this screen is the one A shows; A is named by its short ID, never a key
    assert shown["code"] == net.listener.guest_codes[kid] and len(shown["code"]) == 6
    assert shown["host_name"] == dk.label(net.listener.me) and shown["short"] == dk.short_kid(kid)
    assert shown["tries_left"] == pairing.MAX_TRIES
    assert call(net.app, "POST", CODE, {"code": "123456"})[0] == 400  # not approved yet
    joined = approve(net)["joined"]
    until(net, "approved")
    st, js, _, _ = call(net.app, "POST", CODE, {"code": other(joined)})
    assert st == 400 and "4 tries left" in js["error"] and view(net)["tries_left"] == 4
    assert not net.dest.exists()
    assert call(net.app, "POST", CODE, {"code": joined})[0] == 200
    job = wait_job(net.app)
    assert job["error"] is None and job["result"]["name"] == dk.label(net.listener.me)
    assert view(net)["state"] == "joined"
    assert [d["kid"] for d in dk.devices(Vault(net.dest))] == [
        d["kid"] for d in dk.devices(net.vault)
    ]
    assert net.app.root == net.dest.resolve()
    assert taint.config()["vault"] == str(net.dest)


def test_wrong_joined_codes_run_out_and_a_later_right_one_changes_nothing(net):
    start(net)
    joined = approve(net)["joined"]
    until(net, "approved")
    for left in range(pairing.MAX_TRIES - 1, 0, -1):
        assert call(net.app, "POST", CODE, {"code": other(joined)})[0] == 400
        assert view(net)["tries_left"] == left
    st, js, _, _ = call(net.app, "POST", CODE, {"code": other(joined)})
    assert st == 400 and "did not join" in js["error"]
    job = wait_job(net.app)
    assert "did not join" in job["error"] and view(net)["state"] == "failed"
    assert call(net.app, "POST", CODE, {"code": joined})[0] == 400  # the join is over
    assert not net.dest.exists()


def test_it_never_joins_when_the_joined_code_is_not_typed_in_time(net, monkeypatch):
    monkeypatch.setattr(joining, "JOINED_WAIT", 0.5)
    start(net)
    approve(net)
    job = wait_job(net.app)
    assert "did not join" in job["error"] and view(net)["state"] == "failed"
    assert not net.dest.exists()


def test_it_never_joins_when_the_first_computer_does_not_approve(net, monkeypatch):
    monkeypatch.setattr(joining, "LOOKS", 3)
    start(net)  # nobody approves
    job = wait_job(net.app)
    assert "has not approved" in job["error"] and view(net)["state"] == "failed"
    assert not net.dest.exists()


def test_cancel_ends_the_wait_without_a_join(net):
    start(net)
    assert call(net.app, "POST", "/api/job/cancel", {})[0] == 200
    job = wait_job(net.app)
    assert job["error"] and view(net)["state"] == "failed" and not net.dest.exists()


def test_a_closed_window_is_told_in_plain_words(net):
    st, js, _, _ = call(net.app, "POST", JOIN, {"host": net.host})  # no window open
    assert st == 200
    job = wait_job(net.app)
    assert "closed the connection" in job["error"] and view(net)["state"] == "failed"


def test_the_state_is_none_before_any_join_and_no_code_is_taken(net):
    assert view(net) == {"state": "none"}
    assert call(net.app, "POST", CODE, {"code": "123456"})[0] == 400


# ---- the switch for looking on the network -----------------------------------------------------


def test_the_discover_switch_turns_looking_off_and_on_without_editing_config(app, world):
    set_up(world)
    with world["a"].on():
        assert call(app, "POST", "/api/devices/lan/discover", {"on": "yes"})[0] == 400
        assert call(app, "POST", "/api/devices/lan/discover", {"on": True})[1] == {"ok": True}
        assert call(app, "GET", "/api/devices")[1]["ways"]["lan"]["discover"] is True
        assert call(app, "POST", "/api/devices/lan/discover", {"on": False})[0] == 200
        assert call(app, "GET", "/api/devices")[1]["ways"]["lan"]["discover"] is False
        assert srv.settings().discover is False


def test_the_discover_switch_needs_a_notes_folder_to_be_on(net):
    assert call(net.app, "POST", "/api/devices/lan/discover", {"on": True})[0] == 400


def test_an_unexpected_error_shows_its_type_only_and_is_logged(net, monkeypatch, capsys):
    secret = "C:\\Users\\someone\\private\\stage"

    def boom(*a, **k):
        raise PermissionError(13, "Access is denied", secret)

    monkeypatch.setattr(joining, "ask", boom)
    call(net.app, "POST", JOIN, {"host": net.host})
    job = wait_job(net.app)
    assert "PermissionError" in job["error"] and secret not in job["error"]
    assert secret not in view(net)["error"] and view(net)["state"] == "failed"
    assert "PermissionError" in capsys.readouterr().err  # the server side keeps the cause
