"""DATEGRAM: do the 18 bench date questions that `keepfold.query.parse` read no range from get
the right one, and does the parser read every other question as it did?
Run: uv run python scripts/dategram_score.py snap FILE   (record every question's range)
     uv run python scripts/dategram_score.py score FILE  (compare with a recorded FILE)"""

import calendar
import json
import sys
from datetime import date
from pathlib import Path

from keepfold import query

BENCH = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "bench"
TODAY = date(2026, 12, 28)
# the 18 misses of scripts/l25_gap.py (28 Dec 2026) and the month each asks: "last year March"
# is March 2025 on TODAY, "October 2025" is itself
WANT = {
    **dict.fromkeys(("bn-08", "ur-10", "mr-08", "te-08", "ta-08", "ne-08", "kok-08"), (2025, 3)),
    **dict.fromkeys(("th-08", "my-08", "km-08", "si-08"), (2025, 3)),
    **dict.fromkeys(("gu-09", "th-09", "my-09", "km-09", "si-09", "ar-10"), (2025, 10)),
    "ar-11": (2025, 5),
}


def read_all() -> dict[str, list]:
    rows = [
        json.loads(line)
        for name in ("questions", "heldout", "negatives-5dec", "also")
        for line in (BENCH / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out = {}
    for r in rows:  # `also` rows hold paraphrases of a question: each one is read too
        for i, text in enumerate([r["q"]] if "q" in r else r["also"]):
            q = query.parse(text, TODAY)
            out[r["id"] + (f"#{i}" if "q" not in r else "")] = [q.lo, q.hi]
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    mode, path = sys.argv[1], Path(sys.argv[2])
    now = read_all()
    if mode == "snap":
        path.write_text(json.dumps(now, sort_keys=True), encoding="utf-8")
        print(f"{len(now)} questions recorded")
        return
    base = json.loads(path.read_text(encoding="utf-8"))
    fixed = 0
    for qid, (y, m) in sorted(WANT.items()):
        want = [date(y, m, 1).isoformat(), date(y, m, calendar.monthrange(y, m)[1]).isoformat()]
        got = now.get(f"q-{qid}")
        ok = got == want
        fixed += ok
        print(f"{'OK  ' if ok else 'MISS'} q-{qid} {got}")
    changed = [k for k in base if k[2:] not in WANT and base[k] != now[k]]
    print(f"fixed {fixed}/{len(WANT)}; questions {len(base)}; others changed {len(changed)}")
    for k in changed:
        print("  changed", k, base[k], "->", now[k])


if __name__ == "__main__":
    main()
