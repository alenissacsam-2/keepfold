# DATEGRAM: date words for the languages with no date grammar (pre-registration)

Written 28 Dec 2026 on branch `lead/dategram` (from `lead/int18`), before any score of a build.
The only number seen: the baseline, 18 of the 80 bench date questions read no range by
`keepfold.query.parse` (`scripts/l25_gap.py`, L25), and 0 of the 18 read right (`scripts/dategram_score.py`).

## Question

Do relative and absolute date words for Bengali, Urdu, Marathi, Telugu, Tamil, Nepali, Gujarati
and Konkani (Indian, first), then Thai, Burmese, Khmer, Sinhala and Arabic, make `parse` read the
right range of the 18 misses without moving anything else?

## Arms

- Base: `lead/int18` (`c7755e12`).
- Build: the pack words (`dates.last_year`, `dates.month_suffix`, `dates.months_more`) read by
  `dates.py`'s pack rules, and for Thai, Burmese, Khmer and Arabic (no pack) a small table in
  `dates.py` read like the Chinese rules. All machine drafts, not native-checked.

## Data

`tests/fixtures/bench/questions.jsonl` (692, SHA-256
`52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec`), `heldout.jsonl` (220,
`6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80`), `negatives-5dec.jsonl`,
`also.jsonl`, `docs.jsonl` (`9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee`).
Today is 2026-12-28. Expected range of each miss (written here, before the build): "last year
March" is 2025-03-01..2025-03-31 (bn-08 ur-10 mr-08 te-08 ta-08 ne-08 kok-08 th-08 my-08 km-08
si-08), "October 2025" is 2025-10-01..2025-10-31 (gu-09 th-09 my-09 km-09 si-09 ar-10), ar-11 is
2025-05-01..2025-05-31. The table is `WANT` in `scripts/dategram_score.py`.

## Bars (all three must hold; else FAIL: script and result only, no product code)

1. Date range read, and equal to the expected range, on >= 15 of the 18 misses.
2. No change on the other date questions: `parse` reads every other one of the 1,169 bench
   strings (questions, held-out, negatives, `also` paraphrases) with the same `lo` and `hi` as the
   base (the 62 other date questions included).
3. nDCG@10 of the 692 questions unchanged or better on every slice (language, script, type) of the
   end-to-end `--paths` table, as the base: paired bootstrap, 10,000 draws, seed 0, the lower
   bound of the mean difference >= -0.005, models `bm25` and Fast (`bge-small`). The plain recall
   table does not read dates, so it is identical by construction (checked).

## Index side

The words are `dates.*` pack keys and `dates.py` code, both hashed into `index_cols.FOLDS`. Rows
derive from `reldates.tail`, which reads only the `INDEX_DATES` keys; the build adds none and
changes no rule of `reldates`. Claim to check: derived rows of every bench document are equal
before and after. If equal, the old stamp joins `FOLDS_SAME` (no re-index); else a new stamp.

## Expected

Bar 1 met for the Indian eight, Sinhala and Arabic (the grammar is one pattern each); Thai,
Burmese and Khmer are the risk (unspaced). Likeliest failure: a Khmer or Burmese word-order I
cannot check. Smallest test: `scripts/dategram_score.py score`.
