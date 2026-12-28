# E1.1: split-conformal cosine floors (pre-registration)

Written 28 Dec 2026, before any score of an arm was read. Branch `lead/e1a` (from `lead/int4`
`4672f298`). Spec: `docs/design/v12/EXPERIMENTS-1.0.md` Wave E1 row E1.1; harness rules of
`docs/design/v12/SEARCH-SOTA-27DEC.md` section 1.

## Question

Can floors read off the data, as the split-conformal quantile of the cosines of the pages that
answer a question, replace the hand-set cosine floors (`fusion_table.FUSION[...].floor` / `.low`) and
`MIN_KW_COVER` and raise recall@5?

## What the code does today

`rank._floor_for`: a cosine under the model's `floor` (bge-small 0.62, EmbeddingGemma 2 0.66) counts as
0; `recall(near=True)` (the bench's and keepfold_recall's call) lowers it to `low` (bge 0.56, gemma
none) once some page reaches `floor`. A page under the floor is a keyword or phonetic hit only if its
keyword cover is at least `fusion_table.MIN_KW_COVER` (0.5). The numbers were fitted on the bench's
even-numbered questions (comment on `FUSION`).

## Arms (all in `scripts/bench_conformal.py`; no product code changes, the arm patches `FUSION` and
`MIN_KW_COVER` in the bench process only)

Calibration scores, per model, from the TRAINING questions only (below): for each training question
with a non-empty `rel`, `semantic._rank(..., explain=ex, near=True)` gives every page's raw cosine
(`ex["cos"]`). Page score = that cosine for each page with `rel > 0`. Question score = the best such
cosine of the question. Split-conformal quantile of n scores at miscoverage alpha: the
floor(alpha x (n + 1))-th smallest score (the lowest score minus 1e-6 if that index is 0). A new
answering page (question) then passes it with probability >= 1 - alpha under exchangeability.

- **A**: today's floors, `MIN_KW_COVER` 0.5.
- **F1(alpha)**: `floor` = the page-score quantile; `low` = min(hand `low`, new `floor`) (None stays None).
- **F2(alpha)**: `floor` = the question-score quantile (the "has a real match" gate); `low` = min(floor,
  the page-score quantile) (so `low` is set for both models).
- **F1c(alpha), F2c(alpha)**: F1 / F2, and `MIN_KW_COVER` = the alpha-quantile of the keyword cover
  (the better of the exact and the phonetic cover) of the `rel > 0` pages whose cosine is under the
  arm's effective floor and that have a cover > 0, if there are at least 20 of them, else 0.5.

alpha grid: {0.05, 0.10, 0.20, 0.30}. 16 arms plus A, per model.

## Models

Fast = `bge-small` (`BAAI/bge-small-en-v1.5`), Best = `gemma2` (`onnx-community/embeddinggemma-2-ONNX`),
from the shared bench model folder, offline, never downloaded. Fusion mode `weighted`, `chats` False,
`near` True, limit 10, hops 1 (as `bench_search.run`). Each model is one child process with a throwaway
HOME; nothing under `~/.keepfold` is read or written.

## Data and split

`tests/fixtures/bench`, SHA-256:

| File | SHA-256 |
|---|---|
| docs.jsonl | `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee` |
| questions.jsonl | `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec` |
| heldout.jsonl | `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80` |
| negatives-5dec.jsonl | `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e` |

- **Training**: `questions.jsonl` questions whose id ends in an even number (`bench_search.slices`'s
  "fit (even ids)"). Calibration and arm selection read only these.
- **Judge**: the odd-numbered `questions.jsonl` questions plus every `heldout.jsonl` question; read
  once, for A and the one selected arm per model.
- **No-answer**: the judge questions with an empty `rel`, plus every `negatives-5dec.jsonl` question.

## Selection (training only)

Per model, over the 16 arms: keep the arms whose false-present count on the training zero-hit
questions (empty `rel`; answered with at least one hit) is not above A's; of those take the highest
training R@5; ties go to the larger alpha, then the order F1, F2, F1c, F2c. The training table of all
16 arms is reported. If no arm is kept, the model's verdict is FAIL with no judge run of an arm.

## Metric, statistic

Recall@5 (`bench_search.scores`, "R@5") and nDCG@10, per question, over the judge questions with a
non-empty `rel`. Paired bootstrap of A against the selected arm, 10,000 draws, seed 0
(`scripts/bench_compare.compare`); point = mean paired gain, bounds = 2.5th / 97.5th percentile.

## Kill bar (the plan's bar, made exact)

The arm ships only if every line holds on BOTH models:

1. **Gain**: R@5 point gain >= 0.01 (the plan: killed below 0.01 on both) and its 95% lower bound > 0.
2. **Pooled slices**: the nDCG@10 paired gain LB >= -0.005 on each of: all judge questions with `rel`,
   retrieval questions, path questions (`type` in date / extreme / watch), Latin-script questions,
   non-Latin-script questions.
3. **Per language** (SEARCH-SOTA section 1): for each `lang` with >= 10 judge questions, the nDCG@10 point
   gain >= -0.005, and the one-sided Holm-Bonferroni non-inferiority test (H0: gain <= -0.005; p =
   the share of draws with mean gain <= -0.005; family-wise 0.05 over those languages) rejects H0
   for every one of them.
4. **No-answer**: the share of no-answer questions answered with at least one hit (false-present) of the
   arm is not above A's.

A passing arm would ship as new `FUSION` constants (and `MIN_KW_COVER` if a `c` arm won) with the
calibration script kept; a failing arm's results are written to `docs/benchmarks/search.md` and the
script stays, with no product change.

## Likeliest failure and the smallest test

The conformal quantile covers the answering pages but knows nothing of the pages that do not answer:
at alpha 0.05 the floor drops, unrelated pages (bge-small scores them 0.45-0.56) pass, and false-present
and nDCG get worse; and the hand floors were themselves fitted on these same training questions, so
they start at that split's optimum. The smallest test: the training table, arm F1(0.05) against A on
training R@5 and training false-present, before anything else is read.

## Expected (estimated, before any score)

R@5 gain under 0.01 on both models (the hand floor sits near the training optimum); FAIL.
