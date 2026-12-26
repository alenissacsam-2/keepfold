# E-LAT: keepfold_prime warm p95 at 50,000 pages (pre-registration)

Written 27 Dec 2026 02:05 IST, before any measurement, and updated the same hour for the
coordinator's five corrections (see "Corrections" below). Nothing here is tuned to a result.

## Question

Can `keepfold_prime` reach a warm p95 of at most 200 ms at 50,000 pages on the keyword arm, with
the same result as the full FTS5 `bm25()` read, using Python and SQLite only?

## What was wrong in the brief

- The 328-345 ms figure in `docs/benchmarks/prime.md` predates `keepfold.hot` (15 Dec). There is no
  valid 50k baseline with hot postings on. The profile in step 1 is the baseline; the build is
  chosen from what it shows.
- `hot.py` stores per posting an int32 rowid and a uint16 weighted count, not a score. Scores are
  computed in numpy per query. It stores no upper bounds. A bound for MaxScore is therefore
  either the formula's `idf * (k1 + 1)` (valid, loose by up to 2.2x) or the true per-term maximum
  `idf * max(f (k1+1) / (f + K(d)))`, computed from the entry in one numpy pass and cached per
  (term, store state key). The state key moves with every write, and `avgdl` and the idf move
  with it, so a cache keyed on it cannot go stale. Which one is built is decided in the profile.
- `keepfold_prime` asks `recall` for 8 hits, but `semantic/rank.py` reads every keyword hit: the
  cosine arm's ANN seeding (`_candidate_cosines`), `_unread_ids`, `_covers`, `_floored_arms`,
  `_add_near_misses`, `explain`. A top-K cut changes those unless each reads the same set. They
  stay identical or the change is not made.

## Arms

- A: the code at origin/main (hot.py with `hot_df = max(5000, 2% of pages)`, FTS5 for the rest).
- B: A plus what the profile justifies, from this list in this order, each measured alone first:
  1. `hot_df` lowered to `max(500, 1% of pages)` (still a setting).
  2. Per-hit Python passes (`fts_scores`'s id join, withheld filter, `_scaled`'s dict) vectorised.
  3. Exact MaxScore for the top-K window with a lazy keyword mapping, only where the profile
     shows the all-hits list is the cost and the caller can run on a prefix (keyword-only prune
     path of `_rank`). The surviving candidates are rescored in FTS5's own float order and sorted
     by (-score, id), so ties and order match.

## Data

Synthetic only: `scripts/bench_scale_vault.py::scale_vault` at 50,000 pages (Zipf vocabulary of
4,000 words, the vault of docs/benchmarks/scale.md), no embedder for the keyword arm, name keys
filled (`graph.fill`), hot entries built to a fixed point before timing. 100 queries: the first 50
of `_queries` seed 5 are the profiling set, the next 50 the validation set. The kill bar is read
on the validation set only. A second run with the Fast embedder (the bench's `FastEmbed`) gives
the "Fast on" figure, goal at most 300 ms.

## Method

Same machine, which is not quiet. `uv run python -m compileall -q src` in each tree first
(PYTHONDONTWRITEBYTECODE is set in our shells). Interleaved A/B: each round times A over the 50
queries, then B, 5 rounds, fresh process per arm per round, a warm-up call before timing. The
per-query time is the median across rounds; p50 and p95 are over the 50 queries. Noise is
reported as the spread of the rounds' p95. Free RAM is about 4 GB, so tests run with `-n 2`.

## Kill bar

1. Exactness, on the validation set and on the 10k-page test: top-K ids, scores and order equal
   the full FTS5 `bm25()` result (max |delta| == 0.0, 0 rank swaps), and `keepfold_prime` output
   is byte equal between A and B.
2. Latency: 50k prime p95 at most 200 ms on the keyword arm, or a paired median drop of at least
   80 ms on the BM25 stage (the `fts_scores` / keyword-arm read).

Both must hold to keep a change. If one fails, the change is reported as failed and the branch
kept.

## Expected (estimates, written before measuring)

BM25 stage from about 150-300 ms to about 12-35 ms; prime p95 about 110-175 ms. These are
guesses from the old profile in prime.md and are probably too optimistic if hot.py already
removed most of the SQLite cost.
