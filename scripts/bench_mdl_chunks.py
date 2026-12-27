"""Chunk bench: chunks cut at minimum-description-length topic shifts against today's windows.

Prereg: docs/benchmarks/prereg/E1-3.md. The product chunker (`semantic.chunking._chunks`) is
swapped inside this process only; nothing here is product code. Arms: `base` (today's chunker),
`mdl:<lam>` (chunk 0 as today; the rest of the body from BODY_CHARS - CHUNK_OVERLAP on is cut by
`mdl_cuts`, a dynamic program that minimises the unigram code length of the chunks plus `lam` bits
per boundary, chunks between MIN_CHARS and MAX_CHARS).

Per question it runs LongMemEval-S's own flow (`scripts/bench_longmemeval.py`: one vault per
question, its haystack imported as chats, every chunk embedded, the shipped search) and adds the
two findability numbers: `keepfold lint --findability`'s probes (words of a page's second chunk
as a recall query: is the page in the top 3?) over the pages that have a second chunk, and the
cost of the chunking (chunks, their characters, index seconds).

    uv run python scripts/bench_mdl_chunks.py run --data DATA.json
        --half dev --limit 40 --arms base,mdl:20,mdl:60 --out R.json
    uv run python scripts/bench_mdl_chunks.py report R.json
    uv run python scripts/bench_mdl_chunks.py selftest
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

BOOT_DRAWS = 10_000
MIN_CHARS, MAX_CHARS = 400, 1400  # chunk size bounds (today's window: 1,000)
UNIT_CHARS = 160  # the smallest piece a boundary may fall between


def _units(text: str) -> list[tuple[int, int]]:
    """(start, end) of the pieces of `text` a boundary may fall between: whole lines merged until
    they hold UNIT_CHARS characters; a longer line is split after sentence ends."""
    from keepfold.semantic.chunking import _SENTENCE

    cuts, pos = [], 0
    for line in text.splitlines(keepends=True):
        end = pos + len(line)
        sentence_ends = [pos + m.end() for m in _SENTENCE.finditer(line)] if len(line) > 600 else []
        cuts += [c for c in sentence_ends if c < end] + [end]
        pos = end
    units, start = [], 0
    for c in cuts:
        if c - start >= UNIT_CHARS:
            units.append((start, c))
            start = c
    if start < len(text):
        if units and len(text) - start < UNIT_CHARS:
            units[-1] = (units[-1][0], len(text))
        else:
            units.append((start, len(text)))
    return units


def _words(s: str) -> list[str]:
    from keepfold.index import STOPWORDS
    from keepfold.textnorm import WORD_RE

    return [w for w in WORD_RE.findall(s.lower()) if len(w) > 2 and w not in STOPWORDS]


def _add_words(counts: Counter, words: list[str]) -> float:
    """Count `words` into `counts`; the change of sum c log2 c."""
    delta = 0.0
    for w in words:
        c = counts[w]
        delta += (c + 1) * math.log2(c + 1) - (c * math.log2(c) if c else 0.0)
        counts[w] = c + 1
    return delta


def _segments(i, toks, lens, lo, hi):
    """(end, code length) of every chunk that starts at unit `i` and fits the size bounds: its
    unigram code length N log2 N - sum c log2 c plus the parameter cost 0.5 V log2 (N + 1)."""
    n = len(toks)
    counts: Counter = Counter()
    total = chars = 0
    s_clogc = 0.0
    for j in range(i, n):
        s_clogc += _add_words(counts, toks[j])
        total += len(toks[j])
        chars += lens[j]
        if chars > hi and j > i:
            return
        if chars >= lo or j + 1 == n:
            data = (total * math.log2(total) - s_clogc) if total else 0.0
            yield j + 1, data + 0.5 * len(counts) * math.log2(total + 1)


def mdl_cuts(
    toks: list[list[str]], lens: list[int], lam: float, lo: int = MIN_CHARS, hi: int = MAX_CHARS
) -> list[int]:
    """The unit indexes where a new chunk starts (0 first). Minimises, over every segmentation
    into chunks of `lo`..`hi` characters (the last may be shorter), the sum per chunk of its
    code length (`_segments`) plus `lam` bits per chunk."""
    n = len(toks)
    best, back = [math.inf] * (n + 1), [0] * (n + 1)
    best[0] = 0.0
    for i in range(n):
        if best[i] == math.inf:
            continue
        for end, cost in _segments(i, toks, lens, lo, hi):
            if best[i] + cost + lam < best[end]:
                best[end], back[end] = best[i] + cost + lam, i
    cuts, j = [], n
    while j > 0:
        j = back[j]
        cuts.append(j)
    return cuts[::-1]


def make_chunker(base, lam: float):
    """A `_chunks` that cuts the body's tail by `mdl_cuts` (chunk 0 and the headers as `base`)."""
    from keepfold.semantic import chunking as ck

    def mdl_chunks(n: dict) -> list[tuple[int, str]]:
        body = ck._filled(n["body"].strip())
        out = [(0, ck._text(n))]
        if len(body) <= ck.BODY_CHARS:
            return out
        s0 = ck.BODY_CHARS - ck.CHUNK_OVERLAP
        tail = body[s0:]
        units = _units(tail)
        toks = [_words(tail[a:b]) for a, b in units]
        starts = [units[k][0] for k in mdl_cuts(toks, [b - a for a, b in units], lam)]
        day = ck.page_date("", n["fields"], n["body"])
        heads = list(ck._heads(body))
        for a, b in zip(starts, [*starts[1:], len(tail)], strict=True):
            at = s0 + a
            stack: list[tuple[int, str]] = []
            for h in heads:
                if h.start() >= at:
                    break
                stack = [x for x in stack if x[0] < len(h[1])] + [(len(h[1]), h[0].strip())]
            path = [t for _, t in stack if t.lstrip("#").strip() != n["title"]]
            hdr = ck._header(n["title"], path[-2:], day, n["kind"])
            out.append((at, f"{hdr}\n{tail[a:b]}"))
        return out

    return mdl_chunks


def set_arm(spec: str, base) -> None:
    from keepfold import semantic
    from keepfold.semantic import chunking

    fn = base if spec == "base" else make_chunker(base, float(spec.split(":")[1]))
    chunking._chunks = fn
    if hasattr(semantic, "_chunks"):
        semantic._chunks = fn


# ---- the run --------------------------------------------------------------------------------


def run(args) -> int:
    import bench_longmemeval as lme

    from keepfold import lint, semantic
    from keepfold.events import local_day
    from keepfold.semantic import chunking
    from keepfold.vault import Vault

    base = chunking._chunks
    orig = lme.run_question

    def measured(q, models, tmp):
        row = orig(q, models, tmp)
        now = lme.when(q["question_date"])
        day = local_day(now.astimezone())
        for key, name, embed in models:
            with lme.as_of(name, day, embed, lme.arm_of(key)):
                from keepfold.catalog import Catalog
                from keepfold.index import Index

                idx = Index(Vault(tmp / "vault"), Catalog.load(Vault(tmp / "vault")))
                chunked = [semantic._chunks(n) for n in idx._notes.values()]
                t = time.perf_counter()
                missed = lint.findability(Vault(tmp / "vault"), embed)
                row["runs"][key]["find"] = {
                    "probes": sum(len(c) >= 2 for c in chunked),
                    "missed": len(missed),
                    "chunks": sum(len(c) for c in chunked),
                    "chars": sum(len(t_) for c in chunked for _, t_ in c),
                    "find_s": time.perf_counter() - t,
                }
        return row

    lme.run_question = measured
    with args.data.open(encoding="utf-8") as f:
        every = json.load(f)
    if args.half != "all":
        every = [q for q in every if lme.half_of(q["question_id"]) == args.half]
    qs = lme.sample(every, args.limit, 0, None, "none")
    del every
    out: dict[str, list] = {}
    for spec in args.arms.split(","):
        set_arm(spec, base)
        a = argparse.Namespace(models="bge-small", rare="off")
        rows, _, secs = lme._run_questions(a, qs)
        out[spec] = rows
        print(f"{spec}: {len(rows)} questions in {secs:.0f} s", file=sys.stderr, flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"half": args.half, "ids": [q["question_id"] for q in qs], "arms": out}),
        encoding="utf-8",
    )
    return 0


# ---- analysis -------------------------------------------------------------------------------


def bootstrap(diffs: list[float]) -> tuple[float, float, float]:
    rng = random.Random(0)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_DRAWS))
    return statistics.fmean(diffs), means[int(0.025 * BOOT_DRAWS)], means[int(0.975 * BOOT_DRAWS)]


def report(path: Path, data: Path) -> int:
    import bench_longmemeval as lme

    doc = json.loads(path.read_text(encoding="utf-8"))
    with data.open(encoding="utf-8") as f:
        qs = {q["question_id"]: q for q in json.load(f)}
    base = doc["arms"]["base"]

    def metric(r: dict) -> dict[str, float]:
        q = qs[r["id"]]
        gold = q["answer_session_ids"]
        return lme.scores(r["runs"]["bge-small"]["search"]["got"], gold, False)

    for spec, rows in doc["arms"].items():
        f = [r["runs"]["bge-small"]["find"] for r in rows]
        probes, missed = sum(x["probes"] for x in f), sum(x["missed"] for x in f)
        chunks, chars = sum(x["chunks"] for x in f), sum(x["chars"] for x in f)
        idx_s = sum(r["runs"]["bge-small"]["index_s"] for r in rows)
        line = (
            f"{spec:10s} findable {1 - missed / probes if probes else float('nan'):.3f} "
            f"({probes - missed}/{probes})  chunks {chunks}  chars {chars}  index_s {idx_s:.0f}"
        )
        if spec != "base":
            b = {r["id"]: metric(r) for r in base}
            a = {r["id"]: metric(r) for r in rows}
            for m in ("R_any@10", "nDCG@10"):
                d = [a[k][m] - b[k][m] for k in sorted(a)]
                mean, lo, hi = bootstrap(d)
                line += f"  {m} {mean:+.4f} [{lo:+.4f},{hi:+.4f}]"
        print(line)
    return 0


def selftest() -> int:
    """mdl_cuts puts a boundary at a topic change and honours the size bounds."""
    a = ["tree", "root", "leaf", "branch", "node", "depth"] * 30
    b = ["wine", "grape", "barrel", "cellar", "vintage", "cork"] * 30
    toks = [a[i : i + 6] for i in range(0, 90, 6)] + [b[i : i + 6] for i in range(0, 90, 6)]
    lens = [100] * len(toks)
    cuts = mdl_cuts(toks, lens, lam=0.0, lo=400, hi=1800)
    assert cuts[0] == 0 and len(toks) // 2 in cuts, cuts
    sizes = [(e - s) * 100 for s, e in zip(cuts, [*cuts[1:], len(toks)], strict=True)]
    assert all(s <= 1800 for s in sizes) and all(s >= 400 for s in sizes[:-1]), sizes
    print("selftest ok", cuts)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", type=Path, required=True)
    r.add_argument("--half", choices=("all", "dev", "held"), default="dev")
    r.add_argument("--limit", type=int, default=40)
    r.add_argument("--arms", default="base")
    r.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("report")
    p.add_argument("file", type=Path)
    p.add_argument("--data", type=Path, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "report":
        return report(a.file, a.data)
    return run(a)


if __name__ == "__main__":
    raise SystemExit(main())
