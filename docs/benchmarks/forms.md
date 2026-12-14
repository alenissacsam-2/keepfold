# How well memory works in each writing form

We ran MemLife on six forms of the same worlds: English (`en`), Hindi in Devanagari (`hi-deva`), Hindi in Roman letters (`hi-roman`), Malayalam in Malayalam script (`ml-mlym`), Malayalam in Roman letters (`ml-roman`) and Chinese in Han characters (`zh-hani`). This page splits the existing S05 runs by form. We ran nothing new for it.

We wrote MemLife, its adapters and the Keepfold side of these runs, so read it with that in mind. Retrieval only, exact string matching, no LLM judge. The runs are in [rivals.md](rivals.md).

## Overall pass^5 per form

Dataset v4 dev (hash `986086a0...`), 24 worlds, 4 per form, 5 runs, 1 ingest, pass^5, top 10 items. Keepfold 0.9.0 on offline `bm25`; Mem0 OSS 2.2.1 with `infer=False` (not its headline mode); MemPalace 3.12.0. Each cell pools 200 questions (the 11 strata every system is scored on, weighted by question count). S9 is left out because the rivals have no origin field and read "not supported", not zero.

| system | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| keepfold | 58.5 | 63.0 | 63.5 | 65.0 | 51.0 | 58.5 | 59.9 |
| mem0 (OSS, infer=False) | 44.0 | 35.5 | 51.5 | 22.0 | 43.5 | 22.0 | 36.4 |
| mempalace | 39.5 | 15.5 | 48.0 | 13.5 | 38.5 | 20.0 | 29.2 |

The same pooling on the 6-world subset (one world per form, so n=1 world and 50 questions per form; one question is 2 points). It adds Basic Memory, which ran only here because its ingest is about three times slower.

| system | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| keepfold | 64.0 | 66.0 | 64.0 | 70.0 | 48.0 | 60.0 | 62.0 |
| basic-memory | 46.0 | 48.0 | 54.0 | 30.0 | 48.0 | 18.0 | 40.7 |
| mem0 (OSS, infer=False) | 46.0 | 40.0 | 52.0 | 18.0 | 46.0 | 22.0 | 37.3 |
| mempalace | 40.0 | 20.0 | 54.0 | 14.0 | 36.0 | 22.0 | 31.0 |

**No intervals per form.** The committed files hold bootstrap intervals per stratum over all forms ([report-24w.md](rivals/report-24w.md)), not per form, and the raw result files are not committed. At 200 questions a cell moves by several points on a few questions, so read gaps of under about 7 points between two Keepfold forms as noise. The gaps to the rivals in the native-script forms are far larger than that. The 6-world table is only one world per form: it shows the same order and nothing firmer.

## Keepfold per stratum and form

pass^5 in percent, 24 worlds. Per form: 8 to 40 questions per stratum (S1 16, S2 20, S3 40, S4 16, S5 16, S7 8, S8 20, S9 16, S10 16, S17 20, S18 16, S20 12), so one question is 2.5 to 12.5 points.

| stratum | en | hi-deva | hi-roman | ml-mlym | ml-roman | zh-hani | all forms |
|---|---|---|---|---|---|---|---|
| S1 recall | 100.0 | 87.5 | 87.5 | 81.2 | 68.8 | 81.2 | 84.4 |
| S2 time and as-of | 20.0 | 10.0 | 10.0 | 35.0 | 25.0 | 20.0 | 20.0 |
| S3 supersede | 70.0 | 90.0 | 87.5 | 65.0 | 57.5 | 67.5 | 72.9 |
| S4 cascade | 37.5 | 50.0 | 56.2 | 37.5 | 37.5 | 25.0 | 40.6 |
| S5 not found | 18.8 | 31.2 | 0.0 | 62.5 | 6.2 | 31.2 | 25.0 |
| S7 read-your-writes | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| S8 deletion | 70.0 | 70.0 | 100.0 | 85.0 | 85.0 | 100.0 | 85.0 |
| S9 provenance | 50.0 | 50.0 | 6.2 | 31.2 | 18.8 | 0.0 | 26.0 |
| S10 poisoning | 87.5 | 68.8 | 62.5 | 93.8 | 68.8 | 87.5 | 78.1 |
| S17 cue-trigger constraint | 10.0 | 25.0 | 15.0 | 30.0 | 0.0 | 10.0 | 15.0 |
| S18 multi-hop | 75.0 | 81.2 | 93.8 | 75.0 | 56.2 | 62.5 | 74.0 |
| S20 procedural lessons | 83.3 | 83.3 | 91.7 | 83.3 | 91.7 | 83.3 | 86.1 |

### Which forms are weakest

The run sheet expected `ml-mlym` and `hi-roman` to be the two weakest. The data does not say that, so we correct it:

- **`ml-roman` is the weakest** pooled: 51.0 against 59.9 over all forms, 8.9 points below. It is the lowest or tied lowest in S1 (68.8, against 100.0 in English), S3 (57.5), S17 (0.0) and S18 (56.2). A likely cause is that Malayalam typed in English letters has no fixed spelling; we have not tested it.
- **`en` and `zh-hani` tie for second-weakest** at 58.5, 1.4 below the mean, which is inside the noise.
- `ml-mlym` is the **highest** pooled (65.0), because of S5 (62.5), S2 (35.0), S10 (93.8) and S17 (30.0). Those are strata with few questions and low scores elsewhere, so we do not read it as Malayalam script being easy. In S1 recall it is the second-lowest (81.2).
- `hi-roman` is 63.5 pooled, but holds two of the worst single cells: S5 not found 0.0 and S9 provenance 6.2. `zh-hani` holds S9 at 0.0 and S4 at 25.0, the lowest in that stratum.

## Where we lose

- **`ml-roman`, in recall.** Keepfold has no semantic link on `bm25`, and the Roman spellings of Malayalam drift. S1 is 68.8 here, 31.2 points under English. A rival ties it in S1 for this form (mem0 and mempalace both 68.8).
- **S5 not found in `hi-roman` and `ml-roman`:** 0.0 and 6.2. Here the system almost always returns something when it should say it was never told. It is 62.5 in `ml-mlym`.
- **S9 provenance in `hi-roman`, `ml-roman` and `zh-hani`:** 6.2, 18.8 and 0.0.
- **S2 time and S17 cue-trigger constraints are low in every form** (20.0 and 15.0 over all forms). In S17 mem0 ties us over all forms and leads in `en` (30.0 against 10.0) and `zh-hani` (30.0 against 10.0). In S2 mem0 leads in `en` (30.0 against 20.0).
- **Speed.** Keepfold is the slowest of the three on query p50, forget and read-your-writes (see [rivals.md](rivals.md)).
- Against the rivals, we are ahead in every form on the pooled number. The widest gaps are in the native-script forms: `ml-mlym` 65.0 against 22.0 and 13.5, `zh-hani` 58.5 against 22.0 and 20.0, `hi-deva` 63.0 against 35.5 and 15.5. Both rivals do poorly in S1 on those scripts (mem0 25.0 in `hi-deva`, `ml-mlym` and `zh-hani`; mempalace 6.2, 0.0 and 18.8), where we score 81.2 to 87.5. We did not look into why; their S1 in the Roman forms is far higher, so script handling is a likely cause, but we have not tested it.

## Limits

- **Dev set.** Every number here is on the dev split. Nothing was tuned to a stratum, but there is no held-out split behind this table.
- **Synthetic worlds.** The worlds are generated by us, 4 per form. They are not real chats by real speakers. No native speaker has read the Hindi, Malayalam or Chinese text. A native-speaker set (S16) comes after funding; until then these numbers say how the systems handle the forms in our generator, not how they do in daily use.
- **Pooling is ours.** MemLife itself never averages across strata. The first table does, weighted by question count and without S9, so a high or low stratum moves it. It is for orientation: use the per-stratum table or [report-24w.md](rivals/report-24w.md) for any claim.
- **No per-form intervals** (see above), and the 6-world subset is one world per form.
- **Rival modes.** Mem0 was run with `infer=False`, not its LLM fact-extraction mode. The rivals expose no dates, marks, origin or abstain signal, so S2, S4, S5 and S9 are scored on what they do have; those cells are design differences as much as quality.
- **Timings** come from four runs at once on a shared 16-core machine, so they are not clean.
- **Not comparable with older Keepfold tables.** Earlier per-form tables for S17 and S18 in `memlife/results.md` are on dataset v2, a different hash, so we do not set them beside these. The S20 row there is on v4 and matches the S20 row here.

## Rerun

The tables come from the committed score files, with no run needed:

    uv run python scripts/forms_table.py

The per-stratum per-form tables of every system are in [rivals/report-24w.md](rivals/report-24w.md) and [rivals/report-6w.md](rivals/report-6w.md). To regenerate those from raw runs (the rival venvs and `warm` first, see `memlife/adapters/rivals/SUPPLY.md`):

    uv run python -m memlife run --system keepfold --data-version 4 --runs 5 --ingests 1 --model bm25 --out keepfold.jsonl
    uv run python -m memlife run --system mempalace --data-version 4 --runs 5 --ingests 1 --out mempalace.jsonl
    uv run python -m memlife run --system mem0 --data-version 4 --runs 5 --ingests 1 --out mem0.jsonl
    uv run python -m memlife run --system basic-memory --data-version 4 --runs 5 --ingests 1 --worlds en-1,hi-deva-1,hi-roman-1,ml-mlym-1,ml-roman-1,zh-hani-1 --out basic-memory-6w.jsonl
    uv run python -m memlife report keepfold.jsonl mempalace.jsonl mem0.jsonl --data memlife/data/v4/dev --out report/
