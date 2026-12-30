"""Embed what a vault's cache is missing, within time budgets, now or in the background.

`vectors` brings the cache up to date and returns the matrix; `search_vectors` is the version a
search uses (it embeds nothing while `FILL_LATER` is on, and `fill_later` embeds the missing
chunks on a background thread). Also the embed helpers and the query-vector cache."""

from __future__ import annotations

import copy
import logging
import os
import sqlite3
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from keepfold import cachedir, callgate, quarantine, seams, vecstore, work_order
from keepfold._lazynp import lazy_np
from keepfold.events import EventLog, local_day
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
    "INDEXING_MIN",
    "indexing",
    "_embed",
    "_rows_unit",
    "_QUERIES",
    "_QUERIES_LOCK",
    "query_vector",
    "query_vectors",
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
# Rows saved at once: a pass saves as it goes whenever this many are unsaved, and one save writes
# at most this many. A first fill of 1,000,000 pages saved every row in one call (a path map of
# the whole vault and one dict of every row's manifest) and ran out of memory.
SAVE_SLICE = 20_000
QUERY_LRU = 64  # query vectors kept (`query_vector`): recall, visits and the topic hub share one

BATCH = 16  # EMBEDPERF A2: 0.34x the peak memory, 1.27x chunks/s of 64
# Batches of pages whose chunk-0 texts are length-sorted together; not for `newest` (the build),
# whose priority order (me/ pages, a near test's concepts, by need) and saves are the product.
HEAD_WINDOW = 8
PROGRESS_S = 5.0  # a long embedding pass says how far it got
INDEXING_MIN = (
    50  # pages without vectors that make a pass worth a progress line (a few edited notes are not)
)
_INDEXING: dict[
    str, tuple[int, int]
] = {}  # vault root -> (pages done, pages to do) of the chunk-0 pass now running


def indexing(root: Path | None) -> dict | None:
    """{"done", "total"}: how many of the notes a big first embedding has reached (the dashboard's
    "Indexing 3,000 of 6,049" line); None when none runs. Counts only."""
    got = _INDEXING.get(str(root))
    return {"done": got[0], "total": got[1]} if got else None


def _embed(embed, texts: list[str]) -> np.ndarray:
    return _rows_unit(np.asarray(embed(texts), dtype=np.float32))


def _held(fill_pass: _Pass, v: np.ndarray) -> np.ndarray:
    """`v` as the copy holds it: float16 when the pass saves, because that is what the store
    keeps and every score reads back, so a first fill of 1M pages holds half the bytes (a dry
    run keeps float32)."""
    return v.astype(np.float16) if fill_pass.save and fill_pass.conn is not None else v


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


def query_vectors(embed, texts) -> None:
    """Embed the `texts` that `query_vector` has not kept in ONE `embed` call and keep them there,
    so the `query_vector` calls that follow find them (a prime's prompt, its keyphrase and the hub
    text cost one batch, not three runs of the model). The vectors are the ones `embed([text])[0]`
    gives: a batch pads to its longest text and the attention mask hides the padding. Fewer than two
    missing texts, or no LRU (the tests' QUERY_LRU 0, which count what each call embeds): nothing,
    the later call embeds its one."""
    with _QUERIES_LOCK:
        todo = list(dict.fromkeys(t for t in texts if (embed, t) not in _QUERIES))
    if len(todo) < 2 or QUERY_LRU <= 0:
        return
    got = embed(todo)
    with _QUERIES_LOCK:
        for t, row in zip(todo, got, strict=True):
            v = np.array(row, dtype=np.float32)
            v.flags.writeable = False  # shared by every caller
            _QUERIES[(embed, t)] = v
        while len(_QUERIES) > QUERY_LRU:
            _QUERIES.popitem(last=False)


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


@dataclass
class _Pass:
    """One `vectors` pass: its arguments, the store it opened and the in-memory copy it brings
    up to date (`store_stamp`, `cache` and `stack` are rebound as the pass goes)."""

    index: Index
    embed: Callable
    dim: int
    pages: dict  # page id -> manifest (relpath, mtime_ns, size)
    budget: float | None
    save_every: float | None
    progress: Callable[[int, int], None] | None
    heads: float | None
    only: set[str] | None
    save: bool
    newest: bool
    key: (
        Path | tuple[Path, str] | None
    )  # the `_MEM` key; None for `fill_later`'s thread, which never replaces the copy
    out: dict | None
    store_stamp: object = None  # the store stamp the copy was read at
    cache: dict = field(default_factory=dict)  # id -> (manifest, full, chunk starts, vectors)
    stack: tuple | None = None  # the copy stacked into one matrix, or None to stack it again
    conn: sqlite3.Connection | None = (
        None  # the open store; None for a dry run or a store that would not open
    )
    need: work_order.Need | None = (
        None  # work_order.Need of a `newest` pass, loaded when its queues are ordered
    )


@dataclass
class _Changes:
    """What a pass has changed in its copy and not saved yet."""

    gone: list[str]  # pages dropped from the copy
    changed: set[str] = field(default_factory=set)  # pages with new rows
    dirty: bool = False  # the copy differs from what was read; a save does not reset it
    last_save: float = 0.0  # when the pass last saved, `time.monotonic()`


@dataclass
class _TailRun:
    """The page-by-page embedding of the chunks after chunk 0."""

    started: float
    step: int  # chunks per embed call
    total: int  # chunks to build, for `progress`; 0 when there is none
    work: dict  # id -> its chunks, when they were counted up front
    done: int = 0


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
    the pages go most needed first, me/ pages and a near test's concepts before them, a tie
    newest first (`_newest`, work_order); with `save_every` it is saved as it goes too.
    With `keep` False (`fill_later`'s thread) the process's copy (`_MEM`) is only read, never
    replaced, and None is returned. `out` (a dict) gets `missing`: whether a page still lacks
    a chunk.

    The store is read lazily: the whole of it on a process's first call, then only the rows
    other processes saved since (its change stamp); a save writes the changed pages only."""
    root = index.vault.root
    if not seams.allowed(root, "read"):  # nor a save: with no pages every stored row looks gone
        return vecstore.stack({}, dim)
    model = presets.model_of(embed, dim)
    mem_key = vector_cache._mem_key(root, model)
    if (
        save
        and keep
        and progress is None
        and (cached := _cached_stack(index, root, model, mem_key)) is not None
    ):
        if out is not None:
            out["missing"] = False
        return cached
    pages = vector_cache._pages(index)
    store_stamp, cache, stack = vector_cache._MEM.get(mem_key, (None, {}, None))
    fill_pass = _Pass(
        index=index,
        embed=embed,
        dim=dim,
        pages=pages,
        budget=budget,
        save_every=save_every,
        progress=progress,
        heads=heads,
        only=only,
        save=save,
        newest=newest,
        key=vector_cache._mem_key(root, model) if keep else None,
        out=out,
        store_stamp=store_stamp,
        cache=dict(cache),
        stack=stack,
    )
    _open_store(fill_pass, root, model)
    try:
        return _vectors(fill_pass)
    finally:
        if fill_pass.conn is not None:
            fill_pass.conn.close()


def _cached_stack(index: Index, root: Path, model: str, mem_key):
    """The stack of the last full pass that found nothing missing, when nothing has changed
    since: the same Index unchanged (`Index.gen`) and no process having saved (the stamp). Such
    a pass would otherwise walk every page again to change nothing. None when it must run."""
    mem = vector_cache._MEM.get(mem_key)
    if (
        (d := vector_cache._DONE.get(mem_key)) is not None
        and mem is not None
        and d[0]() is index
        and d[1] == index.gen
        and d[2]() is mem[2][3]
        and vector_cache.stamp(root, model) == mem[0]
    ):
        return mem[2]
    return None


def _open_store(fill_pass: _Pass, root: Path, model: str) -> None:
    """Open the store of `model` and read it into the pass's copy. A store that cannot be read
    leaves the pass without one (`fill_pass.conn` None): it embeds what it can and saves nothing."""
    try:
        fill_pass.conn = vector_cache._connect(
            root, fill_pass.dim, fill_pass.save, fill_pass.index.vault, model
        )
        if fill_pass.save and fill_pass.conn is not None:
            vector_cache._code_heads_once(fill_pass.conn, fill_pass.index)
        if fill_pass.conn is None:  # a dry run with no usable store: nothing cached
            fill_pass.store_stamp, fill_pass.cache, fill_pass.stack = None, {}, None
        else:
            fill_pass.store_stamp, moved = vector_cache._sync(
                fill_pass.conn, fill_pass.dim, fill_pass.store_stamp, fill_pass.cache
            )
            fill_pass.stack = None if moved else fill_pass.stack
    except (sqlite3.Error, OSError) as e:  # a disposable cache: embed what this call can
        log.warning("vector cache not read: %s", e)
        if fill_pass.conn is not None:
            fill_pass.conn.close()
        fill_pass.conn = None
        if fill_pass.save and quarantine.torn(
            e
        ):  # damaged past the first open: the next call starts over
            vecstore.heal(
                cachedir.at(root, presets.store_rel(presets.CACHE, model)), e, fill_pass.index.vault
            )


def _newest(index: Index, pages: dict, i: str) -> tuple[str, int]:
    """A page's place in a newest-first build: its day (`page_date`), else its file's, then its
    file's time."""
    n, mtime = index._notes[i], pages[i][1]
    day = (
        page_date(i, n["fields"], n["body"])
        or datetime.fromtimestamp(mtime / 1e9, UTC).date().isoformat()
    )
    return day, mtime


def _by_need(fill_pass: _Pass, ids: list[str]) -> list[str]:
    """`ids` the most needed first (work_order): me/ pages and the concepts of a near test go
    first, and a tie keeps the order given."""
    if fill_pass.need is None:
        index = fill_pass.index
        today = local_day(datetime.now(UTC))
        events = EventLog(index.vault).iter_events()
        fill_pass.need = work_order.load(index.vault, index.catalog, events, today)
    me = (i for i in ids if fill_pass.pages[i][0].replace("\\", "/").startswith("me/"))
    return fill_pass.need.order(ids, first=me)


def _vectors(fill_pass: _Pass):
    """The fill pass behind `vectors`: drop what went, embed the missing chunk 0s, then the
    other chunks, save, and publish the stacked matrix."""
    fill_pass.save = fill_pass.save and fill_pass.conn is not None
    gone = _drop_gone(fill_pass)
    changes = _Changes(gone, dirty=bool(gone))
    todo = _missing_heads(fill_pass)
    _embed_heads(fill_pass, todo, changes)
    pending = _pending_tails(fill_pass)
    _embed_tails(fill_pass, changes, pending)
    _save_and_read_back(fill_pass, changes)
    missing = _still_missing(fill_pass, todo, pending)
    if fill_pass.out is not None:
        fill_pass.out["missing"] = missing
    return _publish(fill_pass, changes, missing)


def _drop_gone(fill_pass: _Pass) -> list[str]:
    """Drop the cache entries of pages that went, changed or are private now; their ids."""
    gone = [
        i
        for i, entry in callgate.paced(fill_pass.cache.items())
        if not vector_cache.same(fill_pass.pages.get(i), entry[0])
    ]
    for i in gone:
        del fill_pass.cache[i]
    return gone


def _missing_heads(fill_pass: _Pass) -> list[str]:
    """The pages with no chunk 0 yet (only those in `only`, if given), newest first for a
    `newest` pass."""
    todo = [
        i
        for i in callgate.paced(fill_pass.pages)
        if i not in fill_pass.cache and (fill_pass.only is None or i in fill_pass.only)
    ]
    if fill_pass.newest:  # the keys first, a rest for a running tool call every few pages
        order = {i: _newest(fill_pass.index, fill_pass.pages, i) for i in callgate.paced(todo, 4)}
        todo.sort(key=order.__getitem__, reverse=True)
        todo = _by_need(fill_pass, todo)
    return todo


def _save(fill_pass: _Pass, changes: _Changes) -> None:
    """Store the changed rows, `SAVE_SLICE` at a time, but not those of a page whose file went
    while it was embedding (a forget in the meantime): the stat is taken as the batch commits,
    no epoch kept."""
    ids = sorted(changes.changed)  # id order inside a slice, as `vector_cache._save` keeps it
    for start in range(0, max(len(ids), 1), SAVE_SLICE):  # no rows: one pass for the gone ones
        gone = changes.gone if start == 0 else []
        _save_slice(fill_pass, set(ids[start : start + SAVE_SLICE]), gone)


def _stamp(conn: sqlite3.Connection | None) -> tuple | None:
    """The store's stamp; None with no store or a failing one (`_save` only warns then), so the
    read-back reads as it did before."""
    if conn is None:
        return None
    try:
        return vecstore.stamp(conn)
    except sqlite3.Error:
        return None


def _save_slice(fill_pass: _Pass, part: set[str], gone: list[str]) -> None:
    """One store write: the rows of `part` (their paths only are looked up) and the `gone` ids."""
    path_of = {i: p for p, i in fill_pass.index._ids.items() if i in part}
    before = _stamp(fill_pass.conn)
    vector_cache._save(
        fill_pass.conn,
        fill_pass.cache,
        part,
        gone,
        lambda i: i not in path_of or os.path.exists(path_of[i]),
    )
    after = _stamp(fill_pass.conn)
    # Only this save moved the store (one put, no delete): the rows it wrote are the ones the
    # copy already holds, so the read-back has nothing to read for them. A second writer in the
    # gap makes the gen jump by two, and the read-back reads every row saved since, as before.
    if (
        before is not None
        and after is not None
        and before == fill_pass.store_stamp
        and after[0] == before[0]
        and after[2] == before[2]
        and after[1] - before[1] <= 1
    ):
        fill_pass.store_stamp = after


def _slice_full(fill_pass: _Pass, changes: _Changes) -> bool:
    """Whether this pass saves and `SAVE_SLICE` rows are unsaved."""
    return fill_pass.save and len(changes.changed) >= SAVE_SLICE


def _due_for_save(fill_pass: _Pass, changes: _Changes) -> bool:
    """Whether this pass saves as it goes and `save_every` seconds have gone since it last did."""
    return (
        fill_pass.save
        and fill_pass.save_every is not None
        and time.monotonic() - changes.last_save >= fill_pass.save_every
    )


def _save_now(fill_pass: _Pass, changes: _Changes) -> None:
    """One short transaction: a stopped pass resumes from the rows saved here."""
    _save(fill_pass, changes)
    changes.changed, changes.gone = set(), []
    changes.last_save = time.monotonic()


def _head_batches(todo: list[str], text_of: Callable, step: int, window: int):
    """(page ids, texts) batches of `step` over `todo`: inside each `window` of pages the shortest
    texts go together, so a batch pads little (onnxruntime pads to the longest, and attention
    memory grows with its square). Window order is kept, so a stopped pass has the earlier pages."""
    for w in range(0, len(todo), window):
        texts = {i: text_of(i) for i in todo[w : w + window]}
        ids = sorted(texts, key=lambda i: len(texts[i])) if window > step else list(texts)
        for s in range(0, len(ids), step):
            yield ids[s : s + step], [texts[i] for i in ids[s : s + step]]


def _embed_heads(fill_pass: _Pass, todo: list[str], changes: _Changes) -> None:
    """Embed chunk 0 of the pages in `todo`, in batches, within `heads` seconds."""
    started = changes.last_save = time.monotonic()
    step = BATCH if fill_pass.heads is None else TAIL_BATCH
    root = str(fill_pass.index.vault.root)
    done = 0
    try:
        for batch, texts in _head_batches(
            todo,
            lambda i: chunking._text(fill_pass.index._notes[i]),
            step,
            step * HEAD_WINDOW if fill_pass.heads is None and not fill_pass.newest else step,
        ):
            if fill_pass.heads is not None and time.monotonic() - started >= fill_pass.heads:
                break
            callgate.yield_now()  # the fill thread only: rests while a tool call runs
            vecs = _held(fill_pass, _embed(fill_pass.embed, texts))  # outside a transaction
            for i, v in zip(batch, vecs, strict=True):
                fill_pass.cache[i] = (fill_pass.pages[i], False, np.zeros(1, np.int32), v[None])
            changes.changed.update(batch)
            changes.dirty = True
            done += len(batch)
            if len(todo) >= INDEXING_MIN:
                _INDEXING[root] = (done, len(todo))
            if _slice_full(fill_pass, changes) or (
                fill_pass.newest and _due_for_save(fill_pass, changes)
            ):
                _save_now(fill_pass, changes)
    finally:
        _INDEXING.pop(root, None)


def _pending_tails(fill_pass: _Pass) -> list[str]:
    """The pages whose chunks are not all built."""
    pending = [
        i
        for i in callgate.paced(fill_pass.pages)
        if i in fill_pass.cache and not fill_pass.cache[i][1]
    ]
    return _by_need(fill_pass, pending) if fill_pass.newest else pending


def _count_tail_work(fill_pass: _Pass, pending: list[str]) -> tuple[int, dict]:
    """(the chunks left to build, the chunks of each page when they fit in memory), for
    `progress`; counted up front only for the CLI build."""
    if not fill_pass.progress:
        return 0, {}
    lazy, total = fill_pass.index.lazy_bodies, -sum(len(fill_pass.cache[i][2]) for i in pending)
    work = {}
    for i in pending:
        chunks = chunking._chunks(fill_pass.index._notes[i])
        total += len(chunks)
        if not lazy:  # lazy bodies: chunked again later, not all kept
            work[i] = chunks
    return total, work


def _embed_tails(fill_pass: _Pass, changes: _Changes, pending: list[str]) -> None:
    """Embed the chunks after chunk 0 of the `pending` pages, within `budget` seconds."""
    total, work = _count_tail_work(fill_pass, pending)
    started = changes.last_save = time.monotonic()
    run = _TailRun(started, BATCH if fill_pass.budget is None else TAIL_BATCH, total, work)
    for i in callgate.paced(pending, 8):
        _embed_page_tail(fill_pass, changes, run, i)
        if fill_pass.budget is not None and time.monotonic() - started >= fill_pass.budget:
            break


def _embed_page_tail(fill_pass: _Pass, changes: _Changes, run: _TailRun, page_id: str) -> None:
    """Embed a page's unbuilt chunks, a batch at a time, while the budget lasts."""
    meta, _, have, vecs = fill_pass.cache[page_id]
    built = set(have.tolist())
    rest = [
        c
        for c in run.work.pop(page_id, None) or chunking._chunks(fill_pass.index._notes[page_id])
        if c[0] not in built
    ]
    if not rest:  # short page: chunk 0 is all of it
        fill_pass.cache[page_id], changes.dirty = (meta, True, have, vecs), True
        changes.changed.add(page_id)
    while rest and (fill_pass.budget is None or time.monotonic() - run.started < fill_pass.budget):
        callgate.yield_now()
        part, rest = rest[: run.step], rest[run.step :]
        have = np.concatenate([have, np.array([s for s, _ in part], np.int32)])
        vecs = np.concatenate(
            [vecs, _held(fill_pass, _embed(fill_pass.embed, [t for _, t in part]))]
        )
        fill_pass.cache[page_id], changes.dirty, run.done = (
            (meta, not rest, have, vecs),
            True,
            run.done + len(part),
        )
        changes.changed.add(page_id)
        if fill_pass.progress:
            fill_pass.progress(run.done, run.total)
        if _slice_full(fill_pass, changes) or _due_for_save(fill_pass, changes):
            _save_now(fill_pass, changes)


def _save_and_read_back(fill_pass: _Pass, changes: _Changes) -> None:
    """Save what is unsaved, then read back what this call and any other process saved."""
    if fill_pass.save and (changes.changed or changes.gone):
        _save(fill_pass, changes)
    if fill_pass.save and changes.dirty:
        try:
            fill_pass.store_stamp = vector_cache._sync(
                fill_pass.conn, fill_pass.dim, fill_pass.store_stamp, fill_pass.cache
            )[0]
        except sqlite3.Error as e:
            log.warning("vector cache not read back: %s", e)
        for i in [
            i
            for i, entry in fill_pass.cache.items()
            if not vector_cache.same(fill_pass.pages.get(i), entry[0])
        ]:
            del fill_pass.cache[
                i
            ]  # another process's newer page: in the store, not in this index yet
        for i, entry in fill_pass.cache.items():  # the index's own tuple: no copy per page
            fill_pass.cache[i] = (fill_pass.pages[i], *entry[1:])


def _still_missing(fill_pass: _Pass, todo: list[str], pending: list[str]) -> bool:
    """Whether a page still lacks a chunk after this pass."""
    cache = fill_pass.cache
    return any(i not in cache for i in todo) or any(i in cache and not cache[i][1] for i in pending)


def _publish(fill_pass: _Pass, changes: _Changes, missing: bool):
    """Stack the copy and make it the process's (`_MEM`); returns the stack, None for a pass
    that must leave the searches' copy alone (`fill_later`'s thread)."""
    if fill_pass.key is None:
        return None
    stack = fill_pass.stack
    if changes.dirty or stack is None:
        stack = vector_cache._stack(
            fill_pass.index.vault.root,
            presets.model_of(fill_pass.embed, fill_pass.dim),
            fill_pass.dim,
            fill_pass.cache,
            fill_pass.save and fill_pass.conn,
        )
    if fill_pass.save:
        vector_cache._MEM[fill_pass.key] = (fill_pass.store_stamp, fill_pass.cache, stack)
        if fill_pass.only is None and not missing and fill_pass.progress is None:
            vector_cache._DONE[fill_pass.key] = (
                weakref.ref(fill_pass.index),
                fill_pass.index.gen,
                weakref.ref(stack[3]),
            )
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
    the cores, below-normal priority): chunk 0 of the most needed page first (work_order: me/
    pages and a near test's concepts, then by need), then the rest in that order, saved every
    FILL_SAVE_S, so the next search scores them. One thread per store at a time (None when one
    runs). It works on a copy of the index's page tables: the caller's refresh may change the
    index meanwhile. On battery it starts nothing (None): the next search asks again. The same
    power rule as the night tick (`night.tick.POWER_KNOWN`, `browse.titles.plugged_in`)."""
    from keepfold.browse import titles
    from keepfold.night import tick

    if tick.POWER_KNOWN and not titles.plugged_in():
        return None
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
        with model_memory.background(), callgate.background():  # rests while a tool call runs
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
