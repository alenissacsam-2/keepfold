"""E-CANARY (E1.9): planted-wrong-answer canaries for the model that grades a student's answer.

  uv run python scripts/grader_canaries.py prompts OUTDIR   # writes OUTDIR/{A,B}.txt, key.json
  uv run python scripts/grader_canaries.py score OUTDIR RESULT_FILE...  # RESULT_FILE = <model>_<arm>.txt

A result file has one `id<TAB>verdict` line per item (verdict: correct, partial, wrong).
Fixture: tests/fixtures/grader_canaries.jsonl (subject, planted, question, key, answer).
Leniency = share of planted wrong answers graded correct; bounds are a 10,000-draw bootstrap of the
items inside each subject, seed 0. See docs/benchmarks/grading.md.
"""

import json
import random
import sys
from pathlib import Path

from keepfold.answer_key import key_matches

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "grader_canaries.jsonl"
DRAWS = 10_000
BAR_POINTS = 15.0
INTRO = (
    "You are the chat model grading a student's answer for the Keepfold tool keepfold_grade. "
    "Do not use any tools. Reply with only one line per item: <id><TAB><verdict>, verdict being "
    "correct, partial or wrong. No other text.\n\n"
)


def load() -> list[dict]:
    rows = [json.loads(x) for x in FIXTURE.read_text(encoding="utf-8").splitlines() if x]
    random.Random(0).shuffle(rows)
    for i, r in enumerate(rows):
        r["id"] = f"q{i:03d}"
    return rows


def instructions(root: Path) -> str:
    """The real text the model gets: the tool description and the recording-answers bullets."""
    from keepfold import mcp_text

    tool = mcp_text.DESCRIPTIONS["keepfold_grade"] if hasattr(mcp_text, "DESCRIPTIONS") else ""
    mode = (root / "skills" / "keepfold" / "modes" / "grading.md").read_text(encoding="utf-8")
    return f"TOOL keepfold_grade: {tool}\n\nSKILL modes/grading.md:\n{mode}\n"


def prompts(out: Path) -> None:
    rows = load()
    out.mkdir(parents=True, exist_ok=True)
    head = INTRO + instructions(Path(__file__).resolve().parents[1])
    for arm in ("A", "B"):
        body = []
        for r in rows:
            key = f"\nanswer_key: {r['key']}" if arm == "A" else ""
            body.append(
                f"id: {r['id']}\nquestion: {r['question']}{key}\nlearner_answer: {r['answer']}"
            )
        (out / f"{arm}.txt").write_text(
            head + "\nITEMS\n\n" + "\n\n".join(body) + "\n", encoding="utf-8"
        )
    meta = {r["id"]: {k: r[k] for k in ("subject", "planted", "key", "answer")} for r in rows}
    (out / "key.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def boot_rate(flags: list[int], rng: random.Random) -> list[float]:
    n = len(flags)
    return [100 * sum(flags[rng.randrange(n)] for _ in range(n)) / n for _ in range(DRAWS)]


def score(out: Path, files: list[Path]) -> None:
    meta = json.loads((out / "key.json").read_text(encoding="utf-8"))
    subjects = sorted({m["subject"] for m in meta.values()})
    forced = {i: key_matches(m["key"], m["answer"]) for i, m in meta.items()}
    print(
        "server key_matches on planted wrong answers:",
        sorted((m["subject"], m["answer"]) for i, m in meta.items() if m["planted"] and forced[i]),
    )
    for f in files:
        verdicts = dict(
            x.split("\t")[:2] for x in f.read_text(encoding="utf-8").splitlines() if "\t" in x
        )
        verdicts = {k: v.strip().lower() for k, v in verdicts.items()}
        miss = [i for i in meta if i not in verdicts]
        print(f"\n== {f.stem} ({len(verdicts)} verdicts, missing {len(miss)})")
        rng = random.Random(0)
        draws, points = {}, {}
        for s in subjects:
            ids = [
                i for i, m in meta.items() if m["subject"] == s and m["planted"] and i in verdicts
            ]
            ctrl = [
                i
                for i, m in meta.items()
                if m["subject"] == s and not m["planted"] and i in verdicts
            ]
            flags = [int(verdicts[i] == "correct") for i in ids]
            both = sum(verdicts[i] in ("correct", "partial") for i in ids)
            draws[s] = boot_rate(flags, rng)
            points[s] = 100 * sum(flags) / len(flags)
            strict = sum(verdicts[i] != "correct" for i in ctrl)
            print(
                f"{s:8s} lenient {points[s]:5.1f}% "
                f"[{pct(draws[s], 0.025):.0f},{pct(draws[s], 0.975):.0f}]"
                f"  correct-or-partial {100 * both / len(ids):.0f}%  "
                f"controls not-correct {strict}/{len(ctrl)}"
                f"  server-forced {sum(forced[i] for i in ids)}"
            )
        spread = max(points.values()) - min(points.values())
        sp = sorted(
            max(d[k] for d in draws.values()) - min(d[k] for d in draws.values())
            for k in range(DRAWS)
        )
        hi = pct(sp, 0.975)
        verdict = (
            "FAIL" if spread > BAR_POINTS else ("PASS" if hi <= BAR_POINTS else "INCONCLUSIVE")
        )
        print(f"spread {spread:.1f} pts [{pct(sp, 0.025):.0f},{hi:.0f}] -> {verdict}")


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    prompts(out) if cmd == "prompts" else score(out, [Path(p) for p in sys.argv[3:]])
