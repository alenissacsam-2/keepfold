# E-S4: cascade single-word anchors (pre-registration)

Written 27 Dec 2026, before any score of an arm B or arm C run was read. Branch `lead/s4` (from
origin/main `c61dfa80`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 1, section 2 item 8
(E-S4) and section 3 (B-S4). Code: `src/keepfold/cascade.py` (`names`, `_word_pairs`, `_NOT_NAME`),
`src/keepfold/semantic/fusion_table.py` (Gemma `rests` = None, `:111-113`).

## Baseline numbers (quoted both)

- v5 dev split, 27 Dec, shipped configs (`docs/benchmarks/rivals.md`, "Keepfold with the shipped
  search models"): S4 bm25 100.0, Fast 97.9, Best 99.0. 24 dev worlds (en, hi-deva, hi-roman,
  ml-mlym, ml-roman, zh-hani, four each), 1,296 questions, 5 runs. The brief's "12 dev worlds" is
  wrong: the dev split holds 24.
- The 35.4% in the plan is the older v4 S4 figure. It is not comparable to the v5 dev numbers.

## Step 1: failure classification (dev worlds, existing outputs)

Inputs: `D:/tmp/pt/riv0/keepfold-{bm25,fast,best}.jsonl` (the shipped-config runs above), scored
with `memlife.score.score_record` and `paired_controls` on `memlife/data/v5/dev`
(MANIFEST hash `bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`). Scripts kept
outside the repo (`D:/tmp/pt/s4/classify.py`, `ctrl.py`).

- S4 cascade questions: 72 (3 per world), each paired with one control question (24 S1 recall,
  24 S3 current_over_stale, 24 S4 current_over_stale).
- Cascade rule (`rule_cascade_unmarked`) misses: **0 of 360** question-runs in each of the three
  configs. There is nothing to classify under (i), (ii) or (iii): the stale dependent never ranks
  first unmarked on the dev worlds.
- Misses the report shows on S4 come only from the paired control (a pass needs both):
  bm25 none; Fast one control pair (5 of 5 runs failed, S4 current_over_stale control); Best one
  control pair (5 of 5 runs failed, S1 recall control).
- Conclusion: the dev S4 stratum is saturated for the cascade rule. Dev cannot show an S4 gain for
  any arm. The real test is the 36 held-out worlds (kill bar below). Dev is used only for the
  fitting grid's false-cascade check (see Fitting).

Category (ii) as written in the spec ("marked but ranked first") cannot be a rule miss: the rule
passes when the top item carries a stale or ask mark. The counted equivalent is "flagged elsewhere
in the top 10" versus "never flagged"; both are zero here.

## Arms

- **A**: `cascade.py` as shipped (pairs only, `_word_pairs`, `_NOT_NAME` plus every pack's stopwords).
- **B**: A + one single-word anchor per line: the top-IDF non-stopword word in caseless scripts and
  lowercase Latin, with df <= c x N (N = pages in the same fold call, df = pages holding the word).
  Stopwords: `_NOT_NAME` only. Behind a module constant (default = arm A, so today's output is
  unchanged). Stale docstring at `cascade.py:112-113` fixed in the same commit.
  Open for the lead before code: the corpus df table has no source today (`names` is per line,
  called from `graph.py`). Proposed source: the pages the fold already reads, computed once per
  fold call. Not decided here.
- **C**: B + Gemma `rests` fitted on the lifecycle worlds (today None, `fusion_table.py:111-113`).
  Runs only if B passes dev and time allows; otherwise "not run".

## Fitting (dev worlds only, bm25 and Fast)

- Grid: c in {0.02, 0.05, 0.10} x minimum shared anchors in {1, 2}: six cells.
- Fit criterion on dev: S4 cascade rule misses stay at zero, and the false-cascade (ask) flag count
  on dev S1 pages (pages with no changed premise) does not rise above arm A. Ties go to the
  smaller c.
- Dev cannot pick a winner on S4 (zero misses, step 1). Any cell that flags more unrelated pages
  than A is out.

## Gap (b)

Pairs filling with function words in bn, mr, ne, ta, te, ur. Measured on pages in those six
languages only: bench six-language pages and H1's Indic power worlds under `scripts/abstain_power/`.
Report the count of pairs whose words are both function words, per language. Expected about zero
(`_NOT_NAME` already removes every pack's stopwords). No dev world is in those six languages
(dev has en, hi, ml, zh), so this step uses other data.

## Kill bar (copied exactly from the spec, section 2 item 8)

"S4 held-out paired gain LB >= +0.05 on 36 held-out worlds (bm25 and Fast; world-cluster
bootstrap); false-cascade (ask) flag rate on unrelated S1 pages UB <= 0.03; S3/S1 point drop <= 2 pt."

Paired bootstrap 10,000 draws, seed 0; world-cluster bootstrap for MemLife (section 1). Flip the
default constant only if the bar clears.

## Expected

+0.06 to +0.14 on S4 from 35.4% (v4 figure; spec item 8). On the v5 dev split the room is near
zero (saturated), so the expected gain can only show on held-out worlds.

## Dataset hashes

- v5 dev: `bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`
- v5 dev MANIFEST.json file SHA-256: `0ecf90832f1df8159e85dadb1eebe8e28d5ffefdebd020bd2fcd559f3ec61c6f`
- Held-out 36 worlds: hash not available to this worker (generated by B-HELD; the lead supplies it
  when the worlds are ready).
