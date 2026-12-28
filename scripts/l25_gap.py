"""L25 (X2.17): count bench questions with an intent typed query operators would cover that the
shipped since/until/source args and keepfold.query.parse do not.
Run: uv run python scripts/l25_gap.py"""

import json
import re
import sys
from datetime import date
from pathlib import Path

from keepfold import query

BENCH = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "bench"
# cues for the intents only an operator adds: kind, tag, person, exclusion
CUES = {
    "kind": r"\b(decisions?|notes? only|only (?:notes|chats|visits)|chats? only)\b",
    "tag": r"(?:^|\s)#\w+",
    "person": r"@\w+",
    "exclude": r"(?:^|\s)-\w+",
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    today = date(2026, 12, 28)
    rows = [
        json.loads(line)
        for name in ("questions", "heldout")
        for line in (BENCH / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    dated = [r for r in rows if r.get("type") == "date"]
    missed = [r for r in dated if not (query.parse(r["q"], today).lo)]
    print(f"questions+heldout {len(rows)}; date type {len(dated)}; parser misses {len(missed)}")
    for r in missed:
        print("  miss", r["id"])
    for name, rx in CUES.items():
        print(name, sum(bool(re.search(rx, r["q"])) for r in rows))


if __name__ == "__main__":
    main()
