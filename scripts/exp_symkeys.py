"""L29 / X5.2: do symbolic answer keys (algebra, Big-O, boolean) match equivalent answers and
reject look-alikes? The 30 planted pairs below were written before the matcher existed.

Run: uv run python scripts/exp_symkeys.py
"""

import sys

# (key, answer, equivalent?)
PAIRS: list[tuple[str, str, bool]] = [
    # 20 equivalent: algebra
    ("2x+2", "2(x+1)", True),
    ("(x+1)^2", "x^2+2x+1", True),
    ("x^2-1", "(x-1)(x+1)", True),
    ("3x+2x", "5x", True),
    ("y = 2x + 4", "y = 2(x+2)", True),
    ("2x + 6 = 10", "x + 3 = 5", True),
    ("a*b + a*c", "a(b+c)", True),
    ("0.5x + 0.5", "(x+1)/2", True),
    # (equivalent, continued): Big-O
    ("O(n log n)", "O(nlogn)", True),
    ("O(n log n)", "O(n*log(n))", True),
    ("O(n^2 + n)", "O(n^2)", True),
    ("O(2n)", "O(n)", True),
    ("O(n log n)", "O(n log2 n)", True),
    ("O(n**2)", "O(n^2)", True),
    # (equivalent, continued): boolean
    ("a and not b", "a & ~b", True),
    ("not (a and b)", "not a or not b", True),
    ("a or b", "b || a", True),
    ("a xor b", "(a and not b) or (not a and b)", True),
    ("a and (b or c)", "(a and b) or (a and c)", True),
    ("!(p | q)", "!p & !q", True),
    # 10 non-equivalent look-alikes (the decisive line)
    ("(x+1)^2", "x^2+1", False),
    ("x^2-1", "(x-1)^2", False),
    ("2(x+1)", "2x+1", False),
    ("x^2 = 4", "x = 2", False),
    ("O(n log n)", "O(n^2)", False),
    ("O(2^n)", "O(n^2)", False),
    ("O(n log^2 n)", "O(n log n)", False),
    ("not (a and b)", "not a and not b", False),
    ("a and b or c", "a and (b or c)", False),
    ("a xor b", "a or b", False),
]


def main() -> int:
    from keepfold.symkey import equivalent  # lazy: absent when the pairs were pre-registered

    eq = [(k, a) for k, a, e in PAIRS if e]
    ne = [(k, a) for k, a, e in PAIRS if not e]
    hit = [(k, a) for k, a in eq if equivalent(k, a)]
    false = [(k, a) for k, a in ne if equivalent(k, a)]
    for k, a in eq:
        if (k, a) not in hit:
            print(f"MISS  {k!r} vs {a!r}")
    for k, a in false:
        print(f"FALSE {k!r} vs {a!r}")
    print(f"equivalents matched {len(hit)}/{len(eq)} (bar >= 19)")
    print(f"false matches {len(false)}/{len(ne)} (bar 0)")
    return 0 if len(hit) >= 19 and not false else 1


if __name__ == "__main__":
    sys.exit(main())
