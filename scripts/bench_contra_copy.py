"""X5.5 driver: one contradiction pass (night.nli, Tier R as shipped) over a vault COPY to the end.

The product caps (MAX_NEW, MAX_OPEN, MAX_READ: flags and statements per day) are lifted here in
memory only, so every page is compared; the rules themselves are untouched. Counts go to --out.
The labelling sample (seeded, `--sample` size) goes to --sample inside the copy's parent dir, and
its text is never printed here or committed. Run on a COPY only; the copy is deleted after.

Usage: uv run python scripts/bench_contra_copy.py --vault <copy> --out <json> --sample <json>
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import UTC, datetime
from pathlib import Path

from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.night import nli
from keepfold.vault import Vault

LIFTED = 10**9  # the product caps, lifted in memory for this measurement only


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sample", type=Path, required=True)
    ap.add_argument("--size", type=int, default=100)
    ap.add_argument("--max-ticks", type=int, default=400)
    args = ap.parse_args()

    nli.MAX_NEW = nli.MAX_OPEN = nli.MAX_READ = LIFTED
    app = type("App", (), {"root": args.vault})
    now = datetime.now(UTC)
    ticks, pages, pairs, flags = 0, 0, 0, 0
    while ticks < args.max_ticks:
        res = nli.run(app, until=time.monotonic() + 900, now=now)
        ticks += 1
        pages += res["pages"]
        pairs += res["pairs"]
        flags += res["flags"]
        print(
            f"tick {ticks}: pages {res['pages']} pairs {res['pairs']} "
            f"flags {res['flags']} left {res['left']}",
            flush=True,
        )
        if res["left"] <= 0 or res["pages"] == 0:
            break

    vault = Vault(args.vault)
    events = list(EventLog(vault).iter_events())
    today = local_day(now)
    idx = Index(vault, Catalog.load(vault))
    try:
        waiting = nli.pending(vault, today, events=events, idx=idx)
    finally:
        idx.close()
    private_waiting = len(nli.stored_live(vault, events, today))
    sample = random.Random(0).sample(waiting, min(args.size, len(waiting)))
    args.sample.write_text(
        json.dumps(sample, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n"
    )
    counts = {
        "ticks": ticks,
        "pages_read": pages,
        "pairs_compared": pairs,
        "flags_logged": flags,
        "flags_waiting": len(waiting),
        "private_flags_waiting": private_waiting,
        "sample_size": len(sample),
    }
    args.out.write_text(json.dumps(counts, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps(counts), flush=True)


if __name__ == "__main__":
    main()
