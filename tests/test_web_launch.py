# ruff: noqa: E501, F811
"""Premium UI, the cold launch and the small motions that earn their place (P2-053, P2-070), in the real browser: the launch plays once per window (a second change
of place, or another document of the same window, plays nothing), its pieces run at the planned times, reduced motion has opacity alone, a window back from the tray
fades and scales for 180 ms, the tooltips warm up, a Home count rolls to its new value, and a tile's edge sweeps only while a save is in flight. The shared setup is
in _web_dash_home_tiles_helpers.py."""

import json

import pytest
from _web_dash_helpers import OPEN, E, url  # noqa: F401  (a fixture)
from _web_dash_helpers import run as _run
from _web_dash_home_tiles_helpers import ASKED, HOME, NEEDS, _ago, student
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_dash_home import app
from test_web_skeleton import live  # noqa: F401  (a fixture)


def run(tmp_path, url, steps, **cfg):
    """The shared driver treats the window as launched already; these tests are the ones that want the launch."""
    return _run(tmp_path, url, steps, launch=True, **cfg)


pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

# From the first frame: every value html[data-launch] takes (null when it goes), what the tiles
# were told (--ed and the animation name when data-in was set) and the mascot's states with the time of each, from the moment the launch began.
WATCH = """
window.__l = { seen: [], tiles: [], eyes: [], at: 0 };
// the launch's clock starts when its 120 ms wake timer is set: the observer below runs in a microtask that a busy first draw delays, so a slow machine would start the count late
const setTimer = window.setTimeout;
window.setTimeout = function (f, ms, ...a) { if (ms === 120 && !window.__l.at) window.__l.at = performance.now(); return setTimer.call(this, f, ms, ...a); };
new MutationObserver((ms) => {
  for (const m of ms) {
    if (m.target === document.documentElement && m.attributeName === 'data-launch') {
      const v = document.documentElement.dataset.launch ?? null;
      if (v && !window.__l.at) window.__l.at = performance.now();
      window.__l.seen.push(v);
    } else if (m.attributeName === 'data-in' && m.target.hasAttribute('data-in')) {
      window.__l.tiles.push({ ed: m.target.style.getPropertyValue('--ed'), name: getComputedStyle(m.target).animationName });
    } else if (m.attributeName === 'data-state' && m.target.classList.contains('mascot')) {
      window.__l.eyes.push([m.target.dataset.state, Math.round(performance.now() - window.__l.at)]);
    }
  }
}).observe(document, { subtree: true, attributes: true, attributeFilter: ['data-launch', 'data-in', 'data-state'] });
"""
DUE = "document.querySelector('.hm-due .k-roll')"
READY = HOME + " && !!" + DUE
LAUNCH = "document.documentElement.dataset.launch ?? null"
# What the stylesheet plans for a kind of launch, read from the computed style with the flag set by hand (the real launch is over by then): each piece's animation name and its end in ms
# (delay + duration), so the times do not depend on how busy the machine is. A tile is asked with data-in and a delay of 280 ms, the last of the cascade.
PLAN = """((kind) => {
  const h = document.documentElement, ms = (v) => parseFloat(v) * (v.endsWith('ms') ? 1 : 1000), out = {};
  const tile = document.querySelector('.hm-due');
  h.dataset.launch = kind; tile.setAttribute('data-in', ''); tile.style.setProperty('--ed', '280ms');
  for (const [k, sel] of [['surface', '.ks-main'], ['rail', '.ks-side'], ['tile', '.hm-due'], ['dock', '.ks-dock']]) {
    const s = getComputedStyle(document.querySelector(sel));
    out[k] = [s.animationName, Math.round(ms(s.animationDelay) + ms(s.animationDuration)), s.animationFillMode];
  }
  delete h.dataset.launch; tile.removeAttribute('data-in'); tile.style.removeProperty('--ed');
  return out;
})"""
PAGE = app(student(), NEEDS + ASKED + WATCH)


def test_the_launch_plays_once_in_650_to_850_ms_and_a_second_change_of_place_or_document_does_not_replay_it(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            wait(1100),  # the launch is over
            E("l", "window.__l"),
            E("away", "(() => { location.hash = '#brain'; return 1; })()"),
            wait(400),
            E("back", "(() => { location.hash = '#home'; return 1; })()"),
            wait(1100),
            E("again", "window.__l.seen"),
            {"op": "reload"},  # another document of the same window: the session says it was seen
            until(READY),
            wait(1100),
            E("reloaded", "window.__l.seen"),
            E("plan", PLAN + "('cold')"),  # last: it sets the flag by hand
        ],
        init=PAGE,
    )
    v, w = out["by"], out["by"]["l"]
    assert w["seen"] == ["cold", None]  # one launch, started once and ended
    assert v["again"] == ["cold", None] and v["reloaded"] == []  # nothing replays
    plan = v["plan"]
    assert (
        plan["surface"] == ["k-unfold", 260, "backwards"] == plan["rail"]
    )  # the rail and the page unfold in 260 ms
    assert plan["tile"][:2] == [
        "k-launch-rise",
        540,
    ]  # the last tile of the cascade lands at 540 ms
    assert plan["dock"][:2] == ["k-dock-arrive", 740]  # the dock arrives last, inside 650 to 850 ms
    first = [t for t in w["tiles"] if t["name"] == "k-launch-rise"]
    delays = [int(t["ed"].removesuffix("ms")) for t in first][:6]
    assert (
        delays == [150, 190, 220, 245, 265, 280][: len(delays)] and len(delays) >= 4
    )  # uneven gaps, none alike
    assert len({b - a for a, b in zip(delays, delays[1:], strict=False)}) == len(delays) - 1
    wake = [t for s, t in w["eyes"] if s == "wake"]
    assert (
        wake and wake[0] >= 100
    )  # the mascot wakes 120 ms in, never before (a busy first draw holds the timer back, so no upper bound)
    assert out["errors"] == [] and out["csp"] == []


def test_the_launch_never_holds_input_back(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(
                "document.documentElement.dataset.launch === 'cold' && !!document.querySelector('.ks-search') && !!document.querySelector('.ks-dock')"
            ),
            E(
                "dock",
                "document.querySelector('.ks-dock').getBoundingClientRect().bottom <= innerHeight",
            ),  # a fixed dock stays at the window's bottom while the surface unfolds
            click(".ks-search"),  # inside the launch: the first click is answered
            E("opened", OPEN),
        ],
        init=PAGE,
    )
    assert out["by"]["dock"] is True and out["by"]["opened"] is True
    assert out["errors"] == [] and out["csp"] == []


def test_under_reduced_motion_the_launch_is_a_150_ms_fade_with_no_movement(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until(READY), wait(1100), E("l", "window.__l"), E("plan", PLAN + "('still')")],
        init=PAGE,
        reduced=True,
    )
    w = out["by"]["l"]
    assert w["seen"] == ["still", None]
    plan = out["by"]["plan"]
    assert [plan[k][:2] for k in ("surface", "rail", "dock")] == [
        ["k-launch-fade", 150]
    ] * 3  # opacity alone
    assert plan["tile"][0] == "k-fade-in"  # and the tiles fade where they are
    assert {t["name"] for t in w["tiles"]} <= {"k-fade-in"}  # the tiles fade where they are
    assert out["errors"] == [] and out["csp"] == []


def test_a_desktop_window_back_from_the_tray_fades_and_scales_for_180_ms_and_a_browser_tab_does_not(
    tmp_path, url
):
    # the window shows again; what the page then plans for its surface, read in the same task
    show = "(() => { Object.defineProperty(document, 'hidden', { get: () => false, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); const s = getComputedStyle(document.querySelector('.ks-main')); return [document.documentElement.dataset.launch ?? null, s.animationName, s.animationDuration]; })()"
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            # the flag goes a timer after a frame (launch.ts play()): a loaded runner paints late, so wait for the flag to go, not a clock time
            until("(" + LAUNCH + ") === null"),
            E("tab", show),
            E("desktop", "window.pywebview = {}; 1"),
            E("shown", show),
            until("(" + LAUNCH + ") === null"),
            E("after", LAUNCH),
        ],
        init=PAGE,
    )
    v = out["by"]
    assert v["tab"][0] is None  # a browser tab coming forward plays nothing
    assert v["shown"] == [
        "restore",
        "k-unfold",
        "0.18s",
    ]  # the desktop window fades and scales for 180 ms
    assert v["after"] is None
    assert out["errors"] == [] and out["csp"] == []


def test_tooltips_warm_up_the_first_after_500_ms_then_the_neighbours_at_once_for_800_ms(
    tmp_path, url
):
    tip = "[...document.querySelectorAll('.tip')].map((e) => e.textContent).join('|')"
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            wait(1100),
            {"op": "move", "sel": ".ks-fold"},
            wait(250),
            E("early", tip),  # the first tip waits
            wait(500),
            E("first", tip),
            {"op": "move", "sel": ".ks-plus"},
            wait(120),
            E(
                "next",
                "["
                + tip
                + ", [...document.querySelectorAll('.tip')].map((e) => e.hasAttribute('data-instant') || getComputedStyle(e).transitionDuration === '0s')]",
            ),
            {"op": "moveaway"},
            wait(300),  # well inside the 800 ms, even on a slow runner
            {"op": "move", "sel": ".ks-fold"},
            wait(120),
            E("warm", tip),
            {"op": "moveaway"},
            wait(1200),  # past it: cold again
            {"op": "move", "sel": ".ks-plus"},
            wait(150),
            E("cold", tip),
        ],
        init=PAGE,
    )
    v = out["by"]
    assert v["early"] == "" and v["first"] != ""  # nothing at 250 ms, a tip by 750
    assert v["next"][0] != "" and all(
        v["next"][1]
    )  # the neighbour is there within 120 ms and does not fade
    assert v["warm"] != "" and v["cold"] == ""
    assert out["errors"] == [] and out["csp"] == []


def test_a_home_count_rolls_to_its_new_value_and_a_screen_reader_hears_the_new_number(
    tmp_path, url
):
    d = student()
    ids = d["brain"]["nodes"]["ids"]
    brain = json.loads(json.dumps(d["brain"]))
    brain["nodes"]["added"][ids[4]] = _ago(1)  # one more page kept this week
    delta = {"v": "v2", "full": False, "sections": {"brain": brain}}
    n = "(document.querySelector('.hm-grew-n .k-roll') || {getAttribute: () => null}).getAttribute('aria-label')"
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            wait(1500),
            E("n0", "(window.__n0 = " + n + ")"),
            E("outs0", "document.querySelectorAll('.hm-grew-n .k-roll-out').length"),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; window.__rolls = 0; new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((x) => x.nodeType === 1 && (x.matches('.k-roll-out') || x.querySelector('.k-roll-out')) && window.__rolls++))).observe(document.querySelector('.hm-grew-n'), {{ childList: true, subtree: true }}); 1",
            ),
            until(f"{n} !== window.__n0", 9000),
            E("n1", n),
            E("rolls", "window.__rolls"),
        ],
        init=PAGE,
    )
    v = out["by"]
    assert v["n0"] and v["n1"] and v["n0"] != v["n1"]  # the number changed (+N to +N+1)
    assert int(v["n1"].lstrip("+")) == int(v["n0"].lstrip("+")) + 1
    assert v["rolls"] >= 1  # the changed digit rolled, it did not jump
    assert out["errors"] == [] and out["csp"] == []


# the answer to the approve POST is held until the test lets it go (window.__release), so the save is in flight exactly as long as the test says
SLOW = "window.__held = new Promise((r) => (window.__release = r)); window.__stub['/api/review/approve'] = (u, o) => window.__held.then(() => (window.__view = { ...window.__view, count: 3, today: window.__view.today.filter((c) => c.key !== JSON.parse(o.body).key) }));"
EDGE = "(() => { const t = document.querySelector('.hm-needs'); return t ? [t.hasAttribute('data-saving'), getComputedStyle(t, '::after').animationName, getComputedStyle(t, '::after').display] : null; })()"


def test_a_tiles_edge_sweeps_only_while_its_save_is_in_flight(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            wait(1100),
            E("slow", SLOW),
            E("idle", EDGE),
            click(".hm-yes"),
            wait(300),
            E("saving", EDGE),
            E("release", "window.__release(); 1"),  # the POST answers
            wait(500),
            E("saved", EDGE),
        ],
        init=app(student(), NEEDS + ASKED + WATCH),
    )
    v = out["by"]
    assert v["idle"][0] is False  # no light while nothing is saved
    assert v["saving"][0] is True and v["saving"][1] == "k-sweep" and v["saving"][2] != "none"
    assert v["saved"] is None or v["saved"][0] is False  # and none once it is kept
    assert out["errors"] == [] and out["csp"] == []


def test_a_tiles_edge_does_not_sweep_under_reduced_motion(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until(READY), wait(1100), E("slow", SLOW), click(".hm-yes"), wait(300), E("saving", EDGE)],
        init=app(student(), NEEDS + ASKED + WATCH),
        reduced=True,
    )
    v = out["by"]["saving"]
    assert v[0] is True and v[2] == "none"  # still marked saving, but nothing runs round the edge
    assert out["errors"] == [] and out["csp"] == []
