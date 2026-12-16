"""keepfold_find, keepfold_recall, keepfold_read, keepfold_context and keepfold_chats: what the
vault holds, read back. A mixin of `keepfold.tools.keepfold.Keepfold`."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from keepfold import (
    access,
    anchor,
    cascade,
    chats,
    claims,
    excerpt,
    levels,
    loops,
    origin,
    people,
    planner,
    prime,
    render,
    review,
    supersede,
    tombstone,
    xray,
)
from keepfold import session as session_mod
from keepfold import where as where_mod
from keepfold.events import live, local_day
from keepfold.index import (
    GLYPHS,
    MAX_HITS,
    READ_CAP_CHARS,
    STOPWORDS,
    TRUNCATED,
    _edge_targets,
    _neutralise,
    _preview,
    _wrap,
)
from keepfold.prime import CONTEXT_MAX, NOT_RECORDED, WITHHELD
from keepfold.tools.framing import (
    _find_out,
    _hit_ids,
    _same_file,
    _wrap_fields,
    page_label,
    served_title,
)
from keepfold.tools.hints import CHECK_NEXT, CORE_ONLY_NEXT, HARVEST_NEXT
from keepfold.tools.limits import (
    CHECK_CHARS,
    CHECK_MIN,
    CHECK_SENTENCES,
    CONTEXT_CAPS,
    EVIDENCE,
    EXTERNAL_SOURCE,
    MINE,
    RAW_TEXT_SUFFIXES,
    READ_SIMILAR,
    SENTENCE_RE,
    TIMELINE_DAYS,
    TIMELINE_KINDS,
    TIMELINE_MAX,
)
from keepfold.vault import VaultError, check_day, invalid, is_private, read_notes

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

log = logging.getLogger(__name__)
VISITS_MAX = 5  # SEARCH3: visit items a recall, find or context adds
AS_OF_MAX = 5  # R07: claim lines an "as of" question's answer holds


def page_day(index, id: str, n: dict, path) -> str:
    """A page's day as Chat dates it (ask._note_day): its page date, else for a note or
    resource its file's last change, read from `index`'s stat; "" when undated."""
    from keepfold.topics import page_date  # numpy: not at server import

    if d := page_date(id, n["fields"], n["body"]):
        return d
    st = index._stats.get(path) if n["kind"] in ("note", "resource") else None
    return local_day(datetime.fromtimestamp(st[0] / 1e9, UTC)) if st else ""


def build_keep(
    index, since: str | None, until: str | None, source: str | None, where: str | None = None
):
    """RR-31: `keep(id)`, true for a page of `index` dated in [since, until] whose import label
    is `source` (any case; MINE: no import wrote it) and whose frontmatter passes `where`
    (FW, where.match), or None with no filter. An undated page never passes a date filter.
    Bad input raises invalid_argument. The core find and the team server's federated find both
    build their filter here, so they validate and read it alike."""
    for name, v in (("since", since), ("until", until)):
        if v is not None:
            check_day(name, v)
    if since and until and since > until:
        raise invalid("since must be on or before until.")
    if source is not None and not (isinstance(source, str) and source.strip()):
        raise invalid(
            "source must be an import label such as Git, Notes or Highlights, "
            f"or '{MINE}' for pages no import wrote."
        )
    clauses = where_mod.parse(where) if where is not None else None
    if since is None and until is None and source is None and clauses is None:
        return None
    lo, hi = since or "", until or "9999"
    want = source.strip().casefold() if source else None
    notes, paths = index._notes, {i: p for p, i in index._ids.items()}

    def keep(i: str) -> bool:
        n = notes.get(i)
        if n is None or want is not None and (page_label(n).casefold() or MINE) != want:
            return False
        if clauses and not where_mod.match(clauses, n["fields"]):
            return False
        if not (since or until):
            return True
        d = page_day(index, i, n, paths.get(i))
        return bool(d) and lo <= d <= hi

    return keep


class ReadTools:
    """keepfold_find, keepfold_recall, keepfold_read, keepfold_context and keepfold_chats."""

    def _day_of(self, id: str, n: dict, path) -> str:
        return page_day(self.index, id, n, path)

    def _keep(
        self, since: str | None, until: str | None, source: str | None, where: str | None = None
    ):
        return build_keep(self.index, since, until, source, where)

    def _query(self, text: str | None):
        """keepfold.query's reading of a search's words, as of this server's today."""
        from keepfold import query

        return query.parse(text or "", date.fromisoformat(local_day(self._now())))

    def _q_keep(self, q, keep, soft: bool = False):
        """`keep` (since, until, source, where; None: no filter) and `q`'s date range and named
        services as one test, or `keep` when `q` names neither: a page dated in the range
        (`_day_of`; an undated one never) whose title or text names the service. `soft`: leave
        the range out (the fill of `_q_hits`); the services stay."""
        if q is None or ((q.between is None or soft) and not q.sites):
            return keep
        notes, paths = self.index._notes, {i: p for p, i in self.index._ids.items()}

        def both(i: str) -> bool:
            n = notes.get(i)
            return (
                n is not None
                and (keep is None or keep(i))
                and (soft or q.keeps(self._day_of(i, n, paths.get(i))))
                and q.mentions(f"{n['title']}\n{n['body']}")
            )

        return both

    def _q_hits(self, q, hits: list[dict], keep, cap: int, fill=None) -> list[dict]:
        """`hits` (best first) past `keep` (`_q_keep`), topped up past the search's own pool
        when a range or service cut it: keyword hits that pass (index.find filters before its
        cut), or for a question with no words of its own (`q.bare`) the pages that pass,
        in its order (match "dated"; with an order, even past a full pool); then earliest or
        latest first (`q.order`, undated last), the hits scoring at least SORT_SURE of the best
        before the rest (not for a bare question, where no words rank them; find's hits carry
        no score), at most `cap`. `fill(n)` (a worded question's date range is a hint, not a
        wall: a chat's day is when it was talked about, not when the event happened) returns
        the same search without the range; what is short of `cap` is filled from it, after the
        rest, each hit marked `outside`: the strong pages held on the day first, newest first
        (`_held_first`), then the others in score order."""
        if keep is not None:
            hits = [h for h in hits if keep(h["id"])]
        if (
            q is not None
            and keep is not None
            and (len(hits) < cap or q.bare and q.sort)
            and (q.between is not None or q.sites)
        ):
            have = {h["id"] for h in hits}
            more = (
                [{**h, "match": "dated"} for h in self._listing(q.kind, keep, cap, q)]
                if q.bare
                else self.index.find(q.topic, None, cap, keep=keep, any_word=True)
            )
            hits += [
                {"summary": "", **h, "match": h.get("match", "keyword")}
                for h in more
                if h["id"] not in have
            ]
        if q is not None and q.sort:
            from keepfold.query import SORT_SURE  # keepfold.dates stays out of MCP start-up
            from keepfold.semantic import STALE, STALE_WEIGHT

            def score(h: dict) -> float:
                """R07: "the earliest decision" is a superseded page: its demotion (a page that
                no longer holds ranks under its successor) says nothing of how well it matches."""
                n = self.index._notes.get(h["id"]) or {"kind": "", "fields": {}}
                return (h.get("score") or 0) / (
                    STALE_WEIGHT if (n["kind"], str(n["fields"].get("status"))) in STALE else 1
                )

            cut = 0 if q.bare else SORT_SURE * max(map(score, hits), default=0)
            hits = q.order(hits, day=self._hit_day(), weak=lambda h: score(h) < cut)
        hits = self._watched_first(q, hits, lambda h: h["id"])[:cap]
        if fill and q is not None and not q.bare and q.between is not None and len(hits) < cap:
            have = {h["id"] for h in hits}
            more = self._held_first(q, fill(cap + len(hits)))
            hits += [{**h, "outside": True} for h in more if h["id"] not in have][: cap - len(hits)]
        return hits

    def _held_first(self, q, rows: list[dict]) -> list[dict]:
        """The fill's `rows` (best first) with the pages that held on the day the question asks
        about first, newest first: the latest strong statement made by that day is the value it
        had, as R07 `_as_of` folds me/ claims. Held: not a graph neighbour, scoring at least
        HELD_SURE of the best, dated on or before the range's last day, or later but with a
        relative day ("last Tuesday") that lands in the range. The rest follow in score order."""
        from keepfold import reldates  # lazy, as `query` above
        from keepfold.query import HELD_SURE

        end, day, notes = q.end or q.hi, self._hit_day(), self.index._notes
        cut = HELD_SURE * max((h.get("score") or 0 for h in rows), default=0)

        def held(h: dict) -> bool:
            d = day(h)
            return (
                bool(d)
                and h.get("match") != "linked"
                and (h.get("score") or 0) >= cut
                and (
                    d <= end
                    or any(
                        q.lo <= x.isoformat() <= end
                        for f in reldates.found(notes[h["id"]]["body"])
                        for x in f.days
                    )
                )
            )

        first = [h for h in rows if held(h)]
        return sorted(first, key=day, reverse=True) + [h for h in rows if h not in first]

    def _watched_first(self, q, rows: list, key=lambda i: i) -> list:
        """A bare watch question's (`q.watches`) pages on a video site first, each group in its
        order: "what did I watch yesterday" leads with the day's videos, not its notes."""
        if q is None or not (q.bare and q.watches):
            return rows
        from keepfold.query import on_video_site

        notes = self.index._notes
        return sorted(
            rows,
            key=lambda r: not on_video_site(f"{notes[key(r)]['title']}\n{notes[key(r)]['body']}"),
        )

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

    def _hit_day(self):
        """A hit's day as `_day_of` dates its page ("" for none), for `Query.order`."""
        notes, paths = self.index._notes, {i: p for p, i in self.index._ids.items()}
        return lambda h: (
            self._day_of(h["id"], notes[h["id"]], paths.get(h["id"])) if h["id"] in notes else ""
        )

    def _as_of_range(self, as_of: str) -> tuple[str, str] | None:
        """`keepfold_recall`'s as_of (YYYY-MM-DD, or YYYY-MM for the whole month) as the (lo, hi)
        days `_as_of` folds over, cut at today as `query.parse` cuts a past range. None: the
        range is after today, so no line is served for it. Anything else raises invalid."""
        import calendar

        try:
            if not isinstance(as_of, str) or not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", as_of):
                raise ValueError
            lo = date.fromisoformat(as_of if len(as_of) == 10 else as_of + "-01")
        except ValueError:
            raise invalid("as_of must be a day like 2026-07-15 or a month like 2026-07.") from None
        hi = lo if len(as_of) == 10 else lo.replace(day=calendar.monthrange(lo.year, lo.month)[1])
        today = date.fromisoformat(local_day(self._now()))
        return None if lo > today else (lo.isoformat(), min(hi, today).isoformat())

    def _as_of(self, q, evs=None, day: tuple[str, str] | None = None) -> str:
        """R07: for a question that names a past range ("where did I live in July 2026"), the
        claim lines about its words that held then, as plain lines (wrap them): `claims.
        valid_between` over the me/ pages this client may see (live and `## Past`) and the log,
        folded now; nothing is stored. "" when the question has no range or words of its own,
        or no line held in the range (so a later line is never served as an earlier fact). `day`: an
        explicit (lo, hi) that replaces the question's own range (keepfold_recall's `as_of`)."""
        from keepfold import query as query_mod
        from keepfold.textnorm import WORD_RE, normalize_for_search

        rng = day or (q.between if q else None)
        if q is None or rng is None or q.bare or self._core_only():
            return ""

        def words(text: str) -> set[str]:
            return {
                review._stem(w)
                for w in WORD_RE.findall(normalize_for_search(text.lower()))
                if w not in STOPWORDS
                and w not in query_mod._GENERIC
                and w not in query_mod._GENERIC_IN
                and not w.isdigit()
            }

        want = words(q.topic)
        if not want:
            return ""
        scopes, tag, rows = self._scopes(), origin.tag(origin.AI), []
        for page in claims.PAGES:
            n = self.index._notes.get(page)
            if (
                n is None
                or n["kind"] != "me"
                or not (
                    scopes is None
                    or (page not in access.SECTIONED and access.scope_page(scopes, page))
                )
            ):
                continue
            drop = self._unheld(page)  # R5a, R5d: the lines every serving path holds back
            for r in claims.parse(
                page,
                "".join(
                    ln.removesuffix(" " + tag) if ln.rstrip().endswith(tag) else ln
                    for ln in (drop(n["body"]) if drop else n["body"]).splitlines(keepends=True)
                ),
            ):
                rows.append(r)
        today = local_day(self._now())
        found = claims.valid_between(
            rows,
            claims.written_days(evs if evs is not None else self.log.iter_events()),
            *rng,
            today,
        )
        found = sorted(
            ((len(want & words(claims.bare(r["text"]))), r) for r in found),
            key=lambda x: (-x[0], x[1]["start"] or "", x[1]["page"]),
        )
        return "\n".join(
            f"- [[{r['page']}]] {origin.neutral(claims.bare(r['text']))} "
            f"({r['start'] or 'earlier'} to {r['end'] or 'now'})"
            for hit, r in found[:AS_OF_MAX]
            if hit
        )

    def _visits(
        self, text: str, q, meaning: bool = True, limit: int = VISITS_MAX, expose: bool = True
    ) -> list[str]:
        """SEARCH3: the visit items (a video or page visited) for `text` that a public day page
        may show now (`browse.items.search` as viewer "mcp": never a private or local-only
        title), within `q`'s range and services, earliest or latest first when it asks, as
        plain lines (wrap them); [] for a client that gets no page (core only). Each line cites
        its public day page when one is on disk. A title served is outside text: with
        `expose` (not a dry prime) the session is exposed, as by a browse page (SEC8)."""
        if not (text or "").strip() or self._core_only():
            return []
        from keepfold.browse import items

        try:
            found = items.search(
                self.vault,
                q.topic if q else text,
                limit,
                viewer="mcp",
                between=q.between if q else None,
                domains=q.domains() if q and q.sites else None,
                today=date.fromisoformat(local_day(self._now())),
                meaning=meaning,
            )
        except (OSError, sqlite3.Error) as e:  # the browsing store is optional
            log.warning("visit items not searched: %s", type(e).__name__)
            return []
        found = q.order(found) if q is not None else found
        if found and expose:
            self.sessions.expose()
        return [
            origin.neutral(items.line(p))
            + f" {origin.tag(origin.BROWSE)}"
            + (
                f" · [[{p['path'][len('browse/') : -3]}]]"
                if p["path"].startswith("browse/browse-")
                and (self.vault.root / p["path"]).is_file()
                else ""
            )
            for p in found
        ]

    @staticmethod
    def _said(q, out: dict, soft: bool = False) -> dict:
        """`out` with `explain`, the line of what the search understood (`Query.explain`),
        when it understood a date, a range, an order or a service; always a string."""
        if q is not None and (
            line := q.explain(soft and any(h.get("outside") for h in out.get("hits", [])))
        ):
            out["explain"] = line
        return out

    def _listing(self, kind: str | None, keep, limit: int, q=None) -> list[dict]:
        """FW: with `where` and no query, the index pages (of `kind`) past `keep`, newest first
        by `_day_of` (undated last), then by id; `q`'s order, if it has one, before the cut."""
        idx = self.index
        paths = {i: p for p, i in idx._ids.items()}
        rows = sorted(
            i
            for i, n in idx._notes.items()
            if (kind is None or n["kind"] == kind) and (keep is None or keep(i))
        )
        day = {i: self._day_of(i, idx._notes[i], paths.get(i)) for i in rows}
        rows.sort(key=day.__getitem__, reverse=True)  # stable: ties stay in id order
        if q is not None:
            rows = self._watched_first(q, q.order(rows, day=day.__getitem__))
        cap = max(1, min(MAX_HITS, int(limit)))
        return [
            idx._hit(i, n["kind"], n["title"], _preview(n["body"]))
            for i in rows[:cap]
            for n in (idx._notes[i],)
        ]

    def _holding(self, want: set[str], hits: list[dict], keep, chats: bool) -> list[dict]:
        """S3: the newest pages (up to supersede.SCAN, newest first, as search would hit them:
        past `keep` and the quiet weights, not in `hits`) that hold every word of `want`.
        shortcut: FTS matches the words as written, not the Indic 4-letter inflection rule of
        supersede._holds; extend if a Malayalam or Hindi vault shows a missed page."""
        from keepfold import semantic
        from keepfold.topics import DAY_RE, page_date

        idx, quiet, have = self.index, self._quiet(), {h["id"] for h in hits}

        def day(i: str) -> str:  # the cheap sources first: reading a body costs a row
            n = idx._notes[i]
            return (
                str(n["fields"].get("date") or "")[:10]
                or next(iter(DAY_RE.findall(i)), "")
                or page_date(i, n["fields"], n["body"])
            )

        ids = [
            i
            for i in idx.fts_ids(" AND ".join(semantic._quoted(sorted(want))))
            if i not in have and i in idx._notes and (keep is None or keep(i))
        ]
        out = []
        for i in sorted(ids, key=lambda i: (day(i), i), reverse=True)[: supersede.SCAN]:
            n = idx._notes[i]
            if semantic._weight(idx, i, chats, quiet):
                summary = n["fields"].get("summary")
                out.append(
                    {
                        "id": i,
                        "kind": n["kind"],
                        "title": n["title"],
                        "summary": semantic._one_line(str(summary)) if summary else "",
                        "score": 0.0,
                        "match": "keyword",
                    }
                )
        return out

    def keepfold_recall(
        self,
        query: str,
        limit: int = 8,
        hops: int = 1,
        check: bool = False,
        chats: bool = False,
        since: str | None = None,
        until: str | None = None,
        source: str | None = None,
        as_of: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        from keepfold import semantic  # numpy and the model load on first use, not at start

        if check:  # G1 Honest Double: check text written as the user against their levels
            sentences = [t for s in SENTENCE_RE.split(query or "") if (t := s.strip(" \t-*•"))]
            if len(query or "") > CHECK_CHARS or len(sentences) > CHECK_SENTENCES:
                raise invalid(
                    f"check takes at most {CHECK_SENTENCES} sentences and "
                    f"{CHECK_CHARS:,} characters; check the text in parts."
                )
        explicit = not check and as_of is not None  # R07: as_of beats the question's range
        held_day = self._as_of_range(as_of) if explicit else None
        self._refresh_index()
        # a date, an order or a service in the words filters and sorts (keepfold.query); a
        # check is the user's own text, never a search question
        q = None if check else self._query(query)
        keep = self._q_keep(q, self._keep(since, until, source))
        # the filter runs inside the rank, so it picks from every match, not the top MAX_LIMIT
        picks = keep is not None or bool(q and q.sort)  # the filter or sort reads the pool
        hits, notice = semantic.search(
            self.index,
            q.topic if q else query,
            semantic.MAX_LIMIT if picks else limit,
            hops,
            chats=chats,
            quiet=self._quiet(),
            near=not picks,
            keep=keep,
        )
        if keep is not None or q is not None and q.sort:

            def fill(n: int) -> list[dict]:  # the same search with the range left out
                return semantic.search(
                    self.index,
                    q.topic,
                    n,
                    hops,
                    chats=chats,
                    quiet=self._quiet(),
                    near=True,
                    keep=self._q_keep(q, self._keep(since, until, source), soft=True),
                )[0]

            hits = self._q_hits(q, hits, keep, max(1, min(semantic.MAX_LIMIT, int(limit))), fill)
        if not check:  # a check is a draft to vet, not a search: no eval row
            self._note_recall("keepfold_recall", query, [h["id"] for h in hits])
        evs = list(self.log.iter_events()) if hits else []  # one read for the three below
        outside = session_mod.exposed_pages(evs) if hits else set()
        asks = self._cascade(evs, q.topic if q else query) if hits and not check else {}
        og = self._origin(evs) if hits else None
        ranked = hits  # S10b: the weak verdict reads the ranked list, not the anchors
        if hits and not check:  # a chat hit whose matched words sit in a pasted web quote is `web`
            og = origin.for_query(
                og, self.index._notes, semantic._words(q.topic if q else query), anchor.tokens
            )
            if not (q.between or q.sort or explicit):  # S3: the newest own restatement first
                hits = supersede.latest_first(
                    hits,
                    q.topic,
                    query,
                    og,
                    self.index._notes,
                    lambda want: self._holding(want, hits, keep, chats),
                )
            # S10b: the user's own statement on the question goes directly above an outside hit
            hits = anchor.serve(
                self.index,
                self.vault,
                hits,
                q.topic if q else query,
                evs=evs,
                og=og,
                keep=keep,
                quiet=self._quiet(),
                outside=outside,
                ai_lines=self._ai_lines_for(evs),
            )
        lines = "\n".join(
            f"- [[{h['id']}]] {origin.neutral(str(h['title']))} "
            + origin.tag(og(h["id"]))
            + (anchor.ANCHOR_SAYS if h.get("anchor_for") else "")
            + (" (from outside text)" if h["id"] in outside else "")
            + (" (outside the dates asked)" if h.get("outside") else "")
            + cascade.line(asks.get(h["id"]))
            + (f" — {origin.neutral(str(h['summary']))}" if h["summary"] else "")
            + ("" if check else self._excerpt(h, og))
            for h in hits
        )
        # R71 (Q2): the shared index scores with every page's statistics, so a client with a
        # withhold set gets the rank order only: a number could probe the pages it may not see
        keys = (
            ("id", "kind", "match", "via", "outside", "anchor_for")
            if self.index._withheld
            else ("id", "kind", "score", "match", "via", "outside", "anchor_for")
        )
        out = {
            "hits": [
                {
                    **{k: h[k] for k in keys if k in h},
                    "origin": og(h["id"]),
                    **({"ask": asks[h["id"]][0]} if h["id"] in asks else {}),
                }
                for h in hits
            ],
            "text": _wrap("recall", lines) if hits else "",
        }
        if not check:  # RR-12: the evidence of the top hits, where in the page and what
            for h, row in zip(hits[:EVIDENCE], out["hits"], strict=False):
                n = self.index._notes[h["id"]]
                if drop := self._unheld(h["id"]):  # R5a: no held line in a me/ page's passage
                    n = {**n, "body": drop(n["body"])}
                row["at"], text = semantic.passage(n, h.get("at", 0), query)
                row["passage"] = _wrap(h["id"], text)
                self._expose_on(h["id"], n["kind"], n["fields"])
            from keepfold import reldates  # here: not before `initialize` (test_budgets)

            words = semantic._words(query)
            for h, row in zip(hits, out["hits"], strict=False):  # a chat's relative days, resolved
                body = self.index._notes[h["id"]]["body"]
                if drop := self._unheld(h["id"]):
                    body = drop(body)
                if got := reldates.lines(body, words):
                    row["dates"] = _wrap(h["id"], "\n".join(got))
        if notice:
            out["notice"] = notice
        # RR-14: weak when, with the model, no hit cleared the meaning floor (keyword or
        # linked hits only); a range's own pages, listed for a question with no words, are not.
        # When the cosine does not count (no model, or Fast on a Hindi question), every hit is
        # a keyword one, so a word in no page and a thin top decide it (semantic.weak_word).
        # With the model, a name in no page is weak too: a near miss clears the floor.
        words = q.topic if q else query
        embed = semantic.embedder_at(self.vault.root)
        # a sort or a range listing ("dated") answers by the filter, not by the words
        listed = bool(q and q.sort) or any(h["match"] == "dated" for h in ranked)
        gap = "" if check or listed else semantic.weak_word(self.index, words, ranked, embed)
        weak = bool(gap)
        if embed is not None and semantic.cosine_counts(words, embed):
            weak = (
                weak
                or bool(ranked)
                and not notice
                and all(h["match"] not in ("similar", "dated") for h in ranked)
            )
        if hits and not weak:
            out["next"] = self._next(
                "Call keepfold_read on an id for details (with a hit's at= "
                "to read around its passage); cite pages as [[id]]."
            )
        else:
            out["searched"] = self._searched(
                (), keep, "keyword" if notice else "keyword + meaning", chats
            )
            out["next"] = self._next(
                self._absent(
                    out["searched"],
                    weak,
                    (f'No page has "{gap}"; these hits share only other words. ' if gap else "")
                    + "Try other words"
                    + ("." if chats else " or chats=true."),
                )
            )
        if not check and (
            held := "" if explicit and held_day is None else self._as_of(q, evs or None, held_day)
        ):
            out["as_of"] = _wrap("as_of", held)  # R07: the lines that held in the range
        if not check and (standing := self._needs(query)):  # S17: a request gets the user's needs
            out["needs"] = _wrap(
                "needs", "\n".join(f"- [[{pid}]] ({day}) {text}" for day, pid, text in standing)
            )
        if not check and (seen := self._visits(q.topic if q else query, q)):
            out["visits"] = _wrap("visits", "\n".join(seen))  # SEARCH3: no page ids
        if check:
            out["checks"] = self._checks(sentences)
            out["next"] = CHECK_NEXT
        xray.record(
            self.vault,
            "keepfold_recall",
            self.sessions.client,  # R27b: ids only
            {"recalled": _hit_ids(hits)},
            {},
            len(str(out.get("text") or "")),
        )
        return self._said(q, out, True)

    def _needs(self, query: str) -> list[tuple[str, str, str]]:
        """S17: the user's standing needs (keepfold.needs) when `query` asks the assistant to act
        or choose; else none. Folded from the pages at call time, nothing stored."""
        from keepfold import needs

        if not needs.request(query):
            return []
        return needs.standing(self.index, local_day(self._now()))

    def _checks(self, sentences: list[str]) -> list[dict]:
        """G1: per sentence, the top concept hit (recall's scoring and floors; private pages
        are not in the index) and a verdict from its state and applied projects."""
        from keepfold import semantic

        applied = {
            c
            for n in self.vault.iter_notes("project")
            if n.fields.get("status") in ("active", "shipped") and not is_private(n)
            for c in _edge_targets(n.fields.get("applies") or [])
        }
        out = []
        for s in sentences:
            hits = semantic.search(self.index, s, semantic.MAX_LIMIT, 0)[0]
            hit = next(
                (
                    h
                    for h in hits
                    if h["kind"] == "concept"
                    and h["match"] == "similar"
                    and h["score"] >= CHECK_MIN
                ),
                None,
            )
            if hit is None:
                continue
            cid = hit["id"]
            st = self._state(self.index.states, cid)
            row = {
                "sentence": s,
                "concept": cid,
                "title": served_title(cid, hit["title"], 80),
                "state": st,
            }
            if st == "solid" or cid in applied:
                row["verdict"] = "ok"
                if cid in applied:
                    row["applied"] = True
            else:
                row["verdict"] = "hedge" if st in ("learning", "needs_refresh") else "unverified"
            out.append(row)
        return out

    def _expose_on(self, id: str, kind: str, fields: dict) -> None:
        """Outside text served from a page exposes the session: a resource or note whose
        `source` is a URL or raw/ path, a browse page (third-party titles, search terms) or an
        imported chat page (another assistant's text)."""
        from keepfold import semantic

        if (
            (
                kind in ("resource", "note")
                and EXTERNAL_SOURCE.match(str(fields.get("source") or ""))
            )
            or kind == "browse"
            or (kind == "resource" and (n := self.index._notes.get(id)) and semantic.is_chat(n))
        ):
            self.sessions.expose()

    def keepfold_read(
        self,
        id: str,
        sections: list[str] | None = None,
        at: int | str | None = None,
        window: int | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        if self._core_only():  # R12: no page, raw source or people page either
            return {"id": str(id), "text": None, "next": CORE_ONLY_NEXT}
        if str(id).startswith("raw/"):
            return self._read_raw(str(id))
        if str(id).startswith(people.PREFIX):  # V4: every people page, private or not
            p = people.get(self.vault, str(id))
            if p is None:
                raise VaultError("unknown_id", f"No people page '{id}'.")
            private = is_private(self.vault.read("person", p["id"][len(people.PREFIX) :]))
            # D6 T15: outside text is in this chat (a read may run with no session open)
            if private and getattr(self.session, "exposed", False):
                return {
                    "error": "role_refused",
                    "message": "This chat read outside text, so a "
                    f"private people page ({p['id']}) is refused.",
                    "next": "Do not retry; the user can open the page themselves or ask "
                    "again in a new chat.",
                }
            # R27b: the bare id, so the X-ray shows a private person as "a private page"
            xray.record(
                self.vault,
                "keepfold_read",
                self.sessions.client,
                {"read": [p["id"][len(people.PREFIX) :]]},
                {},
                len(p["body"]),
            )
            return {
                "id": p["id"],
                "kind": "person",
                "title": served_title(p["id"], p["title"], 80),
                "origin": origin.AI
                if p["id"] in origin.ai_pages(self.log.iter_events())
                else origin.YOU,
                "fields": _wrap_fields(p["id"], {"relation": p["relation"], "tier": p["tier"]}),
                "text": _wrap(p["id"], p["body"]),
                "next": "Private: use it for this task only; never quote it elsewhere."
                if private
                else "Cite it as [[" + p["id"] + "]] where it helps.",
            }
        self._refresh_index()
        out = self.index.read(id, sections, at, window, self._unheld(str(id)))
        self._note_open(out["id"])
        objs = {
            f"{k}:{out['id']}"
            for k in (
                "concept",
                "problem",
                "mistake",
                "assessment",
                "application",
                "area",
                "domain",
            )
        }
        recent = [
            {k: ev[k] for k in ("day", "kind", "verdict", "item_type") if k in ev}
            for ev in live(self.log.iter_events())
            if ev.get("object") in objs
        ]
        out["recent"] = recent[-5:]
        self._expose_on(out["id"], out["kind"], out["fields"])
        out["fields"] = _wrap_fields(out["id"], out["fields"])
        out["title"] = served_title(out["id"], out["title"])  # bare only when safe
        out["origin"] = self._origin()(out["id"])  # R05; a me/ page's [AI] lines tag themselves
        if similar := self._similar(out["id"]):
            out["similar"] = similar
        on = (
            f" The page goes on: keepfold_read(id='{out['id']}', at={out['next_at']}) reads "
            "the next part, or at=<a heading listed at the end> jumps there."
            if "next_at" in out
            else ""
        )
        out["next"] = self._next(
            (
                "Ask one closed-book question on it (keepfold_ask) before teaching."
                if out["kind"] == "concept"  # dogfood r4 #13
                else "Use it as context; cite it as [[id]] where it helps."
            )
            + on
        )
        xray.record(
            self.vault,
            "keepfold_read",
            self.sessions.client,  # R27b: ids only
            {"read": _hit_ids([out])},
            {},
            len(str(out.get("text") or "")),
        )
        return out

    def _excerpt(self, h: dict, og) -> str:
        """R06: ` · "<one verbatim sentence>" [origin]` when the hit's line carries a number, date
        or quote that its page holds in another sentence; else "". Inside the recall frame."""
        n = self.index._notes[h["id"]]
        drop = self._unheld(h["id"])
        got = excerpt.of(
            drop(n["body"]) if drop else n["body"], f"{h['title']} {h['summary'] or ''}"
        )
        return f' · "{got[0]}" {origin.tag(origin.AI if got[1] else og(h["id"]))}' if got else ""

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

    def _ai_lines_for(self, evs: list[dict]):
        """S10b: `ai_lines(id)` for `anchor.serve`: a me/ page's lines that are no anchor, the AI
        app's claims and the held lines (`_unheld`), as claim ids and 20-character line starts;
        empty for any other page. The tiers and the held set are read once, on the first me/
        page, however many the anchor looks at."""
        got: list = []

        def ai_lines(id: str) -> set[str]:
            if self.index._notes.get(id, {}).get("kind") != "me":
                return set()
            if not got:
                got.extend((claims.tiers(self.vault, evs, past=True), self._held()))
            drop = self._unheld(id, *got)
            return anchor.held_lines(self.index._notes[id]["body"], drop) if drop else set()

        return ai_lines

    def _unheld(self, id: str, tiers: list[dict] | None = None, mute: set[str] | None = None):
        """R5a, R5d: for a me/ page, a body filter that drops the lines every serving path holds
        back (self._held: prime.held and prime.cross_app), by claim id or card key; None else.
        R05: a line of an AI app's claim (`origin.claim`, by tier) ends with ` [AI]`; an untagged
        line of a me/ page is [you]. `tiers`, `mute`: the caller's reads of `claims.tiers(...,
        past=True)` and `self._held()`, for a caller that asks about several pages."""
        if self.index._notes.get(id, {}).get("kind") != "me":  # a me/ page's id is bare
            return None
        mute = self._held() if mute is None else mute
        ai = {
            r["id"]
            for r in (
                claims.tiers(self.vault, list(self.log.iter_events()), past=True)
                if tiers is None
                else tiers
            )
            if r["page"] == id and origin.claim(r) == origin.AI
        }

        def drop(body: str) -> str:
            def held(ln: str) -> bool:
                m = claims.ID_TAIL.search(ln.rstrip("\r\n"))
                return bool(m and xray.claim(m.group(1)) in mute) or review.line_key(id, ln) in mute

            def marked(ln: str) -> str:  # the claim id is the tier's key, the text is not read
                m = claims.ID_TAIL.search(ln.rstrip("\r\n"))
                return (
                    ln.rstrip("\r\n") + f" {origin.tag(origin.AI)}" + ln[len(ln.rstrip("\r\n")) :]
                    if m and m.group(1) in ai
                    else ln
                )

            return "".join(marked(ln) for ln in body.splitlines(keepends=True) if not held(ln))

        return drop

    def _similar(self, id: str) -> list[dict]:
        """RR-23: up to READ_SIMILAR pages whose head vector is within semantic.min_cos() of
        `id`'s, not linked to it either way, as {id, title (plain)}. Only vectors this process
        already holds: never loads or downloads the embedder, so [] until a recall built them.
        `_notes` holds no private, hidden or withheld page."""
        import numpy as np

        from keepfold import semantic

        notes = self.index._notes
        cache = semantic._MEM.get(self.vault.root, (None, {}, None))[1]
        heads = {i: e[3][e[2] == 0] for i, e in cache.items() if i in notes}
        mine = heads.pop(id, None)
        if mine is None or not len(mine):
            return []
        linked = {i for i, _ in self.index.edges_of(id)}
        ids = [i for i, v in heads.items() if len(v) and i not in linked]
        if not ids:
            return []
        cos = np.stack([heads[i][0] for i in ids]) @ mine[0]
        floor = semantic.min_cos()
        best = [ids[k] for k in np.argsort(-cos, kind="stable") if cos[k] >= floor]
        return [{"id": i, "title": served_title(i, notes[i]["title"])} for i in best[:READ_SIMILAR]]

    def _note_recall(self, tool: str, query: str, ids: list[str]) -> None:
        from keepfold import recall_log

        rid = recall_log.log_recall(self.vault, tool, query, ids)
        self._recalls = [*self._recalls[-19:], (time.monotonic(), rid, ids)]

    def _note_open(self, id: str) -> None:
        """A read within WINDOW_S of a recall in this process: an "opened" row linked to the
        latest recent recall that returned `id`, else to the latest recent one."""
        from keepfold import recall_log

        now = time.monotonic()
        recent = [r for r in self._recalls if now - r[0] <= recall_log.WINDOW_S]
        if recent:
            rid = next((r[1] for r in reversed(recent) if id in r[2]), recent[-1][1])
            recall_log.log_open(self.vault, rid, id)

    def _read_raw(self, rel: str) -> dict[str, Any]:
        p = self._raw_path(rel)
        private = any(
            is_private(n)
            and n.fields.get("source")
            and _same_file(self.vault.root / str(n.fields["source"]), p)
            for n in read_notes(self.vault, "resource")
        )
        if private or not p.is_file():  # a private resource's raw text looks like no file
            raise VaultError(
                "unknown_id", f"{rel} does not exist; check the resource's source field."
            )
        og = self._origin()  # R05: the page whose `source` is this file says whose text it is
        owner = next(
            (
                i
                for i, n in self.index._notes.items()
                if n["kind"] == "resource"
                and n["fields"].get("source")
                and _same_file(self.vault.root / str(n["fields"]["source"]), p)
            ),
            None,
        )
        out = {
            "id": rel,
            "kind": "raw",
            "title": served_title(rel, p.name, shown=p.name),
            "size": p.stat().st_size,
            "origin": og(owner) if owner else origin.YOU,
        }
        if p.suffix.lower() not in RAW_TEXT_SUFFIXES:
            # shortcut: metadata only for PDFs and other binaries; add text extraction if needed
            return {
                **out,
                "text": None,
                "next": "Only .md and .txt sources can be read; ask "
                "the user to paste the parts that matter.",
            }
        text = p.read_bytes().decode("utf-8", errors="replace")
        if len(text) > READ_CAP_CHARS:
            text = text[:READ_CAP_CHARS].rstrip() + TRUNCATED
        self.sessions.expose()
        return {
            **out,
            "text": _wrap(rel, text),
            "next": self._next(
                "Summarise it in the user's own words; cite the resource with [[id]]."
            ),
        }

    def keepfold_context(
        self,
        scope: Literal[
            "all",
            "coding",
            "communication",
            "learning",
            "projects",
            "environment",
            "career",
            "personal",
        ] = "all",
        topic: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        parts: list[str] = []
        left = [CONTEXT_MAX]
        put = prime.putter(parts, left)
        hide = "profile" in self._withheld()
        claims_served = self._served_claims()
        summary = (
            ""
            if hide
            else prime.profile_summary(
                self.vault, local_day(self._now()), claims_served, self._held()
            )
        )
        put(
            "Profile",
            summary or (WITHHELD.format(n=1) if hide else f"me/profile.md: {NOT_RECORDED}"),
            "me/profile" if summary else None,
            CONTEXT_CAPS["profile"],
        )
        mute = xray.settings(self.vault)["mute"]
        served: dict = {"profile": ["me/profile"] if summary else []}
        trimmed: dict = {}
        q = None
        evs = None  # the one read of the log the topic block shares with the projects block
        if topic:
            self._refresh_index()
            from keepfold import semantic  # numpy and the model load only when a topic is asked

            embed = semantic.embedder_at(self.vault.root)
            q = self._query(topic)  # a date or an order in the topic filters and sorts
            keep = self._q_keep(q, None)
            pool = 5 if keep is None and not q.sort else semantic.MAX_LIMIT
            hits = (
                semantic.recall(self.index, q.topic, embed, pool, 1, quiet=self._quiet())
                if embed
                else self.index.related(q.topic, pool)
            )
            if pool != 5:
                hits = self._q_hits(q, hits, keep, 5)
            self._note_recall("keepfold_context", topic, [h["id"] for h in hits])
            hits = [h for h in hits if h["id"] not in mute]  # the owner's X-ray mutes
            # Topic concepts come from the recall hits; an all-words match misses phrases
            concepts = (
                [h for h in hits if h["kind"] == "concept"][:3]
                if embed
                else [
                    h
                    for h in self.index.find(topic, "concept", 3)
                    or self.index.find(topic, "concept", 3, any_word=True)
                    if h["id"] not in mute
                ]
            )
            served["topic"] = [h["id"] for h in concepts]
            lines = []
            hide = self._hidden()
            for h in concepts:
                st = self.index.states.get(h["id"])
                due, note = getattr(st, "next_due", None), levels.gap_note(st)
                mistakes = [
                    str(m)
                    for m in getattr(st, "open_mistakes", None) or []
                    if self._sees(str(m), hide)
                ]
                name = served_title(h["id"], h["title"], shown=render.esc(h["title"]))
                lines.append(
                    f"- {GLYPHS[self.index._state(h['id'])]} {name} ({h['id']})"
                    + (f" · next due {due}" if due else "")
                    + (f" · {note}" if note else "")
                    + (f" · open mistakes: {', '.join(mistakes)}" if mistakes else "")
                )
            put(
                f"Topic: {render.esc(topic)}",
                "\n".join(lines) or "No matching concepts.",
                cap=CONTEXT_CAPS["topic"],
            )
            evs = list(self.log.iter_events())
            asks = self._cascade(evs, topic)
            og = self._origin(evs)  # R05
            rel = [
                f"- [[{h['id']}]] {origin.tag(og(h['id']))}{cascade.line(asks.get(h['id']))}"
                f" — {origin.neutral(str(h.get('summary') or h['title']))}"
                for h in hits
            ]
            while rel and len(_wrap("related", "\n".join(rel))) + 12 > min(
                CONTEXT_CAPS["related"], left[0]
            ):  # 12: the "## Related\n" head
                rel.pop()  # trim whole lines, last (least relevant) first
            if rel:
                put("Related", "\n".join(rel), "related", CONTEXT_CAPS["related"])
            ids = [h["id"] for h in hits]
            served["related"], trimmed["related"] = ids[: len(rel)], ids[len(rel) :]
            if held := self._as_of(q, evs):  # R07: the claim lines that held in its range
                put("As of", held, "as-of", CONTEXT_CAPS["related"])
            if seen := self._visits(topic, q):  # SEARCH3: the videos and pages visited
                put("Visits", "\n".join(seen), "visits", CONTEXT_CAPS["related"])
        if scope in ("all", "projects") and access.scope_kind(self._scopes(), "project"):
            self._refresh_index()
            og = self._origin(evs)  # R05
            lines = [
                f"- {origin.neutral(str(n.fields.get('title') or n.id))} "
                f"{origin.tag(og(n.id))}"
                + (
                    f" — {origin.neutral(str(n.fields['summary']))}"
                    if n.fields.get("summary")
                    else ""
                )
                for n in self.vault.iter_notes("project")
                if n.fields.get("status") == "active" and not is_private(n)
            ]
            put(
                "Active projects",
                "\n".join(lines) or "none",
                "projects" if lines else None,
                CONTEXT_CAPS["projects"],
            )
            for label, lines in self._plan_lines():  # 3 Dec: plans and tests that are not projects
                if lines:  # titles are note text: wrapped, as Active projects is
                    put(
                        label,
                        "\n".join(lines),
                        label.lower().replace(" ", "-"),
                        CONTEXT_CAPS["projects"],
                    )
        got: list = []
        self._personality_prefs(
            scope, put, served=claims_served, asks=" (ask)" in summary, lines=got
        )
        context = "\n\n".join(parts)
        for cid, line in got:  # a claim line is served if it survived the char budget whole
            (served if _neutralise(line) + "\n" in context else trimmed).setdefault(
                "claims", []
            ).append(cid)
        xray.record(
            self.vault, "keepfold_context", self.sessions.client, served, trimmed, len(context)
        )
        out: dict[str, Any] = {"context": context}
        lead = ""
        if topic and (
            not hits or embed and all(h["match"] not in ("similar", "dated") for h in hits)
        ):
            out["searched"] = self._searched(
                (), None, "keyword + meaning" if embed else "keyword", False
            )  # RR-14
            lead = self._absent(out["searched"], bool(hits), "")
        out["next"] = self._next(
            lead
            + "Use this to tailor your answer; save durable new facts with keepfold_patch."
            + (self._offer([h["id"] for h in concepts]) if topic else "")
        )
        return self._said(q, out)

    def _plan_lines(self) -> list[tuple[str, list[str]]]:
        """keepfold_context's ("Plans", up to 3 lines) and ("Coming up", up to 3 lines): the
        active tracks with their deadline and next step, the ones resting on a changed premise
        last and marked (ask) (cascade), and the pending tests from today."""
        today = local_day(self._now())
        dead = {d["id"]: d["date"] for d in planner.deadlines(self.vault, today)}
        self._refresh_index()
        asks = self._cascade()
        plans = [
            f"- [[{p['id']}]] {p['title']}"
            + cascade.line(asks.get(p["id"]))
            + (f" (deadline {dead[p['id']]})" if p["id"] in dead else "")
            + (f" · next: {p['steps'][0]['title']}" if p["steps"] else "")
            for p in sorted(planner.plans(self.vault, self.catalog), key=lambda p: p["id"] in asks)
        ]
        soon = [
            f"- [[{a['id']}]] " + " ".join(filter(None, (a["company"], a["kind"], a["date"])))
            for a in planner.assessments(self.vault)
            if not a["private"]
            and a["outcome"] in (None, "pending")
            and (a["date"] or "")[:10] >= today
        ]
        return [("Plans", plans[:3]), ("Coming up", soon[:3])]

    def keepfold_chats(
        self,
        action: Literal["list", "read", "harvest"] = "list",
        id: str | None = None,
        since: str | None = None,
        limit: int = 20,
        part: int = 1,
        unlearned: bool = False,
        who: Literal["all", "user"] = "all",
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        if action == "harvest":
            return self._harvest(id)
        if action == "list":
            saved = {c for _, c in chats.saved_ids(self.log.iter_events())}
            found = [
                {
                    **c,
                    "first_user_line": served_title(
                        c["id"], c["first_user_line"], shown=c["first_user_line"]
                    ),
                }
                for c in chats.list_chats(saved, since, limit, self._learned(), unlearned)
            ]
            return {
                "chats": found,
                "next": "Pick a chat not yet saved and read it with action=read."
                if found
                else "No past chats found.",
            }
        if not id:
            raise invalid("read needs id from keepfold_chats list.")
        parts = chats.read_parts(id, who)
        tomb = tombstone.read(self.vault)  # R17: a forgotten chat is not served, nor its phrases
        if tomb.chat(chats.source_of(chats.path_for(id)), id):
            raise VaultError("unknown_id", f"No chat '{id}'; use an id from keepfold_chats list.")
        parts = [tomb.redact(p, chat=True) for p in parts]
        if not 1 <= part <= len(parts):
            raise invalid(f"part must be from 1 to {len(parts)}.")
        more = f"Read part {part + 1} of {len(parts)} next. " if part < len(parts) else ""
        if who != "user":  # the user's own typed turns are not outside text; assistant turns
            self.sessions.expose()  # carry tool output and web pages, so they expose the session
        return {
            "id": id,
            "part": part,
            "parts": len(parts),
            "text": _wrap(f"chat:{id}", parts[part - 1]),
            "next": more
            + (
                "Propose what this shows about the user as about-me lines "
                "(keepfold_patch, never user_confirmed); then "
                'keepfold_log(kind="chat_learned", …)'
                if who == "user"
                else "Harvest durable items with "
                "keepfold_add/keepfold_patch/keepfold_log; "
                "propose personal traits for confirmation; then "
                'keepfold_log(kind="chat_saved", …)'
            ),
        }

    def _harvest(self, within: str | None) -> dict[str, Any]:
        """The next bundle of imported chats (harvest.bundle). It never exposes: the text is
        the user's own typed turns. Its ids arm the harvest guards (sessions.served)."""
        from keepfold import harvest, semantic, topics

        embed = semantic.embedder_at(self.vault.root)  # never downloads
        if embed is None:
            raise invalid(semantic.NOT_SET_UP)
        self._refresh_index()
        t = topics.tree(self.index)
        if within is not None and within not in t.parent:
            raise invalid("id must be a topic hub or area id, or left out for the queue's head.")
        done, skipped, _ = harvest.fold(self.log.iter_events())
        b = harvest.bundle(
            self.index,
            t,
            topics.head_stack(self.index, embed),
            done,
            skipped,
            within,
            self._now().isoformat(),
        )
        if b is None:
            return {
                "bundle": None,
                "next": "Nothing is left to harvest"
                + (" under this hub." if within else "; tell the user, then keepfold_end."),
            }
        if self.sessions.current is None:  # a read opens no session; the guards need one
            self.session = self.sessions.start("history")
            self._reset()
        if not self.sessions.harvesting:  # a new harvest: earlier proposals are not its
            self.proposed.clear()
        self.sessions.serve(i for c in b["chats"] for i in (c["id"], *c["dupes"]))
        for h in b["hubs"]:  # hub and concept titles and the path are note text
            h["title"], h["path"] = (
                served_title(h["id"], h["title"], 80),
                served_title(h["id"], h["path"], 200),
            )
            for c in h["concepts"]:
                c["title"] = served_title(c["id"], c["title"], 80)
        return {**b, "budget": {"about_me": self._about_me_budget()}, "next": HARVEST_NEXT}

    def _resurface(self, limit: int) -> dict[str, Any]:
        rows = self._resurface_rows(limit)
        return {
            "items": rows,
            "next": "Show at most one or two, naturally. If you show them, "
            "record it with keepfold_log(kind='resurfaced', payload={ids: [...]})."
            if rows
            else "Nothing is due to resurface.",
        }
