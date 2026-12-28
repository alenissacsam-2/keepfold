# X2.4 / L01: soft-OR, z-score, a PPR lane and a 4-arm RRF (pre-registration)

Written 28 Dec 2026, before any score of an arm was read. Branch `lead/lw1fuse` (from `lead/int13`
`fe51e156`). Source row: X2.4 of the 1.0 ideas plan (`IDEAS-MASTER.md` section 4; EXPERIMENTS-1.0
Wave E1 has no row of its own). The MMR part of X2.4 already failed in E-PACK and is not rerun.
Method: the E1.1 and E1.2 pre-registrations (`E1-1-CONFORMAL.md`, `E1-2-HEAT.md`) and its harness
`scripts/bench_e1.py`.

## Source bar, verbatim

> fusion: paired interval not above 0 on one model, or any slice down over 0.01. Query shape:
> short-query slice (3 words or fewer) under +0.02. PPR: under +3 points on S18 (96 questions) or
> any paraphrase loss over 0.02. MMR plus PPR: MRR under +0.02 or over 20 ms added p95. Use-count,
> MMR, retrieval pack: under +1 point hit@5 on the 40 probes. RRF: recall@5 under +2 points or any
> class falling

In scope here (ledger L01): the fusion line (soft-OR, z-score), the PPR line and the RRF line. Out of
scope: query-shape weights, MMR, use-count, retrieval pack (not in the ledger row).

## "The 116-question bench"

`questions.jsonl` is now 692 questions (the 116 the 0.8.0 settings were tuned on, plus later
languages, README of the fixture); with `heldout.jsonl` (220) and `negatives-5dec.jsonl` (170) it is
the bench every E1 experiment used. This experiment uses the same files and split as E1.1/E1.2
(SHA-256 below). Unchanged hashes from E1.1:

| File | SHA-256 |
|---|---|
| docs.jsonl | `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee` |
| questions.jsonl | `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec` |
| heldout.jsonl | `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80` |
| negatives-5dec.jsonl | `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e` |

Training = even-numbered `questions.jsonl` ids (the only data any grid or pick reads). Judge = odd
ids plus `heldout.jsonl`, read once. No-answer = judge zero-hit questions plus the negatives. Models:
Fast `bge-small`, Best `gemma2`; fusion `weighted`, `near` True, limit 10, hops 1, as
`bench_search.run`. `rank.RANK_K` is raised to 2000 for every arm including A, so each arm scores the
whole vault (the doubling guard of `_score_candidates` assumes the weighted sum's bound).
Bootstrap: paired, 10,000 draws, seed 0 (`bench_compare.compare`).

## Arms (switch `semantic/fuse_arms.ARM`, default None; the bench sets it in process)

Let c, k, p be a page's cosine (after the floor), BM25 (scaled to the best hit) and phonetic score,
each 0 when the page is not in that arm; w_cos, w_kw, w_ph as `_fused_scores` today (0.7, 0.3, 0.18).
A is today's weighted sum w_cos c + w_kw k + w_ph p. Every arm only replaces that sum; the page
weights, floors, own-page boost and hit slots stay. A page with no vector yet keeps today's score.

- **S, soft-OR**: 1 - (1 - w_cos c)(1 - w_kw k)(1 - w_ph p).
- **Z, z-score**: per arm, z = (x - mean) / std over the arm's kept pages (a page not in the arm takes
  the z of 0; std 0 counts as 1); score = sum of w_arm z; shifted to positive: minus the minimum over
  the candidates plus 1e-3.
- **P(w), PPR lane**: A's score plus w x ppr, with ppr the personalised PageRank (restart 0.15, 20
  power iterations, over the pages within 2 edges of the seeds, at most 2,000 nodes, edges of
  `links._neighbours` to pages the index has) restarted at the 5 best pages of A's score in
  proportion to score, scaled to its maximum 1. w in {0.05, 0.1, 0.2, 0.4}, picked on training.
- **R, RRF 4-arm with a position-aware blend**: RRF (k = 60) over four ranked lists: cosine, keyword,
  phonetic and the PPR lane's (as P); the final score = a(r) x RRF/max(RRF) + (1 - a(r)) x A/max(A)
  with r the page's 0-based position in the RRF order and a = 0.75 for r < 3, 0.60 for r < 10, else
  0.40 (QMD's blend).

Picks on the training table only: P's w = highest nDCG@10 (ties: smaller w). S, Z and R have no
grid. All four arms are then read on the judge questions in the one pass.

## Kill bars (the source bar, made exact)

Every line, on BOTH models. Per arm:

**Fusion arms S, Z and P**
1. nDCG@10 gain over A on the judge questions: paired 95% lower bound > 0 (the source: "interval not
   above 0 on one model" kills).
2. No slice down over 0.01: the point difference of nDCG@10 >= -0.01 on every slice of
   `bench_e1._slice_lines` (all, retrieval, path, latin, non-latin), every language with 10 or more
   judge questions and every question type with 10 or more judge questions.
3. Per-language guard (lead): every slice of line 2 has its 95% lower bound >= -0.005.
4. False-present (no-answer questions answered with a hit) not above A's.

**P additionally**: R@5 gain >= +0.03 (the source's "+3 points on S18"; S18 is a MemLife stratum, not
run here; the bench vault's graph has degree at most 1, see the E1.2 note, so the lane can hardly
show: a fail is "no gain on this graph", stated as such). The paraphrase line (loss over 0.02) is
covered by line 2's stricter 0.01.

**R**: R@5 gain >= +0.02 (point), and no class falling: every question-type slice with 10 or more
judge questions has nDCG@10 point difference >= 0; plus lines 3 and 4 above.

An arm ships only if every line of its bar passes on both models. A PASS arm is built in behind its
flag and becomes the default only if every line passes; a FAIL arm's product code (fuse_arms.py and
its two hook lines in rank.py and the can_prune/RANK_K bits) is removed, the commit hash kept in the
results, the script kept.

## Likeliest failure and the smallest test

Page weights and the 0.62/0.66 floors were fitted for the weighted sum; any other combiner moves the
scale at the floor, so a small gain on one slice is paid on another, and slice lines 2 and 3 fail.
The sparse graph (degree at most 1) leaves the PPR lane nothing to do beyond the existing 0.5 decay.
The smallest test: the training table (R@5, nDCG@10 and "moved") of S and Z against A.

## Expected (estimated, before any score)

All four fail: S and Z within +-0.005 nDCG@10 with a slice below -0.005; P gain under 0.03; R below
+0.02 R@5 or a falling type.
