# Idea tests for 1.0

## X2.6: loanword list growth, Chinese common-word list, abbreviation aliases

Pre-registered in `prereg/X2.6.md` (commit 208e8760) before any score. Result: **FAIL on the decisive
loanword line; the other two arms were not run** (the wave rule: after a decisive failure no more runs;
their pre-registration and the 10 abbreviation questions stay in `prereg/X2.6.md` and
`tests/fixtures/loanword/abbr.jsonl` for a later run). No product code was written, so nothing is removed;
the harness is `scripts/bench_loan.py`, the data `tests/fixtures/loanword/words.txt`.

Data: 99 English words, each with a Hindi and a Malayalam spelling that `keepfold.loanwords` does not
list (machine-written, not native-checked), as 198 notes added to the 1,018 bench documents, 396
questions (Latin to Hindi note, Latin to Malayalam note, Hindi to Malayalam note, Malayalam to Hindi
note). Words split by sha256 parity: 46 dev, 53 held out. Metric: hit@5 of the one target note; bm25,
paired bootstrap, 10,000 draws, seed 0.

| Arm | dev hit@5 | held-out hit@5 | held-out gain over A (95% bounds) |
| --- | --- | --- | --- |
| A: shipped list | 0.375 | 0.349 | |
| B: plus the dev words | 0.380 | 0.349 | 0.000 [0.000, 0.000] |
| BP: plus every word (ceiling, not a bar line) | 0.380 | 0.396 | +0.047 [+0.019, +0.075] |

Bar: held-out recall >= 0.80 and gain LB > 0. B reads 0.349 and 0.000: both fail. Even BP, which lists
the held-out words themselves, reads 0.396. The 692-bench guards were not run (decisive line failed).

Why (post-hoc diagnostic, `--only`, a vault of only the 198 new notes; not a verdict): A reads 0.402 dev and
0.373 held out, BP reads 1.000 on both. So a listed word is found, an unlisted word is not (a hand list
covers only its own words: B equals A on words it does not list), and in the full bench vault the
bench's English notes that already hold the word (cycle, coffee, passport, market, call...) outrank the
loanword note, which holds the listed ceiling at 0.40.
Likeliest failure as pre-registered: confirmed (gain 0 on unlisted words). What this leaves: growing the list
helps exactly the words it lists (BP vs A +0.047 in the shared vault, to 1.0 alone), at a cost of a
FOLDS move (`loanwords.py` is not in the FOLDS hash although `translit._latin` reads it; a list change
would not re-derive stored rows today).
