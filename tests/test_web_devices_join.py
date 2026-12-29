# ruff: noqa: E501, F811
"""Settings > Devices > Add this computer > On this network, in a real headless Chrome or Edge, the join routes stubbed (the routes have their own
tests in test_app_devices_join.py): dv-look (the Look button, its empty answer, the note that it turned looking on), dv-found-0 (a computer by
its short ID, its Join button and the error under its row), dv-join-net (the session code to compare, focus on the panel, the joined-code field
that takes focus, a wrong code under the field, the toast on success) and polling that stops once the join is over."""

import json

import pytest
from _web_browse_helpers import clean, press, run, typ, wt
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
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
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_devicekeys import Device
from test_web_settings_routines_devices import welcomed

pytestmark = pytest.mark.usefixtures("home", "fakes")

PAGE = "#settings/devices"
NET = "#dv-join-how [data-id=net]"
ASK = "/api/devices/lan/join"
FOUND = {
    "found": [{"label": "device-1a2b3c4d", "host": "192.168.1.20:47616"}],
    "discover_turned_on": False,
}
VIEW = {
    "state": "code",
    "code": "123456",
    "short": "ab12-cd34",
    "host_name": "device-1a2b3c4d",
    "tries_left": 5,
    "error": "",
    "running": True,
}
REFUSED = "That computer closed the connection."


def stub(path: str, value) -> dict:
    return run(
        f"window.__stub[{json.dumps(path)}] = {value if isinstance(value, str) else json.dumps(value)};"
    )


def polls() -> str:
    return f"window.__calls.filter((c) => c === 'GET {ASK}').length"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_network_tab_looks_lists_joins_compares_the_code_and_types_the_joined_code(
    tmp_path, url
):
    me = welcomed(Device(tmp_path / "homeB"))
    with me.on():
        out = run_page(
            tmp_path,
            url + PAGE,
            [
                READY,
                wt("!!document.querySelector('#dv-join-how')", 8000),
                stub(
                    ASK,
                    '(o) => o && o.method === "POST" ? {job: "Joining a computer", seq: 1} : (window.__join || {state: "none"})',
                ),
                click(NET),
                wt("!!document.querySelector('#dv-look')", 5000),
                ev("document.querySelector('#dv-look').textContent"),
                # nothing found, and Look turned looking on
                stub("/api/devices/lan/look", {"found": [], "discover_turned_on": True}),
                click("#dv-look"),
                wt(
                    "document.querySelector('#dv-join-net').textContent.includes('No computer here has a pairing window open')",
                    5000,
                ),
                ev("document.querySelector('#dv-join-net').textContent"),
                # one found: its short ID and address, then a refusal under its row
                stub("/api/devices/lan/look", FOUND),
                click("#dv-look"),
                wt("!!document.querySelector('#dv-found-0')", 5000),
                ev("document.querySelector('#dv-found-0').textContent"),
                ev("document.querySelector('#dv-found-0 button').getAttribute('aria-label')"),
                stub(
                    ASK,
                    '(o) => o && o.method === "POST" ? {status: 400, json: {error: '
                    + json.dumps(REFUSED)
                    + '}} : {state: "none"}',
                ),
                click("#dv-found-0 button"),
                wt("document.querySelector('#dv-found-e-0').textContent.length > 0", 5000),
                ev("document.querySelector('#dv-found-e-0').getAttribute('role')"),
                ev("document.querySelector('#dv-found-e-0').textContent"),
                # the join starts: the session code to compare, and the panel holds the focus
                run(f"window.__join = {json.dumps(VIEW)};"),
                stub(
                    ASK,
                    '(o) => o && o.method === "POST" ? {job: "Joining a computer", seq: 1} : (window.__join || {state: "none"})',
                ),
                click("#dv-found-0 button"),
                wt("!!document.querySelector('#dv-join-net .dv-code')", 8000),
                ev("document.querySelector('#dv-join-net .dv-code').textContent"),
                ev("document.querySelector('#dv-join-net .dv-code').getAttribute('aria-label')"),
                ev("document.querySelector('#dv-join-net').textContent"),
                wt(
                    "document.activeElement && document.activeElement.id === 'dv-join-net'", 3000
                ),  # the panel takes focus a frame after it appears
                ev("document.activeElement && document.activeElement.id"),
                ev("!document.querySelector('#dv-joined')"),
                # the first computer approved: the joined-code field appears and takes focus
                run("window.__join = {...window.__join, state: 'approved'};"),
                wt("!!document.querySelector('#dv-joined')", 8000),
                wt("document.activeElement && document.activeElement.id === 'dv-joined'", 3000),
                ev("document.querySelector('#dv-joined').getAttribute('inputmode')"),
                # a wrong code is said under the field, and the field is marked
                stub(
                    "/api/devices/lan/join/code",
                    {
                        "status": 400,
                        "json": {
                            "error": "That is not the code on the first computer. 4 tries left."
                        },
                    },
                ),
                typ("#dv-joined", "111111"),
                press("#dv-join-net form", "Finish joining"),
                wt(
                    "document.querySelector('#dv-joined-e').textContent.includes('4 tries left')",
                    5000,
                ),
                ev(
                    "document.querySelector('#dv-joined-e').getAttribute('role') + ' ' + document.querySelector('#dv-joined').getAttribute('aria-invalid')"
                ),
                # the right one: the join ends, one toast, and the page stops asking
                stub("/api/devices/lan/join/code", {"ok": True}),
                run("window.__join = {...window.__join, state: 'joined'};"),
                typ("#dv-joined", "222222"),
                press("#dv-join-net form", "Finish joining"),
                wt(f"({TOASTS}).some((x) => x === 'Joined device-1a2b3c4d')", 8000),
                ev(polls()),
                wait(3600),
                ev(f"{polls()}"),
            ],
            init=[STUB],
        )
    clean(out)
    v = out["vals"]
    assert v[1] == "Look for computers"
    assert "No computer here has a pairing window open" in v[2] and "Open a pairing window" in v[2]
    assert (
        "device-1a2b3c4d" in v[3]
        and "192.168.1.20:47616" in v[3]
        and v[4] == "Join device-1a2b3c4d"
    )
    assert v[5] == "alert" and v[6] == REFUSED
    assert v[7] == "123456" and v[8] == "1 2 3 4 5 6"
    assert "ab12-cd34" in v[9] and "Type this code only on device-1a2b3c4d" in v[9]
    assert (
        v[10] == "dv-join-net" and v[11] is True
    )  # the focus is on the panel; no joined-code field yet
    assert v[12] == "numeric" and v[13] == "alert true"
    assert v[14] == v[15]  # polling stopped with the join: no further look at the route
