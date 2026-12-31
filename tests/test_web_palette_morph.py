# ruff: noqa: E501, F811
"""G6: the app palette grows out of the sidebar's search pill and goes back into it (web/src/morph.ts), read frame by frame in headless Chrome.
A pointer on the pill: the box starts at the pill's rect, its width leads its height, nothing overshoots, the contents fade in late, and it closes back
into the pill. A key or reduced motion: the box never moves, it only fades. The animations are frozen as they start and then set to chosen times, so the
numbers do not depend on how busy the machine is. Set KEEPFOLD_FILM_DIR to also write a six-frame filmstrip of the opening."""

import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    CTRL_K,
    NEEDS,
    READY,
    STUB,
    click,
    ev,
    run_page,
    until,
    url,
    wait,
)
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

# freeze every animation of the palette (and its scrim) at its first frame as it starts, so a test can set its clock: element.animate is wrapped
# (the box's own morph starts before the first frame, which a busy or software-rendered browser may draw hundreds of ms late), and the CSS transitions are caught per frame
FREEZE = """(() => {
  window.__held = [];
  const animate = Element.prototype.animate;
  Element.prototype.animate = function (...args) {
    const a = animate.apply(this, args);
    if (this.closest('.apal, .apal-scrim')) { a.pause(); a.currentTime = 0; window.__held.push(a); }
    return a;
  };
  const hold = () => { for (const a of document.getAnimations()) { const e = a.effect && a.effect.target; if (a.timeline === document.timeline && e && e.closest && e.closest('.apal, .apal-scrim') && !window.__held.includes(a)) { a.pause(); a.currentTime = 0; window.__held.push(a); } } requestAnimationFrame(hold); };
  requestAnimationFrame(hold); return 1;
})()"""
# the palette's box at each of these milliseconds into its animations: [ms, left, top, width, height, box opacity, input opacity]
SAMPLE = """(() => {
  const out = [];
  for (let ms = 0; ms <= 300; ms += 10) {
    for (const a of window.__held) a.currentTime = ms;
    const b = document.querySelector('.apal'), r = b.getBoundingClientRect(), i = b.querySelector('.apal-input');
    out.push([ms, r.left, r.top, r.width, r.height, +getComputedStyle(b).opacity, i ? +getComputedStyle(i).opacity : -1]);
  }
  return out;
})()"""
# watch the palette from the moment it exists, a frame at a time, until it has been there 500 ms and drawn a few frames
# (a loaded machine can stall one frame past 500 ms, which left only 2 frames to compare)
WATCH = """(() => {
  const w = window.__watch = { frames: 0, rects: 0, moving: [], done: false }, seen = new Set(); let t0 = null;
  const tick = (now) => {
    const b = document.querySelector('.apal');
    if (b) {
      t0 ??= now; w.frames++;
      const r = b.getBoundingClientRect(); seen.add([r.left, r.top, r.width, r.height].map(Math.round).join());
      for (const a of b.getAnimations({ subtree: true })) for (const k of a.effect.getKeyframes()) for (const p of Object.keys(k)) if (/transform|translate|scale|rotate|clipPath|^(left|top|width|height)$/.test(p)) w.moving.push(p);
      w.rects = seen.size;
      if (now - t0 > 500 && w.frames > 5) { w.done = true; return; }
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick); return 1;
})()"""
PILL = "(() => { const r = document.querySelector('.ks-search').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()"


def on_the_pill(first, pill) -> bool:
    """Frame 0 of the opening is the pill's rect as the click found it: the pill answers a press by shrinking to 97% about its centre
    (shell.css `.ks-search:active`) and is on its way back when the palette measures it, so any scale from 0.97 to 1 is the pill."""
    s = first[3] / pill[2]
    return (
        0.969 <= s <= 1.001
        and abs(first[4] - pill[3] * s) < 1.5
        and abs(first[1] - (pill[0] + pill[2] * (1 - s) / 2)) < 1.5
        and abs(first[2] - (pill[1] + pill[3] * (1 - s) / 2)) < 1.5
    )


OPEN_UP = until("!!document.querySelector('.apal-input')")
ROW = ".apal-row:nth-of-type(1)"  # "Add a note": it posts, it does not leave the page


def _run(tmp_path, url, steps, **cfg):
    return run_page(
        tmp_path, url + "#status", steps, init=[STUB, NEEDS], width=1280, height=800, **cfg
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pointer_opens_the_palette_out_of_the_pill_with_a_squish_and_no_overshoot(tmp_path, url):
    out = _run(
        tmp_path, url, [READY, ev(PILL), ev(FREEZE), click(".ks-search"), OPEN_UP, ev(SAMPLE)]
    )
    pill, rec = out["vals"][1], out["vals"][-1]
    first, last = rec[0], rec[-1]
    w, h = last[3], last[4]
    # frame 0 is the pill's rect; the last frame is the box's own place
    assert on_the_pill(first, pill), (first, pill)
    assert w > pill[2] * 1.5 and h > 200 and last[5] == 1 and last[6] == 1
    assert all(f[3] <= w + 0.6 and f[4] <= h + 0.6 for f in rec), (
        "overshoot"
    )  # critically damped: it never passes its place
    assert all(
        b[3] >= a[3] - 0.01 and b[4] >= a[4] - 0.01 for a, b in zip(rec, rec[1:], strict=False)
    ), "monotonic"
    # the width leads and the height lags: somewhere in the middle the width has come further than the height
    lead = [
        ((f[3] - first[3]) / (w - first[3])) - ((f[4] - first[4]) / (h - first[4]))
        for f in rec[1:-1]
    ]
    assert max(lead) > 0.04, lead
    # the contents fade in late: while the box is under a third grown the input is invisible, and it is still partial after the box has settled in size
    early = [f for f in rec if (f[4] - first[4]) / (h - first[4]) < 0.33]
    assert early and all(f[6] < 0.05 for f in early), early
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pointer_closes_the_palette_back_into_the_pill(tmp_path, url):
    out = _run(
        tmp_path,
        url,
        [
            READY,
            ev(PILL),
            click(".ks-search"),
            OPEN_UP,
            wait(800),
            ev(FREEZE),
            click(ROW),
            wait(100),
            ev(SAMPLE),
        ],
    )
    pill, rec = out["vals"][1], out["vals"][-1]
    first, end = rec[0], [f for f in rec if f[0] <= 180][-1]
    assert first[4] > 200 and first[5] == 1, first  # it starts as the full box
    assert (
        abs(end[3] - pill[2]) < 1.5
        and abs(end[4] - pill[3]) < 1.5
        and abs(end[1] - pill[0]) < 1.5
        and abs(end[2] - pill[1]) < 1.5
    ), (end, pill)  # it lands on the pill
    assert end[5] == 0, "and fades out as it lands"
    assert all(b[4] <= a[4] + 0.01 for a, b in zip(rec, rec[1:], strict=False)), "monotonic"
    assert rec[7][6] == 0 and rec[7][4] > end[4] * 3, (
        "the contents are gone (70 ms) while the box is still big"
    )
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("how", ["key", "reduced"])
def test_a_key_or_reduced_motion_only_fades_the_palette(tmp_path, url, how):
    if how == "key":
        out = _run(
            tmp_path,
            url,
            [READY, ev(WATCH), CTRL_K, until("window.__watch.done"), ev("window.__watch")],
        )
    else:
        out = _run(
            tmp_path,
            url,
            [
                READY,
                ev(WATCH),
                click(".ks-search"),
                until("window.__watch.done"),
                ev("window.__watch"),
            ],
            reduced=True,
        )
    w = out["vals"][-1]
    # every frame the box is the same size and in the same place, and nothing but opacity (and colours) animates on it or in it
    assert w["frames"] > 2 and w["rects"] == 1, w
    assert not w["moving"], w
    assert out["errors"] == []


FILM_MS = [0, 30, 70, 120, 180, 280]


def _at(ms: int) -> dict:
    return ev(
        f"(() => {{ for (const a of window.__held) a.currentTime = {ms}; return window.__held.length; }})()"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("scheme", "width", "height", "opener"),
    [
        ("light", 1280, 800, ".ks-search"),
        ("dark", 1280, 800, ".ks-search"),
        ("light375", 375, 812, ".ks-iconbtn[aria-label='Search or do']"),
    ],
)
def test_the_opening_filmstrip(tmp_path, url, scheme, width, height, opener):
    film = os.environ.get("KEEPFOLD_FILM_DIR")
    if not film:
        pytest.skip("set KEEPFOLD_FILM_DIR to write the filmstrip")
    d = Path(film)
    d.mkdir(parents=True, exist_ok=True)
    name = os.environ.get("KEEPFOLD_FILM_NAME", "after")
    steps = [READY, ev(FREEZE), click(opener), OPEN_UP, wait(150)]
    for i, ms in enumerate(FILM_MS):
        steps += [
            _at(ms),
            wait(60),
            {"op": "shot", "path": str(d / f"{name}-{scheme}-{i + 1}-{ms}ms.png")},
        ]
    run_page(
        tmp_path,
        url + "#status",
        steps,
        init=[STUB, NEEDS],
        width=width,
        height=height,
        scheme=scheme[:5],
    )
