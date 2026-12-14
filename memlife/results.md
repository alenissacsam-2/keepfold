# MemLife result file contract

What an adapter (S02, S05, S06) writes and `memlife.score` and `memlife.report` read. Version 1.

One file is JSONL, UTF-8, LF newlines, one JSON object per line. Every line has a `type`:
`"support"` (one per system) or `"result"` (the default when `type` is missing).
Every line carries `system`, `system_version`, `adapter_version` and `dataset_hash`. The dataset
hash is the one in `data/v1/<split>/MANIFEST.json`; the report refuses a file that disagrees.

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
