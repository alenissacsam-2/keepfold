"""Reading the store: the row map, bodies, folds, and the poll for other processes' commits."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from . import consts, lazy
from .consts import OPEN
from .lazy import LazyRow

log = logging.getLogger(__name__)


class _ReadsMixin:
    """Process-wide row maps and the read-time folds over them."""

    # ---- reading the store ------------------------------------------------------------

    def rows(self) -> Mapping[str, dict]:
        """id -> {kind, title, fields, body} of the open pages, one copy per process."""
        with self.lock:
            if self._rows is None:
                self._load_rows()
            assert self._rows is not None
            return self._rows

    def _row(self, id: str, kind: str, title, fields: dict | str, body: str) -> dict:
        """One open page's row for `rows()`: with its body, or a LazyRow without it (`fields`:
        the stored JSON text, which a LazyRow decodes on first use, or the decoded dict)."""
        if self._lazy:
            return LazyRow(self, id, kind, title, fields)
        return {"kind": kind, "title": title, "fields": fields, "body": body}

    def _load_rows(self) -> None:
        db = self.db
        rows, marks, rid = {}, {}, {}
        # above the threshold the load leaves the body column unread (it is most of the file)
        self._lazy = db.execute("SELECT count(*) FROM pages").fetchone()[0] > lazy.lazy_above()
        body_col = "''" if self._lazy else "body"
        for r in db.execute(f"SELECT id, state, kind, title, fields, {body_col}, rowid FROM pages"):
            rid[r[6]] = r[0]
            if r[1] == OPEN:
                rows[r[0]] = self._row(
                    r[0], r[2], r[3], r[4] if self._lazy else json.loads(r[4]), r[5]
                )
            else:
                marks[r[0]] = r[1]
        self._rows, self._marks, self._memos = rows, marks, {}
        self._bodies = (-1, {})
        self._p_id, self._p_stat, self._id_p = None, {}, {}  # built again by `files`
        self._seen = (
            int(self._meta("gen") or 0),
            self._meta("epoch") or "",
            db.execute("PRAGMA data_version").fetchone()[0],
        )
        self.gen = self._seen[0]
        self._rid = rid  # the load walked every row already

    def rowid_ids(self, fresh: bool = False) -> Mapping[int, str]:
        """rowid -> id of every page row (the rowid the search tables carry), one per process,
        updated in place by a write (`fresh`: read again, for a rowid the map lacks); read it,
        never change it."""
        with self.lock:
            self.rows()
            if fresh or self._rid is None:
                self._rid = dict(self.db.execute("SELECT rowid, id FROM pages"))
            return self._rid

    def is_lazy(self) -> bool:
        """Do the rows of `rows()` hold no body (more pages than `lazy_above`)?"""
        self.rows()
        return self._lazy

    def remember_bodies(self, rowids: list[int]) -> None:
        """Hold the text of these pages (a find's winners, at most BODY_MEMO_MAX and
        BODY_MEMO_BYTES) for `body`, until a write moves the generation. Only a lazy store reads
        bodies one by one; not inside a write transaction, whose rows may yet roll back."""
        with self.lock:
            if not self.is_lazy() or self._depth or not rowids:
                return
            marks = ",".join("?" * len(rowids[: consts.BODY_MEMO_MAX]))
            got, size = {}, 0
            for id, body in self.db.execute(
                f"SELECT id, body FROM pages WHERE rowid IN ({marks}) AND state = 0",
                tuple(rowids[: consts.BODY_MEMO_MAX]),
            ):
                size += len(body)
                if size > consts.BODY_MEMO_BYTES:
                    break
                got[id] = body
            self._bodies = (self.gen, got)

    def body(self, id: str) -> str:
        """The stored text of the open page `id` ("" when it is gone): what a LazyRow reads."""
        # a hit takes no lock: the scan thread holds it in steps of milliseconds, and a find's
        # origin tags would queue behind it (probed: 5-9 ms a hit). `_bodies` is replaced whole
        # and its dict never changes; a write transaction sets `_depth` and moves `gen`.
        gen, held = self._bodies
        if gen == self.gen and not self._depth and id in held:
            return held[id]
        with self.lock:
            r = self.db.execute(
                "SELECT body FROM pages WHERE id = ? AND state = 0", (id,)
            ).fetchone()
        return r[0] if r else ""

    def iter_bodies(self, kinds: Iterable[str] | None = None, titles: bool = False):
        """(id, body) of the open pages (of `kinds`; None: all) in rowid order, BATCH at a time,
        so a pass over every page holds one batch of text, never all of it. The lock is taken per
        batch, not across the pass: a page changed meanwhile is read as of its batch. `titles`:
        (id, title, body)."""
        kinds = tuple(kinds) if kinds is not None else None
        where = f" AND kind IN ({','.join('?' * len(kinds))})" if kinds else ""
        last = 0
        while kinds != () and (rows := self._body_batch(last, where, kinds or ())):
            yield from ((r[1], r[3], r[2]) if titles else (r[1], r[2]) for r in rows)
            last = rows[-1][0]

    def _body_batch(self, last: int, where: str, kinds: tuple) -> list:
        with self.lock:
            return self.db.execute(
                f"SELECT rowid, id, body, title FROM pages WHERE state = 0 AND rowid > ?{where} "
                "ORDER BY rowid LIMIT ?",
                (last, *kinds, consts.BATCH),
            ).fetchall()

    def markers(self) -> dict[str, int]:
        """id -> state of the private (1) and hidden-by-parent (2) pages (a copy)."""
        return dict(self.marked())

    def marked(self) -> Mapping[str, int]:
        """`markers`, the process-wide map itself: read it, never change it."""
        self.rows()
        return self._marks

    def files(self) -> tuple[Mapping[Path, str], Mapping[Path, tuple[int, int]]]:
        """(path -> id, path -> (mtime_ns, size)) of every page file, markers too: the maps
        `Index._ids` and `Index._stats` show, kept level with the store. Read, never change."""
        with self.lock:
            self.rows()
            if self._p_id is None:
                root = self.vault.root
                self._p_id, self._p_stat, self._id_p = {}, {}, {}
                for rel, id, mt, sz in self.db.execute("SELECT rel, id, mtime_ns, size FROM pages"):
                    path = root / rel
                    self._p_id[path], self._p_stat[path], self._id_p[id] = id, (mt, sz), path
            return self._p_id, self._p_stat

    def count(self, open_only: bool = True) -> int:
        """How many pages the file holds: the open ones, or every row (markers too)."""
        with self.lock:
            return self.db.execute(
                "SELECT count(*) FROM pages" + (" WHERE state = 0" if open_only else "")
            ).fetchone()[0]

    EXACT_MAX = 2_000  # pages: up to this many, `mentioning` returns every open page

    _FIELD_WS = re.compile(r"(?:\s|\\[nrt])+")  # a run of space, or JSON's escape of one

    @staticmethod
    def _field_needles(phrases: list[str]) -> re.Pattern:
        """A pattern that finds any of `phrases` in a row's `fields` JSON as `_field_text` makes
        it: each phrase whole (casefolded, one space between words, its first 60 characters), or
        for one with a quote, backslash or control character (JSON writes those another way) its
        longest word that has none. A needle that starts or ends in a word character must not
        touch another, as the caller's own pattern has it (id `page-1` is not in `page-12`). One
        regex trie, so a row costs a few microseconds however many phrases (a forget of 100
        pages sweeps ~900). A phrase with no needle at all makes every row a candidate."""
        # as forget's `_edge`: no edge on CJK, which has no spaces between words (a looser
        # needle than the caller's pattern is fine; a stricter one would lose a row)
        edge = re.compile(r"(?![\u3040-\u30ff\u3400-\u9fff])[\w-]")
        words: dict[str, str] = {}  # needle -> the lookahead its end needs ("" for none)
        for p in phrases:
            norm = " ".join(p.casefold().split())
            if not norm:
                return re.compile("")
            if not (norm.isprintable() and '"' not in norm and "\\" not in norm):
                ok = [w for w in norm.split() if '"' not in w and "\\" not in w and w.isprintable()]
                if not ok:
                    return re.compile("")
                norm = max(ok, key=len)
            cut = norm[:60]
            end = r"(?![\w-])" if len(cut) == len(norm) and edge.match(cut[-1]) else ""
            words[cut] = end if words.get(cut, end) == end else ""

        def trie(needles: dict[str, str]) -> str:
            root: dict = {}
            for w, end in needles.items():
                node = root
                for ch in w:
                    node = node.setdefault(ch, {})
                node[None] = end  # None: a needle ends here

            def rx(node: dict) -> str:
                alts = [re.escape(ch) + rx(sub) for ch, sub in node.items() if ch is not None]
                if None in node:
                    if not alts and not node[None]:
                        return ""
                    alts.append(node[None])  # one that ends here, whatever goes on past it
                return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"

            return rx(root)

        left = {w: e for w, e in words.items() if edge.match(w[0])}
        rest = {w: e for w, e in words.items() if w not in left}
        alts = ([r"(?<![\w-])" + trie(left)] if left else []) + ([trie(rest)] if rest else [])
        return re.compile("|".join(f"(?:{a})" for a in alts) or "(?!)")  # no phrase: no row

    @classmethod
    def _field_text(cls, fields: str) -> str:
        return cls._FIELD_WS.sub(" ", fields.casefold())

    def mentioning(self, phrases: Iterable[str], ids: Iterable[str]) -> list[tuple[str, str, str]]:
        """(rel, body, fields JSON) of the open pages that may mention one of `phrases` (each
        matched as a full-text phrase through the table's tokenizer) or link to one of `ids`: a
        superset the caller checks with its own pattern, which costs the full-text index and the
        graph instead of a read of every page (forget's "your pages that still mention it", per
        forget). Up to EXACT_MAX pages it returns them all. Above that the body, title, aliases,
        headings and summary come from the full-text index, and every front-matter field (any
        key) from a scan of the stored `fields` JSON for one word of each phrase (casefolded, as
        written): no page is parsed, and the rows read are `fields` only."""
        words, ids = list(phrases), list(ids)
        with self.lock:
            db = self.db
            cols = "rel, body, fields"
            if (
                db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
                <= self.EXACT_MAX
            ):
                return db.execute(f"SELECT {cols} FROM pages WHERE state = 0").fetchall()
            out: dict[str, tuple[str, str, str]] = {}
            needles = self._field_needles(words)
            hit = [
                rel
                for rel, fields in db.execute("SELECT rel, fields FROM pages WHERE state = 0")
                if needles.search(self._field_text(fields))
            ]
            for chunk in (hit[i : i + 400] for i in range(0, len(hit), 400)):
                for r in db.execute(
                    f"SELECT {cols} FROM pages WHERE rel IN ({','.join('?' * len(chunk))})", chunk
                ):
                    out[r[0]] = r
            if words:
                q = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
                try:
                    for r in db.execute(
                        f"SELECT {cols} FROM pages WHERE state = 0 AND rowid IN "
                        "(SELECT rowid FROM fts WHERE fts MATCH ?)",
                        (q,),
                    ):
                        out[r[0]] = r
                except sqlite3.OperationalError as e:  # a query FTS5 cannot parse: no hits
                    log.info("index store: mention query refused (%s)", type(e).__name__)
            for chunk in (ids[i : i + 400] for i in range(0, len(ids), 400)):
                for r in db.execute(
                    f"SELECT {cols} FROM pages WHERE state = 0 AND id IN (SELECT src FROM "
                    f"edges WHERE dst IN ({','.join('?' * len(chunk))}))",
                    chunk,
                ):
                    out[r[0]] = r
            return list(out.values())

    def _memo(self, name: str, make):
        """`make()` once per store generation (the gen of the last commit or poll)."""
        with self.lock:
            hit = self._memos.get(name)
            if hit is None or hit[0] != self.gen:
                hit = self._memos[name] = (self.gen, make())
            return hit[1]

    def folded(self, name: str, kind: str, parse) -> dict[str, Any]:
        """id -> `parse(title, body)` for the open pages of `kind` where it is not None: the
        read-time fold of one kind of page, kept per page. The first call reads every body of
        the kind (BATCH at a time, the lock free between batches); later ones read only the pages
        and drops since the generation the last call saw (`pages.gen`, `gone`), so a write costs
        one page's parse, not a walk over every body. A store rebuilt, or a view too far behind
        (`gone_floor`), reads everything again. `parse` must depend on the title and body only.
        The dict is shared: read it, never change it. Withheld pages are the caller's to drop."""
        with self.lock:
            self.rows()
            gen, epoch = self.gen, self._meta("epoch") or ""
            floor = int(self._meta("gone_floor") or 0)
            hit = self._folds.get(name)
            if hit is not None and hit[0] == gen and hit[1] == epoch:
                return hit[2]
            fresh = hit is None or hit[1] != epoch or hit[0] < floor
            seen, got = (0, {}) if fresh else (hit[0], dict(hit[2]))
            if not fresh:  # drops first: a page dropped and made again comes back below
                for (id,) in self.db.execute("SELECT id FROM gone WHERE gen > ?", (seen,)):
                    got.pop(id, None)
        if fresh:  # every open page of the kind, in rowid order, as of `gen` or later
            for id, title, body in self.iter_bodies((kind,), titles=True):
                if (v := parse(title, body)) is not None:
                    got[id] = v
        else:  # the pages written since: a page that is gone, private or of another kind drops
            last = seen
            while True:  # one batch a lock hold; gens are unique, so `gen > last` loses none
                with self.lock:
                    if self._db is None:
                        return got
                    rows = self.db.execute(
                        "SELECT gen, id, state, kind, title, CASE WHEN state = 0 AND kind = ?1 "
                        "THEN body END FROM pages WHERE gen > ?2 ORDER BY gen LIMIT ?3",
                        (kind, last, consts.BATCH),
                    ).fetchall()
                for _, id, state, k, title, body in rows:
                    if state == OPEN and k == kind and (v := parse(title, body)) is not None:
                        got[id] = v
                    else:
                        got.pop(id, None)
                if len(rows) < consts.BATCH:
                    break
                last = rows[-1][0]
        with self.lock:  # as of `gen`: a write after it has a higher gen, read at the next call
            self._folds[name] = (gen, epoch, got)
        return got

    def flagged(self) -> frozenset[str]:
        """Ids of the domains, areas and concepts with their own `private: true`."""
        self.rows()
        return self._memo(
            "flagged",
            lambda: frozenset(
                i for (i,) in self.db.execute("SELECT id FROM pages WHERE flags <> 0 AND flags & 1")
            ),
        )

    def playbook_scopes(self) -> dict[str, object]:
        """id -> its own `scope:` (None: all) for every playbook page, marker or not."""
        self.rows()
        return dict(
            self._memo(
                "pscopes",
                lambda: {
                    i: json.loads(s)
                    for i, s in self.db.execute(
                        "SELECT id, pscope FROM pages WHERE pscope IS NOT NULL"
                    )
                },
            )
        )

    def poll(self) -> set[str]:
        """Take in what other processes committed since the last call or load (changed ids),
        found by `PRAGMA data_version`, which moves only for another connection's commits."""
        with self.lock:
            if self._rows is None:
                return set()
            dv = self.db.execute("PRAGMA data_version").fetchone()[0]
            if dv == self._seen[2]:
                return set()
            gen, epoch = int(self._meta("gen") or 0), self._meta("epoch") or ""
            seen = self._seen[0]
            if epoch != self._seen[1] or seen < int(self._meta("gone_floor") or 0):
                old = set(self._rows) | set(self._marks)  # rebuilt elsewhere, or too far behind
                self._rows = None
                self._load_rows()
                assert self._rows is not None
                return old | set(self._rows) | set(self._marks)
            changed: set[str] = set()
            for (id,) in self.db.execute("SELECT id FROM gone WHERE gen > ?", (seen,)):
                changed.add(id)
                self._rows.pop(id, None)
                self._marks.pop(id, None)
                self._rid = None  # a tombstone does not carry the rowid
                if self._p_id is not None and (path := self._id_p.pop(id, None)) is not None:
                    self._p_id.pop(path, None)
                    self._p_stat.pop(path, None)
            body_col = "''" if self._lazy else "body"
            for r in self.db.execute(
                f"SELECT id, state, kind, title, fields, {body_col}, rel, "
                "mtime_ns, size, rowid FROM pages WHERE gen > ?",
                (seen,),
            ):
                changed.add(r[0])
                if self._rid is not None:
                    self._rid[r[9]] = r[0]
                if r[1] == OPEN:
                    self._rows[r[0]] = self._row(
                        r[0], r[2], r[3], r[4] if self._lazy else json.loads(r[4]), r[5]
                    )
                    self._marks.pop(r[0], None)
                else:
                    self._rows.pop(r[0], None)
                    self._marks[r[0]] = r[1]
                if self._p_id is not None:
                    self._set_file(r[6], r[0], r[7], r[8])
            self._seen, self.gen = (gen, epoch, dv), gen
            return changed
