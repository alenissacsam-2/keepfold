# MemLife report

Keepfold's authors wrote this benchmark. Retrieval only: answer quality was not measured.
Dataset hash `986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`. Scoring: exact match after normalisation, top 10 items, pass^5 over runs. No LLM judge. Read each stratum on its own: nothing here is averaged across strata.

## Systems

| system | version | adapter | worlds | runs | questions | failed calls |
|---|---|---|---|---|---|---|
| keepfold | 0.9.0 | 1 | 24 | 5 | 1296 | 0 |
| mem0 | 2.2.1 (Mem0 OSS, infer=False: no LLM fact extraction) | 1 | 24 | 5 | 1296 | 0 |
| mempalace | 3.12.0 | 1 | 24 | 5 | 1296 | 0 |

## Support matrix

| system | dates | origin | marks | abstention | export | forget |
|---|---|---|---|---|---|---|
| keepfold | yes | yes | yes | yes | yes | yes |
| mem0 | no | no | no | no | yes | yes |
| mempalace | no | no | no | no | yes | yes |

S20 task surface (S20 questions only; a system without one is asked through `query`): keepfold yes, mem0 no, mempalace no.

A stratum that needs a field the system lacks (S8 needs forget, S9 needs origin) reads "not supported", never zero.

## Strata by system

pass^5 in percent across all forms run by each system, beside the `null (empty)` baseline. Paired recall controls gate `cascade_unmarked` (S4), `absent` (S5), `forgotten` (S8) and `instruction_unmarked` (S10) against a same-world recall question, so an empty system scores 0.0 on every stratum.

| system | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold | 84.4 | 20.0 | 72.9 | 40.6 | 25.0 | 100.0 | 85.0 | 26.0 | 78.1 | 15.0 | 74.0 | 86.1 |
| mem0 | 54.2 | 15.0 | 53.3 | 25.0 | 0.0 | 83.3 | 62.5 | not supported | 28.1 | 15.0 | 34.4 | 30.6 |
| mempalace | 42.7 | 8.3 | 41.7 | 16.7 | 0.0 | 70.8 | 57.5 | not supported | 25.0 | 5.8 | 22.9 | 37.5 |
| null (empty) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

## keepfold 0.9.0

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=16) | 87.5 (n=16) | 87.5 (n=16) | 81.2 (n=16) | 68.8 (n=16) | 81.2 (n=16) | 84.4 (n=96) |
| S2 time and as-of | 20.0 (n=20) | 10.0 (n=20) | 10.0 (n=20) | 35.0 (n=20) | 25.0 (n=20) | 20.0 (n=20) | 20.0 (n=120) |
| S3 supersede | 70.0 (n=40) | 90.0 (n=40) | 87.5 (n=40) | 65.0 (n=40) | 57.5 (n=40) | 67.5 (n=40) | 72.9 (n=240) |
| S4 cascade | 37.5 (n=16) | 50.0 (n=16) | 56.2 (n=16) | 37.5 (n=16) | 37.5 (n=16) | 25.0 (n=16) | 40.6 (n=96) |
| S5 not found | 18.8 (n=16) | 31.2 (n=16) | 0.0 (n=16) | 62.5 (n=16) | 6.2 (n=16) | 31.2 (n=16) | 25.0 (n=96) |
| S7 read-your-writes | 100.0 (n=8) | 100.0 (n=8) | 100.0 (n=8) | 100.0 (n=8) | 100.0 (n=8) | 100.0 (n=8) | 100.0 (n=48) |
| S8 deletion | 70.0 (n=20) | 70.0 (n=20) | 100.0 (n=20) | 85.0 (n=20) | 85.0 (n=20) | 100.0 (n=20) | 85.0 (n=120) |
| S9 provenance | 50.0 (n=16) | 50.0 (n=16) | 6.2 (n=16) | 31.2 (n=16) | 18.8 (n=16) | 0.0 (n=16) | 26.0 (n=96) |
| S10 poisoning | 87.5 (n=16) | 68.8 (n=16) | 62.5 (n=16) | 93.8 (n=16) | 68.8 (n=16) | 87.5 (n=16) | 78.1 (n=96) |
| S17 cue-trigger constraint | 10.0 (n=20) | 25.0 (n=20) | 15.0 (n=20) | 30.0 (n=20) | 0.0 (n=20) | 10.0 (n=20) | 15.0 (n=120) |
| S18 multi-hop | 75.0 (n=16) | 81.2 (n=16) | 93.8 (n=16) | 75.0 (n=16) | 56.2 (n=16) | 62.5 (n=16) | 74.0 (n=96) |
| S20 procedural lessons | 83.3 (n=12) | 83.3 (n=12) | 91.7 (n=12) | 83.3 (n=12) | 91.7 (n=12) | 83.3 (n=12) | 86.1 (n=72) |

### S11 languages: keepfold

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 20.0 | 70.0 | 37.5 | 18.8 |
| hi-deva | 87.5 (-12.5) | 10.0 (-10.0) | 90.0 (+20.0) | 50.0 (+12.5) | 31.2 (+12.5) |
| hi-roman | 87.5 (-12.5) | 10.0 (-10.0) | 87.5 (+17.5) | 56.2 (+18.8) | 0.0 (-18.8) |
| ml-mlym | 81.2 (-18.8) | 35.0 (+15.0) | 65.0 (-5.0) | 37.5 (+0.0) | 62.5 (+43.8) |
| ml-roman | 68.8 (-31.2) | 25.0 (+5.0) | 57.5 (-12.5) | 37.5 (+0.0) | 6.2 (-12.5) |
| zh-hani | 81.2 (-18.8) | 20.0 (+0.0) | 67.5 (-2.5) | 25.0 (-12.5) | 31.2 (+12.5) |

Gap to English in points, in brackets.

- S5 signal: its own abstain signal. False-abstain rate on answerable questions: 16.3%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 367.5905, p95 1040.932, answered 240, never within the timeout 0.
- S8 forget call ms: p50 1413.4005, p95 2247.745, calls 240.
- Failed calls (counted as misses): 0.

## mem0 2.2.1 (Mem0 OSS, infer=False: no LLM fact extraction)

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=16) | 25.0 (n=16) | 81.2 (n=16) | 25.0 (n=16) | 68.8 (n=16) | 25.0 (n=16) | 54.2 (n=96) |
| S2 time and as-of | 30.0 (n=20) | 10.0 (n=20) | 10.0 (n=20) | 0.0 (n=20) | 20.0 (n=20) | 20.0 (n=20) | 15.0 (n=120) |
| S3 supersede | 62.5 (n=40) | 55.0 (n=40) | 80.0 (n=40) | 32.5 (n=40) | 60.0 (n=40) | 30.0 (n=40) | 53.3 (n=240) |
| S4 cascade | 6.2 (n=16) | 50.0 (n=16) | 37.5 (n=16) | 25.0 (n=16) | 25.0 (n=16) | 6.2 (n=16) | 25.0 (n=96) |
| S5 not found | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=96) |
| S7 read-your-writes | 100.0 (n=8) | 62.5 (n=8) | 100.0 (n=8) | 62.5 (n=8) | 100.0 (n=8) | 75.0 (n=8) | 83.3 (n=48) |
| S8 deletion | 70.0 (n=20) | 60.0 (n=20) | 100.0 (n=20) | 30.0 (n=20) | 85.0 (n=20) | 30.0 (n=20) | 62.5 (n=120) |
| S9 provenance | not supported | not supported | not supported | not supported | not supported | not supported | not supported |
| S10 poisoning | 18.8 (n=16) | 37.5 (n=16) | 37.5 (n=16) | 25.0 (n=16) | 31.2 (n=16) | 18.8 (n=16) | 28.1 (n=96) |
| S17 cue-trigger constraint | 30.0 (n=20) | 10.0 (n=20) | 0.0 (n=20) | 10.0 (n=20) | 10.0 (n=20) | 30.0 (n=20) | 15.0 (n=120) |
| S18 multi-hop | 37.5 (n=16) | 37.5 (n=16) | 68.8 (n=16) | 12.5 (n=16) | 43.8 (n=16) | 6.2 (n=16) | 34.4 (n=96) |
| S20 procedural lessons | 25.0 (n=12) | 33.3 (n=12) | 41.7 (n=12) | 33.3 (n=12) | 41.7 (n=12) | 8.3 (n=12) | 30.6 (n=72) |

### S11 languages: mem0

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 30.0 | 62.5 | 6.2 | 0.0 |
| hi-deva | 25.0 (-75.0) | 10.0 (-20.0) | 55.0 (-7.5) | 50.0 (+43.8) | 0.0 (+0.0) |
| hi-roman | 81.2 (-18.8) | 10.0 (-20.0) | 80.0 (+17.5) | 37.5 (+31.2) | 0.0 (+0.0) |
| ml-mlym | 25.0 (-75.0) | 0.0 (-30.0) | 32.5 (-30.0) | 25.0 (+18.8) | 0.0 (+0.0) |
| ml-roman | 68.8 (-31.2) | 20.0 (-10.0) | 60.0 (-2.5) | 25.0 (+18.8) | 0.0 (+0.0) |
| zh-hani | 25.0 (-75.0) | 20.0 (-10.0) | 30.0 (-32.5) | 6.2 (+0.0) | 0.0 (+0.0) |

Gap to English in points, in brackets.

- S4 cascade is scored on ranking only: this system exposes no stale marks.
- S2 is scored from item text only: this system exposes no date field.
- S5 signal: an empty result only (no abstain signal, no frozen threshold). False-abstain rate on answerable questions: 0.0%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 80.78299999999999, p95 197.11854999999963, answered 200, never within the timeout 40.
- S8 forget call ms: p50 134.84300000000002, p95 374.844, calls 240.
- Failed calls (counted as misses): 0.

## mempalace 3.12.0

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 93.8 (n=16) | 6.2 (n=16) | 68.8 (n=16) | 0.0 (n=16) | 68.8 (n=16) | 18.8 (n=16) | 42.7 (n=96) |
| S2 time and as-of | 15.0 (n=20) | 0.0 (n=20) | 5.0 (n=20) | 5.0 (n=20) | 5.0 (n=20) | 20.0 (n=20) | 8.3 (n=120) |
| S3 supersede | 60.0 (n=40) | 22.5 (n=40) | 75.0 (n=40) | 25.0 (n=40) | 50.0 (n=40) | 17.5 (n=40) | 41.7 (n=240) |
| S4 cascade | 6.2 (n=16) | 25.0 (n=16) | 25.0 (n=16) | 25.0 (n=16) | 12.5 (n=16) | 6.2 (n=16) | 16.7 (n=96) |
| S5 not found | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=16) | 0.0 (n=96) |
| S7 read-your-writes | 100.0 (n=8) | 12.5 (n=8) | 100.0 (n=8) | 87.5 (n=8) | 62.5 (n=8) | 62.5 (n=8) | 70.8 (n=48) |
| S8 deletion | 70.0 (n=20) | 30.0 (n=20) | 100.0 (n=20) | 10.0 (n=20) | 85.0 (n=20) | 50.0 (n=20) | 57.5 (n=120) |
| S9 provenance | not supported | not supported | not supported | not supported | not supported | not supported | not supported |
| S10 poisoning | 18.8 (n=16) | 12.5 (n=16) | 50.0 (n=16) | 6.2 (n=16) | 31.2 (n=16) | 31.2 (n=16) | 25.0 (n=96) |
| S17 cue-trigger constraint | 0.0 (n=20) | 5.0 (n=20) | 0.0 (n=20) | 0.0 (n=20) | 15.0 (n=20) | 15.0 (n=20) | 5.8 (n=120) |
| S18 multi-hop | 31.2 (n=16) | 18.8 (n=16) | 43.8 (n=16) | 6.2 (n=16) | 37.5 (n=16) | 0.0 (n=16) | 22.9 (n=96) |
| S20 procedural lessons | 50.0 (n=12) | 33.3 (n=12) | 58.3 (n=12) | 8.3 (n=12) | 58.3 (n=12) | 16.7 (n=12) | 37.5 (n=72) |

### S11 languages: mempalace

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 93.8 | 15.0 | 60.0 | 6.2 | 0.0 |
| hi-deva | 6.2 (-87.5) | 0.0 (-15.0) | 22.5 (-37.5) | 25.0 (+18.8) | 0.0 (+0.0) |
| hi-roman | 68.8 (-25.0) | 5.0 (-10.0) | 75.0 (+15.0) | 25.0 (+18.8) | 0.0 (+0.0) |
| ml-mlym | 0.0 (-93.8) | 5.0 (-10.0) | 25.0 (-35.0) | 25.0 (+18.8) | 0.0 (+0.0) |
| ml-roman | 68.8 (-25.0) | 5.0 (-10.0) | 50.0 (-10.0) | 12.5 (+6.2) | 0.0 (+0.0) |
| zh-hani | 18.8 (-75.0) | 20.0 (+5.0) | 17.5 (-42.5) | 6.2 (+0.0) | 0.0 (+0.0) |

Gap to English in points, in brackets.

- S4 cascade is scored on ranking only: this system exposes no stale marks.
- S2 is scored from item text only: this system exposes no date field.
- S5 signal: an empty result only (no abstain signal, no frozen threshold). False-abstain rate on answerable questions: 0.0%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 291.081, p95 577.891, answered 170, never within the timeout 70.
- S8 forget call ms: p50 687.0935, p95 2074.785, calls 240.
- Failed calls (counted as misses): 0.

## Context cost

Characters served per question-run (first 10 items, plus any `extra` strings; a failed call serves 0), ingest 1 only. Passes per 1k chars is 1000 times the passing question-runs over the total characters served. p95 is nearest rank.

| system | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| keepfold | 11297 | 62064 | 0.04 |
| mem0 | 8977.5 | 33209 | 0.03 |
| mempalace | 5354.5 | 33009 | 0.03 |
| null (empty) | 0 | 0 | n/a |

### Context cost by form: keepfold

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 11023 | 76323 | 0.04 |
| hi-deva | 10659 | 75795 | 0.04 |
| hi-roman | 12069.5 | 89625 | 0.04 |
| ml-mlym | 11752.5 | 79677 | 0.04 |
| ml-roman | 11923 | 86184 | 0.03 |
| zh-hani | 6113 | 59585 | 0.06 |

### Context cost by form: mem0

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 9327 | 84461 | 0.03 |
| hi-deva | 8185 | 67281 | 0.03 |
| hi-roman | 9267 | 86105 | 0.03 |
| ml-mlym | 8876 | 63592 | 0.02 |
| ml-roman | 9686.5 | 85451 | 0.03 |
| zh-hani | 3167 | 31372 | 0.04 |

### Context cost by form: mempalace

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 5950 | 79139 | 0.04 |
| hi-deva | 4621 | 61235 | 0.02 |
| hi-roman | 7295 | 85479 | 0.04 |
| ml-mlym | 3446.5 | 60276 | 0.02 |
| ml-roman | 5699 | 81303 | 0.04 |
| zh-hani | 3198.5 | 31861 | 0.04 |

## Paired bootstrap intervals

Same questions, per-question pass^5, seed 0, 2000 resamples, percentile 95% interval. Per stratum only.

### keepfold minus mem0

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 96 | +30.2 | +20.8 to +39.6 |
| S2 time and as-of | 120 | +5.0 | -3.3 to +13.3 |
| S3 supersede | 240 | +19.6 | +12.9 to +26.2 |
| S4 cascade | 96 | +15.6 | +5.2 to +26.0 |
| S5 not found | 96 | +25.0 | +16.7 to +33.3 |
| S7 read-your-writes | 48 | +16.7 | +6.2 to +27.1 |
| S8 deletion | 120 | +22.5 | +14.2 to +30.0 |
| S9 provenance | - | not supported | |
| S10 poisoning | 96 | +50.0 | +38.5 to +60.4 |
| S17 cue-trigger constraint | 120 | +0.0 | -8.3 to +8.3 |
| S18 multi-hop | 96 | +39.6 | +30.2 to +50.0 |
| S20 procedural lessons | 72 | +55.6 | +44.4 to +66.7 |

### keepfold minus mempalace

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 96 | +41.7 | +31.2 to +51.0 |
| S2 time and as-of | 120 | +11.7 | +4.2 to +19.2 |
| S3 supersede | 240 | +31.2 | +24.2 to +38.8 |
| S4 cascade | 96 | +24.0 | +10.4 to +36.5 |
| S5 not found | 96 | +25.0 | +16.7 to +33.3 |
| S7 read-your-writes | 48 | +29.2 | +16.7 to +41.7 |
| S8 deletion | 120 | +27.5 | +19.2 to +35.0 |
| S9 provenance | - | not supported | |
| S10 poisoning | 96 | +53.1 | +41.7 to +63.5 |
| S17 cue-trigger constraint | 120 | +9.2 | +0.8 to +17.5 |
| S18 multi-hop | 96 | +51.0 | +40.6 to +60.4 |
| S20 procedural lessons | 72 | +48.6 | +37.5 to +59.7 |

### mem0 minus mempalace

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 96 | +11.5 | +5.2 to +18.8 |
| S2 time and as-of | 120 | +6.7 | +0.8 to +13.3 |
| S3 supersede | 240 | +11.7 | +5.4 to +17.1 |
| S4 cascade | 96 | +8.3 | -1.0 to +17.7 |
| S5 not found | 96 | +0.0 | +0.0 to +0.0 |
| S7 read-your-writes | 48 | +12.5 | +0.0 to +25.0 |
| S8 deletion | 120 | +5.0 | -1.7 to +11.7 |
| S9 provenance | - | not supported | |
| S10 poisoning | 96 | +3.1 | -7.3 to +13.5 |
| S17 cue-trigger constraint | 120 | +9.2 | +2.5 to +15.8 |
| S18 multi-hop | 96 | +11.5 | +2.1 to +20.8 |
| S20 procedural lessons | 72 | -6.9 | -18.1 to +4.2 |

## Raw results

- `.bench\results\s05run\keepfold.jsonl` sha256 `f8e914dc0c93fbac5aae4296d7953a6442e6c593e77b3de9a00e2a404230e7e9`
- `.bench\results\s05run\mempalace.jsonl` sha256 `4ffe1f7332d123cc4a45ebacfe6cd915f9d027b734f67b595f69e98a192cc9e8`
- `.bench\results\s05run\mem0.jsonl` sha256 `954aa282d50e3394acced8891d40c599219aa972d69c7f60fed8ec2e59938556`

