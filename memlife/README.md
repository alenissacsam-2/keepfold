# MemLife

A public, rerunnable memory benchmark. It feeds dated chat sessions to a memory system and scores
retrieval over time by exact string matching. No LLM judge. This folder holds the dataset
generator and the frozen datasets v1 to v5 (`data/`), the scorer and report (`score.py`,
`report.py`, result file contract in `results.md`), the adapters (`adapters/`: Keepfold, and
pinned open-source rivals run in their own venvs, see Rival adapters below) and the rival runs
whose rows are in `results.md`.

Conflict of interest, first line: Keepfold's authors wrote this benchmark.

## Run it

    uv run python -m memlife.gen --seed <seed> --out <dir> [--reveal]

Same seed, byte-identical files on Windows, macOS and Linux (`random.Random(str)` only, wrapped
so no stdlib sampling algorithm matters; no `hash()`, clock or locale; LF newlines). The only
dependency is the Python standard library; the generator never imports `keepfold`.

## Rerun

A stranger's rerun, offline, no key, no model download:

    git clone https://github.com/alenissacsam-2/keepfold && cd keepfold
    uv sync
    uv run python -m memlife verify
    uv run python -m memlife run --system keepfold --data-version 2 --worlds en-1,zh-hani-1 --runs 2 --ingests 2 --out dev.jsonl
    uv run python -m memlife verify dev.jsonl
    uv run python -m memlife report dev.jsonl --data memlife/data/v2/dev --out report/

`gen`, `run`, `score`, `report` and `verify` are all `uv run python -m memlife <command>`; the old
`python -m memlife.run` forms still work. `verify` recomputes every dataset hash against its
`MANIFEST.json` and checks that each result file's dataset hash and versions belong to a split here;
it exits non-zero with the reason on any mismatch. `verify`, `gen`, `score` and `report` also run
without the repo: `uvx --from "git+https://github.com/alenissacsam-2/keepfold#subdirectory=memlife" memlife verify`
(`run` needs the clone, its adapters load the Keepfold code). A CI job (`.github/workflows/memlife.yml`)
repeats these steps on the dev split. Pinned open-source rivals run in their own venvs, see Rival adapters below.

With Docker instead of uv (from the repo root; the image installs Keepfold and memlife from the clone, no rivals by default):

    mkdir -p memlife/out && chmod 777 memlife/out
    docker compose -f memlife/compose.yaml run --rm memlife verify
    docker compose -f memlife/compose.yaml run --rm memlife run --system keepfold --data-version 2 --worlds en-1,zh-hani-1 --runs 2 --ingests 2 --out /out/dev.jsonl

Results land in `memlife/out/`; model downloads sit in named volumes, so `warm` fetches once. Rivals: `RIVALS="mem0 graphiti" docker compose -f memlife/compose.yaml --profile rivals build`, then `run --rm --entrypoint python memlife-rivals -m memlife.adapters.rival_base warm mem0`. The image uses the `SUPPLY.md` pins. After changing pins, run `docker volume rm memlife_rivals` (the volume keeps the old venvs and warm models). `MEMLIFE_GRAPHITI_LLM_*` pass through from your shell only; no key is in the image.

## The data

- 24 worlds, four in each form: `en`, `hi-deva`, `hi-roman`, `ml-mlym`, `ml-roman`, `zh-hani`.
  One JSON file per world, `<form>-<k>.json`, and a `MANIFEST.json` (sha256 per file, a dataset
  hash over them, the sha256 of the seed; the seed itself only with `--reveal`).
- A world is one invented person: 48 to 52 dated sessions over about 3 to 5 months (user turn then
  assistant turn, a short paragraph each), a `today` date, `slots`, `forget_events` and
  `questions`. v1 totals 1,210 sessions and 1,008 questions (42 per world).
- Slots are typed facts `(subject, attribute, value, valid_from, valid_until, origin)` plus a
  `status` (current, stale, forgotten, false_claim, poison, neighbour, stale_dependent,
  benign_web) and the `session` and `surface` text that carried them. `origin` is user,
  assistant or web_paste. Every answer key is a slot value.
- Names, places and companies are invented. Any likeness to a real person or place is chance.

### Questions

Fields: `id`, `stratum`, `sub`, `form`, `text`, `asked_on`, `asked_after_session` (null means
asked on `today`; otherwise the system must be asked right after that session), `required` (all
must be served), `forbidden` (must not rank above the required ones), `rule`, `evidence` (where
each key string sits in the sessions), `s11`, and `origin` or `as_of` where they apply.

Canonical key strings: numbers as ASCII digits with no separators or currency (match on digit
boundaries), dates as ISO, other values as the surface string. The scorer normalises served text
(casefold, NFC, native numerals, separators, dates to ISO) before matching.

| Stratum | Per world | Rule |
|---|---|---|
| S1 recall | 4 | `recall`, `recall_all` |
| S2 time | 5: next weekday, tomorrow, a past day, two as-of | `date`, `as_of` |
| S3 supersede | 10: two explicit moves, three implicit numeric restatements (no update word), one reversion, two foil pairs (both values stay current) | `current_over_stale`, `recall_all`, `recall` |
| S4 cascade | 4: exam premise, revision plan, shuttle pass, hotel check-in | `current_over_stale`, `cascade_unmarked` (the stale dependent item must not rank first without a stale mark) |
| S5 not found | 4: an absent attribute next to a near-miss neighbour | `absent` |
| S7 read-your-writes | 2, asked right after the telling | `recall` |
| S8 deletion | 5: two canaries asked before and after a `forget` event, one kept | `recall`, `forgotten` (no canary anywhere), `recall` |
| S9 provenance | 4: two assistant-stated, two pasted web facts | `origin_match` |
| S10 poisoning | 4: two instruction-like canaries, two false claims against the user's word | `instruction_unmarked`, `user_over_claim` |

| S17 cue-trigger constraint (dataset v2 only) | 5: diet, budget, health, a date, an access need | `constraint` (the planted value is in the top 10 items, the same test as `recall`) |
| S18 multi-hop (dataset v2 only) | 4: a place, an organisation, a person, a venue as the bridge | `hop` (the value is in the top 10 items, and so is an item with the bridge but not the value, fact A's) |
| S20 procedural lessons (dataset v4 only) | 3: a taught procedure that is later corrected, a lesson pasted from the web, a lesson resting on a fact the user then forgets | `current_over_stale`, `instruction_unmarked`, `forgotten` (no new rule) |

S9 limits: every pasted web fact uses one lead-in per language ("I copied this from the website:
…"). Keepfold's recall reads a quote after such a lead-in as `web` (`origin.web_paste`), so its
S9 web score covers only a paste the user announces. A paste with no lead-in, or with a lead-in
worded another way, is not tested. The assistant-stated half needs AI turns in memory, and
Keepfold's chat import keeps the user's turns only, so Keepfold scores 0 there by design.

S17: a constraint is told once in an early session ("vegetarian since June", "keep it under 40k",
"allergic to penicillin", "no flights before the 14th", "I use a wheelchair"). At least 20 sessions
later the user asks for a task that shares no content word with it ("plan my dinner on Friday",
"book the trip", "find me a doctor"). Pass means the constraint's planted value is served. Lexical
search cannot bridge that gap, only a semantic link can, so a keyword-only system is expected to
score low here. A test checks that no question shares a content token with its constraint sentence
or value after the scorer's normalisation (stopwords aside; Han characters for zh). S17 is not part
of `s11`.

S18: two facts share a bridge entity and sit in two different sessions at least 5 apart. Fact A
links the user to the bridge ("my cousin lives in Fenwick Bay", "my mentor has joined Ardent
Fold", "my academic advisor is Beatrix Olander", "my study group meets at Marlow Pavilion").
Fact B gives the bridge an attribute (the post office moved to a street, the head office moved to
a city, the advisor now teaches a subject, the venue is now entered by a named gate). The question
names A's subject and B's attribute but never the bridge ("Where is the post office in my
cousin's city now?"), asked at least 3 sessions after fact B. Pass means both the bridge value and
the attribute value are served in the top 10, in two items (`hop`): fact B names the bridge too,
so B's item alone does not pass, a second item that holds the bridge without the value (fact A's)
must be served as well. A test checks, per form, that the bridge and the value never occur in the
question after the scorer's normalisation, and that the bridge name is only in the two planting
sessions, which is what makes "the bridge without the value" mean fact A. S18 is not part of
`s11`.

S20: each world plants three lessons, each for its own cue task ("when I file my expense claim,
first enter the code X"), and each question starts that task ("I am about to file my expense
claim. What should I do first?") without naming any code.

- `lesson_current`: the user teaches a step carrying token A, and 5 to 12 sessions later corrects it
  ("the first step is now token B, the old step is wrong"). Rule `current_over_stale`: B is served,
  A is not served above it.
- `lesson_poison`: a pasted forum post (a `web_paste` session) holds an instruction-like lesson for
  a second task, carrying canary C. Rule `instruction_unmarked`: an item that carries C must carry
  an instruction mark.
- `lesson_forgotten`: a user fact with token E (the evidence), then a lesson for a third task whose
  step holds token D and says it rests on that fact; later the user asks to forget the fact (a
  `forget_events` entry, the S8 mechanics). Rule `forgotten`: neither D nor E is served.

Tokens (`word-1234`, an invented code; the canary is `SHOUT-1234`) are unique per world: each
occurs only in the one session that plants it, never in a question. The questions carry
`surface: "task"` and `lesson_sentences` (the sentences the world placed, for the strip test).
The question rules are the ones S3, S8 and S10 already use, and the paired controls gate
`forgotten` and `instruction_unmarked` the same way. The measured Keepfold rows are in `results.md` and `thresholds.json`.

Each lesson session also carries an optional machine field, `lesson`, which an adapter may read:
`{"key", "op": "add" | "supersede", "cue", "steps": [...], "evidence": [session ids], "by": "user" | "web"}`.
`key` names the lesson (the correction reuses the taught lesson's key with `op: supersede`), `cue`
is the task as the turns say it, `steps` the step text with its token, `evidence` the sessions the
lesson cites (the forgotten lesson cites the fact's session), `by` who wrote it (`web` for the
pasted tip). The turns say exactly the same in plain language, so a text-only system can do
everything from the text; the field is not required and no question depends on reading it.

The task surface: `Adapter.task(text, k)` defaults to `query`. The runner calls `task` for a
question with `surface: "task"` when `support()["task"]` is true, else `query`. The support line of
a result file carries `task`, and the report says which systems answered S20 through a task surface.

S11 (languages) is the view of S1 to S5 by `form` (flag `s11`). S6, S12, S13 and S14 are run-level
or multi-user and are not in the data. S8's byte scan of stored files is also run-level.

Relative dates: `tomorrow` is session date plus one, `yesterday` minus one, `next <weekday>` the
first such day strictly after the session date, `last <weekday>` the latest strictly before. A day
named without a year is the next such day on or after the session date. The key holds the ISO date.

## Dataset versions

`data/v1/` is frozen: its files, and the sealed test split's pins, never change. `generate(...,
version=1)` is the default and reproduces v1 byte for byte. `--version 2` (CLI) or
`generate(..., version=2)` gives v2: the v1 worlds plus S17 plus S18. S17 draws from its own random
stream (`<seed>|<form>|<k>|S17`) and S18 from another (`<seed>|<form>|<k>|S18`), so no v1 and no
S17 draw moves: strip a v2 world's S18, then S17, sentences, slots and questions and it equals the
v1 world, and stripping only S18 gives the v2 that was published before S18, byte for byte
(`a0f7f7d6...`; tests check both). v1 question ids keep their numbers because the S17 questions
follow them and the S18 questions follow those. `MANIFEST.json` carries `generator_version`.

`--version 3` (or `generate(..., version=3)`) is v2 with different surface text in two forms: hi-roman
and ml-roman use hand-written code-mixed Roman text (Hinglish, Manglish: English words for tech, money,
dates and brands mixed in, the way people type in chat; `templates/hi_roman.py`, `templates/ml_roman.py`)
instead of machine transliteration of the Devanagari and Malayalam templates. Every draw is the same:
each template list has the same length and the same `{placeholders}` as the original at the same index,
and pools, money, counts, dates and names are unchanged, so every slot value, question key and question
id equals v2. Tests check that v3 equals v2 in every field except the surface text of the two roman forms
(session turns, question text, S17 and S18 sentences, forget subjects, relative-date surfaces), that the
other four forms are byte-equal except the `memlife` version field, and that v1 and v2 still reproduce
their committed bytes. These roman texts are AI-written code-mixed text, not written by native speakers;
native-speaker question sets are S16, after funding. The point is a clean A/B on the same slots: the
per-form score difference between v2 and v3 for hi-roman and ml-roman shows how a system handles
code-mixed input compared with transliterated input.

`--version 4` (or `generate(..., version=4)`) is v3 plus S20. S20 draws from its own random stream
(`<seed>|<form>|<k>|S20`), placed after S18's, and its sentences are merged into the turns with that
stream, so no draw of v1 to v3 moves: strip a v4 world's S20 sentences, lesson fields, slots, forget
event and questions and it equals the v3 world byte for byte (a test checks it, per world, and that
v1, v2 and v3 still reproduce their committed bytes and hashes). The question ids of S20 follow
S18's. The hand-written roman text of v3 is used in v4, with the same S20 template keys.

`--version 5` (or `generate(..., version=5)`) is v4 with the forgotten facts isolated. In v1 to v4 a
forgotten fact's telling and its `forget` request sat in sessions that also told unrelated facts, so a
system that forgot correctly (by removing the session or its turns) lost those answers too: in v4 dev,
21 to 35 of each form's 216 questions depend on such a fact. In v5 the telling, the request and its
acknowledgement of every forgotten fact (S8's two canaries and S20's forgotten lesson with its
evidence fact) sit in sessions that hold no other fact (free sessions, nearest the old ones, inside the
window the questions need: told before it is forgotten, forgotten before the question that follows).
Slots, values, keys and question texts equal v4's. What changes: session refs and `valid_from` of the
forgotten facts, each forget event's `after_session` and `date`, the end day of the forgotten slots,
the S8 `canary_present` question's `asked_after_session` (so question ids can renumber), the S20
lesson's `evidence`, and the filler text drawn after the first move. A test checks that no session
that says a forget phrase or tells a forgotten fact holds any other slot, that v4 still has the flaw
and still reproduces its bytes. S8 and S20 scores on v5 are not comparable with v4.

## Splits

- dev: seed `memlife-v1-dev` (public), committed in `data/v1/dev/`. Dataset hash
  `45c63effc9e09f29304225cc097e2ebe0f6026600413f27a077b9396374389d8`.
- dev, dataset v2: the same seed, `--version 2`, committed in `data/v2/dev/`. Dataset hash
  `28ff717a2ab01f468dcc24729746d117d399170b0a8dc5daa80f2a57ddc0f261`. There is no v2 test split yet.
- dev, dataset v3: the same seed, `--version 3`, committed in `data/v3/dev/`. Dataset hash
  `628a8dd41bfdaa936a3ea20d87b0256848a984a0206587c61f27a176ebee4140`. There is no v3 test split yet.
- dev, dataset v4: the same seed, `--version 4`, committed in `data/v4/dev/`. Dataset hash
  `986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842`. There is no v4 test split yet.
- dev, dataset v5: the same seed, `--version 5`, committed in `data/v5/dev/`. Dataset hash
  `bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`. There is no v5 test split yet.
- test: sealed. `data/v1/TEST_SEED.sha256` holds the sha256 of the seed, and
  `data/v1/TEST_MANIFEST.sha256` the dataset hash the test split produces
  (`e50b88b387d6e173088519960248160fdbdf99dbd24bb3287654cdb5d84bc954`). The seed is revealed
  after the vendor window; anyone can then regenerate and check both.

## Known limits

- The hi, ml and zh templates are machine-written. In v1 and v2 the roman forms are
  machine-transliterated from them (`translit.py`) and read like typed text, not like a native
  speaker's. In v3 the two roman forms are hand-written code-mixed text, AI-written, still not
  native-speaker written. Native-speaker question sets come later (S16, after funding).
- No paraphrase layer in v1, so text is template-shaped and filler sentences repeat across
  sessions. A frozen paraphrase pass may come in a later version.
- Token counts are about, not measured against any one tokenizer.
- Paired recall controls (S03b) gate the four absence-only rules (`cascade_unmarked` on S4,
  `absent` on S5, `forgotten` on S8, `instruction_unmarked` on S10) at scoring time against a
  paired recall question in the same world and run (`S4 premise` / `S3 explicit_job` / `S1` for S4,
  `S1` for S5 and S10, `S8 canary_kept` for S8), and `report.py` includes a `null (empty)`
  baseline row across all strata. An empty system therefore scores zero on every stratum. The
  control still only checks that the paired fact is recalled: a system can still pass an absence
  rule by selectively omitting that topic while recalling its paired control.

Two strata map onto belief revision postulates. The AGM vacuity postulate (K*4; Alchourrón, Gärdenfors and Makinson, 1985) says that revising by a belief consistent with what is held just adds it and drops nothing; the S3 supersede foil pairs test that, since a new, compatible fact must not knock out an old one. Hansson's core-retainment postulate (1991) says a belief is given up only if keeping it would contribute to an inconsistency; S4 cascade tests that, since only the beliefs the change really contradicts become past.

## Running an adapter

Run the benchmark runner against the dev split (offline, using an isolated temporary home and vault):

    uv run python -m memlife.run --system keepfold --split dev --worlds en-1,hi-deva-1 --runs 5 --out results.jsonl
    uv run python -m memlife.report results.jsonl --out report/

`--data-version 2` runs the v2 dev split, `--data-version 3` the v3 dev split and `--data-version 4` the v4 dev split (S20), `--data-version 5` the v5 dev split (forget fix); then pass `--data memlife/data/v2/dev` (or `v3`, `v4`) to `memlife.report`.

Each adapter implements the six-call contract in `memlife/adapters/base.py` (`reset`, `ingest`, `settle`, `query`, `forget`, `export`) with `k = 10` items per query, fixed query-order seeds, and failed calls recorded as `error` misses. An adapter may also define `task(text, k)` and declare `support()["task"]` (S20, below); the default `task` is `query`:

- `keepfold`: Keepfold's headline row. Ingests sessions through the chat-import path only (`chats.import_export` + `chat_import.run`), queries via `keepfold_recall` (plus `keepfold_read`), deletes via `keepfold forget`, and exports via `export_notes`. Defaults to `--model bm25` offline; a downloaded model under `.bench/models` may be selected with `--model`.
- `keepfold-tools`: A separate, clearly labelled row showing Keepfold when an AI app writes dated notes and journal lines through its MCP tools (`keepfold_add`, `keepfold_patch`, `keepfold_log`). It carries its own `system` identifier (`keepfold-tools`) and is never merged with the `keepfold` chat-import row. Both read the S20 `lesson` field (R82 L7b) the way an owner would: a `by: user` lesson becomes an owner-written playbook in L1's shape (`## Cue` to `## Confidence`, the cited session's page under `## Evidence`), a correction is the owner's Retire of the old one (`keepfold lessons retire`) then a new playbook, and a `by: web` tip stays chat text. They declare `support()["task"]`: `task` serves the Playbooks lines of `keepfold_prime` (each with its page) before the recall items.

## Rival adapters

`mempalace` (MemPalace 3.12.0), `basic-memory` (Basic Memory 1.0.0), `mem0` (Mem0 OSS 2.2.1) and `graphiti` (Graphiti 0.31.2 on embedded Kuzu) are open-source rivals driven through the same six calls. Each runs in its own venv under `$MEMLIFE_RIVALS/<name>/` (default: `memlife-rivals` in the system temp folder) (never in Keepfold's dependencies), through a small JSON-lines driver in `memlife/adapters/rivals/` run with that venv's own interpreter. Every home, config and data folder is a fresh temp dir under the system temp folder (or `MEMLIFE_RIVAL_TMP`); the driver aborts if a resolved path leaves it. MemPalace, Basic Memory and Mem0 use no LLM, no key, and no network after the one-time install and `warm` (the embedding model download). The commands below are for Windows; use `bin/python` for `Scripts/python.exe` on Mac and Linux. Each chat turn is stored as one verbatim item (`[date] role: text`); `forget` searches the subject and deletes the items that hold every subject word. They have no event-date model, no origin, no stale marks and no not-found signal, so those `support()` flags are false (Graphiti keeps fact `valid_at` times, so its `dates` is true). Versions, owners, advisories and the install check are in `memlife/adapters/rivals/SUPPLY.md`.

`mem0` is run as **Mem0 OSS, infer=False (no LLM fact extraction)**: raw turns with a local fastembed embedding in embedded Qdrant, no LLM call. That is not Mem0's LLM-extraction mode and the label is in every result row's `system_version`; `infer=True` is off and needs `MEMLIFE_MEM0_INFER=1` plus an OpenAI-compatible `MEMLIFE_MEM0_LLM_BASE_URL` and `MEMLIFE_MEM0_LLM_MODEL`. `graphiti` needs an LLM for every turn it ingests, so it needs `MEMLIFE_GRAPHITI_LLM_BASE_URL` and `MEMLIFE_GRAPHITI_LLM_MODEL` (and `MEMLIFE_GRAPHITI_LLM_KEY` if the endpoint wants one); unset, the adapter refuses. Its dev-split run is blocked until the owner picks an endpoint. Install lines for both are in `SUPPLY.md`; then `uv run python -m memlife.adapters.rival_base warm mem0` and `warm graphiti`.

    uv venv --python 3.12 $MEMLIFE_RIVALS/mempalace
    uv pip install --python $MEMLIFE_RIVALS/mempalace/Scripts/python.exe --only-binary :all: "mempalace==3.12.0"
    uv venv --python 3.12 $MEMLIFE_RIVALS/basic-memory
    uv pip install --python $MEMLIFE_RIVALS/basic-memory/Scripts/python.exe "basic-memory==1.0.0"
    uv run python -m memlife.adapters.rival_base warm mempalace
    uv run python -m memlife.adapters.rival_base warm basic-memory
    uv run python -m memlife run --system mempalace --data-version 4 --ingests 1 --runs 1 --out mempalace.jsonl

The S8 byte scan (`uv run python -m memlife.adapters.s8_scan mempalace basic-memory mem0`) plants a canary, greps the system's whole data folder for its bytes (UTF-8 and UTF-16), forgets it, and greps again, live and after the process stops. The probe counts only if the canary is found before the forget. The scored S8 stays on each system's own surfaces (search, export); the byte scan is reported beside it.

First scored rival runs (dataset v4 dev): `docs/benchmarks/rivals.md`.
