# Forgetting, with proof

This page shows a forget from start to finish, with output from a real run. The rules are in [PRIVACY.md](PRIVACY.md#forgetting-one-thing) and [GUIDE.md](GUIDE.md). Here you get a walkthrough, a sample receipt, a sample check, what a clean result means, and the limits in one place.

The samples come from a copy of the test fixture vault (`tests/fixtures/vault_mini`), not from anyone's notes. Paths are shortened to `<vault>` and `~`.

## Walkthrough

1. **Forget.** Run `keepfold forget <page or line>`. It asks for confirmation, since a forget cannot be undone. Add `--yes` in a script you trust.
2. **Read the receipt.** It lists what was removed, what was scrubbed, and what Keepfold cannot remove.
3. **Check.** Run `keepfold verify-forgotten --stdin`, then type or pipe the text you forgot. The check reads, never writes, and never goes online.

## Sample receipt

The sample forgets the page `problems/lc-1`, titled "Two Sum", with this command:

```text
keepfold forget problems/lc-1 --yes --vault <vault>
```

Output:

```text
forgot problem page problems/lc-1.md: removed the page; search index scrubbed
Future imports skip it: importing the same chat export, notes, calendar or browsing history again leaves it out. Restoring an older backup beside this vault, or syncing another of your devices, forgets it again. Keepfold keeps fingerprints of it, never its text, locked with a key kept outside the vault.
Keepfold cannot remove:
- Backups: 0 zips in ~\.keepfold\backups hold the vault as it was, as does any zip made with `keepfold backup --to`; delete them to remove it.
- Raw exports under raw/ and the export files you imported (in Downloads or wherever you saved them) still hold what they held.
- AI apps keep what they were already sent: chats in Claude, ChatGPT and other apps, and any memory they keep of their own.
- Too short to sweep from chats safely: "Two Sum".
- Your own pages that still mention it (Keepfold leaves them as you wrote them): problems/lc-167.md, tracks/sprint-test.md.
```

The copy has no git history, so the receipt has no git line. In a vault with git history, the receipt also prints the `git filter-repo` command for you to run yourself.

## Sample check

The forgotten sentence was `Hash map version first`, which was in the page. The check reads it from standard input:

```text
printf 'Hash map version first' | keepfold verify-forgotten --stdin --vault <vault>
```

Output (exit code 0):

```text
Searched for a string of 22 characters (never shown, stored or logged), in the vault folder and the app home.
Read 20 files, 0.1 MiB.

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

For contrast, the same check on a sentence that is still in a page (`Test learner, synthetic.` in `me/profile.md`) exits 1:

```text
Searched for a string of 24 characters (never shown, stored or logged), in the vault folder and the app home.
Read 20 files, 0.1 MiB.

Copies found (2):
  [vault] .keepfold/index.db: utf-8, 1 time, at byte 13156
  [vault] me/profile.md: utf-8, 1 time, at byte 61

Index terms (the full-text index still holds the words):
  [vault] .keepfold/index.db: table fts, all 3 words

Not scanned (this check cannot see these):
  - Git history of the vault: a forget does not rewrite it (the .git folder is left out).
  - OS backups: File History, Time Machine, shadow copies and restore points.
  - Cloud-sync version history and recycle bins (OneDrive, Dropbox, iCloud, Syncthing).
  - Other apps' own copies: AI apps' chat histories, editors' caches and recent-file lists.
  - The swap file, the pagefile and the hibernation file.
  - Freed disk sectors: deleted files stay on the disk until they are overwritten.
  - Archives inside archives, and the FTS5 index terms of a database inside an archive (its bytes are searched, its index is not queried).

Copies of this string remain in the places above.
```

The report names each file, form, count and byte offset. It never prints the text around a match. `--json` prints the same report as one JSON object.

## What a clean result means

"No copy of this string in these places" means exactly that: the check found no copy, in the forms it searches, in the notes folder and `~/.keepfold`. It does not mean the text is gone everywhere. The report always lists what it cannot see, and those places can still hold it.

Exit codes:

| Exit code | Meaning |
|---|---|
| 0 | No copy found, and every file was read. |
| 1 | A copy was found. The report says where. |
| 2 | No copy found in what was read, but some file could not be read (in use, encrypted or damaged). A clean result is not proof here. |
| 3 | Bad input: the string was given on the command line, or it is shorter than 4 characters. Nothing was searched. |

## Limits

- **Git history.** A forget does not rewrite the vault's history, so old versions of the page stay there. Run the `git filter-repo` command from the receipt yourself. Then delete any clone or remote copy too.
- **Backups.** Zips in `~/.keepfold/backups/` and any made with `keepfold backup --to` keep the old vault. Delete them. For sealed backups made with `backup.shreddable: true`, `keepfold backup shred --before <date>` destroys their keys instead (see [GUIDE.md](GUIDE.md#encrypted-backups-restore-and-shred) for its own limits).
- **Sync version history.** OneDrive, Dropbox, iCloud, Syncthing and similar tools keep old versions and recycle bins. Keepfold cannot see them.
- **What AI apps already received.** Chats, memories and transcripts in other apps stay as they are. Keepfold cannot reach them.
- **Paraphrases.** The sweep matches the exact text, in any case and spacing. It does not match a reworded version.
- **Short or common words.** The sweep skips titles and lines that are too short to be safe, so a common word such as "Python" stays in your chats. The receipt lists what it skipped, as it did for "Two Sum".
- **Only the string you give.** A check finds only the exact string you type. For another spelling, a translation or a nickname, run the check again with that text.
- **Files in use or encrypted.** On Windows, a file that is open in another program, or encrypted, can hide its bytes from the check. That gives exit 2.
- **Swap, hibernation and freed disk space.** Text can sit in the swap file, the hibernation file or freed sectors until those are overwritten. The check does not read them.
- **Your own pages.** Pages you wrote that mention the text are left as written, and the receipt lists them.
- **The deletion benchmark.** The benchmark behind the deletion claims (MemLife stratum S8, in [benchmarks/forms.md](benchmarks/forms.md) and [benchmarks/rivals.md](benchmarks/rivals.md)) was written by the Keepfold project itself, not by an independent party.

For the full list of what a forget removes and what it keeps, read [PRIVACY.md](PRIVACY.md#forgetting-one-thing).
