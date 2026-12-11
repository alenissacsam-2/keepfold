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
- The playbook ids are kept per generation (`prime.playbook_ids`); the scan reads those.
- The top hits come from `heapq.nsmallest`, the visible ids from one memoised set, the keyword
  scaling is one pass, and the rowid map check and the withheld filter cost less per row.
- `planner.next_question` walks the vault for hidden subjects only when a question is a candidate.

Output is byte for byte the same: tests/test_prime_golden.py (the R72 T5 snapshots),
tests/test_prime_fastpath.py (fast and full path on a fixture vault).

## What is left, and what would cut it

The p95 target of 200 ms at 50k is not reached. What still costs, per broad query: the FTS read
(about 60 ms), a Python pass over about 12,000 hits to score them (about 60 ms), and
`prime.core` (about 25 ms). The next cut needs a decision, so it is not built:

- **Top-k pruning of the keyword-only rank.** Weight is at most `_w_max`, so hits could be taken in
  raw-score order and the rest dropped once none can reach the k-th score. The pass over 12,000
  hits becomes one over a few hundred. It changes what `score` holds, so a linked page the rank
  does not score has to be weighed as the cosine mode does, and the result must be proved the same
  on a large vault. Estimated gain: 60 to 80 ms of the p50 at 50k.
