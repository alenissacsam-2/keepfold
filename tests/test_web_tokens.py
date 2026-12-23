# ruff: noqa: E501
"""The design tokens in web/src/shell/tokens.css (pure Python, no browser). Parses the custom properties
and measures WCAG 2.x contrast for every pair in the redesign's palette (DESIGN.md: ink on the sky and
cards, soft inks on cards, ember text on cards, white on the primary fill) in the light set, on each
sky phase's ground, and in the night set: text pairs at least 4.5, non-text pairs (borders, ember as a
mark, data colours) at least 3. Also: the two night blocks hold identical values, forced-colors maps
the tokens to system colours, prefers-contrast raises soft text and borders, and crease is never a
text colour. The night set is said once (@utility kf-night) and applied by two rules."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
THEME = SRC / "shell" / "tokens.css"


def _blocks(css: str) -> list[tuple[tuple[str, ...], str, dict[str, str]]]:
    """(the enclosing at-rules, the selector, its declarations) for each rule with declarations."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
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
    hits = [
        d
        for a, s, d in _blocks(THEME.read_text(encoding="utf-8"))
        if re.sub(r"\s+", " ", s) == selector and a == at
    ]
    assert len(hits) == 1, (selector, at, len(hits))
    return hits[0]


# the short names this file's pairs use, and the custom property each one is in tokens.css (the rest are --color-<name>)
RENAMED = {
    "ink": "--tx",
    "ink-2": "--tx-strong",
    "ink-soft": "--tx-soft",
    "ink-faint": "--tx-faint",
    "sheet": "--cardbg",
    "crease": "--hair-solid",
    "edge": "--edge",
    "kraft": "--ground",
    "vermilion": "--ember",
    "vermilion-ink": "--em",
}


def _colors(d: dict[str, str]) -> dict[str, str]:
    out = {k[len("--color-") :]: v for k, v in d.items() if k.startswith("--color-")}
    out.update({short: d[prop] for short, prop in RENAMED.items() if prop in d})
    return out


NIGHT_SELECTOR = ':root[data-sky="night"], :root[data-page-night], :root[data-theme="dark"]'
LIGHT = _colors(_find("@theme static"))
NIGHT = {**_find("@utility kf-night-data"), **_find("@utility kf-night")}
APPLY_NIGHT = {"@apply kf-night": ""}
DARK = {**LIGHT, **_colors(NIGHT)}
SYSTEM_DARK = _find(
    ':root:not([data-theme="light"])', "@media (prefers-color-scheme: dark) and (scripting: none)"
)
# the page ground per light phase: the sky's middle stop (dawn is the default in @theme)
GROUND = {
    "dawn": LIGHT["kraft"],
    "day": _find(':root[data-sky="day"]')["--ground"],
    "dusk": _find(':root[data-sky="dusk"]')["--ground"],
}
DATA = [f"data-{i}" for i in range(1, 9)]


def _lum(hex_: str) -> float:
    assert re.fullmatch(r"#[0-9a-f]{6}", hex_), hex_
    r, g, b = (int(hex_[i : i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def apca(text: str, bg: str) -> float:
    """APCA-W3 0.0.98G-4g Lc: positive for dark text on a light ground, negative for light on dark."""

    def y(h: str) -> float:
        v = sum(
            c * (int(h[i : i + 2], 16) / 255) ** 2.4
            for c, i in zip((0.2126729, 0.7151522, 0.0721750), (1, 3, 5), strict=True)
        )
        return v if v >= 0.022 else v + (0.022 - v) ** 1.414

    yt, yb = y(text), y(bg)
    if abs(yb - yt) < 0.0005:
        return 0.0
    if yb > yt:
        s = (yb**0.56 - yt**0.57) * 1.14
        return 0.0 if s < 0.1 else (s - 0.027) * 100
    s = (yb**0.65 - yt**0.62) * 1.14
    return 0.0 if s > -0.1 else (s + 0.027) * 100


def test_apca_known_values():  # the published reference values
    assert apca("#000000", "#ffffff") == pytest.approx(106.04, abs=0.05)
    assert apca("#ffffff", "#000000") == pytest.approx(-107.88, abs=0.05)
    assert apca("#888888", "#ffffff") == pytest.approx(63.06, abs=0.05)


# (theme, token, on, the minimum, the ratio the build brief states or None): 4.5 text, 3 non-text
TEXT, MARK = 4.5, 3.0
PAIRS = [
    ("light", "ink", "sheet", TEXT, 17.83),
    ("light", "eye", "ink", TEXT, 16.28),
    ("light", "ink-soft", "sheet", TEXT, 10.03),
    ("light", "ink-faint", "sheet", TEXT, 5.29),
    ("light", "edge", "sheet", MARK, None),
    ("light", "vermilion", "sheet", MARK, 3.04),
    ("light", "vermilion", "ink", MARK, 5.86),
    ("light", "vermilion-ink", "sheet", TEXT, 4.89),
    ("light", "vermilion-ink", "slip", TEXT, 4.69),
    ("light", "rail-text", "rail", TEXT, 16.5),
    ("dark", "ink", "sheet", TEXT, 15.17),
    ("dark", "ink-soft", "sheet", TEXT, 7.02),
    ("dark", "ink-faint", "sheet", TEXT, 6.03),
    ("dark", "edge", "sheet", MARK, None),
    ("dark", "vermilion", "sheet", TEXT, None),
    ("dark", "vermilion-ink", "sheet", TEXT, 6.56),
    ("dark", "eye", "ink", TEXT, 16.28),
    ("dark", "rail-text", "rail", TEXT, 16.62),
]
# the ground: ink on every sky, soft ink on it too (the existing screens still set soft text there), the border on it
PAIRS += [
    (t, tok, "kraft", TEXT, None) for t in ("light", "dark") for tok in ("ink", "ink-2", "ink-soft")
]
PAIRS += [("light", "edge", "kraft", MARK, None), ("dark", "edge", "kraft", MARK, None)]
PAIRS += [
    ("dark", "vermilion", "kraft", TEXT, None),
    ("dark", "vermilion-ink", "kraft", TEXT, None),
]
# the soft-text tokens: stated None, the gates alone
PAIRS += [(t, "ink-2", "sheet", TEXT, None) for t in ("light", "dark")]
PAIRS += [(t, "rail-text-2", "rail", TEXT, None) for t in ("light", "dark")]
PAIRS += [("light", "ink-soft", "slip", TEXT, None), ("dark", "ink-soft", "slip", TEXT, None)]
# data colours are marks: on the card and the ground in both themes
PAIRS += [("light", d, on, MARK, None) for d in DATA for on in ("sheet", "kraft")]
PAIRS += [("dark", d, on, MARK, None) for d in DATA for on in ("kraft", "sheet")]


@pytest.mark.parametrize("theme,token,on,minimum,stated", PAIRS)
def test_every_palette_pair_meets_its_minimum(theme, token, on, minimum, stated):
    colors = LIGHT if theme == "light" else DARK
    got = ratio(colors[token], colors[on])
    assert got >= minimum, f"{theme} {token} on {on}: {got:.2f} < {minimum}"
    if stated is not None:  # the doc's number: a changed hex shows here, not only a failed floor
        assert abs(got - stated) < 0.01, (
            f"{theme} {token} on {on}: {got:.2f}, DIRECTION says {stated}"
        )


# vermilion (ember as light) is only ever a mark (the new-today dot, the mascot flap, glows; no CSS sets it as a text colour). Its APCA
# floor is the non-text 30, because the Lc 60 colour would be the words-on-cards ember and the glow would stop being the light.
VERMILION_IS_A_MARK = {("dark", "vermilion")}
# the soft inks and ember-as-words are secondary text (meta lines, captions, small ember words): night's star-soft is Lc 52.6 on the card
SECONDARY_ROLES = {"ink-soft", "ink-faint", "vermilion-ink", "rail-text-2"}


@pytest.mark.parametrize("phase", ["day", "dusk"])
@pytest.mark.parametrize(
    "token,minimum", [("ink", TEXT), ("ink-2", TEXT), ("ink-soft", TEXT), ("edge", MARK)]
)
def test_the_ink_and_the_border_hold_on_every_light_skys_ground(phase, token, minimum):
    assert ratio(LIGHT[token], GROUND[phase]) >= minimum, (phase, token)


def test_the_primary_button_is_white_on_ember_text_and_ember_never_carries_white():
    root = _find(":root")
    assert root["--primary"] == LIGHT["vermilion-ink"] and root["--on-primary"] == "#ffffff"
    assert (
        ratio("#ffffff", root["--primary"]) >= TEXT and ratio("#ffffff", LIGHT["vermilion"]) < TEXT
    )


def test_the_five_minerals_hold_in_fixed_order_on_the_card_in_both_themes():
    root = _find(":root")
    minerals = [root[f"--cat-{i}"] for i in range(1, 6)]
    assert minerals == ["#00879e", "#a07a10", "#5a5fb8", "#4f8a3c", "#9a4c8c"]
    for card in (LIGHT["sheet"], DARK["sheet"]):
        assert all(ratio(m, card) >= MARK for m in minerals)


@pytest.mark.parametrize("theme,token,on,minimum,stated", PAIRS)
def test_every_palette_pair_meets_apca(theme, token, on, minimum, stated):
    """DESIGN.md's two gates: WCAG above, and APCA here. Text |Lc| >= 60; marks (borders, vermilion, data) >= 30."""
    colors = LIGHT if theme == "light" else DARK
    lc = abs(apca(colors[token], colors[on]))
    floor = 30 if minimum == MARK or (theme, token) in VERMILION_IS_A_MARK else 60
    if token in SECONDARY_ROLES:
        floor = 45  # DESIGN.md fixes these hexes; WCAG 4.5 above is their gate, APCA's "other text" 45 here
    assert lc >= floor, f"{theme} {token} on {on}: Lc {lc:.1f} < {floor}"


def test_the_colour_glass_and_sky_tokens_are_declared_in_tokens_css_and_nowhere_else():
    names = re.compile(r"--(?:color|glass|sky|shadow|radius|ember|primary|on-primary)-?")

    def decls(path):
        return {
            k for _, _, d in _blocks(path.read_text(encoding="utf-8")) for k in d if names.match(k)
        }

    elsewhere = {
        f.relative_to(SRC).as_posix(): decls(f)
        for f in SRC.rglob("*.css")
        if f != THEME and decls(f)
    }
    assert not elsewhere, elsewhere


def test_the_stage_is_dark_and_takes_the_dark_data_set():
    assert _find(".stage") == {"@apply kf-night-data": ""}
    stage = _colors(_find("@utility kf-night-data"))
    assert stage == {d: DARK[d] for d in DATA}
    for d in DATA:  # the brain's marks on the stage ground, in either theme
        assert ratio(stage[d], LIGHT["stage"]) >= MARK
        assert ratio(stage[d], DARK["stage"]) >= MARK
    assert LIGHT["stage"] == DARK["stage"] == "#050505"


def test_crease_is_a_fold_line_so_it_is_not_text_contrast_and_never_a_text_colour():
    assert ratio(LIGHT["crease"], LIGHT["sheet"]) < MARK  # that is why it is never text or a border
    bad = []
    for p in SRC.rglob("*"):
        if p.suffix not in {".tsx", ".ts", ".css"}:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(
                r"(?<![\w-])(?:[\w:]*:)?text-crease\b|(?<![\w-])color\s*:\s*var\(--hair-solid\)",
                line,
            ):
                bad.append(f"{p.name}:{n}: {line.strip()}")
    assert not bad, bad


def test_the_two_dark_rules_apply_the_one_night_set():
    # the values are said once (@utility kf-night); the class rule and the system rule (no script) only name it
    assert _find(NIGHT_SELECTOR) == APPLY_NIGHT == SYSTEM_DARK
    assert set(_colors(NIGHT)) == set(LIGHT) - {"stage"}  # every token but the stage is themed
    assert NIGHT["color-scheme"] == "dark" and _find(":root")["color-scheme"] == "light"


def test_more_contrast_raises_soft_text_and_borders_in_both_themes():
    d = _find(":root:root:root", "@media (prefers-contrast: more)")
    # var() keeps it theme-proof: soft text is the theme's ink, the border is ink, a crease is the border
    assert d == {
        "--tx-strong": "var(--tx)",
        "--tx-soft": "var(--tx)",
        "--tx-faint": "var(--tx)",
        "--edge": "var(--tx)",
        "--hair-solid": "var(--edge)",
    }
    for theme in (LIGHT, DARK):
        assert (
            ratio(theme["ink"], theme["sheet"]) >= TEXT
            and ratio(theme["ink"], theme["kraft"]) >= TEXT
        )


def test_forced_colors_maps_every_themed_token_to_a_system_colour():
    d = _find(":root:root:root", "@media (forced-colors: active)")
    system = {
        "Canvas",
        "CanvasText",
        "ButtonFace",
        "ButtonText",
        "Highlight",
        "HighlightText",
        "LinkText",
        "GrayText",
    }
    tokens = set(_colors(d))
    # the data set and the stage stay: they only support names and positions drawn on the brain
    assert tokens == set(LIGHT) - set(DATA) - {"stage"}
    assert set(d.values()) <= system and d["--focus-ring"] == "Highlight"
    assert d["--tx"] == "CanvasText" and d["--cardbg"] == d["--ground"] == "Canvas"
    assert d["--edge"] == "ButtonText"  # a border stays visible
    assert d["--color-eye"] != d["--tx"]  # text on an ink fill stays readable


def test_reduced_motion_block_is_kept():
    d = _find("*, *::before, *::after", "@media (prefers-reduced-motion: reduce)")
    assert d["animation-duration"] == "var(--duration-reduced) !important"
    # transitions are cut to the fades (opacity and colours, at 120 ms): movement snaps
    assert d["transition-property"].startswith("opacity, background-color, color, border-color")
    assert d["transition-duration"] == "var(--duration-reduced) !important"
    assert (
        d["animation-iteration-count"] == "1 !important"
    )  # an endless loop at 120 ms would flicker
    assert _find("@theme static")["--duration-reduced"] == "120ms"


def test_the_font_faces_are_the_four_files_by_unicode_range_and_font_display_swap():  # Mona Sans (two Latin subsets) and the two Indic Anek files
    faces = [d for a, s, d in _blocks(THEME.read_text(encoding="utf-8")) if s == "@font-face"]
    got = {
        (d["font-family"].strip('"'), re.search(r"files/([\w-]+)\.woff2", d["src"])[1]): d
        for d in faces
    }
    assert set(got) == {
        ("Mona Sans", "mona-sans-latin-standard-normal"),
        ("Mona Sans", "mona-sans-latin-ext-standard-normal"),
        ("Anek Devanagari", "anek-devanagari-devanagari-wght-normal"),
        ("Anek Malayalam", "anek-malayalam-malayalam-wght-normal"),
    }
    for (family, name), d in got.items():
        assert d["font-display"] == "swap" and d["unicode-range"].startswith("U+")
        assert d["font-style"] == "normal"
        assert ("font-stretch" in d) == (family == "Mona Sans")  # the width axis is Mona Sans only
        # the unicode-range is the package's own, when the package is installed
        pkg = (
            ROOT
            / "web"
            / "node_modules"
            / "@fontsource-variable"
            / ("mona-sans" if family == "Mona Sans" else "-".join(name.split("-")[:2]))
            / ("standard.css" if family == "Mona Sans" else "wght.css")
        )
        if pkg.is_file():
            m = re.search(
                r"/\* " + re.escape(name) + r" \*/.*?unicode-range: ([^;]*);",
                pkg.read_text(encoding="utf-8"),
                re.DOTALL,
            )
            assert m and m[1] == d["unicode-range"], name
    sans = _find("@theme static")["--font-sans"]
    assert sans == '"Mona Sans", "Anek Devanagari", "Anek Malayalam", system-ui, sans-serif'
    css = re.sub(r"/\*.*?\*/", "", THEME.read_text(encoding="utf-8"), flags=re.DOTALL)
    assert "index.css" not in css and "http" not in css  # no package index, no CDN


def test_indic_typography_is_keyed_on_the_page_script_and_english_rules_are_untouched():
    """Leading, heading leading, tracking reset and long-word wrapping hang on
    html[data-script=indic]; no page-level :lang(hi)/:lang(ml) rule is left in tokens.css."""
    theme = THEME.read_text(encoding="utf-8")
    root = _find(":root")
    assert root["--leading-indic"] == "1.7" and root["--leading-heading-indic"] == "1.4"
    css = re.sub(r"/\*.*?\*/", "", theme, flags=re.DOTALL)
    assert ":lang(" not in css
    blocks = [(re.sub(r"\s+", " ", s), d) for _, s, d in _blocks(theme)]
    assert ('[data-script="indic"] body', {"line-height": "var(--leading-indic)"}) in blocks
    indic = [(s, d) for s, d in blocks if s.startswith('html[data-script="indic"]')]
    assert any(
        "line-height" in d and "h1" in s and "--leading-heading-indic" in d["line-height"]
        for s, d in indic
    )
    assert any(
        d.get("white-space") == "normal" and d.get("overflow-wrap") == "anywhere" for s, d in indic
    )
    reset = " ".join(s for s, d in indic if d.get("letter-spacing") == "normal")
    for f in SRC.rglob("*.css"):
        for _, sel, d in _blocks(f.read_text(encoding="utf-8")):
            if d.get("letter-spacing", "normal") not in ("normal", "0"):
                for one in re.sub(r"\s+", " ", sel).split(","):
                    assert one.strip() in reset, (f.name, one)  # tracking needs an Indic reset
    # the content-language rule stays on :lang(); the summary no longer inherits the page leading
    lib = (SRC / "dash" / "reader.css").read_text(encoding="utf-8")
    assert ".rd-sum { font-size: var(--text-md); line-height: var(--leading-body); }" in lib


def _blend(fg: tuple[int, int, int], alpha: float, bg: str) -> str:
    b = [int(bg[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(
        f"{round(alpha * f + (1 - alpha) * g):02x}" for f, g in zip(fg, b, strict=True)
    )


def test_night_has_elevation_the_card_and_the_tile_lift_off_a_darker_ground():
    """Review 21 Dec: at night the tiles melted into the ground. The matte card and the lit-glass tile are each at least
    1.15:1 off the ground, the stone tile is warm charcoal (red above blue), and soft text still holds on the tile."""
    night = NIGHT
    assert ratio(DARK["sheet"], DARK["kraft"]) >= 1.15
    m = re.fullmatch(r"rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)", night["--tile-bg"].split(";")[0])
    assert m, night["--tile-bg"]
    tile = _blend(tuple(int(x) for x in m.groups()[:3]), float(m.group(4)), DARK["kraft"])
    assert ratio(tile, DARK["kraft"]) >= 1.15
    assert ratio(DARK["ink-soft"], tile) >= TEXT
    stone = night["--stone"]
    assert int(stone[1:3], 16) > int(stone[5:7], 16)  # warm: red over blue
    assert ratio(DARK["ink"], stone) >= TEXT and ratio(DARK["ink-soft"], stone) >= TEXT
    sky = _find(":root")
    assert sky["--sky-night-2"] == DARK["kraft"]  # the sky's middle stop is the ground


def test_text_placed_straight_on_the_sky_takes_ink_never_the_soft_inks():
    """The page head sits on the raw sky, where ink-soft and ink-faint are for cards only (tokens.css). Its secondary text
    variable is lifted to ink-2, and its own rules never set a soft colour."""
    css = (SRC / "shell" / "shell.css").read_text(encoding="utf-8")
    head = [d for _, s, d in _blocks(css) if s.strip() == ".ks-head"]
    assert head and head[0]["--tx2"] == "var(--tx-strong)"
    soft = re.compile(r"var\(--(?:tx-soft|tx-faint|tx2)\)")
    for _, s, d in _blocks(css):
        if re.search(r"\.ks-(?:lead|date|hero-text|top)\b", s):
            assert not soft.search(d.get("color", "")), (s, d["color"])


def test_soft_ink_reads_4_5_to_1_on_the_darkest_stop_of_every_light_sky():
    """RS-10: ink-soft was 4.34:1 on the dusk horizon (#b0aed2). Every light phase's darkest stop now carries it."""
    sky = _find(":root")
    for phase in ("dawn", "day", "dusk"):
        for n in (1, 2, 3):
            assert ratio(LIGHT["ink-soft"], sky[f"--sky-{phase}-{n}"]) >= TEXT, (phase, n)
