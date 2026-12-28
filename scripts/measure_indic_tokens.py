"""X2.14: real tokens of the prime in Hindi and Malayalam against English, at equal characters.

`uv run python scripts/measure_indic_tokens.py --tokenizer <tokenizer.json> [--out-json PATH]`.
The tokenizer is a local file (the multilingual-e5-small one under .bench/models); nothing is
downloaded. Prints the table and the ratios the bar reads (tests/prime_indic.py)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from prime_indic import measure  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokenizer", required=True, type=Path)
    ap.add_argument("--out-json", type=Path)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="x214-", ignore_cleanup_errors=True) as d:
        res = measure(Path(d), a.tokenizer)
    for lang in ("en", "hi", "ml"):
        r = res[lang]
        print(
            f"{lang}: chars {r['chars']} tokens {r['tokens']} "
            f"tokens/char {r['tokens_per_char']:.3f}"
        )
    print(f"ratio hi/en {res['ratio']['hi']:.3f}  ml/en {res['ratio']['ml']:.3f} (bar: < 1.5)")
    s = res["script_ratio"]
    print(f"stress, script lines only: hi/en {s['hi']:.3f}  ml/en {s['ml']:.3f}")
    if a.out_json:
        a.out_json.write_text(
            json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
