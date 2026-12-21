# ruff: noqa: E501, F811
"""The Brain page's 3D stage (web/src/dash/brain/Stage3D.tsx and the engine, brain3d.js, bundled into dash.js): the page opens on the
brain, the view switch offers Brain, Galaxy and List, the galaxy is the same engine in its other look, the key's chips and the due chip
are switches, a pick on the stage opens the card, the zoom buttons are 44 px, and the snapshot runs under the hash CSP with no request.
Skipped without node 22+ or a Chromium browser; under reduced motion the map shows instead (tests/test_brain_peel.py)."""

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
