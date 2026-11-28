# Keepfold stability

**Your notes are plain files you own. Within Keepfold 1.x, every change only adds.**

Keepfold is in beta. This page is the promise for 1.0 and every 1.x after it. Until 1.0, anything here can still change. The MCP contract and the vault format stamp already have tests that fail when they change.

"Only adds" means a new optional key, a new event kind, a new command or a new optional argument. Nothing is renamed, retyped or taken away. Taking something away follows the [deprecation rule](#deprecation) below.

## What stays the same in 1.x

**The vault format.** Your vault is a folder of Markdown notes with YAML front matter, plus an event log. Keepfold stamps the vault with `.keepfold/format.json`, which holds `format: 1`. In 1.x the folders, note ids and front-matter keys you have today keep their meaning. A new optional key, folder or event kind may appear. When Keepfold edits a note, it keeps front-matter keys it does not know. The `format` number changes only in a major release.

**The event log.** Evidence is written to `events/YYYY/MM/<session>.jsonl`, one JSON object per line, with `schema: 1`.
- Keepfold fills in `id`, `ts`, `day`, `session`, `kind`, `mode`, `source`, `predicted_p`, `grader` and `schema` itself. An AI app cannot choose them.
- `key` is an optional idempotency key.
- `grader` is `{client, model}`. Keepfold fills in the client name. The model name is whatever the AI app says about itself.
- Levels and ratings are worked out from the events each time. They are never stored.
- Keepfold skips event kinds it does not know, so a new kind does not break an older 1.x.

**Settings.** `~/.keepfold/config.yaml` has these top-level keys: `vault:`, `exclude:`, `git:`, `browse:`, `chat:`, `localllm:` and `cloudllm:`. They keep their meaning, and so do the keys under them that the [guide](GUIDE.md) documents. New keys may be added. `keepfold doctor` warns about a key Keepfold does not read, such as a misspelt one.

**Commands.** Every command that `keepfold --help` lists keeps its name, and its existing options keep working. New commands and options may be added. Not promised: commands that `--help` hides, and `keepfold eval` and `keepfold agent-text`, which measure and test Keepfold itself.

**The rules-file block.** Keepfold writes one block into the rules files of some AI apps. It sits between these two lines, which do not change:

```
<!-- keepfold:start (added by the Keepfold app; it removes this block) -->
<!-- keepfold:end -->
```

Keepfold finds its block by those lines when it updates or removes it. To remove it by hand, delete everything from the first line to the second, both included.

**What AI apps see over MCP.** The contract is saved as a snapshot, `tests/fixtures/contract/mcp-1.json`. It holds each tool's arguments and annotations (for the owner, the reader and the `--private` server), the resource URIs, the `keepfold` prompt and the error codes. A second file, `tests/fixtures/contract/results-1.json`, holds the top-level keys of each tool's result. [tools.md](tools.md) names the snapshot by its `contract-sha` line.
- The contract can only grow: a new tool, optional argument, enum value or result key.
- A tool or argument that is removed or renamed, a changed type, an optional argument made required, a dropped enum value or a changed default fails the tests.
- Not frozen: tool descriptions, the server instructions and the `display` text.

**The set of tools.** The 1.0 set of tools is not final. Some tools may be merged or renamed before 1.0. When that happens, the old names stay as aliases for all of 1.x. This page does not name individual tools. The snapshot is the list.

## Not promised

- The app's own web API and how the app looks.
- Python imports (`import keepfold`).
- The search and index caches inside `.keepfold/`, such as `vectors.db`. Keepfold rebuilds them. Other files there, such as `format.json`, hold real state: leave them.
- Which note a search ranks first.
- Speed on big vaults. It is measured on vaults up to 10,000 notes ([benchmarks](benchmarks/)). Larger ones are not promised.

## Graded results and guesses about you

Keepfold takes graded study results at face value. A result is recorded as it comes, from any source, and counts fully in your levels. `source` is kept for history only.

That does not cover lines an AI app writes about you. They are saved at once, but as guesses. AI apps see them marked `(ask)`, which means check with you before relying on it, and the app shows them with a "guess" label. A line stays a guess until you confirm it in the Keepfold app. Lines you wrote yourself are served as they are.

## Upgrades

- **A vault from a newer Keepfold opens read-only.** Reading works. Writing is refused, with a message to update. If `format.json` cannot be read, Keepfold also leaves your notes alone and says why.
- **A vault with no stamp** (made by an older Keepfold) still works. Keepfold adds the stamp the next time the app or `keepfold init` opens it.
- **If your settings file cannot be read, privacy fails closed.** Every folder counts as excluded and the chat and browsing imports stay off until you fix it. `keepfold doctor` shows the problem and the fix. Keepfold keeps the last settings file that parsed as `config.yaml.bak`, and the app's Status page can restore it.
- **A settings file with a `version:` newer than your Keepfold knows is not written to.** Update Keepfold.
- **Going back to an older Keepfold.** Versions from before the stamp do not check it. Before you go back to one, make a copy of your vault. `keepfold backup` zips it.

## Deprecation

1. A deprecated feature keeps working for at least two minor releases and at least 90 days, whichever is longer.
2. It is listed under **Deprecated** in the release notes.
3. Removal happens only in 2.0. The one exception is a security fix, which may break compatibility in a minor release. The release notes then say why.

## Versions

From 1.0, Keepfold follows semantic versioning. Patch releases fix bugs, minor releases add things, and only major releases remove them. Before 1.0, a minor release may change things.

## Reporting a break

If an update changed your notes, settings or an AI app in a way this page rules out, [open an issue](https://github.com/alenissacsam-2/keepfold/issues) titled "Stability: ...". Include the Keepfold version before and after, the output of `keepfold doctor --report`, and keep any backup until the issue is closed. Security problems go to [SECURITY.md](../SECURITY.md), never a public issue.
