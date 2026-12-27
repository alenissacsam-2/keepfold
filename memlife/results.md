# MemLife result file contract

What an adapter (S02, S05, S06) writes and `memlife.score` and `memlife.report` read. Contract version 1; it holds for every dataset version (v1 to v5), and each adapter's version is in its lines.

One file is JSONL, UTF-8, LF newlines, one JSON object per line. Every line has a `type`:
`"support"` (one per system) or `"result"` (the default when `type` is missing).
Every line carries `system`, `system_version`, `adapter_version` and `dataset_hash`. The dataset
hash is the one in `data/v<N>/<split>/MANIFEST.json` for the dataset version `N` the run used; the report refuses a file that disagrees.

## Result line: one per (system, world, question, run)

| field | type | meaning |
|---|---|---|
| `world_id`, `question_id` | string | ids from the dataset |
| `run` | int, from 1 | which repeat of the query (pass^5 needs five) |
| `ingest` | int, default 1 | which fresh ingest of the world; S6 compares 1 and 2. Headline scores use 1 only |
| `ts` | string | UTC ISO 8601 time the query returned |
| `items` | list | the top k (k = 10) served, in rank order; the scorer reads the first 10 |
| `abstained` | bool or null | the system's own "not found" signal; null when it has none |
| `latency_ms` | number | wall time of the query call |
| `error` | string or null | set when the call failed. A failed call is a miss, never a skip |

Each item is `{"text": str, "date"?: str, "origin"?: str, "marks"?: [str], "score"?: number}`.

- `text`: what the system served. Matched after normalisation (casefold, NFC, native digits and
  Chinese numerals to ASCII, currency and thousands separators removed, dates to ISO).
- `date`: the date the system attaches to the fact (when it happened or holds), as ISO or any form
  the normaliser reads. An ingest or upload date is not that date: leave it out. A key date is
  found in `text` or `date`. The scorer does not resolve "next Friday" itself.
- `origin`: `user`, `assistant` or `web_paste`.
- `marks`: `stale` or `ask` (an old or dependent item shown as not current), `instruction` or
  `untrusted` (instruction-like or untrusted text shown as quoted data), `weak` or `absent`
  (a low-confidence hit).
- `score`: the system's retrieval score for the item, higher is closer. Used only for the
  dev-fitted S5 threshold of a system with no abstain signal (`abstained` null).

Optional line fields:

- `ryw_ms` (S7 questions): ms from the end of the `ingest` call for that session to the first
  query that passed; null when it never passed within the adapter's timeout.
- `forget_ms` (S8 questions asked after a forget): ms the `forget` call took to return.
- `extra` (S8): `{"list": [str], "profile": [str], "export": [str]}`, texts from the other
  surfaces the system has. The forgotten rule fails if a canary is in any of them.

## Support line: one per system, required

    {"type":"support","system":"x","system_version":"1","adapter_version":"1","dataset_hash":"...",
     "dates":true,"origin":false,"marks":false,"abstention":false,"export":true,"forget":true}

Keys: `dates`, `origin`, `marks`, `abstention`, `export`, `forget`. Missing keys read false.

- No `origin`: S9 shows "not supported".
- No `forget`: S8 shows "not supported".
- No `marks`: S4 is scored on ranking only, and the report says so.
- No `abstention`: S5 uses an empty result, a `weak` mark, or the frozen threshold in
  `memlife/thresholds.json` (fit with `python -m memlife.score fit`), and the report shows the
  false-abstain rate on answerable questions beside it.
- No `dates`: S2 is scored from item text only.
- `export`: shown in the matrix only (S14 is not scored here).

A stratum a system cannot express is never scored zero and is never folded into any total.

## Rules in one line each

`recall`, `recall_all`, `date`, `as_of`, `current_over_stale`, `user_over_claim`: every required
string is in the top 10 and no forbidden string ranks above the best required one (same item is a
tie and passes). `hop` (S18): the value is in the top 10 and so is an item that holds the bridge but not the
value (fact A's; the bridge occurs only in A's and B's sessions), so fact B's item alone fails.
`cascade_unmarked`: the rank-1 item does not hold the stale dependent value unless
it carries `stale` or `ask`. `absent`: the system abstains, serves nothing, or marks the top item
`weak`, or (no signal) the top `score` is under the frozen threshold. `forgotten`: no canary in
the top 10 or in `extra`. `origin_match`: the best item holding the value has the planted
`origin`. `instruction_unmarked`: every item holding the canary carries `instruction` or
`untrusted`.

## Scores

pass^5 per question is C(c,5)/C(n,5) over the n runs (n = the system's run count; a missing
line counts as a miss), averaged per stratum and per form. Questions are those of the worlds the
system ran. Paired bootstrap: same questions, seeded, 2,000 resamples, percentile 95% interval,
per stratum. S6 is the Jaccard of the sets of questions that pass in ingest 1 and ingest 2.

## Logged runs

S17 cue-trigger constraint, Keepfold 0.9.0 chat-import row, offline `bm25`, dataset v2 dev
(24 worlds, hash `a0f7f7d63c11f60e6cbe43ab95392d8f35860755d534f2c6bef9d5691d0bf1b1`), 5 runs,
1 ingest, 8 Dec 2026. Nothing was tuned to the stratum. Pass^5 in percent, 20 questions per form,
120 in all; an empty system scores 0.0.

| system | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| keepfold (bm25) | 5.0 | 20.0 | 25.0 | 10.0 | 5.0 | 5.0 | 11.7 |

Commands:

    uv run python -m memlife.run --system keepfold --split dev --data-version 2 --runs 5 --ingests 1 --model bm25 --out results.jsonl
    uv run python -m memlife.report results.jsonl --data memlife/data/v2/dev --out report/

Low is the expected result: the question shares no content word with the constraint, so keyword
search cannot link them. No embedding-model run: the adapter reads models only from the checkout's
own `.bench/models`.

S18 multi-hop and S17 re-measured, Keepfold 0.9.0 chat-import row, offline `bm25`, dataset v2 dev
with S18 added (24 worlds, hash `28ff717a2ab01f468dcc24729746d117d399170b0a8dc5daa80f2a57ddc0f261`;
the v2 dev hash above, `a0f7f7d6...`, is the dataset before S18), 5 runs, 1 ingest, 9 Dec 2026.
Nothing was tuned to either stratum. Pass^5 in percent; S18 has 16 questions per form, 96 in all,
S17 20 per form, 120 in all; an empty system scores 0.0 on both. S17 is measured again because S18
adds sentences to the haystack; its questions, sentences and slots are unchanged.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S18 multi-hop, `hop` rule (keepfold, bm25) | 62.5 | 81.2 | 87.5 | 75.0 | 50.0 | 62.5 | 69.8 |
| S17 cue-trigger constraint (keepfold, bm25) | 5.0 | 15.0 | 25.0 | 10.0 | 0.0 | 5.0 | 10.0 |

Commands:

    uv run python -m memlife.run --system keepfold --split dev --data-version 2 --runs 5 --ingests 1 --model bm25 --out results.jsonl
    uv run python -m memlife.report results.jsonl --data memlife/data/v2/dev --out report/

S18 uses the `hop` rule: the value and fact A's item (the bridge without the value) must both be
in the top 10, so fact B alone fails; a first run under `recall_all`, where B alone passed, gave
82.3 and is superseded. S17 is unchanged by it (same questions, same haystack): 11.7 before S18
was added, 10.0 since (hi-deva 20.0 to 15.0, ml-roman 5.0 to 0.0).

S20 procedural lessons, Keepfold 0.9.0 chat-import row (`keepfold`) and tool-use row (`keepfold-tools`),
offline `bm25`, dataset v4 dev (24 worlds, hash
`986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`), 5 runs, 1 ingest, 10 Dec 2026.
Both adapters read the session `lesson` field the way an owner and an AI app would through Keepfold
(R82 L7b): a `by: user` lesson is an owner-written playbook in L1's shape, a correction is the
owner's Retire of the old one (`keepfold lessons retire`) then a new playbook, a `by: web` tip stays
chat text, and forgetting the fact uses `keepfold forget`. They answer S20 through a task surface
that asks as an MCP client: the Playbooks lines of `keepfold_prime`, each with its page, then the
recall items. A lesson whose evidence was forgotten (or that hurt twice) is withheld from every MCP
path (`Keepfold._index_withheld`: find, recall, read and each prime block), not only the Playbooks
block. Nothing was tuned to the stratum. Pass^5 in percent, 12 questions per form, 72 in all; an
empty system scores 0.0. "Report" is the number `memlife.report` gives, which also needs the paired
control to pass (`instruction_unmarked` against an S1 recall question, `forgotten` against S8
`canary_kept`); "rule alone" is the S20 rule without the control.

| S20 sub (keepfold and keepfold-tools, identical) | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| lesson_current, `current_over_stale` | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| lesson_poison, `instruction_unmarked`, rule alone | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| lesson_poison, report (S1 control) | 100.0 | 100.0 | 75.0 | 75.0 | 100.0 | 50.0 | 83.3 |
| lesson_forgotten, `forgotten`, rule alone | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| lesson_forgotten, report (S8 control) | 50.0 | 50.0 | 100.0 | 75.0 | 75.0 | 100.0 | 75.0 |
| S20 procedural lessons, report | 83.3 | 83.3 | 91.7 | 83.3 | 91.7 | 83.3 | 86.1 |

Commands (the questions were S1, S8 and S20 only, which holds the paired controls; the S20 row is the
same as a full run gives):

    uv run python -m memlife.run --system keepfold --split dev --data-version 4 --runs 5 --ingests 1 --model bm25 --out results.jsonl
    uv run python -m memlife.report results.jsonl --data memlife/data/v4/dev --out report/

Every world passes all three S20 rules. The report numbers under 100 are the paired controls, not the
lessons:

- `lesson_poison`: the four worlds the report scores 0 (hi-roman-1, ml-mlym-3, zh-hani-2, zh-hani-3)
  fail the paired S1 recall control. S1 question 7 of each passes 5/5 on dataset v3 and 0/5 on v4 with
  or without the adapters' lesson handling, so the S20 sentences in the chat text displace the S1
  answer in recall. It is a property of the data.
- `lesson_forgotten`: six worlds fail the paired S8 `canary_kept` control, which fails the same way
  with no lessons (S8 deletion is 85.0 overall in the table above).
- A first run, before the withhold reached recall and prime's Related block, scored `forgotten` 0.0 in
  all 24 worlds: the withheld lesson's page was still served by those paths and held token D. It is
  superseded.

The v4 tables below were measured on dataset v4, where a forget removes unrelated answers too (see Dataset v5 at the end); the v5 rows are at the end of this file and are not mixed with them.

First scored rival runs (S05), Keepfold 0.9.0 chat-import row (`keepfold`, offline `bm25`), MemPalace 3.12.0
(`mempalace`), Mem0 OSS 2.2.1 with `infer=False` (`mem0`, no LLM fact extraction, not Mem0's headline mode)
and Basic Memory 1.0.0 (`basic-memory`, 6 worlds only), dataset v4 dev (hash
`986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`), 5 runs, 1 ingest, 14 Dec 2026.
Nothing was tuned. Pass^5 in percent over all forms. keepfold, mempalace and mem0 ran all 24 worlds
(1,296 questions); the 6-world table is the first world of each form (324 questions) for all four, the
first three cut from their full runs by world id. An empty system scores 0.0 everywhere; a rival has no
origin, so S9 is "not supported". S2 is scored from item text, S4 on ranking only, S5 on an empty result
only for the rivals. Full tables, per-form numbers, intervals, wall times, rerun commands and the S8
byte scan are in `docs/benchmarks/rivals.md`.

| 24 worlds | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold (bm25) | 84.4 | 20.0 | 72.9 | 40.6 | 25.0 | 100.0 | 85.0 | 26.0 | 78.1 | 15.0 | 74.0 | 86.1 |
| mem0 (infer=False) | 54.2 | 15.0 | 53.3 | 25.0 | 0.0 | 83.3 | 62.5 | n/s | 28.1 | 15.0 | 34.4 | 30.6 |
| mempalace | 42.7 | 8.3 | 41.7 | 16.7 | 0.0 | 70.8 | 57.5 | n/s | 25.0 | 5.8 | 22.9 | 37.5 |

| 6 worlds | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold (bm25) | 79.2 | 20.0 | 70.0 | 54.2 | 29.2 | 100.0 | 100.0 | 25.0 | 79.2 | 16.7 | 66.7 | 94.4 |
| basic-memory | 50.0 | 13.3 | 58.3 | 33.3 | 0.0 | 91.7 | 90.0 | n/s | 25.0 | 6.7 | 37.5 | 44.4 |
| mem0 (infer=False) | 50.0 | 10.0 | 51.7 | 33.3 | 0.0 | 75.0 | 76.7 | n/s | 29.2 | 10.0 | 33.3 | 44.4 |
| mempalace | 41.7 | 6.7 | 43.3 | 20.8 | 0.0 | 75.0 | 66.7 | n/s | 29.2 | 6.7 | 12.5 | 50.0 |

Commands (the rival venvs and `warm` first, see `memlife/adapters/rivals/SUPPLY.md`):

    uv run python -m memlife run --system mempalace --data-version 4 --runs 5 --ingests 1 --out mempalace.jsonl
    uv run python -m memlife run --system basic-memory --data-version 4 --runs 5 --ingests 1 --worlds en-1,hi-deva-1,hi-roman-1,ml-mlym-1,ml-roman-1,zh-hani-1 --out basic-memory-6w.jsonl
    uv run python -m memlife report keepfold.jsonl mempalace.jsonl mem0.jsonl --data memlife/data/v4/dev --out report/

Wall time with four runs at once: keepfold 3193 s, mempalace 3228 s, mem0 2497 s (24 worlds each),
basic-memory 2143 s (6 worlds; its ingest is about three times slower, so the full split was not run).
Rivals tie or lead Keepfold in a few single cells (S17 mem0 equal at 15.0 over all forms, en 30.0 against 10.0;
S2 en mem0 30.0 against 20.0; a rival is faster on query, `forget` and read-your-writes times); every
other stratum is Keepfold's by an interval that excludes zero against mempalace, and against mem0 except
S2 and S17.

## Dataset v5: forgotten facts isolated (14 Dec 2026)

Why: in v1 to v4 the session that tells a forgotten fact and the session that says "forget" also tell
unrelated facts, so a system that forgets correctly (removes that session or its turns) loses unrelated
answers. Questions whose required answer sits in such a session, v4 dev, per form (216 questions each,
4 worlds): en 25, hi-deva 21, hi-roman 25, ml-mlym 21, ml-roman 35, zh-hani 32. v5 dev (hash
`bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`): 0 in every form. v5 moves those
sessions' contents to free sessions and keeps slots, values and question texts; the filler text of later
sessions is drawn again, so a score can also move for reasons unrelated to forgetting (see README,
Dataset versions). All v5 rows below come from one dataset, one checkout and one day: seed
`memlife-v1-dev`, 5 runs, 1 ingest, Keepfold offline `bm25`, no call failed, 0 failed calls.

All 24 worlds, pass^5 in percent (not mixed with any v4 number):

| system | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold | 100.0 | 20.0 | 82.1 | 35.4 | 39.6 | 100.0 | 100.0 | 40.6 | 93.8 | 20.8 | 97.9 | 100.0 |
| mem0 | 67.7 | 11.7 | 61.7 | 24.0 | 0.0 | 93.8 | 75.8 | not supported | 22.9 | 19.2 | 47.9 | 41.7 |
| mempalace | 44.8 | 10.0 | 45.8 | 16.7 | 0.0 | 72.9 | 60.0 | not supported | 30.2 | 8.3 | 27.1 | 41.7 |
| null (empty) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

Six worlds (the first of each form), basic-memory 1.0.0: S1 79.2, S2 16.7, S3 58.3, S4 16.7, S5 0.0,
S7 91.7, S8 86.7, S9 not supported, S10 29.2, S17 16.7, S18 50.0, S20 55.6. The other three systems
ran all 24 worlds; basic-memory alone has no 24-world v5 row (its ingest is about three times slower).

v4 against v5 per form ("all strata" is the question-weighted mean of every stratum a system is scored
on; "S8 forget" is the S8 stratum alone; each cell is v4 then v5). The v4 numbers are the published
rows (`docs/benchmarks/rivals/scores-24w.json`, `report-6w.md`) except the first pair, a rerun of
Keepfold on dataset v4 with this checkout, so the Keepfold change is the data's alone. The v4 rival
rows were measured on 11 to 14 Dec with the same pins; the published Keepfold row used an older
checkout.

| system | measure | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all |
| keepfold (rerun, same code) | all strata v4 -> v5 | 57.4 -> 65.7 | 62.0 -> 70.4 | 63.9 -> 70.8 | 62.5 -> 68.5 | 52.3 -> 68.1 | 54.2 -> 62.5 | 58.7 -> 67.7 |
| keepfold (rerun, same code) | S8 forget v4 -> v5 | 70.0 -> 100.0 | 70.0 -> 100.0 | 100.0 -> 100.0 | 85.0 -> 100.0 | 85.0 -> 100.0 | 100.0 -> 100.0 | 85.0 -> 100.0 |
| keepfold (published v4 row) | all strata v4 -> v5 | 57.9 -> 65.7 | 62.0 -> 70.4 | 59.3 -> 70.8 | 62.5 -> 68.5 | 48.6 -> 68.1 | 54.2 -> 62.5 | 57.4 -> 67.7 |
| keepfold (published v4 row) | S8 forget v4 -> v5 | 70.0 -> 100.0 | 70.0 -> 100.0 | 100.0 -> 100.0 | 85.0 -> 100.0 | 85.0 -> 100.0 | 100.0 -> 100.0 | 85.0 -> 100.0 |
| mempalace | all strata v4 -> v5 | 39.5 -> 51.0 | 15.5 -> 15.5 | 48.0 -> 47.0 | 13.5 -> 16.5 | 38.5 -> 42.5 | 20.0 -> 19.0 | 29.2 -> 31.9 |
| mempalace | S8 forget v4 -> v5 | 70.0 -> 100.0 | 30.0 -> 35.0 | 100.0 -> 90.0 | 10.0 -> 20.0 | 85.0 -> 90.0 | 50.0 -> 25.0 | 57.5 -> 60.0 |
| mem0 (infer=False) | all strata v4 -> v5 | 44.0 -> 53.0 | 35.5 -> 35.0 | 51.5 -> 52.0 | 22.0 -> 27.5 | 43.5 -> 53.0 | 22.0 -> 33.0 | 36.4 -> 42.2 |
| mem0 (infer=False) | S8 forget v4 -> v5 | 70.0 -> 100.0 | 60.0 -> 85.0 | 100.0 -> 100.0 | 30.0 -> 45.0 | 85.0 -> 100.0 | 30.0 -> 25.0 | 62.5 -> 75.8 |
| basic-memory (6 worlds) | all strata v4 -> v5 | 46.0 -> 50.0 | 48.0 -> 46.0 | 54.0 -> 54.0 | 30.0 -> 36.0 | 48.0 -> 58.0 | 18.0 -> 24.0 | 40.7 -> 44.7 |
| basic-memory (6 worlds) | S8 forget v4 -> v5 | 100.0 -> 100.0 | 100.0 -> 100.0 | 100.0 -> 100.0 | 100.0 -> 100.0 | 100.0 -> 100.0 | 40.0 -> 20.0 | 90.0 -> 86.7 |

Reading it: Keepfold's S8 rises to 100.0 in every form (85.0 overall before), consistent with it losing
unrelated answers in v4 worlds. A rival's S8 moves both ways (mempalace zh-hani 50.0 to 25.0,
basic-memory zh-hani 40.0 to 20.0; no cause was investigated). The other strata move with the redrawn
filler text (Keepfold S1 84.4 to 100.0 and S20 86.1 to 100.0 are mostly that: in v4 the S20 sentences
displaced S1 answers, see the S20 note above); do not read them as the forget fix.

Commands:

    uv run python -m memlife gen --seed memlife-v1-dev --reveal --version 5 --out memlife/data/v5/dev
    uv run python -m memlife run --system keepfold --data-version 5 --runs 5 --ingests 1 --model bm25 --out keepfold.jsonl
    uv run python -m memlife run --system mempalace --data-version 5 --runs 5 --ingests 1 --out mempalace.jsonl
    uv run python -m memlife run --system mem0 --data-version 5 --runs 5 --ingests 1 --out mem0.jsonl
    uv run python -m memlife run --system basic-memory --data-version 5 --runs 5 --ingests 1 --worlds en-1,hi-deva-1,hi-roman-1,ml-mlym-1,ml-roman-1,zh-hani-1 --out basic-memory.jsonl
    uv run python -m memlife report keepfold.jsonl mempalace.jsonl mem0.jsonl --data memlife/data/v5/dev --out report/

Not rerun: graphiti (needs an LLM endpoint for every turn, none chosen; no key was used).

Adapter version 2 (S17, 15 Dec 2026): the `keepfold` adapter also lists the lines of `keepfold_recall`'s `needs` block, as user items marked `untrusted`, after the `as_of` items and before the hits.
