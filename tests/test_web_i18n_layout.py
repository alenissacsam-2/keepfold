# ruff: noqa: E501, F811
"""Hindi and Malayalam ship as machine drafts and Malayalam runs long: on every main screen, at the desktop
and the phone size, no text may be clipped by a fixed width and nothing may spill past the page. The same
DOM check runs on each screen (FIT below); KEEPFOLD_SHOTS=<folder> also saves a screenshot of each."""

import os
from pathlib import Path

import pytest
from _web_shell_helpers import CTRL_K, STUB, click, ev, key, live, run_page, until, url, wait  # noqa: F401  (url and live are fixtures)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]
# the screens that carry the most text: Home, Review, Chat/Search, Settings rows, Phone, Devices, Setup (the welcome sheet), the rest
SCREENS = [
    "tonight",
    "setup",
    "chat",
    "status",
    "review",
    "xray",
    "connect",
    "llm",
    "browse",
    "vault",
    "about",
    "appearance",
    "routines",
    "devices",
    "phone",
]
WORST = ["tonight", "setup", "review", "status", "phone", "devices", "appearance"]
SIZES = {"desktop": (1280, 800), "phone": (390, 844)}

# window.__fit() -> the visible things whose text does not fit: clipped by overflow hidden or an ellipsis, past the page edge, or the page itself scrolling sideways
FIT = r"""
window.__fit = () => {
  const out = [], vw = document.documentElement.clientWidth;
  const skip = '[data-user-content],[translate=no],[lang]:not(html),svg,canvas,script,style';
  const name = (e) => (e.id ? '#' + e.id : e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/)[0] : '')) + ' "' + e.textContent.trim().replace(/\s+/g, ' ').slice(0, 30) + '"';
  if (document.documentElement.scrollWidth > vw + 1) out.push('page scrolls sideways ' + document.documentElement.scrollWidth + '>' + vw);
  for (const e of document.body.querySelectorAll('*')) {
    if (e.closest(skip) || !e.checkVisibility({ checkOpacity: false, checkVisibilityCSS: true })) continue;
    const own = [...e.childNodes].some((n) => n.nodeType === 3 && /\p{L}/u.test(n.nodeValue));
    const c = getComputedStyle(e), r = e.getBoundingClientRect();
    if (!own || r.width < 2) continue;
    if (/hidden|clip/.test(c.overflowX) && e.scrollWidth > e.clientWidth + 1) out.push('clipped ' + name(e) + ' ' + e.scrollWidth + '>' + e.clientWidth + (c.textOverflow === 'ellipsis' ? ' (ellipsis)' : ''));
    else if (/hidden|clip/.test(c.overflowY) && e.scrollHeight > e.clientHeight + 2 && e.clientHeight > 0) out.push('tall ' + name(e) + ' ' + e.scrollHeight + '>' + e.clientHeight);
    if (r.right > vw + 1 && !e.closest('[aria-hidden=true],[hidden],.sr-only')) out.push('off page ' + name(e) + ' right ' + Math.round(r.right) + '>' + vw);
  }
  return [...new Set(out)];
};"""


def shots(lang: str, size: str, name: str) -> list[dict]:
    d = os.environ.get("KEEPFOLD_SHOTS")
    if not d:
        return []
    Path(d).mkdir(parents=True, exist_ok=True)
    return [{"op": "shot", "path": str(Path(d) / f"{lang}-{size}-{name}.png")}]


def sweep(tmp_path, url, lang, size, screens):
    w, h = SIZES[size]
    steps = [
        until(
            f"document.documentElement.lang === '{lang}' && !!document.querySelector('main h1')",
            20000,
        ),
        wait(600),
    ]
    for s in screens:
        steps += [
            ev(f"location.hash = '#{s}'; 0"),
            until("!!document.querySelector('main h1')", 8000),
            wait(700),
            ev("window.__fit()"),
            *shots(lang, size, s),
        ]
    out = run_page(
        tmp_path, url + "#tonight", steps, init=[STUB, FIT], width=w, height=h, limit=240
    )
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    return [
        f"{lang} {size} {s}: {f}"
        for s, v in zip(screens, [v for v in out["vals"] if isinstance(v, list)], strict=True)
        for f in v
    ]


def collect(out, labels, lang, size):
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    fits = [v for v in out["vals"] if isinstance(v, list)]
    return [f"{lang} {size} {s}: {f}" for s, v in zip(labels, fits, strict=True) for f in v]


@pytest.mark.parametrize("lang", ["hi", "ml"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_welcome_sheet_dialogs_and_palette_fit(tmp_path, url, monkeypatch, lang, size):
    monkeypatch.setenv("KEEPFOLD_LANG", lang)
    w, h = SIZES[size]
    fit = lambda name: [ev("window.__fit()"), *shots(lang, size, name)]  # noqa: E731
    labels = ["welcome-1", "welcome-2", "welcome-3", "welcome-4", "egress", "palette"]
    steps = [
        until(
            f"document.documentElement.lang === '{lang}' && !!document.querySelector('main h1')",
            20000,
        ),
        wait(500),
        ev("location.hash = '#setup'; 0"),
        until("!!document.querySelector('#welcome-open')", 8000),
        click("#welcome-open"),
        until("!!document.querySelector('#welcome #wg-next')", 8000),
        wait(900),
        *fit("welcome-1"),
    ]
    for n in (2, 3, 4):
        steps += [
            ev("(document.getElementById('wg-next') || {click() {}}).click(); 0"),
            wait(900),
            *fit(f"welcome-{n}"),
        ]
    steps += [
        key("Escape", "Escape", 27),
        wait(600),
        click("#local-badge"),
        until("!!document.querySelector('#egress')", 6000),
        wait(600),
        *fit("egress"),
        key("Escape", "Escape", 27),
        until("!document.querySelector('#egress')", 4000),
        CTRL_K,
        until("!!document.querySelector('.apal')", 4000),
        wait(400),
        *fit("palette"),
    ]
    out = run_page(tmp_path, url + "#setup", steps, init=[STUB, FIT], width=w, height=h, limit=240)
    found = collect(out, labels, lang, size)
    assert not found, "\n".join(found)


@pytest.mark.parametrize("lang", ["hi", "ml"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_dashboard_tabs_fit(tmp_path, live, monkeypatch, lang, size):
    monkeypatch.setenv("KEEPFOLD_LANG", lang)
    w, h = SIZES[size]
    steps = [until("!!document.querySelector('#view-home h1')", 20000), wait(900)]
    for tab in ("home", "brain", "study"):
        steps += [
            ev(f"location.hash = '#{tab}'; 0"),
            until(f"!!document.querySelector('#view-{tab}')", 8000),
            wait(1200),
            ev("window.__fit()"),
            *shots(lang, size, "dash-" + tab),
        ]
    out = run_page(
        tmp_path,
        f"http://127.0.0.1:{live.port}/?t={live.token}",
        steps,
        init=[FIT],
        width=w,
        height=h,
        limit=240,
    )
    found = collect(out, ["dash-home", "dash-brain", "dash-study"], lang, size)
    assert not found, "\n".join(found)


@pytest.mark.parametrize("lang", ["hi", "ml"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_no_screen_clips_or_spills_text(tmp_path, url, monkeypatch, lang, size):
    monkeypatch.setenv("KEEPFOLD_LANG", lang)
    found = sweep(tmp_path, url, lang, size, SCREENS if os.environ.get("KEEPFOLD_SHOTS") else WORST)
    assert not found, "\n".join(found)


def test_the_fit_check_sees_a_clipped_label_and_a_spill(tmp_path, live):
    out = run_page(
        tmp_path,
        f"http://127.0.0.1:{live.port}/capture?t={live.token}",
        [
            until("!!document.getElementById('cap')", 15000),
            ev("""(() => { const d = document.createElement('div');
          d.innerHTML = '<button>Far too long for its box</button><p>Fits</p><p>Spills over the right edge</p>';
          document.body.append(d);
          const [b, , p] = d.children;
          Object.assign(b.style, { whiteSpace: 'nowrap', width: '30px', overflow: 'hidden', display: 'block' });
          Object.assign(p.style, { position: 'absolute', left: (innerWidth - 20) + 'px', whiteSpace: 'nowrap' });
          return 0; })()"""),
            ev("window.__fit()"),
        ],
        init=[FIT],
        limit=100,
    )
    found = out["vals"][2]
    assert any(f.startswith("clipped") for f in found) and any(
        f.startswith("off page") for f in found
    ), found
