# ruff: noqa: E501, F811
"""(done bar 4): the pseudo-language sweep. With KEEPFOLD_PSEUDO=1 and KEEPFOLD_LANG=qps every string
that goes through the table reads `[accented text~~~]`, 40% longer. One headless browser per page (the app, the
dashboard, Quick capture) walks every section, tab, the palette and each dialog the harness can reach, and
collects (a) every visible text node outside user content that is not bracketed, a string that missed the table,
and (b) every button, sidebar item, tab or dialog title whose text overflows its box or is clipped. All offenders
are listed in one failure, not the first.

User content (a note's title and body, chat text, release notes, a path, a command, the server's English-only
lists) is skipped in three ways: a `data-user-content` or `translate=no` container, an element with its own `lang`
(A1's containers, the picker's endonyms), and text that came in an /api answer (DATA below) and is not also a
string of the table: a string that is both ("Profile" the page, "Profile" the word) must sit in a marked container.
The same helpers take the screenshots (KEEPFOLD_SHOTS=<folder>: `<lang>-<section>.png`, 1280x800, hi and ml)."""

import json
import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    CTRL_K,
    SECTION_IDS,
    STUB,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

from keepfold import i18n

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]
TABS = ["home", "brain", "study"]

# window.__sweep(label, root) -> {label, text: [unbracketed visible text], over: [overflowing controls]}
SWEEP = r"""
const DATE = /^((\p{L}{2,9}\.?,? )?\d{1,2} \p{L}{3,9}\.?( \d{4})?|\p{L}{3,9}\.? \d{4})$/u;  // [weekday] day month [year], or month year (Then and now chips)
window.__sweep = (label, root = 'body') => {  // root: a selector, to judge one dialog and not the page behind it
  if (!document.querySelector(root)) return { label, text: ['no element for ' + root], over: [] };
  const skip = 'script,style,noscript,svg,canvas,textarea,kbd,[data-user-content],[translate=no],[lang]:not(html)';
  const visible = (e) => e.checkVisibility({ checkOpacity: false, checkVisibilityCSS: true }) && e.getClientRects().length > 0;
  let texts = 0, ctls = 0, wrapOff = 0;
  const text = [], over = [], seen = new Set(), blob = (window.__data || []).join('\n'), keys = new Set(window.__keys || []);
  const w = document.createTreeWalker(document.querySelector(root), NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode());) {
    const s = n.nodeValue.trim().replace(/\s+/g, ' '), p = n.parentElement;
    if (!s || !/\p{L}/u.test(s) || !p || p.closest(skip) || !visible(p)) continue;
    texts++;
    // bracketed, a part of a bracketed string, or the digits around a bracketed month name
    if (s.startsWith('[') || s.endsWith(']') || !/\p{L}/u.test(s.replace(/\[[^\]]*\]/g, ''))) continue;
    if ((blob.includes(s) && !keys.has(s))) continue;  // what the server sent and the table does not hold
    if (DATE.test(s)) continue;  // a day Intl wrote ("Tue 22 Dec"): never in the table, and whether it shows depends on when the screen's data landed
    // a bracketed sentence cut by inline parts ("[Press ", <kbd>Ctrl</kbd>, "~~]"): the node sits inside a bracket opened earlier in a block near it
    let a = p, whole = false;
    for (let i = 0; i < 4 && a && a !== document.body && !whole; i++, a = a.parentElement) {
      const m = document.createTreeWalker(a, NodeFilter.SHOW_TEXT);
      let depth = 0;
      for (let x; (x = m.nextNode()) && x !== n;) depth += (x.nodeValue.match(/\[/g) || []).length - (x.nodeValue.match(/\]/g) || []).length;
      whole = depth > 0;
    }
    if (!whole) text.push(s.slice(0, 80) + '  @ ' + p.tagName.toLowerCase() + (p.className ? '.' + String(p.className).split(' ')[0] : '') + ' in #' + (p.closest('[id]') || {}).id);
  }
  const ctl = 'button,[role=button],[role=tab],[role=menuitem],[role=option],.ks-side a,[role=dialog] h1,[role=dialog] h2,[role=dialog] h3,[role=dialog] [id$=title]';
  for (const e of document.querySelector(root).querySelectorAll(ctl)) {
    if (!visible(e) || e.closest('[data-user-content],[translate=no],[lang]:not(html)') || seen.has(e)) continue;
    seen.add(e); ctls++;
    const c = getComputedStyle(e), name = (e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + String(e.className).split(' ')[0]) + ' "' + e.textContent.trim().slice(0, 40) + '"';
    if (/nowrap/.test(c.whiteSpace)) wrapOff++;
    if (e.clientWidth > 2 && /nowrap|pre$/.test(c.whiteSpace) && e.scrollWidth > e.clientWidth + 1) over.push(name + ' wide ' + e.scrollWidth + '>' + e.clientWidth);
    if (e.clientHeight > 2 && /hidden|clip/.test(c.overflowY) && e.scrollHeight > e.clientHeight + 1) over.push(name + ' tall ' + e.scrollHeight + '>' + e.clientHeight);
  }
  return { label, text, over, texts, ctls, wrapOff };
};
"""
# every string of every /api answer the page got: what the server sent is data, not a miss
DATA = """window.__data = [];
(() => { const f = window.fetch;
  const walk = (v) => { if (typeof v === 'string') window.__data.push(v); else if (v && typeof v === 'object') Object.values(v).forEach(walk); };
  window.fetch = async (u, o) => { const r = await f(u, o); r.clone().json().then(walk, () => {}); return r; }; })();"""
SNAP = lambda label, root="body": ev(f"window.__sweep({json.dumps(label)}, {json.dumps(root)})")  # noqa: E731


def table_keys() -> list[str]:
    """The English of every table string: the key, each form of a plural, the text of a contextual one."""
    d = json.loads((i18n.DIR / "keys.json").read_text(encoding="utf-8"))
    return sorted({p.split("::", 1)[-1].strip() for k in d.get("keys", d) for p in k.split(" | ")})


def init(*scripts: str) -> list[str]:
    return [*scripts, DATA, SWEEP, f"window.__keys = {json.dumps(table_keys())}; 0"]


@pytest.fixture
def pseudo(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_PSEUDO", "1")
    monkeypatch.setenv("KEEPFOLD_LANG", "qps")


def report(out, floor=(500, 100, 10)) -> None:
    """Fail with every offender of every snapshot."""
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    snaps = [v for v in out["vals"] if isinstance(v, dict) and "label" in v]
    assert snaps, "no snapshot was taken"
    # the sweep looked at something: a broken selector would pass with nothing checked
    assert all(
        sum(s[k] for s in snaps) >= n
        for k, n in zip(("texts", "ctls", "wrapOff"), floor, strict=True)
    ), [(s["label"], s["texts"], s["ctls"], s["wrapOff"]) for s in snaps]
    lines = [f"{s['label']}: not bracketed: {t!r}" for s in snaps for t in dict.fromkeys(s["text"])]
    lines += [f"{s['label']}: overflow: {o}" for s in snaps for o in s["over"]]
    assert not lines, f"{len(lines)} offenders in {len(snaps)} snapshots:\n" + "\n".join(lines)


def go(section: str) -> list:
    return [
        ev(f"location.hash = '#{section}'; 0"),
        until("!!document.querySelector('main h1')", 8000),
        wait(500),
    ]


NEWS = {"version": "9.9.9", "items": ["A release note line"], "do": ["Restart the app"]}
# the real /api/status, with a release note in it so the What's new sheet shows, and the report link
WITH_NEWS = """(() => { const f = window.fetch; window.fetch = async (u, o) => {
  const r = await f(u, o);
  if (new URL(u, location.href).pathname !== '/api/status') return r;
  const j = await r.json(); j.whats_new = { show: [%s], current: %s }; j.issue_url = j.issue_url || 'https://github.com/example/keepfold/issues/new';
  return new Response(JSON.stringify(j), { status: r.status });
}; })();""" % ((json.dumps(NEWS),) * 2)


def test_every_app_section_dialog_palette_is_bracketed_and_fits(tmp_path, url, pseudo):
    steps = [until("!!document.querySelector('main h1')", 15000), wait(500)]
    for sec in SECTION_IDS:
        steps += go(sec) + [SNAP(sec)]
    steps += go("status") + [
        SNAP("status-whats-new"),  # the news sheet is on Status
        # it is a modal sheet: its scrim takes the next click (and closes it), so close it before the badge is clicked
        key("Escape", "Escape", 27),
        until("!document.querySelector('#whats-new')", 4000),
        wait(300),
        click("#local-badge"),
        until("!!document.querySelector('#egress')", 6000),
        wait(500),
        SNAP("egress-dialog"),
        key("Escape", "Escape", 27),
        until("!document.querySelector('#egress')", 4000),
        CTRL_K,
        until("!!document.querySelector('.apal')", 4000),
        wait(300),
        SNAP("palette"),
        ev(
            "(() => { const i = document.querySelector('.apal input'); i.value = 'zzzzqq'; i.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()"
        ),
        wait(300),
        SNAP("palette-ask"),
        key("Escape", "Escape", 27),
        until("!document.querySelector('.apal')", 4000),
        # Copy details (its warm-up span, ahead of Open logs folder and the GitHub link); a blocked
        # clipboard shows the text in a box, which is also swept
        ev("(document.querySelector('.st-warm button') || { click() {} }).click(); 0"),
        wait(600),
        SNAP("report-a-problem"),
        # the welcome guide: four screens
        *go("setup"),
        click("#welcome-open"),
        until("!!document.querySelector('#welcome #wg-next')", 8000),
        wait(600),
        SNAP("welcome-1", "#welcome"),
    ]
    for n in (2, 3, 4):
        steps += [
            ev("(document.getElementById('wg-next') || {click() {}}).click(); 0"),
            wait(900),
            SNAP(f"welcome-{n}", "#welcome"),
        ]
    out = run_page(tmp_path, url + "#status", steps, init=init(STUB, WITH_NEWS), limit=200)
    report(out)


def test_the_confirm_dialog_is_bracketed_and_fits(tmp_path, url, pseudo):
    out = run_page(
        tmp_path,
        url + "#shell-story",
        [
            until("!!document.querySelector('#st-confirm')", 15000),
            click("#st-confirm"),
            until("!!document.querySelector('.dialog')", 6000),
            wait(700),
            SNAP("confirm", ".dialog"),
        ],
        init=init(STUB),
        limit=100,
    )
    report(out, (3, 2, 0))


def test_every_dashboard_tab_and_its_palette_is_bracketed_and_fits(tmp_path, live, pseudo):
    steps = [until("!!document.querySelector('#view-home h1')", 20000), wait(800)]
    for tab in TABS:
        steps += [
            click(f"a.ks-item[href='#{tab}']"),
            until(f"!!document.querySelector('#view-{tab}')", 8000),
            wait(900),
            SNAP(f"dash-{tab}"),
        ]
    steps += [
        CTRL_K,
        until("!!document.querySelector('[role=dialog] input')", 4000),
        wait(300),
        SNAP("dash-palette"),
        ev(
            "(() => { const i = document.querySelector('[role=dialog] input'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, 'keepfold'); i.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()"
        ),
        wait(700),
        SNAP("dash-palette-search"),
    ]
    out = run_page(
        tmp_path, f"http://127.0.0.1:{live.port}/?t={live.token}", steps, init=init(), limit=240
    )
    report(out, (120, 80, 10))  # three places and the palette, not eight tabs: fewer texts to see


def test_quick_capture_is_bracketed_and_fits(tmp_path, live, pseudo):
    out = run_page(
        tmp_path,
        f"http://127.0.0.1:{live.port}/capture?t={live.token}",
        [
            until("!!document.getElementById('cap')", 15000),
            wait(300),
            SNAP("capture"),
            ev(
                "(() => { const i = document.getElementById('cap'); i.value = '//fact: a line'; i.dispatchEvent(new Event('input')); return 0; })()"
            ),
            wait(300),
            SNAP("capture-typed"),
        ],
        init=init(),
        limit=100,
    )
    report(out, (1, 0, 0))


def test_the_sweep_sees_a_bare_word_a_cut_off_button_and_skips_user_content(tmp_path, live, pseudo):
    out = run_page(
        tmp_path,
        f"http://127.0.0.1:{live.port}/capture?t={live.token}",
        [
            until("!!document.getElementById('cap')", 15000),
            ev("""(() => { const d = document.createElement('div');  // styles through the CSSOM: the page's CSP refuses a style attribute
          d.innerHTML = '<p>Bare words</p><p>Tue 22 Dec</p><p>[Wrapped~~]</p><p data-user-content>Note text</p><p lang="en">Own lang</p><p>[Cut <kbd>Ctrl</kbd> up~]</p><button>[Far too long for it~~~~~]</button><button>[A<br>tall<br>one~]</button>';
          document.body.append(d);
          const [wide, tall] = d.querySelectorAll('button');
          Object.assign(wide.style, { whiteSpace: 'nowrap', width: '30px', overflow: 'hidden', display: 'block' });
          Object.assign(tall.style, { height: '10px', overflow: 'hidden', display: 'block' });
          return 0; })()"""),
            SNAP("probe"),
        ],
        init=init(),
        limit=100,
    )
    probe = out["vals"][2]
    assert [t.split("  @")[0] for t in probe["text"]] == ["Bare words"], probe
    assert len(probe["over"]) == 2 and "wide" in probe["over"][0] and "tall" in probe["over"][1], (
        probe
    )


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"),
    reason="set KEEPFOLD_SHOTS=<folder> for the Hindi and Malayalam screenshots",
)
@pytest.mark.parametrize("lang", ["hi", "ml"])
def test_screenshots_of_every_section_tab_and_the_capture_window(tmp_path, live, monkeypatch, lang):
    """The lead's eyes: clipped matras, broken conjuncts, wrapping that hides meaning. 1280x800."""
    monkeypatch.setenv("KEEPFOLD_LANG", lang)
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{live.port}"
    shot = lambda name: {"op": "shot", "path": str(d / f"{lang}-{name}.png")}  # noqa: E731
    app = [
        until(
            f"document.documentElement.lang === '{lang}' && !!document.querySelector('main h1')",
            20000,
        ),
        wait(600),
    ]
    for sec in SECTION_IDS:
        app += go(sec) + [wait(300), shot(sec)]
    out = run_page(
        tmp_path, f"{base}/manage?t={live.token}#tonight", app, width=1280, height=800, limit=200
    )
    assert out["errors"] == [] and out["csp"] == []
    dash = [until("!!document.querySelector('#view-home h1')", 20000), wait(800)]
    for tab in TABS:
        dash += [
            click(f"a.ks-item[href='#{tab}']"),
            until(f"!!document.querySelector('#view-{tab}')", 8000),
            wait(1200),
            shot(f"dash-{tab}"),
        ]
    out = run_page(tmp_path, f"{base}/?t={live.token}", dash, width=1280, height=800, limit=240)
    assert out["errors"] == [] and out["csp"] == []
    out = run_page(
        tmp_path,
        f"{base}/capture?t={live.token}",
        [until("!!document.getElementById('cap')", 15000), wait(400), shot("capture")],
        width=1280,
        height=800,
        limit=100,
    )
    assert out["errors"] == [] and out["csp"] == []
