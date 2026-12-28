# Forget eval (L07) and the prime-text strip (L08)

Test-only on fixture vaults and a temp home; no owner data. Tests: `tests/test_forget_eval.py`,
`tests/test_strip_own.py`.

## L07: does a forgotten fact come back

Bar (written before the first run): after `keepfold forget`, the fact appears in no answer
surface and in no byte of the vault or the home (`.git` excluded: a forget cannot rewrite
history and the receipt says so); ten forgets each pass an independent grep; a forgotten chat is
not imported again.

| Check | Result |
|---|---|
| Answer surfaces after forgetting a page, a claim line and a chat page: every MCP read tool (prime, recall, recall with chats and check, find, context, read, chats, reflect, as_me), the prime hook, `export context`, `today`, the dashboard snapshot, the index, the folds, the claims, the event log | first run: 1 leak (dashboard snapshot, via the recall log); after the fix: 0 |
| Raw-byte scan of every file of the vault and the home (SQLite, WAL and temp files included; UTF-8, UTF-16, JSON-escaped and percent-encoded forms) | first run: 1 leak (the live chat log); after the fix: 0 |
| Ten forgets (five pages, three claim lines, two chats), a grep after each | 10 of 10 clean; the other facts still on disk after each |
| A forgotten chat's transcript copied back, then the import | nothing saved or updated, no page |
| Positive controls: the same surfaces carry the fact before the forget; a kept fact is still answered after it | pass |

Two leaks, both fixed with the test: a question about forgotten words after the forget was
written whole to the recall log (`recall_log.log_recall`), and a turn said after the forget was
written whole to the live chat log (`chats.log_live`; only the import cut it). Both now apply the
tombstone, as the import does.

Not covered by design: `.git` history, a backup zip Keepfold made earlier (the receipt names
them), a transcript file the owner puts back by hand (it is only skipped by the import).

## L08: Keepfold's own prime text is not the user's word

X4.3 (E4) found that a quoted block is safe in the shapes it tried and that one line typed alone
cannot be told from the user's word, so the strip cuts only what Keepfold served: `<untrusted_note
...>` blocks (one cut short runs to the end) and the framing lines of the prime hook. It runs when
a transcript becomes a page (`Chat.turn`: a turn of nothing else is no turn) and when a page's
turns are read for the harvests (`harvest.user_turns`, `safety_net.chat_of`), so older pages are
covered. The user's own lines that start like the framing stay. Disabling the strip fails 13 of
the 14 tests in `tests/test_strip_own.py`.
