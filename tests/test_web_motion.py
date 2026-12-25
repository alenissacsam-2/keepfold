# ruff: noqa: E501
"""DESIGN.md: keep motion under 300 ms, ease-out, and off for keyboard actions (pure Python, no browser).
Scans web/src/**/*.css: every transition duration and every finite animation duration is at most 300 ms (the number roll, --dur-number, the page-entry count-up, --dur-roll, and the kept pulse, --dur-kept, may pass it)
(literal ms/s, or var(--duration-*) resolved from the CSS), and prefers-reduced-motion is covered: it keeps the fades and drops the movement.
Also: the motion tokens of KEEPFOLD-PREMIUM-UI 4.1 exist in shell/tokens.css and equal their mirror in web/src/motion.ts, and no transition moves layout."""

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
                if re.search(r"var\(--dur-(number|roll|kept)\)", part):
                    continue  # 4.1: only a number rolling to its value and the kept pulse may reach 500 ms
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
    # a global reset in shell/tokens.css: animations shortened, transitions cut to the fades, on every element
    m = re.search(
        r"@media \(prefers-reduced-motion: reduce\)\s*\{\s*\*, \*::before, \*::after\s*\{([^}]*animation-duration[^}]*)\}",
        theme,
    )
    assert m
    props = re.search(r"transition-property:\s*([^;]+?)\s*!important", m[1])[1].split(", ")
    # reduced motion keeps fades and drops movement (4.5): opacity and colours transition, nothing that moves does
    assert {"opacity", "background-color", "color", "border-color"} <= set(props)
    assert not {
        "transform",
        "translate",
        "scale",
        "rotate",
        "filter",
        "clip-path",
        "width",
        "height",
    } & set(props)
    assert re.search(r"transition-duration:\s*var\(--duration-reduced\) !important", m[1])
    with_motion = [
        p
        for p, css in _FILES.items()
        if re.search(r"(?<![\w-])(transition|animation)\s*:\s*(?!none|0)", css)
    ]
    assert with_motion  # each is covered by that reset; the list is what the reset protects


# ---- the motion tokens (KEEPFOLD-PREMIUM-UI 4.1): in shell/tokens.css, mirrored in web/src/motion.ts ----
TOKEN_TO_KEY = {
    "--dur-press": "press",
    "--dur-hover": "hover",
    "--dur-pop-in": "popIn",
    "--dur-pop-out": "popOut",
    "--dur-sheet-in": "sheetIn",
    "--dur-sheet-out": "sheetOut",
    "--dur-toast-in": "toastIn",
    "--dur-toast-out": "toastOut",
    "--dur-page": "page",
    "--dur-theme": "theme",
    "--dur-wash": "wash",
    "--dur-number": "number",
    "--dur-roll": "roll",
    "--dur-kept": "kept",
}
_MOTION_TS = (SRC / "motion.ts").read_text(encoding="utf-8")


def test_every_motion_token_exists_and_motion_ts_mirrors_its_number():
    for token, key in TOKEN_TO_KEY.items():
        assert _ms(f"var({token})") is not None, f"{token} is not declared as a time"
        m = re.search(rf"\b{key}:\s*(\d+)", _MOTION_TS)
        assert m and int(m[1]) == _ms(f"var({token})"), f"motion.ts DUR.{key} differs from {token}"
    assert _ms("var(--duration-reduced)") == 120 and re.search(r"reduced:\s*120", _MOTION_TS)
    # the three curves and the press scale
    assert _VARS["--ease-out"] == "cubic-bezier(0.22, 1, 0.36, 1)"
    assert _VARS["--ease-in-out"] == "cubic-bezier(0.65, 0, 0.35, 1)"
    assert _VARS["--ease-exit"] == "cubic-bezier(0.4, 0, 1, 1)"
    assert _VARS["--press-scale"] == "0.97" and "PRESS_SCALE = 0.97" in _MOTION_TS
    springs = {
        "lens": "visualDuration: 0.3, bounce: 0.1",
        "switch": "visualDuration: 0.25, bounce: 0.15",
        "sheet": "visualDuration: 0.35, bounce: 0.08",
    }
    for name, spring in springs.items():
        assert re.search(rf"{name}: \{{ type: 'spring', {spring} \}}", _MOTION_TS), name


def test_only_the_number_roll_the_count_up_the_kept_pulse_and_the_theme_wash_may_pass_300_ms():
    # the wash travels across the whole window from the theme control, so it gets time to be seen as a gradient (650 ms; WAAPI runs it, no CSS animation)
    over = {t for t in TOKEN_TO_KEY if _ms(f"var({t})") > LIMIT_MS}
    assert over == {"--dur-number", "--dur-roll", "--dur-kept", "--dur-wash"}


# transitions that move layout: none, except a grid-row collapse (the measured-height trick, 4.4 disclosures) and what is listed here to burn down
LAYOUT = re.compile(
    r"(width|height|top|left|right|bottom|margin[\w-]*|padding[\w-]*|max-height|min-height|inset)"
)
KNOWN_LAYOUT = {
    ("dash/study/study.css", "width")
}  # .st4-rv-bar i: pflows moves it to transform: scaleX (spec 4.2)


def test_no_transition_animates_a_layout_property():
    bad = []
    for path, css in _FILES.items():
        rel = str(path.relative_to(SRC)).replace("\\", "/")
        for m in re.finditer(r"(?<![\w-])transition(-property)?\s*:\s*([^;}]+)", css):
            for part in _parts(m[2]):
                prop = part.split()[0]
                if LAYOUT.fullmatch(prop) and (rel, prop) not in KNOWN_LAYOUT:
                    bad.append(f"{rel}: {part}")
    assert not bad, bad


def test_the_keyboard_rule_keeps_fades_and_snaps_movement():
    base = _FILES[SRC / "base.css"]
    m = re.search(
        r'html\[data-input="key"\][^{]*\{\s*transition-property:\s*([^;]+?)\s*!important', base
    )
    assert m
    props = set(m[1].split(", "))
    assert {"opacity", "background-color"} <= props
    assert not {"transform", "translate", "scale", "filter", "clip-path"} & props
