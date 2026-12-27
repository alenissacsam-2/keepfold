"""E-RARE's pre-registered slice: which bench questions hold a rare query term.

    uv run python scripts/rare_slice.py [--write]

Builds the bench vault (no embedder, so no model and no score is read), asks
`keyword_arm.rare_terms` for each question of questions.jsonl, heldout.jsonl and
negatives-5dec.jsonl, and prints the counts. With --write it saves the tagged ids and the fixture's
SHA-256 to docs/benchmarks/prereg/E-RARE-slice.json, which is committed with the pre-registration
before any run. The tag reads the vault's term counts and the question text, nothing else.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_search as bs

from keepfold.semantic import keyword_arm

OUT = bs.ROOT / "docs" / "benchmarks" / "prereg" / "E-RARE-slice.json"
SPLITS = {
    "questions": "questions.jsonl",
    "heldout": "heldout.jsonl",
    "negatives": "negatives-5dec.jsonl",
}


def tag(idx, questions: list[dict]) -> dict[str, list[str]]:
    """{question id: its rare terms} for the questions that hold at least one."""
    return {q["id"]: t for q in questions if (t := keyword_arm.rare_terms(idx, q["q"]))}


def build() -> dict:
    docs = bs.load("docs.jsonl")
    with tempfile.TemporaryDirectory(prefix="keepfold-rare-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        out = {
            "rule": "non-stopword query term, len >= 4 or a digit, 1 <= df <= max(5, df at the "
            "vault's top-decile IDF)",
            "df_cut": keyword_arm.rare_df_cut(idx),
            "fixture_sha256": {
                n: hashlib.sha256((bs.FIXTURE / n).read_bytes()).hexdigest()
                for n in (*SPLITS.values(), "docs.jsonl")
            },
            "counts": {},
            "tagged": {},
        }
        for split, name in SPLITS.items():
            qs = bs.load(name)
            out["tagged"][split] = tag(idx, qs)
            out["counts"][split] = {"questions": len(qs), "rare": len(out["tagged"][split])}
        bs._clean(str(Path(tmp) / "vault"))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    res = build()
    print(json.dumps({k: res[k] for k in ("df_cut", "counts")}, indent=1))
    if ap.parse_args().write:
        OUT.write_bytes(
            (json.dumps(res, indent=1, ensure_ascii=False) + "\n").encode()
        )  # LF, as committed
        print(f"written to {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
