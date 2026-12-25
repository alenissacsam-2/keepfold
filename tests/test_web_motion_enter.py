# ruff: noqa: E501, F811
"""Premium UI, entry motion, in the real browser: the counts roll up when Home first draws and again on each return to it (once, never while the person stays), the
tiles of a page arrive staggered, a screen reader hears each number once, and under reduced motion the numbers and tiles fade in with no movement. The shared setup is
in _web_dash_home_tiles_helpers.py."""

import pytest
from _web_dash_helpers import E, run, url  # noqa: F401  (a fixture)
from _web_dash_home_tiles_helpers import ASKED, HOME, NEEDS, student
from _web_shell_helpers import until, wait
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_dash_home import app
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

# Watches from the first frame: how many leaving digits the Due count made (one per rolled digit), what each arriving tile's animation was and when each started.
WATCH = """
window.__w = { rolls: 0, tiles: [], t0: performance.now() };
new MutationObserver((ms) => {
  for (const m of ms) {
    for (const n of m.addedNodes) if (n.nodeType === 1 && n.closest('.hm-due')) window.__w.rolls += (n.matches('.k-roll-out') ? 1 : 0) + n.querySelectorAll('.k-roll-out').length;
    if (m.type === 'attributes' && m.attributeName === 'data-in' && m.target.hasAttribute('data-in')) {
      const s = getComputedStyle(m.target);
      window.__w.tiles.push({ cls: m.target.className.split(' ')[0], ed: m.target.style.getPropertyValue('--ed'), name: s.animationName, translate: s.translate });
    }
  }
}).observe(document, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-in'] });
"""
DUE = "document.querySelector('.hm-due .k-roll')"
READY = HOME + " && !!" + DUE


def go(h: str) -> str:
    return "(() => { location.hash = '" + h + "'; return 1; })()"


def test_home_counts_roll_on_the_first_draw_and_on_each_return_but_never_while_the_person_stays(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            E("first", "window.__w.rolls"),
            E("label", f"{DUE}.getAttribute('aria-label')"),
            E(
                "sr",
                f"[{DUE}.getAttribute('role'), [...{DUE}.querySelectorAll('.k-roll-d')].every((d) => d.getAttribute('aria-hidden') === 'true'), document.querySelectorAll('.hm-due [aria-label=\"' + {DUE}.getAttribute('aria-label') + '\"]').length]",
            ),
            wait(1200),
            E("stayed", "window.__w.rolls"),
            E("to_brain", go("#brain")),
            wait(500),
            E("away", "window.__w.rolls"),
            E("back", go("#home")),
            wait(
                1900
            ),  # the count-up takes 1.2 s after its 160 ms wait and 240 ms of stagger at most
            E("returned", "window.__w.rolls"),
            E("label2", f"{DUE}.getAttribute('aria-label')"),
            E(
                "flags",
                "[document.querySelectorAll('[data-in]').length, document.querySelectorAll('.k-roll-out').length]",
            ),
        ],
        init=app(student(), NEEDS + ASKED + WATCH),
    )
    v = out["by"]
    assert v["first"] >= 1  # the first draw rolled the Due digit up from 0
    assert v["label"] == "5" and v["sr"] == [
        "img",
        True,
        1,
    ]  # one spoken number, its digits hidden from a screen reader
    assert (
        v["stayed"] == v["first"] and v["away"] == v["first"]
    )  # staying, or being on another page, rolls nothing more
    assert v["returned"] == v["first"] + 1  # the return rolled it once
    assert v["label2"] == "5" and v["flags"] == [0, 0]  # and everything has settled again
    assert out["errors"] == [] and out["csp"] == []


def test_the_tiles_of_a_page_arrive_unevenly_and_inside_four_hundred_ms(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            wait(900),  # the launch's own cascade (test_web_launch.py) has played
            E("n0", "window.__w.tiles.length"),
            E("go", go("#brain")),
            wait(300),
            E("back", go("#home")),
            wait(900),
            E("w", "window.__w.tiles"),
        ],
        init=app(student(), NEEDS + ASKED + WATCH),
    )
    tiles = out["by"]["w"][out["by"]["n0"] :]  # the return to Home, not the launch
    delays = [int(t["ed"].removesuffix("ms")) for t in tiles if t["ed"]]
    assert delays, tiles
    firstpass = delays[: delays.index(0, 1)] if 0 in delays[1:] else delays
    steps = [b - a for a, b in zip(firstpass, firstpass[1:], strict=False) if b > a]
    assert all(30 <= s <= 70 for s in steps) and len(set(steps)) > 1  # uneven gaps of 30 to 70 ms
    assert max(delays) + 200 < 400  # the last tile has landed in under 400 ms
    assert {t["name"] for t in tiles} == {"k-arrive"} and {t["translate"] for t in tiles} <= {
        "0px 8px",
        "none",
    }


def test_reduced_motion_shows_the_numbers_and_tiles_with_a_fade_and_no_movement(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(READY),
            E("w", "window.__w"),
            E("label", f"{DUE}.getAttribute('aria-label')"),
            E("back", go("#brain")),
            wait(300),
            E("again", go("#home")),
            wait(900),
            E("w2", "window.__w"),
        ],
        init=app(student(), NEEDS + ASKED + WATCH),
        reduced=True,
    )
    for k in ("w", "w2"):
        w = out["by"][k]
        assert w["rolls"] == 0  # no leaving digit: nothing rolls
        assert {t["name"] for t in w["tiles"]} <= {"k-fade-in"}  # the tiles fade, never rise
        assert {t["ed"] for t in w["tiles"]} <= {""}  # and none waits for its neighbour
    assert out["by"]["label"] == "5"
    assert out["errors"] == [] and out["csp"] == []
