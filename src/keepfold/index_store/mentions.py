"""`IndexStore.mentioning`: the pages that may name a phrase or link to an id (forget's sweep)."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable

from . import needles
from .host import ConnectionHost

log = logging.getLogger(__name__)

CHUNK = 400  # ids bound in one `IN (...)`
_COLS = "rel, body, fields"


def _chunks(items: list):
    return (items[i : i + CHUNK] for i in range(0, len(items), CHUNK))


class _MentionsMixin(ConnectionHost):
    """Candidates for forget: a superset of the pages that mention a phrase or link an id."""

    EXACT_MAX = 2_000  # pages: up to this many, `mentioning` returns every open page
    _field_needles = staticmethod(needles.field_needles)
    _field_text = staticmethod(needles.field_text)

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
            count = self.db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
            if count <= self.EXACT_MAX:
                return self.db.execute(f"SELECT {_COLS} FROM pages WHERE state = 0").fetchall()
            out = self._mentioned_in_fields(words)
            if words:
                out.update(self._mentioned_in_text(words))
            out.update(self._linking_to(ids))
            return list(out.values())

    def _mentioned_in_fields(self, words: list[str]) -> dict[str, tuple]:
        """rel -> row of the pages whose `fields` JSON holds a needle of `words`."""
        db, needles_found, fold = self.db, self._field_needles(words).search, self._field_text
        hit = [
            rel
            for rel, fields in db.execute("SELECT rel, fields FROM pages WHERE state = 0")
            if needles_found(fold(fields))
        ]
        out = {}
        for chunk in _chunks(hit):
            for r in db.execute(
                f"SELECT {_COLS} FROM pages WHERE rel IN ({','.join('?' * len(chunk))})", chunk
            ):
                out[r[0]] = r
        return out

    def _mentioned_in_text(self, words: list[str]) -> dict[str, tuple]:
        """rel -> row of the pages the full-text index finds a phrase of `words` in."""
        query = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        out = {}
        try:
            for r in self.db.execute(
                f"SELECT {_COLS} FROM pages WHERE state = 0 AND rowid IN "
                "(SELECT rowid FROM fts WHERE fts MATCH ?)",
                (query,),
            ):
                out[r[0]] = r
        except sqlite3.OperationalError as e:  # a query FTS5 cannot parse: no hits
            log.info("index store: mention query refused (%s)", type(e).__name__)
        return out

    def _linking_to(self, ids: list[str]) -> dict[str, tuple]:
        """rel -> row of the open pages with an edge to one of `ids`."""
        out = {}
        for chunk in _chunks(ids):
            for r in self.db.execute(
                f"SELECT {_COLS} FROM pages WHERE state = 0 AND id IN (SELECT src FROM "
                f"edges WHERE dst IN ({','.join('?' * len(chunk))}))",
                chunk,
            ):
                out[r[0]] = r
        return out
