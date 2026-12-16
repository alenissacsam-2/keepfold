"""keepfold_find: keyword search, listings, loops, problems and the timeline of the days
around one page. Mixin of `ReadTools`."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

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
from keepfold.tools.limits import (
    TIMELINE_DAYS,
    TIMELINE_KINDS,
    TIMELINE_MAX,
)
from keepfold.vault import VaultError, invalid

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


class FindTools:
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
        out = self._find(query, kind, limit, since, until, source, where)
        # R27b: the X-ray keeps the ids it returned (never the query), for the broad-read flag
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
        if where is not None and kind in ("resurface", "timeline"):
            raise invalid(
                f"where does not work with kind={kind}; drop where, or use "
                "another kind (resurface and timeline take none)."
            )
        if kind == "resurface":  # ideas due to be shown again; query is not used
            return self._resurface(3 if limit is None else limit)
        if kind == "timeline":
            self._refresh_index()
            return self._timeline(query, limit, since, until, source)
        limit = 8 if limit is None else limit
        self._refresh_index()
        keep = self._keep(since, until, source, where)
        listing = where is not None and not (query or "").strip()
        q, anchoring = None, False
        if kind == "loop":  # open first; with no query, list them (FTS needs a query)
            rows = [r for r in loops.loops(self.vault, None) if keep is None or keep(r["id"])]
            if query:
                found = {h["id"] for h in self.index.find(query, kind, 8, syntax=True)}
                rows = [r for r in rows if r["id"] in found]
            hits = rows[: max(1, min(limit, 8))]
            evs = list(self.log.iter_events())
            return {
                **_find_out(hits, self._cascade(evs, query), self._origin(evs)),
                "next": self._next(
                    "Call keepfold_read on an id for details." if hits else "No loops."
                ),
            }
        if kind == "problem":  # every problem in rank order, then the filter and the limit
            hits = [
                h
                for h in self.index.problems(query, 10**6, syntax=True)
                if keep is None or keep(h["id"])
            ][: max(1, min(limit, 8))]
        elif (listing or kind == "track" and not (query or "").strip()) and kind not in (
            "due",
            "ready",
            "weak",
        ):  # a track: no query lists them
            hits = self._listing(kind, keep, limit)
        else:  # a date, an order or a service in the words filters and sorts (keepfold.query)
            q = self._query(query) if (query or "").strip() else None
            keep = self._q_keep(q, keep)
            if (
                q is not None
                and q.bare
                and q.between is not None
                and kind not in ("due", "ready", "weak")
            ):
                hits = self._listing(kind or q.kind, keep, limit, q)
            else:
                hits = self.index.find(
                    q.topic if q else query,
                    kind,
                    MAX_HITS if q and q.sort else limit,
                    keep=keep,
                    syntax=True,
                )
                hits = self._q_hits(q, hits, None, limit) if q else hits
                anchoring = kind is None  # S10b: a find across kinds anchors an outside hit
        # SEARCH3: a plain search also finds the visit items, by their words
        seen = self._visits(query, q, meaning=False) if q is not None and kind is None else []
        more = {"visits": _wrap("visits", "\n".join(seen))} if seen else {}
        if hits:
            evs = list(self.log.iter_events())
            if anchoring:
                hits = self._anchored(hits, q.topic if q else query, keep, evs)
            found = _find_out(
                self._tag_ai_snippets(hits, evs), self._cascade(evs, query), self._origin(evs)
            )
            return self._said(
                q, {**found, **more, "next": self._next("Call keepfold_read on an id for details.")}
            )
        s = self._searched(
            ("concept",) if kind in ("due", "ready", "weak") else (kind,) if kind else (),
            keep,
            "where filter" if listing else "keyword",
        )
        return self._said(
            q,
            {
                **_find_out(hits),
                **more,
                "searched": s,
                "next": self._next(
                    self._absent(
                        s,
                        False,
                        "Loosen the where filter."
                        if listing
                        else "Try other words or "
                        "keepfold_recall (by meaning); if the user says it is new, keepfold_add "
                        "it.",
                    )
                ),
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
        """R26: the pages from the days around one page, oldest first. The anchor is `query`
        as a page id (keepfold_read's rule), else find's top hit for the words, and only a page in
        this client's index; the window is its day ±TIMELINE_DAYS, a bound each that since/until
        override (one alone also stretches the other to a window's width); at most TIMELINE_MAX, the
        nearest the anchor kept. Index pages only (so what find serves this client), dated as
        the since/until filter dates them (`_day_of`, `_keep`)."""
        self._keep(since, until, source)  # bad input raises before any lookup
        cap = TIMELINE_MAX if limit is None else max(1, min(TIMELINE_MAX, int(limit)))
        idx, q = self.index, (query or "").strip()
        try:
            aid = idx._resolve(q) if q else None
        except VaultError:
            aid = None
        if aid is None and q:
            aid = next((h["id"] for h in idx.find(q, None, 1, syntax=True)), None)
        if aid not in idx._notes:  # a page this client may not see answers as no anchor
            return {
                **_find_out([]),
                "next": self._next(
                    "No page matched to centre a timeline on; pass a page id from a keepfold_find "
                    "or "
                    "keepfold_recall hit as query."
                ),
            }
        paths = {i: p for p, i in idx._ids.items()}
        day = self._day_of(aid, idx._notes[aid], paths.get(aid))
        if not day and not (since and until):
            return {
                **_find_out([]),
                "next": self._next(
                    f"[[{aid}]] has no date; pass since and until (YYYY-MM-DD) for the window."
                ),
            }
        at = datetime.fromisoformat(day or since)

        def shift(d: str, days: int) -> str:
            return (datetime.fromisoformat(d) + timedelta(days=days)).date().isoformat()

        lo, hi = since or shift(day, -TIMELINE_DAYS), until or shift(day, TIMELINE_DAYS)
        # one bound given: the other is the anchor's, or a window's width past the given one
        if since and not until:
            hi = max(hi, shift(since, 2 * TIMELINE_DAYS))
        if until and not since:
            lo = min(lo, shift(until, -2 * TIMELINE_DAYS))
        by_source = self._keep(None, None, source)
        rows = [
            (d, i, n)
            for i, n in idx._notes.items()
            if (n["kind"] in TIMELINE_KINDS or i == aid)
            and (by_source is None or by_source(i))
            and (d := self._day_of(i, n, paths.get(i)))
            and lo <= d <= hi
        ]
        o = at.toordinal()
        rows.sort(
            key=lambda r: (
                r[1] != aid,
                abs(datetime.fromisoformat(r[0]).toordinal() - o),
                r[0],
                r[1],
            )
        )
        rows = sorted(rows[:cap], key=lambda r: (r[0], r[1]))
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
        """RR-14: what an empty or weak search covered, so no answer reads as "no record":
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
            + ["pages this app's profile withholds"] * bool(self._index_withheld()),
        }
        if chats is False:
            out["ranked_lower"] = "imported chats (chats=true lifts them)"
        return out

    @staticmethod
    def _absent(s: dict, weak: bool, more: str) -> str:
        """RR-14's `next`: not found (or only weakly) in N pages, never "no record exists"."""
        return (
            ("Only weak matches" if weak else "Not found") + f" in the {s['pages']} pages "
            f"searched ({s['by']})"
            + (", so check them before relying on them" if weak else "")
            + ": not recorded in Keepfold is not the "
            f"same as never happened. {more}"
        )

    def _tag_ai_snippets(self, hits: list[dict], evs: list[dict]) -> list[dict]:
        """R05: a me/ page's tag is [you], but a snippet may quote an AI app's claim line (an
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
        me: bool = True,
        quiet: dict[str, float] | None = None,
    ) -> list[dict]:
        """S10b: `hits` with the user's own statement directly above each outside hit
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
