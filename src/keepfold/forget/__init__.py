"""One honest forget. `forget(vault, id)` takes a page (`people/<slug>`, a chat page, any
other page), or a claim line (`me/<page>^c-…`), out of every store Keepfold owns; `browse` does
the same around `keepfold.browse.forget.purge`. Each returns a receipt: what went from each
store, and what Keepfold cannot remove (`left`), named plainly.

Where a page's or line's text can sit, and how a forget clears it:
- the page or line: deleted through keepfold.vault (a claim line with the `## Past` lines that
  led to it; a people page with the voice samples and drafts addressed to it);
- the event log (events/**.jsonl): every event is rewritten in place through keepfold.vault's
  atomic write. A redacted event keeps its id, key shape, ts, day, session, kind, mode, source,
  schema, predicted_p, grader and ref, and the fold fields (object, also, problem, mistakes,
  targets_mistakes), so levels, voids and `keepfold undo` fold as before; in every other string
  each copy of the text becomes "[forgotten]", a dict entry keyed by it goes, and a forgotten
  claim line's hashes go too (the guard's line hashes, the dismiss/patch text hash);
- Keepfold's own pages (sessions/, rollups/, log.md, Today.md, index.md, inbox.md: an inbox
  line holding the text goes whole) and the chat pages (archive/chats/, the chat_saved
  ledger's pages): each copy replaced;
- `.keepfold/**.json(l)` caches (recall log, X-ray, cloud log, the local Chat's history, the
  fact-harvest and safety-net ledgers, the guard baseline, ...): each copy replaced, also in
  the recall-log and X-ray rows this process's keepfold.logwriter still holds queued; another
  process's queue (the MCP server's, when the CLI forgets) is out of reach until it writes;
- chat transcripts Keepfold keeps (chats.export_root(): imported exports and the live logs):
  swept, or deleted when the page forgotten is that chat's page; the chat import's state
  (.keepfold/chat-import.sqlite) loses the chat's record (a forgotten chat is marked so a
  re-import skips it);
- the search index store (.keepfold/index.db and its -wal and -shm): the pages that went
  or changed are dropped or written again in place (FTS5 and SQLite secure_delete, the phonetic
  tables merged without them, the WAL truncated, `IndexStore.scrub`); a copy it moved aside
  (index.db.bad-*) is deleted. A brain of another process is asked to let go of the file first
  (the `compact` op). A file that cannot be scrubbed is deleted and built again;
- vectors (.keepfold/vectors.db, and each other search model's copy of it): the rows of pages
  that went or changed (`semantic.prune`), zeroed in each float32 file (.keepfold/vectors/*.f32)
  too, which is then copied without its dead rows (`vecmap.Matrix.compact`);
  the old .npz the store was read from is deleted when it holds such a row;
- the night ledger (.keepfold/night.sqlite): a forgotten page's rows, and its chats' rows,
  deleted (it holds ids and hashes, never text); likewise the flags and rows naming it in
  .keepfold/private-contra.json (night.nli's store of flags with a private page);
- the SQLite stores (vectors.db, chat-import.sqlite, night.sqlite; with a browse forget also
  the browse store, its vectors and the visit items' vectors; a vector store as every search
  model's copy of it): secure_delete, WAL checkpoint(TRUNCATE), VACUUM;
- damaged stores moved aside (`keepfold.quarantine`, `<store>.damaged-<stamp>` and sidecars):
  deleted, not pruned: a damaged file cannot be pruned reliably, and the live store is
  rebuilt from the pages (vectors) or the transcripts (chat import), so nothing else is lost;
- the AI apps' rules files whose Keepfold block carries the pinned core (keepfold.ai_apps:
  Cursor, VS Code, Codex's AGENTS.md): rewritten through `targets.refresh_rules`, and the
  backup that rewrite makes is deleted (it holds only the old block beyond what the file
  keeps); older backups are named in `left` while they hold the text.
- the ledger (`keepfold.tombstone`: `redact` events in events/YYYY/MM/redact.jsonl):
  keyed fingerprints of the swept phrases, the page's path, imported sha and origin, a claim
  line's id, its chats and a browse forget's hosts, written first and kept out of the sweep, so
  importing the same export, notes or history again leaves it out, every event read redacts by
  it, and a restore or another device's sync re-applies it (`reapply`, `reapply_due`); the
  receipt says so. It never holds text.
A page's id is never swept as a substring: only a string that equals it, or its link forms
([[id]], [[id|...]], <folder>/<id>). A title, a line's text or a //forget's words are swept
only when specific (`_texts`: MIN_CHAT characters, or MIN_TEXT and two words or more; from
chats, MIN_CHAT); a person's name from MIN_TEXT everywhere, one word too, and the receipt
says so. The name phrases in the forgotten text (and a page's body) are swept everywhere too,
however short (`_phrases`: "Hunter 350", "Farah Siddiqui", "key Ramesh bhaiya"; never a lone
word), so a chat that names the thing in fewer words loses it. A name a people page already
holds (its title or an alias, two words or more or a Chinese one) is swept in any case or script
when the forgotten text has it (`_known`, `_seen`: "farah siddiqui", "रमेश शर्मा"), and the receipt
warns that such a match may have removed an unrelated mention. Word edges count the combining
marks of Indic scripts as word characters (`WORD`). The receipt names what was left
unswept. Copies in other words are not found.
Each file is checked outside the vault lock and replaced under it, one at a time, so AI
apps' writes (which wait 5 s for the lock) never wait for the whole sweep.

The code lives in the submodules; this package re-exports every name the old single module had,
so `forget.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `matching` (which texts are swept, the patterns that find them), `scrub` (replacing
matches in JSON, JSONL and text), `scope` (finding the page or line), `applied` (this device's
record of applied forgets), `chat_stores` (transcripts, chat_import's state, the night ledger),
`sweep` (the pass over every store), `stores` (the index store, vectors and SQLite stores
finished), `resweep` (the ledger applied again), `receipt` (the receipt) and `entry` (the entry
points).
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward

from . import (
    applied,
    chat_stores,
    entry,
    matching,
    receipt,
    resweep,
    scope,
    scrub,
    stores,
    sweep,
)

# Lowest layer first. A module reads its siblings by module name, at call time.
_SUBMODULES = (
    matching,
    scrub,
    scope,
    applied,
    chat_stores,
    sweep,
    stores,
    resweep,
    receipt,
    entry,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .applied import APPLIED, _applied, mark_applied  # noqa: F401
    from .chat_stores import (  # noqa: F401
        NIGHT,
        STATE,
        _chat_lock,
        _db,
        _drop_chats,
        _drop_night,
        _drop_state,
        _ledger_pages,
        _scrub_state,
        _sweep_transcript,
        _sweep_transcripts,
        _transcripts,
    )
    from .entry import (  # noqa: F401
        _flow,
        _pages,
        batch,
        browse,
        claim,
        dry_run,
        due,
        forget,
        page,
        retire_of,
        run_due,
        waiting,
    )
    from .matching import (  # noqa: F401
        CALENDAR,
        CJK,
        EDGE,
        MIN_CHAT,
        MIN_TEXT,
        TITLES,
        WORD,
        _edge,
        _known,
        _needles,
        _pattern,
        _phrases,
        _seen,
        _texts,
    )
    from .receipt import (  # noqa: F401
        _SYNC,
        APPS_KEEP,
        RAW_EXPORTS,
        REMOVED,
        STUCK_INDEX,
        SYNC_TTL_S,
        TOMBSTONED,
        _backup_left,
        _claude_code_left,
        _git_left,
        _mentions,
        _mentions_left,
        _quoted_list,
        _receipt,
        _redaction_notes,
        _refresh_rules,
        _relay_left,
        _rule_files,
        _rules_files_left,
        _rules_left,
        _short_left,
        _sweep_rule_backups,
        _sync_left,
        _sync_service,
        _watch_left,
        dry_lines,
        lines,
    )
    from .resweep import (  # noqa: F401
        SWEEP_LOCK,
        _drop_chats_left,
        _drop_lines,
        _drop_pages,
        _forgotten_pages,
        _Gone,
        _reapply_due,
        reapply,
        reapply_due,
        sweep_synced,
    )
    from .scope import (  # noqa: F401
        CLAIM_RE,
        NOT_PAGES,
        Forgotten,
        _chat_ledgers,
        _claim_rows,
        _page,
        _page_hashes,
        _pages_named,
        check,
    )
    from .scrub import FOLD, KEEP, MARK, _cache_fix, _line, _lines, _rewrite, _scrub, _would, _write  # noqa: F401
    from .stores import (  # noqa: F401
        BROWSE_DBS,
        CACHES,
        DBS,
        TRUNCATE_TRIES,
        VECTOR_DBS,
        _brain_compact,
        _compact,
        _compact_vectors,
        _finish,
        _scrub_store,
        _stores,
        _truncate,
        cache_files,
    )
    from .sweep import (  # noqa: F401
        OWN_DIRS,
        OWN_FILES,
        SKIP_CACHE,
        UNSWEPT,
        _event_fix,
        _phrases_first,
        _sweep,
        _sweep_caches,
        _sweep_chats,
        _sweep_events,
        _sweep_json,
        _sweep_orphans,
        _sweep_own_pages,
        _sweep_page,
        _sweep_queued_rows,
        _Targets,
        _walk,
    )

pkgforward.install(__name__, _SUBMODULES)
