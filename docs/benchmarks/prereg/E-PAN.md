# E2.12 E-PAN: pan-phonemic index vs the current sound rules (pre-registration)

Written 28 Dec 2026, before any score of an arm was read. Branch `lead/e212` (from origin/main
`1e37fb77`). Plan row: `docs/design/v12/EXPERIMENTS-1.0.md` E2.12. Method: `SEARCH-SOTA-27DEC.md`
sections 1-2 and the E1 wave brief (the E1 wave brief, kept outside the repo).

## Question

Does one shared phoneme key per word, across Devanagari, Malayalam, Bengali, Tamil, Urdu and
Latin romanisation, find cross-script and loose-spelling queries that the current sound rules
miss, without matching the English and Indic sound-alike traps?

## Data (synthetic only; no owner data, no vault)

`tests/fixtures/pan/` (built by a generator kept outside the repo):

- `docs.jsonl`: 150 notes. 100 target notes `pn-001`..`pn-100` (one word each, in its script),
  20 decoys `pd-01`..`pd-20` (sound-alike words, no target), 30 distractors `px-01`..`px-30`.
- `queries.jsonl`: 100 queries `p-001`..`p-100`, each with one relevant target (gain 2). Categories:
  A Devanagari note, Latin loose spelling (25); B Malayalam note, Latin (20); C Bengali note,
  Latin (15); D Tamil note, Latin (10); E Urdu note, Latin or Devanagari (15); F Latin note,
  Devanagari or Bengali query (10); G cross-Indic, Devanagari/Bengali/Malayalam (5).
- `traps.jsonl`: 20 traps `t-01`..`t-20`. Each query names a word that has no target note; its
  decoy `pd-*` holds the sound-alike word. 10 English (card/cart, sleep/slip, lock/luck style),
  10 Indic romanisation (man/maan, kal/kaal, sat/saat, ban/baan, dhan/dhaan, bhar/bhaar, kaali/kali,
  ghor/ghor, vaal/vaal, shaam/shaan). Query word and decoy word are never the same word.

SHA-256 (first 16 hex; full hashes in the fixture's commit):
- docs.jsonl `4793e709cb7dbd07` (amended, see Amendment 1; first read: `cd1dea1011d4a607`)
- queries.jsonl `f3695a935d17e2ab`
- traps.jsonl `8433d2dd2c39d960`

Split: even-numbered queries (`p-002`, `p-004`, ...) and even-numbered traps (`t-02`, `t-04`, ...)
are FIT. Odd-numbered queries (50) and the bar's 20 traps are READ ONCE at the end.

## Arms

- **A, current rules.** `semantic.recall` as shipped on this commit (keyword arm with the phonetic
  arm `_phonetic` / `phw` / `phon`). Two bases: **bm25** (no embedder) and **Fast** (bge-small-en-v1.5).
- **B, pan-phonemic arm.** Each word (split on whitespace and punctuation) of a page's title and
  text gets a key: `k(w) = reduce(translit.skeleton(w))`, where `reduce` (a) drops `h` after a
  consonant (aspirates merge), (b) maps `e`->`i`, `o`->`u`, `y`->`i` (short and long vowel classes
  merge), (c) collapses doubled vowels and doubled consonants, (d) maps `v`->`w`, `z`->`j`.
  The pan hits of a query are the pages sharing any key of length >= `k_min` with a query word.
  Pan rank = by number of distinct matched query keys, then id. Fused onto A's ranking by
  reciprocal rank: `score(d) = 1/(60 + rankA(d)) + w / (60 + rankPan(d))`.
  Arm B is measured in the bench script (`scripts/bench_pan.py`) as a fusion over A's output,
  with no change to `translit.py` and no index change. The flag is default off and the arm is not
  wired into the index in this commit.

Fitting grid (on even queries and even traps only, per base model): `k_min` in {3, 4, 5},
`w` in {0.5, 1.0}. Choose the cell with the largest even-half recall@5 gain among cells whose
even-half trap false matches rise by 2 or fewer; ties go to the smaller `w`, then the larger `k_min`.

## Metric

- **recall@5** per query: 1 if the target is in the top 5, else 0 (one target per query).
- **trap false match**: 1 if the trap's decoy is in the top 5 of the query, else 0.
- Paired bootstrap, 10,000 draws, seed 0, resampling queries (odd half, 50 queries) for the
  recall gain B - A. Report point estimate and 95% percentile bounds.
- Descriptive only: the all-100 recall@5 for each arm, not used for the verdict.

## Bar (plan kill bar, made exact)

Plan kill bar: "no gain over current rules (recall@5 LB <= 0) or trap false matches up more than
2 of 20 -> fail, remove arm code, keep the set and results."

Applied per base model (bm25 and Fast; both must pass):

1. **Gain:** the 95% lower bound of recall@5(B) - recall@5(A) on the 50 odd queries is > 0.
2. **Traps:** trap false matches of B minus those of A, over all 20 traps, is 2 or fewer.

PASS on a line = that line holds for that model. Verdict PASS only if every line holds for
both bases. Otherwise FAIL: remove the arm code (keep the commit hash in the results), keep the
set, the script and the results. The arm ships behind a flag, default off, only on PASS; the
default is flipped only if every line of the bar passes (per the wave brief).

## Likeliest failure and the smallest test

- **Likeliest:** the reduction merges vowel length and the d/t fold, so traps `man`/`maan`,
  `kaal`/`kal`, `sat`/`saat`, `bhar`/`bhaar`, `card`/`cart` match. Smallest test: traps t-01 and
  t-11..t-17 (card/cart and the vowel-length pairs).
- **Second:** the Latin key of a short common word (`k_min` too low) pulls pages with the wrong
  word into the top 5. Smallest test: the grid cells with `k_min` = 3 on the even half.
- Trap pairs by kind: English d/t and vowel pairs t-01..t-10; vowel-length pairs t-11..t-17
  (man/maan, kaal/kal, sat/saat, ban/baan, dhan/dhaan, bhar/bhaar, kaalam/kaali); homophones
  t-18, t-19 (ghor, vaal); t-20 shaam/shaan (Urdu).

## Expected results (stated before reading)

We expect B to gain recall@5 on the cross-script categories A, B, C, E and F (where A's sound
rules find nothing without a shared Latin spelling), and to add trap false matches on the
vowel-length pairs. The expected verdict is FAIL on the traps line unless `k_min` = 5 holds the
trap count. No number above is a target; the verdict is whatever the bar says.

## Deviations allowed

- Arm B is a bench-side fusion, not an index column. If it passes, the product wiring is a
  separate commit behind a flag, after this bar.
- Tamil and Urdu keys depend on `translit` coverage; words it cannot read get no key (counted as
  misses in the arm, not excluded from the set).

## Amendment 1 (28 Dec 2026, after the first read; disclosed)

The first read ran on the fixture as registered. After it, six trap decoys (`pd-05`..`pd-10`) were
found invalid: five held the query word itself (lock, letter, pitch, cheap, ladder) and one was
unrelated to its query (coat). Those six were not sound-alike traps. The decoys were replaced
with sound-alikes (`code`, `luck`, `madder`, `latter`, `patch`, `chief`). Queries, targets, arms, grid,
bootstrap, bar and split are unchanged. `docs.jsonl` is now `4793e709cb7dbd07`; `queries.jsonl` and
`traps.jsonl` are unchanged.

The gain line depends only on the 100 queries and their targets, so its first-read result stands.
The trap line is read again on the corrected set. The first-read trap numbers are kept in
`docs/benchmarks/search.md` (E2.12).
