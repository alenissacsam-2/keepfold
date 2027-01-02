"""keepfold.symkey: equivalent answers for algebra, Big-O and boolean keys; no eval."""

import importlib.util
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold.answer_key import key_matches
from keepfold.symkey import canon, equivalent

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "exp_symkeys.py"
_spec = importlib.util.spec_from_file_location("exp_symkeys", _SCRIPT)
assert _spec and _spec.loader
_exp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_exp)  # the 30 pre-registered pairs live there


@pytest.mark.parametrize(("key", "answer", "same"), _exp.PAIRS)
def test_planted_pairs_through_key_matches(key, answer, same):
    assert key_matches(key, answer) is same


@pytest.mark.parametrize(
    ("key", "answer", "same"),
    [
        ("O(n log n)", "n log n", True),  # the O( ) may be dropped
        ("O(n log n)", "Theta(n log n)", False),  # O is not Theta
        ("O(n)", "O(n) time", True),
        ("O(n!)", "O(n!)", True),
        ("O(2^n)", "O(2^(n))", True),
        ("O(sqrt(n))", "O(n^0.5)", True),
        ("O(n^2)", "O(n^2 log n)", False),
        ("O(1)", "O(5)", True),
        ("x*x", "x^2", True),
        ("1/x + 1/y", "(x+y)/(x*y)", True),
        ("x - y", "y - x", False),
        ("a -> b", "!a | b", True),
        ("a and b", "x and y", False),
        ("a and (b or not b)", "a", True),
        ("a or (b and not b)", "a & (c | ~c)", True),
    ],
)
def test_more_shapes(key, answer, same):
    assert equivalent(key, answer) is same


@pytest.mark.parametrize(
    ("key", "answer"),
    [
        ("2026-12-28", "1986"),  # a number-only key is never algebra
        ("stack or queue", "a stack or queue"),
        ("well-known", "known-well"),
        ("2x+2", "the answer is 2(x+1) because of factoring"),
        ("2x+2", "2/x"),
        ("x/(x+1)", "1"),  # division by a sum: no opinion
        ("1/2x", "1/(2x)"),  # ambiguous: no opinion
        ("x+1", "__import__('os').system('echo hi')"),
        ("x+1", "9**9**9"),
        ("x+1", "(((((((((((x)))))))))))" * 50),
        ("not x", "not " * 500 + "x"),
    ],
)
def test_no_opinion_never_matches(key, answer):
    assert not equivalent(key, answer)


# ---- properties ----------------------------------------------------------------------------

_alg = st.recursive(
    st.sampled_from(["x", "y", "1", "2", "3", "0.5"]),
    lambda sub: st.one_of(
        st.builds("({}+{})".format, sub, sub),
        st.builds("({}-{})".format, sub, sub),
        st.builds("({}*{})".format, sub, sub),
        st.builds("({})^2".format, sub),
    ),
    max_leaves=6,
)
_boolx = st.recursive(
    st.sampled_from(["a", "b", "c", "1", "0"]),
    lambda sub: st.one_of(
        st.builds("({} and {})".format, sub, sub),
        st.builds("({} or {})".format, sub, sub),
        st.builds("({} xor {})".format, sub, sub),
        st.builds("(not {})".format, sub),
    ),
    max_leaves=6,
)


def _render(nf) -> str:
    """Text for an algebra normal form, to read back."""
    terms = []
    for mono, c in sorted(nf[1], key=str):
        facs = [f"({Fraction(c)})"] + [f"{a[1]}^({int(e)})" for a, e in mono]
        terms.append("*".join(facs))
    return "+".join(terms) or "0"


@settings(max_examples=60, deadline=None)
@given(_alg)
def test_alg_normal_form_is_idempotent(e):
    first = canon(f"{e}+x", "alg")  # +x keeps a letter in play; the family is given
    assert canon(_render(first), "alg") == first


@settings(max_examples=60, deadline=None)
@given(_alg, _alg, _alg)
def test_alg_distributes_and_commutes(a, b, c):
    assert equivalent(f"x*({a}+{b})", f"x*{a}+x*{b}")
    assert equivalent(f"({a})+({b})+{c}+x", f"x+{c}+({b})+({a})")


@settings(max_examples=60, deadline=None)
@given(_boolx)
def test_bool_double_negation_and_idempotent_or(e):
    assert equivalent(f"not not {e} and a or a", f"a or ({e} and a) or a")
    assert canon(f"{e} or {e} or a", "bool") == canon(f"a or {e}", "bool")


def test_an_answer_that_cancels_to_zero_matches_the_key_zero():
    """x-x is 0 and x^2+0*x is x^2: the literal 0 is the empty sum, as a cancelled one is, so a
    right answer written another way is not marked partial (found by the idempotence property)."""
    assert equivalent("x-x", "0") and equivalent("x^2+0*x", "x^2") and equivalent("x+0=5", "x=5")
    assert canon("(x-(x+x))+x", "alg") == canon("0", "alg")
    assert not equivalent("x-x", "1")
