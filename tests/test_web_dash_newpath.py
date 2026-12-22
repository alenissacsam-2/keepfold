# ruff: noqa: E501, F811
"""The Study page's new-path form (web/src/dash/study/NewPath.tsx), in a real headless Chrome or Edge driven by tests/shell_driver.cjs.
Live (the app's answers stubbed in the page) the three empty-state buttons open it with a kind picked; it focuses the name, posts
{title, kind, deadline?} and nothing else, then goes to the new path's page; a refusal shows inline and keeps the input; Escape closes it.
As a snapshot there is no form: every button copies its prompt. Skipped without node 22+ or a Chromium browser."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import STUB, E, _now_iso, _snap, clean, run, url  # noqa: F401  (url is a fixture)
from _web_dash_study_helpers import COPIED, SKY, STUDY, TODAY, _path, _phase, app, study
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

NEW = _path(
    "learn-rust",
    "plan",
    "Learn Rust",
    phases=[_phase("learn-rust", "Learn Rust")],
    current={"phase": "learn-rust", "section": None, "step": None},
)
# the app, as the page sees it: POST records the body (or refuses once, with its own words); the next version poll finds a new home that has the path
STUB_JS = f"""
window.__posted = []; window.__refuse = null;
window.__stub['/api/study/path'] = (url, o) => {{
  const b = JSON.parse(o.body);
  if (window.__refuse) {{ const e = window.__refuse; window.__refuse = null; return {{ status: 400, json: {{ error: e }} }}; }}
  window.__posted.push(b);
  window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }};
  return {{ id: 'learn-rust', path: 'learn-rust' }};
}};
window.__stub['/api/home/delta'] = () => ({{ ...{json.dumps(study(paths=[NEW]))}, full: true, v: 'v2' }});
"""
START = "#view-study .st4-none-yet .k-btn"
OPENED = [
    until("!!document.querySelector('.st4-np')"),
    until("document.activeElement.id === 'st4-np-name'"),
]
GONE = "!document.querySelector('.st4-np')"
TXT = lambda sel: f"(document.querySelector({json.dumps(sel)}) || {{ innerText: null }}).innerText"  # noqa: E731
ESC = {"op": "key", "key": "Escape", "code": "Escape", "vk": 27}
SUBMIT = ".st4-np .st4-np-btns .k-btn:nth-child(1)"
# a date is set the way the page's own input event reads it (React listens to the native setter)
SET_DAY = "(() => { const i = document.getElementById('st4-np-day'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, '2027-01-31'); i.dispatchEvent(new Event('input', { bubbles: true })); return 1; })()"


def typed(text: str) -> list:
    return [
        {
            "op": "key",
            "key": c,
            "code": f"Key{c.upper()}" if c.isalpha() else "Space",
            "vk": ord(c.upper()),
        }
        for c in text
    ]


def empty():
    return app(study(paths=[]), STUB_JS)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_button_opens_the_form_with_its_kind_and_a_save_posts_three_fields_and_opens_the_path(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click(f"{START}:nth-child(1)"),  # Start placement prep
            *OPENED,
            E("title", TXT(".st4-np h2")),
            E("kind0", "document.querySelector('.st4-np input[type=radio]:checked').value"),
            E("kinds", "[...document.querySelectorAll('.st4-np-k')].map((l) => l.innerText)"),
            E(
                "labels",
                "['st4-np-name', 'st4-np-day'].map((id) => document.querySelector(`label[for=${id}]`).innerText.trim())",
            ),
            E(
                "btns",
                "[...document.querySelectorAll('.st4-np-btns .k-btn')].map((b) => b.innerText)",
            ),
            click(".st4-np-k:nth-child(4)"),  # Something to learn (the legend is the first child)
            click("#st4-np-name"),
            *typed("learn rust"),
            {"op": "eval", "js": SET_DAY},
            click(SUBMIT),
            until("location.hash === '#study/learn-rust'"),
            until(GONE),
            until("!!document.querySelector('#view-study .st4-d')"),
            E("posted", "window.__posted"),
            E(
                "calls",
                "window.__calls.filter((c) => c.includes('/api/study') || c.includes('/api/home/'))",
            ),
        ],
        init=empty(),
    )
    v = out["by"]
    assert v["title"] == "Start a path" and v["kind0"] == "placement"
    assert v["kinds"] == ["Placement prep", "Coursework", "Something to learn"]
    assert v["labels"] == ["Name", "Goal date Optional"] and v["btns"] == [
        "Start path",
        "Copy a prompt instead",
    ]
    assert v["posted"] == [{"title": "learn rust", "kind": "plan", "deadline": "2027-01-31"}]
    assert "POST /api/study/path" in v["calls"] and "GET /api/home/version" in v["calls"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_refusal_shows_inline_and_keeps_the_input_and_escape_closes_the_form(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click(f"{START}:nth-child(3)"),
            *OPENED,
            click(SUBMIT),  # no name: said here, nothing sent
            until("!!document.querySelector('.st4-np [role=alert]')"),
            E("empty", TXT(".st4-np [role=alert]")),
            E("posted0", "window.__posted.length"),
            E("focus", "document.activeElement.id"),
            click("#st4-np-name"),
            *typed("two"),
            {"op": "eval", "js": SET_DAY},
            {
                "op": "eval",
                "js": "window.__refuse = 'The goal date must be a real day, as YYYY-MM-DD.'; 1",
            },
            click(SUBMIT),
            until(
                "document.querySelector('.st4-np [role=alert]').innerText.startsWith('The goal date')"
            ),
            E("alert", TXT(".st4-np [role=alert]")),
            E(
                "kept",
                "[document.getElementById('st4-np-name').value, document.getElementById('st4-np-day').value]",
            ),
            E(
                "described",
                "document.getElementById('st4-np-name').getAttribute('aria-describedby')",
            ),
            E("open", "!!document.querySelector('.st4-np')"),
            ESC,
            until(GONE),
            E("hash", "location.hash"),
            E("posted", "window.__posted.length"),
        ],
        init=empty(),
    )
    v = out["by"]
    assert (
        v["empty"] == "Give the path a name." and v["posted0"] == 0 and v["focus"] == "st4-np-name"
    )
    assert v["alert"] == "The goal date must be a real day, as YYYY-MM-DD." and v["kept"] == [
        "two",
        "2027-01-31",
    ]
    assert v["described"] == "st4-np-err" and v["open"] is True
    assert v["hash"] == "#study" and v["posted"] == 0
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_copy_a_prompt_instead_copies_what_the_button_copied_and_closes(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click(f"{START}:nth-child(2)"),
            *OPENED,
            click(".st4-np .st4-np-btns .k-btn:nth-child(2)"),
            until(GONE),
            E("copied", COPIED),
            E("posted", "window.__posted.length"),
        ],
        init=empty(),
    )
    assert out["by"]["copied"] == ["/keepfold plan syllabus"] and out["by"]["posted"] == 0
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_has_no_form_and_its_buttons_copy_their_prompts(tmp_path):
    f = _snap(tmp_path, study(paths=[], as_of=_now_iso(), day=TODAY), "newpath.html")
    out = run(
        tmp_path,
        f + "?sky=day",
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            click(f"{START}:nth-child(1)"),
            click(f"{START}:nth-child(3)"),
            wait(300),
            E("n", "document.querySelectorAll('.st4-np').length"),
            E("copied", COPIED),
            E("calls", "window.__calls"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["n"] == 0
        and v["copied"] == ["/keepfold plan placement", "/keepfold plan"]
        and v["calls"] == []
    )
    assert out["errors"] == [] and out["csp"] == []


SHOTS = [("1280", 1280, 900), ("390", 390, 844)]


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    for name, w, h in SHOTS:
        steps = [
            {"op": "viewport", "w": w, "h": h},
            *STUDY,
            click(f"{START}:nth-child(3)"),
            *OPENED,
            *typed("learn rust"),
            wait(500),
            {"op": "shot", "path": str(d / f"newpath-form-{name}.png")},
        ]
        out = run(tmp_path, url + SKY, steps, init=empty())
        assert out["errors"] == [], (name, out["errors"])
