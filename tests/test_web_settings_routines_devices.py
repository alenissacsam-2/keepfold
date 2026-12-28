# ruff: noqa: E501, F811
"""O10: Settings > Routines and Settings > Devices in a real headless Chrome or Edge, against the real app routes (no stubs). Routines: the
list, a switch that persists, Test. Devices: a fake second computer asks to join, this computer types its code (wrong, then right), the list
shows both with a last sync, and Revoke asks first. Screenshots (light and dark, 1600x1000 and 390 px) when KEEPFOLD_SHOTS is set."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _web_browse_helpers import clean, press, typ, wt
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    DIALOG_OPEN,
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    live,
    run_page,
    until,
    url,
    wait,
)
from sync_world import exchange
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_devicekeys import Device

from keepfold import devicekeys as dk
from keepfold import routines, taint
from keepfold.sync import pairing
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "fakes")
SHOTS = os.environ.get("KEEPFOLD_SHOTS")

SWITCH = "#rt-night [role=switch]"
NAMES = "[...document.querySelectorAll('#dv-list .kr-row:not(#dv-folder-row)')].map((r) => [r.querySelector('.kr-label').textContent, r.querySelector('.k-state').textContent, r.querySelector('.kr-detail').textContent])"


def welcomed(device: Device) -> Device:
    """The welcome guide would open over every page in a fresh home (test_web_skeleton.welcome_seen): this device's home has seen it."""
    from keepfold.app import desktop

    with device.on():
        desktop._merge_app(lambda a: {**a, "welcome_done": True})
    return device


def toast(text: str) -> str:
    return f"{TOASTS}.includes({json.dumps(text)})"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_routines_list_a_switch_that_persists_and_test_runs_one_once(tmp_path, url, live):
    out = run_page(
        tmp_path,
        url + "#settings/routines",
        [
            READY,
            until(f"!!document.querySelector({json.dumps(SWITCH)})", 8000),
            ev("document.querySelector('main h1').textContent"),
            ev(
                "[...document.querySelectorAll('#rt-list .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, r.querySelector('.kr-detail').textContent, (r.querySelector('.kr-v') || {}).textContent])"
            ),
            ev(f"document.querySelector({json.dumps(SWITCH)}).getAttribute('aria-checked')"),
            click(SWITCH),
            until(
                "document.querySelector('#rt-night .kr-v').textContent === 'Off'",
                8000,
            ),
            ev("document.querySelector('#rt-night .kr-v').textContent"),
            click("#rt-heartbeat .k-btn"),
            until(toast("Ran “Daily check”."), 15000),
        ],
        init=[STUB],
    )
    clean(out)
    _, _, h1, rows, before, _, after, _ = out["vals"]
    assert h1 == "Routines" and before == "true" and after == "Off"
    assert [r[0] for r in rows] == [
        "Weekly review",
        "Night passes",
        "Backup",
        "Daily check",
        "Reminders",
    ]
    assert (
        rows[1][1].startswith("Every day at 2:00")
        and rows[1][1].endswith("Not run yet.")
        and rows[1][2].startswith("Next ")
    )
    saved = json.loads((live.root / ".keepfold" / "routines.json").read_text("utf-8"))
    assert {r["id"]: r["on"] for r in saved["rules"]} == {
        "weekly-review": True,
        "night": False,
        "backup": True,
        "heartbeat": True,
        "reminders": True,
    }


@pytest.fixture
def world(tmp_path, live):
    """This app's computer (A, the vault's first device) and a second one (B) that asks to join through a relay folder."""
    w = {
        "a": welcomed(Device(tmp_path / "homeA")),
        "b": welcomed(Device(tmp_path / "homeB")),
        "relay": tmp_path / "relay",
        "vault": live.root,
    }
    with w["a"].on():
        pairing.setup(Vault(live.root), w["relay"], "Laptop")
        taint.write_config(lambda cfg: {"sync": {"folder": str(w["relay"])}})
    return w


def ask(w, name="Phone", device=None) -> dict:
    with (device or w["b"]).on():
        return pairing.request(w["relay"], name)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_second_computer_is_added_with_its_code_listed_and_revoked_after_a_confirm(
    tmp_path, url, world
):
    asked = ask(world)
    kid, field = asked["entry"]["kid"], f"#dv-code-{asked['entry']['kid']}"
    # the first computer has answered and the new one has shown its code (the page asks the same
    # request again on its own, and gets the same answer)
    code = exchange(
        world["a"], Vault(world["vault"]), world["relay"], world["b"], world["relay"], kid
    )
    shown = dk.label(
        kid
    )  # the list and relay carry device-<hash> labels; "Phone" stays on the phone
    with world["a"].on():
        out = run_page(
            tmp_path,
            url + "#settings/devices",
            [
                READY,
                until(f"!!document.querySelector({json.dumps(field)})", 8000),
                ev("document.querySelector('main h1').textContent"),
                ev(f"document.querySelector('label[for=\"dv-code-{kid}\"]').textContent"),
                ev(NAMES),
                typ(field, "12"),
                press("#dv-add", "Add this computer"),
                wt(f"document.querySelector('{field}-e').textContent.includes('6 digits')"),
                ev(f"document.querySelector({json.dumps(field)}).getAttribute('aria-invalid')"),
                typ(field, code),
                press("#dv-add", "Add this computer"),
                until(toast(f"Added {shown}."), 15000),
                until(
                    "document.querySelectorAll('#dv-list .kr-row:not(#dv-folder-row)').length === 2",
                    8000,
                ),
                ev(NAMES),
                click(f"#dv-{kid} .k-btn"),
                until(DIALOG_OPEN),
                ev("document.querySelector('.dialog-title').textContent"),
                click("#confirm-ok"),
                until(toast(f"Revoked {shown}."), 15000),
                until(
                    f"document.querySelector('#dv-{kid} .k-state').textContent === 'Revoked'", 8000
                ),
                ev(f"!document.querySelector('#dv-{kid} .k-btn')"),
            ],
            init=[STUB],
        )
        listed = dk.devices(Vault(world["vault"]))
    clean(out)
    h1, label, first, invalid, second, title, no_button = (
        out["vals"][i] for i in (2, 3, 4, 5, 8, 10, 13)
    )
    assert h1 == "Devices" and label == f"Code shown on {shown}"
    assert [r[:2] for r in first] == [["Laptop", "This computer"]]
    assert invalid == "true"
    assert [r[:2] for r in second[:2]] == [["Laptop", "This computer"], [shown, "Paired"]]
    assert title == f"Revoke {shown}?" and no_button is True
    assert [d["revoked_at"] is not None for d in listed] == [False, True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_new_computer_shows_a_code_that_the_first_one_accepts(tmp_path, url, live):
    """The app here is the NEW computer (no device list yet): it asks for the sync folder and shows the code; the first computer's approve takes it."""
    a, b = Device(tmp_path / "homeA"), welcomed(Device(tmp_path / "homeB"))
    folder, first = tmp_path / "relay", tmp_path / "vaultA"
    first.mkdir()
    with a.on():
        pairing.setup(Vault(first), folder, "Laptop")
        kid_a = dk.my_kid()
    with b.on():
        out = run_page(
            tmp_path,
            url + "#settings/devices",
            [
                READY,
                until("!!document.querySelector('#dv-folder')", 8000),
                ev("document.querySelector('main h1').textContent"),
                press("#dv-join", "Show code"),
                wt(
                    "document.querySelector('#dv-folder-e').textContent.length > 0"
                ),  # no folder typed: said under the field
                typ("#dv-folder", str(folder)),
                press("#dv-join", "Show code"),
                until("!!document.querySelector('#dv-shown')", 10000),
                ev("document.querySelector('#dv-shown').textContent"),
                ev("!!document.querySelector('#dv-shown .dv-code')"),
            ],
            init=[STUB],
        )
        kid = dk.my_kid()
    clean(out)
    text, has_code = out["vals"][-2:]
    assert "Waiting for" in text and dk.label(kid_a) in text and "keepfold devices join" in text
    assert has_code is False  # no code until the first computer has answered
    typed = exchange(a, Vault(first), folder, b, folder, kid)
    with a.on():
        assert pairing.approve(Vault(first), folder, kid, typed)["kid"] == kid


# ---- screenshots, for the owner (not run unless KEEPFOLD_SHOTS names a folder) ----


def _crowd(w, tmp_path):
    """Laptop (this), Phone (paired, has synced), Old tablet (revoked) and Tablet (waiting for its code)."""
    for name in ("Phone", "Old tablet"):
        dev = Device(tmp_path / f"home-{name}")
        asked = ask(w, name, dev)
        typed = exchange(
            w["a"], Vault(w["vault"]), w["relay"], dev, w["relay"], asked["entry"]["kid"]
        )
        with w["a"].on():
            pairing.approve(Vault(w["vault"]), w["relay"], asked["entry"]["kid"], typed)
        if name == "Old tablet":
            with w["a"].on():
                pairing.revoke(Vault(w["vault"]), w["relay"], asked["entry"]["kid"])
        else:
            (w["relay"] / asked["entry"]["kid"] / "acks.json").write_text("{}", "utf-8")
    ask(w, "Tablet", Device(tmp_path / "home-Tablet"))


def _rules_state(root: Path) -> None:
    now = datetime.now()
    state = {
        "night": {
            "since": (now - timedelta(days=3)).isoformat(),
            "ran": (now - timedelta(hours=9)).isoformat(),
            "ok": True,
        },
        "backup": {
            "since": (now - timedelta(days=3)).isoformat(),
            "ran": (now - timedelta(hours=2)).isoformat(),
            "ok": False,
        },
    }
    Vault(root).write_text(root / routines.STATE, json.dumps({"rules": state}) + "\n")


@pytest.mark.skipif(not SHOTS, reason="set KEEPFOLD_SHOTS=<folder> for screenshots")
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("page", ["routines", "devices"])
def test_screenshots_of_routines_and_devices(tmp_path, url, world, page):
    folder = Path(SHOTS)
    folder.mkdir(parents=True, exist_ok=True)
    _crowd(world, tmp_path)
    _rules_state(world["vault"])
    shots = []
    for scheme in ("light", "dark"):
        for w, h, tag in ((1600, 1000, "1600"), (390, 844, "390")):
            shots += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(1400),
                {"op": "shot", "path": str(folder / f"{page}-{scheme}-{tag}.png")},
            ]
    with world["a"].on():
        out = run_page(
            tmp_path,
            url + f"#settings/{page}",
            [READY, until("!!document.querySelector('.kr-row')", 10000), wait(800), *shots],
            init=[STUB],
        )
    clean(out)
