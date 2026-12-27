# E-ABS and E-IND: abstention that beats the tier-0 logistic (pre-registration)

Written 27 Dec 2026 on branch `lead/abs` (from origin/main `78f910bf`), **before any score of this
experiment was read**. The only numbers seen are the ones already published in
`docs/benchmarks/abstention.md` (today's tier-0 baseline) and `docs/benchmarks/search.md` (E-RARE).
Nothing below is tuned to a result. Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 1 (shared
harness rules), section 2 item 6 "E-ABS and E-IND", section 3 "B-ABS". Results are committed
separately and cite the hash of the commit that holds this file.

## Question

Which cheap gate marks entity-swapped (and Indic) no-answer questions "not found" at <= 0.5%
false-absent, how close is it to the local-2B ceiling, and can the best gate on the E-RARE arm B hit
lists restore the unanswerable-question behaviour that arm B alone destroyed?

## Hit-list conditions (two, pre-registered)

Every question runs through `semantic.recall(idx, q, embed, 10, chats=True, near=True)` as
`scripts/bench_abstain.py` does (the `keepfold_recall` surface), once per condition:

- **off**: `semantic.rank.RARE_ARM = "off"` (today's lists).
- **B**: `RARE_ARM = "B"` (E-RARE arm B: the top 3 pages of each rare query word pass the cosine
  floor's cover rule).

Both conditions run in one pass over each haystack (the import and the embeddings are shared), keys
`bge-small` and `bge-small/rareB` (Fast), `gemma2` and `gemma2/rareB` (Best). Words only (`bm25`) has
no cosine floor, so arm B is bit-identical to off by construction (E-RARE's own check): one `bm25`
row set serves both conditions.

Models: `bm25`, Fast = `bge-small` (BAAI/bge-small-en-v1.5, the bench model), Best = `gemma2`
(EmbeddingGemma 2, ONNX q4), read only from the local bench model folder
(`KEEPFOLD_BENCH_MODELS`), nothing downloaded, nothing written under `~/.keepfold`.

## Data (hashes)

| Set | Rows | SHA-256 |
|---|---|---|
| LongMemEval-S `longmemeval_s_cleaned.json` | 470 answerable + 30 official `_abs` | `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442` |
| `scripts/abstain_power/english_abs.jsonl` | 200 English entity-swap no-answer | `8310bfeed498a0ebb16ec735f1ceeb61020866aa690d3b0c982a9521b0dea474` |
| `scripts/abstain_power/indic_noans.jsonl` | 150 Indic and romanised no-answer | `0d54ee3bfe79d3123b7d5596c24bc9fc0357997c9c1fc60d2076fe9bf49ae235` |
| `scripts/abstain_power/dated_noans.jsonl` | 40 dated no-answer (scored apart, never fitted) | `879341eef1ee791e82662bbfc9aa974fba2d4c4058ba304be7c77e0de36cdc55` |
| `tests/fixtures/bench/questions.jsonl` | 692 answerable (dev) | `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec` |
| `tests/fixtures/bench/heldout.jsonl` | 220 answerable (held-out) | `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80` |
| `tests/fixtures/bench/negatives-5dec.jsonl` | 170 no-answer | `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e` |
| `tests/fixtures/bench/docs.jsonl` | the bench vault's documents | `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee` |

`scripts/abstain_power/MANIFEST.json` (committed, with `sources.json`) holds the SHA-256 of every
power file and input; the table repeats the ones this experiment reads.

- **Dev set of the English fit ("pool E")**: LongMemEval-S 470 answerable + 30 official `_abs`
  + english_abs 200, grouped by `group` (a source question, its twin and its haystack share a fold).
  The official 30 are reported apart in every table. The dated 40 are scored by the gate fitted on
  pool E (out of sample, never in a training fold).
- **Dev set of the Indic fit ("pool I", E-IND)**: bench answerable questions (questions + heldout,
  non-empty `rel`) whose `lang` is Indic, the Indic bench no-answer questions, and indic_noans 150.
  Indic = `{hi, ml, bn, ur, mr, te, ta, ne, gu, kn, or, pa, as, si, bho, mai, kok, doi, brx, sa, mni,
  sat, ks, sd}`. Bench rows are their own group (one shared vault); indic_noans rows carry their
  world as group.
- **"The official 24"** (the six languages the fixture gained on 17 Dec, 4 no-answer questions
  each): the ids `neg-{bn,ur,mr,te,ta,ne}-{01..04}`.
- **"150 + 24"** = indic_noans 150 + the official 24.
- Best (`gemma2`) runs on the bench (all answerable and no-answer questions) and on indic_noans.
  It is **not** run on LongMemEval or english_abs (CPU cost of 700 haystack embeddings with a 308M
  model; E-RARE also left Best off LongMemEval). `bm25` and Fast run on every set.

## Features, by pre-registered group

Every group adds its features to the tier-0 set; a gate (threshold or ridge logistic over at most 4
features chosen greedily by training AUC, exactly `scripts/abstain_fit.py`) is fitted per group on
training folds only. Missing values never fire a threshold and are the training mean in a logistic.

- **G0** (today's tier-0 logistic; the baseline): `gap_idf_share, n_gaps, gap_is_name,
  n_content_words, top_cover, top_score, rarest_gap_idf, title_escape`.
- **G0+2**: G0 plus `ce_max`, `ce_drop` (the cross-encoder, `Xenova/ms-marco-MiniLM-L-6-v2` over the
  top-3 chunks cut to 256 tokens; English data only, so not on pool I).
- **FAM**: G0 plus the familiarity and feeling-of-knowing numbers. `fam_top`, `fam_gap`: the shipped
  `familiarity.signals` (best non-chat cosine, and that minus the fifth; chats and hubs left out, so
  NaN on a chat-only haystack, which LongMemEval and the memlife worlds are). `fam_top_all`,
  `fam_gap_all`: the same over every page including chats (the chat-haystack variant). `fok_level`:
  `fok.of` level as 0 (`none`), 1 (`weak`), 2 (`likely`). Reported also as the **shipped rule as it
  is** (`familiarity.gate`'s `new_ground`: top < `fam` and no keyword hit, with `fusion_table`'s bge
  cuts; bge-small only). Gemma's cuts are fitted on training folds as a logistic or threshold over
  these features (the table has none today). Embedder modes only.
- **QPP** (query performance prediction), from one extra `recall` at limit 50 (scores `s_1..s_50` of
  the page hits, best first; fewer than 11 hits leaves the pool-based numbers missing):
  - `nqc_10` = std(s_1..s_10) / mean(s_1..s_10);
  - `wig_10` = (mean(s_1..s_10) - mean(s_11..s_50)) / sqrt(n_content_words);
  - `smv_10` = mean over i<=10 of s_i * |ln s_i - mean(ln s_1..s_10)| / mean(s_1..s_10);
  - `pot_margin` = (s_1 - s_2) / s_1;
  - `med_mad_z` = (s_1 - median(s_1..s_50)) / (1.4826 * MAD(s_1..s_50) + 1e-9).
- **P-ENT** (passage entity cover), on the best chunk of each of the top-3 hits (`top_chunks`), full
  chunk text. The query's **spans**: (a) each maximal run of capitalised tokens that does not start a
  sentence and is not a frame or stop word (a name); (b) each number token (`$` and commas stripped);
  (c) each calendar word of `TIME_WORDS`; if the query has none of (a)-(c), (d) each content word
  (`focus` words, 3+ letters) as its own span. A span is matched in a 300-character window (window
  starts every 100 characters of the chunk) when every token of the span occurs in the window,
  **exactly or by `translit.skeleton` equality** (so a romanised word meets its script spelling).
  - `pent_cover` = max over the top-3 chunks and windows of (spans matched / spans); missing when the
    query has no span;
  - `pent_rare` = max over chunks and windows of (rare terms present / rare terms), the rare terms
    being `keyword_arm.rare_terms(index, query)`; missing when none;
  - `pent_missing_name` = 1 when a name span (a) occurs in none of the three chunks (anywhere), else 0.
- **ERAS** (embedding residual, Fast and Best only): `v_perp_e` = v_perp(q) - v_perp(q without its gap
  words), where v_perp(x) = ||u - P u|| for the unit query vector u of x and P the projector on the
  span of the three top chunk vectors. **Triggered** only when the query has at least 4 content words
  and at least one gap word (a 4+ letter word that no page holds, exactly or by sound: the rare
  anchor missing from FTS + phonetic); missing otherwise.
- **COMBO** (exploratory, extra to the spec, labelled as such in the results): G0 plus every feature
  above except the cross-encoder, one greedy pool.
- **T3 ceiling**: a local 2B model over the top-3 passages (`bench_abstain.py --llm`), run only if a
  local OpenAI-compatible or Ollama endpoint is **already serving** a 2B model when the run starts
  (checked, nothing installed or started; the owner rule is 2B only, one model in the GPU). If none
  is serving, T3 is reported "not run" with that reason.

## Fitting and CV protocol (unchanged from `scripts/abstain_fit.py` except where noted)

- Per fold the fit maximises the share of `_abs` rows fired subject to false-absent <= 0.5% of the
  training answerable questions. Variants: best single feature and direction (threshold) and ridge
  logistic over at most 4 features; the logistic is chosen over the threshold only at +0.10 or more
  of `_abs` absent share. Folds: 5 x 20 seeds, **grouped** (rows of one group share a fold) and
  stratified by class. Bootstrap: 10,000 draws, the paired draws of `abstain_fit.draws` (seed
  20261211, as in `abstention.md`), a delta reuses the draws of its rows.
- Two budget scopes, as `abstention.md`: `total` (answerable questions with no hit use up the budget)
  and `gate` (the budget is what the gate adds). **bm25 is judged on `total`** (it never returns
  nothing for an answerable question, so the scopes agree); **Fast and Best on `gate`**, because their
  no-hit rate is a retrieval property that no gate can lower.
- A question with no hit at all is absent without a gate ("Empty"); a gate only fires on a question
  with hits. A false-absent costs the question's R_any@10 (effective R_any@10 = gold x (1 - fired)).
- Group choice. Each group is judged on its own against the same bar (they are separate
  hypotheses); six groups are tested, so the Bonferroni-adjusted lower bound (2.5% / 6) is reported
  beside the spec's lower bound, and the verdict reads the spec's. Among the groups that clear, the
  winner is the one with the highest english_abs absent share, ties to the fewer features.
- Row accounting: official-30, english_abs, indic_noans and the official 24 each have their own
  interval; the 24 / 30 / 150 / 200 set sizes make intervals wide, and they are reported as such.
- Timing: `pent_*` and `v_perp_e` are timed per question inside the collector (P-ENT on the chunks
  at hand, a warm `translit.skeleton` cache as in a long-lived server; ERAS including the one extra
  query embedding of the masked text), medians and p95 reported with the machine's load stated.

## Kill bars (copied from the spec)

- **E-ABS:** training FA <= 0.5%, held-out FA point <= 0.5% and UB <= 1.0%; paired gain over G0 on the
  200 power set LB >= +0.08; official-30 point >= 0.053 (bm25) and, on Fast, >= 0.200 **at a
  false-absent no higher than today's Fast**. P-ENT added p95 <= 2 ms on the prime path; ERAS <= 40
  ms on triggered queries.
- **E-IND (own bar):** on Best, abstain share on the 150 + 24 Indic no-answer paired gain LB >= +0.30
  over today (0/24 measured), >= 8/24 on the official 24, Indic answerable nDCG pooled LB >= -0.005
  with the per-language point guard and Holm tests (section 1), held-out FA point <= 0.5% (UB <=
  1.0%).

How I read the lines (fixed now): "held-out FA" is the out-of-fold false-absent over the answerable
questions (LongMemEval's 470 for E-ABS; the Indic bench answerable questions for E-IND), the
bootstrap interval over those questions. "Today" for the 150 + 24 is Empty alone (no hit), as the
0/24 baseline. "Today's Fast" false-absent is this run's `bge-small` (condition off) total
false-absent point (empty answerable questions plus nothing added); a candidate gate's **total**
false-absent (empty + gate-added) must not exceed it, which a gate on the `off` lists can meet only by
adding almost nothing, while the `B` lists have room (their no-hit share is far lower). "Indic
answerable nDCG" is the effective nDCG@10 (nDCG x (1 - fired), the hit lists staying as they are) minus
the plain nDCG, paired bootstrap over the Indic answerable bench questions; the per-language point
guard is "no language slice down by more than 0.005"; Holm-Bonferroni is over languages on the
one-sided test "this language got worse" (family-wise 0.05).

## Joint condition: RARE-B + the best gate

E-RARE (`docs/benchmarks/prereg/E-RARE.md`) failed on arm B for three lines: the bench rare-slice
gain, a one-question Punjabi loss, and the official-30 `_abs` Empty falling from 6 to 1. Its kill bar,
copied: "Rare slice gain point >= +0.02 and LB > 0; pooled non-rare bar LB >= -0.005, per-language
point guard 0.5 pt, Holm tests; false-absent held-out point <= 0.5% and UB <= 1.0% on bm25; **Fast
LongMemEval answerable no-hit (6.81% today) point not up**; Fast official-30 `_abs` Empty down by at
most one question."

The joint reading, fixed now. On the `B` hit lists with the best gate of pool E (Fast):
1. official-30 absent (Empty or gate) is **at least today's Fast count minus one** (today's =
   condition `off`, Empty alone, this run);
2. the answerable no-hit share on the `B` lists is **not up** from the `off` lists, and the total
   false-absent (empty + gate-added) is no higher than today's Fast;
3. every E-ABS line above holds for the gate fitted on the `B` lists.
The two E-RARE lines no gate can touch (bench rare-slice gain, the Punjabi guard) were measured in
E-RARE and **not** re-run; they failed, and a gate does not change retrieval. **Consequence, fixed
now:** `RARE_ARM` flips to `"B"` only if lines 1-3 hold *and* the lead's brief rule is read as
overriding those two inherited failures; otherwise it stays `"off"` and the joint numbers are
reported for the owner's call. The gate itself ships only on its own bars (E-ABS, on the `off`
lists that are today's default).

## Expected (written before running)

- **QPP fails** (AUC 0.50-0.58 each; no group gain).
- **P-ENT passes** the power-set bar (+0.15 to +0.30 over G0 on the 200), because an entity-swapped
  question carries a number, a name or a month that the top passage does not hold, which tier 0's
  page-level gaps cannot see when the distractor exists elsewhere in the haystack (25% decoys).
- **ERAS ties G0 in English**, a narrow gain cross-script.
- **FAM**: bge's shipped cuts help little on chat haystacks (they exclude chats); Gemma's fitted cuts
  add a little on Indic.
- **T3 0.65-0.80** at <= 0.5% FA (estimated), a ceiling only; it will probably be "not run" here.
- **E-IND**: P-ENT with translit reaches 0.3-0.5 abstain on the Indic sets; the +0.30 LB bar is
  borderline. My own doubt: indic_noans' evidence is removed (the question's slot sessions are
  taken out), not swapped, so the content words still sit in other sessions and a lexical gate
  sees a covered question; the likeliest failure is P-ENT's Indic gain under +0.30.
- **Joint (RARE-B + gate)**: the gate restores most of the official-30 Empty only if P-ENT's
  decision does not depend on the floor; the likeliest failure is the 30-question interval (0.3 wide)
  not separating restored from lost.

## Cost

About 4 hours of machine time for LongMemEval with Fast (500 haystacks, both conditions share each
import and embedding), minutes for the Indic sets and the bench, Best on the bench and indic_noans
only. One heavy job at a time under the shared bench lock file.
