# ruff: noqa: E501
"""DESIGN.md: keep motion under 300 ms, ease-out, and off for keyboard actions (pure Python, no browser).
Scans web/src/**/*.css: every transition duration and every finite animation duration is at most 300 ms
(literal ms/s, or var(--duration-*) resolved from the CSS), and prefers-reduced-motion is covered."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "web" / "src"
LIMIT_MS = 300
# (file, animation name): why it may run longer. A looping animation (infinite) is exempt by rule, not listed.
EXEMPT: dict[tuple[str, str], str] = {
    (
        "mascot.css",
        "mascot-wake-eye",
    ): "the mascot character state: the eye opening once when it wakes, not interface motion",
    (
        "mascot.css",
        "mk-hop-sq",
    ): "the mascot character, not interface motion: a tap's startled hop, its squash and stretch",
    (
        "mascot.css",
        "mk-hop-h",
    ): "the mascot character, not interface motion: a tap's startled hop, its height (the shadow and the legs follow it)",
    (
        "mascot.css",
        "mk-pop",
    ): "the mascot character, not interface motion: a tap's flap pop on the lid",
    (
        "mascot.css",
        "mk-rattle",
    ): "the mascot character, not interface motion: the flustered rattle after a streak of five quick taps, then it straightens up",
    (
        "mascot.css",
        "mk-stretch",
    ): "the mascot character, not interface motion: a tap at night: the mascot stands for a stretch",
    (
        "mascot.css",
        "mk-chomp",
    ): "the mascot character, not interface motion: the chomp when something is kept or a drop is taken",
    (
        "mascot.css",
        "mk-chomp-legs",
    ): "the mascot character, not interface motion: the chomp's leg splay on impact",
    (
        "mascot.css",
        "mk-chomp-lid",
    ): "the mascot character, not interface motion: the chomp's lid snapping wide and shut",
    (
        "mascot.css",
        "mk-yawn-lid",
    ): "the mascot character, not interface motion: the lid of the yawn on the way into night and of a night stretch: it opens slowly, holds, closes softly",
    (
        "mascot.css",
        "mk-yawn-eye",
    ): "the mascot character, not interface motion: the eyes of the yawn closing and opening",
    (
        "mascot.css",
        "mk-shift",
    ): "the mascot character, not interface motion: a micro-behaviour every 15-30 s: weight shifts onto two legs",
    (
        "mascot.css",
        "mk-tap-foot",
    ): "the mascot character, not interface motion: the micro-behaviour's third foot, tapping",
    (
        "mascot.css",
        "mk-glance",
    ): "the mascot character, not interface motion: a micro-behaviour: a glance left and right",
    (
        "mascot.css",
        "mk-peek",
    ): "the mascot character, not interface motion: a micro-behaviour: the lid cracks to peek inside, then snaps shut",
    (
        "mascot.css",
        "mk-peek-eyes",
    ): "the mascot character, not interface motion: the eyes of the peek looking into the box",
}

_FILES = {
    p: re.sub(r"/\*.*?\*/", "", p.read_text(encoding="utf-8"), flags=re.DOTALL)
    for p in SRC.rglob("*.css")
}
_VARS = {
    m[1]: m[2].strip()
    for css in _FILES.values()
    for m in re.finditer(r"(--[\w-]+)\s*:\s*([^;}]+)", css)
}
_TIME = re.compile(r"^-?[\d.]+m?s$")


def _ms(tok: str) -> float | None:
    if m := re.fullmatch(r"var\((--[\w-]+)(?:,\s*([^)]+))?\)", tok):
        tok = _VARS.get(m[1], m[2] or "").strip()
    if not _TIME.match(tok):
        return None
    return float(tok[:-2]) if tok.endswith("ms") else float(tok[:-1]) * 1000


def _parts(value: str) -> list[str]:
    return [p.strip() for p in re.split(r",(?![^(]*\))", value) if p.strip()]


def _offenders() -> list[str]:
    bad = []
    for path, css in _FILES.items():
        for m in re.finditer(r"(?<![\w-])(transition|animation)(-duration)?\s*:\s*([^;}]+)", css):
            prop, longhand, value = m[1], m[2], m[3]
            for part in _parts(value):
                if prop == "animation" and re.search(r"\binfinite\b", part):
                    continue
                toks = part.split() if not longhand else [part]
                # the first time value of a shorthand is the duration (the second is the delay)
                dur = next(
                    (_ms(t) for t in re.findall(r"var\([^)]*\)|\S+", part) if _ms(t) is not None),
                    None,
                )
                if dur is None or dur <= LIMIT_MS:
                    continue
                name = toks[0] if prop == "animation" and not longhand else prop
                if (path.name, name) in EXEMPT:
                    continue
                bad.append(
                    f"{path.relative_to(SRC)}: {prop}{longhand or ''}: {value.strip()} ({dur:g} ms)"
                )
    return bad


def test_every_transition_and_finite_animation_is_at_most_300_ms():
    assert not _offenders()


def test_the_scan_sees_the_motion_it_polices():
    assert sum(len(re.findall(r"(?<![\w-])transition\s*:", css)) for css in _FILES.values()) > 20
    assert _ms("var(--duration-sheet)") == 280 and _ms("0.2s") == 200


def test_prefers_reduced_motion_covers_every_file_with_motion():
    theme = _FILES[SRC / "shell" / "tokens.css"]
    # a global reset in shell/tokens.css: animations shortened, transitions off, on every element
    assert re.search(
        r"@media \(prefers-reduced-motion: reduce\)\s*\{\s*\*, \*::before, \*::after\s*\{[^}]*"
        r"animation-duration[^}]*transition-property: none",
        theme,
    )
    with_motion = [
        p
        for p, css in _FILES.items()
        if re.search(r"(?<![\w-])(transition|animation)\s*:\s*(?!none|0)", css)
    ]
    assert with_motion  # each is covered by that reset; the list is what the reset protects
