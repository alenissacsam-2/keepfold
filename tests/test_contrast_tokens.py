"""WCAG contrast of the colour tokens in app.css and dashboard.css, both themes, no browser.

Text, 4.5:1 (1.4.3), all on --panel except --band-ink on --band:
  --ink, --ink-2, --ink-3, --lit, --learning, --band-ink.
Edges and graphics, 3:1 (1.4.11): --field-edge, --solid and --learning on --panel and --ground.
"""
import re
from pathlib import Path

import pytest

ASSETS = Path(__file__).parent.parent / "src" / "keepfold" / "assets"
FILES = [ASSETS / "app" / "app.css", ASSETS / "dashboard.css"]
BLOCK = {"night": r':root, :root\[data-theme="night"\] \{(.*?)\n\}',
         "day": r':root\[data-theme="day"\] \{(.*?)\n\}'}
HEX = r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})"
TEXT = [("--ink", "--panel"), ("--ink-2", "--panel"), ("--ink-3", "--panel"),
        ("--band-ink", "--band"), ("--lit", "--panel"), ("--learning", "--panel")]
EDGE = [("--field-edge", "--panel"), ("--solid", "--panel"), ("--solid", "--ground"),
        ("--learning", "--panel"), ("--learning", "--ground")]


def tokens(css, theme):
    # night block, then the shared :root block (--solid/--learning), then the day overrides
    t = dict(re.findall(HEX, re.search(BLOCK["night"], css, re.S).group(1)))
    t.update(re.findall(HEX, re.search(r"\n:root \{(.*?)\n\}", css, re.S).group(1)))
    if theme == "day":
        t.update(re.findall(HEX, re.search(BLOCK["day"], css, re.S).group(1)))
    return t


def lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", ["night", "day"])
@pytest.mark.parametrize("css", FILES, ids=lambda p: p.name)
def test_contrast(css, theme):
    t = tokens(css.read_text(encoding="utf-8"), theme)
    bad = [(fg, bg, round(ratio(t[fg], t[bg]), 2))
           for pairs, need in ((TEXT, 4.5), (EDGE, 3.0)) for fg, bg in pairs
           if ratio(t[fg], t[bg]) < need]
    assert not bad, bad


@pytest.mark.parametrize("css", FILES, ids=lambda p: p.name)
def test_the_system_light_block_matches_day(css):
    """The prefers-light copy of the day tokens drifts silently if only one is edited."""
    s = css.read_text(encoding="utf-8")
    media = re.search(r"\{\n\s*:root:not\(\[data-theme\]\) \{(.*?)\n\s*\}", s, re.S).group(1)
    day = re.search(BLOCK["day"], s, re.S).group(1)
    assert dict(re.findall(HEX, media)) == dict(re.findall(HEX, day))
