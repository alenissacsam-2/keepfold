"""The name graph. `ment(key, src)` in index.db holds one row per (name key, page): the
names `cascade.names` finds in a page's title and body, folded. It is a cache like the rest of
index.db: pages are the truth, `keepfold index rebuild` fills it whole, a forget or a private turn
drops a page's rows in the same transaction as the page (`IndexStore._unindex`), and nothing
derived goes into a note. No LLM runs.

Keys are filled apart from the page writes, because `cascade.names` over 50k chat pages inside the
build would break its time gate. `fill` follows page generations (`pages.gen > meta.graph_gen`) in
batches: keys are extracted outside the write transaction, and a page whose gen moved meanwhile is
skipped (the next batch has it). `ensure` fills a few pages inline and a lot on a thread; a page
with no rows yet only means no expansion for it. `neighbours` is a seed-local two-step push: seed
to key (weighted by idf), key to the key's other pages. Counts and ids only reach a log or an
error, never a key."""

from __future__ import annotations

import hashlib
import heapq
import json
import logging
import math
import re
import sqlite3
import threading
import time

from keepfold import callgate, cascade, langpack, textnorm

log = logging.getLogger(__name__)

# The extraction rule. cascade.names feeds the "(ask)" flags and is not ours to change, so its
# code is not hashed at run time (an install may hold no .py); bump RULE when it changes
# (tests/test_graph.py pins its sha256) or when the keys' fold changes. RULE, DF_CAP,
# CASELESS_WORDS, MAX_KEYS, LINE_CHARS, PAGE_CHARS and the function words the language packs add
# to `cascade.names` (`cascade._NOT_NAME`, and those of the Latin packs: a pack edit changes the
# keys, and FOLDS does not hash this table) make `meta.graph_rule`; a mismatch clears `ment` and
# fills it again.
RULE = "8"
DF_CAP = 50  # a key held by more visible pages than this is a hub and gives no neighbour
INLINE = 64  # pending pages `ensure` fills before it returns (~300 ms); more go to a thread
BATCH = 100  # pages per write transaction of a fill
CASELESS_WORDS = False  # each Devanagari or Malayalam word of 5+ letters is a key too
LINE_CHARS = 20_000  # characters of one line read for keys; a longer line is a table or a dump
PAGE_CHARS = 400_000  # characters of one page read for keys
MAX_KEYS = 1000  # keys kept per page, multi-word and longest first; 0: no cap
FILL_LATER = True  # False: `ensure` always fills inline (tests)
TOP = 20  # neighbours kept per seed
SEED_ROWS = 100  # pages one seed's keys may bring, rarest keys first (a name-heavy page, bounded)
PACE_PAGES = 2  # pages whose keys the fill thread makes between two rests for a running call
PAUSE_S = 0.005  # a background fill's rest between batches, so a tool call gets the lock

_INDIC_WORD = re.compile(r"[ऀ-ॿഀ-ൿ‌‍]{5,}")
_FILLS: dict[int, threading.Thread] = {}
_LOCK = threading.Lock()


# One Markdown line prefix (bullets, ordered-list numbers, heading hashes, quote marks, a bold
# opener), repeated: "- **Source:** x" and "> 1. Claude said" both start at their first word.
_PREFIX = re.compile(r"^[ \t]*(?:(?:[-*+>\u2022]|\d+[.)]|#{1,6})[ \t]+|\*\*|__)+")
# a segment that opens with two capitalised words
_CAPS2 = re.compile(r"[A-ZÀ-Þ][^\W_]*[ ]+[A-ZÀ-Þ]")
_LATIN = re.compile(r"[A-Za-z0-9\u00c0-\u024f]+")


_SEP = re.compile(r"\s+[·|•]\s+")  # "Source: x · Date: y", a table row, a title


def _segments(text: str):
    """The pieces `cascade.names` reads as one sentence each: a line (inline `**` removed, so
    "**Me:** Sorting" starts at Sorting), less one Markdown prefix, cut at ` · ` and ` | `. A line
    is read to LINE_CHARS characters and a page to PAGE_CHARS, before any tokenising."""
    left = PAGE_CHARS
    for line in text.splitlines():
        if left <= 0:
            return
        line = line[: min(LINE_CHARS, left)]
        left -= len(line)
        yield from _SEP.split(_PREFIX.sub("", line.replace("**", ""), count=1))


def _junk_pair(n: str) -> bool:
    """A lowercase pair of Latin words ("car motor"): `names` adds those for scripts with no
    capitals, and on English they are no names. A capitalised run ("Fenwick Bay") keeps its case
    here, so only a pair `names` casefolded has n == n.casefold()."""
    w = n.split()
    return len(w) > 1 and n == n.casefold() and all(_LATIN.fullmatch(x) for x in w)


def keys(text: str) -> set[str]:
    """The name keys of `text`: `cascade.names` per line (it reads one line: a line start, after
    any Markdown prefix, is a sentence start, so a label word like "Date" is no name), each folded
    (Han: Traditional to Simplified; the rest: search-normalised and casefolded), so two spellings
    of a name are one key. No lowercase Latin pair is a key; a pair of caseless words (Devanagari,
    Malayalam) is."""
    out = set()
    for seg in _segments(text):
        ns = cascade.names(seg)
        if _CAPS2.match(seg):  # "Fenwick Bay called": a name phrase, not a plain first word
            ns |= {n for n in cascade.names("x " + seg) if " " in n}
        for n in ns:
            if _junk_pair(n):
                continue
            out.add(
                textnorm.han_fold(n)
                if cascade._HAN.search(n)
                else textnorm.normalize_for_search(n).casefold()
            )
    if CASELESS_WORDS:
        for m in cascade._TOKEN.finditer(text):
            if (
                w := textnorm.normalize_for_search(m.group()).casefold()
            ) not in cascade._STOP and _INDIC_WORD.fullmatch(w):
                out.add(w)
    out.discard("")
    if MAX_KEYS and len(out) > MAX_KEYS:
        out = set(sorted(out, key=lambda k: (-k.count(" "), -len(k), k))[:MAX_KEYS])
    return out


def _rule() -> str:
    stops = cascade.latin_not_name(langpack.gated_codes()) - cascade._STOP
    rule = (RULE, DF_CAP, CASELESS_WORDS, MAX_KEYS, LINE_CHARS, PAGE_CHARS, sorted(stops))
    return hashlib.sha256(repr(rule).encode()).hexdigest()[:16]


def _adopt(store) -> int:
    """The gen the fill reads from. A rule that is not the stored one (or none stored, a new
    file) clears `ment` and starts from 0 under the new rule. Call with the store's lock held."""
    if store._meta("graph_rule") == _rule():
        return int(store._meta("graph_gen") or 0)
    with store._tx():
        store.db.execute("DELETE FROM ment")
        store._set_meta("graph_gen", "0")
        store._set_meta("graph_rule", _rule())
    return 0


def pending(store, cap: int | None = None) -> int:
    """How many open pages have no keys filled for their current text (at most `cap`)."""
    with store.lock:
        g = int(store._meta("graph_gen") or 0) if store._meta("graph_rule") == _rule() else 0
        return store.db.execute(
            "SELECT count(*) FROM (SELECT 1 FROM pages WHERE state = 0 AND gen > ? LIMIT ?)",
            (g, cap if cap is not None else -1),
        ).fetchone()[0]


def _batch(store, only_open: bool = False) -> tuple[int, int]:
    """(pages read, pages written) of one batch; (-1, 0) when `only_open` and the store has been
    let go (a forget needs the file free: a thread never opens it again)."""
    with store.lock:
        if only_open and not store.is_open():
            return -1, 0
        got = store.db.execute(
            "SELECT id, gen, title, body FROM pages WHERE state = 0 AND gen > ? ORDER BY gen "
            "LIMIT ?",
            (_adopt(store), BATCH),
        ).fetchall()
    if not got:
        return 0, 0
    # paced: the fill thread rests for a running tool call before each page's keys (a
    # fill called by a tool, `ensure`, is on no background thread: no rest)
    new = [
        (id, gen, keys(f"{title or ''}\n{body or ''}"))
        for id, gen, title, body in callgate.paced(got, PACE_PAGES)
    ]
    with store.lock:
        if only_open and not store.is_open():
            return -1, 0
        with store._tx():
            now = dict(
                store.db.execute(
                    "SELECT id, gen FROM pages WHERE state = 0 AND id IN (SELECT value FROM "
                    "json_each(?))",
                    (json.dumps([n[0] for n in new]),),
                )
            )
            wrote = 0
            for id, gen, ks in new:
                if now.get(id) != gen:  # changed, made private or dropped since the read
                    continue
                store.db.execute("DELETE FROM ment WHERE src = ?", (id,))
                store.db.executemany(
                    "INSERT OR IGNORE INTO ment VALUES (?, ?)", [(k, id) for k in ks]
                )
                wrote += 1
            top = max(g for _, g, _ in new)  # a skipped page has a higher gen: the next batch
            store._set_meta("graph_gen", str(max(top, int(store._meta("graph_gen") or 0))))
    return len(new), wrote


def fill(store, budget_s: float | None = None) -> int:
    """Fill keys for every open page that has none for its current text; stops after a batch
    once `budget_s` has passed. Returns how many pages it wrote."""
    t0, total = time.monotonic(), 0
    while True:
        read, wrote = _batch(store)
        total += wrote
        if not read or (budget_s is not None and time.monotonic() - t0 >= budget_s):
            return total


def _run(store) -> None:
    from keepfold import semantic  # lazy: semantic imports this module

    try:
        with semantic.background(), callgate.background():
            while _batch(store, only_open=True)[0] > 0:
                time.sleep(PAUSE_S)
                callgate.yield_now()
    except Exception as e:  # noqa: BLE001  (the next query starts it again; the type only)
        log.warning("graph fill stopped: %s", type(e).__name__)


def fill_later(store) -> threading.Thread | None:
    """Fill on a thread at background priority; one thread per store (None when one runs, or
    FILL_LATER is off)."""
    if not FILL_LATER:
        return None
    with _LOCK:
        if (t := _FILLS.get(id(store))) is not None and t.is_alive():
            return None
        t = _FILLS[id(store)] = threading.Thread(
            target=_run, args=(store,), daemon=True, name="keepfold-graph-fill"
        )
        t.start()
    return t


def ensure(store) -> bool:
    """Before a graph query: up to INLINE pending pages are filled now, more start the thread
    (the query serves the rows that exist). A busy file (another process writing) is no error;
    False then (the fill did not run), True otherwise."""
    try:
        n = pending(store, INLINE + 1)
        if n and (n <= INLINE or not FILL_LATER):
            fill(store)
        elif n:
            fill_later(store)
    except sqlite3.Error as e:
        log.info("graph fill waits (%s)", type(e).__name__)
        return False
    return True


def ensure_once(index) -> None:
    """`ensure` once per index generation: a query that asks for the graph twice (the E-S18 pair,
    then the entity slot) counts the pending pages once; a page added makes a new generation.
    A fill that met a busy file is not kept: the next call tries again."""
    gen = index.gen
    if getattr(index, "_graph_ensured", None) != gen and ensure(index._store):
        index._graph_ensured = gen


def step(store, stop: threading.Event) -> bool:
    """One batch of the fill for the store's scan thread; True while pages are left. Never during
    a tool call (a first query on a big store would share its GIL with 50k pages of keys), and
    never opens a store that was let go (`_batch`'s `only_open`)."""
    if stop.is_set() or callgate.busy():
        return False
    return _batch(store, only_open=True)[0] > 0


def ready(index) -> bool:
    """Are the name keys filled for every open page, for the E-S18 pair? Never waits on a fill:
    up to INLINE pending pages are filled now (all of them with FILL_LATER off, as in the tests),
    more are left to the scan thread's `step` (a store under BG_SCAN_PAGES: `fill_later`, started
    here), and the pair then runs without partners (as `PAIR_ARM = "top"`). Kept per index
    generation once True; a False is asked again (the fill ends without a new generation)."""
    store = index._store
    if getattr(index, "_graph_ready", None) == index.gen:
        return True
    gen = index.gen
    try:
        n = pending(store, INLINE + 1)
        if n and (n <= INLINE or not FILL_LATER):
            fill(store)
            n = 0
        elif n and not store.big():
            fill_later(store)  # a big store's scan thread fills it, no thread starts in a query
    except sqlite3.Error as e:
        log.info("graph fill waits (%s)", type(e).__name__)
        return False
    if n == 0:
        index._graph_ready = gen
    return n == 0


def _df(index, keys_: list[str]) -> dict[str, int]:
    """Key -> how many pages `index` shows hold it, counted up to DF_CAP + 1. Kept per store
    generation, graph fill and withheld set: a hub key costs its 51 index steps once."""
    store = index._store
    with store.lock:
        stamp = (index.gen, store._meta("graph_gen"))
    hit = getattr(index, "_graph_df", None)
    if hit is None or hit[0] != stamp:
        hit = index._graph_df = (stamp, {})
    have = hit[1]
    if todo := [k for k in keys_ if k not in have]:
        for k, df in index._q(
            "SELECT j.value, (SELECT count(*) FROM (SELECT 1 FROM ment x WHERE x.key = j.value"
            "{nw} LIMIT ?2)) FROM json_each(?1) j",
            (json.dumps(todo), DF_CAP + 1),
            "x.src",
        ):
            have[k] = df
    return have


def neighbours(index, seeds: list[str]) -> dict[str, list[tuple[str, float]]]:
    """Per seed: (page id, p) of the pages that share a rare name with it, best first, at most
    TOP of them. Only the seed's rarest keys count, until their pages add up to
    SEED_ROWS; a seed itself, and any other seed, never comes back. A key counts when
    2 <= df <= DF_CAP over the pages `index` shows (its withheld pages are no page here).
    v(seed -> n) = sum over the shared keys of ln(N / df) / (df - 1): seed to key by idf, key to
    its other pages evenly; p = min(1, v / ln(N / 2)): one key held by two pages is a full bridge,
    and a seed that shares only hub keys (df 30 of 47) has none. Three statements: the seeds'
    keys, the df of those not counted yet (kept per store generation), and the pages of the keys
    that count."""
    out: dict[str, list[tuple[str, float]]] = {s: [] for s in seeds}
    if not seeds:
        return out
    index._fresh()
    sj = json.dumps(sorted(set(seeds)))
    with index._store.lock:
        held = index._store.db.execute(
            "SELECT src, key FROM ment WHERE src IN (SELECT value FROM json_each(?))", (sj,)
        ).fetchall()
    if not held:
        return out
    n = index.memo(
        "graph_n",
        lambda: index._q("SELECT count(*) FROM pages WHERE state = 0{nw}", (), "id")[0][0],
    )
    df = _df(index, sorted({k for _, k in held}))
    use = _rarest_keys(held, df, n)
    if not use:
        return out
    pages: dict[str, list[str]] = {}
    for k, src in index._q(
        "SELECT key, src FROM ment WHERE key IN (SELECT value FROM json_each(?)){nw1}",
        (json.dumps(sorted({k for ks in use.values() for _, k in ks})),),
        "",
        "src",
    ):
        pages.setdefault(k, []).append(src)
    own = set(seeds)
    one = math.log(n / 2)  # a name two pages share is a full bridge (p 1.0); a hub's is faint
    for s, ks in use.items():
        if p := _shared_weights(ks, pages, own, n):
            best = heapq.nsmallest(TOP, p.items(), key=lambda t: (-t[1], t[0]))
            out[s] = [(i, min(1.0, v / one)) for i, v in best]
    return out


def _rarest_keys(held: list, df: dict[str, int], n: int) -> dict[str, list[tuple[int, str]]]:
    """Per seed the (df, key) pairs that count (2 <= df <= DF_CAP, df < n), rarest first, until
    their pages add up to SEED_ROWS: a rare key weighs most and joins fewest rows, so a page
    that names hundreds of things costs no more than one that names few."""
    mine: dict[str, list[tuple[int, str]]] = {}
    for s, k in held:
        if 2 <= (d := df[k]) <= DF_CAP and d < n:
            mine.setdefault(s, []).append((d, k))
    use: dict[str, list[tuple[int, str]]] = {}
    for s, ks in mine.items():
        rows = 0
        for d, k in sorted(ks):
            if rows and rows + d - 1 > SEED_ROWS:
                break
            rows += d - 1
            use.setdefault(s, []).append((d, k))
    return use


def _shared_weights(
    ks: list[tuple[int, str]], pages: dict[str, list[str]], own: set[str], n: int
) -> dict[str, float]:
    """Page -> v for one seed: the sum of ln(N / df) / (df - 1) over the keys it shares, seeds
    left out."""
    p: dict[str, float] = {}
    for d, k in ks:
        w = math.log(n / d) / (d - 1)
        for src in pages.get(k, ()):
            if src not in own:
                p[src] = p.get(src, 0.0) + w
    return p
