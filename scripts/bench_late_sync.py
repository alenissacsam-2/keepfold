"""E1.7: the next fold after a sync bundle that arrives 30 days late.

    uv run python scripts/bench_late_sync.py --tmp <folder on a big drive> [--events 1000000] [--pages 50000]

Builds a synthetic vault (`bench_scale_vault.scale_vault` pages, `bench_folds.build` events over
730 days), folds it warm and writes the slot, applies a bundle of events stamped 30 days before
the log's end through `keepfold.sync.apply.apply_bundle`, and times the next levels fold (the
view it needs included): warm (this process) and cold (a new process, the old slot on disk). Then
a full replay (fold cache off, new process) must give the same bytes. Relative timings: run it
beside other work and say so. The temp folder is deleted at the end unless --keep."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import bench_folds as bf

HERE = Path(__file__).resolve().parent
LATE = 30  # days before the log's last event


def digest(out) -> str:
    """Hash of a levels fold result, field by field."""

    def plain(o):
        return dataclasses.asdict(o) if dataclasses.is_dataclass(o) else repr(o)

    return hashlib.sha256(json.dumps(out, sort_keys=True, default=plain).encode()).hexdigest()


def late_events(n: int, last: datetime) -> list[dict]:
    """`n` valid events of another device, in a window ending LATE days before `last`."""
    rnd = random.Random(11)
    top = last - timedelta(days=LATE)
    out, asks = [], []  # asks: (id, ts)
    for i in range(n):
        t = top - timedelta(seconds=rnd.randrange(86400))
        kind = rnd.choice(["log", "ask", "grade", "grade"])
        eid = f"01JE{i:022d}"
        e = {
            "id": eid,
            "key": eid,
            "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": t.date().isoformat(),
            "session": "s_01K00000000000000000000000",
            "kind": kind,
            "source": "self",
            "schema": 1,
        }
        obj = f"concept:c{rnd.randrange(bf.CONCEPTS)}"
        if kind == "log":
            e["payload"] = {"kind": "touch", "text": "late"}
        elif kind == "ask":
            e |= {"object": obj, "question": f"late question {i}?", "item_type": "recall"}
            asks.append((eid, t))
        else:
            e |= {"verdict": rnd.choice(["correct", "partial", "wrong"]), "confidence": 3}
            if asks and rnd.random() < 0.5:  # a grade is never before the ask it names
                ref, t0 = rnd.choice(asks)
                e["ref"], e["ts"] = ref, (t0 + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                e["day"] = t0.date().isoformat()
            else:
                e["object"] = obj
        out.append(e)
    return out


def child(root: Path, mode: str) -> None:
    from keepfold import events, levels
    from keepfold.vault import Vault

    t0 = time.perf_counter()
    out = levels._folded(Vault(root), bf.TODAY)
    dt = time.perf_counter() - t0
    ids = hashlib.sha256(
        "".join(e["id"] for e in events.EventLog(Vault(root)).view().events).encode()
    ).hexdigest()
    print(json.dumps({"mode": mode, "s": dt, "sha": digest(out), "ids": ids}))


def run_child(root: Path, tmp: Path, mode: str, env: dict) -> dict:
    p = subprocess.run(
        [sys.executable, __file__, "--child", str(root), "--tmp", str(tmp), "--mode", mode],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **env},
    )
    return json.loads(p.stdout.strip().splitlines()[-1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=int, default=1_000_000)
    ap.add_argument("--pages", type=int, default=50_000)
    ap.add_argument("--bundle", type=int, default=2000)
    ap.add_argument("--concepts", type=int, default=300)
    ap.add_argument("--tmp", default=os.environ.get("KEEPFOLD_BENCH_TMP"))
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--mode", default="cold", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if not a.tmp:
        ap.error("give --tmp (a folder on a big drive)")
    tmp = Path(a.tmp)
    bf.CONCEPTS = a.concepts
    if a.child:
        bf._home(tmp)
        return child(a.child, a.mode)
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    bf._home(tmp)
    root = tmp / "vault"
    try:
        t = time.perf_counter()
        bf.build(root, a.events)
        from bench_scale_vault import scale_vault

        scale_vault(root, a.pages)
        print(f"built {a.events:,} events, {a.pages:,} pages in {time.perf_counter() - t:.0f} s")
        from keepfold import foldcache, levels
        from keepfold.events import EventLog
        from keepfold.sync import apply, bundle, state
        from keepfold.vault import Vault

        vault = Vault(root)
        t = time.perf_counter()
        view = EventLog(vault).view()
        print(f"view {time.perf_counter() - t:.1f} s ({view.n:,} events)")
        foldcache.persist(True)
        t = time.perf_counter()
        levels._folded(vault, bf.TODAY)
        print(f"full fold {time.perf_counter() - t:.1f} s")
        foldcache.flush()
        foldcache.persist(False)
        last = datetime.strptime(view.events[-1]["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        got = bundle.Bundle(
            signer="0" * 16,
            seq=1,
            to=[],
            prev={},
            t=last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            events=late_events(a.bundle, last),
        )
        sync_state = state.blank()
        t = time.perf_counter()
        counts = apply.apply_bundle(vault, sync_state, got)
        apply_s = time.perf_counter() - t
        print(f"apply_bundle {apply_s:.2f} s {dict(counts)}")
        t = time.perf_counter()
        v2 = EventLog(vault).view()
        view_s = time.perf_counter() - t
        t = time.perf_counter()
        warm = levels._folded(vault, bf.TODAY)
        fold_s = time.perf_counter() - t
        print(f"warm next: view {view_s:.2f} s + fold {fold_s:.2f} s = {view_s + fold_s:.2f} s")
        ids = __import__("hashlib").sha256("".join(e["id"] for e in v2.events).encode()).hexdigest()
        cold = run_child(root, tmp, "cold", {})
        print(f"cold next (new process, old slot): {cold['s']:.2f} s")
        full = run_child(root, tmp, "full", {"KEEPFOLD_FOLDCACHE": "0"})
        print(f"full replay (cache off, new process): {full['s']:.2f} s")
        same = digest(warm) == full["sha"] == cold["sha"] and ids == full["ids"] == cold["ids"]
        print("EQUAL to full replay:", same)
        print(f"bar: warm {view_s + fold_s:.2f} s vs 1.5 s ->", end=" ")
        print("PASS" if same and view_s + fold_s <= 1.5 else "FAIL")
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
