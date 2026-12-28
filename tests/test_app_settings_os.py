"""O10: the Routines and Devices routes of Settings (app/routes/routines.py, devices.py). A real
server on a temp vault; devices are temp homes with the file credential store, as in
test_sync_pair. Nothing real runs or leaves the machine."""

import json

import pytest
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault
from test_devicekeys import Device

from keepfold import devicekeys as dk
from keepfold import routines, taint
from keepfold.sync import pairing, relay
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ROUTES = (
    ("GET", "/api/routines"),
    ("POST", "/api/routines/set"),
    ("POST", "/api/routines/test"),
    ("GET", "/api/devices"),
    ("POST", "/api/devices/pair"),
    ("POST", "/api/devices/approve"),
    ("POST", "/api/devices/revoke"),
    ("POST", "/api/devices/sync-now"),
    ("POST", "/api/devices/lan"),
    ("POST", "/api/devices/lan/overlay"),
    ("POST", "/api/devices/lan/pair-window"),
    ("POST", "/api/devices/usb/setup"),
)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_route_needs_the_app_key(app, method, path):
    body = {} if method == "POST" else None
    assert call(app, method, path, body, token=False)[0] == 401
    assert call(app, method, path, body, token="wrong")[0] == 401


# ---- routines ----------------------------------------------------------------------------------


def rows(app):
    return {r["id"]: r for r in call(app, "GET", "/api/routines")[1]["routines"]}


def test_the_list_shows_each_rule_with_its_next_run_and_a_switch_persists(app, vault):
    got = rows(app)
    assert set(got) == {"weekly-review", "night", "backup", "heartbeat", "reminders"}
    assert got["night"]["trigger"] == "daily 02:00" and got["night"]["on"] is True
    assert got["night"]["next"] and got["night"]["ran"] is None
    st, js, _, _ = call(app, "POST", "/api/routines/set", {"id": "night", "on": False})
    assert st == 200 and {r["id"]: r["on"] for r in js["routines"]}["night"] is False
    assert rows(app)["night"]["next"] is None  # an off rule has no next run
    saved = json.loads((vault / ".keepfold" / "routines.json").read_text("utf-8"))
    assert [r["on"] for r in saved["rules"] if r["id"] == "night"] == [False]
    assert call(app, "POST", "/api/routines/set", {"id": "night", "on": True})[0] == 200
    assert rows(app)["night"]["on"] is True


def test_a_bad_switch_is_refused_and_changes_nothing(app, vault):
    for body in ({"id": "nope", "on": True}, {"id": "night"}, {"id": "night", "on": "yes"}):
        assert call(app, "POST", "/api/routines/set", body)[0] == 400, body
    assert not (vault / ".keepfold" / "routines.json").exists()


def test_the_next_run_follows_the_trigger(app, vault):
    routines.save(
        Vault(vault),
        [
            {"id": "a", "trigger": "every 10m", "action": "check", "on": True},
            {"id": "b", "trigger": "quiet 30m", "action": "check", "on": True},
            {"id": "c", "trigger": "weekly mon 08:00", "action": "check", "on": True},
        ],
    )
    got = rows(app)
    assert got["a"]["next"] and got["c"]["next"] and got["b"]["next"] is None


def test_test_runs_the_action_once_now_and_a_failure_names_no_text(app, monkeypatch):
    st, js, _, _ = call(app, "POST", "/api/routines/test", {"id": "heartbeat"})
    assert (st, js["ok"]) == (200, True) and isinstance(js["counts"], dict)
    assert call(app, "POST", "/api/routines/test", {"id": "nope"})[0] == 400

    def boom(app, rule):
        raise RuntimeError("SECRET page text")

    monkeypatch.setitem(routines._BUILTIN, "check", boom)
    st, js, raw, _ = call(app, "POST", "/api/routines/test", {"id": "heartbeat"})
    assert (
        st == 200 and js["ok"] is False and b"SECRET" not in raw and "RuntimeError" in js["error"]
    )


# ---- devices -----------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, vault):
    """A is this app's device (the vault's first); B asks to join through a relay folder."""
    a, b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    return {"a": a, "b": b, "relay": tmp_path / "relay", "vault": vault}


def set_up(w):
    with w["a"].on():
        pairing.setup(Vault(w["vault"]), w["relay"], "Laptop")
        taint.write_config(lambda cfg: {"sync": {"folder": str(w["relay"])}})


def test_a_vault_with_no_devices_is_not_enrolled_and_a_get_makes_no_keys(app):
    js = call(app, "GET", "/api/devices")[1]
    assert js["enrolled"] is False and js["devices"] == [] and js["folder"] is None


def test_a_long_host_name_still_pairs(app, world, monkeypatch):
    """A Mac's host name can be longer than a device name (64): it is cut, not refused."""
    set_up(world)
    monkeypatch.setattr("platform.node", lambda: "runner-" + "x" * 80 + ".local")
    with world["b"].on():
        st, asked, _, _ = call(app, "POST", "/api/devices/pair", {"folder": str(world["relay"])})
    assert st == 200 and asked["waiting"] is True and "code" not in asked, asked


def pair_and_answer(app, world) -> tuple[str, str]:
    """B asks, A's waiting list answers it, B shows its code: (B's kid, the code)."""
    with world["b"].on():
        st, asked, _, _ = call(app, "POST", "/api/devices/pair", {"folder": str(world["relay"])})
        assert st == 200 and asked["waiting"] is True and "code" not in asked
        kid_b = dk.my_kid()
        folder = {"folder": str(world["relay"])}
        assert call(app, "POST", "/api/devices/pair/code", folder)[1].get("waiting") is True
    with world["a"].on():
        (w,) = call(app, "GET", "/api/devices")[1]["waiting"]
        assert w["ready"] is False and w["v"] == 2 and len(w["ref"]) == 64
        assert call(app, "POST", "/api/devices/challenge", {"kid": kid_b})[0] == 200
        assert call(app, "POST", "/api/devices/challenge", {"kid": kid_b})[0] == 200  # a reload
    with world["b"].on():
        st, shown, _, _ = call(app, "POST", "/api/devices/pair/code", folder)
        assert st == 200 and len(shown["code"]) == 6 and "waiting" not in shown
        assert call(app, "POST", "/api/devices/pair/code", folder)[1]["code"] == shown["code"]
    with world["a"].on():
        assert call(app, "GET", "/api/devices")[1]["waiting"][0]["ready"] is True
    return kid_b, shown["code"]


def test_pair_approve_list_and_revoke(app, world):
    set_up(world)
    with world["a"].on():
        kid_a = dk.my_kid()
    kid_b, code = pair_and_answer(app, world)
    with world["b"].on():
        # the new computer sees the approver by its list label: the name stays on that device
        assert call(app, "POST", "/api/devices/pair/code", {"folder": str(world["relay"])})[1][
            "approver"
        ] == dk.label(kid_a)
    with world["a"].on():
        js = call(app, "GET", "/api/devices")[1]
        assert js["enrolled"] and [d["name"] for d in js["devices"]] == ["Laptop"]
        assert js["devices"][0]["this_device"] and [w["kid"] for w in js["waiting"]] == [kid_b]
        wrong = "000000" if code != "000000" else "111111"
        st, err, _, _ = call(app, "POST", "/api/devices/approve", {"kid": kid_b, "code": wrong})
        assert st == 400 and err["error"]  # a wrong code adds nothing and spends the attempt
        assert len(call(app, "GET", "/api/devices")[1]["devices"]) == 1
        st, err, _, _ = call(app, "POST", "/api/devices/approve", {"kid": kid_b, "code": code})
        assert st == 400 and "Start again" in err["error"]
    kid_b, code = pair_and_answer(app, world)  # both start again
    with world["a"].on():
        st, ok, _, _ = call(app, "POST", "/api/devices/approve", {"kid": kid_b, "code": code})
        assert (st, ok["name"]) == (200, relay_name(world, kid_b))
        js = call(app, "GET", "/api/devices")[1]
        assert [d["name"] for d in js["devices"]] == ["Laptop", relay_name(world, kid_b)]
        assert js["waiting"] == [] and all(d["revoked_at"] is None for d in js["devices"])
        st, js, _, _ = call(app, "POST", "/api/devices/revoke", {"kid": kid_b})
        assert st == 200
        after = call(app, "GET", "/api/devices")[1]["devices"]
        assert [d["revoked_at"] is not None for d in after] == [False, True]
        assert call(app, "POST", "/api/devices/revoke", {"kid": 7})[0] == 400
        assert call(app, "POST", "/api/devices/challenge", {"kid": 7})[0] == 400


def relay_name(w, kid):
    with w["a"].on():
        return next(d["name"] for d in dk.devices(Vault(w["vault"])) if d["kid"] == kid)


def test_pair_needs_a_folder_with_a_device_list_and_writes_nothing_otherwise(app, world):
    with world["b"].on():
        assert call(app, "POST", "/api/devices/pair", {"folder": ""})[0] == 400
        st, js, _, _ = call(app, "POST", "/api/devices/pair", {"folder": str(world["relay"])})
        assert st == 400 and "device list" in js["error"]
    assert not relay.pending_kids(world["relay"])


def test_pair_refuses_a_relay_folder_inside_the_vault(app, world):
    set_up(world)
    with world["b"].on():
        st, err, _, _ = call(
            app, "POST", "/api/devices/pair", {"folder": str(world["vault"] / "relay")}
        )
    assert st == 400, err


def test_the_approval_shows_the_other_devices_short_id_and_a_hostile_name_stays_data(
    app, world, monkeypatch
):
    """The owner compares the ID on both screens; a hostile host name never reaches the screen."""
    set_up(world)
    hostile = "<img src=x onerror=alert(1)>"
    monkeypatch.setattr("platform.node", lambda: hostile)
    with world["b"].on():
        st, asked, _, _ = call(app, "POST", "/api/devices/pair", {"folder": str(world["relay"])})
        kid_b = dk.my_kid()
    assert st == 200 and asked["short"] == dk.short_kid(kid_b) == f"{kid_b[:4]}-{kid_b[-4:]}"
    with world["a"].on():
        (w,) = call(app, "GET", "/api/devices")[1]["waiting"]
    assert w["short"] == asked["short"] and w["kid"] == kid_b
    assert w["name"] == dk.label(kid_b) and "<" not in json.dumps(
        w
    )  # the relay carries a hash label, never the sent name
