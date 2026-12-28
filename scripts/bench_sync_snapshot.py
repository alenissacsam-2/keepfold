"""L34: bytes and seconds of the sync snapshot on a big synthetic vault (IDEAS-B row 11).

For each page count given on the command line (default 5000 20000): builds a vault of that many
pages (`bench_scale_vault.scale_vault`) plus about six months of log events (180 days x 20;
EventLog stamps `day` itself, so the events all carry today's day), pairs a second device through
the real pairing path, and measures:

- the snapshot a new device gets when approved (`pairing.approve`: the flush round, then the
  whole vault sealed to the new device's key), in bytes and seconds;
- an incremental round after 50 page edits (`engine.sync_now`), in bundle bytes and seconds.

Synthetic data only. Each device runs under a temp home with the file credential store, so the
real ~/.keepfold and the OS credential store are never touched. Work folder: $TMP/l34, removed
after each size. Output: one JSON line per size on stdout.

Run: uv run python scripts/bench_sync_snapshot.py [pages ...]
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from bench_scale_vault import scale_vault  # noqa: E402

from keepfold import credstore  # noqa: E402
from keepfold import devicekeys as dk  # noqa: E402
from keepfold.events import EventLog  # noqa: E402
from keepfold.sync import engine, pairing, relay  # noqa: E402
from keepfold.vault import Vault  # noqa: E402

DAYS = 180
EVENTS_PER_DAY = 20
EDITS = 50
WORK = Path(tempfile.gettempdir()) / "keepfold-l34"


@contextlib.contextmanager
def device(home: Path):
    """Run as the device whose home is `home` (same sandbox as tests/sync_world.py)."""
    home.mkdir(parents=True, exist_ok=True)
    with mock.patch.object(Path, "home", classmethod(lambda cls: home)):
        credstore.use(credstore.FileStore("synthetic bench, not the OS credential store"))
        try:
            yield
        finally:
            credstore.use(None)


def _files(folder: Path) -> set[Path]:
    return {p for p in folder.rglob("*") if p.is_file()} if folder.exists() else set()


def run(pages: int) -> dict:
    base = WORK / str(pages)
    if base.exists():
        shutil.rmtree(base)
    a = base / "vaultA"
    shutil.copytree(ROOT / "tests" / "fixtures" / "vault_mini", a)
    relay_dir = base / "relay"
    relay_dir.mkdir(parents=True)

    t = time.perf_counter()
    scale_vault(a, pages)
    gen_s = time.perf_counter() - t

    with device(base / "homeA"):
        vault = Vault(a)
        pairing.setup(vault, relay_dir, "Laptop")
        log = EventLog(vault)
        t = time.perf_counter()
        for d in range(DAYS):
            for k in range(EVENTS_PER_DAY):
                log.append(
                    session="cli",
                    kind="log",
                    source="self",
                    fields={"payload": {"kind": "touch", "topic": f"day {d} item {k}"}},
                )
        events_s = time.perf_counter() - t
        kid_a = dk.my_kid()

    with device(base / "homeB"):
        asked = pairing.request(relay_dir, "Phone")
    kid_b = asked["entry"]["kid"]

    with device(base / "homeA"):
        t = time.perf_counter()
        pairing.approve(vault, relay_dir, kid_b, asked["code"])
        approve_s = time.perf_counter() - t
        snapshot_bytes = (relay_dir / kid_b / relay.SNAPSHOT).stat().st_size
        flush = [f for f in _files(relay_dir / kid_a) if f.suffix == ".bundle"]
        flush_bytes = sum(f.stat().st_size for f in flush)

        notes = sorted((a / "notes").glob("page-*.md"))[:EDITS]
        before = _files(relay_dir / kid_a)
        for p in notes:
            vault.update_text(p, lambda text: text + "\nedited for the L34 bench\n")
        t = time.perf_counter()
        report = engine.sync_now(vault, relay_dir)
        inc_s = time.perf_counter() - t
        new = [f for f in _files(relay_dir / kid_a) - before if f.suffix == ".bundle"]
        inc_bytes = sum(f.stat().st_size for f in new)

    result = {
        "pages": pages,
        "events": DAYS * EVENTS_PER_DAY,
        "gen_s": round(gen_s, 1),
        "events_s": round(events_s, 1),
        "snapshot_bytes": snapshot_bytes,
        "approve_s": round(approve_s, 2),
        "flush_bundle_bytes": flush_bytes,
        "edits": len(notes),
        "incremental_bytes": inc_bytes,
        "incremental_bundles": len(new),
        "incremental_s": round(inc_s, 2),
        "sent": report.sent,
    }
    shutil.rmtree(base)
    return result


def main(argv: list[str]) -> None:
    sizes = [int(x) for x in argv] or [5000, 20000]
    for n in sizes:
        print(json.dumps(run(n)), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
