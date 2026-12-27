# E-FAST: a multilingual small preset (pre-registration)

Written 27 Dec 2026, before any score of a new arm was read. Branch `lead/fast` (from origin/main
`5ef340b0`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 2 item 5 and the B-FAST brief.
Nothing here is tuned to a result.

## Question

Is there a small model that beats bge-small on Indic questions by a wide margin inside our
ONNX Runtime path, within laptop limits?

## Arms (models; the baseline of every pair is `bge-small` at its shipped floor)

| key | repo | runtime | notes |
|---|---|---|---|
| bge-small | BAAI/bge-small-en-v1.5 | fastembed ONNX | today's `fast`; shipped FUSION floor |
| blink-ml | minishlab/blink-multilingual-64M | model2vec static, numpy + `tokenizers` | 256-d, no prefixes |
| potion-ml | minishlab/potion-multilingual-128M | fastembed ONNX | already in the bench; the spec expects it to lose to blink |
| bekko-a8m | hotchpotch/bekko-embedding-v1-a8m | fastembed ONNX, `onnx/model.onnx`, mean pool | 384-d, no prefixes, max 512 tokens in the bench |
| e5-small | intfloat/multilingual-e5-small | fastembed ONNX | already registered |
| gemma2 | onnx-community/embeddinggemma-2-ONNX | q4 ONNX | reference only |

## Supply chain (done before any download)

`scripts/supply_check_models.py` pins each repo's commit sha and every file's LFS sha256, and
flags pickle weights, `auto_map`, a licence other than MIT, and an owner off its allow list.
New downloads (blink, bekko) went into `.bench/models` only, at the pinned commit, only the files
the bench reads, each sha256 checked. Results and caveats are in `docs/benchmarks/search.md`.

## Data (fixture hashes, sha256)

- `tests/fixtures/bench/docs.jsonl` `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee`
- `tests/fixtures/bench/questions.jsonl` `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec`
- `tests/fixtures/bench/heldout.jsonl` `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80`
- `tests/fixtures/bench/negatives-5dec.jsonl` `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e`
- `.bench/longmemeval/longmemeval_s_cleaned.json` `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`

The spec's slice sizes (en 51, hi 29, ml 30, 6-Indic native 59; n = 118) describe an older
fixture. The fixture now has 692 questions in 40 languages, so the sizes below are the current
ones; the bars are unchanged.

### Slices (all from the `lang` and `script` fields)

- **TARGET**: questions whose script is a native Indic script: `deva`, `mlym`, `beng`, `gujr`,
  `knda`, `taml`, `telu`, `orya`, `guru`, `sinh`, `mtei`, `olck` (so hi, ml and the other Indic
  languages in native script; romanised and Perso-Arabic scripts are not in it).
- **EN**: `lang == en`.
- **NON-TARGET**: every question (questions.jsonl and heldout.jsonl) not in TARGET.
- Per-language groups: by `lang`, all scripts; a language needs n >= 8 over the pooled
  questions to enter the Holm family.

Dev = questions.jsonl ids with an even numeric suffix, plus even-suffixed negatives. Odd-suffixed
questions, `heldout.jsonl` and the odd negatives are read once, after the floors are frozen.

## Fitting rule

One cosine floor per model, from the grid `weighted@F`, F in {0.00, 0.05, ..., 0.60} on **dev
only**, chosen to maximise J = (nDCG@10 on dev answerable questions + Empty on dev negatives) / 2.
`bge-small` is the baseline at its shipped (`weighted`) floor, not re-fitted. Floors for the
other models and the two reads (odd + held-out) are frozen in the analysis before they are read.

## Measurements

- nDCG@10 by slice (paired per question against bge-small), over odd + held-out questions
  (TARGET gain) and over the pooled questions.
- Query latency p50/p95 per model (ms, from the bench), ONNX Runtime on CPU, as the bench runs.
- Peak RAM (bench `ram`, MB) and pages/s of the 1,018-document build.
- LongMemEval-S answerable no-hit %, only for a model that clears the quality bar (the bar is a
  conjunction, so a model that fails an earlier clause is not run there).
- The 20-pair cross-script probe is H1's: not run here (not in this tree).

## Kill bars (copied from the spec)

A new preset ships (as a third preset, `fast` stays default for English-only) only if native
Indic + hi + ml (here: TARGET) paired nDCG gain over bge-small LB >= +0.08, peak RAM < 900 MB,
query p95 <= 35 ms, projected 5k-page CPU build <= 15 min, LongMemEval answerable no-hit point
<= 6.81%, and the per-language rules of section 1 (pooled non-target LB >= -0.005, point guard 0.5
pt, Holm one-sided tests). It replaces `fast` as the default only if additionally English LB >=
-0.01.

Statistics: paired bootstrap, 10,000 draws, seed 0 (`bench_compare.compare`). The per-language
point guard: no language group (n >= 8) down more than 0.005 in mean nDCG@10. Holm: for each
language in the family, one-sided harm p = share of bootstrap draws with mean paired delta >= 0;
Holm-Bonferroni at family-wise alpha 0.05; any rejected language fails the rule.

Timing on this run is **provisional** (loaded box); the lead reruns it on a quiet box. The 5k-page
build projection is `index_s / 1018 * 5000`.

## Expected

bekko-a8m wins quality (Indic 0.80-0.85) if its ONNX CPU p95 stays under 35 ms; blink is
fastest (< 1 ms) at Indic 0.72-0.78; potion loses to blink. (Estimated in the spec; the README of
bekko says ONNX Runtime is about 5.5x slower than OpenVINO on a Ryzen 9, so the p95 clause is the
likeliest failure.)
