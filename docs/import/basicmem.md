# Move your Basic Memory notes into Keepfold

Basic Memory keeps your notes as Markdown files in a folder on your own computer. Point Keepfold at that folder, or at one note file.

Keepfold reads files only. It never runs Basic Memory, never reads its SQLite index, and never changes your notes.

## How well this is tested

We made a real export with basic-memory 1.1.0, using made-up data, and the tests check this import against it. A newer version of Basic Memory may write its files differently. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Basic Memory | In Keepfold |
|---|---|
| A note (a `.md` file) | One page with the whole note text. |
| A note's `tags` | The page's tags. |
| A note's `created` date | The page's date, and `(since DAY)` on every line from that note. |
| An observation, `- [category] text` | A guessed line about you, marked as written by an AI. |
| An observation in the category `preference` or `preferences` | A guessed line on your Preferences page. |
| An observation in the category `goal` or `goals` | A guessed line on your Goals page. |
| An observation in any other category, `decision` included | A guessed line on your Profile page. |
| A relation, `- relation_type [[Target]]` or `- [[Target]]` | Not imported as a link. The page text still holds it. |
| A task box (`- [ ]`, `- [x]`), or anything inside a code fence | Not a line. The page text still holds it. |
| A note with no text, or a file that is not UTF-8 | Skipped. |
| A dot folder (`.git`, `.obsidian`, `.basic-memory`), or a file that is not `.md` | Not read. |
| Other frontmatter keys, `type`, `permalink`, the SQLite index | Not imported. |

More detail:

- Whose lines: Keepfold does not check whom a note is about. Every observation in every note becomes a guessed line about you, including observations in a note about someone else. Check the dry run.
- Page title: the `title` key, else the first `# ` heading, else the file name.
- Observations: the text after the category is the line. Its `#tags` are cut from the line and not kept. A `(context)` stays in the line. A line over 500 characters is cut at a word.
- Dates: only `created` is read. File modified times are not used, because they change when you copy a folder. A note with no `created` has no `(since DAY)`, and its page is dated the day you import.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a note (a key, a token) is saved as `[redacted]`.
- Who wrote it: Basic Memory does not mark AI-written notes, and Keepfold does not guess. Every imported line is marked as written by an AI and never as confirmed by you.
- A `[[link]]` inside prose is not a relation. The page text keeps it as it is.

## Make the export

There is nothing to export. Your Markdown notes are the source. Point Keepfold at:

- the folder that holds your notes, with any subfolders (down to 8 levels), or
- one note file.

Keepfold does not follow links (symlinks or junctions), and the report counts each one it skips.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source basicmem ~/basic-memory
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source basicmem ~/basic-memory --yes
```

Running the same folder again adds only notes and lines that are new or whose text changed. Each run prints a batch id. To remove everything one import added, pages and lines, run:

```bash
keepfold import undo <batch>
```

A note you undid stays out of later runs.

## Limits

- One run reads one folder or one note.
- Relations between notes are not imported as links. A personal vault has no place for them yet. The page text keeps them.
- A note whose text changed lands as a new page. The old page stays.
- A note over 1 MB is skipped, and so is any file after the first 20,000. A folder nested deeper than 8 levels is skipped. The report counts each of these.
- A page longer than 200,000 characters is cut there.
- A folder whose notes add up to more than 2 GB is read only up to that size. The report says truncated.
- Frontmatter is read as plain `key: value` lines and lists. A nested key is ignored.

## What is tested

- Note titles, observations and relations come through as pages, claims and links, and a relation that names a note links to that note.
- A created date in a note's front matter is kept as the memory's time, and a date that does not parse gives no time.
- Symlinks are skipped, and ignored folders and files are left out.
- Note text that reads like an instruction is kept as plain data.

These tests run on small hand-made files shaped like Basic Memory's export format (`tests/fixtures/memimport/basicmem/`), not on a real export from Basic Memory. If your export differs, tell us.
