# ruff: noqa: E501
"""The accent palettes (html[data-accent] in web/src/shell/tokens.css), measured as text on the card. tests/test_web_tokens.py
checks only the default palette; a user who picks tide, moss, plum or graphite gets their own primary fill and ember words.
Pure Python, no browser: the white label on each accent's primary fill, and each accent's ember words on the matte card, in the
day and night sets, hold 4.5:1. Ember words on the page ground at dusk sit near 3:1 in every accent; they are not asserted here,
so they must stay on cards."""

import re

import pytest
from test_web_tokens import DARK, LIGHT, TEXT, THEME, _blocks, ratio

BLOCKS = _blocks(THEME.read_text(encoding="utf-8"))
ACCENTS = sorted(
    {m.group(1) for _, s, _ in BLOCKS if (m := re.match(r'html\[data-accent="(\w+)"', s))}
)


def _accent(acc: str, night: bool) -> dict[str, str]:
    """The declarations of one accent's day block (exact selector) or its night block (the :is() list)."""
    hits = [
        d
        for _, s, d in BLOCKS
        if s.startswith(f'html[data-accent="{acc}"]') and ("night" in s) == night and "--em" in d
    ]
    assert len(hits) == 1, (acc, night, len(hits))
    return hits[0]


def test_every_accent_is_found():
    assert ACCENTS == ["graphite", "moss", "plum", "tide"]


@pytest.mark.parametrize("acc", ACCENTS)
def test_the_white_label_holds_on_the_accent_primary_fill(acc):
    fill = _accent(acc, night=False)["--primary"]
    assert ratio("#ffffff", fill) >= TEXT, (acc, fill, ratio("#ffffff", fill))


@pytest.mark.parametrize("acc", ACCENTS)
def test_the_accent_ember_words_hold_on_the_day_card(acc):
    em = _accent(acc, night=False)["--em"]
    assert ratio(em, LIGHT["sheet"]) >= TEXT, (acc, em, ratio(em, LIGHT["sheet"]))


@pytest.mark.parametrize("acc", ACCENTS)
def test_the_accent_ember_words_hold_on_the_night_card(acc):
    em = _accent(acc, night=True)["--em"]
    assert ratio(em, DARK["sheet"]) >= TEXT, (acc, em, ratio(em, DARK["sheet"]))
