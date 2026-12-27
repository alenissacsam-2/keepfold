# ruff: noqa: E501, F811
"""C1: the cut-over sweeps that cross sections, in a real headless Chrome or Edge under the app's CSP, on today's /manage routes.
 is the once-only sweep of test_app_js.py::test_every_control_sends_once_shows_busy_and_says_what_happened for the screens that sweep
did not reach in the new build: Connect, About you, Business and What AI apps were told (Status, Browsing, Local model, Notes folder,
Chat and Setup have theirs). is test_app_js.py::test_no_old_words_in_visible_text over every section. Same driver and helpers as
_web_shell_helpers.py; skipped without node 22+ or a Chromium browser."""

import json
import re

import pytest
from _web_browse_helpers import FULL as BROWSE_FULL
from _web_browse_helpers import OPEN1, PAGER, pages, run, typ
from _web_connect_helpers import DEFAULTS, PLAN, connect_payload, cpage
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    STUB,
    click,
    ev,
    live,
    run_page,
    url,
)
from _web_status_helpers import FULL as STATUS_FULL
from _web_status_helpers import REC, fnstub, stub
from _web_told_helpers import CLAUDE, VIEW
from _web_told_helpers import page as told_page
from _web_told_helpers import setup as told_setup
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_about import ABOUT, BIZ
from test_web_about import page as about_page
from test_web_about import setup as about_setup

pytestmark = pytest.mark.usefixtures("home", "fakes")

# ---- every write control of the screens, double clicked while the app holds the answer ----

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
    return {
        "d": {"scope": scope, "name": name, "twice": True},
        "routes": [route] if route else [],
        "body": body,
        "prep": list(prep),
        "dialog": dialog,
        "boxes": boxes,
    }


def box(sel, route, body=None, *prep, many=False):
    """Every box the selector matches, clicked once each: it sends `route` once (None: nothing: Apply saves it)."""
    return {
        "d": {"all" if many else "sel": sel},
        "routes": [route] if route else [],
        "body": body,
        "prep": list(prep),
        "dialog": False,
        "boxes": True,
    }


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
            assert [p[0] for p in posts] == c["routes"], (
                name,
                posts,
            )  # a double click sends once (a box sends what it saves, once)
            if c["body"] is not None:
                assert posts[0][1] == c["body"], (name, posts)
            if (
                not c["boxes"] and not c["dialog"] and c["routes"]
            ):  # busy while it waits; never disabled by it
                assert g["busy"] == "true" and g["disabled"] == g["before"], (name, g)
            if c["boxes"] and c["routes"]:
                assert g["disabled"] is False, (name, g)  # a box is not disabled while it waits


def connect_controls():
    slow = {
        "/api/connect/plan": {"rows": PLAN},
        "/api/connect/apply": {"job": True},
        "/api/privacy": {"ok": True},
        "/api/profiles": {"profiles": {}},
    }
    apply_ = "#connect-apps .st-head"
    return slow, [
        box(
            "#connect-apps .cn-t[data-id=lmstudio] > .kr-row [role=checkbox]", None
        ),  # an app's box only chooses: Apply saves it
        btn(apply_, "Apply…", "/api/connect/plan"),
        btn(".dialog", "Apply", "/api/connect/apply", dialog=True),
        box(
            "#connect-see [role=switch]", None
        ),  # turning ID hiding off only asks (it shows the numbers to cloud apps) ...
        btn(
            ".dialog", "Show them", "/api/privacy", {"hide_ids": False}, dialog=True
        ),  # ... and the yes posts once
        box(
            ".cn-pbox [role=checkbox]", "/api/profiles", None, many=True
        ),  # one post per profile box, each saving the whole set
    ]


def about_controls():
    slow = {
        "/api/about/edition": {"edition": "personal"},
        "/api/about/picks": {"picks": ["student", "learning"]},
        "/api/about/goal": {},
        "/api/playbooks/copy": {"ok": True},
    }
    return (
        slow,
        [
            box(
                "#about-ed-personal", "/api/about/edition", {"edition": "personal"}
            ),  # an edition card and a pick apply at once (no Save button): one click, one send, never disabled
            box(
                "#about-pick-learning",
                "/api/about/picks",
                {"picks": ["student", "learning"]},
                click("#about-edition .st-more"),  # the picks sit in a fold under the edition cards
            ),
            btn(
                "#about-goals",
                "Add goal",
                "/api/about/goal",
                {"op": "add", "text": "Pass OS"},
                typ("#about-goal-new", "Pass OS"),
            ),
            btn(
                "#about-goals",
                "Save",
                "/api/about/goal",
                {"op": "revise", "id": "g1", "text": "Clear the GATE exam by Feb 2027"},
                run(
                    "[...document.querySelectorAll('#about-goals button')].find((b) => b.textContent === 'Edit').click(); 0"
                ),
            ),
            btn("#about-goals", "Retire", "/api/about/goal", {"op": "retire", "id": "g1"}),
            btn("#about-playbooks", "Copy ticked playbooks", "/api/playbooks/copy", {"id": "p1"}),
        ],
    )


def business_controls():
    slow = {
        "/api/business/join": {"job": True},
        "/api/business/solo": {"ok": True},
        "/api/business/server": {"job": True},
    }
    return slow, [
        btn(
            ".biz-fields", "Join", "/api/business/join", {"url": "", "code": "", "fingerprint": ""}
        ),
        btn("#biz-solo", "Just me for now", "/api/business/solo", {}),
        btn("#biz-server", "Set up the team server", None),  # asks first
        btn(".dialog", "Set up", "/api/business/server", {}, dialog=True),
    ]


def told_controls():
    slow = {
        "/api/xray/pin": VIEW,
        "/api/xray/mute": VIEW,
        "/api/xray/ack": VIEW,
        "/api/profiles": {"profiles": {}},
    }
    return slow, [
        btn("#xray-app-0", "Pin: <b>Engines</b>", "/api/xray/pin", {"id": "engines", "on": True}),
        btn("#xray-app-0", "Mute: <b>Engines</b>", "/api/xray/mute", {"id": "engines", "on": True}),
        btn(
            "#xray-app-0",
            "Got it: Claude Code read 64 pages",
            "/api/xray/ack",
            {"client": "claude-code", "end": CLAUDE["wide"]["end"]},
        ),
        btn("#xray-app-1 .xchips", "coding", "/api/profiles"),  # a scope chip
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("section", ["connect", "about", "business", "told"])
def test_every_write_control_sends_once_shows_busy_and_is_never_disabled(tmp_path, url, section):
    """A double click on each write control of Connect (Apply, the Apply dialog, an app's box, What cloud AI apps see, each profile box),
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
        out = about_page(
            tmp_path,
            url,
            about_setup(ABOUT) + [fnstub(p, held(a)) for p, a in slow.items()],
            steps,
        )
    elif section == "business":
        slow, controls = business_controls()
        steps = sweep(controls)
        out = about_page(
            tmp_path,
            url,
            about_setup(ABOUT, **{"/api/business": {**BIZ, "join": True}})
            + [fnstub(p, held(a)) for p, a in slow.items()],
            steps,
            section="business",
        )
    else:
        slow, controls = told_controls()
        steps = sweep(controls)
        out = told_page(
            tmp_path, url, told_setup(VIEW) + [fnstub(p, held(a)) for p, a in slow.items()], steps
        )
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )
    check(controls, out["v"])


# ---- no old product word in any section's rendered text ----

# test_app_js.py's A28 lists, copied so this file stands without it: the old names of places and things
OLD_WORDS = re.compile(
    r"\bvaults?\b|\blobes?\b|\bclaims?\b|\bharvest\w*|\bleech\w*|X-ray", re.IGNORECASE
)
OLD_PLACES = re.compile(r"\bTonight\b|\bReview\b")  # case matters: "review" is also a plain verb
# a job name the page matches on, Obsidian's own word for a folder of notes, the playbook pack for code review, and the Status test's
# own row label "Review" (a fixture word, not a place)
ALLOWED = {
    "Setting up the vault",
    "An Obsidian vault, a Notion export or a folder of .md and .txt notes.",
    "Review",
}
PATH = re.compile(
    r"[A-Za-z]:\\|/"
)  # a folder path is the user's own naming (here the test's temp folder is called "vault"), not a word of the app
SECTION_IDS = [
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
    "business",
    "appearance",
    "routines",
    "devices",
    "phone",
]

# Walks the sections by their hash. Each one's text is its sheet's lines and its attributes (aria-label, title, placeholder, alt) and the
# lines of any dialog open on it; the rail and the header are read once. Ids, hashes and routes are not text and are not read.
WALK = """(async (ids) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const attrs = (root) => [...root.querySelectorAll('[aria-label],[title],[placeholder],[alt]')].flatMap((e) => ['aria-label', 'title', 'placeholder', 'alt'].map((a) => e.getAttribute(a)).filter(Boolean));
  const lines = (e) => e.innerText.split('\\n');
  const out = {};
  for (const id of ids) {
    location.hash = '#' + id;
    for (let i = 0; i < 160; i++) {
      const s = document.getElementById('s-' + id);
      if (s && (s.querySelector('.body[data-state=ready]:not([aria-busy=true])') || /Not available/.test(s.textContent))) break;
      await sleep(50);
    }
    await sleep(400); // a settle: a section that reads again redraws once
    const s = document.getElementById('s-' + id);
    out[id] = [...lines(s), ...attrs(s), ...[...document.querySelectorAll('.dialog')].flatMap((d) => [...lines(d), ...attrs(d)])];
  }
  const chrome = [...document.querySelectorAll('.ks-side, .ks-tabs')];
  out._chrome = chrome.flatMap((e) => [...lines(e), ...attrs(e)]);
  return out;
})(%s)"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_no_section_shows_an_old_product_word_in_its_rendered_text(tmp_path, url, scheme):
    """(test_app_js.py::test_no_old_words_in_visible_text): the rendered text of every section, walked by address, in both themes,
    holds none of OLD_WORDS (vault, lobe, claim, harvest, leech, X-ray) or OLD_PLACES (Tonight, Review), and never says "Windows only".
    Connect, About you, Business, What AI apps were told, Browsing and Status are read with full answers; the other sections answer from
    the real app. Replaces the reach of the Local-only and Local model scan (which stays) to every screen."""
    init = [
        STUB,
        stub("/api/status", STATUS_FULL),
        stub("/api/job", {"job": None}),
        stub("/api/connect", connect_payload()),
        *DEFAULTS,
        stub("/api/about", ABOUT),
        stub("/api/business", {**BIZ, "join": True}),
        stub("/api/xray", VIEW),
        stub("/api/browse", BROWSE_FULL),
        PAGER,
        pages(o0=OPEN1),
        stub("/api/egress", {"rows": [], "apps": 0}),
        REC,
    ]
    out = run_page(
        tmp_path,
        url + "#status",
        [
            {"op": "until", "js": "!!document.querySelector('main h1')", "ms": 5000},
            ev(WALK % json.dumps(SECTION_IDS)),
        ],
        init=init,
        scheme=scheme,
        limit=240,
    )
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )
    texts = out["vals"][1]
    assert all(texts[i] for i in SECTION_IDS)  # every section drew something
    left = sorted(
        {
            (sec, t.strip()[:100])
            for sec, ts in texts.items()
            for t in ts
            if t.strip() not in ALLOWED
            and not PATH.match(t.strip())
            and (OLD_WORDS.search(t.replace("Vault & Settings", "")) or OLD_PLACES.search(t))
        }
    )
    assert left == []
    assert [
        (sec, t)
        for sec, ts in texts.items()
        for t in ts
        if re.search(r"windows[- ]only", t, re.IGNORECASE)
    ] == []
