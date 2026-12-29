# Keepfold stability

**Your notes are plain files you own. Within Keepfold 1.x, every change only adds.**

Keepfold is in beta. This page is the promise for 1.0 and every 1.x after it. Until 1.0, anything here can still change. The MCP contract and the vault format stamp already have tests that fail when they change.

"Only adds" means a new optional key, a new event kind, a new command or a new optional argument. Nothing is renamed, retyped or taken away. Taking something away follows the [deprecation rule](#deprecation) below.

## What stays the same in 1.x

**The vault format.** Your vault is a folder of Markdown notes with YAML front matter, plus an event log. Keepfold stamps the vault with `.keepfold/format.json`, which holds `format: 1`, or `format: 2` once the notes folder is in room folders (`1-me`, `4-knowledge`, ...: a new notes folder starts there, and `keepfold vault move-to-rooms` moves an older one, with a backup and an undo). Both layouts stay readable and writable in 1.x, note ids do not change when pages move, and an older Keepfold opens a `format: 2` folder read-only. In 1.x the kinds of folder, note ids and front-matter keys you have today keep their meaning. A new optional key, folder or event kind may appear. When Keepfold edits a note, it keeps front-matter keys it does not know. Apart from the move to room folders, which you start yourself, the `format` number changes only in a major release.

**The event log.** Evidence is written to `events/YYYY/MM/<session>.jsonl`, one JSON object per line, with `schema: 1`.
- Keepfold sets `id`, `ts`, `day`, `source`, `actor`, `predicted_p` and `grader.client` itself. They are never taken from an AI app.
- `grader.model` is whatever the AI app reports about itself.
- `key` is an optional idempotency key.
- Levels and ratings are worked out from the events each time. They are never stored.
- The levels calculation skips event kinds it does not know, so a kind added later does not break it.

**Settings.** `~/.keepfold/config.yaml` has these top-level keys: `vault:`, `exclude:`, `git:`, `browse:`, `chat:`, `mcp:`, `localllm:`, `sync:` (the relay folder), `backup:`, `index:` (`local_cache`, the hot-postings settings) and `search_model:` (the search model preset). They keep their meaning, and so do the keys under them that the [guide](GUIDE.md) documents. New keys may be added. `keepfold doctor` warns about a key Keepfold does not read, such as a misspelt one; a retired key an old file still holds (`rerank`, `cloudllm`, `browse.cloud_processing`) is ignored and not flagged.

**Commands.** Every command that `keepfold --help` lists keeps its name, and its existing options keep working. New commands and options may be added. Not promised: commands that `--help` hides, and `keepfold eval` and `keepfold agent-text`, which measure and test Keepfold itself.

**What other apps run.** Keepfold writes commands into other apps' settings: `keepfold mcp` (with `--vault`) starts the MCP server, and `keepfold prime-hook` and `keepfold taint` (some with `--client`) are hooks. The Claude Code plugin also runs `keepfold session sweep`, `keepfold skill-hook` and `keepfold file-guard`. These names and options do not change in 1.x, because renaming them would break the apps you connected.

**The rules-file block.** Keepfold writes one block into the rules files of some AI apps. It sits between these two lines, which do not change:

```
<!-- keepfold:start (added by the Keepfold app; it removes this block) -->
<!-- keepfold:end -->
```

Keepfold finds its block by those lines when it updates or removes it. To remove it by hand, delete everything from the first line to the second, both included.

**What AI apps see over MCP.** The contract is saved as a snapshot, `tests/fixtures/contract/mcp-1.json`. It holds each tool's arguments and annotations (for the owner, the reader, the `--private` server and an owner's client under the five-tool option), the resource URIs, the `keepfold` prompt and the error codes. A second file, `tests/fixtures/contract/results-1.json`, holds the top-level keys of each tool's result. [tools.md](tools.md) names the snapshot by its `contract-sha` line.
- The contract can only grow: a new tool, optional argument, enum value or result key.
- A tool or argument that is removed or renamed, a changed type, an optional argument made required, a dropped enum value or a changed default fails the tests.
- Not frozen: tool descriptions, the server instructions and the `display` text.

**The set of tools.** The set of tools is not final. The setting `mcp.tools` picks `all`, `student` (ten tools, the student edition's default) or `five`, a shorter list that an AI app lists instead. The tools of each list are in the snapshot, and the contract rules above cover them. This page does not promise which tools `all` lists in a later 1.x, or that `student` and `five` stay the short options. It does not name individual tools. The snapshot is the list.

## What plugins can rely on: the seams

An add-on such as the Business edition (`keepfold-business`, a separate package) plugs into Keepfold through one small module, `src/keepfold/seams.py`. The core never imports an add-on. This is the one part of the Python code that is promised, and only the parts named here. Every other import stays not promised.

**The version.** `seams.API` is the number of this interface, today 1. A filter built for another number is refused, and a team vault that has no working filter serves nothing, so a mismatch denies; it never serves a vault unfiltered. Within 1.x, API 1 only adds, as the rest of this page does. A change that breaks it needs a new number and follows the deprecation rule below.

**What stays the same in API 1.**
- **Two entry-point groups.** `keepfold.business`, where an add-on registers exactly one entry named `filter`, and `keepfold.cli`, where it registers a Typer app that appears as `keepfold <name>`.
- **The filter.** An object with an `api` number and a method `allows(root, mode, caller)`. `mode` is `"read"` or `"write"`. Only a result of exactly `True` allows it; anything else, or an error, denies. `caller` is whatever the add-on put in `seams.acting_as`; the core never looks inside it.
- **The marker.** A vault that holds the file `.keepfold/business.json` belongs to a team. Every store a read ends in asks the filter each time, not once when it opens.
- **The functions.** `seams.check`, `seams.allowed`, `seams.acting_as`, `seams.caller`, `seams.business_mode`, `seams.mark`, `seams.release` and `seams.plugins`, with the meaning they have today.
- **The way out.** `keepfold vault release` makes a team vault a plain one again, with no add-on and no key. It keeps working in every 1.x.

**Not promised.** What a caller object holds, the contents of the marker beyond its existing keys, how long a vault's marked state is cached, and the private parts of that module. An add-on's own commands, pages and files are covered by that add-on's documentation. A later API number may add things, such as a per-page filter for connectors.

## Not promised

- The app's own web API and how the app looks.
- Python imports (`import keepfold`).
- The search and index caches inside `.keepfold/`, such as `vectors.db`. Keepfold rebuilds them. Other files there, such as `format.json`, hold real state: leave them.
- Which note a search ranks first.
- Speed on big vaults. It is measured on vaults up to 10,000 notes ([benchmarks](benchmarks/)). Larger ones are not promised.

## Graded results and guesses about you

Keepfold takes graded study results at face value. A result is recorded as it comes, from any source, and counts fully in your levels. `source` is kept for history only.

That does not cover lines an AI app writes about you. They are saved at once, but as guesses. AI apps see them marked `(ask)`, which means check with you before relying on it, and the app shows them with a "guess" label. A line stops being a guess when you confirm it in the Keepfold app. A yes that an AI app passes on for you does not count. A `//pref:` or `//fact:` line that you type yourself, where a Keepfold hook reads your message, is saved as yours. Lines you wrote yourself are served as they are.

## Upgrades

- **A vault from a newer Keepfold opens read-only.** Reading works. Writing is refused, with a message to update. If `format.json` cannot be read, Keepfold also leaves your notes alone and says why.
- **A vault with no stamp** (made by an older Keepfold) still works. Keepfold adds the stamp the next time the app or `keepfold init` opens it.
- **If your settings file cannot be read, privacy fails closed.** Every folder counts as excluded and the chat and browsing imports stay off until you fix it. `keepfold doctor` shows the problem and the fix. Keepfold keeps the last settings file that parsed as `config.yaml.bak`, and the app's Status page can restore it.
- **A settings file with a `version:` newer than your Keepfold knows is not written to.** Update Keepfold.
- **Update backs up first.** Before the app's **Update now** installs a new version, it zips your vault into `~/.keepfold/backups/<vault id>` (by default), unless the newest backup there is under a day old. If the backup cannot be made (for example, not enough free space), the update stops and says why. Keepfold keeps the newest 3 of these `update` backups.
- **A format upgrade backs up first.** Before Keepfold changes a vault to a newer format, it zips the vault into the same folder. It keeps the newest 3 of these `migrate` backups.
- **The weekly backup.** Once encrypted backups are set up (`keepfold backup setup`), the running app makes an encrypted backup into the same folder when the newest one is 7 or more days old. It keeps the newest 7 daily and 4 weekly `auto` backups (manual, update and migrate ones follow their own rules) and never makes a plain one by itself.
- **Backups and restore.** `keepfold backup` zips your vault into the same folder and keeps the newest 10 of its own. `keepfold restore ZIP [DEST]` unpacks a backup into a new or empty folder, never over a vault, and refuses a backup made by a newer Keepfold. `keepfold restore --latest [update|migrate]` picks this vault's newest backup for you. The restored vault gets a new vault id.
- **Going back to an older Keepfold.** A newer vault format opens read-only in an older Keepfold. On Windows, before **Update now** installs, Keepfold keeps the previous installer (one copy, in `~/.keepfold/previous`) and notes the backup it made, so the app can reinstall that version and name the backup to restore. Versions from before the stamp do not check it, so for those restoring the backup made before the update is enough.

## Deprecation

1. A deprecated feature keeps working for at least two minor releases and at least 90 days, whichever is longer.
2. It is listed under **Deprecated** in the release notes.
3. Removal happens only in 2.0. The one exception is a security fix, which may break compatibility in a minor release. The release notes then say why.

## Versions

From 1.0, Keepfold follows semantic versioning. Patch releases fix bugs, minor releases add things, and only major releases remove them. Before 1.0, a minor release may change things.

## Reporting a break

If an update changed your notes, settings or an AI app in a way this page rules out, [open an issue](https://github.com/alenissacsam-2/keepfold/issues) titled "Stability: ...". Include the Keepfold version before and after, the output of `keepfold doctor --report`, and keep any backup until the issue is closed. Security problems go to [SECURITY.md](../SECURITY.md), never a public issue.
