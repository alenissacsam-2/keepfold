# ruff: noqa
"""TEMPORARY mac diagnostic; deleted before the final commit."""
import json
import pytest
from _web_dash_helpers import E, U, run, url  # noqa
from _web_dash_home_tiles_helpers import HOME, NEEDS, student
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa
from test_web_dash_home import app as home_app
from test_web_skeleton import live  # noqa
from test_web_dash_review import KEYS, STUB_JS, COUNT, POLL, PLAN

pytestmark = pytest.mark.usefixtures("home", "fakes")

LOG = """window.__k = []; const t0 = performance.now(); const L = (...a) => window.__k.push([Math.round(performance.now() - t0), ...a]);
for (const t of ['keydown','keyup']) document.addEventListener(t, (e) => L(t, e.key, e.defaultPrevented, document.activeElement.className), false);
new MutationObserver(() => L('dom', (document.querySelector('.st4-rv-n')||{}).innerText, !!document.querySelector('.st4-rv-a p'), document.activeElement.className)).observe(document.body, {subtree: true, childList: true, characterData: true}); 1"""

N = 12


def test_diag(tmp_path, url):
    two = student(today=student()["today"][:2], loops=[], follow_ups=[])
    steps = []
    for i in range(N):
        steps += [
            {"op": "reload"}, until(HOME), wait(400), click(".hm-due .hm-start"), until("!!document.querySelector('.st4-rv .st4-rv-q')"),
            E(f"log{i}", LOG),
            KEYS["space"], U(f"a1_{i}", "!!document.querySelector('.st4-rv-a p')", 2500, soft=True),
            KEYS["3"], U(f"c2_{i}", "document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'", 2500, soft=True),
            KEYS["space"], U(f"a2_{i}", "!!document.querySelector('.st4-rv-a p')", 2500, soft=True),
            E(f"dump{i}", "JSON.stringify(window.__k)"),
        ]
    out = run(tmp_path, url, steps, init=home_app(two, NEEDS + STUB_JS + POLL.replace(PLAN, json.dumps(two["today"]))))
    by = out["by"]
    bad = [i for i in range(N) if not (by[f"a1_{i}"] and by[f"c2_{i}"] and by[f"a2_{i}"])]
    assert not bad, (bad, [by[f"dump{i}"] for i in bad][:3])
