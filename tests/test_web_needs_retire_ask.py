# ruff: noqa: E501, F811
"""The card for an AI app's ask to retire a line you wrote or confirmed (tags.retire_asks): what was
asked and where, why it waits for you, and two plain buttons, Retire it and Keep it. The line is text."""

import pytest
from _web_needs_helpers import POSTS, READY_CARDS, TOASTS, N, clean, play, rec, stub, view
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    click,
    live,
    until,
    url,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

ASK = {
    "key": "k1",
    "page": "preferences",
    "id": "c-aaaaa",
    "text": "Uses <b>tabs</b> for indentation",
}
CARD = "document.querySelector('.rcard')"


def run(tmp_path, url, *steps):
    v = view(retire_asks=[ASK], count=1, more=1)
    return play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/retire", {"ok": True}),
            rec("/api/review/retire/dismiss", {"ok": True}),
            N(
                "card",
                f"(() => {{ const c = {CARD}; return [c.querySelector('.rc-title').textContent, c.querySelector('.rc-kind').textContent, c.querySelector('.rc-where').textContent, [...c.querySelectorAll('.rc-why')].map((p) => p.textContent), [...c.querySelectorAll('.rc-acts .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.getAttribute('aria-keyshortcuts')]), c.querySelectorAll('b, a, img').length]; }})()",
            ),
            *steps,
        ],
    )


def test_the_card_says_what_was_asked_why_it_waits_and_has_two_clear_buttons(tmp_path, url):
    out = run(tmp_path, url)
    title, kind, where, why, buttons, markup = out["n"]["card"]
    assert title == "Uses <b>tabs</b> for indentation" and markup == 0  # the line is text
    assert kind == "An AI app asked to retire this line" and where.startswith("Preferences")
    assert why == [
        "Why it is here: You wrote or confirmed this line, so an AI app cannot retire it without you. It is still on your page.",
        "What it changes: Retire it moves the line to Past, and AI apps stop getting it. Keep it leaves the line as it is.",
    ]
    assert buttons[:2] == [
        ["Retire it", "Retire it: Uses <b>tabs</b> for indentation", "R"],
        ["Keep it", "Keep it: Uses <b>tabs</b> for indentation", "N"],
    ]
    clean(out)


def test_retire_it_retires_the_line_and_keep_it_keeps_it(tmp_path, url):
    out = run(
        tmp_path,
        url,
        click("button[aria-label^='Retire it:']"),
        until(f"{POSTS}.length === 1", 3000),
        until(f"{TOASTS}.length === 1", 4000),
        N("posts", POSTS),
        N("toasts", TOASTS),
    )
    assert out["n"]["posts"] == [["/api/review/retire", {"id": "c-aaaaa"}]]
    assert out["n"]["toasts"] == ["Retired."]
    out = run(
        tmp_path,
        url,
        click("button[aria-label^='Keep it:']"),
        until(f"{POSTS}.length === 1", 3000),
        until(f"{TOASTS}.length === 1", 4000),
        N("posts", POSTS),
        N("toasts", TOASTS),
    )
    assert out["n"]["posts"] == [["/api/review/retire/dismiss", {"key": "k1"}]]
    assert out["n"]["toasts"] == ["Kept. The line stays."]
