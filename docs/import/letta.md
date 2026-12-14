# Move your Letta memories into Keepfold

Letta keeps an agent's memory in blocks. You can save an agent as an Agent File (a `.af` JSON file), or you can use the memory repository (MemFS), which is a folder of Markdown files. Point Keepfold at either one.

Keepfold reads files only. It never talks to Letta and never sees your API key. Your file or folder is never changed.

## How well this is tested

This import is tested on hand-written files only. We wrote them from Letta's docs and source code, not from a real export. A real export may carry fields this guide does not name, so check the Review list after you import. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Letta | In Keepfold |
|---|---|
| A block labelled `human`, or a label that starts with `human` or `user` | A guessed line for each non-empty line of the block, on your Profile page, marked as written by an AI. |
| A block whose label holds `persona`, `guardrail` or `rules` | One page marked private, so only local models read it. Never a line about you. |
| Any other block, `about_me` included | One page titled `Letta block: <label>`. |
| A MemFS file in the top-level `skills` folder | A playbook note that waits in Review. |
| An agent's messages | One chat per agent, with only your own turns. |
| A system, tool, empty or group message | Not kept. |
| A block's `description`, `limit` and `read_only` | Not kept. |
| An agent's `tools` (their source code), `mcp_servers`, `secrets`, `tool_exec_environment_variables`, `llm_config` and `system` | Never read. |
| `skills`, `files` and `sources` entries in an Agent File | Not read. |

More detail:

- Persona blocks describe the agent, not you, so they never become a line. They land as a page you can look at.
- Only a `human` or `user` block becomes lines. In the public sample Agent File, `about_me` describes the agent's community, not the user, so it lands as a page.
- Lines: a leading `-`, `*` or `•` is dropped. A block gives at most 1000 lines, and a line over 500 characters is cut at a word.
- Dates: in an Agent File, a block's `created_at` stamps its lines `(since DAY)` and dates its page. A MemFS file has no date. A chat is dated from its first message.
- Your turns: the messages with the role `user`. Assistant messages are not kept.
- A block that two agents share lands once.
- In MemFS, a file's block label is its `label` key, else its file name. A MemFS file named `MEMORY.md` is a block like any other.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a block (a key, a token) is saved as `[redacted]`.

## Make the export

Keepfold does not ship a Letta export script. Use either of these:

- An Agent File. Save your agent from Letta as a `.af` file. Keepfold reads its `agents` and `blocks` lists, each agent's `memory_blocks`, `block_ids` and `messages`.
- A MemFS folder. Keepfold reads every `.md` file in it, in sorted order, down to 8 folders deep.

Any other JSON shape is skipped and the report says unknown shape.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source letta agent.af
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source letta agent.af --yes
```

For a MemFS folder, give the folder in place of the file. Running the same file again adds only items that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines, pages and playbooks, run:

```bash
keepfold import undo <batch>
```

An item you undid stays out of later runs.

## Limits

- Only one Agent File was checked against the real format, a public sample. For MemFS, only the frontmatter keys `label` and `description` are confirmed. The folder layout (a `system` folder or files at the top) is not verified, and Keepfold does not need it. Check the dry run.
- Entries in `skills`, `files` and `sources` of an Agent File are not supported. Archival passages are not part of the format.
- In MemFS, only a folder named `skills` at the top of the folder makes playbooks. A skill file in a deeper folder is read as a block.
- In MemFS, the folder `.git` is skipped. Links and files that are not Markdown are ignored without a count. Other folders that start with a dot are read.
- A MemFS file over 800,000 bytes is skipped. Only the first 5000 Markdown files are read, and the report does not say when more were left.
- A page longer than 200,000 characters is cut there, and the report does not say so.
- A block whose text changed lands as a new page or new lines. The old ones stay.
- A MemFS folder is read up to 2 GB in all. An Agent File over 2 GB is not read. The report says truncated.
- One run reads one Agent File or one folder.

## What is tested

- Human-block lines come through as profile claims, and the persona block is held as a page, never as a claim.
- Each agent's chat comes through with only its user and assistant text.
- Tool code and system-prompt text in an agent file are not imported.
- Memory folders skip links, git data and other files, and handle deep nesting and bad bytes.

These tests run on small hand-made files shaped like Letta's export format (`tests/fixtures/memimport/letta/`), not on a real export from Letta. If your export differs, tell us.
