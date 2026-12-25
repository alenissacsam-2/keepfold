# ruff: noqa: E501, F811
"""The card for what an AI app proposed to forget (the review view's forget_asks): the items as text,
why it waits, and two plain buttons, Forget them and Keep them. Only the click removes anything."""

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
    "key": "a3f9",
    "items": [
        {"id": "lc-1", "kind": "page", "label": "Two <b>Sum</b>"},
        {"id": "me/profile^c-aaaaa", "kind": "claim", "label": "Lives in Pune"},
    ],
}
CARD = "document.querySelector('.rcard')"


def run(tmp_path, url, *steps):
    return play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", view(forget_asks=[ASK], count=1, more=1)),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/forget-ask/approve", {"ok": True}),
            rec("/api/review/forget-ask/dismiss", {"ok": True}),
            N(
                "card",
                f"(() => {{ const c = {CARD}; return [c.querySelector('.rc-title').textContent, c.querySelector('.rc-kind').textContent, c.querySelector('.rc-where').textContent, [...c.querySelectorAll('.rc-acts .k-btn')].map((b) => b.textContent), c.querySelectorAll('b, a, img').length]; }})()",
            ),
            *steps,
        ],
    )


def test_the_card_lists_the_items_as_text_with_two_plain_buttons(tmp_path, url):
    out = run(tmp_path, url)
    title, kind, where, buttons, markup = out["n"]["card"]
    assert title == "Two <b>Sum</b>; Lives in Pune" and markup == 0
    assert kind == "An AI app asked to forget these" and where == "2 items"
    assert buttons[:2] == ["Forget them", "Keep them"]
    clean(out)


def test_forget_them_and_keep_them_post_the_proposals_key(tmp_path, url):
    out = run(
        tmp_path,
        url,
        click("button[aria-label^='Forget them:']"),
        until(f"{POSTS}.length === 1", 3000),
        N("posts", POSTS),
    )
    assert out["n"]["posts"] == [["/api/review/forget-ask/approve", {"key": "a3f9"}]]
    out = run(
        tmp_path,
        url,
        click("button[aria-label^='Keep them:']"),
        until(f"{POSTS}.length === 1", 3000),
        until(f"{TOASTS}.length === 1", 4000),
        N("posts", POSTS),
        N("toasts", TOASTS),
    )
    assert out["n"]["posts"] == [["/api/review/forget-ask/dismiss", {"key": "a3f9"}]]
    assert out["n"]["toasts"] == ["Kept. Nothing was removed."]
