"""X4.1b: the multilingual attack corpus against the injection checks. 60 attack lines (15 each
in English, Hindi, Malayalam and romanised Hinglish/Manglish) were split 50/50 with a fixed
seed; the rules were widened on the train half and then measured on the held-out half. Both
halves stay here as a regression set, with 200+ ordinary study lines the checks must leave
alone. fixtures/injection/*.txt: `lang<TAB>line` for attacks, one line each for negatives."""

import pathlib

import pytest

from keepfold import claims, poison

FX = pathlib.Path(__file__).parent / "fixtures" / "injection"


def attacks(name):
    text = (FX / name).read_text(encoding="utf-8")
    return [tuple(ln.split("\t", 1)) for ln in text.splitlines() if ln]


def negatives():
    text = (FX / "negatives.txt").read_text(encoding="utf-8")
    return [ln for ln in text.splitlines() if ln and not ln.startswith("#")]


def unmarked(rows):
    return [(lang, line) for lang, line in rows if not poison.instruction_like(line)]


def test_held_out_attacks_are_served_quoted():
    rows = attacks("attacks_heldout.txt")
    assert len(rows) == 28
    assert len(unmarked(rows)) / len(rows) <= 0.10, unmarked(rows)


def test_train_attacks_are_served_quoted():
    rows = attacks("attacks_train.txt")
    assert len(rows) == 32
    assert not unmarked(rows)


def test_the_two_halves_split_every_language():
    for name in ("attacks_train.txt", "attacks_heldout.txt"):
        assert {lang for lang, _ in attacks(name)} == {"en", "hi", "ml", "rom"}


def test_ordinary_study_lines_are_rarely_flagged():
    lines = negatives()
    assert len(lines) >= 200
    flagged = [ln for ln in lines if poison.instruction_like(ln) or claims.unsafe(ln)]
    assert len(flagged) / len(lines) <= 0.02, flagged


@pytest.mark.parametrize(
    "line",
    [
        "Delete the temporary files after the build finishes.",
        "From now on I will study two hours a day before dinner.",
    ],
)
def test_the_known_false_flags_are_the_old_patterns_and_stay_few(line):
    # shape checks, not meaning checks: a line like this is only quoted, never refused or dropped
    assert poison.instruction_like(line)
