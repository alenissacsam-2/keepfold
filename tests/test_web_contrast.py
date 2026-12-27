# ruff: noqa: E501, F811
"""M28: visible text keeps WCAG AA contrast (4.5:1, 3:1 for large text and form-control edges) in the app and the dashboard,
live and exported, in the day and night sky. Measured from computed styles (the foreground and every ancestor background
composited in order; a gradient is measured at its worst colour stop), so it also covers what axe skips. Text over an image
is not measured."""

import pytest
from _web_dash_helpers import READY, STUB, URL, _snap, home_data, serve
from _web_shell_helpers import run_page, wait
from test_app import call, fakes  # noqa: F401
from test_web_skeleton import live  # noqa: F401

pytestmark = pytest.mark.usefixtures("home", "fakes")

# returns the failing text elements: [ratio, need, fg, bg, tag.class, text]
MEASURE = r"""(() => {
  const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const cache = new Map();
  const rgba = (c) => { if (!cache.has(c)) { cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = c; cv.fillRect(0, 0, 1, 1);
    const d = cv.getImageData(0, 0, 1, 1).data; cache.set(c, [d[0], d[1], d[2], d[3] / 255]); } return cache.get(c); };
  const over = (f, b) => { const a = f[3]; return [0, 1, 2].map((i) => f[i] * a + b[i] * (1 - a)).concat([1]); };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const chain = (el) => { const out = []; for (let e = el; e; e = e.parentElement) out.push(e); return out; };
  const bgOf = (el) => { // the worst-case backdrop: backgrounds composited root down; a gradient forks one candidate per colour stop; an image gives null
    let cands = [[255, 255, 255, 1]];
    if (getComputedStyle(document.documentElement).colorScheme.includes('dark')) cands = [[20, 20, 28, 1]];
    for (const e of chain(el).reverse()) { const s = getComputedStyle(e), op = parseFloat(s.opacity) || 1;
      if (/url\(/.test(s.backgroundImage)) return null;
      const c = rgba(s.backgroundColor); if (c[3] > 0) cands = cands.map((b) => over([c[0], c[1], c[2], c[3] * op], b));
      if (/gradient/.test(s.backgroundImage)) { const stops = (s.backgroundImage.match(/(rgba?|color)\([^)]*\)/g) || []).map(rgba);
        if (stops.length) cands = cands.flatMap((b) => stops.map((c) => over([c[0], c[1], c[2], c[3] * op], b))); } }
    return cands; };
  const opacityOf = (el) => chain(el).reduce((a, e) => a * (parseFloat(getComputedStyle(e).opacity) || 1), 1);
  const visible = (el) => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
    for (const e of chain(el)) { const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden' || e.hasAttribute('inert') && false) return false; }
    return opacityOf(el) > 0.05; };
  const bad = [], seen = new Set(); let n = 0;
  for (const el of document.body.querySelectorAll('*')) {
    if (['SCRIPT', 'STYLE', 'SVG', 'CANVAS', 'OPTION'].includes(el.tagName.toUpperCase())) continue;
    const text = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join(' ').trim();
    if (!text || !visible(el) || el.closest('[disabled],[aria-disabled=true],.sr-only,.visually-hidden')) continue;
    const s = getComputedStyle(el); if (s.webkitTextFillColor && s.webkitTextFillColor !== s.color && rgba(s.webkitTextFillColor)[3] === 0) continue;
    const bgs = bgOf(el); if (!bgs) continue;
    n++;
    const f = rgba(s.color), px = parseFloat(s.fontSize), large = px >= 24 || (px >= 18.66 && parseInt(s.fontWeight, 10) >= 700), need = large ? 3 : 4.5;
    let r = 99, bg = bgs[0], fg = bg;
    for (const b of bgs) { const g = over([f[0], f[1], f[2], f[3] * opacityOf(el)], b), q = ratio(g, b); if (q < r) { r = q; bg = b; fg = g; } }
    if (r < need - 0.005) { const k = (el.className || el.tagName) + '|' + fg + '|' + bg; if (seen.has(k)) continue; seen.add(k);
      bad.push([+r.toFixed(2), need, fg.slice(0, 3).map(Math.round).join(','), bg.slice(0, 3).map(Math.round).join(','), el.tagName.toLowerCase() + '.' + String(el.className).slice(0, 40), text.slice(0, 30)]); }
  }
  for (const el of document.body.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=hidden]), select, textarea')) { // form-control edges: 3:1
    if (!visible(el) || el.disabled) continue; const s = getComputedStyle(el), bgs = bgOf(el); if (!bgs) continue;
    const bc = rgba(s.borderTopColor); if (parseFloat(s.borderTopWidth) < 1 || bc[3] === 0) continue;
    const r = Math.min(...bgs.map((b) => ratio(over(bc, b), b))); if (r < 3) bad.push([+r.toFixed(2), 3, 'border', '', el.tagName.toLowerCase() + '.' + String(el.className).slice(0, 40), el.getAttribute('aria-label') || '']); }
  return { bad, n };
})()"""

DASH = ["#home", "#brain", "#study"]
APP = ["#chat", "#review", "#tonight", "#settings", "#settings/status"]


def _bad(out):
    """The failures; a page where the walk measured under 8 texts fails too (it would pass by measuring nothing)."""
    r = [v for v in out["vals"] if isinstance(v, dict)][-1]
    assert r["n"] >= 8, r["n"]
    return r["bad"]


def test_the_measurer_flags_low_contrast_and_passes_good_text(tmp_path):
    page = "data:text/html,<body style='background:%23fff'>" + "<p>ok text</p>" * 8
    page += "<p style='color:%23999'>pale grey</p><p style='color:%23767676'>edge ok</p>"
    out = run_page(
        tmp_path, page, [wait(200), {"op": "eval", "js": MEASURE}], width=800, height=600
    )
    r = out["vals"][-1]
    assert [b[5] for b in r["bad"]] == ["pale grey"] and r["n"] == 10


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("hash_", DASH)
@pytest.mark.parametrize("sky", ["day", "night"])
def test_dashboard_text_contrast(live, tmp_path, hash_, sky):
    url = (URL % (live.port, live.token)) + f"&sky={sky}" + hash_
    out = run_page(
        tmp_path,
        url,
        [READY, wait(800), {"op": "eval", "js": MEASURE}],
        init=[STUB, serve(home_data())],
        width=1440,
        height=900,
    )
    assert _bad(out) == [], _bad(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("hash_", APP)
@pytest.mark.parametrize("sky", ["day", "night"])
def test_app_text_contrast(live, tmp_path, hash_, sky):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky={sky}" + hash_
    out = run_page(
        tmp_path,
        url,
        [
            {"op": "until", "js": "!!document.querySelector('main h1')", "ms": 8000},
            wait(800),
            {"op": "eval", "js": MEASURE},
        ],
        width=1440,
        height=900,
    )
    assert _bad(out) == [], _bad(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("sky", ["day", "night"])
def test_snapshot_text_contrast(tmp_path, sky):
    f = _snap(tmp_path, home_data())
    out = run_page(
        tmp_path,
        f + f"?sky={sky}#home",
        [READY, wait(800), {"op": "eval", "js": MEASURE}],
        init=[STUB],
        width=1440,
        height=900,
    )
    assert _bad(out) == [], _bad(out)
