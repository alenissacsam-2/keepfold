"""L05 controls bench: wrong-twin negation traps and cross-person traps on the shipped search.

    uv run python scripts/bench_traps.py [--models bm25,bge-small] [--json FILE]

Fixtures: tests/fixtures/bench/traps/negation.jsonl (pairs of notes, one saying X and one saying
not-X, two queries per pair) and crossperson.jsonl (notes about the user and about other people,
queries about the user). Each set gets its own vault; every query runs through `semantic.recall`
as bench_search.py runs it. Reported per model: negation twin-correct (gold twin ranks first),
wrong_first, wrong_above, per language; the Malayalam pairs again under three arms of the
keyword query's dropped words (`shipped`, `illa-kept`, `unda-too`, patched in this process only);
cross-person right-person@1 (present) and leak@1 (absent). Pre-registration:
docs/benchmarks/prereg/L05.md. Models load offline from .bench (a worktree's junction, or
KEEPFOLD_BENCH_ROOT); nothing is downloaded or written under ~/.keepfold.
"""

import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench_search as bs  # noqa: E402

from keepfold import semantic  # noqa: E402
from keepfold.semantic import query_words as qw  # noqa: E402

if root := os.environ.get("KEEPFOLD_BENCH_ROOT"):
    bs.BENCH = Path(root)
TRAPS = bs.FIXTURE / "traps"
ILLA, UNDA = "ഇല്ല", "ഉണ്ട്"
ARMS = {"shipped": (), "illa-kept": (ILLA,), "unda-too": (ILLA, UNDA)}


def load(name: str) -> tuple[list[dict], list[dict]]:
    rows = [json.loads(x) for x in (TRAPS / name).read_text("utf-8").splitlines() if x.strip()]
    return [r for r in rows if r["type"] == "doc"], [r for r in rows if r["type"] == "q"]


@contextlib.contextmanager
def kept(words: tuple[str, ...]):
    """The keyword query keeps `words` (they leave the dropped list for this process only)."""
    old = qw._DROP
    qw._DROP = old - {qw._norm(w) for w in words}
    qw._tables.cache_clear()
    try:
        yield
    finally:
        qw._DROP = old
        qw._tables.cache_clear()


def ranked(idx, embed, name, q: str) -> list[str]:
    with bs.patched(name):
        return [h["id"] for h in semantic.recall(idx, q, embed, bs.LIMIT, near=True)]


def negation(idx, embed, name, qs, arm=()) -> list[dict]:
    out = []
    with kept(arm):
        for q in qs:
            got = ranked(idx, embed, name, q["q"])
            g, w = (
                got.index(q["gold"]) if q["gold"] in got else 99,
                got.index(q["wrong"]) if q["wrong"] in got else 99,
            )
            out.append(
                q | {"got": got[:3], "ok": g == 0, "wrong_first": w == 0, "wrong_above": w < g}
            )
    return out


def share(rows: list[dict], key: str) -> str:
    return f"{sum(r[key] for r in rows)}/{len(rows)}" if rows else "-"


def one_model(key: str) -> dict:
    name = bs.MODELS[key]["name"]
    res: dict = {"model": key}
    for set_name in ("negation", "crossperson"):
        docs, qs = load(f"{set_name}.jsonl")
        with tempfile.TemporaryDirectory(
            prefix="keepfold-traps-", ignore_cleanup_errors=True
        ) as tmp:
            idx = bs.make_vault(Path(tmp) / "vault", docs)
            embed = bs.embedder(key) if name else None
            if embed:
                semantic.vectors(idx, embed, len(embed(["x"])[0]))
            if set_name == "negation":
                res["negation"] = negation(idx, embed, name, qs)
                ml = [q for q in qs if q["lang"] == "ml"]
                res["illa"] = {a: negation(idx, embed, name, ml, w) for a, w in ARMS.items()}
            else:
                rows = []
                for q in qs:
                    got = ranked(idx, embed, name, q["q"])
                    rows.append(q | {"got": got[:3], "top": got[0] if got else None})
                res["cross"] = rows
            semantic.release()
    return res


def _negation_lines(neg: list[dict], illa: dict) -> list[str]:
    L = ["negation twin-correct / wrong_first / wrong_above:"]
    for lang in ("en", "hi", "ml", None):
        rows = [x for x in neg if lang in (None, x["lang"])]
        cells = " / ".join(share(rows, k) for k in ("ok", "wrong_first", "wrong_above"))
        L.append(f"- {lang or 'all'}: {cells}")
    for pol in ("pos", "neg"):
        rows = [x for x in neg if x["id"].endswith(pol)]
        L.append(f"- query asks the {pol} twin: {share(rows, 'ok')}")
    L.append("illa arms, Malayalam twin-correct (pos queries, neg queries):")
    for arm, rows in illa.items():
        p, n = ([x for x in rows if x["id"].endswith(s)] for s in ("pos", "neg"))
        L.append(f"- {arm}: {share(rows, 'ok')} ({share(p, 'ok')}, {share(n, 'ok')})")
    return L


def _cross_lines(cp: list[dict]) -> list[str]:
    L = []
    for present, label in ((True, "present right-person@1"), (False, "absent leak@1")):
        for lang in ("en", "hi", "ml", None):
            sub = [x for x in cp if x["present"] is present and lang in (None, x["lang"])]
            hit = [x["top"] == x["gold"] if present else x["top"] is not None for x in sub]
            if sub:
                L.append(f"- cross-person {label} {lang or 'all'}: {sum(hit)}/{len(sub)}")
    return L


def report(results: list[dict]) -> str:
    L = ["## L05 traps\n"]
    for r in results:
        L += [f"### {r['model']}\n", *_negation_lines(r["negation"], r["illa"])]
        L += [*_cross_lines(r["cross"]), ""]
    return "\n".join(L)


def illa_ni(key: str) -> list[str]:
    """Non-inferiority of keeping illa on the shipped bench: questions + held-out (nDCG@10) and the
    no-answer set (Empty), all and Malayalam, paired per question; a question counts better or
    worse if its score moves by more than 1e-9."""
    name = bs.MODELS[key]["name"]
    sets = [bs.load(f) for f in ("questions.jsonl", "heldout.jsonl", "negatives-5dec.jsonl")]
    with tempfile.TemporaryDirectory(prefix="keepfold-ni-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", bs.load("docs.jsonl"))
        embed = bs.embedder(key) if name else None
        if embed:
            semantic.vectors(idx, embed, len(embed(["x"])[0]))
        res = {}
        for arm in ("shipped", "illa-kept"):
            with kept(ARMS[arm]):
                res[arm] = [bs.run(idx, qs, embed, name=name) for qs in sets]
        semantic.release()
    return [
        line
        for lang in (None, "ml")
        for line in _paired(key, lang, sets, res["shipped"], res["illa-kept"])
    ]


def _paired(key: str, lang: str | None, sets: list, a_runs: list, b_runs: list) -> list[str]:
    out = []
    for qs, a, b, metric, label in zip(
        sets, a_runs, b_runs, ("nDCG@10", "nDCG@10", "Empty"),
        ("questions", "heldout", "no-answer"),
        strict=True,
    ):  # fmt: skip
        want = metric == "Empty"  # a no-answer question has an empty `rel`
        sel = [i for i, q in enumerate(qs) if lang in (None, q["lang"]) and (not q["rel"]) == want]
        x = [bs.scores(a[i]["got"], qs[i]["rel"])[metric] for i in sel]
        y = [bs.scores(b[i]["got"], qs[i]["rel"])[metric] for i in sel]
        d = [v - u for u, v in zip(x, y, strict=True)]
        out.append(
            f"- {key} {lang or 'all'} {label} {metric}: shipped {sum(x) / len(x):.4f}, "
            f"illa-kept {sum(y) / len(y):.4f} (n={len(x)}, better "
            f"{sum(v > 1e-9 for v in d)}, worse {sum(v < -1e-9 for v in d)})"
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--json")
    ap.add_argument(
        "--illa-ni", action="store_true", help="the shipped-bench non-inferiority of keeping illa"
    )
    a = ap.parse_args()
    if a.illa_ni:
        print("\n".join(x for k in a.models.split(",") for x in illa_ni(k)))
        return
    results = [one_model(k) for k in a.models.split(",")]
    print(report(results))
    if a.json:
        Path(a.json).write_text(
            json.dumps(results, ensure_ascii=False, indent=1), "utf-8", newline="\n"
        )


if __name__ == "__main__":
    main()
