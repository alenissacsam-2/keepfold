# ruff: noqa: E501, F811
"""XA1: Home's first-steps strip leaves row by row as each step is done, and the export offer (a chat export noticed in
Downloads) asks first, imports only after Import, then asks one question. Real browser, stubbed app."""

import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    E,
    home_data,
    run,
    url,
)
from _web_dash_home_tiles_helpers import ASKED, student
from _web_shell_helpers import click, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

ROWS = "[...document.querySelectorAll('.hm-start li .hm-step')].map((e) => e.textContent)"
BTNS = "[...document.querySelectorAll('.hm-start .hm-go')].map((b) => [b.textContent, b.dataset.variant])"
CALLS = "window.__calls.filter((c) => c.includes('/api/import/pickup') || c.includes('/api/home/fact') || c.includes('/api/job'))"
BODIES = "window.__bodies.map((b) => b[0] + ' ' + JSON.stringify(b[1]))"


def fresh(edition="student", **over):
    if edition == "student":
        d = home_data(
            edition="student", studies=True, first_run=True, imported=False, connected=False
        )
    else:
        d = home_data(
            edition="personal", studies=False, first_run=True, imported=False, connected=False
        )
    return {**d, **over}


def steps(tmp_path, url, home, js="", *more, width=1280):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.getElementById('home')"),
            until(
                "!!document.querySelector('.hm-bento')"
            ),  # Home holds its first draw (up to 300 ms, more on a slow runner) for the Needs answer
            E("rows", ROWS),
            E("btns", BTNS),
            E("calls", CALLS),
            *more,
        ],
        init=app(home, ASKED + js),
        width=width,
        height=900,
    )
    assert out["errors"] == [] and out["csp"] == []
    return out["by"]


def test_a_fresh_student_sees_three_steps_and_one_filled_button(tmp_path, url):
    v = steps(tmp_path, url, fresh())
    assert v["rows"] == ["Add a study plan", "Connect an AI app", "Add your history"]
    assert [b[1] for b in v["btns"]] == ["primary", "secondary", "secondary"]


def test_each_step_leaves_when_it_is_done(tmp_path, url):
    plan = student()["paths"]
    assert steps(tmp_path, url, fresh(paths=plan))["rows"] == [
        "Connect an AI app",
        "Add your history",
    ]
    assert steps(tmp_path, url, fresh(connected=True))["rows"] == [
        "Add a study plan",
        "Add your history",
    ]
    assert steps(tmp_path, url, fresh(get_started={"fact": False, "imported": True}))["rows"] == [
        "Add a study plan",
        "Connect an AI app",
    ]
    assert steps(tmp_path, url, fresh(edition="memory", connected=True))["rows"] == [
        "Add your history",
        "Ask about what you have saved",
    ]


def test_the_strip_is_gone_when_every_step_is_done_or_the_owner_hid_it(tmp_path, url):
    done = fresh(
        paths=student()["paths"], connected=True, get_started={"fact": True, "imported": True}
    )
    v = steps(tmp_path, url, done, "", E("strip", "!!document.querySelector('.hm-start')"))
    assert v["rows"] == [] and v["strip"] is False
    v = steps(
        tmp_path,
        url,
        fresh(first_run_hidden=True),
        "",
        E("strip", "!!document.querySelector('.hm-start')"),
    )
    assert v["rows"] == [] and v["strip"] is False


FOUND = """
window.__stub['/api/import/pickup'] = { found: { path: 'C:/Users/a/Downloads/chatgpt.zip', file: 'chatgpt.zip', source: 'chatgpt', name: 'ChatGPT', host: null, day: '2026-12-12' }, remind: false };
window.__stub['/api/import/pickup/add'] = rec('add', () => ({ job: true }));
window.__stub['/api/import/pickup/dismiss'] = rec('dismiss', () => ({ ok: true }));
window.__stub['/api/job'] = { job: { name: 'Importing', running: false, result: { ok: true } } };
"""
CARD = "(document.querySelector('.hm-offer') || { innerText: '' }).innerText.replace(/\\s+/g, ' ').trim()"
SETV = "(() => { const e = document.querySelector('#offer-line'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, 'I work nights'); e.dispatchEvent(new Event('input', { bubbles: true })); return 1; })()"


def test_an_export_in_downloads_is_offered_and_nothing_is_imported_before_the_click(tmp_path, url):
    v = steps(tmp_path, url, fresh(), FOUND, E("card", CARD), E("posts", BODIES))
    assert v["card"].startswith("Import your ChatGPT history?")
    assert (
        "chatgpt.zip" in v["card"] and "only the file names" in v["card"] and "Not now" in v["card"]
    )
    assert v["posts"] == []  # a card, never automatic
    assert not any("/add" in c for c in v["calls"])


def test_import_then_one_question_saved_as_a_line_they_wrote(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-offer .k-btn')"),
            click(".hm-offer-acts .k-btn[data-variant=secondary]"),
            until("!!document.querySelector('#offer-line')", 8000),
            E("ask", CARD),
            E("set", SETV),
            click(".hm-offer-ask .k-btn[type=submit]"),
            until(
                "document.querySelector('.hm-offer') && /Saved/.test(document.querySelector('.hm-offer').innerText)"
            ),
            E("saved", CARD),
            E("posts", BODIES),
        ],
        init=app(fresh(), ASKED + FOUND),
        width=1280,
        height=900,
    )
    v = out["by"]
    assert (
        "Your ChatGPT history is in. One question." in v["ask"]
        and "one thing about you" in v["ask"]
    )
    assert v["saved"] == "Saved. Your AI apps can use it from now on."
    assert v["posts"] == [
        'add {"path":"C:/Users/a/Downloads/chatgpt.zip"}',
        'fact {"text":"I work nights"}',
    ]
    assert out["errors"] == [] and out["csp"] == []


def test_not_now_sends_the_card_away_and_imports_nothing(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-offer')"),
            click(".hm-offer-acts .k-btn[data-variant=ghost]"),
            until("!document.querySelector('.hm-offer')"),
            E("posts", BODIES),
        ],
        init=app(fresh(), ASKED + FOUND),
        width=1280,
        height=900,
    )
    assert out["by"]["posts"] == ['dismiss {"path":"C:/Users/a/Downloads/chatgpt.zip"}']


def test_a_failed_import_says_so_and_the_card_stays_to_try_again(tmp_path, url):
    failed = (
        FOUND
        + "window.__stub['/api/job'] = { job: { name: 'Importing', running: false, error: 'The file is not a chat export.' } };"
    )
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-offer')"),
            click(".hm-offer-acts .k-btn[data-variant=secondary]"),
            until("/not a chat export/.test(document.querySelector('.hm-offer').innerText)", 8000),
            E("card", CARD),
        ],
        init=app(fresh(), ASKED + failed),
        width=1280,
        height=900,
    )
    assert "The file is not a chat export." in out["by"]["card"] and "Import" in out["by"]["card"]


def test_downloads_is_looked_at_only_while_the_import_step_shows(tmp_path, url):
    done = fresh(get_started={"fact": False, "imported": True})
    v = steps(tmp_path, url, done, FOUND)
    assert not any("/api/import/pickup" in c for c in v["calls"])
    v = steps(tmp_path, url, fresh(), FOUND)
    assert any(c == "GET /api/import/pickup" for c in v["calls"])


def test_the_card_fits_a_phone(tmp_path, url):
    v = steps(
        tmp_path,
        url,
        fresh(),
        FOUND,
        E("fits", "document.documentElement.scrollWidth <= innerWidth"),
        width=430,
    )
    assert v["fits"] is True


# ---- screenshots: KEEPFOLD_SHOTS=<folder>, the card and the strip in light, night and at 430 px ----

SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/xa1"))
ASK = [
    click(".hm-offer-acts .k-btn[data-variant=secondary]"),
    until("!!document.querySelector('#offer-line')", 8000),
]


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.parametrize("state", ["card", "question"])
def test_screenshots(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    steps = [until("!!document.querySelector('.hm-offer')"), wait(600)] + (
        ASK if state == "question" else []
    )
    for scheme in ("light", "dark"):
        for w, h in ((1280, 900), (430, 1100)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"home-{state}-{scheme}-{w}.png")},
            ]
    out = run(tmp_path, url, steps, init=app(fresh(), ASKED + FOUND), width=1280, height=900)
    assert out["errors"] == []
