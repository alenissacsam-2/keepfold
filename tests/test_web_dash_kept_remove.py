# ruff: noqa: E501, F811
"""Home's Just kept tile in the real browser: the whole row opens its page, and Remove (a small icon
button, then a confirm that says what it does) asks the app to forget the page; the page reader's
header has the same Remove. Screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/p4m), light at
1440 and 430 px."""

import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    E,
    U,
    run,
    url,
)
from _web_dash_home_tiles_helpers import HOME, TOAST, student
from _web_shell_helpers import click, key, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes", "live"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/p4m"))
FORGET = """
window.__forgets = [];
window.__stub['/api/page/forget'] = (u, o) => { window.__forgets.push(JSON.parse(o.body)); return { ok: true, removed: 7, receipt_lines: [] }; };
"""
ROWS = "[...document.querySelectorAll('.hm-kept-item')]"
TITLES = f"{ROWS}.map((r) => r.querySelector('.hm-open').textContent)"
DIALOG = "!!document.querySelector('.dialog[data-open]') && !document.querySelector('.dialog[data-starting-style]')"
GONE = "!document.querySelector('.dialog')"
SPACE = key(
    " ", "Space", 32
)  # the driver types no character for Enter, so only Space presses a button


def shot(name: str, w: int):
    """The tile in view at width `w`; at 1440 the pointer rests on the second row, so its Remove shows."""
    return [
        {"op": "viewport", "w": w, "h": 900},
        E("scroll", "document.querySelector('.hm-kept').scrollIntoView({ block: 'center' }); 1"),
        *(
            [{"op": "move", "sel": ".hm-kept-item:not([data-main]) .hm-when"}]
            if w > 700
            else [{"op": "moveaway"}]
        ),
        wait(700),
        {"op": "shot", "path": str(SHOTS / f"kept-{name}-light-{w}.png")},
    ]


def test_a_row_opens_its_page_and_remove_asks_first_then_removes_it(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("titles", f"window.__first = {TITLES}[0]; {TITLES}"),
            E(
                "controls",
                f"{ROWS}.map((r) => [r.querySelector('.hm-remove')?.getAttribute('aria-label'), getComputedStyle(r.querySelector('.hm-remove')).opacity])",
            ),
            *shot("before", 1440),
            *shot("before", 430),
            {"op": "viewport", "w": 1440, "h": 900},
            # the whole row is the link: a click on the muted line under the title opens the reader
            click(".hm-kept-item .hm-when"),
            U(
                "reader",
                "!!document.querySelector('#reader h2') && document.querySelector('#reader h2').textContent",
            ),
            E(
                "reader_remove",
                "document.querySelector('#reader .rd-head button[aria-label^=\"Remove from Keepfold\"]')?.getAttribute('aria-label')",
            ),
            key("Escape"),
            U("closed", "!document.querySelector('#reader')"),
            # Remove, then Cancel: the dialog names the page, says it cannot be undone; nothing is sent
            click(".hm-kept-item .hm-remove"),
            U("dialog", DIALOG),
            wait(500),
            {"op": "shot", "path": str(SHOTS / "kept-remove-dialog-light-1440.png")},
            E("dialog_text", "document.querySelector('.dialog').textContent"),
            E("focus_cancel", "document.activeElement.id"),
            click("#confirm-no"),
            U("dialog_gone", GONE),
            E("after_cancel", f"[{TITLES}.length, window.__forgets.length]"),
            # Remove, then confirm: one POST with the page's id, a receipt line, the row leaves
            click(".hm-kept-item .hm-remove"),
            U("dialog2", DIALOG),
            click("#confirm-ok"),
            U("toast", f"({TOAST}).startsWith('Removed')"),
            E("receipt", TOAST),
            U("row_left", f"!{TITLES}.includes(window.__first)", 5000),
            E("after_remove", f"[{TITLES}, window.__forgets, document.activeElement.id]"),
            *shot("after", 1440),
            *shot("after", 430),
            # the keyboard path: focus the next row's Remove, Space opens the dialog (focus on Cancel), Tab, Enter confirms
            {"op": "viewport", "w": 1440, "h": 900},
            E(
                "focus",
                "(() => { const b = document.querySelector('.hm-kept-item .hm-remove'); b.focus(); return document.activeElement === b; })()",
            ),
            SPACE,
            U("dialog3", DIALOG),
            E("focus_cancel3", "document.activeElement.id"),
            key("Tab", "Tab", 9),
            E("focus_ok3", "document.activeElement.id"),
            SPACE,
            U("dialog3_gone", GONE),
            U("two_posts", "window.__forgets.length === 2"),
        ],
        init=app(student(), FORGET),
    )
    v = out["by"]
    first = v["titles"][0]
    assert all(c[0].startswith("Remove from Keepfold: ") for c in v["controls"])
    assert (v["reader"] in first or first in v["reader"]) and v["reader_remove"].startswith(
        "Remove from Keepfold"
    )
    assert first in v["dialog_text"] and "cannot be undone" in v["dialog_text"]
    assert v["focus_cancel"] == "confirm-no"  # the safe button first
    assert v["after_cancel"] == [len(v["titles"]), 0]
    assert v["receipt"].startswith(f"Removed “{first}”") and "7 places" in v["receipt"]
    titles, posts, focus = v["after_remove"]
    assert first not in titles and len(posts) == 1 and posts[0]["id"] and focus == "kept-h"
    assert (
        v["focus"] is True and v["focus_cancel3"] == "confirm-no" and v["focus_ok3"] == "confirm-ok"
    )
    assert out["errors"] == []
