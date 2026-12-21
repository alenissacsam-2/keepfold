# ruff: noqa: E501, F811
"""The Brain page's 3D stage (web/src/dash/brain/Stage3D.tsx and the engine, brain3d.js, bundled into dash.js): the page opens on the
brain, the view switch offers Brain, Galaxy and List, the galaxy is the same engine in its other look, the key's chips and the due chip
are switches, a pick on the stage opens the card, the zoom buttons are 44 px, and the snapshot runs under the hash CSP with no request.
Skipped without node 22+ or a Chromium browser; under reduced motion the map shows instead (tests/test_brain_peel.py)."""

import os
from pathlib import Path

import pytest
from test_web_dash import run
from test_web_dash_brain import A, big, demo, snap  # noqa: F401  (fixtures)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_brain_opens_on_the_3d_stage_and_the_switch_the_chips_and_the_zoom_buttons_work(
    tmp_path, big
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {
                "op": "eval",
                "js": "(async () => { await new Promise((r) => setTimeout(r, 400)); return 1; })()",
                "as": "wait",
            },
            {
                "op": "eval",
                "as": "start",
                "js": "(() => { const b = document.querySelector('.brain-host').kfBrain; return [b.renderer, b.view(), [...document.querySelectorAll('.bk-seg [role=radio]')].map((e) => e.textContent + ':' + e.getAttribute('aria-checked')), !!document.querySelector('.bk-map')]; })()",
            },
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "wait", "ms": 600},
            {
                "op": "eval",
                "as": "galaxy",
                "js": "document.querySelector('.brain-host').kfBrain.view()",
            },
            {
                "op": "eval",
                "as": "chips",
                "js": "(() => { const k = [...document.querySelectorAll('.bk-legend .bk-key')]; return [k.map((e) => e.textContent), k.map((e) => e.getAttribute('aria-pressed'))]; })()",
            },
            {"op": "click", "sel": ".bk-due"},
            {"op": "wait", "ms": 200},
            {
                "op": "eval",
                "as": "due",
                "js": "[document.querySelector('.bk-due').getAttribute('aria-pressed'), document.querySelector('.bk-legend .bk-key:nth-child(2)').getAttribute('aria-pressed')]",
            },
            {
                "op": "eval",
                "as": "zoom",
                "js": "[...document.querySelectorAll('.bk-zoom button')].map((b) => { const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })",
            },
            {
                "op": "eval",
                "as": "filter",
                "js": "[document.querySelector('#bk-filter').placeholder, !!document.querySelector('.bk-filter kbd')]",
            },
            {"op": "click", "sel": ".bk-seg [data-id=list]"},
            {"op": "wait", "ms": 300},
            {
                "op": "eval",
                "as": "list",
                "js": "[!!document.querySelector('.bk-table'), document.querySelector('.bk-stage3d').hidden]",
            },
            {"op": "eval", "as": "calls", "js": "window.__calls || []"},
        ],
    )
    v = out["by"]
    assert v["start"][0] == "webgl2" and v["start"][1] == "brain" and v["start"][3] is False
    assert v["start"][2] == ["Brain:true", "Galaxy:false", "List:false"]
    assert v["galaxy"] == "galaxy"  # the same engine, its other look
    assert v["chips"][0] == ["Kept in the last hour", "Due", "Sites"] and v["chips"][1] == [
        "false",
        "false",
        "false",
    ]
    assert v["due"] == ["true", "true"]  # the top bar's chip and the key's are the one layer
    assert all(w >= 44 and h >= 44 for w, h in v["zoom"])
    assert v["filter"] == ["Filter the map…", False]
    assert v["list"] == [True, True]  # the stage waits, hidden, for the way back
    assert (
        out["errors"] == [] and out["csp"] == [] and out["styles"] == 1
    )  # the one <style> is the snapshot's own


# ---- the stage's options: the full view (E, Esc), the Memory lens (R) and the look quality ----

SHOTS = os.environ.get(
    "KEEPFOLD_SHOTS"
)  # a folder: the test then saves the two pictures of the options on


def _shot(name: str) -> list:
    return [{"op": "shot", "path": str(Path(SHOTS) / name)}] if SHOTS else []


def _keydown(k: str) -> dict:
    """A key as the page sees it, from the body (a real press with focus on nothing in particular)."""
    return {
        "op": "eval",
        "js": f"(() => {{ document.body.focus(); const e = new KeyboardEvent('keydown', {{ key: {k!r}, bubbles: true, cancelable: true }}); document.body.dispatchEvent(e); return e.defaultPrevented; }})()",
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_e_fills_the_window_esc_leaves_r_lights_the_memories_and_the_look_quality_is_kept(
    tmp_path, big
):
    brain = "document.querySelector('.brain-host').kfBrain"
    state = f"""(() => {{ const r = document.querySelector('.bk-stage3d').getBoundingClientRect(), b = [...document.querySelectorAll('.bk-stagebar .k-chip')];
      return {{ full: document.querySelector('#brain-stage').hasAttribute('data-full'), w: Math.round(r.width), left: Math.round(r.left), top: Math.round(r.top), win: innerWidth,
        chips: b.map((e) => [e.textContent, e.getAttribute('aria-pressed')]), inert: document.querySelector('.ks-chrome').inert, mode: {brain}.mode, tier: {brain}.quality.tier,
        title: !!document.querySelector('.bk-top') && getComputedStyle(document.querySelector('.bk-top')).display }}; }})()"""
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "start", "js": state},
            {
                "op": "eval",
                "as": "sizes",
                "js": "[...document.querySelectorAll('.bk-stagebar .k-chip, .bk-stagebar [role=radio]')].map((e) => { const r = e.getBoundingClientRect(); return [e.textContent, Math.round(r.height), Math.round(r.width)]; })",
            },
            {
                "op": "eval",
                "as": "seg",
                "js": "[...document.querySelectorAll('.bk-stagebar [role=radio]')].map((e) => e.textContent + ':' + e.getAttribute('aria-checked'))",
            },
            # E, from the body: the stage fills the window
            _keydown("e"),
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "full", "js": state},
            *_shot("brx-full-view.png"),
            # Esc leaves
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "left", "js": state},
            # the chip does the same, and E from the chip's own focus leaves it
            {"op": "click", "sel": ".bk-stagebar .k-chip:nth-child(2)"},
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "chip_full", "js": state},
            _keydown("E"),
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "chip_left", "js": state},
            # R: the Memory lens on, then off
            _keydown("r"),
            {"op": "wait", "ms": 400},
            {"op": "eval", "as": "lens", "js": state},
            {
                "op": "eval",
                "as": "legend",
                "js": "document.querySelector('.bk-key-note').textContent",
            },
            *_shot("brx-memory-lens.png"),
            _keydown("r"),
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "lens_off", "js": state},
            # typing in the filter: E and R are letters there
            {
                "op": "eval",
                "as": "typing",
                "js": "(() => { const i = document.querySelector('#bk-filter'); i.focus(); const e = new KeyboardEvent('keydown', { key: 'e', bubbles: true, cancelable: true }); i.dispatchEvent(e); const r = new KeyboardEvent('keydown', { key: 'r', bubbles: true, cancelable: true }); i.dispatchEvent(r); return [e.defaultPrevented, r.defaultPrevented, document.querySelector('#brain-stage').hasAttribute('data-full')]; })()",
            },
            # the look quality: High, kept under the old Look panel's key; Balanced removes it
            {"op": "click", "sel": ".bk-stagebar [data-id=high]"},
            {"op": "wait", "ms": 500},
            {
                "op": "eval",
                "as": "high",
                "js": f"[{brain}.quality.tier, localStorage.getItem('keepfold.brain.style')]",
            },
            {"op": "click", "sel": ".bk-stagebar [data-id=balanced]"},
            {"op": "wait", "ms": 300},
            {
                "op": "eval",
                "as": "balanced",
                "js": f"[{brain}.quality.tier, localStorage.getItem('keepfold.brain.style')]",
            },
            # the List has no stage: the keys do nothing there, and a full view is left when the view changes
            {"op": "click", "sel": ".bk-stagebar .k-chip:nth-child(2)"},
            {"op": "wait", "ms": 200},
            {"op": "click", "sel": ".bk-seg [data-id=list]"},
            {"op": "wait", "ms": 300},
            _keydown("e"),
            {"op": "wait", "ms": 200},
            {
                "op": "eval",
                "as": "list",
                "js": "[document.querySelector('#brain-stage').hasAttribute('data-full'), document.querySelector('.ks-chrome').inert]",
            },
        ],
    )
    v = out["by"]
    assert (
        v["start"]["full"] is False
        and v["start"]["mode"] == "activity"
        and v["start"]["tier"] == "balanced"
    )
    assert v["start"]["chips"] == [["Memory lens", "false"], ["Full view", "false"]]
    assert all(h >= 44 and w >= 44 for _, h, w in v["sizes"]), v["sizes"]
    assert v["seg"] == ["Low:false", "Balanced:true", "High:false"]
    f = v["full"]
    assert f["full"] is True and f["inert"] is True and f["top"] == 0 and f["left"] == 0
    assert (
        f["w"] == f["win"] and f["title"] == "none"
    )  # the stage is the whole window, the title and filter step away
    assert f["chips"][1] == ["Full view", "true"]
    lf = v["left"]
    assert lf["full"] is False and lf["inert"] is False and lf["left"] > 0 and lf["w"] < lf["win"]
    assert v["chip_full"]["full"] is True and v["chip_left"]["full"] is False
    assert v["lens"]["mode"] == "memory" and v["lens"]["chips"][0] == ["Memory lens", "true"]
    assert v["legend"].startswith("A concept glows by how well it is remembered today")
    assert v["lens_off"]["mode"] == "activity" and v["lens_off"]["chips"][0][1] == "false"
    assert v["typing"] == [False, False, False]  # a letter typed in a field is a letter
    assert v["high"] == ["high", '{"quality":"high"}'] and v["balanced"] == ["balanced", None]
    assert v["list"] == [False, False]
    assert out["errors"] == [] and out["csp"] == []
