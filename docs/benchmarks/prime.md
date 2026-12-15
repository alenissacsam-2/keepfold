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
