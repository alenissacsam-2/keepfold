"""X2.6 loanword arm: held-out loanword recall of a grown loanword list (prereg/X2.6.md).

tests/fixtures/loanword/words.txt holds 99 English words with their Hindi and Malayalam spellings,
none in `keepfold.loanwords`. Each word makes one Hindi and one Malayalam note and four questions
(Latin word to the Hindi note, Latin word to the Malayalam note, Hindi word to the Malayalam note,
Malayalam word to the Hindi note). The words split by sha256(word) parity: even words are dev, odd
words are held out. Arms (one process each, so no cache holds a word of another arm):
A the shipped list; B the list plus the dev words' spellings; BP plus every word (a ceiling, not
a bar line). Output: per-question hit@5 JSON; `--compare A.json B.json` is the paired bootstrap.

    uv run python scripts/bench_loan.py --arm A --model bm25 --out A.json
    uv run python scripts/bench_loan.py --compare A.json B.json
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import tempfile
from pathlib import Path

from keepfold import loanwords
from keepfold.textnorm import normalize_for_search

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("bench_search", ROOT / "scripts" / "bench_search.py")
bs = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bs)

WORDS = ROOT / "tests" / "fixtures" / "loanword" / "words.txt"
TOP, BOOT, SEED = 5, 10_000, 0
FRAME = {"hi": "आज मैंने {} के बारे में पढ़ा।", "ml": "ഇന്ന് ഞാൻ {} എന്നതിനെക്കുറിച്ച് വായിച്ചു."}


def words() -> list[dict]:
    out = []
    for line in WORDS.read_text("utf-8").splitlines():
        en, rest = line.split(": ")
        hi, ml = rest.split()
        held = int(hashlib.sha256(en.encode()).hexdigest(), 16) % 2 == 1
        out.append({"en": en, "hi": hi, "ml": ml, "split": "held" if held else "dev"})
    return out


def docs_and_questions(ws: list[dict]) -> tuple[list[dict], list[dict]]:
    docs, qs = [], []
    for w in ws:
        for lg in ("hi", "ml"):
            docs.append(
                {
                    "id": f"n-lw-{lg}-{w['en']}",
                    "kind": "note",
                    "title": w[lg],
                    "text": FRAME[lg].format(w[lg]),
                    "day": "2026-01-01",
                    "source": "",
                    "site": "",
                    "channel": "",
                }
            )
        for kind, q, tgt in (
            ("lat-hi", w["en"], "hi"),
            ("lat-ml", w["en"], "ml"),
            ("hi-ml", w["hi"], "ml"),
            ("ml-hi", w["ml"], "hi"),
        ):
            qs.append(
                {
                    "id": f"{kind}:{w['en']}",
                    "q": q,
                    "kind": kind,
                    "split": w["split"],
                    "rel": f"n-lw-{tgt}-{w['en']}",
                }
            )
    return docs, qs


def apply_arm(arm: str, ws: list[dict]) -> None:
    """Grow `loanwords.LOAN` in place (translit holds the same dict) before any word is folded."""
    use = {"A": [], "B": [w for w in ws if w["split"] == "dev"], "BP": ws}[arm]
    for w in use:
        for lg in ("hi", "ml"):
            loanwords.LOAN[normalize_for_search(w[lg])] = w["en"]


def run(arm: str, model: str, only: bool = False) -> dict:
    ws = words()
    apply_arm(arm, ws)
    docs, qs = docs_and_questions(ws)
    base = (
        []
        if only
        else [
            json.loads(x) for x in (bs.FIXTURE / "docs.jsonl").read_text("utf-8").splitlines() if x
        ]
    )
    name = bs.MODELS[model]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-loan-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", base + docs)
        embed = None
        if name:
            embed = bs.embedder(model)
            bs.semantic.vectors(idx, embed, len(embed(["x"])[0]))
        rows = bs.run(idx, qs, embed, name=name)
    hit = {q["id"]: int(q["rel"] in r["got"][:TOP]) for q, r in zip(qs, rows, strict=True)}
    return {"arm": arm, "model": model, "questions": qs, "hit5": hit}


def boot(diffs: list[float]) -> tuple[float, float, float]:
    rng, n = random.Random(SEED), len(diffs)
    m = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT))
    return sum(diffs) / n, m[int(0.025 * BOOT)], m[int(0.975 * BOOT) - 1]


def summary(r: dict) -> dict:
    out = {}
    for split in ("dev", "held"):
        for kind in ("all", "lat-hi", "lat-ml", "hi-ml", "ml-hi"):
            ids = [
                q["id"]
                for q in r["questions"]
                if q["split"] == split and kind in ("all", q["kind"])
            ]
            out[f"{split} {kind}"] = sum(r["hit5"][i] for i in ids) / len(ids)
    return out


def compare(a: dict, b: dict) -> dict:
    out = {}
    for split in ("dev", "held"):
        ids = [q["id"] for q in a["questions"] if q["split"] == split]
        out[split] = boot([b["hit5"][i] - a["hit5"][i] for i in ids])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--arm", choices=("A", "B", "BP"))
    ap.add_argument("--model", default="bm25")
    ap.add_argument("--out")
    ap.add_argument("--only", action="store_true", help="post-hoc diagnostic: no bench documents")
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args()
    if a.compare:
        x, y = (json.loads(Path(p).read_text("utf-8")) for p in a.compare)
        print(json.dumps({"A": summary(x), "B": summary(y), "paired": compare(x, y)}, indent=1))
        return
    r = run(a.arm, a.model, a.only)
    Path(a.out).write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    print(a.arm, a.model, json.dumps(summary(r), indent=1), flush=True)


if __name__ == "__main__":
    main()
