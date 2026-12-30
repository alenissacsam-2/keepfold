"""The filters a search runs through: a page's day, the since/until/source/where
test (`build_keep`), and the date range, services and order a question's words ask for
(keepfold.query). Mixin of `ReadTools`; `build_keep` is shared with the team server's federated
find, so both validate and read a filter alike."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from keepfold import created, supersede
from keepfold import where as where_mod
from keepfold.events import local_day
from keepfold.index import (
    MAX_HITS,
    _preview,
)
from keepfold.tools.framing import page_label
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import MINE
from keepfold.vault import check_day, invalid


def page_paths(index) -> dict[str, Any]:
    """{page id: its file path} for the pages of `index`."""
    return {i: p for p, i in index._ids.items()}


def page_day(index, id: str, n: dict, path) -> str:
    """A page's day as Chat dates it (ask._note_day): its page date, else for a note or resource
    the day keepfold_add created it (`created.days`), else its file's last change, read from
    `index`'s stat; "" when undated."""
    from keepfold.topics import page_date  # numpy: not at server import

    if d := page_date(id, n["fields"], n["body"]):
        return d
    if n["kind"] not in ("note", "resource"):
        return ""
    if d := created.days(index.vault).get(id):
        return d
    st = index._stats.get(path)
    return local_day(datetime.fromtimestamp(st[0] / 1e9, UTC)) if st else ""


def _check_filter(since: str | None, until: str | None, source: str | None) -> None:
    """The since, until and source of a filter are well formed: days in order, a non-empty label."""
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


def _matches_page(n: dict, want: str | None, clauses) -> bool:
    """Page `n` has the import label `want` (None: any) and passes the `where` clauses (None:
    no clauses)."""
    if want is not None and (page_label(n).casefold() or MINE) != want:
        return False
    return not clauses or where_mod.match(clauses, n["fields"])


def build_keep(
    index,
    since: str | None,
    until: str | None,
    source: str | None,
    where: str | None = None,
):
    """`keep(id)`, true for a page of `index` dated in [since, until] whose import label
    is `source` (any case; MINE: no import wrote it) and whose frontmatter passes `where`
    (FW, where.match), or None with no filter. An undated page never passes a date filter.
    Bad input raises invalid_argument. The core find and the team server's federated find both
    build their filter here, so they validate and read it alike."""
    _check_filter(since, until, source)
    clauses = where_mod.parse(where) if where is not None else None
    if all(x is None for x in (since, until, source, clauses)):
        return None
    lo, hi = since or "", until or "9999"
    want = source.strip().casefold() if source else None
    notes, paths = index._notes, page_paths(index)

    def keep(i: str) -> bool:
        n = notes.get(i)
        if n is None or not _matches_page(n, want, clauses):
            return False
        if not (since or until):
            return True
        d = page_day(index, i, n, paths.get(i))
        return bool(d) and lo <= d <= hi

    return keep


WHEN_LEAD = 3  # assessment pages a when-question puts first


class PageFilters(ToolHost):
    """The date, source and query filters behind find, recall and context."""

    def _day_of(self, id: str, n: dict, path) -> str:
        return page_day(self.index, id, n, path)

    def _keep(
        self,
        since: str | None,
        until: str | None,
        source: str | None,
        where: str | None = None,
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
        notes, paths = self.index._notes, page_paths(self.index)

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
        hits = self._topped_up(q, hits, keep, cap)
        if q is not None and q.sort:
            hits = self._sorted_hits(q, hits)
        hits = self._watched_first(q, hits, lambda h: h["id"])
        hits = (self._dated_first(hits, keep) if q is not None and q.when else hits)[:cap]
        if fill and q is not None and not q.bare and q.between is not None and len(hits) < cap:
            have = {h["id"] for h in hits}
            more = self._held_first(q, fill(cap + len(hits)))
            hits += [{**h, "outside": True} for h in more if h["id"] not in have][: cap - len(hits)]
        return hits

    def _topped_up(self, q, hits: list[dict], keep, cap: int) -> list[dict]:
        """`hits` and, when a range or service cut them short of `cap`, what `_q_hits` tops them
        up with: the keyword hits past `keep`, or for a bare question the pages that pass."""
        if not (
            q is not None
            and keep is not None
            and (len(hits) < cap or q.bare and q.sort)
            and (q.between is not None or q.sites)
        ):
            return hits
        have = {h["id"] for h in hits}
        more = (
            [{**h, "match": "dated"} for h in self._listing(q.kind, keep, cap, q)]
            if q.bare
            else self.index.find(q.topic, None, cap, keep=keep, any_word=True)
        )
        return hits + [
            {"summary": "", **h, "match": h.get("match", "keyword")}
            for h in more
            if h["id"] not in have
        ]

    def _sorted_hits(self, q, hits: list[dict]) -> list[dict]:
        """`hits` earliest or latest first as `q` asks, the hits scoring at least SORT_SURE of
        the best before the rest."""
        from keepfold.query import SORT_SURE  # keepfold.dates stays out of MCP start-up
        from keepfold.semantic import STALE, STALE_WEIGHT

        def score(h: dict) -> float:
            """ "The earliest decision" is a superseded page: its demotion (a page that no longer
            holds ranks under its successor) says nothing of how well it matches."""
            n = self.index._notes.get(h["id"]) or {"kind": "", "fields": {}}
            return (h.get("score") or 0) / (
                STALE_WEIGHT if (n["kind"], str(n["fields"].get("status"))) in STALE else 1
            )

        cut = 0 if q.bare else SORT_SURE * max(map(score, hits), default=0)
        return q.order(hits, day=self._hit_day(), weak=lambda h: score(h) < cut)

    def _dated_first(self, hits: list[dict], keep) -> list[dict]:
        """A when-question about a test or exam (`Query.when`): up to WHEN_LEAD assessment pages
        before `hits`, the one soonest still ahead first, then the past ones newest first,
        undated last. A hit already in `hits` keeps its own row."""
        today, day = local_day(self._now()), self._hit_day()
        rows = self._listing("assessment", keep, MAX_HITS)  # newest first, undated last
        ahead = sorted((r for r in rows if day(r) >= today), key=day)
        lead = (ahead + [r for r in rows if day(r) < today])[:WHEN_LEAD]
        have = {h["id"]: h for h in hits}
        ids = {r["id"] for r in lead}
        return [have.get(r["id"]) or {"summary": "", **r, "match": "dated"} for r in lead] + [
            h for h in hits if h["id"] not in ids
        ]

    def _held_first(self, q, rows: list[dict]) -> list[dict]:
        """The fill's `rows` (best first) with the pages that held on the day the question asks
        about first, newest first: the latest strong statement made by that day is the value it
        had, as `_as_of` folds me/ claims. Held: not a graph neighbour, scoring at least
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

    def _hit_day(self):
        """A hit's day as `_day_of` dates its page ("" for none), for `Query.order`."""
        notes, paths = self.index._notes, page_paths(self.index)
        return lambda h: (
            self._day_of(h["id"], notes[h["id"]], paths.get(h["id"])) if h["id"] in notes else ""
        )

    def _listing(self, kind: str | None, keep, limit: int, q=None) -> list[dict]:
        """FW: with `where` and no query, the index pages (of `kind`) past `keep`, newest first
        by `_day_of` (undated last), then by id; `q`'s order, if it has one, before the cut."""
        idx = self.index
        paths = page_paths(idx)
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
        """The newest pages (up to supersede.SCAN, newest first, as search would hit them:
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
