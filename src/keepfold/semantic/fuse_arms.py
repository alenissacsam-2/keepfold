"""X2.4 experiment arms for `recall`'s fusion (soft-OR, z-score, a PPR lane, a 4-arm RRF).

Off (`ARM` None) it is never called. Pre-registered in docs/benchmarks/prereg/X2-4-FUSE.md."""

from __future__ import annotations

import statistics

from . import fusion_table, links

ARM: str | None = None  # None, "softor", "zscore", "ppr" or "rrf4"
W_PPR = 0.1
PPR_SEEDS, PPR_ITERS, PPR_RESTART, PPR_NODES = 5, 20, 0.15, 2000


def fuse(scoring, arms, base: dict[str, float]) -> dict[str, float]:
    """`base` (the weighted sum, page -> score) recombined by the active arm."""
    cos, kw, ph = arms
    w = (scoring.w_cos, scoring.w_kw, scoring.w_ph)
    skip = scoring.unread  # a page with no vector yet keeps today's score
    if ARM == "softor":
        out = {}
        for i in base:
            miss = 1.0
            for wa, arm in zip(w, (cos, kw, ph), strict=True):
                miss *= 1.0 - wa * arm.get(i, 0.0)
            out[i] = base[i] if i in skip else 1.0 - miss
        return out
    if ARM == "zscore":
        return _zscore(base, (cos, kw, ph), w, skip)
    lane = _ppr(scoring, base)
    if ARM == "ppr":
        out = {i: s + W_PPR * lane.get(i, 0.0) for i, s in base.items()}
        out.update({i: W_PPR * v for i, v in lane.items() if i not in base and i in scoring.shown})
        return out
    return _rrf4(base, (cos, kw, ph, lane), skip)


def _zscore(base, arms, w, skip) -> dict[str, float]:
    stats = []
    for arm in arms:
        vals = [float(v) for v in arm.values()]
        mean = statistics.fmean(vals) if vals else 0.0
        std = statistics.pstdev(vals) if len(vals) > 1 else 0.0
        stats.append((mean, std or 1.0))
    raw = {
        i: sum(
            wa * (arm.get(i, 0.0) - m) / sd for wa, arm, (m, sd) in zip(w, arms, stats, strict=True)
        )
        for i in base
    }
    low = min((s for i, s in raw.items() if i not in skip), default=0.0)
    return {i: base[i] if i in skip else s - low + 1e-3 for i, s in raw.items()}


def _rrf4(base, lists, skip) -> dict[str, float]:
    rrf = dict.fromkeys(base, 0.0)
    for d in lists:
        for r, i in enumerate(sorted(d, key=lambda i: (-d[i], i))):
            if i in rrf:
                rrf[i] += 1 / (fusion_table.RRF_K + r + 1)
    top_rrf, top_base = (
        max(rrf.values(), default=0.0) or 1.0,
        max(base.values(), default=0.0) or 1.0,
    )
    out = {}
    for r, i in enumerate(sorted(rrf, key=lambda i: (-rrf[i], i))):
        a = 0.75 if r < 3 else 0.6 if r < 10 else 0.4
        out[i] = base[i] if i in skip else a * rrf[i] / top_rrf + (1 - a) * base[i] / top_base
    return out


def _ppr(scoring, base: dict[str, float]) -> dict[str, float]:
    """Personalised PageRank from the best pages of `base`, scaled to its maximum 1."""
    index = scoring.index
    seeds = sorted(base, key=lambda i: (-base[i], i))[:PPR_SEEDS]
    total = sum(base[i] for i in seeds) or 1.0
    restart = {i: base[i] / total for i in seeds}
    adj: dict[str, list[str]] = {}
    frontier = list(seeds)
    for _ in range(2):
        nxt = []
        for f in frontier:
            if f in adj or len(adj) >= PPR_NODES:
                continue
            adj[f] = [n for n, _typ in links._neighbours(index, f) if n in index._notes]
            nxt.extend(adj[f])
        frontier = nxt
    for f in frontier:
        adj.setdefault(f, [])
    mass = dict(restart)
    for _ in range(PPR_ITERS):
        step = {i: PPR_RESTART * m for i, m in restart.items()}
        for i, m in mass.items():
            out = adj.get(i) or []
            if out:
                share = (1 - PPR_RESTART) * m / len(out)
                for n in out:
                    step[n] = step.get(n, 0.0) + share
            else:  # a dead end returns its mass to the seeds
                for s, r in restart.items():
                    step[s] = step.get(s, 0.0) + (1 - PPR_RESTART) * m * r
        mass = step
    top = max(mass.values(), default=0.0) or 1.0
    return {i: m / top for i, m in mass.items() if i in base or i in index._notes}
