# ruff: noqa: E501, F811
"""P1-03 on Home: a web address kept in the dock is clipped (POST /api/study/clip, never the plain
capture line), anything else still keeps as a line, and "Copy prep prompt" copies the server's text.
Same driver and stubs as test_web_dash_home_tiles_page."""

import pytest
from _web_dash_helpers import E, U, run, url  # noqa: F401  (url: a fixture)
from _web_dash_home_tiles_helpers import HOME, NEEDS, SET, TOAST, student
from _web_shell_helpers import until
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash_home import app
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

STUBS = """
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (t) => { window.__copied.push(t); } }, configurable: true });
window.__stub['/api/study/prep'] = () => ({ text: 'PROMPT TEXT' });
window.__stub['/api/study/clip'] = (u, o) => { window.__posts.push(['/api/study/clip', JSON.parse(o.body)]); return { said: 'Saved 1 page' }; };
"""
CTRL_ENTER = "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })); 1"
PREP_BTN = "[...document.querySelectorAll('.hm-due button')].find((b) => b.textContent === 'Copy prep prompt')"


def test_a_kept_web_address_is_clipped_and_the_prep_prompt_is_copied(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SET),
            E("typed", "window.__setv('https://a.example/p')"),
            E("ctrl", CTRL_ENTER),
            U("kept", f"({TOAST}) === 'Saved 1 page'"),
            E("cleared", "document.querySelector('.ks-dock-input').value"),
            E("typed2", "window.__setv('Buy milk')"),
            E("ctrl2", CTRL_ENTER),
            U("line", f"({TOAST}) === 'Added to today’s journal.'"),
            E("prep", f"({PREP_BTN}).click(); 1"),
            U("copied", "window.__copied.length === 1"),
            E("text", "window.__copied"),
            E("posts", "window.__posts"),
        ],
        init=app(student(), NEEDS + STUBS),
    )
    v = out["by"]
    assert v["cleared"] == "" and v["text"] == ["PROMPT TEXT"]
    assert v["posts"] == [
        ["/api/study/clip", {"url": "https://a.example/p"}],
        ["/api/capture", {"text": "Buy milk"}],
    ]
    assert out["errors"] == [] and out["csp"] == []
