"""MemLife benchmark runner.

uv run python -m memlife.run --system keepfold --split dev|heldout [--worlds ...] --out FILE
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import wallclock
from .adapters import ADAPTERS, make_adapter
from .adapters.base import Adapter
from .score import SUPPORT_KEYS, K, score_record

DATA_ROOT = Path(__file__).parent / "data" / "v1"  # default; --data-version 2 or 3: data/v2 or v3


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _load_split(split_dir: Path, worlds_filter: list[str] | None = None) -> tuple[list[dict], str]:
    manifest = json.loads((split_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    dataset_hash = manifest["dataset_hash"]
    want = set(worlds_filter) if worlds_filter else None
    worlds: list[dict] = []
    for name in sorted(manifest["files"]):
        w = json.loads((split_dir / name).read_text(encoding="utf-8"))
        if want is None or w["world_id"] in want:
            worlds.append(w)
    if want is not None:
        found = {w["world_id"] for w in worlds}
        missing = sorted(want - found)
        if missing:
            raise ValueError(f"Unknown world(s) in {split_dir}: {', '.join(missing)}")
    return worlds, dataset_hash


def _support_line(adapter: Adapter, dataset_hash: str) -> dict[str, Any]:
    sup = adapter.support()
    return {
        "type": "support",
        "system": adapter.name,
        "system_version": adapter.system_version,
        "adapter_version": adapter.adapter_version,
        "dataset_hash": dataset_hash,
        **{k: bool(sup.get(k, False)) for k in SUPPORT_KEYS},
        "task": bool(sup.get("task", False)),  # procedural lessons only; not a SUPPORT_KEYS column
    }


def _ask_once(
    adapter: Adapter,
    q: dict[str, Any],
    dataset_hash: str,
    run_idx: int,
    ingest_idx: int,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    error: str | None = None
    items: list[dict[str, Any]] = []
    abstained: bool | None = None
    try:
        # lesson questions start a task: a system with a task surface answers there, else via query
        on_task = q.get("surface") == "task" and adapter.support().get("task")
        ask = adapter.task if on_task else adapter.query
        res = ask(q["text"], k=K)
        items = list(res.get("items") or [])[:K]
        abstained = res.get("abstained")
        if res.get("error"):
            error = str(res["error"])
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "type": "result",
        "system": adapter.name,
        "system_version": adapter.system_version,
        "adapter_version": adapter.adapter_version,
        "dataset_hash": dataset_hash,
        "world_id": q["world_id"],
        "question_id": q["id"],
        "run": run_idx,
        "ingest": ingest_idx,
        "ts": _utc_now_iso(),
        "items": items,
        "abstained": abstained,
        "latency_ms": latency_ms,
        "error": error,
    }


def _match_forget_ms(
    q: dict[str, Any],
    forget_events: list[dict[str, Any]],
    forget_ms_by_id: dict[str, tuple[float, str | None]],
) -> tuple[float | None, str | None]:
    forb = set(q.get("forbidden") or [])
    for fe in forget_events:
        if fe.get("canary") in forb:
            return forget_ms_by_id.get(fe["id"], (None, None))
    return None, None


@dataclass(frozen=True)
class _WorldPass:
    """What every question of one ingest pass over one world shares."""

    adapter: Adapter
    world_id: str
    dataset_hash: str
    runs: int
    ingest_idx: int

    def ask(self, question: dict[str, Any], run_idx: int) -> dict[str, Any]:
        """One recorded answer to `question` in run `run_idx`."""
        return _ask_once(self.adapter, question, self.dataset_hash, run_idx, self.ingest_idx)

    def shuffled(self, questions: list[dict[str, Any]], tag: str, run_idx: int) -> list[dict]:
        """`questions` in the fixed order that this world, ingest, tag and run always get."""
        order = list(questions)
        seed = f"memlife/{self.world_id}/ingest-{self.ingest_idx}/{tag}/run-{run_idx}"
        random.Random(seed).shuffle(order)
        return order


def _split_questions(world: dict[str, Any]) -> tuple[dict[str, list], list]:
    """(questions by the session they follow, questions asked once everything is ingested)."""
    after_qs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    today_qs: list[dict[str, Any]] = []
    for raw_q in world["questions"]:
        q = dict(raw_q, world_id=world["world_id"])
        if q.get("asked_after_session") is None:
            today_qs.append(q)
        else:
            after_qs[q["asked_after_session"]].append(q)
    return after_qs, today_qs


def _ask_after_session(
    this_pass: _WorldPass, session_id: str, questions: list[dict], t_after_ingest: float
) -> list[dict[str, Any]]:
    """Ask the questions that follow one session; read-your-writes results get their delay."""
    per_q_recs: dict[str, list[dict[str, Any]]] = {q["id"]: [] for q in questions}
    first_ryw_ms: dict[str, float | None] = {q["id"]: None for q in questions}
    for run_idx in range(1, this_pass.runs + 1):
        tag = f"after-{session_id}"
        for q in this_pass.shuffled(questions, tag, run_idx):
            rec = this_pass.ask(q, run_idx)
            if q["stratum"] == "S7" and first_ryw_ms[q["id"]] is None and score_record(q, rec):
                first_ryw_ms[q["id"]] = round((time.perf_counter() - t_after_ingest) * 1000.0, 3)
            per_q_recs[q["id"]].append(rec)
    records = []
    for q in questions:
        for rec in per_q_recs[q["id"]]:
            if q["stratum"] == "S7":
                rec["ryw_ms"] = first_ryw_ms[q["id"]]
            records.append(rec)
    return records


def _run_forget(adapter: Adapter, forget_event: dict[str, Any]) -> tuple[float, str | None]:
    """Run one forget request; return (milliseconds, error text or None)."""
    adapter.set_clock(forget_event["date"])
    started = time.perf_counter()
    error: str | None = None
    try:
        adapter.forget(forget_event["subject"])
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return round((time.perf_counter() - started) * 1000.0, 3), error


def _finish_today_record(
    rec: dict[str, Any],
    q: dict[str, Any],
    forget_info: tuple[float | None, str | None],
    export_info: tuple[dict | None, str | None],
) -> None:
    """Attach the deletion extras (forget delay, forget or export failure, notes) to `rec`."""
    forget_ms, forget_err = forget_info
    s8_extra, extra_err = export_info
    if q.get("sub") == "forgotten":
        if forget_ms is not None:
            rec["forget_ms"] = forget_ms
        if forget_err and not rec["error"]:
            rec["error"] = f"forget failed: {forget_err}"
    if extra_err and not rec["error"]:
        rec["error"] = f"export failed: {extra_err}"
    if s8_extra is not None:
        rec["extra"] = s8_extra


def _export_for_s8(adapter: Adapter, today_qs: list[dict]) -> tuple[dict | None, str | None]:
    """(notes, None) or (None, error text); only deletion questions need an export."""
    if not any(q["stratum"] == "S8" for q in today_qs):
        return None, None
    try:
        return adapter.extra(), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def run_world(
    adapter: Adapter,
    world: dict[str, Any],
    dataset_hash: str,
    runs: int = 5,
    ingest_idx: int = 1,
) -> list[dict[str, Any]]:
    """Run one fresh ingest of `world` through `adapter` and return result dicts."""
    this_pass = _WorldPass(adapter, world["world_id"], dataset_hash, runs, ingest_idx)
    sessions = sorted(enumerate(world["sessions"]), key=lambda x: (x[1]["date"], x[0]))
    forgets = list(world.get("forget_events") or [])
    forgets_by_sess: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fe in forgets:
        forgets_by_sess[fe["after_session"]].append(fe)
    after_qs, today_qs = _split_questions(world)

    adapter.reset()
    records: list[dict[str, Any]] = []
    forget_ms_by_id: dict[str, tuple[float, str | None]] = {}

    for _, sess in sessions:
        sid = sess["id"]
        adapter.set_clock(sess["date"])
        adapter.ingest(sess, sess["date"])
        t_after_ingest = time.perf_counter()
        if qs_here := after_qs.get(sid):
            records += _ask_after_session(this_pass, sid, qs_here, t_after_ingest)
        for fe in forgets_by_sess.get(sid, ()):
            forget_ms_by_id[fe["id"]] = _run_forget(adapter, fe)

    # All sessions ingested: advance clock to world's today, settle, and ask remaining questions.
    adapter.set_clock(world["today"])
    adapter.settle()
    export_info = _export_for_s8(adapter, today_qs)
    for run_idx in range(1, runs + 1):
        for q in this_pass.shuffled(today_qs, "today", run_idx):
            rec = this_pass.ask(q, run_idx)
            if q["stratum"] == "S8":
                forget_info = _match_forget_ms(q, forgets, forget_ms_by_id)
                _finish_today_record(rec, q, forget_info, export_info)
            records.append(rec)
    return records


def run_benchmark(
    adapter: Adapter,
    split_dir: Path,
    out_path: Path,
    *,
    worlds_filter: list[str] | None = None,
    runs: int = 5,
    ingests: int = 2,
    pin_wall: bool = False,
) -> Path:
    """Execute `adapter` over selected worlds and write UTF-8 LF JSONL to `out_path`."""
    worlds, dataset_hash = _load_split(split_dir, worlds_filter)
    lines: list[dict[str, Any]] = [_support_line(adapter, dataset_hash)]
    try:
        for ingest_idx in range(1, ingests + 1):
            for w in worlds:
                if pin_wall:  # the process wall clock reads this world's day (L41)
                    wallclock.pin(w["today"])
                lines.extend(run_world(adapter, w, dataset_hash, runs=runs, ingest_idx=ingest_idx))
    finally:
        wallclock.unpin()
        adapter.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in lines)
    out_path.write_text(payload, encoding="utf-8", newline="\n")
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="memlife.run", description="Run a MemLife adapter.")
    ap.add_argument("--system", required=True, choices=sorted(ADAPTERS))
    # heldout: generated worlds in the dev layout (data/v5/heldout); never the sealed test split
    ap.add_argument("--split", default="dev", choices=("dev", "heldout"))
    ap.add_argument(
        "--data-version",
        type=int,
        choices=(1, 2, 3, 4, 5),
        default=1,
        help="2 adds S17 and S18; 3 is 2 with hand-written code-mixed hi-roman and ml-roman; "
        "4 adds S20 procedural lessons; 5 moves forget requests off sessions that hold other facts",
    )
    ap.add_argument("--worlds", default="", help="Comma-separated world ids (default: all)")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--ingests", type=int, default=2, choices=(1, 2))
    ap.add_argument(
        "--pin-wall",
        action="store_true",
        help="shift the process wall clock to each world's day (time, datetime.now, today)",
    )
    ap.add_argument("--model", default="bm25", help="Keepfold embedding key (default: bm25)")
    ap.add_argument("--out", required=True, help="Output JSONL file path")
    args = ap.parse_args(argv)

    worlds_filter = [w.strip() for w in args.worlds.split(",") if w.strip()] or None
    split_dir = DATA_ROOT.with_name(f"v{args.data_version}") / args.split
    adapter = make_adapter(args.system, model_key=args.model)
    out = run_benchmark(
        adapter,
        split_dir,
        Path(args.out),
        worlds_filter=worlds_filter,
        runs=args.runs,
        ingests=args.ingests,
        pin_wall=args.pin_wall,
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
