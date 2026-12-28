# Idea tests for 1.0

## X5.5: contradiction pass on a vault copy (D-050), FAIL

Pre-registration: `docs/benchmarks/prereg/X5.5.md` (committed before any score). Bar, copied from the idea bank: "over 1 false flag per 1,000 pages or precision under 0.9" (at least 5,000 real-like pages; label 100 flags).

Run: a copy of the owner's vault (browse/, raw/, inbox.md, .keepfold/ excluded; events/ removed so only this run's flags count), shipped Tier R rules (`rule:polarity`, `rule:date`, `rule:number`), `model=None`. The driver (`scripts/bench_contra_copy.py`) lifts the product caps `MAX_NEW`, `MAX_OPEN` and `MAX_READ` in memory only.

| line | result | bar | verdict |
|---|---|---|---|
| pages read | 328 in tick 1 (of about 5,975 changed pages) | at least 5,000 | not reached |
| flags logged | 39 | | |
| labelled | 39 of 39 (the sample of 100 was never reached) | 100 | partial |
| precision | 0 of 39 (0.000; Wilson 95% upper bound about 0.09) | at least 0.90 | FAIL |
| false flags per 1,000 pages | about 119 (39 / 328 x 1000, all labelled false) | at most 1 | FAIL |

Labels (one labeller, the worker; counts only): 20 flags compare two weekly browsing tallies ("spent N min on X this week") that differ only because the tally grew; 14 compare session-counter lines ("N changes, N graded"); 4 compare safety-net counters; 1 compares two window-reset lines with different dates. None is a real disagreement between two statements. The first kind is the rule:number and rule:date firing on machine-written counters that are updated over time.

Decision: the decisive line (precision) failed on the first tick, far below the bar, so the run stopped (the Wilson bound rules out a pass at any later sample size). No product code changed. Kill rule applies: the script and this result are kept, nothing is merged.

Risk to report (not a row result): the shipped Tier R pass can raise flags on machine-written lines of journal and log-style pages. Its daily cap (`MAX_NEW` = 5) limits how many reach Review, but the flags are still false. The owner should check the live Review queue; a fix belongs in a new row (exclude machine-counter lines from statements), not in this one.

Deviations: caps lifted in the driver only; one labeller (the worker), not the owner; run stopped after one tick by decision.

## X5.8: alias table hit@1 (A-043), PASS on the fixture, vault-copy hit@1 not measured

Pre-registration: `docs/benchmarks/prereg/X5.8.md` (committed before any score). Bar, copied: "hit@1 under .60 (pass needs at least .65, from .525), under 80 percent of topic-hub hijacks gone, or any class with over 10 unrelated titles".

Gold set: `tests/fixtures/alias/gold.jsonl` (22 queries: 16 positive shorthand, 2 ambiguous, 4 negative) over `tests/fixtures/alias/pages.json` (14 pages), frozen in its commit before any score. Scorer: `scripts/bench_alias.py fixture`.

| line | result | bar | verdict |
|---|---|---|---|
| hit@1, fixture (16 positive queries) | 16 of 16 (1.000) | at least 0.65; kill under 0.60 | PASS |
| topic-hub hijacks gone (fixture, control with hub skipping off: 3 hijacked queries) | 3 of 3 (100 percent) | at least 80 percent | PASS |
| largest class, fixture | 1 title | at most 10 | PASS |
| ambiguous queries (2) | 2 abstain, 0 wrong titles | not a bar line; reported | INFO |
| negative queries (4) | 0 false expansions | not a bar line; reported | INFO |
| vault copy, class size | largest class 2 titles; 0 classes over 10; 1,859 pages in the table | at most 10 | PASS |
| vault copy, topic-hub hijacks | 1,319 keys name a hub in the control build; 0 in the shipped table | at least 80 percent gone | PASS (100 percent) |
| vault copy, hit@1 | not measured: no owner-labelled gold queries exist | at least 0.65 | NOT DECIDED |

Verdict: the fixture PASSES, but the bar names the vault copy and the hit@1 line there is not decided. The fixture is small, hand-written by the worker, and easy (16 of 16 is weak evidence). The .525 baseline could not be reproduced from committed artefacts (no gold set existed), so the 0.65 bar is applied to the table's own first pick, not to the full search.

Decision: no product change, no default flip. The table already ships (`src/keepfold/alias_table.py`, the search arm). The open question for the owner: label 30 to 50 real shorthand queries on the owner's vault (kept private, counts only) to decide the vault-copy hit@1 line.
