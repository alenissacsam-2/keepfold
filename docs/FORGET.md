# Forget

Forget removes one thing you told Keepfold, from every place Keepfold keeps a copy, and then prints a receipt of what it removed and what it could not reach. This page says exactly what that covers. For the settings around it, see [PRIVACY.md](PRIVACY.md#forgetting-one-thing).

This is a description of what the program does on your computer. It is not legal advice, and it makes no claim about any law.

## What you can forget

| You want to forget | Command |
|---|---|
| A page: a note, a person, a saved chat page | `keepfold forget <id>`, for example `keepfold forget people/asha` or `keepfold forget trip-with-priya` |
| One line about you on a `me/` page | `keepfold forget me/profile^c-abcde` (the `^c-…` id is at the end of the line) |
| A site or a category from your browsing | `keepfold browse forget --site example.com` or `--category health` |

A concept, area or domain lives in `catalog.yaml`, not in a page of its own, and `keepfold forget` tells you to edit or remove it there. A `me/` page is forgotten one line at a time, never whole.

`keepfold forget` asks you to confirm first. `--yes` skips the question. A forget cannot be undone.

## What it removes, and where

Keepfold looks for the page or line, then for the text of it in each store it owns:

- **The page or line itself.** A line goes together with the `## Past` lines that led to it. A person's page goes together with the voice samples and drafts addressed to that person.
- **The event log** (`events/`). Each event that holds the text is rewritten in place, with `[forgotten]` where the text was. The event keeps its id, time, day, kind and grade, so your levels and `keepfold undo` still add up.
- **Keepfold's own pages:** session notes, summaries, `log.md`, `Today.md`, `index.md`, `inbox.md` and saved chat pages. An `inbox.md` line that holds the text goes whole.
- **The working files under `.keepfold/`:** the search log, the X-ray, the local Chat's history and the other ledgers.
- **Chat transcripts Keepfold keeps itself**, under `~/.keepfold/claude-chat`. They are swept, or deleted when the page you forget is that chat's own page. A forgotten chat is marked so a re-import skips it.
- **The search index** (`.keepfold/index.db`). The page is dropped and the freed space is scrubbed. If the file cannot be scrubbed, it is deleted and built again.
- **Temp files from interrupted writes** (`.<name>.<8 characters>.tmp`, over 10 minutes old) in the vault folder, `.keepfold/` and `.keepfold/tmp` that hold the text; the receipt counts them. A younger one that holds it (a write still running) stays, and the receipt's "cannot remove" list names it.
- **Search vectors** for the page, in every model's copy, including the raw vector files.
- **The night ledger** (`.keepfold/night.sqlite`), which holds ids and hashes, never text. The page's rows and its chats' rows go.
- **The databases themselves.** They are compacted (`VACUUM`, with the write-ahead log emptied) so a deleted row does not stay in free space.
- **Damaged copies** Keepfold moved aside earlier (`*.damaged-*`). They cannot be cleaned safely, so they are deleted. Live stores are rebuilt from your pages.
- **The rules files** Keepfold writes your pinned core into for other AI apps (Cursor, VS Code, Codex's `AGENTS.md`). They are rewritten, and the receipt names each.
- **The forget list** (the tombstone ledger). This one adds something rather than removing it: Keepfold writes keyed fingerprints of the forgotten page, phrases and line to `events/<year>/<month>/redact.jsonl`. It never writes the text. The fingerprints are why importing the same export again leaves the thing out, why every read of the log shows `[forgotten]`, and why restoring an older backup or syncing another device forgets it again. They are made with a key kept outside the vault, in your system's credential store.

### Derived copies and a stopped forget

Some things Keepfold writes rest on a page: an about-me line it took from a chat, a week or month rollup that lists your notes. Keepfold keeps a link for each, made of ids only (a `derived_from` log event; a rollup page is its own link). When you forget a page, every item that rested on it is flagged for your review (a `derived_flag` event), the receipt names them ("flagged for your review"), and `keepfold forget` shows the count in its confirmation first. Keepfold does not rewrite them: they may still repeat what you forgot in other words. Review them, or forget them too. A flagged rollup rebuilt without the forgotten page clears its own flag.

The forgotten phrases go on the forget list before any page or line is removed, so a forget that is cut off (power loss, a crash, a closed window) is finished by Keepfold's next periodic pass, which also deletes the chat transcripts a stopped forget left.

A page that is a link (a symlink) is forgotten by removing the link. The file it points to is yours and is not touched; the receipt says where it is.

### The name sweep

The forgotten text is also searched for in other places, so a chat that names the thing in fewer words loses it too.

- A page's id is swept only where it stands alone or as a link (`[[id]]`, `folder/id`), never inside another word.
- A title, a line or the words of a `//forget:` are swept only when they are specific: 12 characters or more, or 4 or more with two words or more. From chats, 12 or more.
- Names are swept harder. Name phrases found in the forgotten text, such as "Farah Siddiqui" or "Hunter 350", are swept everywhere, however short. A person's name is swept from 4 characters, one word too.

The sweep matches exact text, in any case and spacing. A paraphrase is not found. When a name sweep may have removed a mention of someone else with the same name, the receipt says so. Anything too short to sweep safely is named in the receipt.

## The receipt

A forget prints its receipt as it finishes. Here is one, from a throwaway vault with invented data. The page was a note about a trip. Two folder paths are shortened and the key is not shown.

```
$ keepfold forget trip-with-priya
Forget note page notes/trip-with-priya.md everywhere Keepfold keeps it? This cannot be undone. [y/N]: y
forgot note page notes/trip-with-priya.md: removed the page; 1 cache files swept; 2 search vectors; search index scrubbed; 1 databases compacted
Short names from it were redacted wherever they appear, chats included: "Hampi trip with", "Hampi trip with Priya", "Nair in March", "Priya Nair", "Priya Nair in", "Priya Nair in March", "Trip with Priya", "Trip with Priya Nair", "We planned the Hampi", "planned the Hampi" and 7 more. A chat that used them for something else lost them there too.
Future imports skip it: importing the same chat export, notes, calendar or browsing history again leaves it out. Restoring an older backup beside this vault, or syncing another of your devices, forgets it again. Keepfold keeps fingerprints of it, never its text, locked with a key kept outside the vault.
Keepfold cannot remove:
- The vault's git history still holds the old versions. Keepfold never rewrites it; to remove them for good, run git filter-repo yourself: git -C "C:\Users\you\Notes" filter-repo --invert-paths --path "notes/trip-with-priya.md" for a page, or --replace-text <file> (one `literal:<text>==>[forgotten]` line each) for a line, then delete any remote or cloned copy too.
- Backups: 0 zips in C:\Users\you\.keepfold\backups hold the vault as it was, as does any zip made with `keepfold backup --to`; delete them to remove it.
- Raw exports under raw/ and the export files you imported (in Downloads or wherever you saved them) still hold what they held.
- AI apps keep what they were already sent: chats in Claude, ChatGPT and other apps, and any memory they keep of their own.
```

What the "removed" line counts depends on what existed: events redacted, own pages swept, chat transcripts swept, rules files rewritten, and so on. A forget of a line prints the same kind of receipt, starting `forgot a line on me/profile: removed 1 claim lines; …`.

### Check it yourself

`keepfold verify-forgotten` searches your notes folder and `~/.keepfold` for a string and tells you where any copy is left. It reads files and never writes, and it never goes online.

```
$ keepfold verify-forgotten --stdin      (the string, "Priya Nair", piped in)
Searched for a string of 10 characters (never shown, stored or logged), in the vault folder and the app home.
Read 28 files, 0.2 MiB.

Not scanned (this check cannot see these):
  - Git history of the vault: a forget does not rewrite it (the .git folder is left out).
  - OS backups: File History, Time Machine, shadow copies and restore points.
  - Cloud-sync version history and recycle bins (OneDrive, Dropbox, iCloud, Syncthing).
  - Other apps' own copies: AI apps' chat histories, editors' caches and recent-file lists.
  - The swap file, the pagefile and the hibernation file.
  - Freed disk sectors: deleted files stay on the disk until they are overwritten.
  - Archives inside archives, and the FTS5 index terms of a database inside an archive (its bytes are searched, its index is not queried).

No copy of this string in these places.
```

- You type the string at a hidden prompt, or pipe it in with `--stdin`. It is never taken from the command line, because shell history and the process list would keep it. It must be at least 4 characters.
- It looks for UTF-8, UTF-16 and JSON-escaped forms, in two Unicode spellings, ASCII in any case, also inside `.zip` and `.gz` files and in the full-text index terms.
- A report names each file, form, count and byte position, never the text around a match.
- Exit code 0: no copy found and everything was read. 1: a copy was found. 2: none found, but something could not be read (in use, encrypted, damaged). 3: bad input.
- The "Not scanned" list is printed every time, also when nothing was found.

## What a forget cannot reach

Keepfold names these in the receipt. Where something can be done, it is listed here.

| Left behind | Why | What you can do |
|---|---|---|
| **The vault's git history.** Every older version of the page or line stays in `.git`. | Keepfold never rewrites history (it would break clones and sync). | Run the `git filter-repo` command the receipt prints, then delete any remote or cloned copy. |
| **Backups.** Zips in `.keepfold/backups/` and any made with `keepfold backup --to`. | They are snapshots of the vault as it was. | Delete them. For sealed backups, `keepfold backup shred --before <date>` makes the shreddable ones unreadable. This is not erasure: a copy of `keyring.age` or of the file made earlier still opens. A portable sealed backup carries its own key, so delete the file. |
| **Copies you made yourself**, such as a folder copy or a backup on a USB stick. | Keepfold does not know where they are. | Delete them. |
| **What AI apps already received.** Chats in Claude, ChatGPT and other apps, and any memory those apps keep. | The text left your computer in a chat. A forget in Keepfold cannot reach another company's servers or an app's own files. | Delete the chat or memory inside the app. Claude Code keeps its own transcript of a chat in `~/.claude/projects`; when you forget a Claude Code chat, the receipt names it. |
| **A cloud model's copy**, if you used the cloud model option that older versions of Keepfold had. | What it was sent is outside the vault. | Ask the provider, under its own terms. |
| **Raw exports and files you imported**, under `raw/` or in Downloads. | They are the original files. | Delete them. The receipt lists each raw file a page was made from. |
| **Rules-file backups** (`*.keepfold-<date>.bak`) beside AI apps' rules files, when they still hold the text. | They are older copies that existed before the rewrite. | Delete them, and check the rules files the receipt names. |
| **Watched folders and Zotero.** They keep their files, and Keepfold keeps their paths so an unchanged file is not read again. | Keepfold does not edit your source files. | Delete the file there, or stop watching its folder. A file that changes later comes in without the forgotten text. |
| **Sync bundles not yet applied by every device.** With Keepfold's own sync, a forget on one computer reaches the others at their next sync. | Until every device has applied it, a bundle in the sync folder can still hold the forgotten text, as ciphertext only your own devices can open. | `keepfold forget` says so. Run `keepfold sync now` on each computer. A computer deletes only its own bundles, and only after every live device it sent them to has acknowledged them (it also clears a revoked computer's bundles); it never deletes a peer's. |
| **A synced folder's history.** OneDrive, Dropbox, iCloud and similar keep versions and a recycle bin. | They sit outside the program. | Clear them in that service. |
| **Your own pages that still mention it.** | Keepfold leaves what you wrote and lists those pages. | Edit them. |
| **Text too short or common to sweep.** | Sweeping "Python" from every chat would remove other things too. | Edit by hand where the receipt says. |
| **Operating system traces:** backups such as File History and Time Machine, the swap and hibernation files, freed disk sectors. | They are outside Keepfold. `verify-forgotten` lists them as not scanned. | Use your system's own tools. |
| **Another process's queued writes.** When the command line forgets while the MCP server runs, the server's queued log rows are out of reach until it writes them. | Different programs. | Wait for it to write, or close the AI app, then run `keepfold verify-forgotten`. |
| **A search index file another program holds open.** | It cannot be scrubbed while open. | Close Keepfold's other windows and AI apps, then run `keepfold index rebuild`. The receipt says when this happened. |

## The ways to forget

- **Command line.** `keepfold forget <id>`, as above. This works for a page and for a line.
- **A `//forget:` line in a chat.** Type `//forget: <words from the line>` at the start of a line in Claude Code, Codex or Gemini CLI.
  - If the words match one line about you strongly (at least 60% of its content words), Keepfold retires that line at once, so AI apps stop getting it. The Keepfold app then sweeps it from everywhere else one day later (Needs you shows "Forgetting in 23 h" with Undo, which cancels the sweep and puts the line back, live again). The app must be running for the sweep. A `//forget` in text that may be pasted (a prompt over 20 lines or 1,500 characters, one in a quote or code, one not at the start of a line, one that reads like a promotion, or a prompt with any line that is not a //pref, //fact or //forget line) retires nothing and becomes a card.
  - If the words match none or several, nothing changes. A card in the app's Review lists up to five candidates for you to pick from. Retiring from that card forgets the line and shows its receipt.
  - A `//forget:` forgets a line about you, not a page. For a page, use the command.
  - The hook that reads your prompt treats the line as your own words. A `//forget:` that a model sends over MCP, or that comes from an imported chat, only proposes: it becomes a Review card and retires nothing.
- **Review.** The `//forget:` card, as above.
- **MCP.** An AI app cannot erase for you. `keepfold_write(op="forget")` (`keepfold_patch(op="forget")` under the `all` tool set) only proposes a forget: nothing is deleted until you click yes in the app or answer yes to the next prompt. An AI app can also retire a line with `keepfold_patch`, which moves the line to `## Past` and keeps history, and that is not a forget. Only `keepfold forget`, the `//forget:` line you type and the Review card sweep every store. What an AI app writes after you forget is checked against the same list; your own typing is not. A forgotten phrase in an AI app's write becomes `[forgotten]`, and the reply's `next` says "A forgotten phrase was left out." An AI app cannot cancel a pending `//forget`; only the Undo click in the Keepfold app does.

## Related

- [PRIVACY.md](PRIVACY.md#forgetting-one-thing) for the full list and the forget-key details.
- [CORRECT.md](CORRECT.md) for fixing a wrong fact instead of removing it.
