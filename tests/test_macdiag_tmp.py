# ruff: noqa
"""TEMPORARY mac diagnostic; delete before the final commit."""
import json
import pytest
from _web_dash_helpers import E, U, clean, run, url  # noqa
from _web_dash_home_tiles_helpers import HOME, NEEDS, student
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa
from test_web_dash_home import app as home_app
from test_web_skeleton import live  # noqa
from test_web_dash_review import KEYS, STUB_JS, OPEN_HOME, COUNT, POLL, PLAN, NEEDS

pytestmark = pytest.mark.usefixtures("home", "fakes")

LOG = "window.__k = []; for (const t of ['keydown','keyup']) document.addEventListener(t, (e) => window.__k.push([t, e.key, e.defaultPrevented, document.activeElement.className, !!document.querySelector('.st4-rv-a p'), (document.querySelector('.st4-rv-n')||{}).innerText]), true); 1"


def test_diag(tmp_path, url):
    two = student(today=student()["today"][:2], loops=[], follow_ups=[])
    steps = [
        until(HOME), wait(500), E("count0", COUNT), *OPEN_HOME[2:],
        E("log", LOG),
        KEYS["space"], until("!!document.querySelector('.st4-rv-a p')"),
        KEYS["3"], until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
        KEYS["space"],
        U("a2", "!!document.querySelector('.st4-rv-a p')", 3000, soft=True),
        E("dump", "JSON.stringify([window.__k, document.activeElement.outerHTML.slice(0,120), document.querySelector('.st4-rv').innerText])"),
    ]
    out = run(tmp_path, url, steps, init=home_app(two, NEEDS + STUB_JS + POLL.replace(PLAN, json.dumps(two["today"]))))
    assert False, out["by"]["dump"]


from _web_setup_helpers import base, wg_page, wg_variant  # noqa
from _web_shell_helpers import ev


WDUMP = """(() => { const b = document.querySelector('#welcome .dsheet-body'); const r = (e) => Math.round(e.getBoundingClientRect().height * 10) / 10;
  const kids = (e, d) => [...e.children].map((c) => [c.tagName + '.' + String(c.className).slice(0, 30), r(c), d > 0 ? kids(c, d - 1) : 0]);
  return JSON.stringify({ sh: b.scrollHeight, ch: b.clientHeight, sheet: r(document.querySelector('#welcome')), fam: getComputedStyle(b).fontFamily, fonts: [...document.fonts].map((f) => f.family + ':' + f.status), ua: navigator.userAgent, kids: kids(b, 2) }); })()"""


def test_diag_welcome(tmp_path, url, base):
    p = wg_variant(base, vault=1)
    out = wg_page(tmp_path, url, p, [wait(800), ev(WDUMP)], cfg={"width": 1440, "height": 900})
    assert False, out["v"][0]


def test_diag_egress(tmp_path, url):
    from _web_egress_helpers import OPEN, page, registry, setup, eg_payload
    out = page(tmp_path, url, setup(eg_payload(registry(True))), [
        {"op": "eval", "js": "window.__f = []; document.addEventListener('focusin', (e) => window.__f.push([Math.round(performance.now()), e.target.id || e.target.className]), true); 1"},
        *OPEN,
        ev("JSON.stringify([window.__f, document.activeElement.id, document.activeElement.className, document.hasFocus()])"),
        wait(1500),
        ev("JSON.stringify([document.activeElement.id, document.hasFocus()])"),
    ])
    assert False, out["v"]
