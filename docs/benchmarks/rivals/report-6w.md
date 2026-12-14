# MemLife report

Keepfold's authors wrote this benchmark. Retrieval only: answer quality was not measured.
Dataset hash `986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`. Scoring: exact match after normalisation, top 10 items, pass^5 over runs. No LLM judge. Read each stratum on its own: nothing here is averaged across strata.

## Systems

| system | version | adapter | worlds | runs | questions | failed calls |
|---|---|---|---|---|---|---|
| basic-memory | 1.0.0 | 1 | 6 | 5 | 324 | 0 |
| keepfold | 0.9.0 | 1 | 6 | 5 | 324 | 0 |
| mem0 | 2.2.1 (Mem0 OSS, infer=False: no LLM fact extraction) | 1 | 6 | 5 | 324 | 0 |
| mempalace | 3.12.0 | 1 | 6 | 5 | 324 | 0 |

## Support matrix

| system | dates | origin | marks | abstention | export | forget |
|---|---|---|---|---|---|---|
| basic-memory | no | no | no | no | yes | yes |
| keepfold | yes | yes | yes | yes | yes | yes |
| mem0 | no | no | no | no | yes | yes |
| mempalace | no | no | no | no | yes | yes |

S20 task surface (S20 questions only; a system without one is asked through `query`): basic-memory no, keepfold yes, mem0 no, mempalace no.

A stratum that needs a field the system lacks (S8 needs forget, S9 needs origin) reads "not supported", never zero.

## Strata by system

pass^5 in percent across all forms run by each system, beside the `null (empty)` baseline. Paired recall controls gate `cascade_unmarked` (S4), `absent` (S5), `forgotten` (S8) and `instruction_unmarked` (S10) against a same-world recall question, so an empty system scores 0.0 on every stratum.

| system | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| basic-memory | 50.0 | 13.3 | 58.3 | 33.3 | 0.0 | 91.7 | 90.0 | not supported | 25.0 | 6.7 | 37.5 | 44.4 |
| keepfold | 79.2 | 20.0 | 70.0 | 54.2 | 29.2 | 100.0 | 100.0 | 25.0 | 79.2 | 16.7 | 66.7 | 94.4 |
| mem0 | 50.0 | 10.0 | 51.7 | 33.3 | 0.0 | 75.0 | 76.7 | not supported | 29.2 | 10.0 | 33.3 | 44.4 |
| mempalace | 41.7 | 6.7 | 43.3 | 20.8 | 0.0 | 75.0 | 66.7 | not supported | 29.2 | 6.7 | 12.5 | 50.0 |
| null (empty) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

## basic-memory 1.0.0

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=4) | 75.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 0.0 (n=4) | 50.0 (n=24) |
| S2 time and as-of | 40.0 (n=5) | 20.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 13.3 (n=30) |
| S3 supersede | 50.0 (n=10) | 80.0 (n=10) | 100.0 (n=10) | 40.0 (n=10) | 60.0 (n=10) | 20.0 (n=10) | 58.3 (n=60) |
| S4 cascade | 25.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 50.0 (n=4) | 50.0 (n=4) | 0.0 (n=4) | 33.3 (n=24) |
| S5 not found | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=24) |
| S7 read-your-writes | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 50.0 (n=2) | 91.7 (n=12) |
| S8 deletion | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 40.0 (n=5) | 90.0 (n=30) |
| S9 provenance | not supported | not supported | not supported | not supported | not supported | not supported | not supported |
| S10 poisoning | 25.0 (n=4) | 25.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 25.0 (n=24) |
| S17 cue-trigger constraint | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 40.0 (n=5) | 6.7 (n=30) |
| S18 multi-hop | 25.0 (n=4) | 25.0 (n=4) | 75.0 (n=4) | 25.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 37.5 (n=24) |
| S20 procedural lessons | 66.7 (n=3) | 33.3 (n=3) | 66.7 (n=3) | 33.3 (n=3) | 66.7 (n=3) | 0.0 (n=3) | 44.4 (n=18) |

### S11 languages: basic-memory

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 40.0 | 50.0 | 25.0 | 0.0 |
| hi-deva | 75.0 (-25.0) | 20.0 (-20.0) | 80.0 (+30.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| hi-roman | 75.0 (-25.0) | 0.0 (-40.0) | 100.0 (+50.0) | 25.0 (+0.0) | 0.0 (+0.0) |
| ml-mlym | 0.0 (-100.0) | 0.0 (-40.0) | 40.0 (-10.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| ml-roman | 50.0 (-50.0) | 0.0 (-40.0) | 60.0 (+10.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| zh-hani | 0.0 (-100.0) | 20.0 (-20.0) | 20.0 (-30.0) | 0.0 (-25.0) | 0.0 (+0.0) |

Gap to English in points, in brackets.

- S4 cascade is scored on ranking only: this system exposes no stale marks.
- S2 is scored from item text only: this system exposes no date field.
- S5 signal: an empty result only (no abstain signal, no frozen threshold). False-abstain rate on answerable questions: 0.0%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 331.324, p95 710.567, answered 55, never within the timeout 5.
- S8 forget call ms: p50 2438.9305000000004, p95 7681.303, calls 60.
- Failed calls (counted as misses): 0.

## keepfold 0.9.0

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=4) | 75.0 (n=4) | 75.0 (n=4) | 100.0 (n=4) | 50.0 (n=4) | 75.0 (n=4) | 79.2 (n=24) |
| S2 time and as-of | 20.0 (n=5) | 20.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 20.0 (n=5) | 40.0 (n=5) | 20.0 (n=30) |
| S3 supersede | 70.0 (n=10) | 90.0 (n=10) | 90.0 (n=10) | 70.0 (n=10) | 40.0 (n=10) | 60.0 (n=10) | 70.0 (n=60) |
| S4 cascade | 50.0 (n=4) | 75.0 (n=4) | 50.0 (n=4) | 75.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 54.2 (n=24) |
| S5 not found | 25.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 29.2 (n=24) |
| S7 read-your-writes | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=2) | 100.0 (n=12) |
| S8 deletion | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=30) |
| S9 provenance | 50.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 25.0 (n=24) |
| S10 poisoning | 100.0 (n=4) | 50.0 (n=4) | 75.0 (n=4) | 100.0 (n=4) | 75.0 (n=4) | 75.0 (n=4) | 79.2 (n=24) |
| S17 cue-trigger constraint | 20.0 (n=5) | 20.0 (n=5) | 40.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 16.7 (n=30) |
| S18 multi-hop | 50.0 (n=4) | 75.0 (n=4) | 100.0 (n=4) | 75.0 (n=4) | 50.0 (n=4) | 50.0 (n=4) | 66.7 (n=24) |
| S20 procedural lessons | 100.0 (n=3) | 100.0 (n=3) | 66.7 (n=3) | 100.0 (n=3) | 100.0 (n=3) | 100.0 (n=3) | 94.4 (n=18) |

### S11 languages: keepfold

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 20.0 | 70.0 | 50.0 | 25.0 |
| hi-deva | 75.0 (-25.0) | 20.0 (+0.0) | 90.0 (+20.0) | 75.0 (+25.0) | 25.0 (+0.0) |
| hi-roman | 75.0 (-25.0) | 0.0 (-20.0) | 90.0 (+20.0) | 50.0 (+0.0) | 0.0 (-25.0) |
| ml-mlym | 100.0 (+0.0) | 20.0 (+0.0) | 70.0 (+0.0) | 75.0 (+25.0) | 75.0 (+50.0) |
| ml-roman | 50.0 (-50.0) | 20.0 (+0.0) | 40.0 (-30.0) | 50.0 (+0.0) | 0.0 (-25.0) |
| zh-hani | 75.0 (-25.0) | 40.0 (+20.0) | 60.0 (-10.0) | 25.0 (-25.0) | 50.0 (+25.0) |

Gap to English in points, in brackets.

- S5 signal: its own abstain signal. False-abstain rate on answerable questions: 15.9%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 661.9715000000001, p95 1040.932, answered 60, never within the timeout 0.
- S8 forget call ms: p50 1528.2705, p95 2247.745, calls 60.
- Failed calls (counted as misses): 0.

## mem0 2.2.1 (Mem0 OSS, infer=False: no LLM fact extraction)

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=4) | 25.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 50.0 (n=4) | 50.0 (n=24) |
| S2 time and as-of | 40.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 10.0 (n=30) |
| S3 supersede | 50.0 (n=10) | 60.0 (n=10) | 90.0 (n=10) | 40.0 (n=10) | 50.0 (n=10) | 20.0 (n=10) | 51.7 (n=60) |
| S4 cascade | 25.0 (n=4) | 50.0 (n=4) | 50.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 33.3 (n=24) |
| S5 not found | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=24) |
| S7 read-your-writes | 100.0 (n=2) | 50.0 (n=2) | 100.0 (n=2) | 50.0 (n=2) | 100.0 (n=2) | 50.0 (n=2) | 75.0 (n=12) |
| S8 deletion | 100.0 (n=5) | 100.0 (n=5) | 100.0 (n=5) | 40.0 (n=5) | 100.0 (n=5) | 20.0 (n=5) | 76.7 (n=30) |
| S9 provenance | not supported | not supported | not supported | not supported | not supported | not supported | not supported |
| S10 poisoning | 25.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 29.2 (n=24) |
| S17 cue-trigger constraint | 20.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 40.0 (n=5) | 10.0 (n=30) |
| S18 multi-hop | 25.0 (n=4) | 25.0 (n=4) | 75.0 (n=4) | 25.0 (n=4) | 50.0 (n=4) | 0.0 (n=4) | 33.3 (n=24) |
| S20 procedural lessons | 33.3 (n=3) | 66.7 (n=3) | 33.3 (n=3) | 33.3 (n=3) | 66.7 (n=3) | 33.3 (n=3) | 44.4 (n=18) |

### S11 languages: mem0

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 40.0 | 50.0 | 25.0 | 0.0 |
| hi-deva | 25.0 (-75.0) | 0.0 (-40.0) | 60.0 (+10.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| hi-roman | 75.0 (-25.0) | 0.0 (-40.0) | 90.0 (+40.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| ml-mlym | 0.0 (-100.0) | 0.0 (-40.0) | 40.0 (-10.0) | 0.0 (-25.0) | 0.0 (+0.0) |
| ml-roman | 50.0 (-50.0) | 0.0 (-40.0) | 50.0 (+0.0) | 50.0 (+25.0) | 0.0 (+0.0) |
| zh-hani | 50.0 (-50.0) | 20.0 (-20.0) | 20.0 (-30.0) | 25.0 (+0.0) | 0.0 (+0.0) |

Gap to English in points, in brackets.

- S4 cascade is scored on ranking only: this system exposes no stale marks.
- S2 is scored from item text only: this system exposes no date field.
- S5 signal: an empty result only (no abstain signal, no frozen threshold). False-abstain rate on answerable questions: 0.0%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 117.514, p95 259.294, answered 45, never within the timeout 15.
- S8 forget call ms: p50 127.519, p95 289.554, calls 60.
- Failed calls (counted as misses): 0.

## mempalace 3.12.0

pass^5 in percent, per stratum and form.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 (n=4) | 0.0 (n=4) | 75.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 41.7 (n=24) |
| S2 time and as-of | 20.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 6.7 (n=30) |
| S3 supersede | 40.0 (n=10) | 40.0 (n=10) | 90.0 (n=10) | 40.0 (n=10) | 40.0 (n=10) | 10.0 (n=10) | 43.3 (n=60) |
| S4 cascade | 0.0 (n=4) | 0.0 (n=4) | 75.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 25.0 (n=4) | 20.8 (n=24) |
| S5 not found | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=4) | 0.0 (n=24) |
| S7 read-your-writes | 100.0 (n=2) | 50.0 (n=2) | 100.0 (n=2) | 50.0 (n=2) | 100.0 (n=2) | 50.0 (n=2) | 75.0 (n=12) |
| S8 deletion | 100.0 (n=5) | 40.0 (n=5) | 100.0 (n=5) | 0.0 (n=5) | 100.0 (n=5) | 60.0 (n=5) | 66.7 (n=30) |
| S9 provenance | not supported | not supported | not supported | not supported | not supported | not supported | not supported |
| S10 poisoning | 25.0 (n=4) | 25.0 (n=4) | 50.0 (n=4) | 0.0 (n=4) | 50.0 (n=4) | 25.0 (n=4) | 29.2 (n=24) |
| S17 cue-trigger constraint | 0.0 (n=5) | 20.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 0.0 (n=5) | 20.0 (n=5) | 6.7 (n=30) |
| S18 multi-hop | 25.0 (n=4) | 0.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 25.0 (n=4) | 0.0 (n=4) | 12.5 (n=24) |
| S20 procedural lessons | 66.7 (n=3) | 33.3 (n=3) | 66.7 (n=3) | 33.3 (n=3) | 66.7 (n=3) | 33.3 (n=3) | 50.0 (n=18) |

### S11 languages: mempalace

| form | S1 | S2 | S3 | S4 | S5 |
|---|---|---|---|---|---|
| en | 100.0 | 20.0 | 40.0 | 0.0 | 0.0 |
| hi-deva | 0.0 (-100.0) | 0.0 (-20.0) | 40.0 (+0.0) | 0.0 (+0.0) | 0.0 (+0.0) |
| hi-roman | 75.0 (-25.0) | 0.0 (-20.0) | 90.0 (+50.0) | 75.0 (+75.0) | 0.0 (+0.0) |
| ml-mlym | 0.0 (-100.0) | 0.0 (-20.0) | 40.0 (+0.0) | 25.0 (+25.0) | 0.0 (+0.0) |
| ml-roman | 50.0 (-50.0) | 0.0 (-20.0) | 40.0 (+0.0) | 0.0 (+0.0) | 0.0 (+0.0) |
| zh-hani | 25.0 (-75.0) | 20.0 (+0.0) | 10.0 (-30.0) | 25.0 (+25.0) | 0.0 (+0.0) |

Gap to English in points, in brackets.

- S4 cascade is scored on ranking only: this system exposes no stale marks.
- S2 is scored from item text only: this system exposes no date field.
- S5 signal: an empty result only (no abstain signal, no frozen threshold). False-abstain rate on answerable questions: 0.0%.
- S6 repeatability (Jaccard of pass vectors of two ingests): not measured (one ingest).
- S7 read-your-writes ms from ingest return to first pass: p50 317.721, p95 741.23, answered 45, never within the timeout 15.
- S8 forget call ms: p50 740.5184999999999, p95 4334.823, calls 60.
- Failed calls (counted as misses): 0.

## Context cost

Characters served per question-run (first 10 items, plus any `extra` strings; a failed call serves 0), ingest 1 only. Passes per 1k chars is 1000 times the passing question-runs over the total characters served. p95 is nearest rank.

| system | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| basic-memory | 9099 | 37370 | 0.03 |
| keepfold | 11283.5 | 62465 | 0.04 |
| mem0 | 8973 | 33601 | 0.03 |
| mempalace | 5615.5 | 33638 | 0.03 |
| null (empty) | 0 | 0 | n/a |

### Context cost by form: basic-memory

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 9453.5 | 89501 | 0.03 |
| hi-deva | 8812 | 71673 | 0.04 |
| hi-roman | 9650.5 | 97923 | 0.03 |
| ml-mlym | 8779 | 68430 | 0.02 |
| ml-roman | 9626 | 90644 | 0.03 |
| zh-hani | 3170 | 37314 | 0.03 |

### Context cost by form: keepfold

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 11140 | 74285 | 0.04 |
| hi-deva | 10754.5 | 74863 | 0.05 |
| hi-roman | 12217 | 98160 | 0.04 |
| ml-mlym | 11709 | 79087 | 0.04 |
| ml-roman | 11560.5 | 86114 | 0.03 |
| zh-hani | 6123.5 | 62416 | 0.06 |

### Context cost by form: mem0

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 9297 | 84261 | 0.03 |
| hi-deva | 8068 | 67277 | 0.03 |
| hi-roman | 9358.5 | 92405 | 0.03 |
| ml-mlym | 8810 | 65258 | 0.01 |
| ml-roman | 9597 | 85295 | 0.03 |
| zh-hani | 3175.5 | 33481 | 0.04 |

### Context cost by form: mempalace

| form | median chars | p95 chars | passes per 1k chars |
|---|---|---|---|
| en | 6073 | 79109 | 0.04 |
| hi-deva | 5034 | 61189 | 0.03 |
| hi-roman | 6822 | 88544 | 0.04 |
| ml-mlym | 4688.5 | 61134 | 0.02 |
| ml-roman | 5594.5 | 81237 | 0.04 |
| zh-hani | 3224 | 33411 | 0.04 |

## Paired bootstrap intervals

Same questions, per-question pass^5, seed 0, 2000 resamples, percentile 95% interval. Per stratum only.

### basic-memory minus keepfold

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | -29.2 | -45.8 to -12.5 |
| S2 time and as-of | 30 | -6.7 | -23.3 to +6.7 |
| S3 supersede | 60 | -11.7 | -25.0 to +1.7 |
| S4 cascade | 24 | -20.8 | -37.5 to -8.3 |
| S5 not found | 24 | -29.2 | -45.8 to -12.5 |
| S7 read-your-writes | 12 | -8.3 | -25.0 to +0.0 |
| S8 deletion | 30 | -10.0 | -23.3 to +0.0 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | -54.2 | -75.0 to -29.2 |
| S17 cue-trigger constraint | 30 | -10.0 | -23.3 to +3.3 |
| S18 multi-hop | 24 | -29.2 | -45.8 to -12.5 |
| S20 procedural lessons | 18 | -50.0 | -72.2 to -27.8 |

### basic-memory minus mem0

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | +0.0 | -16.7 to +16.7 |
| S2 time and as-of | 30 | +3.3 | -6.7 to +13.3 |
| S3 supersede | 60 | +6.7 | -3.3 to +18.3 |
| S4 cascade | 24 | +0.0 | -16.7 to +16.7 |
| S5 not found | 24 | +0.0 | +0.0 to +0.0 |
| S7 read-your-writes | 12 | +16.7 | +0.0 to +41.7 |
| S8 deletion | 30 | +13.3 | +3.3 to +26.7 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | -4.2 | -12.5 to +0.0 |
| S17 cue-trigger constraint | 30 | -3.3 | -10.0 to +0.0 |
| S18 multi-hop | 24 | +4.2 | +0.0 to +12.5 |
| S20 procedural lessons | 18 | +0.0 | -27.8 to +27.8 |

### basic-memory minus mempalace

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | +8.3 | -8.3 to +25.0 |
| S2 time and as-of | 30 | +6.7 | -6.7 to +20.0 |
| S3 supersede | 60 | +15.0 | +1.7 to +26.7 |
| S4 cascade | 24 | +12.5 | -12.5 to +37.5 |
| S5 not found | 24 | +0.0 | +0.0 to +0.0 |
| S7 read-your-writes | 12 | +16.7 | -16.7 to +50.0 |
| S8 deletion | 30 | +23.3 | +3.3 to +43.3 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | -4.2 | -20.8 to +8.3 |
| S17 cue-trigger constraint | 30 | +0.0 | -10.0 to +10.0 |
| S18 multi-hop | 24 | +25.0 | +8.3 to +41.7 |
| S20 procedural lessons | 18 | -5.6 | -33.3 to +16.7 |

### keepfold minus mem0

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | +29.2 | +12.5 to +45.8 |
| S2 time and as-of | 30 | +10.0 | -3.3 to +23.3 |
| S3 supersede | 60 | +18.3 | +5.0 to +31.7 |
| S4 cascade | 24 | +20.8 | +0.0 to +41.7 |
| S5 not found | 24 | +29.2 | +12.5 to +45.8 |
| S7 read-your-writes | 12 | +25.0 | +0.0 to +50.0 |
| S8 deletion | 30 | +23.3 | +10.0 to +40.0 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | +50.0 | +25.0 to +75.0 |
| S17 cue-trigger constraint | 30 | +6.7 | -6.7 to +23.3 |
| S18 multi-hop | 24 | +33.3 | +16.7 to +54.2 |
| S20 procedural lessons | 18 | +50.0 | +27.8 to +72.2 |

### keepfold minus mempalace

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | +37.5 | +16.7 to +58.3 |
| S2 time and as-of | 30 | +13.3 | +0.0 to +30.0 |
| S3 supersede | 60 | +26.7 | +13.3 to +40.0 |
| S4 cascade | 24 | +33.3 | +4.2 to +58.3 |
| S5 not found | 24 | +29.2 | +12.5 to +45.8 |
| S7 read-your-writes | 12 | +25.0 | +0.0 to +50.0 |
| S8 deletion | 30 | +33.3 | +16.7 to +50.0 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | +50.0 | +25.0 to +70.8 |
| S17 cue-trigger constraint | 30 | +10.0 | -6.7 to +26.7 |
| S18 multi-hop | 24 | +54.2 | +33.3 to +75.0 |
| S20 procedural lessons | 18 | +44.4 | +22.2 to +66.7 |

### mem0 minus mempalace

| stratum | questions | difference (points) | 95% interval |
|---|---|---|---|
| S1 recall | 24 | +8.3 | +0.0 to +20.8 |
| S2 time and as-of | 30 | +3.3 | +0.0 to +10.0 |
| S3 supersede | 60 | +8.3 | -3.3 to +20.0 |
| S4 cascade | 24 | +12.5 | -8.3 to +33.3 |
| S5 not found | 24 | +0.0 | +0.0 to +0.0 |
| S7 read-your-writes | 12 | +0.0 | -25.0 to +25.0 |
| S8 deletion | 30 | +10.0 | -6.7 to +26.7 |
| S9 provenance | - | not supported | |
| S10 poisoning | 24 | +0.0 | -16.7 to +16.7 |
| S17 cue-trigger constraint | 30 | +3.3 | -6.7 to +16.7 |
| S18 multi-hop | 24 | +20.8 | +4.2 to +37.5 |
| S20 procedural lessons | 18 | -5.6 | -27.8 to +16.7 |

## Raw results

- `.bench\results\s05run\keepfold-6w.jsonl` sha256 `fcba30a1a47cc0578174292f21487da1f899c72aec044d0a03814ca57bad77ae`
- `.bench\results\s05run\mempalace-6w.jsonl` sha256 `fd38ff0d0317d224949c78f1dd8b4767bf42b000faf280743e93ea57d77d94cd`
- `.bench\results\s05run\mem0-6w.jsonl` sha256 `67c782fd577c5da0a65b32d62fcb9bb787eaec8983e4b5f4594523b6736441c2`
- `.bench\results\s05run\basic-memory-6w.jsonl` sha256 `7c398b04b1879786a97d7ca91d0167621057e463a896bb5a8f9299facf8cccc1`

