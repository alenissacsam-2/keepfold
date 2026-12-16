"""The pass over every store a forget cleans, one file at a time: the event log, Keepfold's own
pages, the chat pages, the `.keepfold` caches, the transcripts and chat_import's records.
Returns counts per store, nothing for a store that held nothing."""

from __future__ import annotations

import json
import re
from pathlib import Path

from keepfold import logwriter, tombstone
from keepfold.vault import CHAT_ARCHIVE, Vault

from . import chat_stores, matching, scrub

__all__ = (
    "OWN_DIRS",
    "OWN_FILES",
    "SKIP_CACHE",
    "UNSWEPT",
    "_sweep",
    "_walk",
    "_sweep_page",
    "_sweep_json",
)


OWN_DIRS = ("sessions", "rollups")  # pages Keepfold writes itself (chat pages: from the ledger)
OWN_FILES = ("log.md", "Today.md", "Pocket review.md", "index.md", "inbox.md")
SKIP_CACHE = ("backups", "tmp")  # .keepfold folders not swept (backups are named in `left`)
# watch-files.json keys each watched file by its path, and a dropped key would read the file as
# new and bring a forgotten page back (`left` says so). The old index-snapshot.json is swept like
# any cache now (no core code reads it; ee's team spaces still write one until brief H)
UNSWEPT = ("watch-files.json",)


def _sweep(vault: Vault, texts, hashes=frozenset(), refs=(), names=(), more=(), known=()) -> dict:
    """Every store's copies of `texts` (those `_texts` keeps), `hashes` and the pages `refs`,
    one file at a time; counts."""
    out = {}
    own, chat = matching._texts(texts, names, more, known)
    pat, chat_pat = matching._pattern(own, refs), matching._pattern(chat, refs, exact=False)
    # first: an import then skips it
    if n := tombstone.add(vault, tombstone.phrases(own, chat), "phrases"):
        out["tombstone"] = n
    from keepfold import foldcache

    foldcache.drop(vault)  # `run_due` sweeps with no `_finish`: the fold slots hold question text
    if pat is None and not hashes:
        return out

    def event(ev):
        if not isinstance(ev, dict):
            return pat.sub(scrub.MARK, ev) if pat else ev
        if ev.get("kind") == tombstone.KIND:  # the ledger: fingerprints, never text
            return ev
        return {
            k: v if k in scrub.KEEP else scrub._scrub(v, pat, hashes, scrub.FOLD)
            for k, v in ev.items()
        }

    return out | _walk(
        vault,
        event,
        pat,
        chat_pat,
        hashes,
        matching._needles(own, refs, hashes),
        matching._needles(chat, refs),
    )


def _walk(vault: Vault, event, pat, chat_pat, hashes, needles, chat_needles) -> dict:
    """`_sweep`'s pass over every store, one file at a time: each event through `event`, the
    rest by `pat` (`chat_pat` for chats) and `hashes`; `needles` skip files unread. Counts."""
    root, out = vault.root, {}
    ledger = chat_stores._ledger_pages(
        vault
    )  # before the events are rewritten: a warm parse, not a re-read
    for p in sorted((root / "events").glob("*/*/*.jsonl")):
        if n := scrub._rewrite(vault, p, event, needles):
            out["events"] = out.get("events", 0) + n
    mine = [
        *(root / f for f in OWN_FILES),
        *(p for d in OWN_DIRS for p in (root / d).rglob("*.md")),
    ]
    chat_pages = [*(root / CHAT_ARCHIVE).glob("*.md"), *ledger]
    for p, use in [*((p, pat) for p in mine), *((p, chat_pat) for p in dict.fromkeys(chat_pages))]:
        if use is not None and p.is_file() and _sweep_page(vault, p, use):  # locks per page
            out["pages"] = out.get("pages", 0) + 1
    logwriter.flush(vault)  # this process's queued log rows land and are swept below ...
    fix = scrub._cache_fix(pat, hashes)
    logwriter.rewrite(vault, lambda ln: scrub._line(ln, fix))  # ... or are swept in the queue
    cache = root / ".keepfold"
    for p in sorted(cache.rglob("*.json*")) if cache.is_dir() else []:
        rel = p.relative_to(cache).parts
        if p.suffix not in (".json", ".jsonl") or rel[0] in SKIP_CACHE or p.name in UNSWEPT:
            continue
        if rel[:2] == ("browse", "chat"):  # the local Chat's history: a chat
            n = _sweep_json(vault, p, chat_pat, (), chat_needles)
        else:
            n = _sweep_json(vault, p, pat, hashes, needles)
        if n:
            out["caches"] = out.get("caches", 0) + 1
    if chat_pat is not None:
        swept = chat_stores._sweep_transcripts(vault, chat_pat, chat_needles)
        if swept:
            out["chats"] = len(swept)
            out["chat_state"] = chat_stores._drop_state(vault, swept, mark=False)
        out["chat_state"] = out.get("chat_state", 0) + chat_stores._scrub_state(vault, chat_pat)
    return {k: n for k, n in out.items() if n}


def _sweep_page(vault: Vault, p: Path, pat: re.Pattern) -> bool:
    """One page Keepfold wrote: each copy replaced; an inbox line holding one goes whole."""

    def change(text: str) -> str:
        if p.name == "inbox.md":
            return "".join(ln for ln in text.splitlines(keepends=True) if not pat.search(ln))
        return pat.sub(scrub.MARK, text)

    try:
        text = p.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        return False
    if change(text) == text:
        return False
    return vault.update_text(p, change)


def _sweep_json(vault: Vault, p: Path, pat, hashes, needles) -> bool:
    """One .keepfold cache, as `_rewrite` does (a .json file whole)."""
    if pat is None and not hashes:
        return False
    if p.suffix == ".jsonl":
        return bool(scrub._rewrite(vault, p, scrub._cache_fix(pat, hashes), needles))

    def scrubbed():  # the new content, None when there is nothing to change
        try:
            raw = p.read_bytes().decode("utf-8")
            if needles is not None and not any(n in raw.casefold() for n in needles):
                return None
            data = json.loads(raw)
        except OSError, ValueError:
            return None
        return None if (out := scrub._scrub(data, pat, hashes)) == data else out

    if scrubbed() is None:  # outside the lock: most caches hold nothing
        return False
    with vault.lock():
        if (out := scrubbed()) is None:
            return False
        scrub._write(vault, p, json.dumps(out, ensure_ascii=False))
    return True
