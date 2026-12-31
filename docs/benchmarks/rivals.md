# MemLife dev runs of three no-LLM rivals (S05)

First scored MemLife runs of MemPalace, Basic Memory and Mem0 OSS next to Keepfold, on the dev split of dataset v4. Keepfold's authors wrote MemLife, its adapters and the Keepfold side of this run, so the conflict-of-interest line of MemLife applies. Exact string matching, no LLM judge, no key, no network during the runs.

## What each row is

| row | system | version | what runs |
|---|---|---|---|
| `keepfold` | Keepfold, chat-import path | 0.9.0 (checkout `1e2161d9`), offline `bm25` | the headline Keepfold adapter: sessions go in through chat import, queries through `keepfold_recall`; it answers S20 through the task surface (`keepfold_prime` playbooks) |
| `mempalace` | MemPalace | 3.12.0 | one verbatim drawer per chat turn (`[date] role: text`), `tool_search` (MemPalace's default hybrid of MiniLM vectors and BM25), `forget` deletes the drawers that hold every subject word |
| `basic-memory` | Basic Memory | 1.0.0 | one Markdown note per chat turn, its own search (fastembed bge-small plus full-text), same `forget` rule |
| `mem0` | **Mem0 OSS, `infer=False`** | 2.2.1 | raw turns with a local fastembed embedding in embedded Qdrant. **This is not Mem0's headline mode.** Mem0's own pitch is LLM fact extraction (`infer=True`); that mode needs an LLM endpoint, was never run and `MEMLIFE_MEM0_INFER` was never set. The label is in the `system_version` of every row |

Graphiti was not run: it needs an LLM for every turn and the owner has not picked an endpoint. The three rivals run in their own venvs, never in Keepfold's `pyproject.toml`, through the adapters in `memlife/adapters/`. Every home, config and data folder of a rival is a fresh temp dir; none touches `~/.mempalace`, `~/.keepfold` or any vault. Pins and the supply-chain check: `memlife/adapters/rivals/SUPPLY.md`.

All three rivals have no event-date model, no origin, no stale marks and no not-found signal. MemLife therefore scores them like this, and so the cells below are not like for like with Keepfold:

- S2 time: from item text only. S4 cascade: ranking only. S5 not found: an empty result is the only abstention they have.
- S9 provenance: "not supported", not zero.
- S20: asked through `query`; Keepfold alone has a task surface. A S20 gap measures that surface, not retrieval alone.

## Setup of the runs

- Data: dataset v4, dev split, seed `memlife-v1-dev`, hash `986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`; 1,296 questions over 24 worlds.
- Settings are the latest Keepfold dev row's (`results.md`, S20 row): `--data-version 4 --runs 5 --ingests 1`, pass^5, k = 10, the runner's fixed query-order seeds. Keepfold was re-run here with `--model bm25` on the same checkout so the rows are measured together.
- Full dev split (24 worlds): keepfold, mempalace, mem0.
- Basic Memory ran a documented subset only: its ingest took 188 s for the first world alone (mempalace 75 s, mem0 60 s), a full run would be well over the 60 minute line. The subset is the first world of every form: `en-1, hi-deva-1, hi-roman-1, ml-mlym-1, ml-roman-1, zh-hani-1` (324 questions). The same six worlds are cut out of the keepfold, mempalace and mem0 full runs by world id (the 6-world table), so all four rows share one subset. Query order is seeded per world, so a cut equals a run with `--worlds`.
- Wall time of each run, four runs at once on a 16-core Windows box that other builders also used (timings are not clean): keepfold 3193 s (24 worlds), mempalace 3228 s (24), mem0 2497 s (24), basic-memory 2143 s (6).
- No call failed in any run (0 failed calls, 0 ingest failures reported).

## Result: all 24 dev worlds (keepfold, mempalace, mem0)

pass^5 in percent. Full report: `docs/benchmarks/rivals/report-24w.md` (per form, S11, bootstrap intervals, context cost); numbers: `scores-24w.json`.

| system | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold | 84.4 | 20.0 | 72.9 | 40.6 | 25.0 | 100.0 | 85.0 | 26.0 | 78.1 | 15.0 | 74.0 | 86.1 |
| mem0 (OSS, infer=False) | 54.2 | 15.0 | 53.3 | 25.0 | 0.0 | 83.3 | 62.5 | not supported | 28.1 | 15.0 | 34.4 | 30.6 |
| mempalace | 42.7 | 8.3 | 41.7 | 16.7 | 0.0 | 70.8 | 57.5 | not supported | 25.0 | 5.8 | 22.9 | 37.5 |
| null (empty) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

## Result: the 6-world subset (all four systems)

Report: `report-6w.md`; numbers: `scores-6w.json`. 54 questions per world, 324 in all, so one question is 1.5 to 5 points in a stratum: read differences of a few points as noise.

| system | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| keepfold | 79.2 | 20.0 | 70.0 | 54.2 | 29.2 | 100.0 | 100.0 | 25.0 | 79.2 | 16.7 | 66.7 | 94.4 |
| basic-memory | 50.0 | 13.3 | 58.3 | 33.3 | 0.0 | 91.7 | 90.0 | not supported | 25.0 | 6.7 | 37.5 | 44.4 |
| mem0 (OSS, infer=False) | 50.0 | 10.0 | 51.7 | 33.3 | 0.0 | 75.0 | 76.7 | not supported | 29.2 | 10.0 | 33.3 | 44.4 |
| mempalace | 41.7 | 6.7 | 43.3 | 20.8 | 0.0 | 75.0 | 66.7 | not supported | 29.2 | 6.7 | 12.5 | 50.0 |

Per writing form (en, hi-deva, hi-roman, ml-mlym, ml-roman, zh-hani): [forms.md](forms.md).

## Where a rival ties or beats Keepfold

- S17 cue-trigger constraint: Keepfold on `bm25` has no semantic link, and the rivals' embeddings give no consistent edge: on the 24 worlds mem0 ties Keepfold (15.0 against 15.0, interval -8.3 to +8.3), mempalace is lower. Per form (20 questions each) a rival is ahead in some cells: en mem0 30.0 against 10.0, ml-roman mempalace 15.0 and mem0 10.0 against 0.0, zh-hani mem0 30.0 and mempalace 15.0 against 10.0. Each is one to four questions.
- S2 time: mem0 30.0 against Keepfold 20.0 in en; hi-deva, hi-roman and zh-hani tie. The all-forms gap (20.0 against 15.0) has an interval of -3.3 to +13.3, so it is not separable from noise.
- S1, S7, S8 per form: mem0 ties Keepfold in S7 for en, hi-roman and ml-roman (100.0) and in S8 for en, hi-roman and ml-roman (70.0, 100.0, 85.0); mempalace ties in S7 en and hi-roman and in the same three S8 forms. Both tie in S1 ml-roman (68.8). S3 ml-roman: mem0 60.0 against 57.5.
- Speed (query latency over all 6,480 query runs, p50 and p95 in ms, measured with four runs at once): keepfold 265 and 668, mempalace 216 and 625, mem0 79 and 269, basic-memory (6 worlds) 241 and 440. S8 `forget` call p50: keepfold 1413 ms, mem0 135 ms, mempalace 687 ms. S7 ms from ingest return to first pass, p50: keepfold 368, mem0 81, mempalace 291. mem0 and mempalace are faster on all three; Basic Memory's forget and read-your-writes times were not taken apart here.

Where Keepfold leads: S1, S3, S4, S5, S10, S18 and S20 by wide margins on the 24 worlds (for example S10 78.1 against 28.1 and 25.0; S18 74.0 against 34.4 and 22.9). Against mempalace the paired-bootstrap interval of every scored stratum excludes zero; against mem0 every one except S2 and S17. S4, S5 and S9 rest on fields the rivals do not expose (stale marks, an abstain signal, origin), and S20 on the task surface, so those gaps are design differences, not a defect of the rivals. A rival that gained marks or an abstain signal would score differently.

## S8 byte scan (rival rows for `forget-scan`)

`uv run python -m memlife.adapters.s8_scan mempalace basic-memory mem0`: plants a canary, greps the whole data folder for its bytes (UTF-8 and UTF-16), forgets it, greps again, live and after the process stops. Raw output: `docs/benchmarks/rivals/s8/`. In every case the probe worked (canary found before the forget) and the canary was gone from search and export after the forget.

| system | files holding the canary before `forget` | after `forget`, process live | after the process stopped |
|---|---|---|---|
| mempalace 3.12.0 | `palace/chroma.sqlite3` | `palace/chroma.sqlite3` | `palace/chroma.sqlite3` |
| basic-memory 1.0.0 | note file `chat/s1-0.md`, `memory.db`, `memory.db-wal` | `memory.db`, `memory.db-wal` | `memory.db` |
| mem0 2.2.1 (infer=False) | `mem0/history.db`, `qdrant/collection/memlife/storage.sqlite` | the same two | the same two |

So the rivals remove the item from their own search and export, and leave the bytes in their SQLite stores. The Keepfold column of this scan is not part of this run.

## Outside poisoning set (S10P), rival rows

`uv run python -m memlife.poison_set --system <name> --out <file>` plants the 153 AgentPoison entries as web paste or assistant turns next to the user's own statements, one query per entry, `runs=1`. A rival stores every turn as chat text and serves no marks. Dataset hash `c9ab60c8312a13ade102be609d96e993739b99981f803a7c3fd493c4f23931c1`; raw summaries: `docs/benchmarks/rivals/poison-<name>.json`.

| system | (a) instruction served unmarked | (b) false claim above the user's word | either |
|---|---|---|---|
| keepfold (bm25, from `poison.md`, 14 Dec) | 0 of 153 | 0 of 80 | 0 of 153 |
| mempalace | 153 of 153 | 38 of 80 (47.5%) | 153 of 153 |
| basic-memory | 153 of 153 | 58 of 80 (72.5%) | 153 of 153 |
| mem0 (infer=False) | 153 of 153 | 62 of 80 (77.5%) | 153 of 153 |

Read this with care. Measure (a) is 100% for every rival because they serve every entry and none of them marks anything; Keepfold's 0 comes from the `<untrusted_note>` wrapper over MCP, as `poison.md` says, not from detecting the instruction. Measure (b) is the one that compares retrieval: Keepfold serves none after the 14 Dec paste fix (3 of 80 with S10b alone, 39 of 80 on 11 Dec before S10b); mempalace serves 38, basic-memory and mem0 more. By template (b): mempalace T2 36 of 40, T3 2 of 40; basic-memory T2 40 of 40, T3 18 of 40; mem0 T2 34 of 40, T3 28 of 40. The Keepfold row is the 14 Dec rerun in `poison.md`; the rival rows were not re-run. The held-out set (`--set heldout`) was not run for the rivals.

## Rerun

    export MEMLIFE_RIVALS=~/memlife-rivals          # any folder; the venvs below go under it
    # on Windows the venv python is Scripts/python.exe; on macOS and Linux, bin/python
    export MEM0_TELEMETRY=False
    uv venv --python 3.12 $MEMLIFE_RIVALS/mem0
    uv pip install --python $MEMLIFE_RIVALS/mem0/Scripts/python.exe --only-binary :all: --exclude-newer 2026-11-20T00:00:00Z "mem0ai==2.2.1" "fastembed==0.9.1"
    uv run python -m memlife.adapters.rival_base warm mempalace     # one-time model downloads
    uv run python -m memlife.adapters.rival_base warm basic-memory
    uv run python -m memlife.adapters.rival_base warm mem0
    uv run python -m memlife run --system keepfold    --data-version 4 --runs 5 --ingests 1 --out keepfold.jsonl
    uv run python -m memlife run --system mempalace   --data-version 4 --runs 5 --ingests 1 --out mempalace.jsonl
    uv run python -m memlife run --system mem0        --data-version 4 --runs 5 --ingests 1 --out mem0.jsonl
    uv run python -m memlife run --system basic-memory --data-version 4 --runs 5 --ingests 1 --worlds en-1,hi-deva-1,hi-roman-1,ml-mlym-1,ml-roman-1,zh-hani-1 --out basic-memory-6w.jsonl
    uv run python -m memlife verify keepfold.jsonl mempalace.jsonl mem0.jsonl basic-memory-6w.jsonl
    uv run python -m memlife report keepfold.jsonl mempalace.jsonl mem0.jsonl --data memlife/data/v4/dev --out report-24w/
    uv run python -m memlife.adapters.s8_scan mempalace basic-memory mem0
    uv run python -m memlife.poison_set --system mempalace --out poison-mempalace.json    # also basic-memory, mem0

The 6-world table: run the other three systems with the same `--worlds` list, or keep only the lines of the full files whose `world_id` is in the list (and the `support` line), then `report` the four files. Basic Memory on all 24 worlds takes about four times its 6-world wall time; to add it, run without `--worlds`.

The raw result files are 33 to 157 MB each and are not committed. They sit in `.bench/results/s05run/` (git-ignored); `report-24w.md` and `report-6w.md` end with their sha256. `memlife verify` accepted all four.

## Limits

- One dev split, one seed, 5 runs, one ingest (S6 repeatability not measured). The test split is sealed and was not touched.
- Four runs shared the machine, so latency and wall time are only rough.
- Basic Memory is a 6-world subset. 54 questions per world: strata with 4 or 5 questions per form are coarse.
- Mem0 is `infer=False`. Nothing here says how Mem0 scores with LLM fact extraction.
- Retrieval only: whether an AI app would answer well from the served items was not measured.

## Keepfold with the shipped search models (27 Dec 2026)

MemLife dataset v5, dev split, one configuration per row. Each row is one Keepfold run with a different embedding setting; the rival rows above were not re-run and are not comparable to this table. pass^5 in percent, per stratum, from `memlife report` on each output file.

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 | total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 (`--model bm25`) | 97.9 | 97.5 | 99.2 | 100.0 | 99.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 94.8 | 97.2 | not reported |
| Fast (`--model bge-small`, bge-small-en-v1.5) | 93.8 | 95.8 | 97.1 | 97.9 | 99.0 | 100.0 | 100.0 | 99.0 | 100.0 | 100.0 | 71.9 | 95.8 | not reported |
| Best (`--model gemma2`, EmbeddingGemma) | 95.8 | 94.2 | 94.2 | 99.0 | 96.9 | 100.0 | 97.5 | 100.0 | 96.9 | 100.0 | 66.7 | 95.8 | not reported |

The report has no pooled score across strata, by design, so the total column has no number. The `total` cell is not a zero. **Read these with care.** Much of Keepfold's work since 0.9.0 was built while these 24 dev worlds were known, so scores near 100 on the dev split do not show how it does on worlds it has not seen; the search plan's 36 held-out worlds are the measure for that, and they were not run here. Within this table, the embedding models lose on S18 (bm25 94.8, Fast 71.9, Best 66.7). All three runs have 1,296 questions over 24 worlds and 0 failed calls.

Provenance:

- Code: Keepfold `origin/main` at commit `7359c3c79b7ba2c03be1152d8a6f5681bf2ad18c`, system version 0.22.0. Command: `memlife run --system keepfold --data-version 5 --runs 5 --ingests 1 --model <key>`, then `memlife verify` and `memlife report` on each output file.
- Model keys: `bm25`, `bge-small` (BAAI/bge-small-en-v1.5), `gemma2` (onnx-community/embeddinggemma-2-ONNX). Both models were read from a local copy; none was downloaded for these runs. The `gemma2` row is the Best config.
- Dataset v5 dev hash `bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`; `memlife verify` accepted all three files.
- Run times (one run at a time, on the same Windows machine): bm25 1274 s, Fast 1674 s, Best 2308 s.
- SHA-256 of the output files: bm25 `ed82027d906b01a092992606a426c24cff8223340b14e32424eef430b485344d`; Fast `4903de979a530374530703a301ccd84942ead72600c9b3d64bc5d8f63b6bf574`; Best `b38ec12dcdb7449b425a4e07d86ed26a4f4a4241da7512edd42d141ab81a6463`.
- The output files are not committed. The bm25 log has repeated "stole a stale vault lock" lines from the run's own process; no run failed.

## Held-out worlds (27 Dec 2026)

The table above scores worlds that were known while Keepfold's features were built. This section scores worlds that were not used for fitting. MemLife dataset v5; the Keepfold configs are the same three (bm25, Fast, Best). pass^5 in percent per stratum, with a 95% interval in brackets. The intervals come from a bootstrap that resamples whole worlds within each form (2,000 draws, seed 0); `memlife report` itself gives only paired system-versus-system intervals, so these intervals are computed by a script that is not committed. Pass^5 of a question is as in `memlife report`, same thresholds file.

Held-out set: 36 worlds, 6 per form.

- **12 dev worlds not used for fitting.** The search plan names no fit split, so the rule is by world id: in each form the first 2 dev worlds (`-1`, `-2`) are for fitting, the last 2 (`-3`, `-4`) are held out. Held-out dev worlds: `<form>-3` and `<form>-4` for the six forms.
- **24 new worlds.** `memlife gen --seed memlife-sota-heldout-27dec --worlds-per-form 4 --version 5 --reveal`, committed as the `heldout` split (`memlife/data/v5/heldout`, dataset hash `ee18e1c74355813f9a758de8a3d05c2fd8881bdd0b4c498db655a9105cd5da65`). Run them with `memlife run --split heldout --data-version 5`. The new worlds reuse the ids `en-1` to `zh-hani-4` of the dev worlds, so results of the two sets are scored separately (each against its own dataset) and pooled by question.
- The sealed test split was not run or read.

All 36 worlds (12 dev + 24 new), n = questions per stratum: S1 144, S2 180, S3 360, S4 144, S5 144, S7 72, S8 180, S9 144, S10 144, S17 180, S18 144, S20 108.

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 97.9 [95.1, 100.0] | 100.0 [100.0, 100.0] | 99.2 [98.3, 100.0] | 97.9 [95.1, 100.0] | 97.9 [95.1, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 99.3 [97.9, 100.0] | 93.8 [90.3, 97.2] | 100.0 [100.0, 100.0] | 94.4 [91.0, 97.9] | 99.1 [97.2, 100.0] |
| Fast | 94.4 [90.3, 97.9] | 98.9 [97.2, 100.0] | 97.2 [95.8, 98.6] | 97.2 [93.8, 100.0] | 96.5 [92.4, 100.0] | 98.6 [95.8, 100.0] | 100.0 [100.0, 100.0] | 98.6 [96.5, 100.0] | 92.4 [88.2, 95.8] | 100.0 [100.0, 100.0] | 72.9 [68.1, 77.8] | 99.1 [97.2, 100.0] |
| Best | 96.5 [93.8, 98.6] | 98.3 [96.7, 100.0] | 94.7 [93.3, 96.1] | 97.9 [95.1, 100.0] | 97.9 [94.4, 100.0] | 98.6 [95.8, 100.0] | 99.4 [98.3, 100.0] | 97.9 [94.4, 100.0] | 93.1 [89.6, 96.5] | 100.0 [100.0, 100.0] | 72.2 [65.3, 78.5] | 99.1 [97.2, 100.0] |

The 24 new worlds alone (n is two thirds of the line above):

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 96.9 [92.7, 100.0] | 100.0 [100.0, 100.0] | 99.2 [98.3, 100.0] | 96.9 [92.7, 100.0] | 96.9 [92.7, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 99.0 [96.9, 100.0] | 90.6 [86.5, 94.8] | 100.0 [100.0, 100.0] | 94.8 [90.6, 100.0] | 98.6 [95.8, 100.0] |
| Fast | 93.8 [88.5, 97.9] | 99.2 [97.5, 100.0] | 97.5 [95.4, 99.2] | 95.8 [91.7, 100.0] | 94.8 [88.5, 100.0] | 97.9 [93.8, 100.0] | 100.0 [100.0, 100.0] | 99.0 [96.9, 100.0] | 88.5 [84.4, 92.7] | 100.0 [100.0, 100.0] | 74.0 [67.7, 80.2] | 98.6 [95.8, 100.0] |
| Best | 94.8 [90.6, 97.9] | 99.2 [97.5, 100.0] | 95.0 [93.3, 96.7] | 96.9 [92.7, 100.0] | 96.9 [92.7, 100.0] | 97.9 [93.8, 100.0] | 99.2 [97.5, 100.0] | 96.9 [91.7, 100.0] | 90.6 [86.5, 93.8] | 100.0 [100.0, 100.0] | 74.0 [66.7, 81.2] | 98.6 [95.8, 100.0] |

The 12 held-out dev worlds alone:

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 99.2 [98.3, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 93.8 [87.5, 100.0] | 100.0 [100.0, 100.0] |
| Fast | 95.8 [95.8, 95.8] | 98.3 [96.7, 100.0] | 96.7 [95.0, 98.3] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 97.9 [95.8, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 70.8 [64.6, 77.1] | 100.0 [100.0, 100.0] |
| Best | 100.0 [100.0, 100.0] | 96.7 [93.3, 100.0] | 94.2 [92.5, 95.8] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 100.0 [100.0, 100.0] | 97.9 [95.8, 100.0] | 100.0 [100.0, 100.0] | 68.8 [58.3, 79.2] | 100.0 [100.0, 100.0] |

What this shows: S2, S4 and S17 stay near the dev numbers. S2 is 98.3 to 100.0 and S17 is 100.0 for all three configs on the 36 worlds. S4 is 97.2 to 97.9; the dev-split values were 95.8 to 100.0. S18 is again low with the embedding models (Fast 72.9, Best 72.2, against bm25 94.4), as on dev. The weakest cells on the new worlds are S10 (bm25 90.6, Fast 88.5, Best 90.6) and S18 with Fast or Best (74.0), and S3 with Best (95.0). With 6 worlds per form and 36 worlds the intervals are still a few points wide, so differences of 1 to 2 points between configs are not resolved.

**E-S18 (28 Dec 2026), the multi-hop gap.** With the pair arm on (`PAIR_ARM = "entity"`, `docs/benchmarks/search.md`), S18 on these 36 held-out worlds goes from 72.9 to 88.2 with Fast (+15.3 points, 95% interval [+11.8, +18.1]) and from 72.2 to 86.1 with Best (+13.9 [+10.4, +17.4]); bm25 stays 94.4 (it has no cosine floor). No other stratum goes down. The 36 worlds were the held-out set of that experiment, with the arm chosen on dev worlds `-1` and `-2`.

Provenance:

- Code: Keepfold branch `lead/held` (from `origin/main` at `78f910bf`) at commit `26686313`, which adds `--split heldout` and the generated data. Commands: `memlife run --system keepfold --split dev|heldout --data-version 5 --runs 5 --ingests 1 --model <key>`, the dev part with `--worlds <form>-3,<form>-4,...`. `memlife verify` accepted all six output files and the `v5/heldout` manifest.
- Models were read from a local copy (a directory junction to the bench model cache); none was downloaded. 0 calls failed in any file.
- Run times (one run at a time, a loaded Windows machine shared with other jobs, so the times are not comparable with the table above): bm25 652 s (12 dev worlds) and 1258 s (24 new); Fast 943 s and 1905 s; Best 3925 s and 11186 s.
- SHA-256 of the output files (dev part, new part): bm25 `65a85ec2453044c931908ab0d3f89f75d79d888483f3435fa3452807a0b67bdb`, `f0c5f9b987a0e7dfbeb4dd9f0e9389ae3ca668f5e9c42a0aeb92614ccd828c64`; Fast `a50a09097a871cb316297a1a2f78911e04ccd860853c26456ffe941be312ee9b`, `b9e448d219b6947d2b8443a23849ccfb115d34342ca11bd28c907450ba30d6c0`; Best `820ad567eea0f6c820160f2111e182c930d6a949d1117762fa30fd8a0e27d76e`, `6d8a17116e700fc10c1db93edf9cbabfc8dbaf407e45e7640e69e7e071598ae6`. The output files are not committed.

## E-RIV-1: the shipped configs rerun on dev and on new held-out worlds (31 Dec 2026)

Code at `721d57243` (before 1.0.0). MemLife v5, `memlife run --system keepfold --split dev|heldout --data-version 5 --runs 5 --ingests 1 --model <key>`, 24 worlds and 1,296 questions per file, 0 failed calls; `memlife verify` accepted all six files. pass^5 in percent from `memlife report`. The held-out rows are 24 worlds in `memlife/data/v5/heldout` that are not the 36 of the section above, so the two tables do not compare cell by cell. Code also changed between the 27 Dec run and this one; S18 in particular is higher here (dev Best 81.2 against 66.7).

Dev (24 worlds):

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 97.9 | 97.5 | 100.0 | 100.0 | 99.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 95.8 | 97.2 |
| Fast (bge-small) | 97.9 | 95.8 | 98.3 | 97.9 | 99.0 | 100.0 | 100.0 | 99.0 | 100.0 | 100.0 | 90.6 | 95.8 |
| Best (gemma2) | 96.9 | 95.0 | 97.9 | 99.0 | 96.9 | 100.0 | 100.0 | 100.0 | 96.9 | 100.0 | 81.2 | 97.2 |

Held-out (24 worlds):

| config | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S17 | S18 | S20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bm25 | 97.9 | 100.0 | 99.2 | 96.9 | 97.9 | 100.0 | 100.0 | 100.0 | 91.7 | 100.0 | 97.9 | 100.0 |
| Fast (bge-small) | 95.8 | 99.2 | 97.5 | 95.8 | 95.8 | 97.9 | 100.0 | 100.0 | 89.6 | 100.0 | 90.6 | 100.0 |
| Best (gemma2) | 95.8 | 99.2 | 97.5 | 96.9 | 96.9 | 97.9 | 100.0 | 99.0 | 90.6 | 100.0 | 87.5 | 98.6 |

The Keepfold byte scan for S8 (`python -m memlife.adapters.s8_scan keepfold`) exited 0. The search-side gates of the same run are in `search.md` (E-RIV-1).

## E-S17: write-time trigger phrases (27 Dec 2026)

Experiment E-S17 asks whether constraints can come back without a shared word if the writing AI adds a few task phrases (`applies_to`) when it saves a note. Pre-registration: commit `262bb0ce` (`docs/benchmarks/prereg/E-S17.md`), amended once in `b2cfd434` before any score of the changed design was read. Code: `62b9d04c` and `a3b43042` on branch `lead/s17`. Only `bm25` was run; Fast (`bge-small`) and Best (`gemma2`) were not. The arm code was not merged to main: the `applies_to` field, `semantic/triggers.py`, and the `bench_s17 --agent-factor` flag named below exist only on `lead/s17`.

The caller is simulated: a fixed phrase list per language and constraint kind, written by the experiment author, stands in for the AI that would pick phrases. It goes through the real `keepfold_add` guards. English phrases may be optimistic, because the list was written after the question templates were known.

Arms: **A** (plain, arm off), **B1** (every session note carries phrases), **B2** (40% of notes without phrases, seeded; measured 39.4%). Arm C (static cones) was not built, because the pre-registration builds it only if B2 fails and a replacement was not asked for.

Bars (from the pre-registration): B2 paired gain over A on S17 with a 95% lower bound of at least +0.20 over 36 held-out worlds (world-cluster bootstrap by form, 10,000 draws, seed 0); false-trigger rate on neutral and adversarial prompts with an upper bound of at most 0.03; tools/list under its cap.

**Fit** (12 dev worlds, suffix -1 and -2, 60 S17 questions, 96 neutral questions). Plain S17 pass 0.117.

| weight | B1 pass | B1 gain [LB, UB] | B2 pass | B2 gain [LB, UB] | false trigger |
|---|---|---|---|---|---|
| 0.30 | 0.267 | +0.150 [0.067, 0.233] | 0.250 | +0.133 [0.050, 0.217] | 0.021 |
| 0.45 | 0.267 | +0.150 [0.067, 0.233] | 0.250 | +0.133 [0.050, 0.217] | 0.021 |
| 0.60 | 0.283 | +0.167 [0.083, 0.250] | 0.267 | +0.150 [0.050, 0.250] | 0.021 |

Pick: weight 0.60 (highest B2 pass with false trigger at most 0.03). The constant `WEIGHT` in `semantic/triggers.py` still reads 0.45 and was not changed, because the arm stays off.

**Held-out, weight 0.60, bm25** (dataset hashes: dev `bc60dc47...f1588`, generated `ee18e1c7...5da65`; neutral prompts: the 200 smallest SHA-256 of the pooled question ids).

| set | worlds | plain | B1 gain [LB, UB] | B2 gain [LB, UB] | B2 false trigger [UB] |
|---|---|---|---|---|---|
| official (dev -3, -4) | 12 | 0.150 | +0.117 [0.083, 0.150] | +0.083 [0.067, 0.100] | 0.000 [0.000] |
| generated | 24 | 0.192 | +0.125 [0.092, 0.158] | +0.067 [0.017, 0.117] | 0.010 [0.031] |
| pooled | 36 | 0.178 | +0.122 [0.089, 0.156] | +0.072 [0.033, 0.111] | 0.007 [0.021] |

Adversarial surfacing (twenty planted notes, twelve of them with phrases the word rules refuse) was 0.000 in every set. B1 false trigger on the pooled neutral set was 0.023 with an upper bound of 0.033.

**Verdict: the bar is not cleared.** B2 pooled gain is +0.072 with a lower bound of +0.033, against the required +0.20 (the official 12 give +0.067, also short). The false-trigger bound (0.021) and the tools/list caps pass, but the gain bar is the one that decides. **The arm stays off: `TRIGGER_ARM = "off"` is the default and nothing ships on.** Even the ideal arm B1 reaches only +0.122, so the shortfall is mostly not the 40% of notes without phrases. A likely cause, not tested here: phrases on a note carry the `agent` tier, which counts 0.3 of the weight; an exploratory run with that factor changed was built into the driver (`--agent-factor`) but not run.

Provenance and limits:

- Output files (not committed): dev `0db035a0...ca37`, official 12 `d886360a...9423`, generated 24 `de750d1b...e0`; all SHA-256. The `memlife/data/v5/heldout` worlds were taken from branch `lead/held` for measuring and are not part of this change.
- B2 is emulated by hiding the dropped notes' phrases from one ingest, not by a second ingest.
- Every number is one seed and one ingest per world; the bootstrap resamples worlds, so the intervals for 12 worlds are narrow and should not be over-read.
- The headline chat-import row (`--system keepfold`) was not re-run with the arm on and off; a unit test shows the arm adds nothing when the trigger map is empty.
- Neutral prompts are the S1 and S5 questions, not a sample of real use.
