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

## Control run and the four ablations, data v2, bm25, 5 runs, 1 ingest (12 Dec 2026)

Each run changes one constant through `scripts/r60_ablate.py --tag <tag> --set <name>=<value>` (same memlife arguments as above). The runs come from one commit on the same day, while builders loaded the box; accuracy does not depend on load. Report: `.bench/results/r60/g3/report-ablate-v2/report.md` (`uv run python -m memlife.report <the six files> --data memlife/data/v2/dev --out ...`).

| run | what changed | S2 | S17 | S18 |
|---|---|---|---|---|
| off (control) | `semantic._entities` returns none: no bridges | 20.8 | 10.0 | 69.8 |
| caseless | `graph.CASELESS_WORDS` True | 22.5 | 15.8 | 81.2 |
| w1 | `semantic.ENTITY_W` 1.0 (default 0.5) | 22.5 | 15.8 | 80.2 |
| dfcap | `graph.DF_CAP` 20 (default 50) | 20.8 | 14.2 | 83.3 |
| reserved | `semantic.ENTITY_SLOTS` "reserved" (default "compete") | 20.8 | 11.7 | 78.1 |

Every other stratum is equal across the five runs. S10 reads 83.3 in all of them against 74.0 in the older graph run above; that is a change to S10 between the two days that has nothing to do with the graph, and it moves every run alike.

- **The control rules out drift.** At the same commit with no bridges, S2, S17 and S18 fall back to the 9 Dec base numbers exactly. The graph gain above is the graph's.
- **caseless** equals the older graph run on every stratum except S10, so on this data it changes nothing. It stays off.
- **w1:** S18 is 1.0 below caseless (interval -3.1 to 0.0). No gain; `ENTITY_W` stays 0.5.
- **reserved** is worse: against caseless, S17 -4.2 (-8.3 to 0.0) and S18 -3.1 (-7.3 to 0.0). `ENTITY_SLOTS` stays "compete".
- **dfcap** trades: against the older graph run, S18 +2.1 (0.0 to +5.2) but S2 -1.7 (-4.2 to 0.0) and S17 -1.7 (-5.0 to +1.7). Every interval touches 0, so it does not win. `DF_CAP` stays 50.

No ablation wins, so the 5-run promotion gate does not run. The defaults stand.

## Owed

S18 on v3, `bench_scale` 50k with names and reopen, the section 3 latency rows on a quiet box, and `lme_official.py`.
