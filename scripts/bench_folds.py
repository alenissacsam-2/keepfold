"""Bench gate: the levels fold's disk slot at a million events.

    uv run python scripts/bench_folds.py [--events 1000000] [--tmp DIR] [--keep]

Builds a synthetic vault (--tmp, or KEEPFOLD_BENCH_TMP; required, on a big drive: the
probe's event mix over 730 days and 300 concepts, one file per session and month), folds it in
this process and writes the slot as the brain would, appends one event, then a new process reads
the slot and the tail. Prints the three gate numbers:

  levels cold from disk + a 1-event tail   gate < 1 s   (no view is built)
  the slot write (dump, json, zlib, file)  gate < 1 s
  the slot size on disk

Run it alone on a quiet machine. The temp folder is deleted at the end unless --keep."""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent / "tests"
TODAY = "2026-12-08"
CONCEPTS = 300  # concept ids c0.. in the synthetic log (bench_late_sync sets more)


def _home(tmp: Path) -> None:
    """A temp HOME, so the real ~/.keepfold is never read or written."""
    h = tmp / "home"
    h.mkdir(parents=True, exist_ok=True)
    for var in ("HOME", "USERPROFILE"):
        os.environ[var] = str(h)
    for var in ("APPDATA", "LOCALAPPDATA"):
        os.environ[var] = str(h / var)
    Path.home = classmethod(lambda cls: h)  # type: ignore[method-assign]


def build(root: Path, total: int) -> None:
    shutil.copytree(TESTS / "fixtures" / "vault_mini", root)
    rnd = random.Random(7)
    start = datetime(2024, 12, 2, tzinfo=UTC)
    mix = (
        [("log", "touch")] * 47
        + [("ask", None)] * 12
        + [("grade", None)] * 12
        + [("log", "chat_saved")] * 10
        + [("log", "change")] * 15
        + [("taught", None)] * 4
    )
    sessions = [f"s_01J{i:023d}" for i in range(20)]
    files: dict[tuple[str, str], list[bytes]] = {}
    asks: list[str] = []
    for i in range(total):
        t = start + timedelta(seconds=i * (730 * 86400) // total)
        kind, pk = rnd.choice(mix)
        eid = f"01JD{i:022d}"
        e = {
            "id": eid,
            "key": eid,
            "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": t.date().isoformat(),
            "session": sessions[i % 20],
            "kind": kind,
            "source": "self",
            "schema": 1,
        }
        obj = f"concept:c{rnd.randrange(CONCEPTS)}"
        if kind == "ask":
            e |= {"object": obj, "question": f"question {i} about {obj}?", "item_type": "recall"}
            asks.append(eid)
        elif kind == "grade":
            e |= {
                "verdict": rnd.choice(["correct", "correct", "partial", "wrong"]),
                "confidence": rnd.randrange(1, 5),
                "hints": rnd.randrange(3),
            }
            if asks and rnd.random() < 0.6:
                e["ref"] = asks[-1 - rnd.randrange(min(len(asks), 50))]
            else:
                e["object"] = obj
        elif kind == "taught":
            e["object"] = obj
        else:
            e["payload"] = {"kind": pk, "text": "x" * 60}
        files.setdefault((f"{t:%Y/%m}", e["session"]), []).append(
            (json.dumps(e, separators=(",", ":")) + "\n").encode()
        )
    for (month, session), lines in files.items():
        p = root / "events" / month / f"{session}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"".join(lines))


def child(root: Path) -> None:
    """A new process: levels from the slot and the tail."""
    from keepfold import foldcache, index, levels  # noqa: F401  index: a host has it loaded
    from keepfold.events import EventLog
    from keepfold.vault import Vault

    t0 = time.perf_counter()
    out = levels._folded(Vault(root), TODAY)
    dt = time.perf_counter() - t0
    from keepfold import events

    built = bool(events._BUILDS)
    print(
        json.dumps(
            {"cold_s": dt, "concepts": len(out[0]), "view_built": built, "warm": bool(foldcache._C)}
        )
    )
    del EventLog


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=int, default=1_000_000)
    ap.add_argument("--tmp", default=os.environ.get("KEEPFOLD_BENCH_TMP"))
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if not a.tmp:
        ap.error("give --tmp or set KEEPFOLD_BENCH_TMP (a folder on a big drive)")
    if a.child:
        _home(Path(a.tmp))
        return child(a.child)
    tmp = Path(a.tmp)
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    _home(tmp)
    root = tmp / "vault"
    try:
        t = time.perf_counter()
        build(root, a.events)
        print(f"built {a.events:,} events in {time.perf_counter() - t:.1f} s")
        from keepfold import foldcache, levels
        from keepfold.events import EventLog
        from keepfold.vault import Vault

        vault = Vault(root)
        t = time.perf_counter()
        view = EventLog(vault).view()
        print(f"view parsed in {time.perf_counter() - t:.1f} s ({view.n:,} events)")
        foldcache.persist(True)
        t = time.perf_counter()
        folded = foldcache.get(
            view,
            levels.SPEC,
            levels._Ctx(view, levels.problem_concepts(vault), frozenset()),
            TODAY,
            vault,
        )
        print(
            f"full fold (with its checkpoints) in {time.perf_counter() - t:.1f} s, "
            f"{len(folded[0])} concepts"
        )
        t = time.perf_counter()
        wrote = foldcache.flush()
        write_s = time.perf_counter() - t
        slot = foldcache.slots(vault, "levels")[0]
        raw = len(foldcache.zlib.decompress(slot.read_bytes()))
        print(
            f"slot write ({wrote} slot): {write_s:.2f} s; file "
            f"{slot.stat().st_size / 1e6:.2f} MB (decompressed {raw / 1e6:.1f} MB)"
        )
        EventLog(vault).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch"}},
            now=datetime(2026, 12, 8, 9, tzinfo=UTC),
        )
        foldcache.persist(False)
        out = subprocess.run(
            [sys.executable, __file__, "--child", str(root), "--tmp", str(tmp)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        got = json.loads(out.splitlines()[-1])
        print(
            f"levels cold from disk + 1-event tail: {got['cold_s']:.2f} s "
            f"(view built: {got['view_built']}, concepts {got['concepts']})"
        )
        ok = got["cold_s"] < 1 and write_s < 1 and not got["view_built"]
        print("GATES:", "pass (cold < 1 s, write < 1 s)" if ok else "FAIL")
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
