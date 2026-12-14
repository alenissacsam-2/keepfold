# Move your Cognee memories into Keepfold

Cognee can write what it knows as a COGX archive: a folder of JSON Lines files, or a zip of one. Point Keepfold at that folder or zip.

Keepfold reads files only. It never talks to Cognee, never sees your keys, and never extracts the zip to disk. It never reads `permissions.json`, which holds user emails and password hashes.

## How well this is tested

This import is tested on hand-written files only. We wrote them from Cognee's docs and source code, not from a real export. A real export may carry fields this guide does not name, so check the Review list after you import. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Cognee | In Keepfold |
|---|---|
| A fact (`facts.jsonl`) | A guessed line, marked as written by an AI. Its text is `fact_text`, or else "subject predicate object". |
| A memory (`memories.jsonl`) | A guessed line, marked as written by an AI. |
| A memory with `semantic_kind` `preference` | A guessed line on your Preferences page. |
| A memory with `semantic_kind` `commitment` | A guessed line on your Goals page. |
| A fact or memory of any other kind | A guessed line on your Profile page. |
| A fact or memory with an end (`valid_to` or `invalid_at`), or one that another fact replaced (`invalidated_by`) | A line under `## Past`. |
| A fact or memory with an evidence entry whose role is `inferred`, or whose confidence outcome is `contradicted` | A line that waits in Review. |
| A fact or memory with the tag `health` (a memory's categories count as tags) | A line that waits in Review. |
| A fact or memory with `semantic_kind` `procedure` | A playbook note that waits in Review. |
| A document (`documents.jsonl`) | One page, with the document's title and tags. |
| A memory block (`memory_blocks.jsonl`) | One page titled with the block's label. |
| An entity with a description, unless it is a person | One page titled with the entity's name. Its aliases become tags, like `alias:Ash`. |
| An entity of type `person`, `human`, `user` or `people` | Not imported. |
| An entity with no description | Skipped. |
| An episode (`episodes.jsonl`) | A chat with only your own turns. |
| A document, entity or memory block with the tag `health`, or one marked contradicted | A page marked private, so only local models read it. |
| The edge a fact draws between two entities | Not imported. |
| Content hashes, checksums, confidence scores, embeddings, ranking weights | Not imported. |

More detail:

- Dates: `valid_from` (or `valid_at`) stamps a line `(since DAY)`. Without it, `created_at` does. A line that waits in Review has no date.
- A line under `## Past` ends on its `valid_to` day when it has one.
- A fact or memory that is both ended and inferred waits in Review, not under `## Past`.
- Your turns: an episode's turns with the role `user`, `human`, `me` or `owner`. Other turns are not kept.
- Raw graph nodes (`nodes.jsonl`): an `Entity` node is read like an entity, and a `Triplet` node becomes a guessed line from its `text`. A `DocumentChunk` node and every other node type are skipped and counted.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a memory (a key, a token) is saved as `[redacted]`.
- Scope ids, metadata, `mime_type`, origin and the rest of a record's fields are not kept.

## Make the export

Keepfold does not ship a Cognee export script. Use Cognee's COGX export, which writes a folder. Keepfold reads these files in it:

- `manifest.json`
- `documents.jsonl`, `episodes.jsonl`, `entities.jsonl`, `facts.jsonl`, `memories.jsonl`, `memory_blocks.jsonl`
- `nodes.jsonl`, the raw graph nodes

Any file may be missing. Point Keepfold at the folder, or at a zip of it. In a zip the files may sit at the top or inside one folder.

The reader follows COGX version 0.2. It also reads 0.1 archives. If `manifest.json` names a `cogx_version` whose first number is above 0, Keepfold refuses the archive and imports nothing.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source cogx ~/cognee-export
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source cogx ~/cognee-export --yes
```

For a zip, give the zip file in place of the folder. Running the same archive again adds only items that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines, pages and playbooks, run:

```bash
keepfold import undo <batch>
```

An item you undid stays out of later runs.

## Limits

- The reader is written from Cognee's COGX source and from hand-made test archives. It has not been checked against a real Cognee export. The shape of a raw `Entity` node's `is_a`, and which node types a real `nodes.jsonl` holds, are unconfirmed. Check the dry run.
- Keepfold does not check whom a fact or memory is about. Every fact and memory becomes a guessed line about you, so a fact about another person lands on your Profile page too.
- One run reads one archive.
- A bad line is skipped and the report names the file and the reason. A line over 8 MB is skipped. `NaN` and `Infinity` are not valid JSON, so a line holding one is skipped.
- A link in a folder, or a link, unsafe path or duplicate member in a zip, is skipped and counted.
- A fact or memory whose validity ends in the future still counts as ended. It goes under `## Past`.
- A zip with more than 10,000 members, or a zip over 2 GB, is not read, and the report says truncated. A folder is read up to 2 GB in all, and the report says truncated if more was left.
- A page longer than 200,000 characters is cut there.
- Cognee's graph edges, embeddings and ranking numbers are not imported.

## What is tested

- A zip archive reads to the same records as the folder it was made from.
- Episodes come through as chats with their turns, facts as claims with links, and entity descriptions as pages.
- Zip entries with unsafe paths or links are refused, and a zip bomb stops at the total size cap.
- An archive from a newer major format version is refused, not guessed at.

These tests run on small hand-made files shaped like Cognee's export format (`tests/fixtures/memimport/cogx/`), not on a real export from Cognee. If your export differs, tell us.
