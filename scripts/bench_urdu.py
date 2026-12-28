"""E-URDU: Urdu-script recall of the shipped search on a made-up Hindustani set (prereg/E-URDU.md).

`run` ranks every query and trap with `semantic.recall` as the checkout has it and writes the
top 5 ids to a JSON file; `cmp` pairs two such files (before, after) on the odd ids with a
bootstrap (10,000 draws, seed 0). Data: tests/fixtures/urdu/ (even ids fit, odd ids read once).

  uv run python scripts/bench_urdu.py run OUT.json [--models bm25,bge-small]
  uv run python scripts/bench_urdu.py cmp BEFORE.json AFTER.json [--half odd|even|all]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("bench_search", ROOT / "scripts" / "bench_search.py")
bs = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bs)

FIX = ROOT / "tests" / "fixtures" / "urdu"
TOP, BOOT, SEED = 5, 10_000, 0


def load(name: str) -> list[dict]:
    return [json.loads(x) for x in (FIX / name).read_text("utf-8").splitlines() if x.strip()]


def run(key: str) -> dict:
    docs, queries, traps = load("docs.jsonl"), load("queries.jsonl"), load("traps.jsonl")
    name = bs.MODELS[key]["name"]

    def rank(idx, q, embed):
        with bs.patched(name):
            hits = bs.semantic.recall(idx, q, embed, TOP, fuse="weighted", near=True)
        return [h["id"] for h in hits]

    with tempfile.TemporaryDirectory(prefix="keepfold-urdu-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        embed = None
        if name:
            embed = bs.embedder(key)
            bs.semantic.vectors(idx, embed, len(embed(["x"])[0]))
        rank(idx, "warm up", embed)
        return {
            "q": {
                q["id"]: {"top": rank(idx, q["q"], embed), "rel": list(q["rel"]), "cat": q["cat"]}
                for q in queries
            },
            "t": {t["id"]: {"top": rank(idx, t["q"], embed), "decoy": t["decoy"]} for t in traps},
        }


def half(i: str, which: str) -> bool:
    return which == "all" or (int(i.split("-")[1]) % 2 == 0) == (which == "even")


def boot(diffs: list[int]) -> tuple[float, float, float]:
    rng, n = random.Random(SEED), len(diffs)
    m = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT))
    return sum(diffs) / n, m[int(0.025 * BOOT)], m[int(0.975 * BOOT) - 1]


def cmp(before: dict, after: dict, which: str) -> None:
    for key in before:
        b, a = before[key], after[key]
        ids = [i for i in b["q"] if half(i, which)]
        hit = lambda r, i: int(any(x in r["q"][i]["rel"] for x in r["q"][i]["top"]))  # noqa: E731
        d = [hit(a, i) - hit(b, i) for i in ids]
        mean, lb, ub = boot(d)
        fb = sum(r["decoy"] in r["top"] for r in b["t"].values())
        fa = sum(r["decoy"] in r["top"] for r in a["t"].values())
        print(
            f"{key} {which} n={len(ids)} R@5 {sum(hit(b, i) for i in ids) / len(ids):.3f} -> "
            f"{sum(hit(a, i) for i in ids) / len(ids):.3f} gain {mean:+.3f} [{lb:+.3f}, {ub:+.3f}] "
            f"traps {fb} -> {fa} ({fa - fb:+d}, all 20)"
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "cmp"])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--half", default="odd")
    a = ap.parse_args()
    if a.cmd == "run":
        Path(a.files[0]).write_text(
            json.dumps({k: run(k) for k in a.models.split(",")}, ensure_ascii=False), "utf-8"
        )
    else:
        cmp(*(json.loads(Path(f).read_text("utf-8")) for f in a.files[:2]), a.half)
