"""Visit items: one searchable row per distinct thing visited, so a question about one
video or page ("that video about attention heads") finds that visit, not a whole day page.

An item is a YouTube video id, else the visit's URL without fragment, tracking keys (utm_*, si,
feature, pp), "www."/"m." or a trailing slash (`key_of`; the store's URLs are already scrubbed
of every other query key). Only things read or watched count (`worth`): no search, no site home,
search, sign-in, account or settings page, no visit under MIN_SECS when its time is known, and a
repeat of one item within REPEAT_S counts once.

Two tables in the browsing store (`store._DDL`): `item_days`, an item's visits per day (count,
seconds, its newest visit's title, channel, category), replaced day by day as the build makes
a dirty day's pages (`put_days`, from the same `store.items` the pages are made from), and
`items`, their rollup per item (first and last day, visits, seconds, the newest title, the embed
text). `drop` takes a forget's visits out at once; `rebuild` fills a store made before items.
Rows hold the filter's record as stored: who may see an item is decided when it is served, from
the settings, verdicts and site sides of that moment, exactly as `chat._watched`
decides a video (`_Judge`), then `access.may_see`.

Vectors: `.keepfold/browse/vectors-items.db` (`keepfold.vecstore`), a row per item key, its
manifest the embed text's hash, the model name in the store's settings; each search model has
its own store (`semantic.store_rel`). Embedded only by `update_vectors` (the browse
vectors' background run and `semantic.build`, never a search); `prune` drops rows of items
that went or changed from every model's store, with no model. The embed text never
holds a day or a URL: "{title} — {channel} ({service})" for a video, "{title} — {site}"
otherwise; days stay in columns for filters."""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

import numpy as np

from keepfold import access, cachedir, query, render, semantic, textnorm, vecstore
from keepfold.browse import lists, privacy, sites, store
from keepfold.events import local_day
from keepfold.index import STOPWORDS
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError

log = logging.getLogger(__name__)

CACHE = ".keepfold/browse/vectors-items.db"
VERSION = 1  # bump when the item rules or the embed text change: items are made again
MIN_SECS = 5.0  # a hover preview, when the time on the page is known
REPEAT_S = 600  # a repeat of one item this soon after counts as the same visit
HALF_LIFE = 45.0  # days: recency of an undated activity question
RECENCY = 0.15  # its share of a visit's score (0.85 relevance)
GROUP, BATCH = 256, 64  # items embedded between saves; per model call
_CHUNK = 500  # keys per SQL IN list
_TRACK = re.compile(r"utm_\w*|si|feature|pp", re.IGNORECASE)
# a page or a list of a video site, not something watched (after a 2-letter region: /in/...)
NOT_WATCHED = frozenset(
    "search results browse explore home login signin signup account "
    "settings profiles profile mylist my-list my-space watchlist feed "
    "channel channels categories genre genres help".split()
)
# a page of any other site that is not something read, anywhere in its path
NOT_READ = frozenset(
    "search results login logout signin signout signup sign-in sign-out "
    "sign-up register auth oauth account accounts settings preferences "
    "checkout cart".split()
)
VIDEO = frozenset(s for s, c in lists.SITE_HOSTS.items() if c == "video")
SERVICE_OF = {s: name for _, name, ss in query.SERVICES for s in ss}
TAIL = re.compile(
    r"\s*(?:[-|–—•]\s*)+(?:"
    + "|".join(re.escape(n) for _, n, _ in query.SERVICES)
    + r"|Hotstar|Disney\+ Hotstar|Prime Video)\s*$",
    re.IGNORECASE,
)
_HEAD = re.compile(r"^(?:Watched|Visited|Viewed)\s+", re.IGNORECASE)
# words of a question that name no topic of a visit (wrappers, watch verbs, services)
_SKIP = (
    STOPWORDS
    | query._GENERIC
    | frozenset(
        "watch watching watches watched seen saw viewed video videos movie movies film films "
        "series "
        "show shows episode episodes short shorts clip clips youtube yt jiohotstar hotstar netflix "
        "that this those about page pages site sites visit visited website".split()
    )
)
_ACTIVITY = re.compile(r"\bvisit(?:ed|ing|s)?\b|\bbrows(?:e|ed|ing)\b", re.IGNORECASE)


# ---- what an item is ------------------------------------------------------------------------


def key_of(url: str, video: str | None) -> str:
    """The item a visit is of: "youtube:<id>" for a video, else the normalised URL."""
    if video:
        return f"youtube:{video}"
    u = urlsplit(url)
    host = (u.hostname or "").rstrip(".").removeprefix("www.").removeprefix("m.")
    q = sorted(
        (a, b) for a, b in parse_qsl(u.query, keep_blank_values=True) if not _TRACK.fullmatch(a)
    )
    return host + (u.path.rstrip("/") or "/") + (f"?{urlencode(q)}" if q else "")


def watched_item(site: str, url: str, vid) -> bool:
    """A visit that watched something: a YouTube video or short; elsewhere any page but a
    site's home, search, browse or account pages."""
    path = urlsplit(url).path
    if site in ("youtube.com", "youtu.be"):
        return bool(vid) or path.startswith("/shorts/")
    parts = [p for p in path.lower().split("/") if p]
    if parts and len(parts[0]) == 2:  # a region: jiohotstar.com/in/shows/...
        parts = parts[1:]
    return bool(parts) and parts[0] not in NOT_WATCHED


def worth(site: str, url: str, vid) -> bool:
    """A visit of something read or watched: a video site's as `watched_item`; any other page
    but a site's home and its search, sign-in, account and settings pages."""
    if site in VIDEO:
        return watched_item(site, url, vid)
    parts = [p for p in urlsplit(url).path.lower().split("/") if p]
    if parts and len(parts[0]) == 2:  # a locale: /en/..., /in/...
        parts = parts[1:]
    return bool(parts) and not NOT_READ.intersection(parts)


def clean_title(title: str, site: str) -> str:
    """A stored title as plain text without a service's or the site's own tail (" - YouTube",
    " | GitHub") or a "Watched " head."""
    t = TAIL.sub("", render.plain(title or "", 300))
    label = site.split(".")[0]
    if label:
        t = re.sub(rf"\s*(?:[-|–—•]\s*)+{re.escape(label)}\s*$", "", t, flags=re.IGNORECASE)
    return _HEAD.sub("", t).strip()


def name_of(site: str) -> str:
    return SERVICE_OF.get(site, site)


def embed_text(title: str, channel: str, site: str, video) -> str:
    """What an item is embedded and matched by: never its day or URL."""
    name = name_of(site)
    t = clean_title(title, site) or name
    if video or site in VIDEO:
        ch = render.plain(channel or "", 80)
        return f"{t} — {ch} ({name})" if ch else f"{t} ({name})"
    return f"{t} — {site}"


# ---- keeping them current -------------------------------------------------------------------


def _in(xs) -> str:
    return ", ".join("?" * len(xs))


def _chunks(xs: list):
    for i in range(0, len(xs), _CHUNK):
        yield xs[i : i + _CHUNK]


def put_days(con: sqlite3.Connection, days, its: list) -> None:
    """Replace the item rows of `days` with those of the build's items `its` (build.Item, as
    `store.items` gives them: an extension record merged into its History visit, Google
    activity only on a day no browser holds), then roll up every item they touched. One
    transaction: a reader sees the days before or after."""
    days = sorted(set(days))
    agg: dict[tuple[str, str], list] = {}
    last: dict[str, float] = {}
    for it in sorted(its, key=lambda i: i.start):
        k = it.k
        if k.search or (0 < (it.secs or 0) < MIN_SECS):
            continue
        site = sites.site_of(k.host, urlsplit(k.url).path)
        if not worth(site, k.url, k.video):
            continue
        key, ts = key_of(k.url, k.video), it.start.timestamp()
        a = agg.get((it.day, key))
        if a is None:
            a = agg[(it.day, key)] = [
                0,
                0.0,
                ts,
                k.url,
                k.title,
                k.host,
                site,
                k.category,
                int(k.maybe),
                k.video,
                it.channel or "",
            ]
        if key not in last or ts - last[key] >= REPEAT_S:
            a[0] += 1
        last[key] = ts
        a[1] += it.secs or 0.0
        if ts >= a[2]:
            a[2], a[3], a[5] = ts, k.url, k.host
            a[4] = k.title or a[4]
            a[10] = it.channel or a[10]
        a[7] = k.category or a[7]  # a category any visit had stays: the stricter side
        a[8] = max(a[8], int(k.maybe))
    with con:
        old = set()
        for chunk in _chunks(days):
            old |= {
                r[0]
                for r in con.execute(
                    f"SELECT key FROM item_days WHERE day IN ({_in(chunk)})", chunk
                )
            }
            con.execute(f"DELETE FROM item_days WHERE day IN ({_in(chunk)})", chunk)
        con.executemany(
            "INSERT INTO item_days VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(d, key, *a) for (d, key), a in agg.items()],
        )
        _rollup(con, old | {key for _, key in agg})


def _rollup(con: sqlite3.Connection, keys) -> None:
    """Make the `items` rows of `keys` again from their day rows (inside the caller's
    transaction); an item no day holds goes."""
    keys = sorted(keys)
    for chunk in _chunks(keys):
        rows = con.execute(
            "SELECT key, day, n, secs, ts, url, title, host, site, category, maybe, video, "
            f"channel FROM item_days WHERE key IN ({_in(chunk)}) ORDER BY ts",
            chunk,
        ).fetchall()
        by: dict[str, list] = {}
        for key, day, n, secs, ts, url, title, host, site, cat, maybe, video, channel in rows:
            a = by.get(key)
            if a is None:
                by[key] = [
                    url,
                    title,
                    host,
                    site,
                    cat,
                    maybe,
                    video,
                    channel,
                    day,
                    day,
                    n,
                    secs,
                    ts,
                ]
                continue
            a[0], a[2], a[3], a[6], a[12] = url, host, site, video, ts
            a[1], a[7] = title or a[1], channel or a[7]
            a[4], a[5] = cat or a[4], max(a[5], maybe)
            a[8], a[9] = min(a[8], day), max(a[9], day)
            a[10], a[11] = a[10] + n, a[11] + secs
        con.execute(f"DELETE FROM items WHERE key IN ({_in(chunk)})", chunk)
        con.executemany(
            "INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(key, *a, embed_text(a[1], a[7], a[3], a[6])) for key, a in by.items()],
        )
    store.set_meta(con, "items_gen", os.urandom(8).hex())  # a reader's cache stamp (`_rows`)


def drop(con: sqlite3.Connection, pairs) -> int:
    """A forget's visits out of the items at once (inside the caller's transaction): the day
    rows of `pairs` [(day, key)] go and their items are rolled up from the rest (the days are
    made again on the next import). Day rows removed."""
    pairs = sorted(set(pairs))
    n = sum(
        con.execute("DELETE FROM item_days WHERE day = ? AND key = ?", p).rowcount for p in pairs
    )
    _rollup(con, {k for _, k in pairs})
    return n


def rebuild(con: sqlite3.Connection, settings, batch: int = 20000, pause: float = 0.0) -> int:
    """Every stored day's items, `batch` visits' days at a time (memory stays bounded), for a
    store made under another VERSION; for one made before items, only the days that hold none
    yet (a build made the others' since); then the version mark. Days done."""
    size = store.by_day(con)
    if store.get_meta(con, "items_version") is None:
        for (d,) in con.execute("SELECT DISTINCT day FROM item_days"):
            size.pop(d, None)
    todo, n, done = [[]], 0, 0
    for d in sorted(size, reverse=True):
        if todo[-1] and n + size[d] > batch:
            todo.append([])
            n = 0
        todo[-1].append(d)
        n += size[d]
    for b in todo:
        if b:
            put_days(con, b, store.items(con, set(b), settings)[0])
            done += len(b)
            if pause:
                time.sleep(pause)
    with con:
        con.execute("DELETE FROM item_days WHERE day NOT IN (SELECT DISTINCT day FROM visits)")
        _rollup(
            con,
            {
                k
                for (k,) in con.execute(
                    "SELECT key FROM items EXCEPT SELECT DISTINCT key FROM item_days"
                )
            },
        )
        store.set_meta(con, "items_version", VERSION)
    return done


def current(con: sqlite3.Connection) -> bool:
    """Whether the store's items were made under this VERSION (else `rebuild`)."""
    return store.get_meta(con, "items_version") == VERSION


# ---- vectors --------------------------------------------------------------------------------

_MEM: dict = {}  # vault root -> (the vector store's stamp, {key: (manifest, ...)}, stack)


def _want(dim: int, model: str = semantic.MODEL) -> dict:
    return {"model": model, "version": VERSION, "dim": dim}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _texts(vault: Vault) -> dict[str, str]:
    """{key: embed text} of every item, newest last seen first."""
    if not store.exists(vault):
        return {}
    with closing(store.connect(vault)) as con:
        return dict(con.execute("SELECT key, text FROM items ORDER BY last DESC, key"))


def update_vectors(
    vault: Vault, progress=None, budget: float | None = None, gate=None, embed=None
) -> dict:
    """Embed the items whose text is new or changed, newest first, GROUP between saves (a run
    stopped by `budget` seconds or `gate()` goes on next time), into the store of `embed`'s
    model (default: the one search uses, `semantic.embedder_at`); drop the rows of items that
    went. Counts only: {items, embedded, removed}, `left` when stopped. Raises VaultError
    `not_set_up` without the embedding model."""
    embed = embed if embed is not None else semantic.embedder_at(vault.root)
    if embed is None:
        raise VaultError("not_set_up", semantic.NOT_SET_UP)
    say = progress or (lambda s: None)
    dim = semantic._embed(embed, ["keepfold"]).shape[1]
    model = semantic.model_of(embed, dim)
    texts = _texts(vault)
    con = vecstore.connect(cachedir.at(vault.root, semantic.store_rel(CACHE, model)), vault=vault)
    with closing(con):
        vecstore.prepare(con, _want(dim, model))
        old = vecstore.manifests(con)
        gone = vecstore.delete(con, [k for k in old if k not in texts])
        todo = [k for k, t in texts.items() if old.get(k) != _hash(t)]
        say(f"visit search: {len(texts)} items, {len(todo)} to embed")
        t0, done = time.monotonic(), 0
        while done < len(todo):
            if done and (
                (budget is not None and time.monotonic() - t0 >= budget)
                or (gate is not None and not gate())
            ):
                break
            part = todo[done : done + GROUP]
            vecs = semantic.embed_all(embed, [texts[k] for k in part], BATCH)
            vecstore.put(
                con,
                {
                    k: (_hash(texts[k]), True, np.zeros(1, np.int32), v[None])
                    for k, v in zip(part, vecs, strict=True)
                },
            )
            done += len(part)
    left = len(todo) - done
    return {
        "items": len(texts),
        "embedded": done,
        "removed": gone,
        **({"left": left} if left else {}),
    }


def prune(vault: Vault) -> int:
    """Drop the vector rows of items that went or whose text changed from every model's store,
    with no model (a forget must not leave an item's vector behind). Rows dropped."""
    have = semantic.stores(vault.root, CACHE)
    if not have:
        return 0
    texts, n = _texts(vault), 0
    for p in have:
        with closing(vecstore.connect(p, vault=vault)) as con:
            n += vecstore.delete(
                con,
                [
                    k
                    for k, h in vecstore.manifests(con).items()
                    if k not in texts or _hash(texts[k]) != h
                ],
            )
    return n


def _vectors(
    vault: Vault, dim: int, model: str = semantic.MODEL
) -> tuple[dict[str, int], np.ndarray]:
    """({key: row}, float32 unit rows) as stored for `dim` by `model`; this process keeps
    them and reads only what other processes saved since."""
    none = ({}, np.zeros((0, dim), np.float32))
    p = cachedir.at(vault.root, semantic.store_rel(CACHE, model))
    if not p.is_file():
        return none
    key = semantic._mem_key(vault.root, model)
    st, cache, stack = _MEM.get(key, (None, {}, None))
    cache = dict(cache)
    try:
        with closing(vecstore.connect(p, create=False)) as con:
            if vecstore.get_meta(con, "settings") != _want(dim, model):
                return none
            st, moved = vecstore.sync(con, dim, st, cache, str)
    except sqlite3.DatabaseError as e:
        log.warning("visit vectors not read: %s", type(e).__name__)
        return none
    if moved or stack is None:
        ids, _, _, m = vecstore.stack(cache, dim)
        stack = ({k: n for n, k in enumerate(ids)}, m)
    _MEM[key] = (st, cache, stack)
    return stack


# ---- who may see an item --------------------------------------------------------------------


class _Judge:
    """`hidden(row)`: whether an item is shown only on the private side (True), on the visible
    side (False) or nowhere (None), under the browsing settings, the local model's verdicts and
    the site sides of now: `store._kept` (the deny and allow lists, a Don't-save category, a
    private domain), `build._apply` (the local model's verdict, kept local with none),
    `sites._sides` (a hidden or skipped category, the visible_to_claude switch) and
    `sites._shown` (a title the visible pages may show), as `chat._watched` decides a video."""

    def __init__(self, vault: Vault):
        from keepfold.browse import load_settings

        self.settings = load_settings()
        llm = sites.load_cache(vault)["llm"]
        self.side, _ = sites._sides(self.settings, llm, sites.lean_days(vault))
        self.verdicts = sites.load_verdicts(vault)
        self.shown = sites._shown(self.settings, self.verdicts)

    def hidden(self, row: dict, days) -> bool | None:
        from keepfold.browse import build

        s = self.settings
        r = (
            None,
            0.0,
            row["last"],
            row["url"],
            row["title"],
            row["host"],
            row["category"],
            row["maybe"],
            None,
            None,
            row["video"],
        )
        if (k := store._kept(r, s)) is None:
            return None
        it = build.Item(
            row["last"], datetime.fromtimestamp(row["ts"], UTC), 0.0, k, "", row["channel"]
        )
        if not (kept := build._apply([it], self.verdicts, s, True, Counter())):
            return None
        k = kept[0].k
        key = sites._key(row["site"], k.category, privacy.in_domains(k.host, s.private) or k.local)
        sides = [self.side(d, key) for d in (days() if sites._deep(s, key) else [row["last"]])]
        if not sides or any(h is None for h in sides):
            return None
        return bool(any(sides) or k.private or not self.shown(k.title, None))


# ---- searching them -------------------------------------------------------------------------

_ROWS: dict = {}  # vault root -> (store.version, [row dicts], [word sets])
_COLS = (
    "key",
    "url",
    "title",
    "host",
    "site",
    "category",
    "maybe",
    "video",
    "channel",
    "first",
    "last",
    "n",
    "secs",
    "ts",
    "text",
)


def words(text: str) -> set[str]:
    """`text`'s words in any script, as full-text search reads them (textnorm)."""
    return set(textnorm.WORD_RE.findall(textnorm.normalize_for_search(text or "").casefold()))


def _rows(vault: Vault, con) -> tuple[list[dict], list[set]]:
    """Every item and its words, kept by this process until a write changes "items_gen"."""
    stamp = store.get_meta(con, "items_gen")
    hit = _ROWS.get(vault.root)
    if hit is None or hit[0] != stamp:
        rows = [
            dict(zip(_COLS, r, strict=True))
            for r in con.execute(f"SELECT {', '.join(_COLS)} FROM items")
        ]
        hit = _ROWS[vault.root] = (stamp, rows, [words(r["text"]) for r in rows])
    return hit[1], hit[2]


def activity(text: str, reading=None) -> bool:
    """A question about the person's own watching or browsing: a watch word, a video noun, a
    named service or "visited"/"browsed"."""
    return bool(
        query._WATCHES.search(text or "")
        or _ACTIVITY.search(text or "")
        or (reading is not None and reading.sites)
    )


def recency(last: str, today: date) -> float:
    try:
        age = max(0, (today - date.fromisoformat(last)).days)
    except ValueError:
        return 0.0
    return math.exp(-math.log(2) * age / HALF_LIFE)


def _cite(vault: Vault, day: str, hidden: bool, viewer: str, switches: dict) -> str:
    """The day page a hit cites, as `chat._day_page`: the public one when the hit may show
    there, else the private one under the `private` switch; the would-be page when none is
    on disk."""
    pub = f"browse/browse-{day}.md"
    prv = f"{PRIVATE_BROWSE_DIR}/browse-private-{day}.md"
    if (
        not hidden
        and (viewer == "mcp" or switches.get("browsing"))
        and (vault.root / pub).is_file()
    ):
        return pub
    if viewer != "mcp" and switches.get("private") and (vault.root / prv).is_file():
        return prv
    return prv if hidden else pub


def _score(rows, *, toks, want, at, cosines, doms, fu, on, between, today) -> list[tuple]:
    """(-score, key, row index, cosine, keyword share) of every row the filters keep and a word
    or a cosine above the floor backs: the unsorted candidates of `search`."""
    scored = []
    for i, r in enumerate(rows):
        if on is not None and r["key"] not in on or doms is not None and r["site"] not in doms:
            continue
        kw = len(want & toks[i]) / len(want) if want else 0.0
        j = at.get(r["key"])
        cos = float(cosines[j]) if j is not None else 0.0
        if kw <= 0 and cos < fu.floor:
            continue
        rel = fu.w_cos * cos + fu.w_kw * kw
        score = (
            rel
            if between is not None
            else (1 - RECENCY) * rel + RECENCY * recency(r["last"], today)
        )
        scored.append((-score, r["key"], i, cos, kw))
    return scored


def _item(
    vault: Vault,
    r,
    *,
    key: str,
    day: str,
    h: bool,
    cos: float,
    kw: float,
    viewer: str,
    switches: dict,
) -> dict:
    """One visit passage of `search`: the row's text, visits and span, cited on `day`'s page."""
    line = r["text"]
    visits = f"{r['n']} visit{'s' * (r['n'] != 1)}"
    span = r["first"] if r["first"] == r["last"] else f"{r['first']} to {r['last']}"
    return {
        "path": _cite(vault, day, h, viewer, switches),
        "title": clean_title(r["title"], r["site"]) or name_of(r["site"]),
        "text": f"{line}\n{visits} · {span}",
        "kind": "visit",
        "day": day,
        "at": 0,
        "origin": "imported from your browsing",
        "key": f"visit:{key}",
        "site": name_of(r["site"]),
        "channel": render.plain(r["channel"], 80),
        "visits": r["n"],
        "first": r["first"],
        "last": r["last"],
        "_cos": cos,
        "_cover": kw,
        **({"private": True} if h else {}),
    }


def _question_vector(vault: Vault, text: str, meaning: bool):
    """(unit query vector or None, model name, embedder or None) when meaning search can run."""
    q, model, embed = None, semantic.MODEL, None
    if (
        meaning
        and (embed := semantic.embedder_at(vault.root)) is not None
        and (text or "").strip()
        and semantic.cosine_counts(text, embed)
    ):
        q = semantic._rows_unit(
            semantic.query_vector(embed, semantic.QUERY_PREFIX + text.strip())[None]
        )[0]
        model = semantic.model_of(embed, len(q))
    return q, model, embed


def _visible_picks(
    vault: Vault,
    con,
    scored: list[tuple],
    *,
    rows,
    on: dict | None,
    k: int,
    viewer: str,
    switches: dict,
) -> list[tuple]:
    """(key, row, day, hidden, cosine, keyword share) of the first `k` sorted candidates
    `viewer` may see: the privacy verdicts, the costly part of `search`."""
    judge, out = None, []
    for _, key, i, cos, kw in scored:
        if len(out) >= k:
            break
        r = rows[i]
        judge = judge or _Judge(vault)
        h = judge.hidden(
            r,
            lambda key=key: [
                d for (d,) in con.execute("SELECT day FROM item_days WHERE key = ?", (key,))
            ],
        )
        if h is None or not access.may_see(
            viewer, access.Audience.LOCAL if h else access.Audience.CLOUD, "browse", switches
        ):
            continue
        out.append((key, r, on[key] if on is not None else r["last"], h, cos, kw))
    return out


_PICKS: dict[tuple, list[tuple]] = {}  # search's inputs and the stores' state -> its picks
_PICKS_MAX = 64


def _stat(path) -> tuple:
    try:
        st = path.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:
        return (0, 0)


def _state(vault: Vault, embed) -> tuple:
    """What a search reads besides its arguments: the browsing store (items, verdicts, day
    counts: its file and WAL stamp), the settings, the local model's site cache, the item
    vector files and the embedder. A pick kept under an equal state is what a fresh one gives."""
    vec = cachedir.at(vault.root, CACHE).parent
    return (
        store.version(vault),
        repr(privacy.load_settings()),
        _stat(vault.root / sites.CACHE),
        tuple(sorted((f.name, *_stat(f)) for f in vec.glob("vectors-items*")))
        if vec.is_dir()
        else (),
        id(embed),
    )


def search(
    vault: Vault,
    text: str,
    k: int,
    *,
    viewer: str = "chat_local",
    switches: dict | None = None,
    between: tuple[str, str] | None = None,
    domains=None,
    today: date | None = None,
    meaning: bool = True,
) -> list[dict]:
    """Up to `k` visit items for `text`, best first, as passages (`ask._passages`' shape, kind
    "visit", `key` "visit:<item>", `private` when only the private side may show it), each
    one `viewer` may see now (`access.may_see`; `switches`, Chat's, for "chat_local"). Filters
    before the cut: `between` (first and last ISO day) keeps items visited in it and dates a
    hit by its last visit there; `domains` keeps those sites. Score: w_cos x cosine (with
    `meaning`, the embedding model, the item embedded and `semantic.cosine_counts`) + w_kw x
    the share of the question's words in the item's text, as semantic.fusion() weighs recall;
    an item with neither a word nor a cosine of semantic.min_cos() is noise. With no range,
    0.85 x that + RECENCY x exp(-ln2 x age / HALF_LIFE) by its last visit. Titles are
    untrusted page text: wrap them before a model reads them."""
    switches = switches or {}
    if (
        k <= 0
        or not store.exists(vault)
        or (viewer == "chat_local" and not (switches.get("browsing") or switches.get("private")))
    ):
        return []
    today = today or date.fromisoformat(local_day(datetime.now(UTC)))
    ck = (
        str(vault.root),
        text,
        k,
        viewer,
        tuple(sorted(switches.items())),
        between,
        tuple(sorted(domains)) if domains else None,
        today,
        meaning,
        _state(vault, semantic.embedder_at(vault.root) if meaning else None),
    )
    if (picks := _PICKS.get(ck)) is None:
        picks = _search_picks(
            vault,
            text,
            k,
            viewer=viewer,
            switches=switches,
            between=between,
            domains=domains,
            today=today,
            meaning=meaning,
        )
        if len(_PICKS) >= _PICKS_MAX:
            _PICKS.clear()
        _PICKS[ck] = picks
    return [
        _item(vault, r, key=key, day=day, h=h, cos=cos, kw=kw, viewer=viewer, switches=switches)
        for key, r, day, h, cos, kw in picks
    ]


def _search_picks(
    vault, text, k, *, viewer, switches, between, domains, today, meaning
) -> list[tuple]:
    want = {w for w in words(text) if not w.isdigit() and len(w) > 1} - _SKIP
    q, model, embed = _question_vector(vault, text, meaning)
    if not want and q is None:
        return []
    with closing(store.connect(vault)) as con:
        rows, toks = _rows(vault, con)
        on = None
        if between is not None:
            on = dict(
                con.execute(
                    "SELECT key, MAX(day) FROM item_days WHERE day BETWEEN ? AND ? GROUP BY key",
                    between,
                )
            )
        at, cosines = {}, None
        if q is not None:
            at, m = _vectors(vault, len(q), model)
            cosines = m @ q
        doms, fu = set(domains) if domains else None, semantic.fusion(embed)
        scored = _score(
            rows,
            toks=toks,
            want=want,
            at=at,
            cosines=cosines,
            doms=doms,
            fu=fu,
            on=on,
            between=between,
            today=today,
        )
        scored.sort()
        return _visible_picks(
            vault, con, scored, rows=rows, on=on, k=k, viewer=viewer, switches=switches
        )


def line(p: dict) -> str:
    """One hit as an MCP line: its text, never its URL."""
    return (
        f"- {p['title']}"
        + (f" — {p['channel']}" if p.get("channel") else "")
        + f" · {p['site']} · last {p['day']} · {p['visits']} visit"
        + ("s" if p["visits"] != 1 else "")
    )
