"""Keepfold's own browsing store, `<vault>/.keepfold/browse/store.db`.

Every visit that passed the privacy filter is kept once, keyed by its source and that source's own
key (`native`: a browser's visit id and raw time, a hash of an extension or Google activity
record), so an import reads only what is new and saving a visit twice changes nothing. A row
holds the filter's verdict before the settings' actions (`privacy.judge`): who may see it
(hidden categories, private domains) is decided when the pages are made, from the settings of
that moment. A record a Don't-save category, the deny or allow list or a hard rule drops is
never stored, and `forget.purge` deletes the rows a rule matches (secure_delete overwrites
them on disk). SQLite in WAL mode with a busy timeout; it is Keepfold's own state under
`.keepfold/`, so it is written by SQLite's transactions, not `keepfold.vault`'s temp files.

Tables: meta (among others "settings": the fingerprint of the settings the rows were filtered
under); sources (a browser profile's cursor: newest visit id and raw time read, moved with
each saved chunk, and its History file's size and mtime once read whole); visits; files
(inbox and archive files already read); dirty (days whose pages must be made again; a run
clears each day once its pages and site counts are saved, so a stopped run goes on where it
was); unsummarised (days made while the local model was away); verdicts (the local model's
label per text hash); hub_days (public time per topic hub and day, for the weekly
interest lines); site_pages (one row per site and side: what the site Markdown pages held,
once `migrate` moved them out of the vault: the per-site numbers the brain and Chat read, so
no reader ever scans the visits; `prof` holds what the CSVs and profiles need, so they are
made from rows); site_days (`sites.record`'s counts per day and site key, with a lean copy
for Chat; site-days.json is read in once by `legacy.migrate` through `migrate_days`); judged
(`ingest`'s privacy memo); item_days and items (`keepfold.browse.items`: one searchable row per
video or page visited, made with each day's pages). Indexes: visits by day and by text hash;
a first import into an empty store makes them after its rows (`bulk`).

The code lives in the submodules: `database` (the file, schema, meta), `visits` (saving and reading
visits), `marks` (dirty days, verdicts, hub days), `site_pages` and `site_days` (the site rows),
`page_move` (the once-only move of the site Markdown pages into the store) and `erase` (a forget).
Callers and tests keep using `keepfold.browse.store.X`: reading X gives the owner module's value,
and setting or deleting X changes the owner module (`keepfold.pkgforward`), so a patch on the
package reaches the code that reads the name.
"""

from keepfold import pkgforward
from keepfold.browse.store import (
    database,
    erase,
    marks,
    page_move,
    site_days,
    site_pages,
    visits,
)

pkgforward.install(__name__, (database, visits, marks, site_pages, site_days, page_move, erase))
