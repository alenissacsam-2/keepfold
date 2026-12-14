# Move your Redis Agent Memory memories into Keepfold

Redis Agent Memory keeps long-term memories and per-session working memory, either in the open-source Agent Memory Server you run or in Redis's managed product. Save them to a file, then let Keepfold read that file.

Keepfold reads files only. It never talks to Redis or to a memory server and never sees your keys.

## How well this is tested

We made a real export with the Redis Agent Memory Server, using made-up data, and the tests check this import against it. Long-term memory is not covered. A newer version of Redis Agent Memory Server may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Redis Agent Memory | In Keepfold |
|---|---|
| A long-term memory of the type `semantic` or `episodic`, or with no type | A guessed line on your Profile page, marked as written by an AI. |
| A long-term memory of the type `message`, or of any other type | A line that waits in Review. |
| A memory with `documentManaged` set | Not imported. |
| A memory inside a working memory | The same as a long-term memory. |
| A working memory's messages | One chat page per session, with only your own messages. |
| Vectors, `dist`, scores, hashes | Not imported. |
| A session's `context` and `data` | Not imported. |

More detail:

- Dates: a memory's `event_date`, when it has one, stamps its line `(since DAY)`. Without one, its `created_at` does. A line that waits in Review has no date.
- A memory with `documentManaged` set belongs to a document. Import the document itself instead.
- Only the text of a line is kept. Topics, entities, the `pinned` flag, the user, session and namespace ids, `metadata` and `attributes` are not.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a memory (a key, a token) is saved as `[redacted]`.
- A chat keeps only the messages with the role `user`, `human`, `me` or `owner`. Each is dated by its `created_at`, else by the session's `created_at`, else by the day of the import. A session with none of your messages is skipped.
- A memory or session with an `id` (`session_id` for a session) is recognised on a later run. One without is recognised by its text.
- The managed product's names (`memoryId`, `ownerId`, `namespaceId`, `sessionId` and so on) are read as the same fields as the open server's. Both spellings work.

## Make the export

Keepfold does not ship a Redis export script. With the Agent Memory Server's API, or the managed product's, and your own key, save what comes back as JSON. Any of these shapes works:

- one JSON object that is a page of long-term search results: a `memories` list, with `total` and `next_offset` allowed;
- a bare JSON list of memories;
- JSON Lines, one memory per line;
- one working memory, an object with `session_id`, a `messages` list and a `memories` list;
- a list of working memories;
- one object with a `sessions` list of working memories.

Each memory's text is its `text` field. Search results come in pages, so to combine several pages put the memories in JSON Lines, one per line.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source redis redis-export.json
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source redis redis-export.json --yes
```

Running the same file again adds only memories that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines and chats, run:

```bash
keepfold import undo <batch>
```

Something you changed since the import stays, and the undo message counts it. A memory you undid stays out of later runs.

## Limits

- Not confirmed: the managed product's REST field names. Its docs show the Python names, so Keepfold accepts both spellings.
- One run reads one file.
- In JSON Lines, a bad line is skipped and the report gives its line number; the rest still imports. A line over 8 MB is skipped.
- `NaN` and `Infinity` are not valid JSON. A file holding one is read line by line as JSON Lines, so a pretty-printed export with one imports nothing.
- A file over 2 GB is not read at all.
- A memory with no text, one that is not an object, and a working memory with no messages are skipped and listed in the report.
- Memories marked `documentManaged` are not imported.

## What is tested

- Semantic memories come through as claims, and episodic events keep their event date as the world time.
- Message-type and preference-note memories are held for review, not made live.
- Working-memory sessions come through as chats, one per session, with their turns.
- Bad UTF-8 and deep nesting are handled, and instruction-like text is kept as data.

The working-memory tests also run on a real export from the Agent Memory Server (`tests/fixtures/memimport/redis/real_working_memory.json`, made with the real server, no key). The long-term-memory tests run on small hand-made files shaped like the export format, not on a real export, because storing a long-term memory needs an embedding key.
