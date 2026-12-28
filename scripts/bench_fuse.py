"""X2.4 / L01 on the bench: soft-OR, z-score, a PPR lane and a 4-arm RRF against the weighted sum.

    uv run python scripts/bench_fuse.py [--models bge-small,gemma2] [--n 10000]

Pre-registered in docs/benchmarks/prereg/X2-4-FUSE.md. Needs `semantic/fuse_arms.py` (commit
0ef6da95; removed after the X2.4 result, see docs/benchmarks/ideas-1.0.md); without it the script
stops. Each model runs in a child process (as bench_e1.py): training (even ids) picks the PPR
weight, then A and all four arms run once on the judge questions (odd ids + heldout) and the
no-answer set."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_compare as bc
import bench_e1 as be
import bench_search as bs

PPR_WS = (0.05, 0.1, 0.2, 0.4)
ARMS = {"S": "softor", "Z": "zscore", "R": "rrf4"}  # P(w) is added per w
MIN_N, LB_GUARD, POINT_GUARD, R5_P, R5_R = 10, -0.005, -0.01, 0.03, 0.02


@contextlib.contextmanager
def arm(name: str | None, w: float | None = None):
    """fuse_arms.ARM (None: today's weighted sum) with every page a candidate, in this process."""
    from keepfold.semantic import fuse_arms, rank

    old = fuse_arms.ARM, fuse_arms.W_PPR, rank.RANK_K
    fuse_arms.ARM, rank.RANK_K = name, 2000
    if w is not None:
        fuse_arms.W_PPR = w
    try:
        yield
    finally:
        fuse_arms.ARM, fuse_arms.W_PPR, rank.RANK_K = old


def child(key: str, limit: int = 0) -> dict:
    import numpy as np

    from keepfold import semantic

    docs = bs.load("docs.jsonl")
    train, judge, negs = be.question_sets(limit)
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-fuse-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        raw, memo = bs.embedder(key), {}

        def embed(texts):
            if len(texts) != 1:
                return raw(texts)
            return memo.setdefault(texts[0], np.asarray(raw(texts)))

        semantic.vectors(idx, embed, len(embed(["x"])[0]))
        ctxs = {"A": partial(arm, None)}
        ctxs |= {lab: partial(arm, a) for lab, a in ARMS.items()}
        ctxs |= {f"P({w:g})": partial(arm, "ppr", w) for w in PPR_WS}
        train_got = {lab: be.got_of(idx, embed, name, train, ctx) for lab, ctx in ctxs.items()}
        table = {lab: be.train_stats(g, train) for lab, g in train_got.items()}
        moved = {
            lab: sum(g[q["id"]] != train_got["A"][q["id"]] for q in train)
            for lab, g in train_got.items()
        }
        ps = [f"P({w:g})" for w in PPR_WS]
        best_p = max(ps, key=lambda lab: (round(table[lab]["nDCG@10"], 12), -float(lab[2:-1])))
        sets = ["A", "S", "Z", "R", best_p]
        judged = {
            lab: {
                "judge": be.got_of(idx, embed, name, judge, ctxs[lab]),
                "negs": be.got_of(idx, embed, name, negs, ctxs[lab]),
            }
            for lab in sets
        }
        semantic.release()
    return {"model": key, "train": table, "moved": moved, "best_p": best_p, "judge": judged}


# ---- the parent ------------------------------------------------------------------------------


def slice_defs(judge: list[dict]) -> dict[str, callable]:
    """label -> predicate: the pools of bench_e1, then each language and type with >= MIN_N
    judge questions that have a `rel`."""
    P = be.PATH
    pools = {
        "all": lambda q: True,
        "retrieval": lambda q: q["type"] not in P,
        "path": lambda q: q["type"] in P,
        "latin": lambda q: q["script"] == "latin",
        "non-latin": lambda q: q["script"] != "latin",
    }
    rel = [q for q in judge if q["rel"]]
    for field in ("lang", "type"):
        for v in sorted({q[field] for q in rel}):
            if sum(q[field] == v for q in rel) >= MIN_N:
                pools[f"{field}={v}"] = lambda q, f=field, v=v: q[f] == v
    return pools


def arm_lines(
    res: dict, lab: str, judge: list[dict], negs: list[dict], n: int
) -> tuple[list[str], bool]:
    ja, jb = res["judge"]["A"]["judge"], res["judge"][lab]["judge"]
    old, new = be.per_q(ja, judge, "nDCG@10"), be.per_q(jb, judge, "nDCG@10")
    r5 = bc.compare(be.per_q(ja, judge, "R@5"), be.per_q(jb, judge, "R@5"), n, 0)
    nd = bc.compare(old, new, n, 0)
    out = [f"### {res['model']}: {lab}", "", f"R@5 {be.fmt(r5)}", f"nDCG@10 {be.fmt(nd)}", ""]
    by = {q["id"]: q for q in judge}
    ok = []
    fusion_arm = lab[0] in "SZP"
    if fusion_arm:
        ok.append(be.verdict(out, nd["lo"] > 0, "1 nDCG@10 gain, 95% lower bound > 0"))
    if lab[0] == "P":
        ok.append(be.verdict(out, r5["delta"] >= R5_P, f"P R@5 gain >= {R5_P}"))
    if lab == "R":
        ok.append(be.verdict(out, r5["delta"] >= R5_R, f"R R@5 gain >= {R5_R}"))
    bad_point, bad_lb, bad_fall = [], [], []
    for sl, f in slice_defs(judge).items():
        ids = [i for i in old if f(by[i])]
        c = bc.compare({i: old[i] for i in ids}, {i: new[i] for i in ids}, n, 0)
        out.append(f"  - slice {sl} (n={c['n']}): {be.fmt(c)}")
        if c["delta"] < POINT_GUARD:
            bad_point.append(sl)
        if c["lo"] < LB_GUARD:
            bad_lb.append(sl)
        if sl.startswith("type=") and c["delta"] < 0:
            bad_fall.append(sl)
    out.append("")
    ok.append(be.verdict(out, not bad_point, f"2 no slice down over 0.01 (failing: {bad_point})"))
    ok.append(be.verdict(out, not bad_lb, f"3 every slice LB >= -0.005 (failing: {bad_lb})"))
    if lab == "R":
        ok.append(be.verdict(out, not bad_fall, f"R no class falling (falling: {bad_fall})"))
    ok.append(be._absent_line(res, lab, judge, negs, out))
    return out, all(ok)


def report(results: list[dict], n: int, limit: int = 0) -> str:
    _, judge, negs = be.question_sets(limit)
    out = ["## X2.4: training and judge, 10,000-draw paired bootstrap seed 0", ""]
    verdict: dict[str, dict[str, bool]] = {}
    for res in results:
        out += [
            f"### {res['model']} training (even ids)",
            "",
            "| arm | R@5 | nDCG@10 | zero-hit answered | moved |",
            "|---|---|---|---|---|",
        ]
        out += [
            f"| {lab} | {s['R@5']:.4f} | {s['nDCG@10']:.4f} | {s['false_present']} "
            f"| {res['moved'][lab]} |"
            for lab, s in res["train"].items()
        ]
        out.append("")
        for lab in res["judge"]:
            if lab == "A":
                continue
            lines, ok = arm_lines(res, lab, judge, negs, n)
            out += lines + [""]
            verdict.setdefault(lab[0], {})[res["model"]] = ok
    for a, per_model in verdict.items():
        out.append(f"Verdict arm {a}: {'PASS' if all(per_model.values()) else 'FAIL'} {per_model}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--models", default="bge-small,gemma2")
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--one", help=argparse.SUPPRESS)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--from-json", type=Path)
    a = ap.parse_args()
    if a.one:
        print(json.dumps(child(a.one, a.limit)))
        return
    sys.stdout.reconfigure(encoding="utf-8")
    if a.from_json:
        print(report(json.loads(a.from_json.read_text("utf-8")), a.n, a.limit))
        return
    results = []
    with tempfile.TemporaryDirectory(prefix="keepfold-fuse-home-") as home:
        env = os.environ | {
            "HOME": home,
            "USERPROFILE": home,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_OFFLINE": "1",
            "HF_HOME": str(bs.BENCH / "hf"),
            "PYTHONIOENCODING": "utf-8",
        }
        for key in a.models.split(","):
            p = subprocess.run(
                [sys.executable, __file__, "--one", key, "--limit", str(a.limit)],
                env=env,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            if p.returncode:
                raise SystemExit(f"{key}: failed (exit {p.returncode})")
            results.append(json.loads(p.stdout.strip().splitlines()[-1]))
            if a.json:
                a.json.write_text(json.dumps(results), encoding="utf-8")
    print(report(results, a.n, a.limit))


if __name__ == "__main__":
    main()
