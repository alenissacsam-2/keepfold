# ruff: noqa: E501, F811
"""P6: Settings > Devices, "How your computers meet", in a real headless Chrome or Edge against the real routes. Each new id is pinned by name:
dv-ways (the panel, its rows in order, Sync now), dv-lan (the switch, off by default, its confirm and its listener), dv-lan-overlay (the tick box,
disabled while the switch is off), dv-usb (Use a drive), dv-folder-row (moved here, with the sync tool's badge), dv-git (the host only, or the command),
dv-last (the last round) and dv-window (the pairing window with this computer's short ID)."""

import json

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
)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_settings_routines_devices import world  # noqa: F401  (a fixture)

from keepfold import devicekeys as dk
from keepfold import taint
from keepfold.sync.lan import server

pytestmark = pytest.mark.usefixtures("home", "fakes")

PAGE = "#settings/devices"
ROWS = "[...document.querySelectorAll('#dv-ways .kr-row')].map((r) => r.id)"
SWITCH = "#dv-lan [role=switch]"
BOX = "#dv-lan-overlay [role=checkbox]"


def CHECKED(sel):
    return f"document.querySelector({json.dumps(sel)}).getAttribute('aria-checked')"


def OFF(sel):
    return f"(() => {{ const e = document.querySelector({json.dumps(sel)}); return e.disabled || e.hasAttribute('data-disabled') || e.getAttribute('aria-disabled') === 'true'; }})()"


OVERLAY_SAVED = "(() => { const c = window.__calls; const i = c.lastIndexOf('POST /api/devices/lan/overlay'); return i >= 0 && c.slice(i).includes('GET /api/devices'); })()"


# The box flips at once (before its POST lands), so "saved" means a GET /api/devices after the last POST to discover.
DISCOVER_SAVED = "(() => { const c = window.__calls; const i = c.lastIndexOf('POST /api/devices/lan/discover'); return i >= 0 && c.slice(i).includes('GET /api/devices'); })()"


def STATE(row):
    return f"document.querySelector('#{row} .k-state').textContent"


@pytest.fixture
def listener(monkeypatch):
    """A listener takes any free port, not 47616, and never outlives the test."""
    monkeypatch.setattr(server, "DEFAULT_PORT", 0)
    yield
    server.stop()


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_ways_panel_lists_every_way_off_and_a_drive_and_a_round_work(tmp_path, url, world):
    stick = tmp_path / "stick"
    stick.mkdir()
    with world["a"].on():
        out = run_page(
            tmp_path,
            url + PAGE,
            [
                READY,
                until("!!document.querySelector('#dv-ways')", 8000),
                ev("document.querySelector('#dv-ways h2').textContent"),
                ev(ROWS),
                ev(CHECKED(SWITCH)),
                ev(OFF(BOX)),
                ev(STATE("dv-lan")),
                ev("document.querySelector('#dv-window').textContent"),
                ev(STATE("dv-usb")),
                ev("document.querySelector('#dv-git .kr-detail').textContent"),
                ev(STATE("dv-git")),
                ev("document.querySelector('#dv-folder-row .kr-detail').textContent"),
                ev("document.querySelector('#dv-last').textContent"),
                click("#dv-usb-use"),
                until("!!document.querySelector('#dv-usb-path')"),
                press("#dv-usb-form", "Use this drive"),
                wt("document.querySelector('#dv-usb-e').textContent.length > 0"),
                typ("#dv-usb-path", str(stick)),
                press("#dv-usb-form", "Use this drive"),
                until(f"({TOASTS}).some((x) => x.endsWith('as a sync drive.'))", 15000),
                until(
                    "document.querySelector('#dv-usb .k-state')?.textContent === 'Not plugged in'",
                    8000,
                ),
                ev("!document.querySelector('#dv-usb .k-btn')"),
                click("#dv-sync-now"),
                until(
                    "document.querySelector('#dv-last').textContent.startsWith('Last sync')", 20000
                ),
            ],
            init=[STUB],
        )
    clean(out)
    v = out["vals"]
    assert v[2] == "How your computers meet"
    assert v[3] == [
        "dv-lan",
        "dv-lan-overlay",
        "dv-lan-discover",
        "dv-usb",
        "dv-folder-row",
        "dv-git",
    ]
    assert (
        v[4] == "false" and v[5] is True
    )  # the switch is off and the tick box cannot be used until it is on
    assert v[6] == "Off" and "Turn on Same network above" in v[7]
    assert (
        v[8] == "Not set up"
        and "keepfold sync git setup <remote>" in v[9]
        and v[10] == "Not set up"
    )
    assert "public keys and encrypted files only" in v[11] and v[12] == "No sync yet"
    assert (stick / "Keepfold Sync" / "keepfold-relay.json").is_file()
    assert v[16] is True  # set up and not plugged in: no button left to press


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_same_network_switch_confirms_listens_and_opens_a_pairing_window(
    tmp_path, url, world, listener
):
    with world["a"].on():
        out = run_page(
            tmp_path,
            url + PAGE,
            [
                READY,
                until("!!document.querySelector('#dv-lan')", 8000),
                click(SWITCH),
                until(DIALOG_OPEN),
                ev("document.querySelector('.dialog').textContent"),
                click("#confirm-ok"),
                until(
                    f"{CHECKED(SWITCH)} === 'true' && document.querySelector('#dv-lan .k-state').textContent === 'Listening'",
                    15000,
                ),
                until("document.activeElement?.getAttribute('role') === 'switch'", 5000),
                ev(OFF(BOX)),
                click(BOX),
                until(f"{CHECKED(BOX)} === 'true'", 10000),
                wt(
                    OVERLAY_SAVED
                ),  # the listener restarts to read the tick box: the window opens on the new one
                press("#dv-window", "Open a pairing window"),
                until("!!document.querySelector('#dv-window .dv-id')", 10000),
                ev("document.querySelector('#dv-window .dv-id').textContent"),
                ev("document.querySelector('#dv-window').textContent"),
                click(SWITCH),
                until(f"{CHECKED(SWITCH)} === 'false'", 10000),
                until(OFF(BOX), 10000),
            ],
            init=[STUB],
        )
        mine = dk.label(dk.my_kid())
    clean(out)
    v = out["vals"]
    assert "Private networks only" in v[3] and "Windows or macOS will ask once" in v[3]
    assert v[5] is True  # focus is back on the switch after the dialog
    assert v[6] is False  # the tick box works while the switch is on
    assert v[9] == mine and "stays open" in v[10]
    assert (
        v[12] is True and server.current() is None
    )  # off again: the tick box is disabled and the listener stopped


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_git_remote_shows_its_host_only_and_a_syncthing_folder_its_badge(tmp_path, url, world):
    with world["a"].on():
        (world["relay"] / ".stfolder").mkdir()
        taint.write_config(
            lambda cfg: {
                "sync": {
                    **cfg["sync"],
                    "git": {
                        "remote": "https://alice:tok3n@github.com/private-owner/secret-repo.git"
                    },
                }
            }
        )
        out = run_page(
            tmp_path,
            url + PAGE,
            [
                READY,
                until("!!document.querySelector('#dv-git')", 8000),
                ev("document.querySelector('#dv-git').textContent"),
                ev(STATE("dv-git")),
                ev("document.querySelector('#dv-folder-row .dv-kind')?.textContent"),
                ev("document.querySelector('#dv-folder-row .kr-detail').textContent"),
                ev("document.querySelector('main').textContent"),
            ],
            init=[STUB],
        )
    clean(out)
    git, state, badge, folder, page = out["vals"][-5:]
    assert "github.com" in git and state == "Set up"
    assert not any(x in page for x in ("alice", "tok3n", "private-owner", "secret-repo"))
    assert badge == "Syncthing" and "Syncthing carries this folder" in folder


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_discover_tick_box_turns_looking_off_and_on_while_the_switch_is_off(
    tmp_path, url, world
):
    """dv-lan-discover: its own tick box under Same network, usable without the listener, saved in config.yaml."""
    box = "#dv-lan-discover [role=checkbox]"
    with world["a"].on():
        out = run_page(
            tmp_path,
            url + PAGE,
            [
                READY,
                until("!!document.querySelector('#dv-lan-discover')", 8000),
                ev(CHECKED(box)),
                ev(OFF(box)),
                ev("document.querySelector('#dv-lan-discover').textContent"),
                click(box),
                until(f"{CHECKED(box)} === 'true'", 10000),
                until(DISCOVER_SAVED, 10000),
                click(box),
                until(f"{CHECKED(box)} === 'false'", 10000),
                until(
                    f"window.__calls.filter((x) => x === 'POST /api/devices/lan/discover').length === 2 && {DISCOVER_SAVED}",
                    10000,
                ),
            ],
            init=[STUB],
        )
        on_after_off = server.settings().discover
    clean(out)
    v = out["vals"]
    assert v[2] == "false" and v[3] is False  # off by default, and not tied to the listener switch
    assert "Look for my other computers on this network" in v[4]
    assert on_after_off is False
