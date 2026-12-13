# ruff: noqa: E501, F811
"""C1 (S-12): the cut-over sweeps that cross sections, in a real headless Chrome or Edge under the app's CSP, on today's /next routes.
G2 is the once-only sweep of test_app_js.py::test_every_control_sends_once_shows_busy_and_says_what_happened for the screens that sweep
did not reach in the new build: Connect, About you, Business and What AI apps were told (Status, Browsing, Local model, Notes folder,
Chat and Setup have theirs). G7 is test_app_js.py::test_no_old_words_in_visible_text over every section. Same driver and helpers as
test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_about import ABOUT, BIZ, chip
from test_web_about import page as about_page
from test_web_about import setup as about_setup
from test_web_browse import run, typ
from test_web_connect import DEFAULTS, PLAN, connect_payload, cpage
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    click,
    ev,
    live,
    url,
)
from test_web_status import fnstub
from test_web_told import CLAUDE, MYSTERY, VIEW
from test_web_told import page as told_page
from test_web_told import setup as told_setup

pytestmark = pytest.mark.usefixtures("home", "fakes")

# ---- G2: every write control of the screens, double clicked while the app holds the answer ----

HELD = 250  # ms the stubbed app holds each answer


def held(answer) -> str:
    return f"() => new Promise((r) => setTimeout(() => r({json.dumps(answer)}), {HELD}))"


# Each control is clicked (twice for a button; a box is one click), then the page waits until its busy mark clears and a little longer
# (a second send would show by then). A control that vanished while it ran (a dialog's button) is not waited for.
CLICKS = """(async (descs) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const dis = (e) => e.disabled || e.getAttribute('aria-disabled') === 'true';
  const find = (d) => d.sel ? document.querySelector(d.sel)
    : [...document.querySelector(d.scope).querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') || b.textContent) === d.name);
  const out = [];
  for (const d of descs) {
    const els = d.all ? [...document.querySelectorAll(d.all)] : [find(d)];
    for (const el of els) {
      if (!el) { out.push({missing: d.name || d.sel}); continue; }
      window.__posts = [];
      const before = dis(el);
      el.click();
      if (d.twice) el.click();
      const busy = el.getAttribute('aria-busy'), disabled = dis(el);
      for (let i = 0; i < 80 && el.isConnected && el.getAttribute('aria-busy') === 'true'; i++) await sleep(50);
      await sleep(%d + 100);
      out.push({what: d.name || d.sel || d.all, busy, disabled, before, posts: window.__posts});
    }
  }
  return out;
})(%s)"""


def btn(scope, name, route, body=None, *prep, dialog=False, boxes=False):
    """A button by its aria-label or words inside a scope, double clicked; `route` is the one request it sends (None: none);
    `body` the exact body (None: not compared); `prep` the steps that make it ready; `dialog`: it closes its dialog on the click,
    so it never shows busy."""
    return {"d": {"scope": scope, "name": name, "twice": True}, "routes": [route] if route else [], "body": body, "prep": list(prep), "dialog": dialog, "boxes": boxes}


def box(sel, route, body=None, *prep, many=False):
    """Every box the selector matches, clicked once each: it sends `route` once (None: nothing: Apply saves it)."""
    return {"d": {"all" if many else "sel": sel}, "routes": [route] if route else [], "body": body, "prep": list(prep), "dialog": False, "boxes": True}


def sweep(controls) -> list[dict]:
    """The page steps for the controls, in order, one answer each."""
    steps = []
    for c in controls:
        steps += [*c["prep"], ev(CLICKS % (HELD, json.dumps([c["d"]])))]
    return steps


def check(controls, answers):
    for c, got in zip(controls, answers, strict=True):
        name = c["d"].get("name") or c["d"].get("sel") or c["d"].get("all")
        assert got and not any("missing" in g for g in got), (name, got)
        for g in got:
            posts = g["posts"]
            assert [p[0] for p in posts] == c["routes"], (name, posts)  # a double click sends once (a box sends what it saves, once)
            if c["body"] is not None:
                assert posts[0][1] == c["body"], (name, posts)
            if not c["boxes"] and not c["dialog"] and c["routes"]:  # busy while it waits; never disabled by it
                assert g["busy"] == "true" and g["disabled"] == g["before"], (name, g)
            if c["boxes"] and c["routes"]:
                assert g["disabled"] is False, (name, g)  # a box is not disabled while it waits


def connect_controls():
    slow = {"/api/connect/plan": {"rows": PLAN}, "/api/connect/apply": {"job": True}, "/api/privacy": {"ok": True}, "/api/profiles": {"profiles": {}}}
    apply_ = "#connect-apps .board-band"
    return slow, [
        box("#connect-apps .cn-t[data-id=lmstudio] > .srow [role=checkbox]", None),  # an app's box only chooses: Apply saves it
        btn(apply_, "Apply…", "/api/connect/plan"),
        btn(".dialog", "Apply", "/api/connect/apply", dialog=True),
        btn("#connect-see", "Save: What cloud AI apps see", "/api/privacy", {"hide_ids": True}),
        box(".cn-pbox [role=checkbox]", "/api/profiles", None, many=True),  # one post per profile box, each saving the whole set
    ]


def about_controls():
    slow = {"/api/about/edition": {"edition": "personal"}, "/api/about/picks": {"picks": ["student", "learning"]}, "/api/about/goal": {}, "/api/playbooks/copy": {"ok": True}}
    return slow, [
        btn("#about-edition", "Save: What you use Keepfold for", "/api/about/edition", {"edition": "personal"}, chip("My own life and work")),
        btn("#about-picks", "Save picks: What brings you here", "/api/about/picks", {"picks": ["student", "learning"]}, click("#about-pick-learning")),
        btn("#about-goals", "Add goal", "/api/about/goal", {"op": "add", "text": "Pass OS"}, typ("#about-goal-new", "Pass OS")),
        btn("#about-goals", "Save", "/api/about/goal", {"op": "revise", "id": "g1", "text": "Clear the GATE exam by Feb 2027"}, run("document.querySelector('#about-goals .btn-quiet').click(); 0")),
        btn("#about-goals", "Retire", "/api/about/goal", {"op": "retire", "id": "g1"}),
        btn("#about-playbooks", "Copy ticked playbooks", "/api/playbooks/copy", {"id": "p1"}),
    ]


def business_controls():
    slow = {"/api/business/join": {"job": True}, "/api/business/solo": {"ok": True}, "/api/business/server": {"job": True}}
    return slow, [
        btn("#biz-join", "Join", "/api/business/join", {"url": "", "code": "", "fingerprint": ""}),
        btn("#biz-solo", "Just me for now", "/api/business/solo", {}),
        btn("#biz-server", "Set up the team server", None),  # asks first
        btn(".dialog", "Set up", "/api/business/server", {}, dialog=True),
    ]


def told_controls():
    slow = {"/api/xray/pin": VIEW, "/api/xray/mute": VIEW, "/api/xray/ack": VIEW, "/api/profiles": {"profiles": {}}}
    return slow, [
        btn("#xray-app-0", "Pin: <b>Engines</b>", "/api/xray/pin", {"id": "engines", "on": True}),
        btn("#xray-app-0", "Mute: <b>Engines</b>", "/api/xray/mute", {"id": "engines", "on": True}),
        btn("#xray-app-0", "Got it: Claude Code read 64 pages", "/api/xray/ack", {"client": "claude-code", "end": CLAUDE["wide"]["end"]}),
        btn("#xray-app-1 .xchips", "coding", "/api/profiles"),  # a scope chip
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("section", ["connect", "about", "business", "told"])
def test_every_write_control_sends_once_shows_busy_and_is_never_disabled(tmp_path, url, section):
    """G2: a double click on each write control of Connect (Apply, the Apply dialog, an app's box, What cloud AI apps see, each profile box),
    About you (each board's Save, Add goal, Retire), Business (Join, Solo, the team server) and What AI apps were told (Pin, Mute, Got it, a
    scope chip) sends one request, is aria-busy while the answer is held and is not disabled by it."""
    if section == "connect":
        slow, controls = connect_controls()
        extra = [fnstub(p, held(a)) for p, a in slow.items()]
        steps = sweep(controls)
        out = cpage(tmp_path, url, connect_payload(), steps, *extra)
    elif section == "about":
        slow, controls = about_controls()
        steps = sweep(controls)
        out = about_page(tmp_path, url, about_setup(ABOUT, **{}) + [fnstub(p, held(a)) for p, a in slow.items()], steps)
    elif section == "business":
        slow, controls = business_controls()
        steps = sweep(controls)
        out = about_page(tmp_path, url, about_setup(ABOUT, **{"/api/business": {**BIZ, "join": True}}) + [fnstub(p, held(a)) for p, a in slow.items()], steps, section="business")
    else:
        slow, controls = told_controls()
        steps = sweep(controls)
        out = told_page(tmp_path, url, told_setup(VIEW) + [fnstub(p, held(a)) for p, a in slow.items()], steps)
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (out["errors"], out["csp"])
    check(controls, out["v"])
