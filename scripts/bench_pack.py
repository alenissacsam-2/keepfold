"""E-PACK bench: does MMR or DPP packing of Related beat today's caps on gold evidence?

GoldRecall@2k (prereg docs/benchmarks/prereg/E-PACK.md): for one prompt, over its memlife
`required` evidence items, the fraction whose source page (or lesson playbook) id appears in the
first 2,000 characters of the keepfold_prime text. Mean over prompts. Each arm runs a fresh
ingest of each world (so no arm sees another's served-log writes), then asks the world's
scorable questions in the dataset's own order (after each session, then at `today`).

Usage (from the repo root):
    uv run python scripts/bench_pack.py --worlds memlife/data/v5/dev --out <json>
    uv run python scripts/bench_pack.py --worlds <dir> --arms caps,mmr:0.7 --out <json>

Prints per-arm GoldRecall@2k, paired bootstrap (10,000 draws, seed 0, over prompts) for each arm
against caps, and prime and packing timings (provisional on a loaded box).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PACK_CHARS = 2000
SCORABLE = ("S1", "S4", "S17", "S20")
BOOT_DRAWS = 10_000
_PACKED_RE = re.compile(r'\[\[([^\]|#^]+)|<untrusted_note id="([^"]+)"')


def _arm(spec: str) -> tuple[str, float]:
    """`caps`, `mmr:<lambda>` or `dpp` as (mode, lambda)."""
    if spec == "caps":
        return "caps", 0.0
    if spec == "dpp":
        return "dpp", 0.0
    mode, lam = spec.split(":")
    if mode != "mmr":
        raise SystemExit(f"unknown arm {spec!r}")
    return "mmr", float(lam)


def _packed_ids(context: str) -> set[str]:
    head = context[:PACK_CHARS]
    return {a or b for a, b in _PACKED_RE.findall(head)}


def _gold_candidates(adapter, world: dict, session_id: str) -> set[str]:
    """The page and playbook ids a required evidence session became in this ingest."""
    out = set()
    if page := adapter._pages.get(session_id):
        out.add(page)
    for sess in world["sessions"]:
        if sess.get("id") == session_id and isinstance(sess.get("lesson"), dict):
            out.update(adapter._lessons.get(str(sess["lesson"]["key"]), []))
    return out


def run_arm(world: dict, mode: str, lam: float, pack, timings: dict) -> dict[str, dict]:
    """One fresh ingest of `world` under one arm; {question id: {value, unmapped, n}}."""
    from memlife.adapters.keepfold import KeepfoldAdapter
    from memlife.run import _split_questions

    pack.MODE, pack.LAMBDA = mode, lam
    adapter = KeepfoldAdapter(model_key="bm25")
    scored: dict[str, dict] = {}
    after_qs, today_qs = _split_questions(world)
    adapter.reset()
    try:
        live = adapter._live.k

        def ask(q: dict) -> None:
            if q["stratum"] not in SCORABLE:
                return
            req = [e for e in q["evidence"] if e.get("role") == "required"]
            if not req:
                return
            was = (live.over_mcp, live.sessions.client)
            live.over_mcp, live.sessions.client = True, adapter._client or "lmstudio"
            t0 = time.perf_counter()
            try:
                out = adapter._live.call("keepfold_prime", prompt=q["text"])
            finally:
                live.over_mcp, live.sessions.client = was
            timings.setdefault("prime_ms", []).append((time.perf_counter() - t0) * 1000)
            packed = _packed_ids(str(out.get("context") or ""))
            hits = unmapped = 0
            for e in req:
                cand = _gold_candidates(adapter, world, e["session"])
                unmapped += not cand
                hits += bool(cand & packed)
            scored[q["id"]] = {"value": hits / len(req), "unmapped": unmapped, "n": len(req)}

        for sess in sorted(world["sessions"], key=lambda s: s["date"]):
            adapter.set_clock(sess["date"])
            adapter.ingest(sess, sess["date"])
            for q in after_qs.get(sess["id"], []):
                ask(q)
        adapter.set_clock(world["today"])
        adapter.settle()
        for q in today_qs:
            ask(q)
    finally:
        adapter.close()
    return scored


def bootstrap(diffs: list[float]) -> tuple[float, float]:
    """Mean, and the 2.5th percentile of the paired-bootstrap mean (10,000 draws, seed 0)."""
    rng = random.Random(0)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_DRAWS))
    return statistics.fmean(diffs), means[int(0.025 * BOOT_DRAWS)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--worlds", type=Path, required=True, help="a directory of world JSON files")
    ap.add_argument("--arms", default="caps,mmr:0.5,mmr:0.7,mmr:0.85,dpp")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit-worlds", type=int, default=0, help="smoke runs: the first N worlds")
    args = ap.parse_args(argv)

    from keepfold.prime import pack

    timings: dict[str, list[float]] = {}
    pack_ms: list[float] = []
    real_order = pack.order

    def timed_order(ids, texts):  # times the packing step itself
        t0 = time.perf_counter()
        out = real_order(ids, texts)
        pack_ms.append((time.perf_counter() - t0) * 1000)
        return out

    pack.order = timed_order
    files = sorted(p for p in args.worlds.glob("*-*.json"))
    if args.limit_worlds:
        files = files[: args.limit_worlds]
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    results: dict[str, dict[str, dict]] = {a: {} for a in arms}
    for path in files:
        world = json.loads(path.read_text(encoding="utf-8"))
        for spec in arms:
            mode, lam = _arm(spec)
            for qid, rec in run_arm(world, mode, lam, pack, timings).items():
                results[spec][qid] = rec
        print(f"{path.name}: {len(results[arms[0]])} prompts so far", flush=True)

    summary: dict[str, object] = {"worlds": len(files), "arms": {}}
    base = results[arms[0]]
    qids = sorted(base)
    for spec in arms:
        vals = [results[spec][q]["value"] for q in qids if q in results[spec]]
        row: dict[str, object] = {"gold_recall_2k": statistics.fmean(vals) if vals else None}
        if spec != arms[0]:
            diffs = [results[spec][q]["value"] - base[q]["value"] for q in qids]
            mean, lb = bootstrap(diffs)
            row.update({"diff_vs_caps": mean, "lb_vs_caps": lb})
        summary["arms"][spec] = row
    summary["prompts"] = len(qids)
    summary["unmapped_items"] = sum(base[q]["unmapped"] for q in qids)
    summary["evidence_items"] = sum(base[q]["n"] for q in qids)
    summary["prime_ms_p95"] = _p95(timings.get("prime_ms", []))
    summary["pack_ms_p95"] = _p95(pack_ms)
    summary["timing_note"] = "provisional, loaded box"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"summary": summary, "per_prompt": results}, indent=1, ensure_ascii=False),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=1))
    return 0


def _p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(0.95 * len(s)))]


if __name__ == "__main__":
    raise SystemExit(main())
