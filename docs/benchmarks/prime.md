# keepfold_prime at scale (R54)

`keepfold_prime` (a new chat's full prime) on the synthetic vaults of
[scale.md](scale.md): warm p50 and p95 over 30 two-word mid-frequency queries after one warm-up,
no embedder (the keyword arm), the name keys filled (`graph.fill`). Box loaded by other benches, so
old (the base commit d977d4c6) and new alternated, three rounds each; the table holds the medians
of the three. scale.md's table is not changed: it is re-measured on a quiet box.

| pages | base p50 / p95 ms | now p50 / p95 ms |
|---|---|---|
| 10,000 | 233 / 642 | 125 / 396 |
| 50,000 | 565 / 1793 | 289 / 1256 |

An earlier series (before the last two cuts) gave 504 / 1451 and 327 / 873 at 50k.

One more pair on a quieter box, after merging main (9af5637b): 50k base 332 / 900 ms, now 156 / 480 ms.

## Where the time went (50k, cProfile, base)

A broad query matches about 12,000 pages of 50,000 here (a Zipf vocabulary), and `recall` works on
every one of them: 80% of the prime is `semantic._rank`. Its parts, as a share of the prime:

- weighing each keyword hit (`_factors`: chat, STALE, journal recency, a lookup of the page and
  its body per page): 40%
- the keyword arm (the FTS read of 12,000 rows, the rowid to id map, scaling): 15-35%, mostly
  SQLite's BM25 itself
- the playbook scan of every note: 11%
- sorting every hit for the top few, and one `in index._notes` test per hit: 10%
- the student's next question (`planner.hidden` walks the vault's concepts): 4%

## What changed

- A page with no score factor of its own (no chat, no STALE status, not a journal, not in the
  quiet map, not an older version, not an `is_current` query) weighs 1.0 from a per-generation
  `Index.memo` (`semantic._plain`), without reading the page.
- The playbook ids are the keys of the store's `pscope` column (`Index.playbook_scopes`); the scan reads those, with no walk of the pages.
- The top hits come from `heapq.nsmallest`, the visible ids from one memoised set, the keyword
  scaling is one pass, and the rowid map check and the withheld filter cost less per row.
- `planner.next_question` walks the vault for hidden subjects only when a question is a candidate.

Output is byte for byte the same: tests/test_prime_golden.py (the R72 T5 snapshots),
tests/test_prime_fastpath.py (fast and full path on a fixture vault).

## Round 2: top-k pruning of the keyword-only rank (R54b)

When no embedder counts for the query (keyword-only `_rank`, no `explain`, not `rrf`), `_rank`
no longer weighs every keyword hit. A page's weight is at most `semantic._w_max`, so the hits are
walked best raw score first (keyword + phonetic arm, before weights) and the walk stops once
`raw x _w_max x (1 + 1e-9)` is below the (limit + own pages)-th best weighted score found. The
rest cannot enter the top, nor change its order (a tie is never cut: the margin is strict).
What reads `score` afterwards still sees the full answer:

- `top` (the own-pages boost) is the best weighted score, which the walk always holds;
- own pages are weighed on demand before the boost;
- a linked or entity page the walk dropped is weighed on demand, as the cosine mode weighs a
  linked page outside its candidate set;
- `kept`, `spare` and the linked seeds come from the top `limit`, which the walk holds.

The full pass stays reachable as `semantic._PRUNE = False` (the test's lever, not an option).
Proof: `tests/test_rank_prune.py::test_the_pruned_keyword_rank_is_the_full_pass` (slow, about 20 s)
compares the pruned and the full rank on 2,000 pages (quiet weights, STALE decisions, recent
journals, chats, links, own pages, a `keep` filter) over 70 queries x limits 1/5/20/50 x hops
0/1/2: ids, order, scores, match labels and `via` equal in all 840. With the bound cut to 1.0 the
test fails, so it can see a wrong bound. `test_a_broad_query_weighs_only_the_front_of_the_hits`
checks the pruning happens. The prime output of the 30 bench queries is equal too (checked
in each A/B run below).

A/B, same process, full pass and pruned alternating, 3 rounds, medians of the rounds' p50 / p95
(30 two-word queries, no embedder, name keys filled), box shared with other builders (a quieter
hour than the table above, so these are not comparable with it):

| pages | full pass p50 / p95 ms | pruned p50 / p95 ms |
|---|---|---|
| 10,000 | 50 / 135 | 46 / 130 |
| 50,000 | 142 / 472 | 126 / 328 |
| 50,000 (second run) | 163 / 498 | 125 / 345 |

## Why p95 is 3 to 8 times p50

Per-query times at 50k repeat run after run (a query's best of three is within 15% of its
median), so it is not noise: it is the query. The time follows the number of keyword hits
(correlation 0.91 over the 30 queries; the p50 query hits about 12,000 pages of 50,000, the worst
ten hit 15,000 to 39,000 on a Zipf vocabulary, where the two commonest words match most pages).
The FTS read alone (`index.fts_scores`) is 150 to 330 ms for those, more than the whole p50
prime:

| query (50k) | keyword hits | prime ms | SQLite execute + fetchall | rowid map + id join + scale |
|---|---|---|---|---|
| badeba badevi | 38,904 | 358 | 145 | 79 |
| barune badeba | 32,801 | 418 | 114 | 73 |
| bazone bafiba | 19,603 | 221 | 70 | 30 |

What the pruning cannot touch: SQLite computes BM25 for every match, and `ORDER BY rank LIMIT 300`
costs as much as the full read (157 ms against 145 ms for the 39k-hit query), so a top-N in SQL
saves nothing. Python's collector adds some: with `gc.disable()` for the run, p50 / p95 went
147 / 452 to 131 / 385 in one pass, but a three-round interleaved A/B with the rank wrapped in a
GC pause was inside the box's noise (p50 125 to 112, p95 345 to 475), so it is not built.

## What is left, and what would cut it

The p95 target of 200 ms at 50k is not reached (328 to 345 ms here). What still costs, per broad
query: the SQLite BM25 read of every hit (the floor, in proportion to the hits), the Python
pass that turns its rows into the scaled score dict (about 70 ms on the worst queries), and
`prime.core` (about 25 ms). Candidates, none built: a cached or incremental BM25 for the common
words; a GC pause around the FTS read (needs a quiet box to measure); skipping the scaled dict
for the keyword-only path (the walk needs only the raw scores in order).

## E-LAT, 27 Dec 2026: hot postings warm, lowered `hot_df`, a lazy keyword arm

Pre-registered in [prereg/E-LAT.md](prereg/E-LAT.md) before any measurement (13f901da). The
numbers above (328-345 ms) predate `keepfold.hot` and the G-1 rounds (e7af7def, 10936606), so the
first step was a fresh baseline on origin/main with the hot entries built: 50,000 synthetic pages
(`scale_vault`, the vault of scale.md), keyword arm (no embedder), name keys filled, 50
validation queries (the second half of `_queries(100)`, the first half profiled), `keepfold_prime`
warm, `scripts/bench_elat.py`.

Baseline (A = origin/main, `hot_df` 5,000, 59 entries, 4.0 MB), per stage, ms over the 50
validation queries (stage wrappers on):

| stage | p50 | p95 | max |
|---|---|---|---|
| `Hot.scores` (numpy BM25 of the hot words) | 1.8 | 15.7 | 21.8 |
| `Index.fts_scores` (hot or FTS5, with the rowid to id join) | 26.7 | 39.6 | 232.7 |
| `keyword_arm._scaled` (the above plus the scaled dict) | 33.5 | 57.8 | 243.2 |
| `_start_scoring` | 40.5 | 72.4 | 250.6 |
| `_score_candidates` | 13.3 | 47.0 | 73.0 |
| `_rank` | 58.3 | 134.6 | 274.1 |

What the profile showed: hot.py already scores in 2-22 ms. The cost was the Python that turns
every hit (up to 39,000) into an id and a scaled dict entry (25-30 ms), and the worst queries
(300+ ms) were the ones where every word has 500-4,999 pages, so no word is hot and FTS5 reads
all postings. Not what the brief assumed: the 328-345 ms baseline is stale, and the BM25 scoring
is not the tail. An exact MaxScore was therefore not built: it would save part of a 2-22 ms step
and add a bound to keep exact, while the walk's per-hit Python cost is what it removes anyway.

What changed (arm B):

- `hot.HOT_DF_MIN` 5000 to 500 and `HOT_DF_SHARE` 0.02 to 0.01 (still overridden by
  `index.hot_df`). At 50k pages: 160 entries, 5.8 MB in the store, against 59 and 4.0 MB; building
  the vault's entries took 3 min 29 s against 3 min 14 s in all (100 primes, 53 scan-thread steps
  against 60). The first query that meets a word in 500-4,999 pages queues it, as before.
- `Index.scaled_hits` / `index.scaled_hits.ScaledHits`: the hot postings' exact FTS5 scores kept
  as numpy arrays and read like the dict `_scaled` built. The keyword-only prune walk
  (`semantic.rank._pruned_scores`) takes the best hits first in batches (a `numpy` partition) and
  stops at its own bound; anything that wants every hit (the cosine arm's seeding, covers, explain,
  `keys()`, `len`) gets the full dict, built once, the same one. A page looked up by id (linked
  pages the walk dropped, `_match_kind`) is read from the arrays. No score is recomputed: the
  values are FTS5's bits, so nothing needs a final rescoring.
- `Index.fts_ids` reads a hot word's pages from its postings (the cover shares, minus words).

Exactness (the kill bar's first half), 50 validation queries, A and B against each other and
against `SELECT ... ORDER BY bm25(...), id` on the store: top 40 ids and scores of the OR query,
the scaled arm's top 40, `recall`'s 8 hits and scores, the hit count: max |delta| 0.0, 0 rank
swaps, 0 queries with any difference, and the sha256 of all 50 prime contexts is equal.
`tests/test_scaled_hits.py` (10k pages, 200 queries, marked slow, and a small run in the quick loop)
holds the same for the arm, for `fts_ids`, and for `recall` with and without an embedder.

Latency, interleaved A/B, 5 rounds (a fresh process per arm per round, A then B), keyword arm,
50 validation queries, ms:

| | A p50 | A p95 | A max | B p50 | B p95 | B max |
|---|---|---|---|---|---|---|
| rounds (min to max) | 98 to 103 | 157 to 188 | 307 to 377 | 58 to 65 | 90 to 100 | 102 to 128 |
| median of rounds | 99.3 | 177.7 | 332 | 60.6 | 93.6 | 109 |

p95 is the 48th of 50. Paired per query (median of 5 rounds, A minus B): median drop 39 ms,
mean 46 ms, from 20 ms to 246 ms. Stage: the keyword arm (`_scaled`) went from p50 33.5 / p95 57.8
to 1.1 / 2.0 ms; `_start_scoring` from 40.5 / 72.4 to 7.3 / 11.2; the fresh-process B profile has
`_rank` at p50 23.5 / p95 53.8.

Kill bar: exactness passed. Latency: the 200 ms p95 bar is met by B (94 ms), and by A on this
box today too (178 ms, rounds 157 to 188; worst queries 307 to 377 ms are beyond the 48th). The
alternative bar, a paired median drop of at least 80 ms on the BM25 stage, is not met (the stage
fell by 32 ms at p50 and 56 ms at p95; the whole prime by a median 39 ms a query), so the claim is: 200 ms met, and the tail
(max) cut from about 330 ms to about 110 ms. The earlier baseline is stale, so no "from 328-345 ms"
claim follows from this.

Noise: this box was shared (other builders, about 4 GB free RAM). The rounds' p95 of A spread 157
to 188 ms (31 ms), of B 90 to 100 ms (10 ms); both arms drift together over the rounds (round 1
fastest in A, round 5 slowest in A), so the gap is larger than the noise and the sign never flipped.

Fast on (the bench's `FastEmbed`, random 384-dim vectors, the vector store built once; the
cosine arm then reads every keyword hit): A p50 / p95 = 222 / 544 ms, B 199 / 527 ms (medians of
5 rounds, paired drop 16 ms). The goal of 300 ms p95 is not reached. Stage profile of B: `_rank`
p50 181 / p95 569 ms, of which `_start_scoring` 99 / 305 (the cover shares for the query and its
alias-expanded form, `_unread_ids`) and `_score_candidates` 69 / 255 (`_floored_arms`,
`_fused_scores`, `_weighted`: dicts over every keyword hit). Random vectors put every cosine under
the floor, so every hit passes through the cover test: a real model's mix may differ. What would
cut it: numpy cover shares from the postings (a count per page across the query's terms) and a
vectorised floor and fusion pass for the cosine arm, both with the same exactness bar.

## E-PACK, 27 Dec 2026: MMR and DPP packing of Related, verdict: fails, caps stays

Pre-registered in [prereg/E-PACK.md](prereg/E-PACK.md) (amendment 1, 59dc4e2b, written before any
fit or held-out score was read). Metric: GoldRecall@2k, the share of a prompt's required evidence
whose page or playbook id lands in the first 2,000 characters of `keepfold_prime`. Paired bootstrap
over prompts, 10,000 draws, seed 0, LB = 2.5th percentile of the mean difference.

Fit (12 dev worlds, the `-1` and `-2` files; 132 prompts). Lambda is chosen here:

| arm | fit mean |
|---|---|
| caps (shipped) | 0.523 |
| mmr:0.5 | 0.481 |
| mmr:0.7 | 0.508 |
| mmr:0.85 | 0.519 |
| dpp | 0.508 |

Chosen lambda: 0.85.

Held-out (396 prompts over 36 worlds: the 12 dev `-3` and `-4` files and the 24 held-out worlds;
0 unmapped evidence items):

| arm | held-out mean |
|---|---|
| caps | 0.552 |
| mmr:0.85 | 0.545 |
| dpp | 0.545 |

| test | diff | LB | kill bar | result |
|---|---|---|---|---|
| mmr:0.85 over caps | -0.0063 | -0.0152 | LB >= +0.05 | fails |
| dpp over mmr:0.85 | 0.0 | 0.0 | LB >= +0.04 | fails |

Timing (provisional, loaded box): the pooled `pack.order` p95 over all arms was 3.7 ms on fit and
3.8 ms on held-out, against a 2 ms bar for MMR and 3 ms for DPP. The per-arm p95 fields came out
null, so the timing bar cannot be read per arm. The quality bar already decides the verdict, so
timing does not change it.

Verdict: E-PACK fails its bar. The spec expected MMR at +0.06 to +0.10 over caps; the held-out
difference is -0.006, and MMR is below caps at every lambda on held-out too. DPP adds nothing over
the chosen MMR arm. Related keeps today's rule (the first 3 ranked hits, `PRIME_RECALLS`).

Kill rule applied: the MODE switch, the pool code and the bench arms are removed.
`src/keepfold/prime/pack.py`, its test, `scripts/bench_pack.py` and the `prime_blocks.py` change
are gone from the branch, so the shipped default is unchanged. They can be recovered from the
build commit 43a17e1e and the bench commit 17d18463 if the packer is ever revisited.

## E1.4, 28 Dec 2026: prime block ablation and a lexical pruning arm, verdict: pruning fails; four blocks change no fact coverage

Pre-registered in [prereg/E1-4.md](prereg/E1-4.md) (`bd9980a3`, before any ablation or pruning score
was read; only a per-block census of the shipped prime came before it). Bench script:
`scripts/bench_prime_ablate.py`. The switch is a wrapper round `Keepfold._prime_select` and the
budget putter, all in the script; no product code changed.

**What was measured.** No model reads the prime, so "adherence" is fact coverage: the planted facts
or gold page ids present in the prime text. Three benches, bm25 only (no embedder, so what a model
adds to Related is not seen): `loop` (`tests/fixtures/loop`, the made-up student vault, planted
`must` facts plus expected related ids, 20 prompts x 2 vaults; even case index = fit, odd =
held-out), `bench` (the 1,018-document search fixture, gold = `rel` 2, answerable questions; even
index = fit, odd + `heldout.jsonl` = held-out) and `memlife` (v5, GoldRecall over the whole prime;
dev `-1`, `-2` = fit; dev `-3`, `-4` + the 24 held-out worlds = held-out). Every arm asks the dry
prime (`_prime_select(save=False)`: no X-ray row), one ingest per world. Paired bootstrap over
units, 10,000 draws, seed 0.

Coverage difference of "block off" minus today's prime, 95% bounds, and the change in prime
characters. NOOP = both bounds inside +-0.01 (the prereg's "changes nothing").

Fit (loop 20 units, bench 344, memlife 132):

| block off | loop | bench | memlife |
|---|---|---|---|
| Core | -0.125 [-0.275, +0.013], +0% ch | 0 (NOOP) | 0 (NOOP) |
| Always | -0.075 [-0.225, +0.050], +1% ch | 0 (NOOP) | 0 (NOOP) |
| Profile | -0.150 [-0.300, -0.025], -20% ch | 0 (NOOP) | 0 (NOOP) |
| How to read the claims | 0 (NOOP), -6% ch | 0 (NOOP) | 0 (NOOP) |
| Preferences | -0.192 [-0.283, -0.104], -32% ch | 0 (NOOP) | 0 (NOOP) |
| Related | -0.196 [-0.325, -0.079], -14% ch | -0.699 [-0.747, -0.652], -56% ch | -0.432 [-0.515, -0.352], -55% ch |
| Coverage | 0 (NOOP), -10% ch | 0 (NOOP), -45% ch | 0 (NOOP), -21% ch |
| Learned lately (ask) | 0 (NOOP) | 0 (NOOP) | 0 (NOOP) |
| Teaching contract (core) | 0 (NOOP) | 0 (NOOP) | 0 (NOOP), -17% ch |
| Playbooks | 0 (NOOP) | 0 (NOOP) | 0 (NOOP), -9% ch |

Held-out (loop 20 units, bench 560, memlife 396; read once, at the end):

| block off | loop | bench | memlife |
|---|---|---|---|
| Core | -0.058 [-0.225, +0.075], +0% ch | 0 (NOOP) | 0 (NOOP) |
| Always | +0.042 [0.000, +0.108], -0% ch | 0 (NOOP) | 0 (NOOP) |
| Profile | -0.150 [-0.258, -0.050], -19% ch | 0 (NOOP) | 0 (NOOP) |
| How to read the claims | 0 (NOOP), -5% ch | 0 (NOOP) | 0 (NOOP) |
| Preferences | -0.133 [-0.267, -0.033], -32% ch | 0 (NOOP) | 0 (NOOP) |
| Related | -0.117 [-0.200, -0.042], -15% ch | -0.734 [-0.769, -0.698], -55% ch | -0.458 [-0.508, -0.409], -54% ch |
| Coverage | 0 (NOOP), -9% ch | 0 (NOOP), -45% ch | 0 (NOOP), -22% ch |
| Learned lately (ask) | 0 (NOOP), -1% ch | 0 (NOOP) | 0 (NOOP) |
| Teaching contract (core) | 0 (NOOP) | 0 (NOOP) | 0 (NOOP), -17% ch |
| Playbooks | 0 (NOOP) | 0 (NOOP) | -0.003 [-0.008, 0.000] (NOOP), -9% ch |

(0 = exactly 0, bounds 0 and 0.) A block shows 0 on a bench that never produces it: those cells
carry no information. The census of the shipped prime, counted before the prereg: loop (40 primes)
Core, Always, Profile, legend, Preferences, Coverage 40 each, Related 29, Learned lately 2; bench
(904) Related 892, Coverage 904; memlife fit (132) Teaching contract 132, Coverage 132, Related 126,
Playbooks 20.

**Verdicts against the prereg bar** (exercised = at least 5 primes of the full arm on that bench;
proposed for deletion = exercised and NOOP on every bench where exercised, on both splits):

| block | exercised on | result | note |
|---|---|---|---|
| Related | loop, bench, memlife | carries facts (LB far below -0.01 on all three, both splits) | keep |
| Profile | loop | carries (-0.150 fit and held) | keep |
| Preferences | loop | carries (-0.19 fit, -0.13 held) | keep |
| Core | loop | inconclusive: bounds straddle zero and exceed 0.01 (n = 20) | keep, needs a bigger loop bench |
| Always | loop | inconclusive; removal helps a little on held-out (+0.042, LB 0.000) | keep, same |
| How to read the claims | loop | NOOP, costs about 5% of the prime | **proposed for deletion, metric-blind** |
| Coverage | loop, bench, memlife | NOOP on all three, costs 9% to 45% of the prime | **proposed for deletion, metric-blind** |
| Teaching contract (core) | memlife | NOOP, costs 17% of the prime | **proposed for deletion, metric-blind** |
| Playbooks | memlife | NOOP (-0.003 held-out), costs 9% of the prime | **proposed for deletion, metric-blind** |
| Learned lately (ask) | loop (2 primes) | not exercised (under 5 primes): no verdict | |

"Metric-blind": the benches count facts, and these four blocks do not supply a fact. The legend
explains the claim marks, Coverage says "no result means not recorded, not that it never happened"
(an abstention cue), the teaching contract is a style instruction and Playbooks hold lessons to
follow, not facts to repeat. A coverage number cannot see what they change in an answer, so the
lead decides; nothing was deleted. A coverage-only reading would also not see a Playbooks benefit
that shows only when a model follows a lesson. Blocks no bench produced (Goals, Attempt first,
Toolkit, Teacher, Today, Back after a break, Since you last looked, Lately, Visits, mistakes, Chat
capture, Pending intentions, Left by another app, the morning letter) have no number here.

Freed budget did not buy coverage: removing a block saves characters (Coverage alone is 45% of the
bench's prime, which is Related plus Coverage) but no other block grows into the room, because each
block has its own cap and Related keeps a fixed 560 characters.

**Pruning arm** (drop list lines whose IDF mass of words not in the prompt is below T, T in
{1, 2, 3, 4, 6}), fit split, coverage difference and characters:

| T | loop | bench | memlife |
|---|---|---|---|
| 1 | 0, 0% ch | -0.006 [-0.015, 0.000], -0.1% ch | 0, 0% ch |
| 2 | -0.050 [-0.125, 0.000], -2% ch | -0.102 [-0.134, -0.070], -2% ch | 0, 0% ch |
| 3 | -0.083 [-0.167, -0.017], -2% ch | -0.102 [-0.134, -0.070], -2% ch | -0.049 [-0.087, -0.015], -3% ch |
| 4 | -0.271 [-0.450, -0.108], -16% ch | -0.102 [-0.134, -0.070], -2% ch | -0.159 [-0.220, -0.102], -12% ch |
| 6 | -0.546 [-0.692, -0.400], -39% ch | -0.116 [-0.151, -0.084], -3% ch | -0.341 [-0.420, -0.265], -32% ch |

The bar fits T as the largest value whose coverage difference has LB >= -0.01 on every bench. On
`bench` even T = 1 gives LB -0.0145, so no T qualifies: the arm fails at the fit and the held-out
splits were not read for it. Pruning is post-hoc and cannot add coverage, so the "+10 points" route
was out of reach by construction; the characters route needs -25%, and the only T that gets near it
(6, -39% on loop, -32% on memlife) loses 0.34 to 0.55 of coverage. The lines that echo the prompt are
the lines that match it, which is the failure the prereg named: Related's lines drop first.

Kill rule applied: nothing was merged (the arm was never product code); the script stays as
`scripts/bench_prime_ablate.py` with its `prune:T` arm.

Limits: bm25 only (an embedder changes Related); fact coverage, not a model's answers; the loop
bench has 20 prompts per split, so its bounds are wide and Core and Always stay inconclusive; the
dry prime does not exercise chat-to-chat dedupe.

## PRIMEPROF, 29 Dec 2026: where `keepfold_prime` spends 1 to 4 s on a real vault, and three caches

L18 found a warm p50 of 2.5 s (topic prompts 4.3 s) on a copy of the owner's vault (7,067 pages,
12,669 files: 297 problem notes, 150 preference lines, about 360 event files holding 5,000 events,
many imported chats and browsing), against about 0.28 s on the synthetic 50k fixture. Method: a
throwaway copy and a throwaway home (`Path.home` patched in the process; the owner's config and
vault untouched), `Keepfold(Vault(copy)).keepfold_prime` through `_call` as L18 ran it, bytecode
compiled first, a stdlib wall-clock sampler of the main thread (4 ms) plus per-stage timers, 5
generic topic prompts and 5 small-talk prompts, 10 warm calls each. No vault text is quoted; the
prompts were generic computer-science topics and greetings. Timings are from a shared PC under
other load: indicative, and the ratios between lines are what to read.

**The 10x is mostly the box and the method, not one defect.** Same script, same hour, same PC:

| vault | warm topic p50 | warm small-talk p50 |
|---|---|---|
| synthetic rich, 7,000 pages (`gen_vault.py`) | 251 ms | 238 ms |
| synthetic rich, 50,000 pages, 100,000 events | 817 ms | 777 ms |
| the real copy, 7,067 pages, before | 1,045 to 1,680 ms | 735 to 950 ms |
| the real copy, after the three caches | 570 to 820 ms | 450 to 640 ms |

The 50k fixture is 3x its quiet-box figure here (`_call`, calls back to back, a loaded PC), so
the real copy is 1.5 to 2x the fixture under equal conditions, and 4 to 6x a synthetic vault of its
own size. What the real vault has more of than the fixture: problem notes, preference lines,
browsing items, installed skills. The fixture has more events (45% of its warm time is the event
scan; the real copy's 5,000 events are 7%).

**Warm time, words rank, by stage (ms per call on the copy, a quieter round; the sum is the
`_prime_select` time, 998 ms topic, 729 ms small talk):**

| stage | topic | small talk | share of warm |
|---|---|---|---|
| `budget.fit` (12 calls a prime; two of them size 150 preference lines, one `_wrap` each) | 237 | 239 | 24 to 33% |
| `toolkit.kinds.kinds_of` (708 calls per 10 primes; runs ~100 regexes per call) | 174 | n/a | 17% (topic only) |
| `attempt.named_problem` (opens all 297 problem notes) | 101 | 91 | 10 to 12% |
| browsing search (`put_visits`) | 97 to 141 | 87 | 9 to 12% |
| `search` (recall, words) | 97 to 141 | 44 to 54 | 5 to 14% |
| index refresh, event log views (9 a prime) | 68 + 63 | 50 + 55 | 14% |

No stage dominates; the three first rows are pure recomputation of the same answer on every call.
With the embedder on (the MCP tool's default: `prime.core` ranks preferences by meaning when the
model is warm) each warm call also embeds the prompt and scores vectors, about +300 to +500 ms.

**Cold and second call (the 50 s and 16.7 s of L18):**

- The first call in a process is 8 to 12 s on this copy with a built index (43 s in the first run
  here, when the vector fill and a cold file cache ran at once). Its parts are one-time loads, no
  single one over 16%: the fold checkpoints rebuilt after a code change (15%), the first parse of
  the event files (10%), the embedder's model init and ONNX session (16%), the vector store read
  (6%), the module imports (13% in the 43 s run), the keyword and vector arms' first read of the
  index.
- The second call is 0.7 to 1.4 s with no embedder and 11 to 15 s with it: `prime.preferences.similarity`
  embeds all 150 preference lines once per process (`_VECS` lives in memory only) on the first
  prime that finds the embedder warm. Alone that is 2.3 s on this PC (150 lines, bge-small int8);
  beside the background vector fill it takes 11 s because both want every core. The warm calls
  after it embed only the prompt.
- Neither is an index refresh or a chat archive scan: the copy's index was current, and no call
  reads the chat archive.

**Changed (three pure caches, output byte for byte the same):**

- `prime/budget.py`: `fit` took the wrapped size of every line each call; `_wrapped_len` keeps it
  (`lru_cache` 2048), so a standing line is redacted once. 237 to 5 ms a call.
- `toolkit/kinds.py`: `kinds_of` is a pure function of the text, called once per preference line
  by `taste.facts`, `questions` and `declines`; `lru_cache` 1024. 174 to about 0 ms after the first
  sight of each line (179 distinct texts).
- `prime/attempt.py`: `_best_problem` read every problem note's front matter each call; `_front`
  keeps it per file keyed by (mtime_ns, size). 101 to 50 ms (the 297 `stat`s and the globs stay).

Paired old and new, A B A B on the copy (the old tree from `git archive` on `PYTHONPATH`), words
rank, mean of 10 warm calls, a busy box in round 1: topic 3,328 to 821 ms and 1,050 to 685 ms;
small talk 1,706 to 633 ms and 764 to 557 ms. Tests in `tests/test_prime_caches.py` pin that a
second `fit`, `kinds_of` and `_best_problem` call does no per-line wrap, regex pass or file read, and
that an edited problem note is read again.

**Not done, in order of gain:**

1. Keep the preference line vectors on disk (as `toolkit-vec.json` does for skills), keyed by text
   and model, or embed them in the warm-up thread: removes the 2 to 11 s second call per process.
2. `put_visits` (`browse/items.py`: `_visible_items` builds the item list on every call, 90 to 140
   ms) and the recall weights per chat page (`page_weights._chat_page`):
   memoise per index generation.
3. `EventLog.view` is taken 9 times a prime; one shared view would save 50 to 60 ms on a real vault
   and 45% of the 50k fixture's warm time (`events._scan`, a stat of every event file).

Limits: one vault, one run of each arm on a shared PC; the cProfile pass was dropped because on
Python 3.14 it also counts the background threads, so percentages here come from the main-thread
sampler and the stage timers; the stage times do not add up (nested stages are listed whole);
`test_prime_working_set.py::test_lately_lines_equal_the_golden_expectations[violin schedule for this
week]` fails the same way on main and is not from this change.

## COLDPERF

First (cold) read of four app routes in a fresh process, on a synthetic 7,000-page vault
(`scripts/gen_vault.py --pages 7000 --seed 1`, 14,000 events), bytecode compiled first. Shared PC,
other jobs running: indicative only. The cause was one-time work on the request path, not the
route's own code: PowerShell's BitLocker probe (5.5 s) and the doctor's other subprocess checks
under Copy details, LM Studio's `lms` and the GPU probe under Local model, the first imports and
packs under Connect, the playbook scan and folds under Review.

| route | cold before | cold after (warm-up done) |
|---|---|---|
| `/api/status/report` | 20.8 s | 0.00 s |
| `/api/connect` | 8.3 s | 1.4 s |
| `/api/llm` | 12.3 s | 0.03 s |
| `/api/review` | 3.5 s (18 s profiled, no search store yet) | 0.6 s |

Fix: `App.warm_routes` (own daemon thread at start, after `warm_status`'s probes, which also answer
Local model) asks those four once, so they land in `status.kept` and the import and fold caches.
Nothing removed, outputs identical. Not fixed: a read that arrives before the warm-up is done costs
what it did; the whole chain took 110 to 170 s here under contention. `/api/home` is HOMESIZE's.

## REFLECTPERF, 29 Dec 2026: `keepfold_reflect` pack and lint on a 7k-page vault

L-finding: pack and lint took 5 to 7 s a call warm on a copy of a real vault (lessons 0.2 s).
Method as PRIMEPROF: bytecode compiled first, `Path.home` patched, a synthetic vault of 7,000
pages and 14,000 events (`scripts/gen_vault.py --pages 7000 --seed 1`, then page mtimes spread
over 700 days with 2% in the last 14 days, as a lived-in vault has: the generator stamps every
page "now", which makes every note "emerging" and the cluster step quadratic, 30 s a call, a
fixture artefact), `Keepfold._call` on the action, cProfile and per-stage timers. Shared PC under
load: read the ratios.

**Where the warm time went (pack, share of a 6.6 to 8.5 s call):** four folds of the whole event
log, 2 each in `reflect.portrait` and `planner.week_summary`, each over an explicit event list
the fold cache never keeps (about 50%); three whole-vault page walks, for `emerging`, `portrait`
and `resurface` (about 35%); `planner.hidden` three times (5%). **Lint (4.5 to 5.3 s):** three
pure per-page passes redone on every page each call: the unlinked-mention regex scan (about 22%),
the body link scan `_out_edges` (18%) and `undated_fact` (14%); the page walk is the rest.

**Changed (output byte for byte the same: pack md5 7589e8da, lint md5 6972730c, before and after):**

- `planner/states.py: states_over_log` keeps the fold of the whole log (or its `upto` day prefix)
  while the log's view digest and ledger, the exam set and the problems' concepts are the same.
  `portrait` and `week_summary` use it; the second one and every later call fold nothing.
- `reflect.reflect`, `loops.resurface` and `tools/tidy.py` walk the pages once and share the list
  (`notes=`): `emerging`, `portrait` and `resurface` read it, not the files.
- `lint._kept`: the link scan, `undated_fact` and the mention scan are kept by a blake2b digest of
  the page text (the mention scan also by the title pattern); an edited page hashes differently,
  so it is read again. Bounded at 50,000 answers a memo.

| 7,000 pages, warm mean of 10, same PC, A B A B | before | after |
|---|---|---|
| pack, round 1 / 2 | 7,028 / 4,579 ms | 2,745 / 2,259 ms |
| lint, round 1 / 2 | 4,527 / 5,093 ms | 1,945 / 2,001 ms |

Cold first call: pack 11.5 / 6.4 s before, 6.2 / 6.4 s after (index and fold checkpoints dominate);
lint about 8 to 9 s in both (the parse of the first walk).

Tests: `tests/test_reflect_caches.py` pins `states_over_log` equal to the explicit fold, no second
fold on the same log and a new fold after an event, `lint_report` cold equal to warm and following
an edit, and the shared page walk equal to the per-call walks.

**Not done:** the remaining pack time is `emerging` (one more all-kind walk, 0.3 ms a page from
the store), the 3 `planner.hidden` calls (150 ms each) and `week_summary`'s other pieces; the
remaining lint time is the page walk (1 s) and `_check_page`'s link checks. A per-page derived
memo keyed by the directory listing's stat would remove the walk from every caller.

## PRIMEOPT, 29 Dec 2026: one event view per prime, and the browsing search kept per store state

Two of PRIMEPROF's "Not done" items. Method as PRIMEPROF: bytecode compiled first, `Path.home`
patched, a synthetic vault (`scripts/gen_vault.py --seed 1`, 7,000 pages and 50,000 pages with
100,000 events) plus 8,000 synthetic browsing visits (the vault generator makes none), full
`keepfold_prime` through `_call`, ten generic topic prompts, warm mean of 10, old tree from
`git archive` on `PYTHONPATH`, A B A B. Shared PC under other load: indicative only.

**Changed (the context text is byte for byte the same, md5 compared on three prompts):**

- `events.pinned_view()`: for the length of one call on one thread, `EventLog.view()` returns the
  first view it built (the log's files are statted once). An append by this process (`appended()`
  moves) drops it; `keepfold_prime` runs inside it. The pin never outlives the call.
- `browse.items.search` keeps its picks (the privacy verdicts, the costly part) per its arguments
  and the state it reads: the browsing store's file and WAL stamp, the parsed settings, the site
  cache file, the item vector files and the embedder. A hit rebuilds only the passage dicts
  (`_item`: the day-page `is_file` check stays fresh). 64 entries, then cleared.
- `page_weights._chat_page`: a non-lazy index keeps `is_chat` per page per index generation
  (`Index.memo`), as a lazy one already did in the store.

| | before | after |
|---|---|---|
| views built per prime | 10.3 to 11.3 | 1.0 |
| 7,000 pages, mean of 10, round 1 / 2 | 518 / 474 ms | 437 / 408 ms |
| 50,000 pages, mean of 10, round 1 / 2 | 5,278 / 5,006 ms | 3,760 / 2,596 ms |
| `browse.items.search`, 8,000 visits, none visible (unjudged) | 55 ms | 2 to 3 ms (repeat) |

The 50k round 1 "before" run built the index and the first chat events (so its output md5 differs
from the later runs, which are equal). Tests: `tests/test_prime_opt.py` pins one build for nine
views and equal events, a new view after an append, the pin ending with the call, the memoised
search equal to the fresh one, a new visit found at once, and a setting or verdict change
dropping the kept picks.

Limits: a write by another process during one prime is not seen until the call ends; the kept
picks do not cover edits to files under the vault the judge never reads.

## `pytest -m perf` on main f95303e77, 29 Dec 2026, evening (loaded box): 61 passed, 1 failed, 1 skipped

`uv run pytest -m perf -p no:xdist -q -rA` in a worktree of main at f95303e77, `compileall` on `src` first, both bench locks held, 864 s. The box was not quiet: whole-PC load 48% before it, 50% mean during it
(max 94%); the Claude app's own processes hold the PC at 25 to 50%, so the lead's gate was an average under 35% over 60 s, which this run did not reach in the 8 minutes it waited.

The three tests that failed earlier the same day under heavier load now pass (`tests/test_prime_perf.py`):

| test | bar | earlier, heavier load | this run |
|---|---|---|---|
| `test_core_at_50k_events_with_the_memo_warm` | warm < 250 ms | 352 ms | 96 ms (memo off 394 ms; medians of 11 and 5) |
| `test_find_after_an_append[10000-60]` | median < 60 ms | 108 ms | median 35 ms, p95 96 ms (20 calls) |
| `test_find_after_an_append[50000-150]` | median < 150 ms | not reported | median 37 ms, p95 254 ms (20 calls) |
| `test_full_prime_after_an_append_at_10k` | p95 < 250 ms | 708 ms | median 111 ms, p95 165 ms (20 calls) |
| `test_core_on_a_vault_the_night_has_loaded` | warm < 250 ms | | 94 ms (median of 10) |
| `test_core_with_the_view_at_50k_events_after_an_append` | median < 250 ms | | median 22 ms, max 25 ms |

The one failure is `tests/test_cli_contract.py::test_help_prints_within_its_budget`: `keepfold --help` median 1.83 s over 5 runs (1.67, 1.72, 1.83, 1.95, 2.03 s) against the 1.5 s budget. The 29 Dec quiet run read 1.08 s on a
compiled tree, so this is most likely the load (50% busy, the test starts 5 fresh processes); it is a FAIL by the letter here, not a measured regression. The skip is `tests/test_ann_usearch.py` (the optional `usearch` package is not installed). Other numbers
the run printed: prefetched prime at 2,000 pages p50 12.2 ms hit and 69.2 ms miss, hook light prime at 5k pages 29 ms (37 ms with Related), anchor cost per recall at 10k pages 2.51 ms median and 10.66 ms p95 with an outside claim (0.25 / 0.32 ms without).
