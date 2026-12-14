# Move your Zep or Graphiti memories into Keepfold

Zep keeps its graph in Zep's cloud, and Graphiti keeps it in a graph database you run. Take a dump of it, then let Keepfold read the files.

Keepfold reads files only. It never talks to Zep or to your database and never sees your API key. You make the dump yourself, then point Keepfold at it.

## How well this is tested

This import is tested on hand-written files only. We wrote them from Zep and Graphiti's docs and source code, not from a real export, because it needs a graph database and an AI model to store anything. A real export may carry fields this guide does not name, so check the Review list after you import. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Zep or Graphiti | In Keepfold |
|---|---|
| A fact about you | A claim, marked as written by an AI. |
| A fact about you that was invalidated | A line under `## Past`. |
| A fact about another person or a thing | A page for that entity. |
| A message episode | A page marked private, so only local models read it. |
| A thread | A chat. |
| An embedding or a score | Not imported. |

More detail:

- Who counts as you: a node labelled `User`, or the node named by `user_node_uuid`. Facts from that node become claims. Every other node becomes one page per entity. This rule is unverified. It was written from Zep's docs and Graphiti's classes, not from a real export.
- A page holds the entity's summary first, then its facts. A page is never a claim. Your vault keeps lines about you only.
- Messages: a message episode is not split by role. The messages of one group become one page marked private, so only local models read it. When the dump also has threads, the threads carry those messages and the message episodes are skipped.
- Invalidated: a fact that was invalidated is kept, but as past, not as live.
- Dropped: embeddings and scores are never read.

## Make the dump

Keepfold does not ship a Zep dump script yet. With Zep's SDK or API and your own key, list your user's graph nodes, edges and episodes, and your threads with their messages. With Graphiti, read the same from your own database. Save each list as JSON.

Save the dump as a single file, or as a folder. Symlinks are refused.

A single file is one JSON object holding `nodes`, `edges`, `episodes` and `threads` lists. `entities` and `facts` are accepted as other names for `nodes` and `edges`.

A folder holds up to five files, by these names:

- `episodes.json`
- `threads.json`
- `nodes.json`
- `edges.json`
- `meta.json`, optional, holding `user_id`, `graph_id` and `user_node_uuid`

Any of the first four can be missing.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source zep zep-dump
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source zep zep-dump --yes
```

Each run prints a batch id. To remove everything one import added, pages and lines, run:

```bash
keepfold import undo <batch>
```

## Limits

- The user rule is unverified. Keepfold decides what is about you from a `User` label or `user_node_uuid`. Check the dry run before you write.
- Facts about other people and things never become claims. A personal vault holds lines about you only. They become pages instead.
- Message episodes are not split by role. Keepfold does not guess who said what.
- Invalidated facts are kept as past, not as live lines.
- Embeddings and scores are never imported. Keepfold builds its own search index on your computer.
- Keepfold reads the whole dump before it writes anything.
- One run reads one dump. Repeat the steps for each graph you want.

## What is tested

- Facts come through as claims, with valid_at as the start time, and an invalidated fact is past until its invalid time.
- A newer fact that starts when an older one ended supersedes it, and a fact with a different relation is not in that chain.
- Episodes come through as chats with mapped roles, and entity summaries become pages with their facts.
- A dump folder is read file by file, symlinks are not followed, and instruction-like text is kept as data.

These tests run on small hand-made files shaped like Zep or Graphiti's export format (`tests/fixtures/memimport/zep/`), not on a real export from Zep or Graphiti. If your export differs, tell us.
