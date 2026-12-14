# Move your MemOS memories into Keepfold

MemOS keeps your memories as a graph of text memories, in the store you run. Save that graph to a file, then let Keepfold read the file.

Keepfold reads files only. It never talks to MemOS and never sees your keys.

## How well this is tested

We made a real export with MemoryOS 2.0.33, using made-up data, and the tests check this import against it. Tree and general memory are not covered. A newer version of MemOS may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In MemOS | In Keepfold |
|---|---|
| A `UserMemory` | A guessed line on your Profile page, marked as written by an AI. |
| A `LongTermMemory`, or a memory with no type | A guessed line on your Profile page. |
| A `PreferenceMemory` | A guessed line on your Preferences page. |
| A `PreferenceMemory` whose `preference_type` is `implicit` | A line that waits in Review. |
| A memory of any other type | A line that waits in Review. |
| A memory with the status `resolving` | A line that waits in Review. |
| A memory with the status `archived`, or one merged into another by a `MERGED_TO` edge | A line under `## Past`, ended on the day of the import. |
| An older version in a memory's `history` | A line under `## Past`, ended on the next version's date. |
| An `OuterMemory`, a `RawFileMemory`, or a node whose `type` is `summary` or `topic` | A page. |
| A `SkillMemory` | A playbook note that waits in Review. |
| A `WorkingMemory`, a `context` memory, tool schema or tool trajectory memory | Not imported. |
| Parametric or activation memory (weights, KV caches) | Not imported. |
| A memory with the status `deleted` | Not imported. |
| Embeddings, `confidence`, edges other than `MERGED_TO` | Not imported. |

More detail:

- The type is read from `metadata.memory_type`, or from `memory_type` on the node. The text is the node's `memory` field. A `PreferenceMemory` with no `memory` text uses `metadata.preference`.
- A node already typed as a user or preference memory keeps that type, even when its `type` says `summary` or `topic`.
- Dates: a line's `metadata.created_at` stamps it `(since DAY)`. A line that waits in Review has no date. A history version ends on the next version's `created_at`, or for the last one on the memory's `updated_at`. With neither, it ends on the day of the import.
- A page takes its title from `metadata.key`, and its tags from `metadata.tags`. A page whose status is `resolving` is saved marked private, so only local models read it.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a memory (a key, a token) is saved as `[redacted]`.
- Only the text of a line is kept. The user id, the session id, the cube id, the tags, the sources and the other metadata are not.
- Parametric and activation memory is skipped even when it only shows up as a top-level key of the dump.

## Make the export

Keepfold does not ship a MemOS export script. MemOS's `TreeTextMemory` saves its graph with `dump`, as one JSON file. The file's name comes from your MemOS config, so it is not fixed. Any of these works:

- the graph dump: one JSON object with a `nodes` list and an `edges` list, where each node is `{id, memory, metadata}` and each edge is `{source, target, type}`;
- a bare JSON list of nodes;
- one JSON object holding the nodes as a list under `memories`, `results` or `items`;
- a folder of `.json` files.

For a folder, Keepfold reads the `.json` files at the top of it, in name order, up to 100 of them. It skips subfolders and symbolic links. Put the dump in a folder by itself, or point Keepfold at the file.

The answer of the MemOS server API (`/get_all`) and MemOS Cloud are not supported: their shapes are not confirmed.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source memos memos-dump.json
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source memos memos-dump.json --yes
```

Running the same file again adds only memories that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines, pages and playbooks, run:

```bash
keepfold import undo <batch>
```

Something you changed since the import stays, and the undo message counts it. A memory you undid stays out of later runs.

## Limits

- One run reads one file, or one folder.
- A file that is not valid JSON, or not UTF-8, is skipped and listed in the report. In a folder, the other files still import.
- `NaN` and `Infinity` are not valid JSON, so a file holding one is skipped.
- A single file over 2 GB is not read at all. In a folder, files are read in name order until their sizes pass 2 GB; the rest are not read.
- Edges are not imported, except that a `MERGED_TO` edge moves the merged memory under `## Past`. `PARENT`, `RELATE_TO`, `FOLLOWS`, `INFERS` and `AGGREGATE_TO` edges are dropped.
- Working, context, tool, parametric and activation memory is never imported. The report counts what was skipped and says why.

## What is tested

- Graph nodes come through as claims, playbooks and pages, with their links and their user, session and namespace scope.
- Transient, tool and deleted memories are skipped and counted.
- Parametric or activation memories are skipped, and fields that look like secrets or scores are dropped.
- A folder of JSON files is read file by file, and an unreadable file is skipped and counted.

These tests run on small hand-made files shaped like MemOS's export format (`tests/fixtures/memimport/memos/`), not on a real export from MemOS. If your export differs, tell us.
