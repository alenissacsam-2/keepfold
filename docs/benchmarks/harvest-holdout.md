# Chat-fact harvest: held-out measure

`tests/fixtures/harvest_holdout.json` (214 turns, a made-up Thrissur engineering student preparing for placements) scores `fact_harvest.tier0` with `uv run keepfold eval harvest-facts --file tests/fixtures/harvest_holdout.json`. It was written blind to the finder's patterns and is never to be tuned against: tune on `harvest_eval.json` and re-measure here.

Before the L8 rules (the finder tuned on 197 turns only):

| Split | Turns | Precision | Recall | Hypothetical FP | Reaction FP | Flips |
|---|---|---|---|---|---|---|
| English | 194 | 97.9% (46/47) | 54.1% (46/85) | 0% (0/24) | 0% (0/18) | 0 |
| Code-mixed (hi-Latn, ml-Latn) | 20 | 100% (0 extracted) | 0% (0/13) | 0% (0/1) | 0% (0/1) | 0 |
| All | 214 | 97.9% (46/47) | 46.9% (46/98) | 0% (0/25) | 0% (0/19) | 0 |

After the L8 rules (new causes added to the tuning set, `harvest_eval.json`, 197 -> 389 turns; the held-out file untouched):

| Split | Turns | Precision | Recall | Hypothetical FP | Reaction FP | Flips |
|---|---|---|---|---|---|---|
| English | 194 | 95.8% (69/72) | 81.2% (69/85) | 0% (0/24) | 0% (0/18) | 0 |
| Code-mixed (hi-Latn, ml-Latn) | 20 | 71.4% (5/7) | 38.5% (5/13) | 0% (0/1) | 0% (0/1) | 0 |
| All | 214 | 93.7% (74/79) | 75.5% (74/98) | 0% (0/25) | 0% (0/19) | 0 |

The tuning set itself: 98.6% / 84.7% (197 turns) before, 99.5% / 96.5% (389 turns) after. That set was written with the rules, so its numbers say little; this held-out set is the check. English meets `fact_harvest.TARGETS` (precision >= 90%, no hypothetical or reaction FP, no flips). The code-mixed split is small (13 expected facts); its 2 wrong lines sit in turns labelled as facts (Manglish), so they are wording or content-word mismatches, not hypothetical, reaction or polarity errors (the turns were not opened).

`tests/test_harvest_holdout.py` holds floors at the measured recall minus 2 points: English 79%, code-mixed 36.5%. Raise them when the finder improves; never lower.

Still open, by cause (reasoned from the finder's design, not read off the held-out turns): a frequency adverb a label keeps ("mostly eats ...") makes its bag differ from the finder's line, which drops the adverb; a Manglish or Hinglish noun a label translates ("chaya" -> "tea") cannot match, as no free text is translated; a second statement after "but" with no subject of its own ("good at arrays but weak at trees") gives only the first.
