# Bring in memories you copied from an AI app

ChatGPT, Claude, Gemini and other AI apps keep a list of what they remember about you, but none of them exports it as a file. Copy the list from the app, paste it into a text file, and let Keepfold read that file.

Keepfold reads the file only. It never talks to the app the text came from.

## What moves over

| In your file | In Keepfold |
|---|---|
| A bullet or numbered line | A guessed line about you on your Profile page. |
| A line that starts with a date | The same, stamped `(since DAY)` with that date. |
| Any line inside a fenced block | A guessed line about you. |
| A plain line outside a fence, with no bullet and no date | Skipped. |
| A blank line or a fence line | Skipped. |

More detail:

- One line is one memory. The bullet (`- `, `* `, `• `, `+ `, `1. ` or `1) `) and the date are taken off; the rest goes in as written.
- Every line is a guess, marked as written by an AI, never as something you confirmed. AI apps get it marked (ask) until you confirm it.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. The same line twice in one file lands once, even with different case or spacing.
- A secret in a line (a key, a token) is saved as `[redacted]`.

Dates:

- A date is `YYYY-MM-DD` at the start of the line, after any bullet. It can stand alone or sit in brackets `[2026-03-01]`, in parentheses `(2026-03-01)`, before a colon `2026-03-01:` or before a dash `2026-03-01 - `.
- It is read as the day the app saved the memory.
- A date that is not a real day, such as `2026-13-40`, is not a date. The line then counts only with a bullet or inside a fence.

## Make the file

Open the app's list of saved memories, select it all and copy it. Paste it into a plain text file, for example `memories.txt`, one memory per line.

If the copied lines have no bullets, wrap the whole list in a fence: a line of three backticks before it and another after it. Every line inside then counts.

```text
- Prefers short answers
- 2026-03-01: Studies physics at university
* Uses uv for Python
```

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source paste memories.txt
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source paste memories.txt --yes
```

Running the same file again adds only lines that are new. Each run prints a batch id. To remove the lines one import added, run:

```bash
keepfold import undo <batch>
```

A line you undid stays out of later runs of the same file.

## Limits

- Only the date shapes above are read. Any other date stays part of the text, and a line with no bullet outside a fence is skipped.
- Lines are not merged or split. A memory that wraps over two lines becomes two lines, or the second is skipped.
- Every line lands on your Profile page. Move a line to Preferences or Goals yourself if it belongs there.
- A file over 2 GB is not read at all, and the report says truncated.

## What is tested

- Dated lines and dated bullets all read as entries, and the date is kept as the entry's time.
- A date that is not real, such as 2026-02-30, gives no date, and the text is kept.
- Importing the same pasted file a second time adds nothing, and the CLI says "Nothing new".
- A pasted file imports into the vault, and undoing the batch returns the vault to its earlier state.

These tests run on small hand-made pasted-text files (`tests/fixtures/memimport/paste/`), not on text copied from a real AI app. If your text reads differently, tell us.
