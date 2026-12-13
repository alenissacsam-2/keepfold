# ruff: noqa: E501
"""P2-1: the design tokens in web/src/theme.css (pure Python, no browser). Parses the custom
properties and measures WCAG 2.x contrast for every pair in redesign/DIRECTION.md's palette table
plus its dark-theme sentence: text pairs at least 4.5, non-text pairs (borders, vermilion as a
mark, data colours) at least 3. Also: the two dark blocks hold identical values, forced-colors maps
the tokens to system colours, prefers-contrast raises soft text and borders, and crease is never a
text colour."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
THEME = SRC / "theme.css"


def _blocks(css: str) -> list[tuple[tuple[str, ...], str, dict[str, str]]]:
    """(the enclosing at-rules, the selector, its declarations) for each rule with declarations."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, stack, buf = [], [], ""
    decls: list[dict[str, str]] = []
    for ch in css:
        if ch == "{":
            head = buf.strip()
            buf = ""
            stack.append(head)
            decls.append({})
        elif ch == "}":
            body = buf.strip()
            buf = ""
            head, d = stack.pop(), decls.pop()
            for item in filter(None, (x.strip() for x in body.split(";"))):
                k, _, v = item.partition(":")
                d[k.strip()] = v.strip()
            if d:
                out.append((tuple(h for h in stack if h.startswith("@")), head, d))
        elif ch == ";" and not stack:
            buf = ""  # `@import "tailwindcss";`
        else:
            buf += ch
    return out


def _find(selector: str, *at: str) -> dict[str, str]:
    hits = [d for a, s, d in _blocks(THEME.read_text(encoding="utf-8"))
            if s == selector and a == at]
    assert len(hits) == 1, (selector, at, len(hits))
    return hits[0]


def _colors(d: dict[str, str]) -> dict[str, str]:
    return {k[len("--color-"):]: v for k, v in d.items() if k.startswith("--color-")}


LIGHT = _colors(_find("@theme static"))
DARK = {**LIGHT, **_colors(_find(':root[data-theme="dark"]'))}
SYSTEM_DARK = _find(':root:not([data-theme="light"])', "@media (prefers-color-scheme: dark)")
DATA = [f"data-{i}" for i in range(1, 9)]


def _lum(hex_: str) -> float:
    assert re.fullmatch(r"#[0-9a-f]{6}", hex_), hex_
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# (theme, token, on, the minimum, the ratio DIRECTION.md states or None): 4.5 text, 3 non-text
TEXT, MARK = 4.5, 3.0
PAIRS = [
    ("light", "ink", "kraft", TEXT, 12.75), ("light", "ink", "sheet", TEXT, 16.5),
    ("light", "eye", "ink", TEXT, 16.5),
    ("light", "ink-soft", "sheet", TEXT, 6.21), ("light", "ink-soft", "kraft", TEXT, 4.8),
    ("light", "edge", "sheet", MARK, 4.26), ("light", "edge", "kraft", MARK, 3.29),
    ("light", "vermilion", "sheet", MARK, 3.60), ("light", "vermilion", "ink", MARK, 4.58),
    ("light", "vermilion-ink", "sheet", TEXT, 5.51), ("light", "vermilion-ink", "slip", TEXT, 5.36),
    ("light", "rail-text", "rail", TEXT, 16.5),
    ("dark", "ink", "kraft", TEXT, 14.89), ("dark", "ink", "sheet", TEXT, 12.62),
    ("dark", "ink-soft", "kraft", TEXT, 9.09), ("dark", "ink-soft", "sheet", TEXT, 7.71),
    ("dark", "edge", "kraft", MARK, 4.69), ("dark", "edge", "sheet", MARK, 3.97),
    ("dark", "vermilion", "kraft", TEXT, 5.38), ("dark", "vermilion", "sheet", TEXT, 4.56),
    ("dark", "vermilion-ink", "kraft", TEXT, 8.69), ("dark", "vermilion-ink", "sheet", TEXT, 7.37),
    ("dark", "eye", "ink", TEXT, 15.65), ("dark", "rail-text", "rail", TEXT, 16.62),
]
# data colours are marks: on the paper (sheet, kraft) in light, on the ground and the sheet in dark
PAIRS += [("light", d, on, MARK, None) for d in DATA for on in ("sheet", "kraft")]
PAIRS += [("dark", d, on, MARK, None) for d in DATA for on in ("kraft", "sheet")]


@pytest.mark.parametrize("theme,token,on,minimum,stated", PAIRS)
def test_every_palette_pair_meets_its_minimum(theme, token, on, minimum, stated):
    colors = LIGHT if theme == "light" else DARK
    got = ratio(colors[token], colors[on])
    assert got >= minimum, f"{theme} {token} on {on}: {got:.2f} < {minimum}"
    if stated is not None:  # the doc's number: a changed hex shows here, not only a failed floor
        assert abs(got - stated) < 0.01, f"{theme} {token} on {on}: {got:.2f}, DIRECTION says {stated}"


def test_the_stage_is_dark_and_takes_the_dark_data_set():
    stage = _colors(_find(".stage"))
    assert stage == {d: DARK[d] for d in DATA}
    for d in DATA:  # the brain's marks on the stage ground, in either theme
        assert ratio(stage[d], LIGHT["stage"]) >= MARK
        assert ratio(stage[d], DARK["stage"]) >= MARK
    assert LIGHT["stage"] == DARK["stage"] == "#1b1917"


def test_crease_is_a_fold_line_so_it_is_not_text_contrast_and_never_a_text_colour():
    assert ratio(LIGHT["crease"], LIGHT["sheet"]) < MARK  # that is why it is never text or a border
    bad = []
    for p in SRC.rglob("*"):
        if p.suffix not in {".tsx", ".ts", ".css"}:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"(?<![\w-])(?:[\w:]*:)?text-crease\b|(?<![\w-])color\s*:\s*var\(--color-crease\)",
                         line):
                bad.append(f"{p.name}:{n}: {line.strip()}")
    assert not bad, bad


def test_the_two_dark_blocks_hold_identical_values():
    explicit = _find(':root[data-theme="dark"]')
    assert explicit == SYSTEM_DARK
    assert set(_colors(explicit)) == set(LIGHT) - {"stage"}  # every token but the stage is themed
    assert explicit["color-scheme"] == "dark" and _find(":root")["color-scheme"] == "light"


def test_more_contrast_raises_soft_text_and_borders_in_both_themes():
    d = _find(":root:root:root", "@media (prefers-contrast: more)")
    # var() keeps it theme-proof: soft text is the theme's ink, the border is ink, a crease is the border
    assert d == {"--color-ink-2": "var(--color-ink)", "--color-ink-soft": "var(--color-ink)",
                 "--color-edge": "var(--color-ink)", "--color-crease": "var(--color-edge)"}
    for theme in (LIGHT, DARK):
        assert ratio(theme["ink"], theme["sheet"]) >= TEXT and ratio(theme["ink"], theme["kraft"]) >= TEXT


def test_forced_colors_maps_every_themed_token_to_a_system_colour():
    d = _find(":root:root:root", "@media (forced-colors: active)")
    system = {"Canvas", "CanvasText", "ButtonFace", "ButtonText", "Highlight", "HighlightText",
              "LinkText", "GrayText"}
    tokens = {k[len("--color-"):] for k in d if k.startswith("--color-")}
    # the data set and the stage stay: they only support names and positions drawn on the brain
    assert tokens == set(LIGHT) - set(DATA) - {"stage"}
    assert set(d.values()) <= system and d["--focus-ring"] == "Highlight"
    assert d["--color-ink"] == "CanvasText" and d["--color-sheet"] == d["--color-kraft"] == "Canvas"
    assert d["--color-edge"] == "ButtonText"  # a border stays visible
    assert d["--color-eye"] != d["--color-ink"]  # text on an ink fill stays readable


def test_reduced_motion_block_is_kept():
    d = _find("*, *::before, *::after", "@media (prefers-reduced-motion: reduce)")
    assert d["animation-duration"] == "var(--duration-reduced) !important"
    # transitions are off, not shortened: a duration on every element made instant changes transition
    assert d["transition-property"] == "none !important" and "transition-duration" not in d
    assert d["animation-iteration-count"] == "1 !important"  # an endless loop at 120 ms would flicker
    assert _find("@theme static")["--duration-reduced"] == "120ms"


def test_the_font_faces_are_the_four_files_by_unicode_range_and_font_display_swap():  # Mona Sans (two Latin subsets) and the two Indic Anek files
    faces = [d for a, s, d in _blocks(THEME.read_text(encoding="utf-8")) if s == "@font-face"]
    got = {(d["font-family"].strip('"'), re.search(r"files/([\w-]+)\.woff2", d["src"])[1]): d
           for d in faces}
    assert set(got) == {("Mona Sans", "mona-sans-latin-standard-normal"),
                        ("Mona Sans", "mona-sans-latin-ext-standard-normal"),
                        ("Anek Devanagari", "anek-devanagari-devanagari-wght-normal"),
                        ("Anek Malayalam", "anek-malayalam-malayalam-wght-normal")}
    for (family, name), d in got.items():
        assert d["font-display"] == "swap" and d["unicode-range"].startswith("U+")
        assert ("font-stretch" in d) == (family == "Mona Sans")  # the width axis is Mona Sans only
        # the unicode-range is the package's own, when the package is installed
        pkg = (ROOT / "web" / "node_modules" / "@fontsource-variable" / ("mona-sans" if family == "Mona Sans" else "-".join(name.split("-")[:2]))
               / ("standard.css" if family == "Mona Sans" else "wght.css"))
        if pkg.is_file():
            m = re.search(r"/\* " + re.escape(name) + r" \*/.*?unicode-range: ([^;]*);",
                          pkg.read_text(encoding="utf-8"), re.S)
            assert m and m[1] == d["unicode-range"], name
    sans = _find("@theme static")["--font-sans"]
    assert sans == '"Mona Sans", "Anek Devanagari", "Anek Malayalam", system-ui, sans-serif'
    css = re.sub(r"/\*.*?\*/", "", THEME.read_text(encoding="utf-8"), flags=re.S)
    assert "index.css" not in css and "http" not in css  # no package index, no CDN
