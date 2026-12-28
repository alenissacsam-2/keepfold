"""`find` and its neighbours: FTS hits, state lists, problems, title matches."""

from __future__ import annotations

import datetime as dt
import itertools
from types import SimpleNamespace

from keepfold import seams
from keepfold.levels import GLYPH
from keepfold.textnorm import WORD_RE
from keepfold.vault import VaultError

from . import consts
from .consts import (
    BM25,
    NOTE_KINDS,
    SNIP,
    STATE_KINDS,
)
from .fts_match import fts_query
from .host import FindHost
from .reading import _one_line, _preview, _shown


class _FindMixin(FindHost):
    """Searches that return hits."""

    # ---- states -----------------------------------------------------------

    def _state(self, id: str) -> str:
        return getattr(self.states.get(id), "state", None) or "not_started"

    def _hit(self, id: str, kind: str, title: str, snippet: str, query: str = "") -> dict:
        """One hit as a tool returns it: kind, title, summary, state and a one-line snippet."""
        state = self._state(id) if kind == "concept" else None
        summary = self._notes[id]["fields"].get("summary")
        snippet = _shown(snippet, summary, query)
        return {
            "id": id,
            "kind": kind,
            "title": title,
            **({"summary": _one_line(str(summary))} if summary else {}),
            "state": state,
            "glyph": GLYPH.get(state, ""),
            "snippet": _one_line(snippet),
        }

    def _state_ids(self, kind: str) -> list[str]:
        """Ids of the concepts in state `kind` (due: by next due day; weak; ready)."""
        concepts = [
            r[0]
            for r in self._q(
                "SELECT id FROM nodes WHERE kind = 'concept'{nw} ORDER BY id", (), "id"
            )
        ]
        from keepfold import (
            planner,  # lazy: planner imports catalog, which imports this module
        )

        if kind == "due":
            from keepfold.events import local_day

            day = self.day or local_day(dt.datetime.now(dt.UTC))
            due = [c for c in concepts if planner.is_due(self.states.get(c), day)]
            nd = {c: getattr(self.states.get(c), "next_due", None) for c in due}
            return sorted(due, key=lambda c: (nd[c] is None, str(nd[c] or "")))
        if kind == "weak":
            return [
                c
                for c in concepts
                if self._state(c) == "learning"
                or getattr(self.states.get(c), "open_mistakes", None)
            ]

        def requires(c):
            return SimpleNamespace(requires=self._edge_dsts(c, "requires"))

        return [c for c in concepts if planner.is_ready(self._state(c), requires(c), self.states)]

    # ---- find -------------------------------------------------------------

    def find(
        self,
        query: str = "",
        kind: str | None = None,
        limit: int = consts.MAX_HITS,
        any_word: bool = False,
        keep=None,
        *,
        syntax: bool = False,
        snippets: bool = True,
    ) -> list[dict]:
        """FTS hits, or a state list; `keep(id)` (a date or source filter) is applied before
        the limit. `snippets=False` leaves each FTS hit's snippet empty (the SQL then cuts none,
        which is most of its cost over many matches): `snippets_for` fills the winners in. A
        state list keeps its snippets."""
        if not seams.allowed(self.vault.root, "read"):  # at each use: an Index may be shared
            return []
        if kind is not None and kind not in NOTE_KINDS + STATE_KINDS:
            raise VaultError(
                "invalid_argument", f"kind must be one of {', '.join(NOTE_KINDS + STATE_KINDS)}."
            )
        try:
            limit = max(1, min(consts.MAX_HITS, int(limit)))
        except TypeError, ValueError:
            limit = consts.MAX_HITS
        self._fresh()
        match = fts_query(query, any_word, syntax)
        if kind in STATE_KINDS:
            return self._find_states(kind, match, query, keep, limit)
        if not match:
            return []
        win = self._find_window(match, kind, keep, limit)
        cut = self._cut([r for r, _ in win], match, snippets)
        return [self._hit(*cut[r], query) for r, _ in win if r in cut]

    def _find_states(self, kind: str, match: str, query: str, keep, limit: int) -> list[dict]:
        """The concepts in state `kind` (due, weak, ready), narrowed to the query's matches when
        it has any, with a snippet from the match or the start of the page."""
        ids = self._state_ids(kind)
        if match:
            ranked = {
                r[0]: r[1]
                for r in self._q(
                    f"SELECT id, {SNIP} FROM fts WHERE fts MATCH ? AND kind = 'concept'{{nw}}",
                    (match,),
                    "fts.id",
                )
            }
            ids = [i for i in ids if i in ranked]
        ids = [i for i in ids if keep is None or keep(i)]
        hits = []
        for i in ids[:limit]:
            n = self._notes[i]
            snippet = ranked[i] if match else _preview(n["body"])
            hits.append(self._hit(i, n["kind"], n["title"], snippet, query))
        return hits

    def _find_window(self, match: str, kind: str | None, keep, limit: int) -> list[tuple[int, str]]:
        """(rowid, id) of the best `limit` pages for `match`, after `keep`."""
        where = "fts MATCH ?" + (" AND kind = ?" if kind else "")
        args = (match, kind) if kind else (match,)
        if keep is None:
            win = self._hot_win(match, limit) if kind is None else None
            return win if win is not None else self._win(where, args, limit, BM25)
        # every match, by score then id (the ids from the rowid map, not the SQL)
        with self._store.lock:
            rows = self._q(
                f"SELECT rowid, {BM25} FROM fts WHERE {where}{{nw}} ORDER BY {BM25}",
                args,
                "fts.id",
            )
            ids = self._ids_of(rows)
        ranked = sorted((s, ids[r], r) for r, s in rows if r in ids)
        return list(itertools.islice(((r, i) for _, i, r in ranked if keep(i)), limit))

    def snippets_for(
        self, ids: list[str], query: str, any_word: bool = False, syntax: bool = False
    ) -> dict[str, str]:
        """{id: the snippet `find` shows} for these hits of the same query (they came from
        `find(..., snippets=False)`): one SQL cut per id, by row, not per match. An id that is
        gone, withheld or no longer a match is left out."""
        match = fts_query(query, any_word, syntax)
        if not (ids and match and seams.allowed(self.vault.root, "read")):
            return {}
        # no `_fresh`: the ids come from a find that just ran. By rowid, because a join on
        # `p.id` makes SQLite cut a snippet from every match; `rowid IN` seeks each row.
        marks = ",".join("?" * len(ids))
        rowid = dict(
            self._q(f"SELECT rowid, id FROM pages WHERE id IN ({marks}){{nw}}", tuple(ids), "id")
        )
        if not rowid:
            return {}
        out = {}
        for id, _, _, snip in self._cut(list(rowid), match).values():
            n = self._notes.get(id)
            if n is not None:
                out[id] = _one_line(_shown(snip, n["fields"].get("summary"), query))
        return out

    def problems(
        self, query: str = "", limit: int = consts.MAX_HITS, syntax: bool = False
    ) -> list[dict]:
        """Problems, todo first, then attempted, then solved. A query keeps the problems whose
        own text matches or that link a concept (`concepts:`) whose title or id matches."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        ids = [i for i, n in self._notes.items() if n["kind"] == "problem"]
        if match := fts_query(query, syntax=syntax):
            hit = {
                r[0]
                for r in self._q(
                    "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'problem'{nw}",
                    (match,),
                    "fts.id",
                )
            }
            hit |= {
                r[0]
                for r in self._q(  # concepts by title, not body
                    "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'concept'{nw}",
                    (f"{{title aliases}} : ({match})",),
                    "fts.id",
                )
            }
            words = [w.lower() for w in WORD_RE.findall(query)]
            ids = [
                i
                for i in ids
                if i in hit
                or any(
                    t in hit or all(w in t for w in words) for t in self._edge_dsts(i, "concepts")
                )
            ]
        rank = {"todo": 0, "attempted": 1, "solved": 2}
        ids.sort(key=lambda i: (rank.get(self._notes[i]["fields"].get("status"), 1), i))
        return [
            {
                **self._hit(i, "problem", self._notes[i]["title"], ""),
                "status": self._notes[i]["fields"].get("status"),
            }
            for i in ids[:limit]
        ]

    def title_matches(self, title: str, kind: str | None, limit: int = 3) -> list[str]:
        """Ids of `kind` (None: any kind) whose title or aliases hold every word of `title`
        (prefix, any case; a Han or Thai-script word by its bigrams in `hnames`); bodies are
        not searched, so a note that merely mentions the words is no match."""
        # han_terms name {hnames hbody}; here the outer filter alone picks the columns
        match = fts_query(title).replace("{hnames hbody} : ", "")
        if not match or not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        return [
            i
            for _, i in self._win(
                "fts MATCH ?" + (" AND kind = ?" if kind else ""),
                (f"{{title aliases hnames}} : ({match})", *([kind] if kind else [])),
                limit,
                BM25,
            )
        ]

    def related(self, query: str, limit: int = 5) -> list[dict]:
        """FTS hits on `query`, then one graph hop around the top three; any kind, no private."""
        hits = self.find(query, None, consts.MAX_HITS)
        seen = {h["id"] for h in hits}
        for h in hits[:3]:
            for i in self._others(h["id"]):
                if i not in seen and i in self._notes:
                    seen.add(i)
                    n = self._notes[i]
                    hits.append(self._hit(i, n["kind"], n["title"], ""))
        return hits[:limit]
