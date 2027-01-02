"""Symbolic equivalence for answer keys: is `2(x+1)` the same answer as `2x+2`?

Three families, picked from the KEY: algebra (polynomials and equations), Big-O, and boolean
expressions. Each side is read by a tokenizer plus a recursive-descent parser into a normal form;
two answers are equivalent when both parse fully in the key's family and their normal forms are
equal. Nothing is evaluated as code (no eval, no exec, no sympy): the parser only builds
polynomials or a tree. Anything it cannot read completely is "no opinion" (False), so a sentence
around the answer, an unknown function or an ambiguous form never matches.

shortcut: algebra covers polynomials with constant divisors and monomial divisors (no division by
a sum, no roots, no functions); upgrade to sympy only if that becomes a dependency.
shortcut: Big-O drops coefficients and compares dominant terms of n^a, (log n)^b, k^n and n!; the
log base is ignored and log of a sum is unsupported.
"""

import re
from fractions import Fraction
from itertools import product

from keepfold.events import norm_answer

MAX_LEN = 120
MAX_POW = 8  # a sum raised to a power is expanded up to here
MAX_TERMS = 400
MAX_BOOL_VARS = 8

_Atom = tuple  # ("v", name) | ("log", name) | ("fact", name) | ("exp", name, base)
_Mono = tuple  # sorted ((atom, Fraction exponent), ...); () is the constant 1
_Poly = dict  # {_Mono: Fraction coefficient}, no zero coefficients


class _Unsupported(Exception):
    """The text is not fully readable in this family: no opinion."""


# ---- polynomials -------------------------------------------------------------------------


def _padd(p: _Poly, q: _Poly, sign: int = 1) -> _Poly:
    out = dict(p)
    for m, c in q.items():
        v = out.get(m, 0) + sign * c
        if v:
            out[m] = v
        else:
            out.pop(m, None)
    return out


def _mmul(a: _Mono, b: _Mono) -> _Mono:
    d = dict(a)
    for atom, e in b:
        d[atom] = d.get(atom, 0) + e
    return tuple(sorted((k, v) for k, v in d.items() if v))


def _pmul(p: _Poly, q: _Poly) -> _Poly:
    if len(p) * len(q) > MAX_TERMS:
        raise _Unsupported
    out: _Poly = {}
    for m1, c1 in p.items():
        for m2, c2 in q.items():
            m = _mmul(m1, m2)
            v = out.get(m, 0) + c1 * c2
            if v:
                out[m] = v
            else:
                out.pop(m, None)
    return out


def _pinv(p: _Poly) -> _Poly:
    """1/p for a single term only (a number or a monomial); a sum has no such inverse here."""
    if len(p) != 1:
        raise _Unsupported
    ((mono, c),) = p.items()
    return {tuple((a, -e) for a, e in mono): 1 / c}


def _const(p: _Poly) -> Fraction | None:
    if not p:
        return Fraction(0)
    return p.get(()) if len(p) == 1 else None


def _single_var(p: _Poly) -> str | None:
    if len(p) == 1:
        ((mono, c),) = p.items()
        if c == 1 and len(mono) == 1 and mono[0][0][0] == "v" and mono[0][1] == 1:
            return mono[0][0][1]
    return None


def _ppow(p: _Poly, e: Fraction, big: bool) -> _Poly:
    if e.denominator == 1 and 0 <= e <= MAX_POW:
        out: _Poly = {(): Fraction(1)}
        for _ in range(int(e)):
            out = _pmul(out, p)
        return out
    if len(p) != 1 or abs(e) > 64 or (e.denominator != 1 and not big):
        raise _Unsupported
    ((mono, c),) = p.items()
    coef = c ** int(e) if e.denominator == 1 else Fraction(1)  # Big-O ignores a root's constant
    return {tuple((a, x * e) for a, x in mono): coef}


def _pow(base: _Poly, ex: _Poly, big: bool) -> _Poly:
    e = _const(ex)
    if e is not None:
        return _ppow(base, e, big)
    b, var = _const(base), _single_var(ex)  # k^n: a whole-number base over one variable
    if not (big and b is not None and b.denominator == 1 and b >= 2 and var):
        raise _Unsupported
    return {((("exp", var, int(b)), Fraction(1)),): Fraction(1)}


def _plog(arg: _Poly) -> _Poly:
    """log of a single term is a sum of logs of its variables (a constant's log is a constant)."""
    if len(arg) != 1:
        raise _Unsupported
    ((mono, _),) = arg.items()
    out: _Poly = {}
    for atom, e in mono:
        if atom[0] != "v":
            raise _Unsupported
        out = _padd(out, {((("log", atom[1]), Fraction(1)),): e})
    return out or {(): Fraction(1)}


# ---- tokenizer and parser (algebra and Big-O) ---------------------------------------------

_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([a-z_]+\d*)|(\*\*|[-+*/^()!=]))")
_FUNCS = {"sin", "cos", "tan", "log", "ln", "exp", "sqrt", "abs", "lg"}
_SYMBOLS = str.maketrans(
    {"\u00d7": "*", "\u00b7": "*", "\u2212": "-", "\u00f7": "/", "\u00b2": "^2", "\u00b3": "^3"}
)


def _words(word: str, big: bool) -> list[tuple[str, str]]:
    if big:  # 'nlogn' -> n, log, n
        parts = re.findall(r"log_?\d*|lg|ln|sqrt|[a-z]", word)
        if "".join(parts) != word:
            raise _Unsupported
        return [("f", p) if len(p) > 1 else ("v", p) for p in parts]
    if not word.isalpha() or len(word) > 3 or word in _FUNCS:
        raise _Unsupported  # a word, not a product of variables
    return [("v", c) for c in word]


def _scan(s: str, pattern: re.Pattern):
    """The groups of each successive token match; anything unmatched but non-blank is no opinion."""
    pos = 0
    while pos < len(s):
        m = pattern.match(s, pos)
        if not m:
            if s[pos:].strip():
                raise _Unsupported
            return
        pos = m.end()
        yield m.groups()


def _tokens(s: str, big: bool) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for num, word, op in _scan(s, _TOKEN):
        out += [("n", num)] if num else [("o", op)] if op else _words(word, big)
    return out


class _Parser:
    def __init__(self, toks: list[tuple[str, str]], big: bool):
        self.t, self.i, self.big = toks, 0, big

    def peek(self) -> tuple[str | None, str | None]:
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def next(self) -> tuple[str, str]:
        if self.i >= len(self.t):
            raise _Unsupported
        self.i += 1
        return self.t[self.i - 1]

    def parse(self) -> _Poly:
        p = self.expr()
        if self.i != len(self.t):
            raise _Unsupported
        return p

    def expr(self) -> _Poly:
        p = self.term()
        while self.peek() in (("o", "+"), ("o", "-")):
            sign = 1 if self.next()[1] == "+" else -1
            p = _padd(p, self.term(), sign)
        return p

    def term(self) -> _Poly:
        p = self.unary()
        divided = False
        while True:
            tok = self.peek()
            if tok == ("o", "*"):
                self.i += 1
                p, divided = _pmul(p, self.unary()), False
            elif tok == ("o", "/"):
                self.i += 1
                p, divided = _pmul(p, _pinv(self.unary())), True
            elif tok[0] in ("n", "v", "f") or tok == ("o", "("):
                if divided:  # 1/2x: half of x, or one over 2x? no opinion
                    raise _Unsupported
                p = _pmul(p, self.power())
            else:
                return p

    def unary(self) -> _Poly:
        if self.peek() == ("o", "-"):
            self.i += 1
            return _padd({}, self.unary(), -1)
        return self.power()

    def power(self) -> _Poly:
        base = self.postfix()
        if self.peek() in (("o", "^"), ("o", "**")):
            self.i += 1
            return _pow(base, self.unary(), self.big)
        return base

    def postfix(self) -> _Poly:
        base = self.primary()
        if self.big and self.peek() == ("o", "!"):
            self.i += 1
            var = _single_var(base)
            if not var:
                raise _Unsupported
            return {((("fact", var), Fraction(1)),): Fraction(1)}
        return base

    def primary(self) -> _Poly:
        kind, val = self.next()
        if kind == "n":
            return {(): Fraction(val)} if Fraction(val) else {}  # 0 is the empty sum, as x-x is
        if kind == "v":
            return {((("v", val), Fraction(1)),): Fraction(1)}
        if kind == "f":
            return self.func(val)
        if (kind, val) == ("o", "("):
            p = self.expr()
            if self.next() != ("o", ")"):
                raise _Unsupported
            return p
        raise _Unsupported

    def func(self, name: str) -> _Poly:
        """log n, log(n), log^2 n, sqrt(n): an unparenthesised argument is a power-level term."""
        power = Fraction(1)
        if self.peek() in (("o", "^"), ("o", "**")):
            self.i += 1
            const = _const(self.primary())
            if const is None:
                raise _Unsupported
            power = const
        arg = self.primary() if self.peek() == ("o", "(") else self.power()
        inner = _ppow(arg, Fraction(1, 2), True) if name == "sqrt" else _plog(arg)
        return _ppow(inner, power, True)


def _poly(text: str, big: bool) -> _Poly:
    return _Parser(_tokens(text, big), big).parse()


# ---- families ----------------------------------------------------------------------------


def _canon_alg(s: str):
    sides = s.split("=")
    if len(sides) > 2:
        raise _Unsupported
    polys = [_poly(side, False) for side in sides]
    if len(polys) == 1:
        return ("expr", frozenset(polys[0].items()))
    diff = _padd(polys[0], polys[1], -1)  # an equation is the same up to a nonzero multiple
    lead = diff[min(diff)] if diff else Fraction(1)
    return ("eq", frozenset((m, c / lead) for m, c in diff.items()))


_WRAP = re.compile(
    r"(o|big[- ]?o|\u03b8|theta|\u03c9|omega)\((.*)\)"
    r"(?: (?:time |run ?time )?complexity| time| runtime)?$"
)
_WRAPPERS = {"o": "o", "big-o": "o", "bigo": "o", "big o": "o", "\u03b8": "t", "theta": "t"}
_ZERO = (0, Fraction(1), 0, 0)  # (factorial, k^n value, power, log power) of an absent variable


def _growth(mono: _Mono) -> dict[str, tuple]:
    g: dict[str, list] = {}
    for atom, e in mono:
        row = g.setdefault(atom[1], list(_ZERO))
        if atom[0] == "v":
            row[2] += e
        elif atom[0] == "log":
            row[3] += e
        elif atom[0] == "fact":
            row[0] += e
        elif e.denominator == 1:
            row[1] *= atom[2] ** int(e)
        else:
            raise _Unsupported
    return {v: tuple(r) for v, r in g.items() if tuple(r) != _ZERO}


def _below(g: dict, h: dict) -> bool:
    return all(g.get(v, _ZERO) <= h.get(v, _ZERO) for v in g.keys() | h.keys())


def _canon_big(s: str):
    m = _WRAP.match(s)
    wrap = _WRAPPERS.get(m.group(1), "w") if m else None
    p = _poly(m.group(2) if m else s, True)
    if not p:
        raise _Unsupported
    gs = [_growth(mono) for mono in p]
    top = [g for g in gs if not any(g != h and _below(g, h) for h in gs)]
    return ("big", wrap, frozenset(tuple(sorted(g.items())) for g in top))


# Boolean: not > and > xor > or > implies. Variables are one or two characters.
_BOOL_TOKEN = re.compile(r"\s*(?:(->|=>|&&|\|\||[&|~!\u00ac\u2227\u2228\u2295^()])|([a-z]\w*|\d+))")
_BOOL_WORDS = {"and": "&", "or": "|", "xor": "^", "not": "~", "true": "1", "false": "0"}
_BOOL_OPS = {"&&": "&", "||": "|", "!": "~", "\u00ac": "~", "\u2227": "&", "\u2228": "|",
             "\u2295": "^", "=>": "->"}  # fmt: skip


def _bool_word(word: str) -> tuple[str, str]:
    if word in _BOOL_WORDS:
        w = _BOOL_WORDS[word]
        return ("c", w) if w in "01" else ("o", w)
    if word in ("0", "1"):
        return ("c", word)
    if len(word) <= 2 and word[0].isalpha():
        return ("v", word)
    raise _Unsupported


def _bool_tokens(s: str) -> list[tuple[str, str]]:
    return [
        ("o", _BOOL_OPS.get(op, op)) if op else _bool_word(word)
        for op, word in _scan(s, _BOOL_TOKEN)
    ]


class _BoolParser:
    """Recursive descent to a tree of ('var'|'const'|'not'|'and'|'or'|'xor'|'imp', ...)."""

    LEVELS = (("->",), ("|",), ("^",), ("&",))
    NAMES = {"->": "imp", "|": "or", "^": "xor", "&": "and"}

    def __init__(self, toks: list[tuple[str, str]]):
        self.t, self.i = toks, 0

    def peek(self) -> tuple[str | None, str | None]:
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def parse(self):
        node = self.level(0)
        if self.i != len(self.t):
            raise _Unsupported
        return node

    def level(self, depth: int):
        if depth == len(self.LEVELS):
            return self.atom()
        node = self.level(depth + 1)
        while self.peek() == ("o", self.LEVELS[depth][0]):
            self.i += 1
            rhs = self.level(depth) if depth == 0 else self.level(depth + 1)  # -> is right-assoc
            node = (self.NAMES[self.LEVELS[depth][0]], node, rhs)
        return node

    def atom(self):
        if self.i >= len(self.t):
            raise _Unsupported
        kind, val = self.t[self.i]
        self.i += 1
        if kind == "v":
            return ("var", val)
        if kind == "c":
            return ("const", val == "1")
        if (kind, val) == ("o", "~"):
            return ("not", self.atom())
        if (kind, val) == ("o", "("):
            node = self.level(0)
            if self.peek() != ("o", ")"):
                raise _Unsupported
            self.i += 1
            return node
        raise _Unsupported


def _names(node) -> set[str]:
    if node[0] == "var":
        return {node[1]}
    if node[0] == "const":
        return set()
    return set().union(*(_names(n) for n in node[1:]))


def _eval(node, env: dict[str, bool]) -> bool:
    op = node[0]
    if op == "var":
        return env[node[1]]
    if op == "const":
        return node[1]
    if op == "not":
        return not _eval(node[1], env)
    a, b = _eval(node[1], env), _eval(node[2], env)
    return {"and": a and b, "or": a or b, "xor": a != b, "imp": (not a) or b}[op]


def _canon_bool(s: str):
    tree = _BoolParser(_bool_tokens(s)).parse()
    names = sorted(_names(tree))
    if len(names) > MAX_BOOL_VARS:
        raise _Unsupported
    table = {
        bits: _eval(tree, dict(zip(names, bits, strict=True)))
        for bits in product((False, True), repeat=len(names))
    }
    for i in reversed(range(len(names))):  # drop a variable the function does not depend on
        if all(v == table[b[:i] + (not b[i],) + b[i + 1 :]] for b, v in table.items()):
            table = {b[:i] + b[i + 1 :]: v for b, v in table.items() if not b[i]}
            names.pop(i)
    return ("bool", tuple(names), tuple(sorted(table.items())))


# ---- entry points ------------------------------------------------------------------------

_BOOL_MARK = re.compile(r"->|=>|\b(?:and|or|not|xor)\b|[&|~!\u00ac\u2227\u2228\u2295]")
_MATHY = re.compile(r"[-+*/^()=]|\d[a-z]")


def _prep(text: str) -> str:
    s = norm_answer(text).translate(_SYMBOLS).strip(" \t\"'\u201c\u201d\u2018\u2019")
    return s.rstrip(".,;:")


def _family(key: str) -> str | None:
    if _WRAP.match(key):
        return "big"
    if _BOOL_MARK.search(key):
        return "bool"
    if _MATHY.search(key) and re.search(r"[a-z]", key):  # a bare 2026-12-28 is not algebra
        return "alg"
    return None


def canon(text: str, family: str):
    """The normal form of `text` in `family` ('alg', 'big', 'bool'); raises on no opinion."""
    s = _prep(text)
    if len(s) > MAX_LEN:
        raise _Unsupported
    return {"alg": _canon_alg, "big": _canon_big, "bool": _canon_bool}[family](s)


def equivalent(key: str, answer: str) -> bool:
    """True when `answer` and `key` read to the same normal form in the key's family."""
    family = _family(_prep(key))
    if family is None:
        return False
    try:
        k, a = canon(key, family), canon(answer, family)
    except _Unsupported, RecursionError, ZeroDivisionError, ValueError:
        return False
    # An answer may drop the O( ) around a Big-O key (None); O vs Theta must still agree.
    return k == a or (family == "big" and k[2] == a[2] and None in (k[1], a[1]))
