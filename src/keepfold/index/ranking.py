"""Ranked matches: BM25 windows, hot postings, snippets cut for the winners."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Mapping
from typing import Any

from keepfold import hot
from keepfold._lazynp import lazy_np
from keepfold.index_cols import FTS_TOKENIZE
from keepfold.index_store import _FTS_COLS, _VIEW_COLS

from . import consts
from .consts import (
    BM25,
    SNIP,
)
from .host import ViewHost
from .scaled_hits import ScaledHits

log = logging.getLogger(__name__)
np: Any = lazy_np(globals())


class _RankingMixin(ViewHost):
    """The FTS5 reads that rank pages, with the withheld ones filtered out."""

    def fts_top(self, match: str, limit: int) -> list[str]:
        """The ids of the best `limit` pages this view shows for the FTS5 expression `match`, by
        the weighted BM25 that `semantic` ranks with, ties in no set order."""
        if limit > 0 and (win := self._hot_win(match, int(limit), after=True)) is not None:
            return [i for _, i in win]
        return [
            i
            for i, _ in self._by_rowid(
                f"SELECT rowid, {BM25} AS s FROM fts WHERE fts MATCH ? ORDER BY s LIMIT "
                f"{int(limit)}",
                match,
            )
        ]

    # ---- the hot postings (keepfold.hot): exact BM25 from stored postings, else FTS5 ------------

    def hot_scores(self, words: list[tuple[str, bool]], mode: str):
        """(rowids, BM25 scores) of the pages `words` ((word, prefix), joined by "and" / "or")
        match, from the store's hot postings: FTS5's own scores, bit for bit, as numpy arrays. None
        when FTS5 must answer: no word of them is hot yet, a count the entries cannot give exactly,
        or an error (logged once). Withheld pages are in the result: they count in the IDF and
        the caller drops them after scoring."""
        try:
            return self._store.hot.scores(words, mode)
        except hot.Inexact:  # a count FTS5 does not reproduce here: its own answer
            return None
        except Exception as e:  # noqa: BLE001  (any failure: FTS5 answers, as it always did)
            hot.errors.append(type(e).__name__)
            if len(hot.errors) == 1:
                log.warning("hot postings off for a query (%s)", type(e).__name__)
            return None

    def _hot_all(self, match: str):
        if (p := hot.parse(match)) is None or not self._ok():
            return None
        return self.hot_scores(p[1], p[0])

    def _rowid_ids(self, rows: list[int]) -> Mapping[int, str]:
        """The store's rowid map, read again once if a rowid of `rows` is not in it."""
        ids = self._store.rowid_ids()
        return ids if all(r in ids for r in rows) else self._store.rowid_ids(fresh=True)

    def _hot_win(self, match: str, limit: int, after: bool = False) -> list[tuple[int, str]] | None:
        """`_win`'s answer for a plain AND / OR of words, from the hot postings; None: take FTS5.
        The best `limit` by (score, id), withheld pages dropped before the cut, or (`after`) from
        the cut like `fts_top`. A tie wider than TIE_WIDE takes FTS5's own handling."""
        self._fresh()
        got = self._hot_all(match)
        if got is None:
            return None
        rows, sc = got
        n, take, held = len(sc), limit + consts.TIE_SPARE, self._withheld
        if not n:
            return []
        while True:
            if take < n:
                cand = np.flatnonzero(sc <= np.partition(sc, take - 1)[take - 1])
            else:
                cand = np.arange(n)
            if len(cand) > consts.TIE_WIDE:
                return None
            rl, sl = rows[cand].tolist(), sc[cand].tolist()
            ids = self._rowid_ids(rl)
            ranked = sorted((s, ids[r], r) for r, s in zip(rl, sl, strict=True) if r in ids)
            if after:
                return [(r, i) for _, i, r in ranked[:limit] if i not in held]
            ranked = [x for x in ranked if x[1] not in held]
            if len(ranked) >= limit or take >= n:
                return [(r, i) for _, i, r in ranked[:limit]]
            take *= 4

    def _win(
        self, where: str, args: tuple, limit: int, score: str = "bm25(fts)"
    ) -> list[tuple[int, str]]:
        """(rowid, id) of the best `limit` pages for `where`, by `score`, then id. The SQL ranks
        rowids only: it reads no page text (a broad query matches thousands of pages), and `, id`
        would make SQLite read every match's id from the content view (50k pages: twice the
        time), so ids come from the store's rowid map, with a few rows to spare to break a tie
        here. A tie that runs past the spare rows takes `_tied`."""
        base = f"SELECT rowid, {score} FROM fts WHERE {where}{{nw}} ORDER BY {score}"
        with self._store.lock:
            rows = self._q(base + " LIMIT ?", (*args, limit + consts.TIE_SPARE), "fts.id")
            if len(rows) > limit:
                edge = rows[limit - 1][1]
                if rows[-1][1] == edge:
                    return self._tied(where, args, limit, score)
                rows = [r for r in rows if r[1] <= edge]
            ids = self._ids_of(rows)
            ranked = sorted((s, ids[r], r) for r, s in rows if r in ids)
        return [(r, i) for _, i, r in ranked[:limit]]

    def _tied(self, where: str, args: tuple, limit: int, score: str) -> list[tuple[int, str]]:
        """`_win` when a tie runs past its spare rows: rank up to TIE_WIDE matches' rowids and
        break the tie here by id. A tie wider than TIE_WIDE, or cut by withheld pages, takes the
        exact query."""
        with self._store.lock:
            fetched = self._store.db.execute(
                f"SELECT rowid, {score} FROM fts WHERE {where} ORDER BY {score} LIMIT ?",
                (*args, consts.TIE_WIDE),
            ).fetchall()
            ids, held = self._ids_of(fetched), self._withheld
            ranked = (
                sorted(
                    ((s, ids.get(r), r) for r, s in fetched if ids.get(r) not in held),
                    key=lambda x: x[:2],
                )
                if all(r in ids for r, _ in fetched)
                else []
            )
            win = ranked[:limit]
            # complete: every match was read, or the winners score below the last one read
            if len(win) == limit and (
                len(fetched) < consts.TIE_WIDE or win[-1][0] < fetched[-1][1]
            ):
                return [(r, i) for _, i, r in win]
            rows = self._q(
                f"SELECT rowid, {score} FROM fts WHERE {where}{{nw}} ORDER BY {score}, id LIMIT ?",
                (*args, limit),
                "fts.id",
            )
            ids = self._ids_of(rows)
            return [(r, ids[r]) for r, _ in rows if r in ids]

    def _cut(self, rowids: list[int], match: str, snippets: bool = True) -> dict[int, tuple]:
        """{rowid: (id, kind, title, snippet)} of these pages. The snippet is `SNIP` as `fts`
        cuts it, from an in-memory FTS5 table (same columns and tokenizer, never the store's own
        copy) that holds just these rows: SQLite then cuts a snippet per winner, not per match.
        `snippets=False`: an empty snippet. A rowid that is gone, or (with snippets)
        no longer a match, is left out."""
        if not rowids:
            return {}
        marks = ",".join("?" * len(rowids))
        with self._store.lock:
            rows = self._store.db.execute(
                f"SELECT {', '.join(_VIEW_COLS)} FROM fts_v WHERE rowid IN ({marks})", tuple(rowids)
            ).fetchall()
            self._store.remember_bodies(rowids)  # the origin tags that follow read them again
        base = {r[0]: (r[1], r[2], r[3], "") for r in rows}
        if not snippets or not rows:
            return base
        out = {}
        with self._snippet_lock:
            if self._snippet_db is None:
                self._snippet_db = sqlite3.connect(":memory:", check_same_thread=False)
                cols = ", ".join(
                    c + (" UNINDEXED" if c in ("id", "kind") else "") for c in _FTS_COLS
                )
                self._snippet_db.execute(
                    f'CREATE VIRTUAL TABLE fts USING fts5({cols}, tokenize="{FTS_TOKENIZE}")'
                )
            db = self._snippet_db
            db.execute("DELETE FROM fts")
            db.executemany(
                f"INSERT INTO fts({', '.join(_VIEW_COLS)}) VALUES "
                f"({', '.join('?' * len(_VIEW_COLS))})",
                rows,
            )
            for r, snip in db.execute(f"SELECT rowid, {SNIP} FROM fts WHERE fts MATCH ?", (match,)):
                out[r] = (*base[r][:3], snip)
        return out

    def fts_ids(self, match: str) -> list[str]:
        """Ids of the pages this view shows that `match` finds in the full-text index, in rowid
        order. A hot word's pages come from its postings: FTS5 walks every one of them."""
        self._fresh()
        if (got := self._hot_all(match)) is not None:
            rl = np.sort(got[0]).tolist()
            ids, held = self._rowid_ids(rl), self._withheld
            return [i for r in rl if (i := ids.get(r)) is not None and i not in held]
        return [i for i, _ in self._by_rowid("SELECT rowid, 0 FROM fts WHERE fts MATCH ?", match)]

    def fts_any(self, match: str) -> bool:
        """Does `match` find at least one page this view shows?"""
        self._fresh()
        return bool(self._q("SELECT 1 FROM fts WHERE fts MATCH ?{nw} LIMIT 1", (match,), "fts.id"))

    def fts_scores(self, match: str) -> list[tuple[str, float]]:
        """(id, BM25) of the pages this view shows that `match` finds."""
        self._fresh()
        if (got := self._hot_all(match)) is not None:
            rows, sc = got
            rl = rows.tolist()
            ids, held = self._rowid_ids(rl), self._withheld
            return [
                (i, s)
                for r, s in zip(rl, sc.tolist(), strict=True)
                if (i := ids.get(r)) is not None and i not in held
            ]
        return self._by_rowid(f"SELECT rowid, {BM25} FROM fts WHERE fts MATCH ?", match)

    def scaled_hits(self, match: str) -> ScaledHits | None:
        """`fts_scores(match)` scaled to the best hit, as `ScaledHits`, when the hot postings
        answer it; None: take `fts_scores`. Reads like the dict it replaces."""
        self._fresh()
        if (got := self._hot_all(match)) is None:
            return None
        return ScaledHits(
            got[0],
            got[1],
            self._rowid_ids,
            lambda: self.memo(
                "rowid_of_id", lambda: {i: r for r, i in self._store.rowid_ids().items()}
            ),
            self._withheld,
        )

    def _by_rowid(self, sql: str, match: str) -> list[tuple[str, Any]]:
        """(id, 2nd column) of the pages this view shows among the `fts` rows that `sql` (a rowid
        and one more column) finds. Reading `fts.id` goes through the content view to each
        page's text (a broad query matches thousands of pages: 4 times the time), so the ids
        come from the store's rowid map."""
        self._fresh()
        with self._store.lock:
            rows = self._store.db.execute(sql, (match,)).fetchall()
            ids, held = self._ids_of(rows), self._withheld
        get = ids.get
        if not held:
            return [(i, x) for r, x in rows if (i := get(r)) is not None]
        return [(i, x) for r, x in rows if (i := get(r)) is not None and i not in held]

    def _ids_of(self, rows: list) -> Mapping[int, str]:
        """The store's rowid map, read again once if a rowid of `rows` is not in it."""
        ids = self._store.rowid_ids()
        return ids if ids.keys() >= {r[0] for r in rows} else self._store.rowid_ids(fresh=True)

    def fts_best(self, match: str, limit: int) -> list[str]:
        """The best `limit` ids for `match`, by rank then id."""
        self._fresh()
        return (
            [i for _, i in self._win("fts MATCH ?", (match,), limit, "rank")] if limit > 0 else []
        )

    def df_histogram(self) -> list[tuple[int, int]]:
        """[(doc count, how many terms have it)] over the whole shared index, df ascending, from
        fts5vocab (withheld pages are not taken off: E-RARE's decile rule is this rough)."""
        self._fresh()
        with self._store.lock:
            db = self._store.db
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, fts, row)"
            )
            return db.execute(
                "SELECT doc, count(*) FROM temp.vocab GROUP BY doc ORDER BY doc"
            ).fetchall()

    def vocab(self, terms) -> tuple[int, dict[str, int]]:
        """(the pages this view shows, {term: how many of them hold it}) for the index terms in
        `terms`: X-ray's word counts. The shared index counts every page, so the withheld ones
        are taken off: their share is what `MATCH` finds among them."""
        self._fresh()
        terms = sorted(set(terms))
        with self._store.lock:
            db = self._store.db
            n = db.execute("SELECT count(*) FROM fts_docsize").fetchone()[0]
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, fts, row)"
            )
            df = dict(
                db.execute(
                    "SELECT term, doc FROM temp.vocab WHERE term IN (SELECT value "
                    "FROM json_each(?))",
                    (json.dumps(terms),),
                )
            )
            if self._withheld:
                self._not_withheld("")  # builds the temp table
                held = f"IN (SELECT id FROM temp.{self._withheld_table})"
                n -= db.execute(
                    f"SELECT count(*) FROM pages WHERE state = 0 AND id {held}"
                ).fetchone()[0]
                for t in df:
                    df[t] -= db.execute(
                        f"SELECT count(*) FROM fts WHERE fts MATCH ? AND fts.id {held}", (f'"{t}"',)
                    ).fetchone()[0]
        return n, df
