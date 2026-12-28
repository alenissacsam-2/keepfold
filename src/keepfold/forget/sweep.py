"""The pass over every store a forget cleans, one file at a time: the event log, Keepfold's own
pages, the chat pages, the `.keepfold` caches, the transcripts and chat_import's records.
Returns counts per store, nothing for a store that held nothing."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import NamedTuple, Protocol

from keepfold import cachedir, localstate, logwriter, sync_copies, tombstone
from keepfold.vault import CHAT_ARCHIVE, Vault
from keepfold.vault.writing import _stale_tmp

from . import chat_stores, matching, scope, scrub

__all__ = (
    "OWN_DIRS",
    "OWN_FILES",
    "SKIP_CACHE",
    "UNSWEPT",
    "_Targets",
    "_Renaming",
    "_slug_moves",
    "_moves",
    "_event_fix",
    "_phrases_first",
    "_sweep",
    "_sweep_events",
    "_sweep_own_pages",
    "_sweep_queued_rows",
    "_sweep_caches",
    "_sweep_orphans",
    "_sweep_chats",
    "_walk",
    "_sweep_page",
    "_sweep_json",
)


CHAT_DIRS = (CHAT_ARCHIVE, Vault.ROOM_CHATS)  # the saved chats' folder in either layout
# pages Keepfold writes itself, in either layout (chat pages: from the ledger)
OWN_DIRS = tuple(d for kind in ("session", "rollup") for d in Vault.dirs(kind))
OWN_FILES = ("log.md", "Today.md", "Pocket review.md", "index.md", "inbox.md")
SKIP_CACHE = ("backups", "tmp")  # .keepfold folders not swept (backups are named in `left`)
# watch-files.json keys each watched file by its path, and a dropped key would read the file as
# new and bring a forgotten page back (`left` says so). The old index-snapshot.json is swept like
# any cache now (no core code reads it; ee's team spaces still write one until brief H)
UNSWEPT = (  # the checkpoints hold hashes, no text; the local-state folder's two are bookkeeping
    "watch-files.json",
    "log-checkpoints.jsonl",
    "owner.json",
    "moved.json",
)
NO_RENAME = (*scope.NOT_PAGES, "person")  # kinds whose page ids a forget never changes
ORPHAN_AGE_S = 600  # a temp file younger than this may be a writer running now


class Matcher(Protocol):
    """What a sweep needs of its pattern: a compiled regex, or `resweep._Gone` (a tombstone)."""

    def sub(self, repl: str, string: str, /) -> str: ...

    def search(self, string: str, /) -> object: ...


class _Targets(NamedTuple):
    """What a sweep looks for: the pattern for Keepfold's own files and the one for chats (None:
    nothing to match), the hashes to drop and the needles that let a file be skipped unread."""

    pat: Matcher | None
    chat_pat: Matcher | None
    hashes: frozenset
    needles: list[str] | None
    chat_needles: list[str] | None
    moves: dict[Path, Path] = {}  # pages whose id holds a forgotten phrase: old file -> new file


class _Renaming:
    """A sweep's pattern plus the page ids that change: a match of `pat` becomes MARK and an
    old id (whole: a link, a path, a field) its neutral one, so events, pages and caches name
    the renamed page by its new id."""

    def __init__(self, pat: Matcher | None, moves: dict[Path, Path]):
        self.pat = pat
        self.ids = {a.stem: b.stem for a, b in moves.items()}
        alts = "|".join(map(re.escape, sorted(self.ids, key=len, reverse=True)))
        self.id_pat = re.compile(rf"(?<![\w.-])(?:{alts})(?![\w-]|\.(?!md\b))")

    def sub(self, repl: str, string: str, /) -> str:
        if self.pat is not None:
            string = self.pat.sub(repl, string)
        return self.id_pat.sub(lambda m: self.ids[m[0]], string)

    def search(self, string: str, /) -> object:
        return (self.pat and self.pat.search(string)) or self.id_pat.search(string)


def _neutral_id(old: str) -> str:
    """A page id with none of the old one's words: a chat page keeps its day, the rest are
    `page-`, and a hash of the old id keeps the ids apart."""
    day = re.match(r"chat-\d{4}-\d{2}-\d{2}(?=-)", old)
    return f"{day[0] if day else 'page'}-{hashlib.sha1(old.encode()).hexdigest()[:8]}"


def _slug_moves(vault: Vault, own: set[str], chat: set[str]) -> dict[Path, Path]:
    """`_moves` for the texts a forget sweeps: an id holds one in slug form (`catalog.slugify`:
    "Ramesh bhaiya" is `ramesh-bhaiya`). A chat page is checked against the texts a chat may
    lose (`chat`), any other page against `own`."""
    from keepfold import catalog

    def holds(texts: set[str]):
        slugs = {s for t in texts if (s := catalog.slugify(t))}
        alts = "|".join(map(re.escape, sorted(slugs, key=len, reverse=True)))
        rx = re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])") if slugs else None
        return lambda stem: bool(rx and rx.search(stem))

    return _moves(vault, holds(own), holds(chat))


def _moves(vault: Vault, own_holds, chat_holds) -> dict[Path, Path]:
    """The page files whose id `own_holds` (`chat_holds` for a chat page) says holds a forgotten
    phrase, each to a neutral id beside it. Pages a forget cannot rename: a catalog entry, a `me`
    page and a person (its voice samples and hub link are keyed by the id). shortcut: a phrase
    cut by the slug's length limit is not found."""
    moves: dict[Path, Path] = {}
    for kind in vault.KIND_DIRS:
        if kind in NO_RENAME:
            continue
        for p in vault.note_paths(kind):
            holds = (
                chat_holds
                if p.parent.relative_to(vault.root).as_posix() in CHAT_DIRS
                else own_holds
            )
            # a sync conflict copy keeps its original's name: sync_resolve finds it by that name
            # and skips it while it holds forgotten text
            if sync_copies.original(p.name) is not None:
                continue
            if holds(p.stem) and not p.is_symlink():
                moves[p] = p.with_name(_neutral_id(p.stem) + p.suffix)
    return moves


def _event_fix(pat, hashes):
    """The fix for one event of the log: the ledger's own events pass untouched (fingerprints,
    never text), the fold fields stay as written, every other string is swept."""

    def event(ev):
        if not isinstance(ev, dict):
            return pat.sub(scrub.MARK, ev) if pat else ev
        if ev.get("kind") == tombstone.KIND:
            return ev
        return {
            k: v if k in scrub.KEEP else scrub._scrub(v, pat, hashes, scrub.FOLD)
            for k, v in ev.items()
        }

    return event


def _phrases_first(vault: Vault, texts, *, names=(), more=(), known=()) -> int:
    """The ledger holds the swept phrases before the first page or line goes, so a forget that
    stops anywhere after this is finished by the periodic pass (`resweep.reapply_due`): the
    phrases come from the text about to be removed and could not be found again afterwards.
    `_sweep` adds the same entries again (the ledger skips what it holds). How many."""
    own, chat = matching._texts(texts, names, more, known)
    return tombstone.add(vault, tombstone.phrases(own, chat), "phrases")


def _sweep(
    vault: Vault,
    texts,
    hashes=frozenset(),
    *,
    refs=(),
    names=(),
    more=(),
    known=(),
    plan: list | None = None,
) -> dict:
    """Every store's copies of `texts` (those `_texts` keeps), `hashes` and the pages `refs`,
    one file at a time; counts. `plan` (a list): a dry run, which writes nothing and records
    each place it would change (`scrub._would`), in the same walk."""
    out = {}
    own, chat = matching._texts(texts, names, more, known)
    pat, chat_pat = matching._pattern(own, refs), matching._pattern(chat, refs, exact=False)
    moves = _slug_moves(vault, own, chat) if pat is not None else {}
    ids = [p.stem for p in moves]
    if moves:
        pat = _Renaming(pat, moves)
        chat_pat = _Renaming(chat_pat, moves) if chat_pat is not None else None
    # first: an import then skips it
    if plan is None:
        if n := tombstone.add(vault, tombstone.phrases(own, chat), "phrases"):
            out["tombstone"] = n
        from keepfold import foldcache

        foldcache.drop(
            vault
        )  # `run_due` sweeps with no `_finish`: the fold slots hold question text
    if pat is None and not hashes:
        return out
    targets = _Targets(
        pat,
        chat_pat,
        hashes,
        matching._needles(own, [*refs, *ids], hashes),
        matching._needles(chat, [*refs, *ids]),
        moves,
    )
    return out | _walk(vault, _event_fix(pat, hashes), targets, plan)


def _sweep_events(vault: Vault, event, needles, plan: list | None = None) -> int:
    """The event log's files, each event through `event`. Events changed (a dry run: would)."""
    from keepfold import logchain  # lazy: it brings in the device keys' crypto

    files = sorted((vault.root / "events").glob("*/*/*.jsonl"))
    changed = {
        p: scrub._rewrite(vault, p, event, needles, plan=plan, store="events") for p in files
    }
    if plan is None:
        logchain.rewritten(vault, [p for p, n in changed.items() if n], "forget")
    return sum(changed.values())


def _sweep_own_pages(
    vault: Vault, targets: _Targets, ledger_pages: list[Path], plan: list | None = None
) -> int:
    """Keepfold's own pages (matched by `pat`) and the chat pages (by `chat_pat`), each locked
    for itself. Pages changed."""
    root = vault.root
    mine = [
        *(root / f for f in OWN_FILES),
        *(p for d in OWN_DIRS for p in (root / d).rglob("*.md")),
        *(root / ".keepfold" / "backups").glob("dashboard*.html"),  # the old dashboard's copies
    ]
    chat_pages = [*(p for d in CHAT_DIRS for p in (root / d).glob("*.md")), *ledger_pages]
    pairs = [(p, targets.pat) for p in mine]
    pairs += [(p, targets.chat_pat) for p in dict.fromkeys(chat_pages)]
    return sum(
        1
        for p, use in pairs
        if use is not None
        and p.is_file()
        and not p.is_symlink()  # what it points to is not Keepfold's page
        and _sweep_page(vault, p, use, plan)
    )


def _sweep_queued_rows(vault: Vault, pat, hashes) -> None:
    """This process's queued log rows land and are swept, or are swept in the queue."""
    logwriter.flush(vault)
    fix = scrub._cache_fix(pat, hashes)
    logwriter.rewrite(vault, lambda ln: scrub._line(ln, fix))


def _sweep_caches(vault: Vault, targets: _Targets, plan: list | None = None) -> int:
    """The JSON and JSONL caches of `.keepfold/`, of this device's cache folder (keepfold.cachedir)
    and of its state folders (keepfold.localstate: the recall log, the local Chat history).
    Caches changed."""
    folders = [*cachedir.dirs(vault.root), *localstate.dirs(vault.root)]
    return sum(_sweep_cache_dir(vault, d, targets, plan) for d in folders)


def _sweep_cache_dir(vault: Vault, cache: Path, targets: _Targets, plan: list | None = None) -> int:
    swept = 0
    for p in sorted(cache.rglob("*.json*")) if cache.is_dir() else []:
        rel = p.relative_to(cache).parts
        if p.suffix not in (".json", ".jsonl") or rel[0] in SKIP_CACHE or p.name in UNSWEPT:
            continue
        if rel[:2] == ("browse", "chat"):  # the local Chat's history: a chat
            n = _sweep_json(vault, p, targets.chat_pat, (), targets.chat_needles, plan=plan)
        else:
            n = _sweep_json(vault, p, targets.pat, targets.hashes, targets.needles, plan=plan)
        if n:
            swept += 1
    return swept


def _tmp_files(root: Path):
    """(path, is old) of each temp file (`vault.writing._stale_tmp`'s names) in the vault
    folder, `.keepfold/`, this device's cache folder and `.keepfold/tmp`; old is over
    ORPHAN_AGE_S."""
    old_cut = time.time() - ORPHAN_AGE_S
    for folder in (
        root,
        *cachedir.dirs(root),
        *localstate.dirs(root),
        root / ".keepfold" / "tmp",
    ):
        old = set(_stale_tmp(folder, old_cut))
        for path in _stale_tmp(folder, math.inf):
            yield path, path in old


def _holds(path: str, pats: list[Matcher]) -> bool:
    try:
        text = Path(path).read_bytes().decode("utf-8", errors="replace")
    except OSError:  # removed meanwhile
        return False
    return any(p.search(text) for p in pats)


def _unlink(path: str) -> bool:
    try:
        Path(path).unlink()
    except OSError:  # taken meanwhile
        return False
    return True


def _sweep_orphans(vault: Vault, targets: _Targets, plan: list | None = None) -> dict:
    """The temp files a crashed write left, under the lock: those holding a match that are old
    are deleted (the page was never replaced by them) and counted as `orphans`; one that is
    young is a writer's own and stays, counted as `orphans_left`. A dry run lists the old ones."""
    pats = [p for p in (targets.pat, targets.chat_pat) if p is not None]
    out = {"orphans": 0, "orphans_left": 0}
    if not pats:
        return out
    if plan is not None:
        return _plan_orphans(vault, pats, plan, out)
    with vault.lock():
        for path, old in _tmp_files(vault.root):
            if _holds(path, pats):
                out["orphans" if old and _unlink(path) else "orphans_left"] += 1
    return out


def _plan_orphans(vault: Vault, pats, plan: list, out: dict) -> dict:
    """`_sweep_orphans` as a dry run: the old temp files that hold a match are listed, unlinked
    by no one; a young one counts as left."""
    for path, old in _tmp_files(vault.root):
        if _holds(path, pats):
            out["orphans" if old else "orphans_left"] += 1
            if old:
                scrub._would(plan, "temp files", Path(path), 1)
    return out


def _sweep_chats(vault: Vault, chat_pat, chat_needles, plan: list | None = None) -> dict:
    """The transcripts Keepfold keeps and chat_import's records."""
    out = {}
    swept = chat_stores._sweep_transcripts(vault, chat_pat, chat_needles, plan)
    if swept:
        out["chats"] = len(swept)
        out["chat_state"] = chat_stores._drop_state(vault, swept, mark=False, plan=plan)
    out["chat_state"] = out.get("chat_state", 0) + chat_stores._scrub_state(vault, chat_pat, plan)
    return out


def _walk(vault: Vault, event, targets: _Targets, plan: list | None = None) -> dict:
    """`_sweep`'s pass over every store, one file at a time: each event through `event`, the
    rest by `targets.pat` (`chat_pat` for chats) and `hashes`; `needles` skip files unread.
    Counts. A dry run (`plan`) changes nothing and skips the queued log rows of this process
    (they are in memory until written)."""
    ledger = chat_stores._ledger_pages(vault)  # before the events are rewritten: a warm parse
    ledger = _move_pages(vault, targets, ledger, plan)
    scrub.UNREAD[0] = 0
    out = {"events": _sweep_events(vault, event, targets.needles, plan=plan)}
    out["pages"] = _sweep_own_pages(vault, targets, ledger, plan)
    if plan is None:
        _sweep_queued_rows(vault, targets.pat, targets.hashes)
    out["caches"] = _sweep_caches(vault, targets, plan)
    out |= _sweep_orphans(vault, targets, plan)
    if targets.chat_pat is not None:
        out.update(_sweep_chats(vault, targets.chat_pat, targets.chat_needles, plan=plan))
    out["unread"] = scrub.UNREAD[0]
    return {k: n for k, n in out.items() if n}


def _move_pages(vault: Vault, targets: _Targets, ledger: list[Path], plan=None):
    """Each page of `targets.moves` renamed (`Vault.move`: the index store syncs both ids) and
    every page that names one by its old id (its own `id:` line, a link) now naming the new;
    `ledger` with the new paths. When the new id is already there (the other device's, synced
    in), the old file goes if it holds the same once scrubbed, else it is kept as a sync conflict
    copy of the new page (scrubbed, no old id) and nothing is overwritten. A dry run records
    the pages."""
    moves = targets.moves
    if plan is not None:
        for src in moves:
            scrub._would(plan, "page ids renamed", src, 1)
        return ledger
    for src, dst in moves.items():
        if not src.is_file():
            continue
        if dst.exists():
            _keep_apart(vault, src, dst, targets)
        else:
            vault.move(src, dst)
    if moves:
        _retarget(vault, _Renaming(None, moves))
    return [moves.get(p, p) for p in ledger]


def _keep_apart(vault: Vault, src: Path, dst: Path, targets: _Targets) -> None:
    """`src` (an old id) where `dst` (its new id) already exists: removed when its text, scrubbed,
    is `dst`'s; else that scrubbed text is written as a conflict copy of `dst` first
    (`sync.pages._write_copy`, the engine's naming: `sync_copies.find` lists it) and then `src`
    is removed."""
    from datetime import UTC, datetime

    from keepfold.sync import pages

    pat = (
        targets.chat_pat
        if src.parent.relative_to(vault.root).as_posix() in CHAT_DIRS
        else targets.pat
    )
    try:
        text = src.read_bytes().decode("utf-8")
        mine = dst.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:  # not text we can scrub: the old file goes unread
        scrub.unread()
        vault.remove(src)
        return
    if pat is not None:
        text = pat.sub(scrub.MARK, text)
    if pages.digest(text) != pages.digest(mine):
        pages._write_copy(
            vault, dst, text, "forget0", datetime.now(UTC)
        )  # 7 characters, as a device id
    vault.remove(src)


def _retarget(vault: Vault, ren: _Renaming) -> None:
    """The pages that hold an old id of `ren` now hold its new one (a read of each page: only a
    forget that renames pages pays it)."""
    needles = [i.encode() for i in ren.ids]
    for kind in vault.KIND_DIRS:
        if kind in ("browse", "rollup"):
            continue
        for p in vault.note_paths(kind):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if any(n in raw for n in needles):
                vault.update_text(
                    p, lambda t: ren.id_pat.sub(lambda m: ren.ids[m[0]], t), scan=False
                )


def _sweep_page(vault: Vault, p: Path, pat: Matcher, plan: list | None = None) -> bool:
    """One page Keepfold wrote: each copy replaced; an inbox line holding one goes whole."""

    def change(text: str) -> str:
        if p.name == "inbox.md":
            return "".join(ln for ln in text.splitlines(keepends=True) if not pat.search(ln))
        return pat.sub(scrub.MARK, text)

    try:
        text = p.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        scrub.unread()
        return False
    if change(text) == text:
        return False
    if plan is not None:
        scrub._would(plan, "pages", p, 1)
        return True
    return vault.update_text(p, change, scan=False)  # it only removes text


def _sweep_json(vault: Vault, p: Path, pat, hashes, needles, *, plan: list | None = None) -> bool:
    """One .keepfold cache, as `_rewrite` does (a .json file whole)."""
    if pat is None and not hashes:
        return False
    if p.suffix == ".jsonl":
        return bool(
            scrub._rewrite(
                vault, p, scrub._cache_fix(pat, hashes), needles, plan=plan, store="caches"
            )
        )

    def scrubbed():  # the new content, None when there is nothing to change
        try:
            raw = p.read_bytes().decode("utf-8")
            if needles is not None and not any(n in raw.casefold() for n in needles):
                return None
            data = json.loads(raw)
        except OSError, ValueError:  # UnicodeDecodeError is one
            scrub.unread()
            return None
        return None if (out := scrub._scrub(data, pat, hashes)) == data else out

    if scrubbed() is None:  # outside the lock: most caches hold nothing
        return False
    if plan is not None:
        scrub._would(plan, "caches", p, 1)
        return True
    with vault.lock():
        if (out := scrubbed()) is None:
            return False
        scrub._write(vault, p, json.dumps(out, ensure_ascii=False))
    return True
