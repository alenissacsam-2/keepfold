# ruff: noqa: E501, F811
"""The Brain's chrome (web/src/dash/brain/Bar.tsx, Stage3D.tsx, Drawer.tsx, glide.ts and dash/brain.css), the premium pass G1:
the look-quality menu is a solid sheet over the stage's names, the filter is one round button that opens leftwards beside the title and folds back, a control a click
moved glides (and does not under reduced motion), and the card keeps clear of the key under it.
Skipped without node 22+ or a Chromium browser."""

import re
from pathlib import Path

import pytest
from _web_dash_helpers import run
from test_web_dash_brain import big, demo, snap  # noqa: F401  (fixtures)

CSS = (Path(__file__).resolve().parents[1] / "web" / "src" / "dash" / "brain.css").read_text(
    encoding="utf-8"
)
READY = [
    {
        "op": "until",
        "js": "!!document.querySelector('.brain-host [role=application]')",
        "ms": 20000,
    },
    {"op": "wait", "ms": 700},
]
CLEAR = ".bk-row .k-chip[aria-label^='Clear the filter']"
ESC = {"op": "key", "key": "Escape", "code": "Escape", "vk": 27}
# the filter's clip and icon transitions are over (a slow runner takes longer than any fixed wait)
SETTLED = {
    "op": "until",
    "js": "(() => { const f = document.querySelector('.bk-filter'); return f.querySelector('.bk-fbox').getAnimations().length + f.querySelector('.bk-ficon').getAnimations().length === 0; })()",
    "ms": 5000,
}

# the menu's own box, hit-tested at its four corners (inside the radius) and its centre, from the top of the paint order down
MENU = """(() => {
  const pop = document.querySelector('.bk-more-pop'), r = pop.getBoundingClientRect(), host = document.querySelector('.brain-host'), pos = pop.closest('.bk-more-pos');
  const pts = [[r.left + 14, r.top + 14], [r.right - 14, r.top + 14], [r.left + 14, r.bottom - 14], [r.right - 14, r.bottom - 14], [r.left + r.width / 2, r.top + r.height / 2]];
  const hit = pts.map(([x, y]) => document.elementsFromPoint(x, y));
  const labels = [...document.querySelectorAll('.brain-host svg text, .bk-pill')];
  const under = labels.filter((e) => { const b = e.getBoundingClientRect(); return b.right > r.left && b.left < r.right && b.bottom > r.top && b.top < r.bottom; }).length;
  return { top: hit.map((l) => !!l[0] && pop.contains(l[0])), labelFirst: hit.map((l) => { const i = l.findIndex((e) => pop.contains(e)), j = l.findIndex((e) => e.closest('.brain-host svg')); return j >= 0 && (i < 0 || j < i); }),
    bg: getComputedStyle(pop).backgroundColor, hostZ: getComputedStyle(host).zIndex, hostPos: getComputedStyle(host).position, posZ: +getComputedStyle(pos).zIndex, under, w: r.width }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_look_menu_is_a_night_glass_sheet_above_every_label_by_day_and_night(
    tmp_path, big, scheme
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            *READY,
            {"op": "click", "sel": ".bk-look-btn"},
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "menu", "js": MENU},
        ],
        scheme=scheme,
        width=1280,
        height=800,
    )
    v = out["by"]["menu"]
    assert all(v["top"]), v  # the menu answers at each corner and at its centre: nothing is over it
    assert not any(v["labelFirst"]), v  # and no label of the stage comes before it in the hit order
    # glass: a tint of the stage's card (rgb or rgba), blurred, so a name under it is soft
    assert re.fullmatch(r"rgba?\(\d+, \d+, \d+(, [0-9.]+)?\)", v["bg"]), v["bg"]
    # the engine's names are their own, lowest stacking layer; the menu's positioner sits above the stage's chrome
    assert v["hostPos"] == "absolute" and v["hostZ"] == "0" and v["posZ"] >= 8, v
    assert out["errors"] == []


def test_the_pointer_tag_is_opaque_and_every_stage_popup_has_a_solid_background():
    tip = re.search(r"\.bk-tip \{[^}]*\}", CSS).group(0)
    assert (
        "background: rgb(var(--gc))" in tip
        and "/ 0." not in tip.split("background:")[1].split(";")[0]
    )
    pop = re.search(r"\.bk-more-pop \{[^}]*\}", CSS).group(0)
    assert "background: var(--cardbg)" in pop


SHAPE = """(() => {
  const f = document.querySelector('.bk-filter'), box = f.querySelector('.bk-fbox'), slot = document.querySelector('.bk-fslot').getBoundingClientRect(), due = document.querySelector('.bk-due').getBoundingClientRect();
  const at = (x, y) => !!document.elementFromPoint(x, y)?.closest('.bk-filter'), y = slot.top + 23;
  return { open: f.hasAttribute('data-open'), on: f.hasAttribute('data-on'), clip: getComputedStyle(box).clipPath, moving: box.getAnimations().length + f.querySelector('.bk-ficon').getAnimations().length,
    btn: at(slot.right - 23, y), reach: at(slot.right - 200, y), overDue: at(due.left + due.width / 2, due.top + 20),
    chips: [...document.querySelectorAll('.bk-row .k-chip[aria-label^=\"Clear the filter\"]')].map((e) => e.textContent) }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_filter_is_a_round_button_that_opens_leftwards_on_focus_and_folds_back_when_empty(
    tmp_path, big
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            *READY,
            {"op": "eval", "as": "shut", "js": SHAPE},
            # the transitions the click starts are counted as they start: read a moment later, a slow machine's would be over
            {
                "op": "eval",
                "js": "window.__ran = []; document.addEventListener('transitionrun', (e) => window.__ran.push(e.target.tagName + ' ' + e.propertyName), true); 0",
                "skip": True,
            },
            {"op": "click", "sel": ".bk-fslot"},
            {"op": "eval", "as": "opening", "js": SHAPE},
            SETTLED,
            {"op": "eval", "as": "open", "js": SHAPE},
            {"op": "eval", "as": "ran", "js": "window.__ran"},
            ESC,
            SETTLED,
            {"op": "eval", "as": "folded", "js": SHAPE},
            # with a query typed and the field left: a button that is pressed, and a chip that says what the filter is
            {"op": "click", "sel": ".bk-fslot"},
            {
                "op": "eval",
                "js": "(() => { const e = document.querySelector('#bk-filter'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, 'memory 1'); e.dispatchEvent(new Event('input', { bubbles: true })); e.blur(); return 1; })()",
            },
            SETTLED,
            {"op": "eval", "as": "kept", "js": SHAPE},
            {"op": "click", "sel": CLEAR},
            SETTLED,
            {"op": "eval", "as": "cleared", "js": SHAPE},
        ],
        width=1280,
        height=800,
    )
    v = out["by"]
    s, o, f = v["shut"], v["open"], v["folded"]
    # shut: a 46 px circle's clip; only the button's own place is the filter, the free room at its left and the tools beside it are not
    assert (
        not s["open"]
        and "round 23px" in s["clip"]
        and s["btn"]
        and not s["reach"]
        and not s["overDue"]
    ), s
    # the click started a clip transition and the funnel's glide (the reveal is animated, no layout moves), and it settled open: the field reaches left over the free room, never over the tools
    assert v["opening"]["open"] and len(v["ran"]) >= 2, (v["opening"], v["ran"])
    assert o["open"] and o["reach"] and o["btn"] and not o["overDue"] and o["clip"] != s["clip"], o
    # Esc clears and folds: the same shut state again
    assert not f["open"] and f["clip"] == s["clip"] and not f["reach"], f
    # a filter that is on keeps the button shut but pressed, with a chip for it; the chip clears it
    k = v["kept"]
    assert (
        not k["open"]
        and k["on"]
        and k["clip"] == s["clip"]
        and len(k["chips"]) == 1
        and "memory 1" in k["chips"][0]
    ), k
    assert not v["cleared"]["on"] and v["cleared"]["chips"] == [], v["cleared"]
    assert out["errors"] == []


GLIDE = "(async () => { const e = document.querySelector('.bk-filter'); for (let i = 0; i < 12 && !e.getAnimations().length; i++) await new Promise((r) => setTimeout(r, 25)); return e.getAnimations().length; })()"
OPEN_CLUSTER = [
    {"op": "click", "sel": ".bk-top-clusters li:nth-child(1) .bk-link"},
    {"op": "until", "js": "!!document.querySelector('#bk-drawer')", "ms": 8000},
    {"op": "wait", "ms": 500},
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True])
def test_a_control_a_click_moved_glides_to_its_new_place_and_only_jumps_under_reduced_motion(
    tmp_path, big, reduced
):
    """Open a cluster's List: a chip joins the row, so the filter's button (the row's left end) moves left. It glides by a transform animation, not under reduced motion."""
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            *READY,
            *OPEN_CLUSTER,
            {
                "op": "eval",
                "as": "x0",
                "js": "document.querySelector('.bk-filter').getBoundingClientRect().left",
            },
            {"op": "click", "sel": "#bk-drawer .bk-acts .k-btn:last-child"},
            {"op": "eval", "as": "glide", "js": GLIDE},
            {
                "op": "eval",
                "as": "kind",
                "js": "[...document.querySelector('.bk-filter').getAnimations()].map((a) => a.constructor.name + ':' + Object.keys(a.effect.getKeyframes()[0]).filter((k) => !['offset', 'easing', 'composite', 'computedOffset'].includes(k)).join())",
            },
            {"op": "wait", "ms": 500},
            {
                "op": "eval",
                "as": "x1",
                "js": "document.querySelector('.bk-filter').getBoundingClientRect().left",
            },
            {
                "op": "eval",
                "as": "chip",
                "js": "document.querySelectorAll('.bk-row .k-chip[aria-label^=\"Clear the filter\"]').length",
            },
        ],
        width=1280,
        height=800,
        reduced=reduced,
    )
    v = out["by"]
    assert v["chip"] == 1 and v["x1"] < v["x0"] - 20, (
        v
    )  # the chip joined the row and moved the button
    if reduced:
        assert v["glide"] == 0, v
    else:
        assert v["glide"] >= 1 and all(k.endswith(":transform") for k in v["kind"]), v
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pick_moves_no_header_control_and_the_card_keeps_clear_of_the_key_and_leaves_with_a_fade(
    tmp_path, big
):
    box = "(q) => { const r = document.querySelector(q).getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]; }"
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            *READY,
            {
                "op": "eval",
                "as": "before",
                "js": f"(({box})('.bk-seg').concat(({box})('.bk-filter')))",
            },
            {"op": "click", "sel": ".bk-top-clusters li:nth-child(1) .bk-link"},
            {"op": "until", "js": "!!document.querySelector('#bk-drawer')", "ms": 8000},
            {"op": "wait", "ms": 600},
            {
                "op": "eval",
                "as": "after",
                "js": f"(({box})('.bk-seg').concat(({box})('.bk-filter')))",
            },
            {
                "op": "eval",
                "as": "stack",
                "js": f"[({box})('#bk-drawer'), ({box})('.bk-legend'), ({box})('.bk-tools')]",
            },
            {
                # the exit lasts a fraction of a second and the runner's round trip between two ops can
                # outlast it (Windows CI): an observer records the card the moment it starts to leave
                "op": "eval",
                "as": "watch",
                "js": "(() => { window.__leaving = null; new MutationObserver((_, o) => { const d = document.querySelector('#bk-drawer[data-leaving]'); if (d) { window.__leaving = [d.hasAttribute('data-leaving'), d.inert, d.getAnimations().length]; o.disconnect(); } }).observe(document.body, { subtree: true, attributes: true, childList: true, attributeFilter: ['data-leaving'] }); return true; })()",
            },
            {"op": "click", "sel": "#bk-drawer .bk-x"},
            {"op": "until", "js": "window.__leaving !== null", "ms": 3000},
            {"op": "eval", "as": "leaving", "js": "window.__leaving"},
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "gone", "js": "!document.querySelector('#bk-drawer')"},
        ],
        width=1280,
        height=800,
    )
    v = out["by"]
    assert v["before"] == v["after"], v  # nothing in the header moved for the pick
    card, key, tools = v["stack"]
    assert card[3] <= key[1] and tools[3] <= card[1], v[
        "stack"
    ]  # the card ends above the key, and starts below the one-line tools
    assert v["leaving"] == [True, True, 1] and v["gone"] is True, v["leaving"]
    assert out["errors"] == []


# ---- the brain frame and the HUD (Stage3D.tsx edges(), camera.ts stageSafe, Legend.tsx, brain.css .bk-pull) ----
HUD = """(() => {
  const q = (s) => document.querySelector(s), box = (s) => { const e = q(s); return e && e.getBoundingClientRect(); }, vis = (s) => { const e = q(s); return !!e && e.getClientRects().length > 0; };
  const st = box('.bk-stage3d'), rails = box('.bk-rails'), pull = box('.bk-pull'), zoom = box('.bk-rail'), body = box('.bk-key-body'), b = q('.brain-host').kfBrain;
  const apart = (a, c) => a && c && (a.right + 8 <= c.left || c.right + 8 <= a.left || a.bottom + 8 <= c.top || c.bottom + 8 <= a.top); // 8 px of air: touching is not apart
  return { safe: b.safe, ext: b.extent, stageLeft: st.left, railsRight: rails.right, railsOpen: !q('.bk-rails').hasAttribute('data-folded'),
    pillShown: vis('.bk-legend > .bk-key-toggle'), cardShown: vis('.bk-key-body'), pullApart: apart(pull, zoom), pull: pull && [pull.left, pull.top, pull.right, pull.bottom], zoom: [zoom.left, zoom.top, zoom.right, zoom.bottom],
    focus: document.activeElement.className }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_brain_is_framed_beside_the_open_rails_and_the_key_has_one_control_at_a_time(
    tmp_path, big
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            *READY,
            {"op": "eval", "as": "open", "js": HUD},  # a first visit: the key opens on its own
            {"op": "click", "sel": ".bk-key-head"},
            {"op": "wait", "ms": 700},
            {"op": "eval", "as": "folded", "js": HUD},
            {
                "op": "click",
                "sel": ".bk-rails-toggle",
            },  # the rails fold: the brain may use their room
            {"op": "wait", "ms": 700},
            {"op": "eval", "as": "railFolded", "js": HUD},
            {"op": "click", "sel": ".bk-legend > .bk-key-toggle"},
            {"op": "wait", "ms": 700},
            {"op": "eval", "as": "reopened", "js": HUD},
        ],
        width=1440,
        height=900,
    )
    v = out["by"]
    for name in ("open", "folded"):
        s = v[name]
        assert s["railsOpen"], name
        # the framed stage starts at or right of the rails' right edge, and the picture the engine frames stays out from under them
        assert s["safe"]["left"] >= s["railsRight"] - s["stageLeft"], s
        assert s["ext"][0] >= s["safe"]["left"] - 6, s
        assert s["pullApart"], (
            name,
            s["pull"],
            s["zoom"],
        )  # the pull tab and the zoom rail do not touch
    assert (
        v["open"]["cardShown"] and not v["open"]["pillShown"]
    )  # the pill is gone while its card is open
    assert v["open"]["safe"]["right"] >= 352 + 24  # and the brain is framed beside the card
    assert v["folded"]["pillShown"] and not v["folded"]["cardShown"]
    assert v["folded"]["safe"]["right"] == 88
    assert "bk-key-toggle" in v["folded"]["focus"]  # focus followed the control that was pressed
    assert v["railFolded"]["safe"]["left"] == 0  # a folded rails chip is not a wall
    assert v["reopened"]["cardShown"] and not v["reopened"]["pillShown"]
    assert "bk-key-head" in v["reopened"]["focus"]
    assert out["errors"] == []
