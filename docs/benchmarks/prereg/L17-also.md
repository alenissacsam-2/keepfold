# L17: `also` argument on keepfold_recall (pre-registration)

Written 28 Dec 2026, before any score of the arm was read. Branch `lead/l17also` (from `lead/int17`).
Source: QUEUE `also` (G1a) and IDEAS-MASTER X2.5 (P1-001).

## Question

If the calling AI app passes an English rewrite of a Hindi or Malayalam query as `also`, does recall
over the original plus the rewrite beat recall over the original alone?

## Fixture

`tests/fixtures/bench/also.jsonl`: one English rewrite per hi/ml question of questions.jsonl and
heldout.jsonl (87 lines, `lang` hi or ml, every script), written by hand from the question text alone
(no document, no score read), sha256 prefix 28a8c7caa34445ec. Date and watch questions (PATH_TYPES) have a rewrite
in the fixture but run through the product's date paths, not plain recall, so they are not scored.

## Arms (no fitted parameter)

- A: `semantic.recall(query, near=True)` as `bench_search.run` does (today).
- M (the one arm that ships): `recall` for the query and for each `also` phrasing at limit 20;
  a page keeps its best score over the lists; top LIMIT (10) by score, ties by the original's rank.
- C (reference only, never shipped): one recall over "query also" joined by a space.
Models: bge-small (decisive, Fast), then gemma2 only if the decisive line passes. Mode weighted.
Metric nDCG@10 per question, paired bootstrap over questions, 10,000 draws, seed 0.

## Bar (task bar; the source's "cross-slice under +0.03, interval above 0" read on the hi+ml slice)

Arm M passes only if every line holds (bge-small weighted):
1. (decisive, first) hi+ml retrieval questions (n scored below): nDCG@10 gain >= +0.03 and the 95
   percent lower bound > 0.
2. No English slice with a lower bound under -0.005: the English questions pass no `also`, so their
   rankings must be identical (checked by a test: no `also` is the same code path as today).
3. gemma2 (Best): the same gain >= +0.005 reported; it must not fall (point < 0) else FAIL.
Expected: M gains on bge-small (an English model on Latin-script English text), little on gemma2.
Kill rule: FAIL keeps only `scripts/exp_also.py`, the fixture and the result.
