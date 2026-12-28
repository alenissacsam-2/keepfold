# Idea tests for 1.0

## X2.8: index-time question phrasings from the 2B: FAIL

Pre-registration: `docs/benchmarks/prereg/X2.8-qphrase.md`. Arm: Qwen3.5 2B (LM Studio, thinking off,
temperature 0) wrote 2 questions each in English, Hindi and Malayalam for 209 note and chat pages
(n/c in en, hi, ml); the text was appended to those pages in the bench vault. Model bge-small,
mode weighted, nDCG@10, paired bootstrap over questions, 10,000 draws, seed 0.

| line | bar | result | verdict |
|---|---|---|---|
| 1 (decisive) hi+ml dev (n=34) | gain at least +0.025, lower bound above 0 | +0.0106 [-0.0696, +0.0780] | FAIL |

Lines 2 to 7 were not scored for the record (decisive line failed). For information, the run
printed cross dev -0.0114 [-0.0340, +0.0075] (n=31) and the four named questions
(q-ml-07 0.334 to 0.139, q-hi-09 0.290 to 0.241, q-hi-10 0.076 to 0.170, q-ml-24 unchanged).
Deviation: the first score print was unfiltered and also showed held-out rows (hi+ml held
+0.0229 [-0.0011, +0.0461], also under the bar); the verdict rests on the dev line alone.

Quality: the 2B's Hindi and Malayalam were poor, as the prereg's likeliest failure said. Samples
copied the page text instead of writing a question (Malayalam for a Knapsack note was the DP
recurrence; Hindi for the LCS note was the English page text) or produced garbled Hindi.
Generation took a median 1.9 s per page for three languages, inside the 5 s budget; no embedding
time was measured (the run stopped).

Kept: `scripts/exp_qphrase.py` and the `KEEPFOLD_QPHRASE` hook in `scripts/bench_search.py`
(bench vault only). No product code; the arm is not shipped. The static multilingual fallback
(P1-022) now runs, as the source says it does when this falls short.
