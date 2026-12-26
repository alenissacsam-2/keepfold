# ruff: noqa: E501
"""Phase 4 critique pass: static pins (no browser) for C4 and the CSS the lead's,, A1, N3 and items ask for."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "web" / "src"


def _app_sources():
    return [
        p
        for p in SRC.rglob("*")
        if p.suffix in {".ts", ".tsx", ".css"}
        and "dash" not in p.relative_to(SRC).parts[:1]
        and p.name != "dash.tsx"
    ]


# The language picker's "name \u00b7 English" pair (the owner's request, 26 Dec) is a name pair, not
# a meta string: only its exact template `${l.name} \u00b7 ${l.english}` is let through.
_NAME_PAIR = re.compile(r"\$\{l\.name\} (?:·|\\u00b7) \$\{l\.english\}")


def test_c4_no_middle_dot_meta_string_on_any_app_screen():
    bad = [
        p.name
        for p in _app_sources()
        if re.search(
            r"·|\\u00b7|&middot;",
            _NAME_PAIR.sub("", p.read_text(encoding="utf-8")),
            re.IGNORECASE,
        )
    ]
    assert bad == []


def test_s2_done_marker_is_a_check_in_a_ring_not_a_radio():
    s = (SRC / "screens" / "setup.tsx").read_text(encoding="utf-8")
    assert "done ? <Check " in s and 'r="7.5"' not in s
    assert not re.search(
        r"\.step\[data-done\] \.step-mark \{ border: 0",
        (SRC / "setup.css").read_text(encoding="utf-8"),
    )


def test_s1_sources_are_rows_on_one_sheet_two_columns_from_1100px():
    css = (SRC / "setup.css").read_text(encoding="utf-8")
    assert re.search(
        r"\.gcard \{[^}]*border-top: 1px solid var\(--hair\)", css
    ) and "border-radius" not in re.search(r"\.gcard \{[^}]*\}", css).group(0)
    assert re.search(
        r"@media \(min-width: 1100px\) \{ \.gcards \{ grid-template-columns: repeat\(2,", css
    )


def test_a1_goal_input_takes_the_rows_free_width():
    assert re.search(
        r"\.abt-in \{ width: 100%; max-width: none; \}",
        (SRC / "about.css").read_text(encoding="utf-8"),
    )


def test_n3_receipt_shares_the_cards_measure():
    assert ".rcard { max-width: 62ch;" in (SRC / "cards.css").read_text(encoding="utf-8")
    assert ".rq-receipt { max-width: 62ch;" in (SRC / "screens" / "queue.css").read_text(
        encoding="utf-8"
    )


def test_g1_the_main_column_has_top_space():
    assert re.search(
        r"^\.ks-main \{[^}]*padding: 30px var\(--ks-pad\) ",
        (SRC / "shell" / "shell.css").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
