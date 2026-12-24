"""keepfold.answer_key.key_matches: the one rule the engine's forcing, the levels fold and the
spot-check list share. Forgiving about form, conservative about content."""

import pytest

from keepfold.answer_key import key_matches

CASES = [
    # multiple choice: an option letter or number key
    ("B", "B", True),
    ("B", "B) stack", True),
    ("B", "b.", True),
    ("B", "Option B - stack", True),
    ("B", "(B)", True),
    ("(c)", "C: queue", True),
    ("option B", "b) stack", True),
    ("3", "3) the third one", True),
    ("B", "BC", False),
    ("B", "A) stack", False),
    ("B", "a stack is B", False),
    ("B", "Both", False),
    ("a", "a stack of plates", False),
    # case, whitespace, punctuation, quotes, trailing period
    ("Stack", "  stack. ", True),
    ("stack", '"Stack"', True),
    ("O(n log n)", "o( n log n )", True),
    # numbers
    ("0.5", ".5", True),
    ("0.50", "0.5", True),
    ("1000", "1,000", True),
    ("1/2", "0.5", True),
    ("0.5", "1/2", True),
    ("1/3", "0.333", False),
    ("12", "120", False),
    ("12", "12.5", False),
    ("5 m", "5 m", True),
    ("5", "5 m", True),
    ("5 m", "5 km", False),
    ("5 m", "5", True),
    ("12", "it is 12.", True),
    ("12", "between 12 and 13", False),
    ("12", "1 of 12", False),
    # short text: whole word or phrase in a short answer
    ("stack", "it is a stack", True),
    ("binary search", "Binary search, I think", True),
    ("true", "untrue", False),
    ("true", "not true", False),
    ("true", "true", True),
    ("stack", "stacks", False),
    ("stack", "a queue", False),
    # a long free-text answer is never matched by containment
    ("stack", "the structure you want here is a stack because " + "words " * 12, False),
    # empty
    ("stack", "", False),
    ("", "stack", False),
]


@pytest.mark.parametrize(("key", "answer", "want"), CASES)
def test_key_matches(key, answer, want):
    assert key_matches(key, answer) is want


def test_the_cases_are_enough():
    assert len(CASES) >= 25
