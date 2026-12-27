"""Which recall candidates Related keeps, and in what order, when they do not all fit.

`caps` is the shipped rule: the first PRIME_RECALLS ranked hits, in rank order. `mmr` and `dpp`
take the whole ranked pool (PRIME_POOL) and reorder it so that the lines that fit differ from each
other: greedy maximal marginal relevance, or a greedy log-det DPP over the same similarity. The
similarity is TF-IDF cosine over each page's title, summary and start of body: no model, so the
order is deterministic and the same with or without an embedder.

`MODE` and `LAMBDA` are the bench's switches (scripts/bench_pack.py); the default is `caps`.
"""

from __future__ import annotations

import math
import re
from collections import Counter

MODE = "caps"  # "caps" | "mmr" | "dpp"
LAMBDA = 0.7  # MMR: weight of relevance against redundancy
_WORD = re.compile(r"\w+")
_BODY_CHARS = 400  # the start of a page's body is enough to say what it is about


def _vectors(texts: list[str]) -> list[dict[str, float]]:
    """Unit-length TF-IDF vectors, one per text (sublinear tf, smoothed idf)."""
    counts = [Counter(_WORD.findall(t.lower())) for t in texts]
    n = len(texts)
    df = Counter(w for c in counts for w in c)
    out = []
    for c in counts:
        v = {w: (1 + math.log(f)) * (math.log((1 + n) / (1 + df[w])) + 1) for w, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        out.append({w: x / norm for w, x in v.items()})
    return out


def similarity(texts: list[str]) -> list[list[float]]:
    """The cosine similarity matrix of `texts` (diagonal 1, or 0 for an empty text)."""
    vecs = _vectors(texts)

    def cos(a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(w, 0.0) for w, x in a.items())

    return [[cos(a, b) for b in vecs] for a in vecs]


def mmr(rel: list[float], sim: list[list[float]], lam: float) -> list[int]:
    """Greedy order over all candidates: each step takes the one with the best
    `lam * rel - (1 - lam) * max similarity to those already taken`."""
    left, out = list(range(len(rel))), []
    while left:

        def score(i: int) -> float:
            return lam * rel[i] - (1 - lam) * max((sim[i][j] for j in out), default=0.0)

        best = max(left, key=lambda i: (score(i), -i))
        out.append(best)
        left.remove(best)
    return out


def dpp(rel: list[float], sim: list[list[float]]) -> list[int]:
    """Greedy MAP order of a DPP with kernel L_ij = q_i q_j sim_ij, q = rel (Chen et al. 2018).
    Candidates whose gain falls to zero (near-duplicates of those taken) come last,
    in input order."""
    n = len(rel)
    q = [max(r, 1e-6) for r in rel]
    gain = [q[i] * q[i] for i in range(n)]  # d_i^2: the det gain of adding i now
    proj: list[list[float]] = [[] for _ in range(n)]  # c_i: the Cholesky row built so far
    out: list[int] = []
    while True:
        open_ = [i for i in range(n) if i not in out and gain[i] > 1e-12]
        if not open_:
            break
        best = max(open_, key=lambda i: (gain[i], -i))
        out.append(best)
        root = math.sqrt(gain[best])
        for i in range(n):
            if i in out:
                continue
            kernel = q[best] * q[i] * sim[best][i]
            e = (kernel - sum(a * b for a, b in zip(proj[best], proj[i], strict=True))) / root
            proj[i].append(e)
            gain[i] -= e * e
    return out + [i for i in range(n) if i not in out]


def order(ids: list[str], texts: list[str]) -> list[str]:
    """`ids` (in rank order, `texts` the same length) reordered by the MODE switch."""
    if MODE == "caps" or len(ids) < 2:
        return ids
    rel = [1 - i / len(ids) for i in range(len(ids))]  # rank 0 is the most relevant
    sim = similarity(texts)
    idx = mmr(rel, sim, LAMBDA) if MODE == "mmr" else dpp(rel, sim)
    return [ids[i] for i in idx]


def text_of(note: dict) -> str:
    """The text the similarity reads for a page note."""
    summary = note.get("fields", {}).get("summary") or ""
    return f"{note.get('title', '')} {summary} {(note.get('body') or '')[:_BODY_CHARS]}"
