# ruff: noqa: E501, F811
"""The night look in a real browser (the dashboard's Brain tab on the demo vault): the hover rays and the faint ones of
similar meaning, the host's card instead of a second title, the idle turn and reduced motion, the Canvas fallback, and the
screenshots of the brain and the galaxy. The harness and the demo data are test_web_dash_brain.py's."""

import json
import os

import pytest
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import E, U, clean, run, url  # noqa: F401  (a fixture)
from test_web_dash_brain import (  # noqa: F401  (fixtures and steps)
    BRAIN,
    CTL,
    NO_WEBGL,
    READY,
    app,
    demo,
    demo_stem,
    shots,
    tab,
)
from test_web_dash_brain_g5 import _hub, _linked
from test_web_shell import wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
TO3D = [READY, U("b", BRAIN), tab("brain"), wait(800)]
SHOTS_ON = pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
POINT_AT = (
    "(async () => { const b = document.querySelector('.brain-host').kfBrain, box = document.querySelector('.brain-host [role=application]');"
    "  const r = box.getBoundingClientRect(), s = b.screenOf(HUB_ID);"
    "  box.dispatchEvent(new PointerEvent('pointermove', { pointerId: 3, clientX: r.left + s.x, clientY: r.top + s.y, bubbles: true, pointerType: 'mouse' }));"
    "  for (let t0 = performance.now(); !b.rays.length && performance.now() - t0 < 3000;) await new Promise((q) => setTimeout(q, 20));"
    "  return b.rays[0]; })()"
)


def _point_at(page_id: str) -> str:
    return POINT_AT.replace("HUB_ID", json.dumps(page_id))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True], ids=["motion", "reduced"])
def test_hovering_a_page_reports_its_links_as_rays_and_similar_pages_as_faint_ones(
    tmp_path, url, demo, reduced
):
    """The ray page set is the page, then its links (and only known pages); the faint rays reach the pages of similar
    meaning that it does not link, at most eight; leaving clears both. Reduced motion shows the same set."""
    hub = _hub(demo)["id"]
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("none", f"[{CTL}.rays, {CTL}.faintRays]"),
            E("hover", f"{CTL}.hoverId({json.dumps(hub)}); [{CTL}.rays, {CTL}.faintRays]"),
            E("clear", f"{CTL}.hoverId(null); [{CTL}.rays, {CTL}.faintRays]"),
        ],
        init=app(demo),
        reduced=reduced,
    )
    v = out["by"]
    assert v["none"] == [[], []] and v["clear"] == [[], []]
    rays, faint = v["hover"]
    assert rays[0] == hub and sorted(rays[1:]) == _linked(demo, hub)
    ids = set(demo["brain"]["nodes"]["ids"])
    assert set(faint) <= ids - set(rays) and len(faint) <= 8
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_title_plate_gives_way_to_the_hosts_card_but_not_to_a_board_hover(tmp_path, url, demo):
    """A page pointed at is named by the host's card, so the engine's own title plate stays hidden; a hover the host was
    not told about (the board lighting a page) keeps the plate."""
    hub = _hub(demo)
    title = next(p["title"] for p in demo["pages"] if p["id"] == hub["id"])
    plate = f"{CTL}.plate"
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("pointed", _point_at(hub["id"])),
            wait(400),
            E("told", f"[{plate}, !!document.querySelector('.brain-tip')]"),
            E("off", f"{CTL}.hoverId(null); 1"),
            E("board", f"{CTL}.hoverId({json.dumps(hub['id'])}); 1"),
            U("plate", f"{plate} !== null", 3000),
            E("shown", plate),
        ],
        init=app(demo),
    )
    v = out["by"]
    assert v["pointed"] == hub["id"]
    assert v["told"] == [None, True]  # the card names it, the plate does not
    assert v["shown"] == (title if len(title) <= 48 else title[:47] + "…")
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_night_look_turns_when_idle_and_stands_still_under_reduced_motion(tmp_path, url, demo):
    """Night is the default, its Spin toggle starts on and the brain turns after the idle delay; with reduced motion the
    toggle may read on but the camera never moves."""
    yaw = f"{CTL}.camera.yaw"
    steps = [
        READY,
        U("b", BRAIN),
        tab("brain"),
        E("look", f"[{CTL}.style.marks, {CTL}.style.background, {CTL}.spin]"),
        E("y0", yaw),
        wait(5200),
        E("y1", yaw),
    ]
    moving = run(tmp_path, url, steps, init=app(demo))["by"]
    still = run(tmp_path, url, steps, init=app(demo), reduced=True)["by"]
    assert moving["look"] == ["square", "black", True]
    assert abs(moving["y1"] - moving["y0"]) > 0.05  # about 0.1 rad a second after 3 s of rest
    assert abs(still["y1"] - still["y0"]) < 1e-6


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_canvas_fallback_still_draws_the_night_look(tmp_path, url, demo):
    """With no WebGL2 the Canvas path draws on the stage (not blank), and hovering a page raises no error."""
    px = (
        "(() => { const c = document.querySelector('.brain-host canvas'), g = c.getContext('2d'), d = g.getImageData(0, 0, c.width, c.height).data;"
        " let lit = 0, dark = 0; for (let i = 0; i < d.length; i += 4) { if (d[i] + d[i + 1] + d[i + 2] > 300) lit++; else dark++; }"
        " return { kind: document.querySelector('.brain-host').kfBrain.renderer, lit, dark }; })()"
    )
    hub = _hub(demo)["id"]
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("px", px),
            E("hover", f"{CTL}.hoverId({json.dumps(hub)}); 1"),
            wait(400),
            E("rays", f"{CTL}.rays.length"),
        ],
        init=app(demo, NO_WEBGL),
    )
    v = out["by"]
    assert v["px"]["kind"] == "canvas" and v["px"]["lit"] > 50 and v["px"]["dark"] > v["px"]["lit"]
    assert v["rays"] >= 1
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@SHOTS_ON
def test_screenshots_night(tmp_path, url, demo, demo_stem):
    """The brain and the galaxy in the night look at 1440 and the brain on a phone (KEEPFOLD_SHOTS=<folder>)."""
    still = [E("still", f"{CTL}.setSpin(false); 1")]
    hub = _hub(demo)["id"]
    hover = [E("hover", _point_at(hub)), wait(700)]
    turn = [
        E(
            "turn",
            "(() => { const box = document.querySelector('.brain-host [role=application]'), r = box.getBoundingClientRect(), y = r.top + r.height / 2;"
            " const ev = (t, x) => box.dispatchEvent(new PointerEvent(t, { pointerId: 7, clientX: r.left + x, clientY: y, button: 0, bubbles: true, pointerType: 'mouse' }));"
            " ev('pointerdown', r.width * 0.3); ev('pointermove', r.width * 0.3 + 40); ev('pointermove', r.width * 0.3 + 130); ev('pointerup', r.width * 0.3 + 130); return 1; })()",
        ),
        wait(1200),
    ]
    galaxy = [E("g", f"{CTL}.setView('galaxy'); 1"), wait(4200)]
    one = {"schemes": ("dark",), "sizes": ((1440, 900),)}
    shots(tmp_path, url, demo, "night-brain", TO3D + still + [wait(900)], **one)
    shots(tmp_path, url, demo, "night-brain-front", TO3D + still + turn, **one)
    shots(tmp_path, url, demo, "night-brain-hover", TO3D + still + hover, **one)
    shots(tmp_path, url, demo_stem, "night-galaxy", TO3D + still + galaxy, **one)
    shots(tmp_path, url, demo_stem, "night-galaxy-hover", TO3D + still + galaxy + hover, **one)
    shots(
        tmp_path,
        url,
        demo,
        "night-brain-phone",
        TO3D + still + [wait(900)],
        schemes=("dark",),
        sizes=((390, 844),),
    )


CALLOUTS = (
    "[...document.querySelectorAll('.brain-host [role=application] svg g')]"
    ".filter((g) => g.style.display !== 'none' && g.querySelector(':scope > path') && g.querySelectorAll(':scope > text').length === 2)"
    ".map((g) => { const t = g.querySelectorAll(':scope > text'); return { title: t[0].textContent, meta: t[1].textContent, d: g.querySelector(':scope > path').getAttribute('d') }; })"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_callouts_are_two_lines_on_a_short_leader_and_at_most_eight(tmp_path, url, demo):
    """Each callout is a leader (24 to 40 px out, then a 12 px level shoulder), the title, and a line of "topic, N links";
    the text is the page's own (set as text, never as markup), and at most eight show."""
    import re

    out = run(
        tmp_path,
        url,
        TO3D + [wait(900), E("c", CALLOUTS), E("n", f"{CTL}.callouts.length")],
        init=app(demo),
    )
    cs = out["by"]["c"]
    assert 1 <= len(cs) <= 8 and out["by"]["n"] == len(cs)
    for c in cs:
        assert re.fullmatch(r"(.+, )?\d+ links?", c["meta"]), c["meta"]
        nums = [float(x) for x in re.findall(r"-?\d+\.?\d*", c["d"])]
        assert len(nums) == 5, c["d"]  # M x y L x y H x
        (sx, sy, lx, ly, hx) = nums[:5]
        assert 24 - 0.1 <= (lx**2 + ly**2) ** 0.5 <= 40 + 0.1  # the radial run
        assert (
            abs(abs(hx - lx) - 12) < 0.1 and (sx**2 + sy**2) ** 0.5 < 8
        )  # the shoulder; it starts by the mark
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_galaxy_has_orbit_motes_by_tier_for_the_night_look_only(tmp_path, url, demo):
    """The night look's galaxy holds at most pages x steps motes (the tier's budget over the pages, 8 to 160 steps; a crowded spot
    keeps fewer), only while a look that draws them is set; another look holds none; no error from the new shaders."""
    n = len(demo["brain"]["nodes"]["ids"])

    def steps_of(budget: int) -> int:
        return max(8, min(160, budget // n))

    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("go", f"{CTL}.setView('galaxy', true); 1"),
            wait(1200),
            E("balanced", f"{CTL}.motes"),
            E("low", f"{CTL}.setStyle({{ quality: 'low' }}); {CTL}.motes"),
            E("high", f"{CTL}.setStyle({{ quality: 'high' }}); {CTL}.motes"),
            E("golgi", f"{CTL}.applyPreset('golgi'); {CTL}.motes"),
            E(
                "dusk",
                f"{CTL}.applyPreset('dusk'); [{CTL}.motes, {CTL}.style.haze, {CTL}.style.quality]",
            ),
            wait(600),
        ],
        init=app(demo),
    )
    v = out["by"]
    assert 0 < v["balanced"] <= n * steps_of(20000)
    assert 0 < v["low"] <= n * steps_of(6000) and 0 < v["high"] <= n * steps_of(40000)
    assert v["golgi"] == 0
    budget = {"low": 6000, "balanced": 20000, "high": 40000}[v["dusk"][2]]
    assert v["dusk"][1] == "violet" and 0 < v["dusk"][0] <= n * steps_of(
        budget
    )  # back to a night look: motes again
    clean(out)
