"""keepfold_find: keyword search, listings, loops, problems and the timeline of the days
around one page. Mixin of `ReadTools`."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from keepfold import (
    anchor,
    claims,
    loops,
    origin,
    xray,
)
from keepfold.index import (
    MAX_HITS,
    _wrap,
)
from keepfold.tools.framing import (
    _find_out,
    _hit_ids,
)
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    TIMELINE_DAYS,
    TIMELINE_KINDS,
    TIMELINE_MAX,
)
from keepfold.tools.read import filters
from keepfold.vault import VaultError, invalid

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


# kinds that list the concepts by their state, not by words
LISTED_BY_STATE = ("due", "ready", "weak")
# what an empty find tells the app to try, by how it searched
_LOOSEN = {
    "where filter": "Loosen the where filter.",
    "kind listing": "No page of that kind; if the user says it is new, keepfold_add it.",
    "keyword": "Try other words or keepfold_recall (by meaning); if the user says it is new, "
    "keepfold_add it.",
}


class _Found(NamedTuple):
    """What a find searched: the question's parsed words (None: none), the filter it used, the
    hits, and whether an outside hit gets the user's own statement above it."""

    q: Any
    keep: Any
    hits: list[dict]
    anchoring: bool


def _shift(day: str, days: int) -> str:
    """The day `days` after `day` (before, if negative), as YYYY-MM-DD."""
    return (datetime.fromisoformat(day) + timedelta(days=days)).date().isoformat()


def _timeline_window(day: str, since: str | None, until: str | None) -> tuple[str, str]:
    """The (lo, hi) days a timeline covers: the anchor's day ±TIMELINE_DAYS, a bound each that
    since/until override. One bound alone also stretches the other to a window's width."""
    lo, hi = since or _shift(day, -TIMELINE_DAYS), until or _shift(day, TIMELINE_DAYS)
    if since and not until:
        hi = max(hi, _shift(since, 2 * TIMELINE_DAYS))
    if until and not since:
        lo = min(lo, _shift(until, -2 * TIMELINE_DAYS))
    return lo, hi


class FindTools(ToolHost):
    """keepfold_find and the search it runs."""

    def keepfold_find(
        self,
        query: str = "",
        kind: Literal[
            "concept",
            "area",
            "domain",
            "mistake",
            "problem",
            "assessment",
            "application",
            "resource",
            "note",
            "project",
            "decision",
            "journal",
            "loop",
            "track",
            "skill",
            "due",
            "ready",
            "weak",
            "resurface",
            "timeline",
        ]
        | None = None,
        limit: int | None = None,
        since: str | None = None,
        until: str | None = None,
        source: str | None = None,
        where: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Search the vault by keyword, or list pages by `kind` (a state such as due or weak,
        loops, problems, a timeline); `since`, `until`, `source` and `where` filter the pages."""
        out = self._find(query, kind, limit, since, until, source, where)
        # the X-ray keeps the ids it returned (never the query), for the broad-read flag
        xray.record(
            self.vault,
            "keepfold_find",
            self.sessions.client,
            {"found": _hit_ids(out.get("hits") or out.get("items"))},
            {},
            len(str(out.get("text") or "")),
        )
        return out

    def _find(
        self,
        query: str,
        kind: str | None,
        limit: int | None,
        since: str | None,
        until: str | None,
        source: str | None,
        where: str | None = None,
    ) -> dict[str, Any]:
        """The search behind keepfold_find, without its X-ray record: `kind` picks a listing
        (resurface, timeline, loop, problem, track), else the words search the index."""
        if where is not None and kind in ("resurface", "timeline"):
            raise invalid(
                f"where does not work with kind={kind}; drop where, or use "
                "another kind (resurface and timeline take none)."
            )
        if kind == "skill":  # the owner's skills and MCP servers for a kind of task
            return self._find_skills(query, limit)
        if kind == "resurface":  # ideas due to be shown again; query is not used
            return self._resurface(3 if limit is None else limit)
        if kind == "timeline":
            self._refresh_index()
            return self._timeline(query, limit, since, until, source)
        limit = 8 if limit is None else limit
        self._refresh_index()
        keep = self._keep(since, until, source, where)
        if kind == "loop":  # open first; with no query, list them (FTS needs a query)
            return self._find_loops(query, kind, keep, limit)
        no_words = not (query or "").strip()
        listing = where is not None and no_words
        # a kind with no words lists its pages (FTS needs words), and says what it covered
        by_kind = bool(kind) and no_words and not listing and kind not in LISTED_BY_STATE
        by = "where filter" if listing else "kind listing" if by_kind else "keyword"
        found = self._find_hits(query, kind, keep, limit, listing=by != "keyword")
        return self._find_result(query, kind, found, by=by)

    def _romanised(self, text: str, have: list[str]) -> list[str]:
        """The quick search's extra pages: those the phonetic arm finds for the words of `text`
        (a romanised word meets a page in script) that `have` lacks, within the question's own
        date range and services, best first."""
        from keepfold.semantic import keyword_arm

        q = self._query(text)
        if q.bare:  # only a date, an order or a wrapper: nothing to sound out
            return []
        keep = self._q_keep(q, None)
        found = keyword_arm.phonetic_ids(self.index, q.topic, text)
        return [i for i in found if i not in have and (keep is None or keep(i))]

    def _find_skills(self, query: str, limit: int | None) -> dict[str, Any]:
        """keepfold_find(kind="skill"): the skills the owner has for the kind of task `query`
        names (keepfold.toolkit), by meaning when a model is set up, else by the rules and words."""
        from keepfold import semantic
        from keepfold.toolkit import serve

        return serve.answer(self, query, limit, semantic.embedder_at(self.vault.root))

    def _with_paths(self, hits: list[dict]) -> list[dict]:
        """Track rows carry `path`: the id of the learning path the track is a phase of."""
        if not any(h.get("kind") == "track" for h in hits):
            return hits
        where = self._phase_paths()
        return [
            {**h, "path": where[h["id"]][0].id}
            if h.get("kind") == "track" and h["id"] in where
            else h
            for h in hits
        ]

    def _find_loops(self, query: str, kind: str, keep, limit: int) -> dict[str, Any]:
        """Open loops past `keep`, the ones `query` finds if it has words."""
        rows = [r for r in loops.loops(self.vault, None) if keep is None or keep(r["id"])]
        if query:
            found = {h["id"] for h in self.index.find(query, kind, 8, syntax=True)}
            rows = [r for r in rows if r["id"] in found]
        hits = rows[: max(1, min(limit, 8))]
        evs = list(self.log.iter_events())
        return {
            **_find_out(hits, self._cascade(evs, query), self._origin(evs)),
            "next": self._next("Call keepfold_read on an id for details." if hits else "No loops."),
        }

    def _find_hits(
        self, query: str, kind: str | None, keep, limit: int, *, listing: bool
    ) -> _Found:
        """The hits of a find by `kind`: every problem in rank order, a listing (`where` or a kind
        with no words), or the words ranked, a date, an order or a service in them
        filtering and sorting (keepfold.query)."""
        if kind == "problem":  # every problem in rank order, then the filter and the limit
            ranked = self.index.problems(query, 10**6, syntax=True)
            hits = [h for h in ranked if keep is None or keep(h["id"])][: max(1, min(limit, 8))]
            return _Found(None, keep, hits, False)
        no_words = not (query or "").strip()
        if (listing or kind and no_words) and kind not in LISTED_BY_STATE:
            return _Found(None, keep, self._listing(kind, keep, limit), False)
        q = self._query(query) if not no_words else None
        keep = self._q_keep(q, keep)
        if q is not None and q.bare and q.between is not None and kind not in LISTED_BY_STATE:
            return _Found(q, keep, self._listing(kind or q.kind, keep, limit, q), False)
        hits = self.index.find(
            q.topic if q else query,
            kind,
            MAX_HITS if q and q.sort else limit,
            keep=keep,
            syntax=True,
        )
        hits = self._q_hits(q, hits, None, limit) if q else hits
        return _Found(q, keep, hits, kind is None)  # a find across kinds anchors outside hits

    def _find_result(self, query: str, kind: str | None, found: _Found, *, by: str) -> dict:
        """A find's result: the hits with their tags and `next`, or what the search covered when
        it found none (a kind listing says it with its hits too); the visit items a plain search
        also finds are added. `by`: keyword, where filter or kind listing."""
        q, keep, hits = found.q, found.keep, found.hits
        seen = self._visits(query, q, meaning=False) if q is not None and kind is None else []
        more = {"visits": _wrap("visits", "\n".join(seen))} if seen else {}
        if hits:
            hits = self._unlock_hits(self._with_paths(hits))
            evs = list(self.log.iter_events())
            if found.anchoring:
                hits = self._anchored(hits, q.topic if q else query, keep, evs)
            out = _find_out(
                self._tag_ai_snippets(hits, evs),
                self._cascade(evs, query),
                self._origin(evs),
            )
            return self._said(
                q,
                {
                    **out,
                    **more,
                    **(
                        {"searched": self._searched((kind,), keep, by)}
                        if by == "kind listing"
                        else {}
                    ),
                    "next": self._next("Call keepfold_read on an id for details."),
                },
            )
        s = self._searched(
            ("concept",) if kind in LISTED_BY_STATE else (kind,) if kind else (),
            keep,
            by,
        )
        loosen = _LOOSEN[by]
        return self._said(
            q,
            {
                **_find_out(hits),
                **more,
                "searched": s,
                "next": self._next(self._absent(s, False, loosen)),
            },
        )

    def _timeline(
        self,
        query: str,
        limit: int | None,
        since: str | None,
        until: str | None,
        source: str | None,
    ) -> dict[str, Any]:
        """The pages from the days around one page, oldest first. The anchor is `query`
        as a page id (keepfold_read's rule), else find's top hit for the words, and only a page in
        this client's index; the window is its day ±TIMELINE_DAYS, a bound each that since/until
        override (one alone also stretches the other to a window's width); at most TIMELINE_MAX, the
        nearest the anchor kept. Index pages only (so what find serves this client), dated as
        the since/until filter dates them (`_day_of`, `_keep`)."""
        self._keep(since, until, source)  # bad input raises before any lookup
        cap = TIMELINE_MAX if limit is None else max(1, min(TIMELINE_MAX, int(limit)))
        idx = self.index
        aid = self._timeline_anchor((query or "").strip())
        if aid is None or aid not in idx._notes:  # a page this client may not see: no anchor
            return {
                **_find_out([]),
                "next": self._next(
                    "No page matched to centre a timeline on; pass a page id from a keepfold_find "
                    "or "
                    "keepfold_recall hit as query."
                ),
            }
        paths = filters.page_paths(idx)
        day = self._day_of(aid, idx._notes[aid], paths.get(aid))
        if not day and not (since and until):
            return {
                **_find_out([]),
                "next": self._next(
                    f"[[{aid}]] has no date; pass since and until (YYYY-MM-DD) for the window."
                ),
            }
        lo, hi = _timeline_window(day, since, until)
        rows = self._timeline_rows(
            aid, day or since or "", (lo, hi), source=source, cap=cap, paths=paths
        )
        return self._timeline_result(aid, rows, lo, hi)

    def _timeline_anchor(self, words: str) -> str | None:
        """The page a timeline centres on: `words` as a page id, else find's top hit for them."""
        idx = self.index
        try:
            aid = idx._resolve(words) if words else None
        except VaultError:
            aid = None
        if aid is None and words:
            aid = next((h["id"] for h in idx.find(words, None, 1, syntax=True)), None)
        return aid

    def _timeline_rows(
        self,
        aid: str,
        centre: str,
        window: tuple[str, str],
        *,
        source: str | None,
        cap: int,
        paths: dict[str, Any],
    ) -> list[tuple[str, str, dict]]:
        """The (day, id, note) rows dated in `window` (lo, hi): index pages of TIMELINE_KINDS
        and the anchor, past the source filter, the `cap` nearest the `centre` day kept, oldest
        first."""
        lo, hi = window
        by_source = self._keep(None, None, source)
        rows = [
            (d, i, n)
            for i, n in self.index._notes.items()
            if (n["kind"] in TIMELINE_KINDS or i == aid)
            and (by_source is None or by_source(i))
            and (d := self._day_of(i, n, paths.get(i)))
            and lo <= d <= hi
        ]
        o = datetime.fromisoformat(centre).toordinal()
        rows.sort(
            key=lambda r: (
                r[1] != aid,
                abs(datetime.fromisoformat(r[0]).toordinal() - o),
                r[0],
                r[1],
            )
        )
        return sorted(rows[:cap], key=lambda r: (r[0], r[1]))

    def _timeline_result(
        self, aid: str, rows: list[tuple[str, str, dict]], lo: str, hi: str
    ) -> dict[str, Any]:
        """A timeline's hits and its wrapped text, the anchor marked ▸."""
        og = self._origin()
        lines = [
            f"{'▸' if i == aid else '-'} {d} · {n['kind']} · [[{i}]] {origin.tag(og(i))} · "
            + origin.neutral(" ".join(str(n["title"]).split()))
            for d, i, n in rows
        ]
        return {
            "hits": [
                {
                    "id": i,
                    "kind": n["kind"],
                    "day": d,
                    "origin": og(i),
                    **({"anchor": True} if i == aid else {}),
                }
                for d, i, n in rows
            ],
            "text": _wrap("find", "\n".join(lines)) if rows else "",
            "next": self._next(
                f"Pages from {lo} to {hi}, oldest first"
                + (f"; ▸ marks [[{aid}]]" if rows and aid in {r[1] for r in rows} else "")
                + ". Call keepfold_read on an id for details."
            ),
        }

    def _searched(self, kinds: tuple, keep, by: str, chats: bool | None = None) -> dict:
        """What an empty or weak search covered, so no answer reads as "no record":
        the pages it could see (of `kinds`, past `keep`), how, and what never takes part."""
        n = sum(
            1
            for i, x in self.index._notes.items()
            if (not kinds or x["kind"] in kinds) and (keep is None or keep(i))
        )
        out = {
            "pages": n,
            "kinds": list(kinds) or "all",
            "by": by,
            "excluded": ["private pages", "private browsing"]
            + ["pages this app's profile withholds"]
            * bool(self._index_withheld() - self._receipt_ids(self.index)),
        }
        if chats is False:
            out["ranked_lower"] = "imported chats (chats=true lifts them)"
        return out

    @staticmethod
    def _absent(s: dict, weak: bool, more: str) -> str:
        """The `next` line: not found (or only weakly) in N pages, never "no record exists"."""
        return (
            ("Only weak matches" if weak else "Not found") + f" in the {s['pages']} pages "
            f"searched ({s['by']})"
            + (", so check them before relying on them" if weak else "")
            + ": not recorded in Keepfold is not the "
            f"same as never happened. {more}"
        )

    def _tag_ai_snippets(self, hits: list[dict], evs: list[dict]) -> list[dict]:
        """A me/ page's tag is [you], but a snippet may quote an AI app's claim line (an
        agent or exposed tier): that snippet ends with ` [AI]` (`ai_snippet`), as in read.
        A snippet is cut mid-line, so a claim matches by its id or its first 20 characters."""
        me = [h for h in hits if h.get("kind") == "me" and h.get("snippet")]
        if not me:
            return hits
        rows = [r for r in claims.tiers(self.vault, evs, past=True) if origin.claim(r) == origin.AI]

        def quotes(h: dict) -> bool:
            return any(
                r["page"] == h["id"]
                and (r["id"] in h["snippet"] or claims.bare(r["text"])[:20] in h["snippet"])
                for r in rows
            )

        return [{**h, "ai_snippet": True} if h in me and quotes(h) else h for h in hits]

    def _anchored(
        self,
        hits: list[dict],
        topic: str,
        keep,
        evs: list[dict],
        *,
        me: bool = True,
        quiet: dict[str, float] | None = None,
    ) -> list[dict]:
        """`hits` with the user's own statement directly above each outside hit
        (anchor.serve); the tags a caller shows stay `self._origin`'s."""
        from keepfold import semantic

        og = origin.for_query(
            self._origin(evs), self.index._notes, semantic._words(topic), anchor.tokens
        )
        return anchor.serve(
            self.index,
            self.vault,
            hits,
            topic,
            evs=evs,
            og=og,
            keep=keep,
            quiet=self._quiet() if quiet is None else quiet,
            me=me,
            ai_lines=self._ai_lines_for(evs),
        )

    @staticmethod
    def _said(q, out: dict, soft: bool = False) -> dict:
        """`out` with `explain`, the line of what the search understood (`Query.explain`),
        when it understood a date, a range, an order or a service; always a string."""
        if q is not None and (
            line := q.explain(soft and any(h.get("outside") for h in out.get("hits", [])))
        ):
            out["explain"] = line
        return out

    def _resurface(self, limit: int) -> dict[str, Any]:
        rows = self._resurface_rows(limit)
        return {
            "items": rows,
            "next": "Show at most one or two, naturally. If you show them, "
            "record it with keepfold_log(kind='resurfaced', payload={ids: [...]})."
            if rows
            else "Nothing is due to resurface.",
        }
