# ruff: noqa: E501, F811
"""What AI apps were told (X-ray) in the real browser: motion, a11y, axe, sources and shots.
Part 2 of 2; the shared setup is in _web_told_helpers.py."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    MOVING,
    click,
    ev,
    key,
    live,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, stub
from _web_told_helpers import (  # noqa: F401  (fixtures)
    CALL,
    CLAUDE,
    COMPARED,
    DRY,
    EMPTY_VIEW,
    ENGINES,
    FULL,
    LINE,
    MYSTERY,
    ONE,
    PINNED_VIEW,
    READY_X,
    TRACED,
    VIEW,
    _three_hours_ago_at_the_test,
    clean,
    page,
    setup,
    typ,
)
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3btold-shots"))


SLOW = "() => new Promise((r) => setTimeout(() => r(%s), 500))"


# ---- motion: the result unfolds; under reduced motion nothing animates ----

ANIMS = "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_result_unfolds_and_under_reduced_motion_no_animation_runs_after_any_action(
    tmp_path, url
):
    init = setup(
        VIEW,
        fnstub("/api/xray/dryrun", SLOW % json.dumps(DRY)),
        stub("/api/xray/pin", PINNED_VIEW),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = [
        typ("#xray-dry-0", "car motor"),
        click("#xray-dry-0 + .k-btn"),
        wait(80),
        ev(ANIMS),
        until("!!document.querySelector('#xray-app-0 .xout')"),
        ev(
            "getComputedStyle(document.querySelector('#xray-app-0 .xout').closest('.unfold')).transitionProperty"
        ),
        ev(
            "getComputedStyle(document.querySelector('#xray-app-0 .xout').closest('.unfold')).transform"
        ),
    ]
    out = page(tmp_path, url, init, steps)
    clean(out)
    busy, prop, transform = out["v"][-4], out["v"][-2], out["v"][-1]
    assert "xsweep" in busy  # the line sweeps under the field while it is busy
    assert (
        "grid-template-rows" in prop and transform == "none"
    )  # the result unfolds by a grid row and fades, with no movement (the live transition is a 220 ms blink: read the style)
    none = ev(MOVING + ".map((a) => a.animationName || a.transitionProperty || a.constructor.name)")
    steps = [
        typ("#xray-dry-0", "car motor"),
        click("#xray-dry-0 + .k-btn"),
        until("!!document.querySelector('#xray-app-0 .xout')"),
        wait(400),
        none,  # the result
        typ("#xray-trace-0", "pipenv"),
        click("#xray-trace-0 + .k-btn"),
        wait(800),
        none,
        typ("#xray-cmp-prompt", "motors"),
        click("#xray-compare .xline > .k-btn"),
        wait(800),
        none,
        click(".xcall-trigger"),
        wait(400),
        none,
        click("#xray-cmp-b"),
        until("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
        wait(300),
        none,
        key("Escape", "Escape", 27),
        wait(300),
        none,
        ev("document.querySelector('#xray-app-0 .xcall .kr-row button').click(); 0"),
        wait(500),
        none,
        {"op": "move", "sel": "#xray-app-0 .k-chip[aria-disabled=true]"},
        wait(900),
        none,
        {"op": "moveaway"},
        wait(300),
        none,
    ]
    out = page(tmp_path, url, init, steps, reduced=True)
    clean(out)
    lists = [v for v in out["v"] if isinstance(v, list)]
    assert lists and all(v == [] for v in lists), str(lists)


# ---- accessibility: every state through the harness, then each open thing through axe in light and dark ----

LONGTEXT = "x" * 90 + "/" + "y" * 60


BIG = {
    **CLAUDE,
    "often": [
        {**ENGINES, "title": LONGTEXT, "count": 1},
        {**LINE, "title": "A very long line about you " * 8, "count": 2},
    ],
    "calls": [
        {**CALL, "served": [{"block": "related", "items": [{**ENGINES, "title": LONGTEXT}]}]}
    ],
}


STATES = {
    "everything": (FULL, {}),
    "no-calls": (EMPTY_VIEW, {}),
    "nothing-pinned": ({**VIEW, "muted": []}, {}),
    "one-app": (ONE, {}),
    "long-text": ({**VIEW, "clients": [BIG, MYSTERY]}, {}),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_xray_state_passes_the_accessibility_harness(tmp_path, url, state):
    p, extra = STATES[state]
    report = check_a11y(url + "#xray", tmp_path, ready_js=READY_X, init=setup(p, **extra))
    assert report["problems"] == [], report["problems"]


# axe audits the settled page: an entrance fade still running under load reads every text as low contrast
AXE_RUN = "(document.getAnimations().forEach((a) => { const t = a.effect && a.effect.getComputedTiming(); if (t && t.endTime !== Infinity) a.finish(); }), axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';'))))"


DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    """Each thing that opens or appears on the page: an open call, a busy field, the dry run's, the trace's and the compare's results,
    a chip's tooltip, the compare select's list."""
    init = setup(
        FULL,
        fnstub("/api/xray/dryrun", SLOW % json.dumps(DRY)),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = [ev(AXE.read_text(encoding="utf-8")) | {"skip": True}]
    for _name, open_steps, close_steps in [
        ("open call", [click("#xray-app-0 .xcall-trigger"), wait(300)], []),
        (
            "busy field",
            [typ("#xray-dry-0", "car motor"), click("#xray-dry-0 + .k-btn"), wait(120)],
            [wait(700)],
        ),
        ("dry run result", [], []),
        (
            "trace result",
            [
                typ("#xray-trace-0", "pipenv"),
                click("#xray-trace-0 + .k-btn"),
                until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
                wait(300),
            ],
            [],
        ),
        (
            "compare result",
            [
                typ("#xray-cmp-prompt", "motors"),
                click("#xray-compare .xline > .k-btn"),
                until("!!document.querySelector('#xray-compare .xcol')"),
                wait(300),
            ],
            [],
        ),
        (
            "chip tooltip",
            [
                # hover: after earlier clicks a script focus() is not focus-visible, and a tooltip opens on that only
                {"op": "move", "sel": "#xray-app-0 .k-chip[aria-disabled=true]"},
                until("!!document.querySelector('.tip')"),
            ],
            [{"op": "moveaway"}, until_skip("!document.querySelector('.tip')"), wait(200)],
        ),
        (
            "select list",
            [
                click("#xray-cmp-a"),
                until("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
                wait(300),
            ],
            [key("Escape", "Escape", 27), wait(300)],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    out = page(tmp_path, url, init, steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 14 and all(v == [] for v in found), found


# ---- the source: text only, one fetch path, the plainest kit ----


def test_the_xray_sources_have_no_html_sinks_no_second_fetch_and_no_middle_dots():
    for f in (SRC / "screens" / "xray.tsx", SRC / "xray.css", SRC / "ago.ts"):
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "<style",
            "N/A",
            'style="',
            "transition: none",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "◐", "•"):
            assert ch not in t, (f.name, repr(ch))
    t = (SRC / "screens" / "xray.tsx").read_text(encoding="utf-8")
    assert (
        "api(" not in t and "post(" in t and "loadSection('xray')" in t
    )  # the one lifecycle and the shared post
    assert "toast(" not in t.replace("toast.ok(", "").replace(
        "toast.error(", ""
    )  # the shell's toast only
    assert (
        re.search(
            r"^import \{[^}]*\bRow as KRow\b[^}]*\bState\b[^}]*\} from '../kit';$", t, re.MULTILINE
        )
        and "<SettingsRow" not in t
    )  # the kit's Row through one small adapter, not a second row component
    assert (
        re.search(r"^import .* from '../kit';$", t, re.MULTILINE)
        and "Collapsible" in t
        and "Select" in t
        and "Tooltip" in t
    )  # Base UI parts
    css = (SRC / "xray.css").read_text(encoding="utf-8")
    assert "#" not in re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL).replace(
        '[id^="xray-"]', ""
    )  # tokens only, no hex
    assert "!important" not in css and "prefers-reduced-motion" in css


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3btold-shots), light and dark at 1440 and 320 px ----

SHOT_STATES = {
    "everything": (FULL, [wait(300)]),
    "results": (
        FULL,
        [
            click("#xray-app-0 .xcall-trigger"),
            typ("#xray-dry-0", "car motor"),
            click("#xray-dry-0 + .k-btn"),
            until("!!document.querySelector('#xray-app-0 .xout')"),
            typ("#xray-trace-0", "You use Pipenv."),
            click("#xray-trace-0 + .k-btn"),
            until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
            typ("#xray-cmp-prompt", "car motor"),
            click("#xray-compare .xline > .k-btn"),
            until("!!document.querySelector('#xray-compare .xcol')"),
            wait(500),
        ],
    ),
    "empty": (EMPTY_VIEW, [wait(300)]),
    "one-app": (ONE, [wait(300)]),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(SHOT_STATES))
def test_screenshots_of_the_xray_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p, pre = SHOT_STATES[state]
    init = setup(
        p,
        stub("/api/xray/dryrun", DRY),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = list(pre)
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2400), (320, 5200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"xray-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, init, steps)
    clean(out)
