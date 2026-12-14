# Move your Supermemory memories into Keepfold

Supermemory's v3 and v4 APIs end on 31 Dec 2026. Take your export from the v5 routes below, and do it before that date.

Keepfold reads files only. It never talks to Supermemory and never sees your API key. You make a folder of files with `curl` in your own shell, then point Keepfold at the folder.

## How well this is tested

This import is tested on hand-written files only. We wrote them from Supermemory's docs and source code, not from a real export. A real export may carry fields this guide does not name, so check the Review list after you import. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Supermemory | In Keepfold |
|---|---|
| A memory | A fact line. Keepfold marks it as written by an AI. |
| A memory marked `isInference` | A held line. It stays a guess until you confirm it. |
| A memory marked `isStatic` | A fact line with a "profile" hint. |
| A memory with older versions | One live line, plus the older versions as lines under `## Past`. |
| A forgotten memory | Not imported. |
| A document | A page. |
| An `extends` or `derives` relation | A link on the memory. |
| A namespace or container tag | Kept with each item as its scope. |

More detail:

- Dates: if a memory carries a date from the world (`documentDate`, `eventDate` or `temporalEventStartMs`), that date is used. Otherwise Keepfold uses the day Supermemory created the memory.
- Expiry: a memory's `forgetAfter` date is kept as its expiry.
- Version chains: Keepfold follows `updatesMemoryId`, `parentMemoryId`, `nextVersionId` and `rootMemoryId`. The newest version is the live line. A memory with `isLatest` set to false also goes to `## Past`.
- Edges: an edge of type `updates` is skipped, because the chain already comes from the memories. An edge whose two ends are not both in your files is skipped as dangling.
- Documents: a document needs some text (`content` or `summary`). Without it, it is skipped. A document that says it came from an agent is marked as written by an AI. Other documents are marked unknown.

## Make the dump folder

Use the v5 routes. The commands below are for a bash shell (Git Bash or WSL on Windows, or the macOS or Linux terminal) and need `curl` and `jq`. Set your key in your own shell, and keep it there. Never paste it into Keepfold or into a chat.

```bash
export SUPERMEMORY_API_KEY="paste-your-key-here"
```

List your namespaces:

```bash
curl -s https://api.supermemory.ai/namespaces \
  -H "Authorization: Bearer $SUPERMEMORY_API_KEY"
```

Make a folder, then save the memories of one namespace. Replace `NAMESPACE` with the name from the list above.

```bash
mkdir supermemory-dump
curl -s -X POST "https://api.supermemory.ai/ns/NAMESPACE/list/memories" \
  -H "Authorization: Bearer $SUPERMEMORY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{}' | jq -c '.memories[]' > supermemory-dump/memories.jsonl
```

Save the documents. The text is left out unless you ask for it, and each page holds at most 100 documents:

```bash
curl -s -X POST "https://api.supermemory.ai/ns/NAMESPACE/list/documents?limit=100" \
  -H "Authorization: Bearer $SUPERMEMORY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"include":{"content":true}}' | jq -c '.documents[]' > supermemory-dump/documents.jsonl
```

If the answer has a `pagination.nextCursor`, ask again with `&cursor=<that value>` added to the address and use `>>` instead of `>` so the new page is added to the file.

Keepfold reads up to three files in the folder, by these names:

- `documents.jsonl`
- `memories.jsonl`
- `edges.jsonl`

Each holds one JSON object per line. Any of them can be missing. A line that is not valid JSON is skipped and counted. Links to files are not followed.

You can also give Keepfold a single file instead of a folder. It reads a v5 list page (an object with `memories` or `documents`), a bare list of memories, or one of the three `.jsonl` files on its own.

There is one more shape. Supermemory has a hidden v5 route, `POST /ns/NAMESPACE/graph?limit=100`, that returns `nodes`, `edges` and `nextCursor` in one answer. Keepfold reads a saved page of it too. Supermemory does not document this route, so it can change. The two list routes above are the safe choice.

Two things to know about what the list routes return:

- The memories route lists only the latest version of each memory. Older versions reach `## Past` only if they are in your files.
- Forgotten memories are not imported either way.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source supermemory supermemory-dump
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source supermemory supermemory-dump --yes
```

Each run prints a batch id. To remove everything one import added, pages and lines, run:

```bash
keepfold import undo <batch>
```

Run it again on the same folder and Keepfold skips what already landed.

## Limits

- Embeddings and scores are never imported. Keepfold drops any field called `embedding`, `embeddings`, `score`, `similarity` or `vector`, and counts what it dropped. It builds its own search index on your computer.
- Keys and tokens are never kept. Any field with `token` or `key` in its name is dropped and counted, whether it sits at the top or inside `metadata`.
- Forgotten memories and empty ones are skipped. So are lines that are not JSON, and objects it does not recognise.
- Imported inferences stay guesses. A memory Supermemory inferred lands as a held line. Keepfold does not treat it as something you said until you confirm it.
- Memories are marked as written by an AI, because an engine made them.
- Documents bring their text only (`content`, else `summary`). Other fields are kept as plain notes or dropped.
- One namespace per call. Repeat the steps for each namespace you want.
- Size: your files together can be up to 2 GB, and one line up to 8 MB.

## What is tested

- A memory's text, its document date and its first container tag come through, and the document date is kept as the world time.
- Memories marked forgotten are left out and counted, and a secret in the metadata is dropped.
- A version chain of three memories becomes one live line and two past lines.
- The Supermemory fixtures import into the vault and undo cleanly.

These tests run on small hand-made files shaped like Supermemory's export format (`tests/fixtures/memimport/supermemory/`), not on a real export from Supermemory. If your export differs, tell us.
