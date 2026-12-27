"""E-S18 driver: MemLife worlds ingested once, every arm asked each question at its point.

The runner (`memlife run`) ingests a world once per output file and asks each question five times.
The five runs of a question give the same items (0 of 648 questions differed in the 27 Dec dev-part
files), so this driver asks once, and asks every arm of `s18_consts.ARMS` on the same vault state.
One output file per arm, in `memlife run`'s format, so `memlife.score` reads it as a runner file.
With --diag it also writes, for every multi-hop question, the ranks of fact A's and fact B's
pages and the score parts of the top pages (`semantic.search`'s `explain`).

uv run python scripts/s18_arms.py --model bge-small --split dev --worlds en-1,en-2 \\
    --arms default,pair4l --out-dir <dir> [--strata <list>] [--diag]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from s18_consts import ARMS, applied  # noqa: E402

from memlife import run  # noqa: E402
from memlife.adapters import make_adapter  # noqa: E402


class Driver:
    def __init__(self, adapter, arms: list[str], strata: set[str] | None, diag: bool):
        self.adapter, self.arms, self.strata, self.diag = adapter, arms, strata, diag
        self.records: dict[str, list[dict]] = {a: [] for a in arms}
        self.diags: list[dict] = []
        self._captured: list[dict] = []
        self._orig_ask = run._ask_once

    def install(self) -> None:
        run._ask_once = self.ask_once
        if self.diag:
            import keepfold.semantic as sem

            self._sem, self._orig_search = sem, sem.search

            def search(*a, explain=None, **kw):
                ex: dict = {} if explain is None else explain
                hits, notice = self._orig_search(*a, explain=ex, **kw)
                self._captured.append({"explain": ex, "hits": hits})
                return hits, notice

            sem.search = search

    def uninstall(self) -> None:
        run._ask_once = self._orig_ask
        if self.diag:
            self._sem.search = self._orig_search

    def ask_once(self, adapter, q, dataset_hash, run_idx, ingest_idx):
        if self.strata is not None and q["stratum"] not in self.strata:
            return {"items": [], "abstained": None, "error": None}  # skipped: nothing reads it
        first = None
        for arm in self.arms:
            self._captured.clear()
            with applied(arm):
                rec = self._orig_ask(adapter, q, dataset_hash, run_idx, ingest_idx)
            self.records[arm].append(rec)
            if self.diag and q["stratum"] == "S18":
                self.diags.append(self._diag_row(arm, q, rec))
            first = first or rec
        return first

    def _diag_row(self, arm: str, q: dict, rec: dict) -> dict:
        pages = self.adapter._pages
        sess = {s: pages.get(s) for s in (e["session"] for e in q["evidence"])}
        a_id, b_id = (pages.get(e["session"]) for e in q["evidence"])
        cap = self._captured[0] if self._captured else {"explain": {}, "hits": []}
        ex, hits = cap["explain"], cap["hits"]
        ids = [h["id"] for h in hits]

        def parts(pid):
            return {
                "cos": ex.get("cos", {}).get(pid),
                "kw": ex.get("kw", {}).get(pid),
                "ph": ex.get("ph", {}).get(pid),
                "cover": ex.get("cover", {}).get(pid),
                "fused": ex.get("fused", {}).get(pid),
                "score": ex.get("score", {}).get(pid),
            }

        by_page = {v: k for k, v in pages.items()}
        top = [
            {
                "id": h["id"],
                "session": by_page.get(h["id"]),
                "match": h.get("match"),
                "hit_score": h.get("score"),
                "via": h.get("via"),
                **parts(h["id"]),
            }
            for h in hits
        ]
        return {
            "arm": arm,
            "world": q["world_id"],
            "q": q["id"],
            "text": q["text"],
            "sub": q.get("sub"),
            "sessions": sess,
            "a_rank": ids.index(a_id) if a_id in ids else None,
            "b_rank": ids.index(b_id) if b_id in ids else None,
            "a": parts(a_id),
            "b": parts(b_id),
            "floor": ex.get("floor"),
            "w": ex.get("w"),
            "w_ph": ex.get("w_ph"),
            "n_hits": len(ids),
            "top": top,
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="s18_arms")
    ap.add_argument("--model", required=True, help="bm25, bge-small (Fast) or gemma2 (Best)")
    ap.add_argument("--split", default="dev", choices=("dev", "heldout"))
    ap.add_argument("--worlds", default="")
    ap.add_argument("--arms", default="default")
    ap.add_argument("--strata", default="", help="comma list; default every stratum")
    ap.add_argument("--diag", action="store_true")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)

    arms = [a for a in args.arms.split(",") if a]
    for a in arms:
        if a not in ARMS:
            raise SystemExit(f"unknown arm {a}; known: {', '.join(ARMS)}")
    strata = {s for s in args.strata.split(",") if s} or None
    split_dir = run.DATA_ROOT.with_name("v5") / args.split
    worlds, dataset_hash = run._load_split(
        split_dir, [w for w in args.worlds.split(",") if w] or None
    )
    adapter = make_adapter("keepfold", model_key=args.model)
    drv = Driver(adapter, arms, strata, args.diag)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    drv.install()
    try:
        for w in worlds:
            run.run_world(adapter, w, dataset_hash, runs=1, ingest_idx=1)
            print("done", w["world_id"], flush=True)
    finally:
        drv.uninstall()
        adapter.close()
    for arm in arms:
        path = out / f"{args.model}-{arm}-{args.split}.jsonl"
        lines = [run._support_line(adapter, dataset_hash), *drv.records[arm]]
        path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines),
            encoding="utf-8",
            newline="\n",
        )
    if args.diag:
        path = out / f"{args.model}-diag-{args.split}.jsonl"
        path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in drv.diags),
            encoding="utf-8",
            newline="\n",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
