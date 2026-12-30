"""X2.6 arms Z (Chinese common-word list) and AL (abbreviation aliases), bm25 (prereg/X2.6.md).

    uv run python scripts/bench_x26_guard.py [--n 10000]

Both arms are monkeypatches of the query side: Z cuts a Han run at listed words before its
bigrams (`han_terms`); AL appends an abbreviation's expansions to the query (now shipped as
`alias_table.ABBREVIATIONS`, switched off for the base arm). Per-question
nDCG@10 through `semantic.recall` over the 692 bench questions, paired bootstrap per slice.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_compare as bc
import bench_search as bs

from keepfold import alias_table
from keepfold.semantic import query_words, weak_check

Z1 = "的 了 吗 呢 吧 啊".split()
Z2 = Z1 + "是 在 和 与 及 或 把 被 让 给 对 为".split()
Z3 = Z2 + (
    "一个 什么 怎么 如何 可以 这个 那个 我们 你们 他们 因为 所以 但是 如果 还是 没有 自己".split()
)
GRID = {"Z1": Z1, "Z2": Z2, "Z3": Z3}
AL = alias_table.ABBREVIATIONS
ABBR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "loanword" / "abbr.jsonl"


def expanded(q: str) -> str:
    extra = [alias_table._expansion(w, q) for w in re.findall(r"\w+", q.lower()) if w in AL]
    return " ".join([q, *extra])


def cutter(words: list[str], orig):
    pat = re.compile("|".join(sorted(map(re.escape, words), key=len, reverse=True)))

    def han_terms(word: str, phrase: bool = False) -> list[str]:
        segs = [s for s in pat.split(word) if s]
        return [t for s in segs for t in orig(s, phrase)] if segs else orig(word, phrase)

    return han_terms


EMBED = {"fn": None, "name": None}


def ndcg(idx, qs: list[dict], rewrite=None) -> dict[str, float]:
    got = bs.run(
        idx,
        [q | {"q": rewrite(q["q"])} if rewrite else q for q in qs],
        EMBED["fn"],
        name=EMBED["name"],
    )
    return {
        r["id"]: bs.scores(r["got"], q["rel"])["nDCG@10"]
        for r, q in zip(got, qs, strict=True)
        if q["rel"]
    }


def verdict(base, arm, qs, n, only_en=False) -> list[tuple]:
    """(slice, base mean, arm mean, delta, lo, hi) per slice, sorted by lo."""
    groups: dict[str, list[str]] = {}
    for q in qs:
        if q["id"] in base:
            for g in bs.slices(q):
                groups.setdefault(g, []).append(q["id"])
    en = {q["id"] for q in qs if q["lang"] == "en"}
    out = []
    for g, ids in groups.items():
        if only_en and not en & set(ids):
            continue
        c = bc.compare({i: base[i] for i in ids}, {i: arm[i] for i in ids}, n, 0)
        out.append((g, c["old"], c["new"], c["delta"], c["lo"], c["hi"], c["n"]))
    return sorted(out, key=lambda r: r[4])


def show(title: str, rows: list[tuple], k: int = 6) -> None:
    print(f"\n{title} (worst {k} slices by lower bound)")
    for g, o, a, d, lo, hi, n in rows[:k]:
        print(f"  {g:36s} n={n:3d} {o:.4f} -> {a:.4f} d={d:+.4f} [{lo:+.4f}, {hi:+.4f}]")
    bad = [r for r in rows if r[4] < -0.005]
    print(
        f"  slices with LB < -0.005: {len(bad)} of {len(rows)}; point < -0.01: "
        f"{sum(r[3] < -0.01 for r in rows)}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10_000)
    ap.add_argument("--model", default="bm25", help="bm25 or a bench model key: only AL runs")
    a = ap.parse_args()
    alias_table.ABBREVIATIONS_ON = False  # the base arm; arm AL appends them itself
    qs = bs.load("questions.jsonl")
    docs = bs.load("docs.jsonl")
    with tempfile.TemporaryDirectory(prefix="keepfold-x26-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        if a.model != "bm25":
            EMBED["name"] = bs.MODELS[a.model]["name"]
            EMBED["fn"] = bs.embedder(a.model)
            bs.semantic.vectors(idx, EMBED["fn"], len(EMBED["fn"](["x"])[0]))
        base = ndcg(idx, qs)
        # --- AL first-arm line: the 10-question slice
        ab = [__import__("json").loads(x) for x in ABBR.read_text("utf-8").splitlines() if x]
        ab = [q | {"rel": q["rel"]} for q in ab]
        b10, a10 = ndcg(idx, ab), ndcg(idx, ab, expanded)
        import statistics

        c = bc.compare(b10, a10, a.n, 0)
        print(
            f"AL abbr10 nDCG@10 {c['old']:.4f} -> {c['new']:.4f} d={c['delta']:+.4f} "
            f"[{c['lo']:+.4f}, {c['hi']:+.4f}] w/l/t {c['wins']}/{c['losses']}/{c['ties']}"
        )
        for q in ab:
            print(f"   {q['id']} {q['q']!r}: {b10[q['id']]:.3f} -> {a10[q['id']]:.3f}")
        _ = statistics
        arm = ndcg(idx, qs, expanded)
        show("AL English-bearing slices", verdict(base, arm, qs, a.n, only_en=True))
        if a.model != "bm25":
            return
        # --- Z: fit on even zh ids
        zh_even = [q for q in qs if q["lang"] == "zh" and int(q["id"].rsplit("-", 1)[1]) % 2 == 0]
        orig = query_words.han_terms
        res = {}
        for name, words in GRID.items():
            query_words.han_terms = cutter(words, orig)
            res[name] = ndcg(idx, qs)
        query_words.han_terms = orig
        for name, sc in res.items():
            m = [sc[q["id"]] for q in zh_even if q["id"] in sc]
            print(
                f"Z fit {name}: even zh mean {sum(m) / len(m):.4f} (n={len(m)}); "
                f"base {sum(base[q['id']] for q in zh_even if q['id'] in base) / len(m):.4f}"
            )
        for name, sc in res.items():
            show(f"Z {name} all slices", verdict(base, sc, qs, a.n))
            zh = [r for r in verdict(base, sc, qs, a.n) if r[0] == "lang zh"][0]
            print(f"  lang zh: d={zh[3]:+.4f} [{zh[4]:+.4f}, {zh[5]:+.4f}]")
    _ = weak_check


if __name__ == "__main__":
    main()
