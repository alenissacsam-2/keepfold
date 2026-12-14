# Move your Mem0 memories into Keepfold

Mem0 keeps your memories in its cloud platform or in the store you run with the open-source library. Save them to a file, then let Keepfold read that file.

Keepfold reads files only. It never talks to Mem0 and never sees your API key.

## How well this is tested

We made a real export with mem0ai 2.2.1, using made-up data, and the tests check this import against it. A newer version of Mem0 may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Mem0 | In Keepfold |
|---|---|
| A memory about you | A guessed line about you, marked as written by an AI. |
| A memory in a preference category (`user_preferences`, `food`, `music`, `sports`, `travel`, `hobbies`, `fashion`, `entertainment`) | A guessed line on your Preferences page. |
| A memory in any other category, or none | A guessed line on your Profile page. |
| A memory the assistant wrote, one another actor wrote, one Mem0 synthesized, or one in the `health` category | A line that waits in Review. |
| A memory that was replaced, superseded or merged | A line under `## Past`, ended on the day it was replaced. |
| The old text in an UPDATE history row | A line under `## Past`, ended on the day of the update. |
| A procedural memory, or an agent's memory with no user | A playbook note that waits in Review. |
| A deleted memory | Not imported. |
| Embeddings, scores, hashes, relations | Not imported. |

More detail:

- Dates: a memory's `timestamp`, or else its `created_at`, stamps the line `(since DAY)`.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a memory (a key, a token) is saved as `[redacted]`.
- Only the first category picks the page. On a line, scope ids (`user_id`, `agent_id`, `run_id`), `app_id`, metadata and `expiration_date` are not kept. A playbook keeps the categories and the app as tags.
- A history row needs its memory's `id`. Rows come from the memory's own `history` list, or from a top-level `history` in an export object.

## Make the export

Keepfold does not ship a Mem0 export script. With Mem0's SDK or API and your own key, list all memories for your user and save what comes back as JSON. Any of these shapes works:

- one JSON object with a `results` list (a `memories` list also works), optionally with `exported_at` and `history`;
- a bare JSON list of memories (an open-source `Memory.get_all` dump);
- JSON Lines, one memory per line;
- one memory object on its own.

Each memory's text is its `memory` field, or `data` when `memory` is missing.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source mem0 mem0-export.json
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source mem0 mem0-export.json --yes
```

Running the same file again adds only memories that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines and playbooks, run:

```bash
keepfold import undo <batch>
```

A memory you undid stays out of later runs.

## Limits

- One run reads one file.
- In JSON Lines, a bad line is skipped and the report gives its line number; the rest still imports. A line over 8 MB is skipped.
- `NaN` and `Infinity` are not valid JSON. A file holding one is read line by line as JSON Lines, so a pretty-printed export with one imports nothing.
- A file over 2 GB is not read at all, and the report says truncated.
- Mem0's graph relations between entities are not imported.

## What is tested

- Memory text, categories and scope (user, agent, session, org, project) are kept.
- A superseded memory is past and links to the newer one, and embedding and score fields are counted and dropped.
- The records read from the fixtures match a checked-in golden file, and a single memory is read in any of its shapes.
- The Mem0 fixtures import into the vault and undo cleanly.

These tests run on small hand-made files shaped like Mem0's export format (`tests/fixtures/memimport/mem0/`), and on the real export named in "How well this is tested" above.
