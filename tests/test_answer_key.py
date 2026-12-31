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
    # a weak key (one or two characters) matches only when it is the whole answer
    ("n", "n", True),
    ("n", "N", True),
    ("n", "about n over two on average, n at worst maybe", False),
    ("n", "n log n", False),
    ("n", "n^2", False),
    ("n", "n squared", False),
    ("n", "not n", False),
    ("n", "it is n", False),
    ("nn", "it is nn", False),
    ("O(n)", "O(n)", True),
    ("O(n)", "it is O(n)", True),
    ("O(n)", "O(n log n)", False),
    ("O(n log n)", "O(nlogn)", True),
    ("2(x+1)", "2x+2", True),
    ("\u0939\u0948", "\u0939\u0948", True),  # Hindi "hai": 2 code points, so weak
    ("\u0939\u0948", "\u092f\u0939 \u0939\u0948", False),
    ("\u0939\u093e\u0901", "\u0939\u093e\u0901", True),
    ("\u0d06\u0d23\u0d4d", "\u0d05\u0d24\u0d4d \u0d06\u0d23\u0d4d", True),  # Malayalam word, 3 cp
    # a number key is not found next to a variable or an operator
    ("2", "n^2", False),
    ("2", "2n", False),
    ("2", "n over 2", False),
    ("2", "x = 2", False),
    ("2", "2", True),
    ("2", "it is 2", True),
    ("0", "0", True),
    ("1", "not 1", False),
    ("1", "n", False),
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
