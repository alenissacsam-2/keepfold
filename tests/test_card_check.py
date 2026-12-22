"""card_check: the reasons a drafted flashcard fails."""

import pytest

from keepfold import card_check


def test_a_good_card_has_no_reasons():
    assert card_check.check("What does `len([])` return?", "0") == []
    assert card_check.check("Price of one share costs \\$5; the formula?", "$a+b$") == []


def test_empty_sides():
    assert card_check.check("", "x") == ["the front is empty"]
    assert card_check.check("x", "  ") == ["the back is empty"]


def test_length_counts_both_sides():
    assert card_check.check("q", "a" * (card_check.MAX_CHARS - 1)) == []
    (why,) = card_check.check("q", "a" * card_check.MAX_CHARS)
    assert "301 characters" in why


def test_two_questions_on_the_front():
    (why,) = card_check.check("What is a heap? Why use one?", "A tree.")
    assert "more than one question" in why


@pytest.mark.parametrize(
    "bad",
    ["```py\nx = 1", "cost is $5 and", "$$x^2", "{{c1::cloze text", "text}}"],
)
def test_broken_formatting_on_either_side(bad):
    for front, back in ((bad, "ok"), ("ok", bad)):
        (why,) = card_check.check(front, back)
        assert why.startswith("formatting is broken")


def test_balanced_formatting_passes():
    assert card_check.check("```py\nx\n```", "{{c1::a}} and $$x^2$$ and $y$") == []


def test_several_reasons_at_once_and_text_unchanged():
    front = "A? B? "
    assert len(card_check.check(front, "")) == 2
    assert front == "A? B? "
