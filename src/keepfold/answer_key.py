"""Does a learner's answer match an ask's answer key? One pure rule for the engine's forcing
(`Keepfold._graded`), the fold's verified/partial decision and the spot-check list, so they never
disagree. Forgiving about form (case, punctuation, option labels, number spelling, a short
sentence around the key), strict about content: a long free-text answer is never matched by
containment, and a negated sentence is not either. An algebra, Big-O or boolean key also matches
an equivalent expression (`2x+2` = `2(x+1)`; see symkey.py)."""

import re
from fractions import Fraction

from keepfold.events import norm_answer
from keepfold.symkey import equivalent

SHORT_ANSWER_WORDS = 12  # containment only for an answer this short; longer is free text
WEAK_KEY_CHARS = 2  # a key this short ("n", "x", "nn") matches only as the whole answer
_VARIABLES = "nxyzk"  # a unit-less number followed by one of these is a term ("2n"), not a unit
_QUOTES = " \t\"'\u201c\u201d\u2018\u2019"
_EDGE = _QUOTES + ".,;:!?"
_OPTION_KEY = re.compile(r"(?:(?:option|choice|answer)\s+)?[(\[]?([a-j]|\d{1,2})[)\]]?")
_NUM = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?(?:/\d+)?"
_NUMBER = re.compile(rf"({_NUM})\s*([a-z%\u00b0/\u00b2\u00b3]*)")
_NUM_TOKEN = re.compile(
    r"(?<![\w.,/])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:/\d+)?(?![\w/]|[.,]\d)"
)
# an operator, or a lone ASCII letter that is not a word ("n over 2", "x = 2", "n^2"): a number
# found there belongs to an expression, not to a sentence that gives it as the answer
_EXPR = re.compile(r"[\^*+=<>_\u00b2\u00b3\u221a]|(?<!\w)[b-hj-z](?!\w)", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|no|never|none|neither|nor)\b|n't\b")


def _clean(s: str) -> str:
    """Normalised; quotes around it and punctuation after it dropped (a leading "." stays: ".5")."""
    return norm_answer(s).strip(_QUOTES).rstrip(_QUOTES + ".,;:!?")


def _value(text: str) -> Fraction | None:
    """A number's exact value ('1,000', '.5', '1/2'), or None when it is not one."""
    text = text.replace(",", "")
    try:
        return Fraction(text)
    except ValueError, ZeroDivisionError:
        return None


def _number_parts(s: str) -> tuple[Fraction, str] | None:
    """(value, trailing unit) of an answer that is just a number and maybe a unit."""
    m = _NUMBER.fullmatch(s)
    if not m or not m.group(1):
        return None
    value = _value(m.group(1))
    return None if value is None else (value, m.group(2))


def _option_matches(letter: str, answer: str) -> bool:
    """The answer's leading option token is `letter`: 'B) stack', 'b.', '(B)', 'Option B - x'."""
    token = re.escape(letter)
    named = rf"(?:option|choice|answer)\s*[(\[]?{token}(?:[)\]:]|\.(?!\d)|\s|$)"
    bare = rf"[(\[]?{token}(?:[)\]]|\.(?!\d)|:|\s+[-\u2013\u2014]|$)"
    return bool(re.match(named, answer) or re.match(bare, answer))


def _number_matches(key: tuple[Fraction, str], answer: str) -> bool:
    value, unit = key
    got = _number_parts(answer)
    if got is not None:
        return got[0] == value and (
            got[1] == unit or (not unit and got[1] not in tuple(_VARIABLES)) or not got[1]
        )
    if unit:  # a key with a unit is matched whole only
        return False
    nums = [_value(t) for t in _NUM_TOKEN.findall(answer)]  # 'it is 12.' : exactly one number
    return (
        len(answer.split()) <= SHORT_ANSWER_WORDS
        and nums == [value]
        and not _NEGATION.search(answer)
        and not _EXPR.search(answer)
    )


def _contained(key: str, answer: str) -> bool:
    """The key as a whole word or phrase inside a short, non-negated answer. A weak key (one or
    two characters) is never found inside a longer answer: it fits "n log n" and "n^2" alike."""
    if len(key) <= WEAK_KEY_CHARS or len(answer.split()) > SHORT_ANSWER_WORDS:
        return False
    if not re.search(rf"(?<!\w){re.escape(key)}(?!\w)", answer):
        return False
    return not (_NEGATION.search(answer) and not _NEGATION.search(key))


def key_matches(key: str, answer: str) -> bool:
    """True when `answer` gives the same answer as `key`. See the module docstring."""
    if norm_answer(answer) == norm_answer(key):
        return True
    k, a = _clean(key), _clean(answer)
    if not k or not a:
        return False
    if k == a:
        return True
    option = _OPTION_KEY.fullmatch(norm_answer(key).strip(_EDGE))
    if option and _option_matches(option.group(1), norm_answer(answer)):
        return True  # a miss falls through: a key like "12" is also a number
    number = _number_parts(k)
    if number and _number_matches(number, a):
        return True
    # last: the same algebra, Big-O or boolean expression written differently (symkey.py)
    return (not number and _contained(k, a)) or equivalent(key, answer)
