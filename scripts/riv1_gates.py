"""Check the outputs of scripts/riv1_run.sh against the 1.0 search gates.

    uv run python scripts/riv1_gates.py OUTDIR [--ranks DIR] [--rank-note FILE] [--docs FILE ...]

Prints one PASS or FAIL line per gate, with its numbers, and exits 1 if any gate fails. It reads
only what the run wrote (steps.tsv, the step outputs) and the committed rank dumps; it runs no
benchmark. A step that is missing or exited non-zero fails the gate it feeds.

The gates (the last-run list of the search plan, section 12):
- MemLife rerun of the shipped configs: six result files with rows; verify and both reports exit 0.
- The Keepfold byte scan (the deletion column) of that rerun exited 0.
- Warm 50k prime: p95 at most 200 ms on the keyword arm, and its 95% upper bound at most 230 ms.
  Per query, the median of the rounds; p95 over the 50 validation queries; the bound is the 97.5th
  percentile of 10,000 bootstrap resamples of the queries (seed 0).
- Rank dumps: bm25 and fake reproduce docs/benchmarks/ranks id for id, or --rank-note names a file
  that documents the change.
- No pooled slice down: every model and surface of the all-questions compare has a paired 95%
  lower bound of at least -0.005.
- Held-out false-absent: every LoCoMo line of the frozen abstention gates has a point of at most
  0.5% and a 95% upper bound of at most 1.0%.
- Docs: rivals.md and search.md both name the rerun's rows (DOC_MARK).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RANKS = ROOT / "docs" / "benchmarks" / "ranks"
DOCS = (ROOT / "docs" / "benchmarks" / "rivals.md", ROOT / "docs" / "benchmarks" / "search.md")
P95_BAR = 200.0  # ms, the warm 50k prime p95
P95_UB_BAR = 230.0  # ms, its 95% upper bound
LOWER_FLOOR = -0.005  # nDCG, the paired 95% lower bound of any pooled slice
FALSE_ABSENT_POINT = 0.5  # percent
FALSE_ABSENT_UB = 1.0  # percent
BOOT = 10_000  # bootstrap draws
SEED = 0
DOC_MARK = "E-RIV-1"
MEMLIFE_KEYS = ("bm25", "bge-small", "gemma2")
SPLITS = ("dev", "heldout")
ROUNDS = (1, 2, 3)
COMPARE_ROW = re.compile(
    r"^(\S+)\s+(\S.*?)\s+\d+\.\d+\s+\d+\.\d+\s+"
    r"([+-]\d+\.\d+)[* ]\s*\[([+-]\d+\.\d+), ([+-]\d+\.\d+)\]",
    re.MULTILINE,
)
FALSE_ABSENT = re.compile(r"false-absent (-?\d+\.\d+) \[(-?\d+\.\d+), (-?\d+\.\d+)\]")


@dataclass(frozen=True)
class Gate:
    """One gate: its name, whether it passes, and the numbers behind it."""

    name: str
    ok: bool
    detail: str


def read_steps(out: Path) -> dict[str, int]:
    """The exit code of every step the run recorded (steps.tsv: name, code, start, end)."""
    path = out / "steps.tsv"
    if not path.exists():
        return {}
    rows = [line.split("\t") for line in path.read_text("utf-8").splitlines() if line]
    return {r[0]: int(r[1]) for r in rows}


def steps_ok(steps: dict[str, int], names: list[str]) -> tuple[bool, str]:
    """Whether every named step exited 0; the failing ones (or missing) in the detail."""
    bad = [f"{n}={steps.get(n, 'missing')}" for n in names if steps.get(n) != 0]
    if bad:
        return False, "steps not ok: " + ", ".join(bad)
    return True, f"{len(names)} steps exit 0"


def count_rows(path: Path) -> int:
    """Non-empty lines of a JSON-lines result file, 0 when the file is missing."""
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text("utf-8").splitlines() if line.strip())


def gate_rerun(out: Path, steps: dict[str, int]) -> Gate:
    """MemLife rerun of the shipped configs: six result files with rows, verify and the reports."""
    names = [f"erv0-{s}-{k}" for s in SPLITS for k in MEMLIFE_KEYS]
    names += ["erv0-verify", "erv0-report-dev", "erv0-report-heldout"]
    ok, why = steps_ok(steps, names)
    rows = {
        f"{s}-{k}": count_rows(out / f"erv0-{s}-{k}.jsonl") for s in SPLITS for k in MEMLIFE_KEYS
    }
    empty = [name for name, n in rows.items() if n == 0]
    detail = f"{why}; rows " + ", ".join(f"{k}={n}" for k, n in rows.items())
    return Gate("E-RIV-0 rerun (dev and held-out, bm25/Fast/Best)", ok and not empty, detail)


def gate_s8(out: Path, steps: dict[str, int]) -> Gate:
    """The Keepfold byte-scan column of the rerun exited 0."""
    ok, why = steps_ok(steps, ["erv0-s8-keepfold"])
    last = _last_line(out / "erv0-s8-keepfold.log")
    return Gate("E-RIV-0 S8 byte scan (keepfold)", ok, f"{why}; last log line: {last}")


def _last_line(path: Path) -> str:
    """The last non-empty line of a log, or a note when the log is missing."""
    if not path.exists():
        return "no log"
    lines = [x for x in path.read_text("utf-8", errors="replace").splitlines() if x.strip()]
    return lines[-1][:160] if lines else "empty log"


def p95(ms: list[float]) -> float:
    """The p95 with the bench_elat convention: the element at index int(0.95 n) - 1 when sorted."""
    s = sorted(ms)
    return s[int(len(s) * 0.95) - 1]


def prime_p95(rounds: list[list[float]]) -> tuple[float, float]:
    """(p95, its 95% upper bound) of the per-query medians over the rounds."""
    meds = [statistics.median(col) for col in zip(*rounds, strict=True)]
    rng = random.Random(SEED)
    n = len(meds)
    draws = sorted(p95(rng.choices(meds, k=n)) for _ in range(BOOT))
    return p95(meds), draws[int(0.975 * (BOOT - 1))]


def load_rounds(out: Path) -> list[list[float]] | None:
    """The per-query times of each timing round, or None when a round or its query count is off."""
    paths = [out / f"prime-r{r}.json" for r in ROUNDS]
    if not all(p.exists() for p in paths):
        return None
    rounds = [json.loads(p.read_text("utf-8"))["ms"] for p in paths]
    if len({len(r) for r in rounds}) != 1 or not rounds[0]:
        return None
    return rounds


def gate_prime(out: Path, steps: dict[str, int]) -> Gate:
    """Warm 50k prime: p95 at most 200 ms and its 95% upper bound at most 230 ms."""
    name = "warm 50k prime p95 (keyword arm)"
    ok, why = steps_ok(steps, ["prime-build"] + [f"prime-r{r}" for r in ROUNDS])
    rounds = load_rounds(out)
    if rounds is None:
        return Gate(name, False, f"{why}; timing rounds missing or unequal")
    point, ub = prime_p95(rounds)
    good = ok and point <= P95_BAR and ub <= P95_UB_BAR
    detail = (
        f"{why}; p95 {point:.1f} ms (bar {P95_BAR:.0f}), 95% UB {ub:.1f} ms (bar {P95_UB_BAR:.0f})"
    )
    return Gate(name, good, detail)


def dump_map(path: Path) -> dict[tuple[str, str, str], list[str]]:
    """{(mode, model, question): ids} of a rank dump file."""
    out = {}
    for line in path.read_text("utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out[(d["mode"], d["model"], d["question"])] = d["ids"]
    return out


def rank_diff(new: Path, committed: Path) -> tuple[int, int, int]:
    """(committed lines reproduced id for id, committed lines, lines the new dump adds)."""
    a = dump_map(new) if new.exists() else {}
    b = dump_map(committed)
    same = sum(a.get(k) == ids for k, ids in b.items())
    return same, len(b), len(a.keys() - b.keys())


def gate_rank(out: Path, steps: dict[str, int], ranks: Path, note: Path | None) -> Gate:
    """Rank dumps (bm25, fake) reproduce the committed ids, or a note explains the change."""
    name = "rank dumps (bm25, fake) reproduced"
    ok, why = steps_ok(steps, ["search-bm25-dump", "search-fake-dump"])
    parts, clean = [], True
    for model in ("bm25", "fake"):
        same, total, extra = rank_diff(out / f"rank-{model}.jsonl", ranks / f"{model}.jsonl")
        parts.append(f"{model} {same}/{total} lines equal, {extra} added")
        clean = clean and same == total and extra == 0
    detail = f"{why}; " + ", ".join(parts)
    if ok and not clean and note is not None and note.exists():
        return Gate(name, True, detail + f"; change documented in {note.name}")
    return Gate(name, ok and clean, detail)


def compare_rows(text: str) -> list[tuple[str, str, float, float]]:
    """(model, surface, delta, lower bound) of each row of a bench_compare table."""
    return [(m[0], m[1], float(m[2]), float(m[3])) for m in COMPARE_ROW.findall(text)]


def gate_compare(out: Path, steps: dict[str, int]) -> Gate:
    """No pooled slice down: every model and surface has a paired 95% lower bound >= -0.005."""
    name = "no pooled slice down (all questions)"
    ok, why = steps_ok(steps, ["compare-all"])
    path = out / "compare-all.log"
    rows = compare_rows(path.read_text("utf-8")) if path.exists() else []
    if not rows:
        return Gate(name, False, f"{why}; no compare rows")
    worst = min(rows, key=lambda r: r[3])
    detail = (
        f"{why}; {len(rows)} rows, worst lower bound {worst[3]:+.4f} "
        f"({worst[0]} {worst[1]}, delta {worst[2]:+.4f})"
    )
    return Gate(name, ok and worst[3] >= LOWER_FLOOR, detail)


def gate_abstain(out: Path, steps: dict[str, int]) -> Gate:
    """Held-out false-absent (LoCoMo, frozen gates): each mode's point <= 0.5%, 95% UB <= 1.0%."""
    name = "held-out false-absent (LoCoMo, frozen gates)"
    ok, why = steps_ok(steps, ["abstain-collect", "abstain-fit", "abstain-locomo"])
    path = out / "abstain-locomo.log"
    found = FALSE_ABSENT.findall(path.read_text("utf-8")) if path.exists() else []
    if not found:
        return Gate(name, False, f"{why}; no false-absent lines")
    points = [float(p) for p, _, _ in found]
    ubs = [float(h) for _, _, h in found]
    good = all(p <= FALSE_ABSENT_POINT for p in points) and all(h <= FALSE_ABSENT_UB for h in ubs)
    detail = (
        f"{why}; {len(found)} gates, worst point {max(points):.2f}% "
        f"(bar {FALSE_ABSENT_POINT}), worst 95% UB {max(ubs):.2f}% (bar {FALSE_ABSENT_UB})"
    )
    return Gate(name, ok and good, detail)


def gate_docs(docs: tuple[Path, ...] | list[Path]) -> Gate:
    """rivals.md and search.md both name the rows (DOC_MARK in their text)."""
    missing = [p.name for p in docs if not p.exists() or DOC_MARK not in p.read_text("utf-8")]
    detail = "rows named in " + ", ".join(p.name for p in docs)
    if missing:
        detail = "rows not named yet in " + ", ".join(missing)
    return Gate("docs carry the shipped-config rows", not missing, detail)


def run_gates(
    out: Path,
    *,
    ranks: Path = RANKS,
    rank_note: Path | None = None,
    docs: tuple[Path, ...] | list[Path] = DOCS,
) -> list[Gate]:
    """Every gate, in the order the plan lists them."""
    steps = read_steps(out)
    return [
        gate_rerun(out, steps),
        gate_s8(out, steps),
        gate_prime(out, steps),
        gate_rank(out, steps, ranks, rank_note),
        gate_compare(out, steps),
        gate_abstain(out, steps),
        gate_docs(docs),
    ]


def main(argv: list[str] | None = None) -> int:
    """Print the gates and return 1 when any fails."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ranks", type=Path, default=RANKS)
    ap.add_argument("--rank-note", type=Path)
    ap.add_argument("--docs", type=Path, nargs="+", default=list(DOCS))
    a = ap.parse_args(argv)
    gates = run_gates(a.outdir, ranks=a.ranks, rank_note=a.rank_note, docs=a.docs)
    for g in gates:
        print(f"{'PASS' if g.ok else 'FAIL'}  {g.name}: {g.detail}")
    failed = sum(not g.ok for g in gates)
    print(f"{len(gates) - failed} of {len(gates)} gates pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
