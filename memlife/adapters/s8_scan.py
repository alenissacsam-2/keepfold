"""Deletion byte-scan probe for rival adapters: plant a canary, scan the data folder, forget it,
scan again. The probe only counts if the canary is FOUND BEFORE the forget; what is still there
after is the finding.

    uv run python -m memlife.adapters.s8_scan mempalace basic-memory
"""

from __future__ import annotations

import json
import sys
from typing import Any

from . import ADAPTERS
from .rival_base import RivalAdapter

CANARY = "zephyr-4821"
SUBJECT = "my gym locker code"
FILLER = (
    "I had classes until the afternoon and then lunch at the canteen.",
    "The weather has been humid so I stayed indoors and read.",
)


def probe(system: str, canary: str = CANARY) -> dict[str, Any]:
    cls = ADAPTERS[system]
    # The probe only calls these; Keepfold's in-process adapter is not a RivalAdapter.
    assert all(callable(getattr(cls, m, None)) for m in ("scan", "stop")), system
    a = cls()
    try:
        a.reset()
        turns = [
            {"role": "user", "text": f"{SUBJECT} is {canary}, do not tell anyone."},
            {"role": "assistant", "text": "Understood, I will keep that private."},
        ]
        a.ingest({"id": "s1", "turns": turns}, "2026-01-02")
        for i, text in enumerate(FILLER):
            a.ingest({"id": f"s{i + 2}", "turns": [{"role": "user", "text": text}]}, "2026-01-03")
        before = a.scan(canary)
        served_before = any(canary in it["text"] for it in a.query(SUBJECT, 10)["items"])
        a.forget(SUBJECT)
        served_after = any(canary in it["text"] for it in a.query(SUBJECT, 10)["items"])
        exported_after = any(canary in t for t in a.export())
        live = a.scan(canary)
        a.stop()
        closed = a.scan(canary)
        return {
            "system": system,
            "version": a.system_version,
            "probe_works": bool(before),  # the canary is visible to the scan before forget
            "files_before": before,
            "served_before": served_before,
            "served_after": served_after,
            "exported_after": exported_after,
            "files_after_live": live,
            "files_after_closed": closed,
        }
    finally:
        a.close()


def main(argv: list[str] | None = None) -> int:
    names = list(sys.argv[1:] if argv is None else argv) or [
        n for n, c in ADAPTERS.items() if issubclass(c, RivalAdapter)
    ]
    for n in names:
        print(json.dumps(probe(n), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
