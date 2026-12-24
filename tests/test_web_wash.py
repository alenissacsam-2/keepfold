# ruff: noqa: E501, F811
"""The theme wash and the page switch, in the real browser (headless Chrome).

The wash: a pointer click on the theme control spreads the new theme from that point as a soft radial mask on the root
view transition's new picture (motion.ts wash(), tokens.css "the wash"); a key or reduced motion gets a plain fade.
The page switch: Home, Brain and Chat are one document (App.tsx hosts both groups), so a click on the sidebar swaps the page in place
under a root view transition. A first draw used to pass through a bare shell, an empty column and a "Loading" line (each a flash); the entry
script waits for the first data (firstpaint.ts) and the Brain's first picture is already in the night set. A probe samples the page every frame."""

import json

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    READY,
    click,
    ev,
    run_page,
    until,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")

# the first running animation on the new picture of the root, read in the frame it exists
WASH = """new Promise((r) => { const t0 = performance.now(); const f = () => {
  const a = document.getAnimations().find((x) => x.effect && x.effect.pseudoElement === '::view-transition-new(root)');
  if (a) { const k = a.effect.getKeyframes(); r({ masks: Object.keys(k[0]).filter((p) => p.startsWith('mask')), n: k.length, ms: a.effect.getTiming().duration, flag: document.documentElement.hasAttribute('data-wash'), from: k[0].maskSize, to: k[k.length - 1].maskSize }); }
  else if (performance.now() - t0 > 3000) r(null); else requestAnimationFrame(f); }; f(); })"""

# the transition is over: no flags left on <html>, the theme set
DONE = "new Promise((r) => { const t0 = performance.now(); const f = () => { const h = document.documentElement; if ((!h.dataset.vt && !h.hasAttribute('data-wash') && !h.classList.contains('theme-flip')) || performance.now() - t0 > 5000) r([h.dataset.theme || null, h.dataset.vt || null, h.hasAttribute('data-wash'), h.classList.contains('theme-flip')]); else setTimeout(f, 50); }; f(); })"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pointer_click_on_the_theme_control_washes_the_new_theme_out_from_it(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('.ks-theme')"),
            click(".ks-theme [aria-label='Dark']"),
            ev(WASH),
            ev(DONE),
            click(".ks-theme [aria-label='Light']"),
            ev(WASH),
            ev(DONE),
        ],
        scheme="light",
    )
    dark, done_dark, light, done_light = out["vals"][-4:]
    for wash in (dark, light):
        assert (
            wash and sorted(wash["masks"]) == ["maskPosition", "maskSize"] and wash["flag"] is True
        )
        assert wash["ms"] == 650 and wash["from"] == "0px 0px"
        assert (
            wash["to"].endswith("px") and float(wash["to"].split("px")[0]) > 1000
        )  # 2R: more than the screen
    assert done_dark == [
        "dark",
        None,
        False,
        False,
    ]  # chosen, and every flag gone when the wash ends
    assert done_light == ["light", None, False, False]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_wash_is_a_plain_fade_for_a_key_or_reduced_motion(tmp_path, url):
    steps = [
        READY,
        until("!!document.querySelector('.ks-theme')"),
        click(".ks-theme [aria-label='Dark']"),
        ev(WASH),
        ev(DONE),
    ]
    out = run_page(tmp_path, url + "#status", steps, scheme="light", reduced=True)
    wash, done = out["vals"][-2:]
    # reduced motion: the root fades (120 ms, tokens.css) and nothing is masked; the theme still changes
    assert wash is None or wash["masks"] == []
    assert done == ["dark", None, False, False]
    # a key moves nothing either: focus the checked radio, then Arrow Right moves to the next one
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('.ks-theme')"),
            ev("document.querySelector('.ks-theme [aria-checked=\"true\"]').focus(); 0"),
            {"op": "key", "key": "ArrowRight", "code": "ArrowRight", "vk": 39},
            ev(WASH),
            ev(DONE),
        ],
        scheme="light",
    )
    wash, done = out["vals"][-2:]
    assert wash is None or wash["masks"] == []
    assert done[0] == "light" and done[1:] == [None, False, False]
    assert out["errors"] == []


# ---- the page switch ----

# every frame of the run: what the page shows. Kept in sessionStorage, so a reload (there must be none) would not lose it.
PROBE = r"""(() => {
  const log = JSON.parse(sessionStorage.getItem('__probe') || '[]');
  const hash0 = location.hash; // the address this document opened at
  window.__probeLog = log; // a test empties it after the warm-up round
  window.__same = 1; // survives only while the document does
  const sample = () => {
    const h = document.documentElement; // not before the first frame: the script runs before the document element exists
    const wrap = document.querySelector('.ks-wrap'), dash = document.querySelector('#dash'), panel = dash && !dash.parentElement.hidden ? dash.querySelector('.dpanel:not([hidden])') : null; // the dashboard group on screen
    log.push({ hash0, view: panel ? panel.id : null, path: location.pathname, theme: h.dataset.theme || null, night: h.hasAttribute('data-page-night'),
      shell: !!document.querySelector('[data-static-shell]'), text: wrap ? wrap.innerText.trim().length : -1,
      skel: !!document.querySelector('.ks-skel, .k-skel, .k-hand'), loading: /Loading your notes/.test(document.body.innerText) });
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
  setInterval(() => { try { sessionStorage.setItem('__probe', JSON.stringify(log)); } catch (e) { /* full */ } }, 100);
  addEventListener('pagehide', () => { try { sessionStorage.setItem('__probe', JSON.stringify(log)); } catch (e) { /* full */ } });
})();"""


def _hop(href: str, wait_for: str):
    """Click the rail's link (the first one wins at any width: the tab bar is hidden at this size) and wait for the new page."""
    return [
        click(f".ks-side a[href$='{href}']"),
        until(wait_for, 15000),
        wait(900),
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("theme", ["day", "night"])
def test_switching_home_brain_and_chat_never_draws_a_half_made_page(tmp_path, url, theme):
    """Each hop is drawn once with its data, and the Brain's first picture is in the night set: in every sampled frame of
    Home -> Brain -> Chat -> Brain -> Home -> Chat -> Home, a page that has left the static shell has text in its column, shows no
    "Loading" line or skeleton, keeps the one theme, and has data-page-night exactly on the Brain."""
    dash = url.replace("/manage?", "/?")
    brain = "location.hash === '#brain' && !!document.querySelector('#view-brain:not([hidden])') && !document.querySelector('#dash').parentElement.hidden"
    home = "location.hash === '#home' && !!document.querySelector('#view-home:not([hidden])') && !document.querySelector('#dash').parentElement.hidden"
    chat = "location.hash === '#chat' && [...document.querySelectorAll('main h1')].some((h) => h.getClientRects().length && h.textContent.trim() === 'Chat')"
    to_brain, to_home, to_chat = (
        ("#brain", brain),
        ("#home", home),
        ("#chat", chat),
    )  # one rail, one document
    from_chat_brain, from_chat_home = to_brain, to_home
    hops = lambda *h: [s for href, ok in h for s in _hop(href, ok)]  # noqa: E731
    steps = [
        {"op": "eval", "js": f"localStorage.setItem('keepfold-theme', '{theme}'); 0", "skip": True},
        {"op": "goto", "url": dash + "#home"},
        until(
            "!!document.querySelector('.ks-side a[href$=\"#brain\"]') && !!document.querySelector('main h1')",
            15000,
        ),
        # a first visit may wait for a cold server (the page is drawn after 700 ms at most, whatever is ready): one round to warm every page, not measured
        *hops(to_brain, to_chat, from_chat_home),
        {"op": "eval", "js": "window.__probeLog.length = 0; 0", "skip": True},
        # Home -> Brain -> Chat -> Brain -> Home -> Chat -> Home: every ordered pair of the three pages
        *hops(to_brain, to_chat, from_chat_brain, to_home, to_chat, from_chat_home),
        ev("sessionStorage.getItem('__probe')"),
        ev(
            "[window.__same, performance.getEntriesByType('navigation').length]"
        ),  # no document load in any hop
    ]
    out = run_page(
        tmp_path,
        dash + "#home",
        steps,
        init=[PROBE],
        scheme="light" if theme == "day" else "dark",
        limit=170,
    )
    assert out["vals"][-1] == [1, 1]
    frames = json.loads(out["vals"][-2])
    assert len(frames) > 200
    drawn = [
        f for f in frames if not f["shell"]
    ]  # the real page, not the static shell the HTML ships
    assert drawn
    empty = [f for f in drawn if f["text"] == 0]  # never an empty column
    assert not empty, json.dumps(empty[:3])
    loading = [
        f for f in drawn if f["skel"] or f["loading"]
    ]  # never a skeleton or a "Loading" line on the way in
    assert not loading, json.dumps(loading[:3])
    assert {f["theme"] for f in frames} == {"light" if theme == "day" else "dark"}

    # the night stage is on for the Brain from its first frame, static shell included, and on no other page
    def want_night(f):
        if f["view"]:
            return f["view"] == "view-brain"
        return f["shell"] and f["hash0"].startswith(
            "#brain"
        )  # an app page, or the static shell of a Brain address

    wrong = [f for f in frames if f["night"] != want_night(f)]
    assert not wrong, json.dumps(wrong[:3])
    assert out["errors"] == [] and out["csp"] == []


# the app's bridge, stubbed: every sky() call the page makes, with its arguments
BRIDGE = "window.__sky = []; window.pywebview = { api: { sky: (...a) => { window.__sky.push(a); return true; } } }; 0"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_native_caption_fades_when_the_wash_reaches_the_top_and_with_the_plain_fade(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('.ks-theme')"),
            ev(BRIDGE),
            click(".ks-theme [aria-label='Dark']"),
            ev(DONE),
            ev("window.__sky.at(-1)"),
            {"op": "media", "features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            click(".ks-theme [aria-label='Light']"),
            ev(DONE),
            ev("window.__sky.at(-1)"),
        ],
        scheme="light",
    )
    washed, faded = out["vals"][-3], out["vals"][-1]
    phase, paint, delay, ms = washed
    assert phase == paint == "night"
    # the theme control sits at the bottom of the sidebar: the wash reaches the title bar late, and is across it by the end
    assert 150 < delay < 650 and ms >= 100 and delay + ms <= 650, washed
    assert faded[0] in ("day", "dusk") and faded[2:] == [0, 120], (
        faded
    )  # reduced motion: the plain fade, from the start
