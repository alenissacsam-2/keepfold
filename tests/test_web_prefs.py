# ruff: noqa: E501, F811
"""Appearance's look choices (web/src/prefs.ts, prefs.css, the Brain's look and the sound options): the accents pass AA in both themes, a pixel text size scales with the
choice, each option applies at once and is kept, Undo puts it back, and Reduced and Off turn on the rules written for prefers-reduced-motion. Browser tests skip
without a Chromium browser."""

import re
from pathlib import Path

import pytest
from _web_shell_helpers import click, ev, live, until, url, wait  # noqa: F401  (url and live are fixtures)
from _web_status_helpers import apage, clean, payload, setup, stub

from keepfold import dashboard

WEB = Path(__file__).resolve().parent.parent / "web"
PREFS = (WEB / "src" / "prefs.css").read_text(encoding="utf-8")
CSS = (WEB / "src" / "shell" / "tokens.css").read_text(
    encoding="utf-8"
)  # the accents are tokens: they live with the others


def _lin(v):
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _ratio(a, b):
    def lum(h):
        r, g, bl = (_lin(int(h[i : i + 2], 16)) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl

    x, y = lum(a), lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _accents():
    """{name: (day vars, night vars)} from prefs.css."""
    out = {}
    for name in ("tide", "moss", "plum", "graphite"):
        day = re.search(rf'html\[data-accent="{name}"\] \{{([^}}]*)\}}', CSS).group(1)
        night = re.search(rf'html\[data-accent="{name}"\]:is\([^)]*\) \{{([^}}]*)\}}', CSS).group(1)
        out[name] = tuple(dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6})", b)) for b in (day, night))
    return out


def test_every_accent_passes_aa_in_the_day_and_the_night():
    for name, (day, night) in _accents().items():
        assert _ratio("#ffffff", day["primary"]) >= 4.5, name  # the white label on the fill
        assert _ratio(day["color-vermilion-ink"], "#fffdfb") >= 4.5, name  # words on the day card
        assert _ratio(night["color-vermilion-ink"], "#1e1c23") >= 5.5, (
            name
        )  # words on the night card
        assert _ratio(night["color-vermilion-ink"], "#09080c") >= 5.5, (
            name
        )  # and on the night ground
        # the night rule restates the light as well: the theme's night block would otherwise put the ember light back
        assert "color-vermilion" in night and night["color-vermilion"] == day["color-vermilion"], (
            name
        )


def test_an_accent_beats_both_theme_blocks_by_its_selector():
    # the night block is `:root[data-sky="night"]` (0,2,0); html[data-accent] is (0,1,1), so each accent has its own night rule with :is(), (0,2,1)
    assert CSS.count(':is([data-sky="night"], [data-page-night], [data-theme="dark"])') == 4


def test_the_build_scales_every_pixel_font_size_with_the_text_size_choice():
    for name in ("next.css", "dash.css"):
        css = (dashboard.ASSETS / "web" / name).read_text(encoding="utf-8")
        assert not re.search(r"font-size:\s*[\d.]+px", css), name
        assert css.count("var(--ts,1)") > 50, name
    assert 'html[data-text="130"]' in PREFS and "zoom" not in re.sub(
        r"/\*.*?\*/", "", PREFS, flags=re.DOTALL
    )  # zoom breaks the hit tests that read a box


ROWS = [
    "row-theme",
    "row-accent",
    "row-size",
    "row-density",
    "row-corners",
    "row-glass",
    "row-motion",
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_choice_applies_at_once_is_kept_and_undo_puts_it_back(tmp_path, url):
    out = apage(
        tmp_path,
        url,
        setup(payload(), stub("/api/appearance", {})),
        [
            click("#row-accent .ap-sw[data-id=tide]"),
            ev(
                "[document.documentElement.dataset.accent, getComputedStyle(document.documentElement).getPropertyValue('--primary').trim(), localStorage.getItem('keepfold-prefs'), [...document.querySelectorAll('#row-accent .ap-sw')].map((b) => b.getAttribute('aria-checked'))]"
            ),
            until("!!document.querySelector('.toast button, [data-toast] button')"),
            click(".toast button, [data-toast] button"),
            wait(200),
            ev(
                "[document.documentElement.dataset.accent ?? null, localStorage.getItem('keepfold-prefs')]"
            ),
            click("#row-size .k-seg button:nth-child(4)"),
            ev(
                "[document.documentElement.dataset.text, getComputedStyle(document.documentElement).fontSize, getComputedStyle(document.querySelector('.kr-detail')).fontSize]"
            ),
            click("#row-density .k-seg button:nth-child(2)"),
            click("#row-corners .k-seg button:nth-child(3)"),
            ev(
                "[document.documentElement.dataset.density, document.documentElement.dataset.corners, getComputedStyle(document.querySelector('.k-tile')).borderTopLeftRadius]"
            ),
            ev(
                "document.documentElement.getAttributeNames().filter((n) => n.startsWith('data-')).sort()"
            ),
        ],
    )
    clean(out)
    tide, _, undone, size, shape, attrs = out["v"]
    assert tide[0] == "tide" and tide[1] == "#3a72c3" and tide[2] == '{"accent":"tide"}'
    assert tide[3].count("true") == 1
    assert undone == [None, None]  # Undo: the attribute and the stored key are gone again
    assert (
        size[0] == "130" and size[1] == "20.8px" and float(size[2][:-2]) > 18
    )  # the pixel text of a detail line (14 px) grew with the rem
    assert shape[0] == "compact" and shape[1] == "square" and float(shape[2][:-2]) <= 6
    assert "data-accent" not in attrs  # a default is no attribute


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_reduced_and_off_turn_on_the_reduced_motion_rules_and_tell_the_scripts(tmp_path, url):
    count = "(() => { let n = 0; const w = (rs) => { for (const r of rs) { if (r instanceof CSSMediaRule && /width >= 0px/.test(r.media.mediaText)) n++; if (r.cssRules) w(r.cssRules); } }; for (const s of document.styleSheets) { try { w(s.cssRules); } catch (e) {} } return n; })()"
    out = apage(
        tmp_path,
        url,
        setup(payload(), stub("/api/appearance", {})),
        [
            ev(
                "window.__heard = []; const q = matchMedia('(prefers-reduced-motion: reduce)'); q.addEventListener('change', (e) => window.__heard.push(e.matches)); window.__q = q; [q.matches, "
                + count
                + "]"
            ),
            click("#row-motion .k-seg button:nth-child(2)"),
            ev(
                "[matchMedia('(prefers-reduced-motion: reduce)').matches, matchMedia('(prefers-reduced-motion: no-preference)').matches, matchMedia('(prefers-reduced-motion)').matches, window.__heard, window.__q.matches, "
                + count
                + " > 5, document.documentElement.dataset.motion]"
            ),
            click("#row-motion .k-seg button:nth-child(3)"),
            ev(
                "[document.documentElement.dataset.motion, getComputedStyle(document.querySelector('.k-seg-pill, .k-btn')).transitionDuration]"
            ),
            click("#row-motion .k-seg button:nth-child(1)"),
            ev(
                "[matchMedia('(prefers-reduced-motion: reduce)').matches, window.__heard, "
                + count
                + "]"
            ),
            ev(
                "(async () => { const a = document.body.animate([{ opacity: 0 }, { opacity: 1 }], 500); const off = a.effect.getTiming().duration; return off; })()"
            ),
        ],
    )
    clean(out)
    before, reduced, off, back, anim = out["v"]
    assert before == [False, 0]
    assert (
        reduced[:3] == [True, False, True]
        and reduced[3] == [True]
        and reduced[4] is True
        and reduced[5] is True
        and reduced[6] == "reduced"
    )
    assert off[0] == "off" and off[1] == "0.001s"
    assert (
        back[0] is False and back[1] == [True, False] and back[2] == 0
    )  # back to the computer's own answer, and the rules are the page's again
    assert anim == 500  # Full: a script's animation runs as written


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_brain_look_and_the_sound_options_are_kept_where_the_engine_and_the_sound_module_read_them(
    tmp_path, url
):
    out = apage(
        tmp_path,
        url,
        setup(payload(), stub("/api/appearance", {})),
        [
            ev(
                "localStorage.setItem('keepfold.brain.style', JSON.stringify({ quality: 'high' })); 0"
            ),
            click("#row-tone .k-seg button:nth-child(2)"),
            click("#row-shape .k-seg button:nth-child(2)"),
            click("#row-labels .k-seg button:nth-child(2)"),
            click("#row-sites [role=switch], #row-sites .k-sw"),
            ev("JSON.parse(localStorage.getItem('keepfold.brain.style'))"),
            click("#row-volume .k-seg button:nth-child(2)"),
            click("#row-events .k-chip:nth-child(3)"),
            ev(
                "[JSON.parse(localStorage.getItem('keepfold-sound-opts')), [...document.querySelectorAll('#row-events .k-chip')].map((c) => c.getAttribute('aria-pressed'))]"
            ),
            click("#brain-look .st-head button"),
            wait(200),
            ev("localStorage.getItem('keepfold.brain.style')"),
        ],
    )
    clean(out)
    _, kept, sound, reset = out["v"]
    assert kept == {
        "quality": "high",
        "tone": "spectrum",
        "shape": "square",
        "labels": "clusters",
        "sites": False,
    }  # the render quality stays
    assert sound[0] == {"volume": 0.5, "off": ["tap"]} and sound[1] == [
        "true",
        "true",
        "false",
        "true",
        "true",
    ]
    assert reset == '{"quality":"high"}'  # Reset the Brain: only the look goes
