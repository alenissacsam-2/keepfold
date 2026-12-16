"""Writing the site pages, indexes, CSVs and profiles that changed (`write`): through
`keepfold.vault` only, a short lock per chunk, a content hash so an unchanged file is never
rewritten, and removal of the files this module made that are no longer made."""

from __future__ import annotations

import hashlib
import logging
import time
from collections import Counter
from contextlib import closing

from keepfold.browse.privacy import Settings
from keepfold.vault import Vault, VaultError, secret_pattern

from .day_counts import CACHE, _save, load_cache, load_days
from .page_model import pages
from .page_text import (
    CSV_PATH,
    DIR,
    HIDDEN,
    HIDDEN_CSV,
    HIDDEN_INDEX_ID,
    HIDDEN_PROFILE_ID,
    HIDDEN_SITES_DIR,
    INDEX_ID,
    PROFILE_ID,
    SITES_DIR,
    _csv,
    _index_text,
    _ours,
    _page_text,
    _profile_text,
    on_disk,
)

log = logging.getLogger(__name__)

__all__ = ["PROGRESS_S", "WRITE_CHUNK", "write"]


WRITE_CHUNK = 200  # about 1 s of pages per lock hold


PROGRESS_S = 5.0  # a longer write says how far it got (counts only)


def write(
    vault: Vault,
    settings: Settings,
    tz=None,
    *,
    say=None,
    days: dict | None = None,
    bad: str | None = None,
    only: set[str] | None = None,
) -> dict:
    """Write every site page, the indexes, CSVs and profiles that changed, and remove the ones
    no longer made (a site that moved category or side), never a file this module did not
    make. `bad`: the name an unreadable site-days.json was set aside as this run
    (`load_days`); then nothing is removed. `only` (a live read: the sites of the days it
    made again): once the site pages are store rows, only those sites' rows are made again,
    and the CSVs and profiles are made from the rows. Counts only."""
    from keepfold.browse import store

    say = say or (lambda s: None)
    md = not store.migrated(vault)  # else the site pages are the store's rows
    if only is not None and not md:
        with closing(store.connect(vault)) as con:
            only = None if store.unprofiled(con) else only  # rows from before `prof`: all
    # shortcut: the Markdown site pages (a vault not migrated) are all made every time; the
    # app migrates first, so only an old CLI-only vault pays that
    only = None if md else only
    if days is None:
        days, b = load_days(vault, only_sites=only)
        bad = bad or b
    cache = load_cache(vault)
    say("sites: making the site pages")
    allp = pages(vault, settings, days, cache["llm"])
    files: dict[str, str] = {}
    ids = {p.id: p for p in allp.values()}
    for p in allp.values() if md else ():
        rel, text = _page_text(p, ids, cache["llm"], tz)
        files[rel] = text
    every = list(allp.values())
    if not md:
        with closing(store.connect(vault)) as con:
            if not bad:  # with the counts set aside (a torn file) the rows stay as they are
                store.put_pages(con, allp, cache["llm"], only)
            every = store.pages_for_lists(con)
    vis = [p for p in every if not p.hidden]
    if vis:
        if md:
            files[f"{SITES_DIR}/{INDEX_ID}.md"] = _index_text(vis, False)
        files[CSV_PATH] = _csv(vis, tz, False)
        files[f"{DIR}/{PROFILE_ID}.md"] = _profile_text(vis, False, settings, md)
    if every:
        if md:
            files[f"{HIDDEN_SITES_DIR}/{HIDDEN_INDEX_ID}.md"] = _index_text(every, True)
        files[HIDDEN_CSV] = _csv(every, tz, True)
        files[f"{HIDDEN}/{HIDDEN_PROFILE_ID}.md"] = _profile_text(every, True, settings, md)
    old: dict = cache["hashes"]
    new: dict[str, str] = {}
    c: Counter = Counter()
    items = sorted(files.items())
    say(f"sites: checking {len(items)} files")
    last = time.monotonic()
    # a short lock per chunk, never one for the whole run (R2-3: 20k pages held it 114 s,
    # so every other writer timed out); each file is still written atomically
    for i in range(0, len(items), WRITE_CHUNK):
        with vault.lock():
            for rel, text in items[i : i + WRITE_CHUNK]:
                h = hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]
                path = vault.root / rel
                if old.get(rel) == h and path.is_file():
                    new[rel] = h
                    c["same"] += 1
                    continue
                if secret_pattern(text):  # a line that looks like a secret is left out
                    text = "\n".join(ln for ln in text.split("\n") if not secret_pattern(ln))
                try:
                    vault.write_text(path, text)
                except VaultError as e:
                    log.warning("browse: a site page was not written: %s", e.code)
                    c["failed"] += 1
                    continue
                new[rel] = h
                c["written"] += 1
        if time.monotonic() - last >= PROGRESS_S:
            say(
                f"sites: {min(i + WRITE_CHUNK, len(items))} of {len(items)} files checked, "
                f"{c['written']} written"
            )
            last = time.monotonic()
    with vault.lock():
        # reconcile with the disk, not the hashes: a page this run did not make (a site now
        # hidden, visibility turned off, a lost cache) goes, if this module made it; with the
        # counts set aside (a torn file), nothing goes this run
        for p in [] if bad else on_disk(vault):
            if p.relative_to(vault.root).as_posix() in files:
                continue
            if _ours(p):
                c["removed"] += vault.remove(p)
            else:
                c["not_ours"] += 1
    _save(vault, CACHE, {"llm": cache["llm"], "hashes": new})
    r = {
        "sites_visible": len(vis),
        "sites_hidden": len(every) - len(vis),
        "sites_written": c["written"],
        "sites_same": c["same"],
        "sites_removed": c["removed"],
        "sites_failed": c["failed"],
        "sites_not_ours": c["not_ours"],
        "sites_days_bad": int(bool(bad)),
    }
    if bad:
        say(
            f"sites: the site counts file was unreadable and is set aside as {bad}; no site "
            "page was removed this run"
        )
    say(
        f"sites: {r['sites_visible']} visible, {r['sites_hidden']} hidden; written "
        f"{r['sites_written']}, unchanged {r['sites_same']}, removed {r['sites_removed']}"
        + (
            f"; {r['sites_not_ours']} files not made by Keepfold left alone"
            if r["sites_not_ours"]
            else ""
        )
    )
    return r
