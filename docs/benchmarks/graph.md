# R60 graph layer: bench results (G3, partial)

The graph layer is entity bridges in recall's linked slots (`graph.py`, `semantic._rank`). This page holds what G3 measured before the owner stopped all benchmarks on 11 Dec 2026. Raw files are under `.bench/results/r60/g3/` (git-ignored). The rest is listed at the end as owed.

Load note: every timing below ran while other builders and the owner's PC held the CPU near 100%. Treat timings as upper bounds. Quiet-box reruns are owed.

Setup: the graph runs use the default constants of main at e3d55f08 (`ENTITY_W` 0.5, `ENTITY_SLOTS` "compete", `DF_CAP` 50). The base runs are the 9 Dec baseline (`.bench/results/r60/base-v2.jsonl`), made before G2 and before R58 T2. The only strata that moved are S2, S17 and S18, which is what a graph change should touch, but a control run at the same commit with `--no-graph` is owed to rule out drift from R58 T2.

## S18 multi-hop, data v2, bm25, 5 runs, 1 ingest

Command: `uv run python scripts/r60_ablate.py --tag graph -- --system keepfold --split dev --data-version 2 --runs 5 --ingests 1 --model bm25 --out .bench/results/r60/g3/graph-v2.jsonl`. Report: `.bench/results/r60/g3/report-v2/report.md`.

| form | base | graph |
|---|---|---|
| en | 62.5 | 81.2 |
| hi-deva | 81.2 | 81.2 |
| hi-roman | 87.5 | 93.8 |
| ml-mlym | 75.0 | 93.8 |
| ml-roman | 50.0 | 75.0 |
| zh-hani | 62.5 | 62.5 |
| all (n=96) | 69.8 | 81.2 |

Paired bootstrap, graph minus base (2000 resamples, seed 0):

| stratum | difference (points) | 95% interval |
|---|---|---|
| S18 multi-hop | +11.5 | +5.2 to +17.7 |
| S17 cue-trigger | +5.8 | +1.7 to +10.8 |
| S2 time and as-of | +1.7 | 0.0 to +4.2 |
| every other stratum | 0.0 | 0.0 to 0.0 |

Bars on v2: (a) holds, the low end is +5.2. (b) holds, no form lost a question. (c) holds, no stratum is below 0. (d) needs v3, not run.

## LongMemEval guard, bm25, multi-session (133 questions)

Command: `uv run python scripts/r60_ablate.py --tag lme-graph --script scripts/bench_longmemeval.py -- --data .bench/longmemeval/longmemeval_s_cleaned.json --models bm25 --types multi-session`. The control adds `--no-graph`. Files: `lme-graph-bm25-multi.*` and `lme-off-bm25-multi.*`. Both ran at commit e3d55f08, two at a time.

| surface | R_all@10 off | R_all@10 graph | nDCG@10 off | nDCG@10 graph |
|---|---|---|---|---|
| search | 0.818 | 0.868 | 0.871 | 0.883 |
| recall | 0.777 | 0.835 | 0.852 | 0.865 |

The guard holds: no drop, and R_all@10 is up 5.0 and 5.8 points. `scripts/lme_official.py` was not run on these files.

## Scale, 10k pages with names (one run, loaded box)

The plain scale vault has about 2 keys a page and the rich one about 1, under the plan's 5. `bench_scale.py` gets `--graph` (fill the keys on the background thread after the build, then time prime with the entity step on and off, and `graph.neighbours` for 8 seeds) and `--names` (6 capitalised two-word names a page, Zipf over 4,000). With `--names` a page has 14.3 keys on average.

Command: `uv run python scripts/bench_scale.py baseline --pages 10000 --graph --names --tmp <temp dir>`. Raw: `scale-10k-names.log`.

| measure | result | budget |
|---|---|---|
| keys per page | 14.3 (142,952 rows, 10,005 of 10,011 pages) | at least 5 |
| background fill of 10k pages | 48.3 s | 50k within 5 min: not yet measured |
| index.db size | 39.1 MB to 45.4 MB, +16.0% | at most +15% at 50k, else `MAX_KEYS` |
| `graph.neighbours`, 8 seeds | p50 1.9 ms, p95 4.1 ms | at most 3 ms at 10k: not shown, noise from load |
| prime p50 with graph off / on / on again | 128 / 151 / 131 ms | at most +3% |
| prime p95 with graph off / on / on again | 387 / 332 / 290 ms | at most +3% |
| find p95 | 57.1 ms | unchanged (hops 0) |

The prime numbers move more between two identical runs than between off and on. They prove nothing either way. The index.db growth is a real signal: it is over the 15% line at 10k, so `MAX_KEYS` is the likely fix at 50k if it holds there.

## Rank dumps

`docs/benchmarks/ranks/fake.jsonl` and `bm25.jsonl` are regenerated with `uv run python scripts/bench_search.py --models fake --modes weighted --paths --dump docs/benchmarks/ranks/fake.jsonl` (and `bm25`). Three runs of each are byte-identical. Two causes of the old drift: a threaded BLAS (now pinned to 1 thread inside the script for `--dump`) and the name graph and chunk vectors filling on their threads while the first queries ranked (the bench now fills both inline).

## Owed

See the G3 report's list. In short: S18 on v3, the four ablations, the control run, `bench_scale` 50k with names and reopen, the section 3 latency rows on a quiet box, `lme_official.py`, and the 5-run promotion gate if an ablation wins.
