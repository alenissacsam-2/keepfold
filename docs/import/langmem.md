# Move your LangMem memories into Keepfold

LangMem keeps memories in a LangGraph Store, a database your own app opens. The Store has no export of its own, so you dump its items into a file with a short script, then let Keepfold read that file.

Keepfold reads files only. It never talks to your Store or its database and never sees your keys. It never reads embeddings or search scores.

## How well this is tested

We made a real export with langmem 0.0.30, using made-up data, and the tests check this import against it. A newer version of LangMem may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In your Store | In Keepfold |
|---|---|
| A LangMem `Memory`, or a flat value with `content`, `text` or `memory` | A guessed line on your Profile page, marked as written by an AI. |
| A `Triple` (`subject`, `predicate`, `object`) | A guessed line on your Profile page, worded "subject predicate object". |
| A value whose `kind` has "profile" in it, such as `UserProfile` | A guessed line on your Profile page for each non-empty text field, worded "field: value". |
| An `Episode` (`observation`, `thoughts`, `action`, `result`) | A playbook note that waits in Review. |
| Any other value | One page marked private, so only local models read it. It holds the text and number fields as "name: value" lines. |
| An item with no value, or a value with no text | Skipped. |
| Embeddings, scores, `updated_at`, namespace, key | Not imported. |

More detail:

- Value shapes are read by what they look like, never by a schema, because you pick the value. Both the wrapped LangMem form, `{"kind": "Memory", "content": {"content": "..."}}`, and the flat form work.
- Text keys are tried in this order: `content`, `text`, `memory`.
- A profile gives one line per text field. A field that is a number, such as `age`, is left out.
- An episode is an agent lesson, not a fact about you, so it never becomes a line.
- Lines all go to your Profile page. Keepfold does not guess Preferences or Goals from a LangMem memory.
- Dates: an item's `created_at` stamps its line `(since DAY)`. Its `updated_at` is not used.
- A page from an item with a placeholder in its namespace, such as `{user_id}`, gets the tag `unrendered-namespace`.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A line over 500 characters is cut at a word. A secret in a memory (a key, a token) is saved as `[redacted]`.

## Make the export

Keepfold does not ship a LangMem export script. The developer who owns the Store dumps its items to a JSON Lines file, one item per line. Write a file such as `dump.py`:

```python
import json

for ns in store.list_namespaces():  # `store` is your own Store, opened as in your app
    for i in store.search(ns, limit=100000):
        print(json.dumps(i.dict()))
```

Run it as:

```bash
python dump.py > items.jsonl
```

Each line is one object with `namespace`, `key`, `value`, `created_at` and `updated_at`. The namespace is a list, and a dotted string also works. A search item adds a `score`, which Keepfold drops.

If the Store holds memories of other people, dump only your own namespaces. Keepfold does not check whom a memory is about.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source langmem items.jsonl
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source langmem items.jsonl --yes
```

Running the same file again adds only items that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines, pages and playbooks, run:

```bash
keepfold import undo <batch>
```

An item you undid stays out of later runs.

## Limits

- The item shape comes from LangGraph's `Item.dict()`. Keepfold has not been run on a dump from a real database. Its test files are hand-made. Check the dry run.
- One run reads one file.
- A bad line is skipped and the report gives its line number. A line over 8 MB is skipped. `NaN` and `Infinity` are not valid JSON, so a line holding one is skipped. The rest still imports.
- A file over 2 GB is not read at all, and the report says truncated.
- Only the top level of a value is read. A nested value is not imported.
- Links between memories are not imported. A Triple becomes text, not a link.
- A line or page whose text changed lands as a new one. The old one stays.

## What is tested

- Store items come through as claims, playbooks and pages, and the namespace is kept as the memory's scope.
- Profile fields come through one claim per field, and episodes are held for review as playbooks.
- Blank lines, lines that are not objects, lines with no value and bad JSON are counted and skipped, not fatal.
- Text that reads like an instruction is kept as plain data, and NUL or lone-surrogate characters are cleaned out.

These tests run on small hand-made files shaped like LangMem's export format (`tests/fixtures/memimport/langmem/`), and on the real export named in "How well this is tested" above.
