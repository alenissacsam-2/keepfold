# Move your MemPalace memories into Keepfold

MemPalace keeps a "palace" as a folder on your own computer. Point Keepfold at that folder, or at one SQLite file from it.

Keepfold reads files only. It never runs MemPalace or Chroma, and it never reads vectors or embeddings. Your palace is never changed.

## How well this is tested

We made a real export with mempalace 3.12.0, using made-up data, and the tests check this import against it. A newer version of MemPalace may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In MemPalace | In Keepfold |
|---|---|
| A fact about you in the knowledge graph | A claim, marked as written by an AI. |
| A fact about you with an end date (`valid_to`) | A line under `## Past`. |
| A fact about another person or thing | One page per entity ("MemPalace facts: <name>"), never a claim. |
| A conversation (the chunks of one source file) | One page marked private, so only local models read it. |
| A diary entry | A page marked private, so only local models read it. |
| A Markdown or text note (the chunks of one file) | One page per note file. |
| Any other drawer | A page marked private, so only local models read it. |
| A code or other project file | Not imported. |
| Revision history, closets, embeddings, vectors | Not imported. |

More detail:

- Who counts as you: an entity of type "user" or "self", or one named "user", "me", "i" or "myself". Facts about that entity become claims. This rule is unverified: it has not been checked against a real palace yet. Check the dry run.
- Ended facts: when a newer fact about you with the same predicate starts on or after the day an older one ended, the newer one replaces it. The older one stays under `## Past`.
- A claim links back to the page of the drawer it came from, and it lands in that drawer's wing.
- Notes: drawers from `.md`, `.markdown`, `.txt`, `.org`, `.rst` and `.adoc` files become one page per file, in line order.
- Dates: the time MemPalace mined a file is never used as a memory's date. A chat gets a date only when its authored time differs from its filing time. A note is dated from a date in its body, or else its file time. A diary entry is dated when it was filed. A fact is dated by its `valid_from`; the time it was extracted is kept only as a label.
- Chats are never split into turns. MemPalace does not mark roles reliably, so Keepfold does not guess who said what.
- The wing becomes the page's namespace. The room, the hall (unless it is "general") and the entity names become tags.
- Text is kept as it is, as data. MemPalace stores text as it was given, including any instructions hidden in it. Keepfold never follows instructions inside it.

## What to point Keepfold at

A palace folder, or one SQLite file from it. In a folder Keepfold looks only at these top-level files:

- `chroma.sqlite3`, the default backend, or else `sqlite_exact.sqlite3`. If both exist, only `chroma.sqlite3` is read.
- `knowledge_graph.sqlite3`
- `drawer_revisions.jsonl`, which is checked but never imported

A single SQLite file is recognised by its tables, not its name. Symlinks and other files that are not regular files are refused.

Keepfold copies each SQLite file, with its `-wal` and `-shm` files, into a private temporary folder. It reads the copy with triggers and views turned off and read-only queries, then deletes the copy before anything lands.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source mempalace ~/my-palace
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source mempalace ~/my-palace --yes
```

Each run prints a batch id. To remove everything one import added, pages and lines, run:

```bash
keepfold import undo <batch>
```

## Limits

- The user rule is unverified. Check the dry run before you write.
- Facts about other people and things never become claims. A personal vault holds lines about you only. They become pages instead.
- Chats are not split by role, and Keepfold never opens a chat's original file. If you still have the original claude.ai or ChatGPT export, import that with `keepfold import` instead.
- Revision history, closets, embeddings and vectors are never imported. Keepfold builds its own search index on your computer.
- A page longer than 200,000 characters is cut there.
- A palace whose files add up to more than 2 GB is not read at all. The report says truncated.
- Keepfold reads the whole palace before it writes anything.
- One run reads one palace. Repeat the steps for each palace you want.

## What is tested

- Drawers come through as held AI pages, dated by when they were filed, and a repeated drawer id keeps its first copy.
- Chat chunks join into one held page in chunk order.
- Triples become claims, and a newer triple that starts when an older one ended supersedes it.
- Only the palace's text is read: vector and closet rows are never read, and the source SQLite files are left untouched.

These tests run on small hand-made files shaped like MemPalace's export format (`tests/fixtures/memimport/mempalace/`), not on a real export from MemPalace. If your export differs, tell us.
