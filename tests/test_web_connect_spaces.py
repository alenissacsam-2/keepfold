# ruff: noqa: E501, F811
"""Connect > Advanced > Spaces in the real browser: which spaces each AI app may read, saved at once as the
whole set, folder rules added and removed, a failed save put back, hostile names drawn as text, the phone width.
The server half is tests/test_spaces.py."""

import json
import os
from pathlib import Path

import pytest
from _web_connect_helpers import DEFAULTS, connect_payload, cpage
from _web_egress_helpers import axe_both, clean, setup
from _web_shell_helpers import TOASTS, click, ev, key, live, url, wait  # noqa: F401  (fixtures)
from _web_status_helpers import fnstub, stub
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

ADV = click("#connect-advanced .st-more")
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3ccon-shots"))
NAMES = ["Family", "School", "Work"]
CFG = {
    "folders": [{"folder": "notes", "space": "Work"}],
    "apps": [{"match": "copilot", "spaces": ["Work"]}],
    "names": NAMES,
}
# the app's answer: what it was sent, with the names (so the page shows what the server stored)
ECHO = fnstub(
    "/api/spaces",
    "(o) => { const b = JSON.parse(o.body); window.__sp = [...(window.__sp || []), b]; return {spaces: {...b, names: "
    + json.dumps(NAMES)
    + "}}; }",
)
# a controlled field only listens to an input event after the native setter
SET = "window.__set = (sel, v) => { const i = document.querySelector(sel); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, v); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; }; 0"
BOXES = "[...document.querySelectorAll('#connect-spaces [role=checkbox]')].map((b) => [b.getAttribute('aria-label'), b.getAttribute('aria-checked')])"


def payload(cfg=CFG):
    return connect_payload(untrusted=[], spaces=cfg)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_spaces_sit_under_advanced_after_trusted_apps_and_every_box_posts_the_whole_set(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        payload(),
        [
            ADV,
            wait(300),
            ev(
                "[...document.querySelectorAll('#connect-advanced .st-panel h2')].map((h) => h.textContent)"
            ),
            ev(BOXES),
            ev("document.querySelector('#connect-spaces legend').textContent"),
            click("#connect-spaces [role=checkbox][aria-label='copilot may read School']"),
            wait(300),
            ev("[window.__sp.at(-1), !!document.querySelector('#connect-spaces .saved')]"),
            click("#connect-spaces [role=checkbox][aria-label='copilot may read Work']"),
            wait(300),
            click("#connect-spaces [role=checkbox][aria-label='copilot may read School']"),
            wait(300),
            ev("window.__sp.at(-1)"),
            ev("document.querySelector('#connect-spaces .st-note').textContent"),
        ],
        ECHO,
    )
    clean(out)
    heads, boxes, legend, first, last, note = (
        out["v"][0],
        dict(out["v"][1]),
        out["v"][2],
        out["v"][3],
        out["v"][4],
        out["v"][5],
    )
    assert heads.index("Spaces") == heads.index("Trusted apps") + 1
    assert boxes == {
        "copilot may read Family": "false",
        "copilot may read School": "false",
        "copilot may read Work": "true",
    }
    assert legend == "copilot"
    posted, saved = first
    assert (
        posted
        == {"folders": CFG["folders"], "apps": [{"match": "copilot", "spaces": ["Work", "School"]}]}
        and saved is True
    )
    assert last == {
        "folders": CFG["folders"],
        "apps": [],
    }  # none ticked: the app is not narrowed, so it is not listed
    assert note == "which pages each AI app may read"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_folder_rule_is_added_with_enter_or_the_button_and_removed(tmp_path, url):
    out = cpage(
        tmp_path,
        url,
        payload(),
        [
            ADV,
            wait(300),
            ev(
                "[...document.querySelectorAll('#connect-spaces .kr-row')].map((r) => r.textContent.replace('Remove', '').trim())"
            ),
            {"op": "eval", "js": SET, "skip": True},
            {**ev("window.__set('#sp-folder', 'people')"), "skip": True},
            ev("document.querySelector('#connect-spaces .k-btn[data-variant=primary]') === null"),
            {**ev("window.__set('#sp-space', 'Family')"), "skip": True},
            ev("document.querySelector('#connect-spaces .k-btn[data-variant=primary]') !== null"),
            click("#sp-space"),
            key("Enter", "Enter", 13),
            wait(300),
            ev(
                "[window.__sp.at(-1).folders, document.querySelector('#sp-folder').value, document.querySelector('#sp-space').value]"
            ),
            click("#connect-spaces .kr-row .k-btn[data-variant=ghost]"),
            wait(300),
            ev("window.__sp.at(-1).folders"),
        ],
        ECHO,
    )
    clean(out)
    rows, no_button, button, added, after = out["v"]
    assert rows[0] == "notes holds Work" and no_button is True and button is True
    assert added == [
        CFG["folders"] + [{"folder": "people", "space": "Family"}],
        "",
        "",
    ]  # the inputs clear
    assert after == [{"folder": "people", "space": "Family"}]  # the first rule is gone


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_save_puts_the_box_back_and_says_why(tmp_path, url):
    boom = {"status": 400, "json": {"error": "boom /api/spaces"}}
    out = cpage(
        tmp_path,
        url,
        payload(),
        [
            ADV,
            wait(300),
            {
                "op": "eval",
                "js": "window.__stub['/api/spaces'] = " + json.dumps(boom) + "; 0",
                "skip": True,
            },
            click("#connect-spaces [role=checkbox][aria-label='copilot may read School']"),
            wait(500),
            ev(
                "[document.querySelector(\"#connect-spaces [role=checkbox][aria-label='copilot may read School']\").getAttribute('aria-checked'), "
                + TOASTS
                + ", document.querySelectorAll('#connect-spaces .saved').length]"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == ["false", ["boom /api/spaces"], 0]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_hostile_space_or_folder_name_draws_text_and_nothing_live(tmp_path, url):
    bad = "<img src=x onerror=alert(1)> [[secret]]"
    cfg = {
        "folders": [{"folder": bad, "space": bad}],
        "apps": [{"match": bad, "spaces": [bad]}],
        "names": [bad],
    }
    out = cpage(
        tmp_path,
        url,
        payload(cfg),
        [
            ADV,
            wait(300),
            ev(
                "[document.querySelectorAll('#connect-spaces img, #connect-spaces a, #connect-spaces script').length, document.querySelector('#connect-spaces legend').textContent === "
                + json.dumps(bad)
                + "]"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == [0, True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_with_no_space_the_panel_says_how_to_make_one_and_a_server_without_spaces_draws_no_panel(
    tmp_path, url
):
    empty = {"folders": [], "apps": [], "names": []}
    out = cpage(
        tmp_path,
        url,
        payload(empty),
        [
            ADV,
            wait(300),
            ev("document.querySelector('#connect-spaces .pad:nth-of-type(2)').textContent"),
        ],
    )
    clean(out)
    assert out["v"][0] == "No space yet. Add a folder rule below to make one."
    out = cpage(
        tmp_path,
        url,
        connect_payload(untrusted=[]),
        [ADV, wait(300), ev("!!document.querySelector('#connect-spaces')")],
    )
    clean(out)
    assert out["v"][0] is False


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_spaces_panel_passes_the_accessibility_harness(tmp_path, url):
    init = setup(None, stub("/api/connect", payload()), *DEFAULTS)
    report = check_a11y(
        url + "#connect", tmp_path, ready_js="!!document.querySelector('#connect-apps')", init=init
    )
    assert report["problems"] == [], report["problems"]
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}, ADV, wait(400)]
    steps += (
        axe_both([wait(300)])
        + [{"op": "viewport", "w": 320, "h": 800}, wait(400)]
        + axe_both([wait(300)])
    )
    out = cpage(tmp_path, url, payload(), steps)
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert found and all(x == [] for x in found), found


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    for scheme, width, height in (
        ("light", 1440, 1500),
        ("dark", 1440, 1500),
        ("light", 430, 1800),
        ("dark", 430, 1800),
    ):
        out = cpage(
            tmp_path,
            url,
            payload(),
            [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": width, "h": height},
                ADV,
                wait(600),
                ev("document.querySelector('#connect-spaces').scrollIntoView(); 0"),
                wait(300),
                {"op": "shot", "path": str(SHOTS / f"spaces-{scheme}-{width}.png")},
            ],
            ECHO,
        )
        clean(out)
