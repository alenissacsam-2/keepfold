# E-RARE: rare query tokens cannot be drowned (pre-registration)

Written 27 Dec 2026 06:50 IST on branch `lead/rare` (from origin/main `8fa25e56`), before any
score of any arm was read. The rule, the slice and the bar below are fixed now; nothing is tuned
to a result. Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 2 item 4 and the B-RARE brief.

## Question

Does guaranteeing the exact (or phonetic) hits of a rare query token a place in the candidate
pool, past the cosine floor's cover rule, lift entity / code / romanised recall, without making
more answerable questions come back empty?

## The rare token (fixed)

A query word is **rare** when it is not a stopword (`query_words._words`), is at least 4 letters
long **or holds a digit**, is not a Han word, and its df is `1 <= df <= max(5, d*)`, where `d*` is
the df at the vault's top-decile IDF (IDF falls as df rises, so `d*` is the df the rarest 10% of
the vault's distinct terms reach, read from `fts5vocab`). The df of a word is `Index.vocab`'s count
of pages the view shows. Code: `keyword_arm.rare_terms`, `keyword_arm.rare_df_cut` (commit with this
file). On the bench vault `d* = 1`, so the cut is 5.

## Arms

A, B and C run in one process behind the module flag `semantic.rank.RARE_ARM` (`"off"`, `"B"`,
`"C"`); the flag is read once per query, and nothing else differs.

- **A** (today, `"off"`).
- **B.** For each rare token, its top 3 pages join the candidate set and bypass the cosine floor's
  cover rule in `_floored_arms` (the rule that keeps a page under the floor out unless it matches
  at least `MIN_KW_COVER` of the query's terms). The pages of a token: its exact FTS matches
  scored by BM25 scaled to the token's best (1.0), and the pages the phonetic arm finds for the
  token alone scaled the same way and times `W_PHON`; the page keeps the better of the two, and the
  top 3 by (-score, id) are the token's pages. A page counts only when it also holds at least one
  **other** content term of the query (exact, same prefix rule as the keyword arm), **or** the
  query has at most 2 content terms (`_words`). The pinned pages keep every other rule: weights,
  `keep`, privacy, `chats`.
- **C.** B plus at most one reserved slot: if the best pinned page (highest token score, ties by
  id) is not among the top `limit` pages by final score, it takes the last of those places (its
  score is set between the `limit`-1th and the `limit`th page's, the `limit`th page drops out).

Both B and C act only when the cosine arm counts for the query (`use_cos`). With no embedder
there is no floor, so **bm25 is bit-identical across A, B and C by construction**: its row is the
sanity check, and the existing rank dumps (`docs/benchmarks/ranks/bm25.jsonl`, `fake.jsonl`) are
the equality test for A.

## Data

- **Bench fixture** `tests/fixtures/bench/` as it stands on this tree: `questions.jsonl` 692
  (687 with an answer), `heldout.jsonl` 220 (217), `negatives-5dec.jsonl` 170 (no answer). The spec
  names 229 + 70 + 56 from an older count; the fixture has since grown (six languages on 17 Dec
  and more), and the whole present set is used. Fit half = even-numbered question ids (the
  `bench_search.slices` rule); odd ids and the held-out set are read once.
- **Rare slice**, pre-registered: `docs/benchmarks/prereg/E-RARE-slice.json`, SHA-256
  `b93c0d843bc578d88f1c437bc8066c372d37125a88a24915a1ad1d7ffa243204`, produced by
  `scripts/rare_slice.py` with no embedder and no score: 548 of 692 questions, 179 of 220
  held-out, 131 of 170 no-answer hold a rare token (79%, 81%, 77%). **The non-rare group is
  therefore small** (144 + 41 + 39 questions), and per-language non-rare cells are smaller still;
  the per-language rules below read the rare and non-rare groups both and say so.
- **LongMemEval-S** 470 answerable + the 30 official `_abs`, from
  `.bench/longmemeval/longmemeval_s_cleaned.json`, `chats=true`, as `scripts/bench_longmemeval.py`.
- **LoCoMo** 1,536 questions (categories 1-4) as `scripts/bench_locomo.py`.
- **Models.** bm25 (sanity), Fast (bge-small, the model on disk under `.bench/models`) on every
  set. Best (EmbeddingGemma 2) on the bench only (its CPU cost on 500 haystacks is out of reach
  for one day), when its files are already on disk; never downloaded. A fake-embedder row keeps
  the harness honest. LongMemEval and LoCoMo mark each question rare or not by the same rule on its
  own vault.

## Fitting rule

None beyond the fixed rule. The floor variants {0.15, 0.25, 0.35} (v4) are run **only on the
even-numbered bench questions**, for arms A, B and C, beside the shipped floor (Fast 0.62). I read
them as a rival to the pin: does lowering the floor alone give the same gain? They are reported
as a table and never shipped; the arms are judged at the shipped floor on the odd + held-out half.

## Measures and tests

- Per question: nDCG@10 (graded, `bench_search.scores`); LongMemEval and LoCoMo as their scripts
  score (session-level R_any@10, nDCG@10; R@10 for LoCoMo).
- **Paired bootstrap**, 10,000 draws, seed 0, the same resample for both arms
  (`scripts/bench_compare.py`'s `compare`). A gain's lower bound (LB) is the 2.5th percentile.
- **Per-language guards** (spec section 1): the pooled non-target group's paired LB >= -0.005;
  each language's point change >= -0.005 (0.5 nDCG points); and Holm-Bonferroni across languages
  on the one-sided test "this language got worse" (p = share of draws whose mean change is >= 0;
  family-wise alpha 0.05): none may reject.
- **False-absent.** An answerable question whose result list is empty (no hit). Budget on bm25:
  held-out point <= 0.5% and the 95% upper bound (the bootstrap percentile) <= 1.0%. Also reported
  on Fast.
- **Fast LongMemEval answerable no-hit**: the share of the 470 with an empty list, on both
  surfaces; arm A must reproduce today's 6.81% (32 of 470) on one of them, and that surface is
  the one judged.
- **Fast official-30 `_abs` Empty**: count of the 30 with an empty list.

## Kill bar (copied from the spec)

Rare slice gain point >= +0.02 and LB > 0; pooled non-rare bar LB >= -0.005, per-language point
guard 0.5 pt, Holm tests; false-absent held-out point <= 0.5% and UB <= 1.0% on bm25; **Fast
LongMemEval answerable no-hit (6.81% today) point not up**; Fast official-30 `_abs` Empty down by
at most one question.

"Rare slice gain" is read on the rare slice of the odd + held-out bench questions with an answer
(Fast, nDCG@10, shipped floor). An arm ships as the default only if it clears every line;
otherwise `RARE_ARM` stays `"off"`, the code stays behind the flag, and the result is reported as
a failure. Where B and C both clear it, C ships only if its rare-slice LB beats B's and no budget
is worse; else B.

## Expected (written before running)

B: rare slice +0.025 to +0.05 on Fast, about +0.01 on Best; Fast LongMemEval answerable no-hit
falls to 3-5% (a rare-token exact hit is often the gold session); C adds < 0.005. My own doubt: a
79% rare slice means "rare" tags nearly every question, so the gain is diluted and the non-rare
bar has little to read; the likeliest failure is the official-30 `_abs` Empty falling by more
than one, since an entity-swapped no-answer question keeps its other content words.

## Cost

About 12 hours of machine time for LongMemEval (500 haystacks, arms share each import and
embedding), 3 hours for LoCoMo, minutes for the bench; one heavy job at a time under
a shared bench lock file.
