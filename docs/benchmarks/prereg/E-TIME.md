# E-TIME: time-scoped questions (pre-registration)

Written 27 Dec 2026 14:45 IST on branch `lead/time` (a worktree of the search
build, from `lead/g3g-1436` at `c61dfa80`), before any score of any new arm was read. The arms, the fitting
rule, the data split and the kill bar below are fixed now. Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md`
section 2 item 7 (E-TIME) and section 3 (B-TIME). Reply 4.7 correction is binding: arm C bypasses the
cosine floor only.

## Question

Can as-of and date-range questions be answered right on the three arms of the pipeline without
letting dated pages past the abstention floor? That is: does an as-of order that trusts the page
held on the day (B), and a floor bypass for dated pages that hold a content word of the query (C),
lift time-scoped recall, while a dated page with no content-word match stays under the floor?

## Arms

Module constant `keepfold.tools.read.filters.TIME_ARM`, default `"A"` (today). Each arm is read once
per query; nothing else differs between arms.

- **A** (today, `"A"`). `HELD_SURE = 0.35` as-of fill order (`_held_first`), no floor bypass, the
  existing "last week" (Monday to Sunday) reading.
- **B** (`"B"`). A, with the as-of "held on the day" order using **no score cut** for dated pages
  (`cut = 0`): any non-linked page dated on or before the range's last day, or later with a relative
  day that lands in the range, is held and sorted newest first. The Indic month-day rule ("मई 29",
  "29 मई", "ജൂൺ 22") is already in `dates._INDIC` on main; B adds no date grammar and is tested only.
  **Deviation to state up front:** the prototype in `docs/design/GEMINI-UPLOAD-26DEC/PACK-PART-5-of-7.md`
  (around line 1162) exists as prose only (section 4.7), not as code in the tree. B is therefore the
  closest reading (no-cut held order), not a copy of that prototype.
- **C** (`"C"`). B, plus the floor bypass: a page whose day is inside the parsed range (`q.between`)
  and that holds at least one non-stopword content term of the query (exact keyword hit, or phonetic
  hit where the phonetic arm applies) is kept past `_floored_arms`'s cosine floor and its cover rule.
  It bypasses **the cosine floor only**; it gets no other boost, and pages outside the range or with no
  content-term match are untouched.
- **D** (`"D"`). C, plus week ranges: "last week" and "next week" are the Monday-to-Sunday weeks
  before and after this one, where the week starts on the OS first day of week when the OS reports it
  (Windows `GetLocaleInfoEx` `LOCALE_IFIRSTDAYOFWEEK`), **Monday when unknown** (every non-Windows
  platform, or a failed call).

## Fitting rule

None new. `HELD_SURE` stays 0.35 unless the dev worlds show otherwise. Any change to it is a new
arm, pre-registered before it is read.

## Data

- **LongMemEval-S temporal, 133 questions**, from `.bench/longmemeval/longmemeval_s_cleaned.json`,
  SHA-256 `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`. Split by
  `sha256(question_id)`: dev if the first 8 hex digits of the digest, read as an integer, are even;
  otherwise held-out. The dev and held-out counts are read and reported, not tuned (spec: 66 / 67).
- **MemLife v5 S2, dev worlds (12)**: `memlife/data/v5/dev/`, manifest SHA-256
  `0ecf90832f1df8159e85dadb1eebe8e28d5ffefdebd020bd2fcd559f3ec61c6f`. The held-out worlds (36, six
  per form, including `memlife gen --seed memlife-sota-heldout-27dec`) are **not yet generated in this
  worktree**; they arrive from B-HELD and are measured only when the lead messages the commit and command.
- **H1 dated no-answer slice, n = 40**: `scripts/abstain_power/dated_noans.jsonl`, SHA-256
  `879341eef1ee791e82662bbfc9aa974fba2d4c4058ba304be7c77e0de36cdc55`, listed in
  `scripts/abstain_power/MANIFEST.json` (SHA-256 `e36a6300950794b1839a6c0a8c57bf9baa08503823ed7a626251ef42c0fec4d6`).
- **Bench date, extreme and watch path questions**: the existing date slice of `tests/fixtures/bench/`
  (fixtures only; never the owner's vault).
- **Non-temporal answerable questions** (for the pooled guard): the bench fixture's answerable set
  (`tests/fixtures/bench/questions.jsonl`, 687 with an answer), read in full.

## Measurements

- Retrieval on **bm25** (no embedder: there is no cosine floor, so C adds nothing over B there, and
  D differs from C only in week ranges). Arm B changes the as-of fill order on bm25 too. The rank dumps
  `docs/benchmarks/ranks/bm25.jsonl` and `fake.jsonl` must reproduce id for id under A.
- **Fast** (`bge-small`, from `.bench/models` only, never downloaded) and **Best** (`gemma2`) only if
  time allows; the dev runs run on bm25 and Fast first.
- Paired bootstrap, 10,000 draws, seed 0 (`scripts/bench_compare.py`). MemLife: bootstrap by world,
  stratified by form.

## Kill bar (copied from the spec, section 2 item 7)

An arm is kept (flipped to default) only if **all** of the following hold:

- S2 held-out paired gain lower bound >= +0.05 (Fast and Best), **or** LongMemEval held-out Fast
  temporal R_any@10 gain lower bound >= +0.025;
- non-temporal answerable R@10 pooled lower bound >= -0.005;
- on the 40-question dated no-answer slice the abstain share point is not down, and false-absent stays
  point <= 0.5% (UB <= 1.0%);
- wrong-date rate (a date field set to a day the gold does not hold) increase UB <= 1 pt;
- held-out false-absent point <= 0.5%.

Per-language guards (spec section 1): pooled non-target paired bar (LB >= -0.005), a per-language
point guard (no slice down more than 0.5 nDCG points), and Holm-Bonferroni one-sided tests per language
(family-wise alpha 0.05).

## Expected (spec, recorded before any score)

- B: MemLife v5 S2 from 77.5% to 95-100% (dev and held-out).
- C: Fast LongMemEval temporal R_any@10 0.913 to 0.945-0.965.
- D: +0 to 3 points over C.

## Status at pre-registration

Held-out measurements: **pending** (B-HELD worlds and the lead's message). No arm has been scored.
