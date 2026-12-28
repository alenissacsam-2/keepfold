"""L10 step 1: bm25-only zero-hit questions in the bench, and which have a 1-2 character term."""

from __future__ import annotations

import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import bench_search as bs

from keepfold import semantic
from keepfold.textnorm import WORD_RE, normalize_for_search


def short_terms(q: str) -> list[str]:
    return [w for w in WORD_RE.findall(normalize_for_search(q)) if len(w) <= 2]


def main() -> None:
    qs = bs.load("questions.jsonl")
    with tempfile.TemporaryDirectory(prefix="keepfold-l10-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", bs.load("docs.jsonl"))
        zero = Counter()
        tot = Counter()
        rows = []
        for q in qs:
            if not q["rel"]:
                continue
            hits = semantic.recall(idx, q["q"], None, 10, near=True)
            tot[q["lang"]] += 1
            if not hits:
                zero[q["lang"]] += 1
                rows.append((q["id"], q["lang"], short_terms(q["q"]), q["q"]))
        print("answerable by lang:", dict(tot))
        print("zero-hit by lang:", dict(zero))
        withshort = [r for r in rows if r[2]]
        print("zero-hit with a 1-2 char term:", len(withshort), "of", len(rows))
        for r in rows:
            print(r)
        # all questions (any lang) with a short term, and their hit counts
        n_short = sum(1 for q in qs if short_terms(q["q"]))
        print("questions with a short term:", n_short, "of", len(qs))
        print("by lang:", Counter(q["lang"] for q in qs if short_terms(q["q"])))
        del idx


if __name__ == "__main__":
    main()
