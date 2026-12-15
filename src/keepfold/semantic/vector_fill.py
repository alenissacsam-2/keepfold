"""Embed what a vault's cache is missing, within time budgets, now or in the background.

`vectors` brings the cache up to date and returns the matrix; `search_vectors` is the version a
search uses (it embeds nothing while `FILL_LATER` is on, and `fill_later` embeds the missing
chunks on a background thread). Also the embed helpers and the query-vector cache."""

from __future__ import annotations

import copy
import logging
import sqlite3
import threading
import time
import weakref
from collections import OrderedDict
from datetime import UTC, datetime

from keepfold import callgate, quarantine, seams, vecstore
from keepfold._lazynp import lazy_np
from keepfold.index import Index
from keepfold.topics import page_date

from . import chunking, model_memory, presets, vector_cache

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

__all__ = [
    "RECALL_BUDGET",
    "HEAD_BUDGET",
    "TAIL_BATCH",
    "FILL_LATER",
    "FILL_SAVE_S",
    "QUERY_LRU",
    "BATCH",
    "PROGRESS_S",
    "_embed",
    "_rows_unit",
    "_QUERIES",
    "_QUERIES_LOCK",
    "query_vector",
    "embed_all",
    "vectors",
    "_newest",
    "_vectors",
    "_FILLS",
    "_FILL_LOCK",
    "search_vectors",
    "fill_later",
    "_fill",
    "best_chunks",
]

RECALL_BUDGET = 1.0  # seconds of extra-chunk embedding per call that embeds (FILL_LATER off)
HEAD_BUDGET = 1.0  # seconds of missing chunk-0 embedding per such call (a lost cache, an import)
TAIL_BATCH = 8  # chunks per embed call under a budget, so it overshoots by about one second
# A search (find, recall, prime, Chat) never embeds a page while the user waits (a batch of
# EmbeddingGemma chunks took 4-16 s): it scores the rows stored, the keyword arm still finds the
# rest, and `fill_later` embeds them on a background thread. Off (tests): a search embeds within
# the budgets above, as before.
FILL_LATER = True
FILL_SAVE_S = 5.0  # seconds between the background fill's saves, so a search sees its rows soon
QUERY_LRU = 64  # query vectors kept (`query_vector`): recall, visits and the topic hub share one

BATCH = 64
PROGRESS_S = 5.0  # a long embedding pass says how far it got


def _embed(embed, texts: list[str]) -> np.ndarray:
    return _rows_unit(np.asarray(embed(texts), dtype=np.float32))


def _rows_unit(v: np.ndarray) -> np.ndarray:
    return v / np.where((n := np.linalg.norm(v, axis=1, keepdims=True)) > 0, n, 1.0)


_QUERIES: OrderedDict = OrderedDict()  # (embed, text) -> its float32 vector, as embed made it
_QUERIES_LOCK = threading.Lock()


def query_vector(embed, text: str) -> np.ndarray:
    """`embed([text])[0]` as float32, read-only, from a small LRU (QUERY_LRU) keyed by the embed
    (one per model) and the exact text, so a call's recall, visits search and topic hub embed a
    prompt once."""
    key = (embed, text)
    with _QUERIES_LOCK:
        if (v := _QUERIES.get(key)) is not None:
            _QUERIES.move_to_end(key)
            return v
    v = np.asarray(embed([text])[0], dtype=np.float32)
    v.flags.writeable = False  # shared by every caller
    with _QUERIES_LOCK:
        _QUERIES[key] = v
        while len(_QUERIES) > QUERY_LRU:
            _QUERIES.popitem(last=False)
    return v


def embed_all(
    embed, texts: list[str], batch: int = BATCH, say=None, what: str = "texts"
) -> np.ndarray:
    """`_embed` of many texts in batches, shortest first so a batch pads little (the vectors
    are the same; 1.4x faster on titles), returned in input order. `say` gets a counts-only
    line every PROGRESS_S seconds."""
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    parts, last = [], time.monotonic()
    for s in range(0, len(order), batch):
        parts.append(_embed(embed, [texts[i] for i in order[s : s + batch]]))
        if say and time.monotonic() - last >= PROGRESS_S:
            say(f"embedded {s + len(parts[-1])} of {len(texts)} {what}")
            last = time.monotonic()
    if not parts:
        return np.zeros((0, 1), np.float32)
    got = np.concatenate(parts)
    out = np.empty_like(got)
    out[order] = got
    return out


def vectors(
    index: Index,
    embed,
    dim: int,
    budget: float | None = None,
    save_every: float | None = None,
    progress=None,
    heads: float | None = None,
    only: set[str] | None = None,
    save: bool = True,
    newest: bool = False,
    keep: bool = True,
    out: dict | None = None,
):
    """Bring the vault's cache of `embed`'s model (`model_of`: its own store) up to date and
    return (page ids, row -> page index, row chunk start, unit row vectors), rows grouped by
    page.

    Chunk 0 of new and changed pages gets at most `heads` seconds per call (None: all of
    them); a page without it is left out of the rows until a later call or `keepfold model
    build` embeds it. Gone pages are dropped. The other chunks get at most `budget` seconds
    per call (None: no limit, for `keepfold model build`); until all of a page's chunks are
    built it scores by those it has.
    With `save_every` (seconds) the build saves as it goes, so an interrupted one resumes;
    `progress(done, total)` counts the chunks built in this call. With `only` (page ids) the
    missing chunk 0 of no other page is embedded in this call (the browse import needs the hub
    members only; recall and `keepfold model build` embed the rest). With `save=False` (a dry
    run) nothing is written and the in-memory cache is left as it was. With `newest` (`build`)
    chunk 0 goes newest page first (`_newest`) and, with `save_every`, is saved as it goes too.
    With `keep` False (`fill_later`'s thread) the process's copy (`_MEM`) is only read, never
    replaced, and None is returned. `out` (a dict) gets `missing`: whether a page still lacks
    a chunk.

    The store is read lazily: the whole of it on a process's first call, then only the rows
    other processes saved since (its change stamp); a save writes the changed pages only."""
    root = index.vault.root
    if not seams.allowed(root, "read"):  # nor a save: with no pages every stored row looks gone
        return vecstore.stack({}, dim)
    model = presets.model_of(embed, dim)
    k = vector_cache._mem_key(root, model)
    # A pass that found nothing missing, with this Index unchanged (`Index.gen`) and no process
    # having saved since (the stamp), would walk every page again to change nothing.
    mem = vector_cache._MEM.get(k)
    if (
        save
        and keep
        and progress is None
        and (d := vector_cache._DONE.get(k)) is not None
        and mem is not None
        and d[0]() is index
        and d[1] == index.gen
        and d[2]() is mem[2][3]
        and vector_cache.stamp(root, model) == mem[0]
    ):
        if out is not None:
            out["missing"] = False
        return mem[2]
    pages = vector_cache._pages(index)
    st, cache, stack = vector_cache._MEM.get(k, (None, {}, None))
    cache = dict(cache)
    con = None
    try:
        con = vector_cache._connect(root, dim, save, index.vault, model)
        if save and con is not None:
            vector_cache._code_heads_once(con, index)
        if con is None:  # a dry run with no usable store: nothing cached
            st, cache, stack = None, {}, None
        else:
            st, moved = vector_cache._sync(con, dim, st, cache)
            stack = None if moved else stack
    except (sqlite3.Error, OSError) as e:  # a disposable cache: embed what this call can
        log.warning("vector cache not read: %s", e)
        if con is not None:
            con.close()
        con = None
        if save and quarantine.torn(e):  # damaged past the first open: the next call starts over
            vecstore.heal(root / presets.store_rel(presets.CACHE, model), e, index.vault)
    try:
        return _vectors(
            index,
            embed,
            dim,
            pages,
            st,
            cache,
            stack,
            con,
            budget,
            save_every,
            progress,
            heads,
            only,
            save,
            newest,
            vector_cache._mem_key(root, model) if keep else None,
            out,
        )
    finally:
        if con is not None:
            con.close()


def _newest(index: Index, pages: dict, i: str) -> tuple[str, int]:
    """A page's place in a newest-first build: its day (`page_date`), else its file's, then its
    file's time."""
    n, mtime = index._notes[i], pages[i][1]
    day = (
        page_date(i, n["fields"], n["body"])
        or datetime.fromtimestamp(mtime / 1e9, UTC).date().isoformat()
    )
    return day, mtime


def _vectors(
    index: Index,
    embed,
    dim: int,
    pages: dict,
    st,
    cache: dict,
    stack,
    con,
    budget,
    save_every,
    progress,
    heads,
    only,
    save: bool,
    newest: bool,
    key,
    out=None,
):
    save = save and con is not None
    gone = [i for i, e in callgate.paced(cache.items()) if pages.get(i) != e[0]]  # went, changed
    for i in gone:  # or private now
        del cache[i]
    dirty, changed = bool(gone), set()
    todo = [i for i in callgate.paced(pages) if i not in cache and (only is None or i in only)]
    if newest:  # the keys first, a rest for a running tool call every few pages (R71 B8)
        order = {i: _newest(index, pages, i) for i in callgate.paced(todo, 4)}
        todo.sort(key=order.__getitem__, reverse=True)
    t0 = last = time.monotonic()
    step = BATCH if heads is None else TAIL_BATCH
    for s in range(0, len(todo), step):
        if heads is not None and time.monotonic() - t0 >= heads:
            break
        callgate.yield_now()  # the fill thread only: rests while a tool call runs
        batch = todo[s : s + step]
        vecs = _embed(
            embed, [chunking._text(index._notes[i]) for i in batch]
        )  # outside a transaction
        for i, v in zip(batch, vecs, strict=True):
            cache[i] = (pages[i], False, np.zeros(1, np.int32), v[None])
        changed.update(batch)
        dirty = True
        if newest and save and save_every is not None and time.monotonic() - last >= save_every:
            vector_cache._save(
                con, cache, changed, gone
            )  # one short transaction: a stop resumes from here
            changed, gone = set(), []
            last = time.monotonic()
    pending = [i for i in callgate.paced(pages) if i in cache and not cache[i][1]]
    work = {}
    if progress:  # counted up front only for the CLI build
        lazy, total = index.lazy_bodies, -sum(len(cache[i][2]) for i in pending)
        for i in pending:
            chunks = chunking._chunks(index._notes[i])
            total += len(chunks)
            if not lazy:  # lazy bodies: chunked again below, not all kept
                work[i] = chunks
    t0 = last = time.monotonic()
    done, step = 0, (BATCH if budget is None else TAIL_BATCH)
    for i in callgate.paced(pending, 8):
        meta, _, have, vecs = cache[i]
        built = set(have.tolist())
        rest = [
            c for c in work.pop(i, None) or chunking._chunks(index._notes[i]) if c[0] not in built
        ]
        if not rest:  # short page: chunk 0 is all of it
            cache[i], dirty = (meta, True, have, vecs), True
            changed.add(i)
        while rest and (budget is None or time.monotonic() - t0 < budget):
            callgate.yield_now()
            part, rest = rest[:step], rest[step:]
            have = np.concatenate([have, np.array([s for s, _ in part], np.int32)])
            vecs = np.concatenate([vecs, _embed(embed, [t for _, t in part])])
            cache[i], dirty, done = (meta, not rest, have, vecs), True, done + len(part)
            changed.add(i)
            if progress:
                progress(done, total)
            if save and save_every is not None and time.monotonic() - last >= save_every:
                vector_cache._save(con, cache, changed, gone)
                changed, gone = set(), []
                last = time.monotonic()
        if budget is not None and time.monotonic() - t0 >= budget:
            break
    if save and (changed or gone):
        vector_cache._save(con, cache, changed, gone)
    if save and dirty:  # read back what this call and any other process saved since
        try:
            st = vector_cache._sync(con, dim, st, cache)[0]
        except sqlite3.Error as e:
            log.warning("vector cache not read back: %s", e)
        for i in [i for i, e in cache.items() if pages.get(i) != e[0]]:
            del cache[i]  # another process's newer page: in the store, not in this index yet
    missing = any(i not in cache for i in todo) or any(
        i in cache and not cache[i][1] for i in pending
    )
    if out is not None:
        out["missing"] = missing
    if key is None:  # fill_later's thread: the searches' copy stays theirs
        return None
    if dirty or stack is None:
        stack = vector_cache._stack(
            index.vault.root, presets.model_of(embed, dim), dim, cache, save and con
        )
    if save:
        vector_cache._MEM[key] = (st, cache, stack)
        if only is None and not missing and progress is None:
            vector_cache._DONE[key] = (weakref.ref(index), index.gen, weakref.ref(stack[3]))
    return stack


_FILLS: dict = {}  # _MEM key -> its fill_later thread
_FILL_LOCK = threading.Lock()


def search_vectors(index: Index, embed, dim: int, save: bool = True):
    """`vectors` for a search (find, recall, prime, Chat): the rows stored now. With FILL_LATER
    nothing is embedded in the call: a page without vectors is still found by its keywords, and
    `fill_later` embeds what is missing. The same Index with no page changed (`Index.gen`) and
    an unchanged store (its stamp) gets the last stack as it is, with no walk over the pages."""
    root, model = index.vault.root, presets.model_of(embed, dim)
    if not seams.allowed(root, "read"):  # before _MEM, which holds the last search's stack
        return vecstore.stack({}, dim)
    key, gen = vector_cache._mem_key(root, model), index.gen
    f, mem = vector_cache._FAST.get(key), vector_cache._MEM.get(key)
    # mem must be the very one this index's last search left (another Index may hold other pages)
    if (
        save
        and f is not None
        and mem is not None
        and f[0]() is index
        and f[1] == gen
        and f[2]() is mem[2][3]
        and vector_cache.stamp(root, model) == mem[0]
    ):
        return mem[2]
    out: dict = {}
    if FILL_LATER:
        stack = vectors(index, embed, dim, 0.0, heads=0.0, save=save, out=out)
    else:
        stack = vectors(index, embed, dim, RECALL_BUDGET, heads=HEAD_BUDGET, save=save, out=out)
    if save and out.get("missing") and FILL_LATER:
        fill_later(index, embed, dim)
    if (
        save
        and (mem := vector_cache._MEM.get(key)) is not None
        and (FILL_LATER or not out.get("missing"))
    ):
        vector_cache._FAST[key] = (weakref.ref(index), gen, weakref.ref(mem[2][3]))
    return stack


def fill_later(index: Index, embed, dim: int) -> threading.Thread | None:
    """Embed the pages' missing chunks on a thread, as background work (`background()`: half
    the cores, below-normal priority): chunk 0 newest page first, then the rest, saved every
    FILL_SAVE_S, so the next search scores them. One thread per store at a time (None when one
    runs). It works on a copy of the index's page tables: the caller's refresh may change the
    index meanwhile."""
    key = vector_cache._mem_key(index.vault.root, presets.model_of(embed, dim))
    snap = copy.copy(index)
    snap._notes, snap._ids, snap._stats = dict(index._notes), dict(index._ids), dict(index._stats)
    snap._memo = {}
    with _FILL_LOCK:
        if (t := _FILLS.get(key)) is not None and t.is_alive():
            return None
        t = _FILLS[key] = threading.Thread(
            target=_fill, args=(snap, embed, dim), daemon=True, name="keepfold-vector-fill"
        )
        t.start()
    return t


def _fill(index: Index, embed, dim: int) -> None:
    try:
        with (
            model_memory.background(),
            callgate.background(),
        ):  # R71 B8: rests while a tool call runs
            vectors(index, embed, dim, save_every=FILL_SAVE_S, newest=True, keep=False)
    except Exception as e:  # noqa: BLE001  (the next search starts it again; the type only)
        log.warning("background embedding stopped: %s", type(e).__name__)


def best_chunks(
    page: np.ndarray, start: np.ndarray, sims: np.ndarray, n: int
) -> tuple[np.ndarray, np.ndarray]:
    """Per page (rows grouped by page; every page has chunk 0): the best chunk's cosine and
    its start offset."""
    if not n:
        return np.zeros(0, np.float32), np.zeros(0, np.int32)
    best = np.maximum.reduceat(sims, np.searchsorted(page, np.arange(n)))
    rows = np.flatnonzero(sims == best[page])
    _, first = np.unique(page[rows], return_index=True)
    return best, start[rows[first]]
