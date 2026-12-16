"""keepfold_recall: search by meaning, with the extras a recall adds (what held on a past
day, the user's standing needs, visited pages) and the draft check. Mixin of `ReadTools`."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import date
from typing import TYPE_CHECKING, Any

from keepfold import (
    access,
    anchor,
    cascade,
    claims,
    excerpt,
    origin,
    review,
    supersede,
    xray,
)
from keepfold import session as session_mod
from keepfold.events import local_day
from keepfold.index import (
    STOPWORDS,
    _edge_targets,
    _wrap,
)
from keepfold.tools.framing import (
    _hit_ids,
    served_title,
)
from keepfold.tools.hints import CHECK_NEXT
from keepfold.tools.limits import (
    CHECK_CHARS,
    CHECK_MIN,
    CHECK_SENTENCES,
    EVIDENCE,
    SENTENCE_RE,
)
from keepfold.vault import invalid, is_private

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

log = logging.getLogger(__name__)

VISITS_MAX = 5  # SEARCH3: visit items a recall, find or context adds

AS_OF_MAX = 5  # R07: claim lines an "as of" question's answer holds


class RecallTools:
    """keepfold_recall and what it adds to the ranked pages."""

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

    def _excerpt(self, h: dict, og) -> str:
        """R06: ` · "<one verbatim sentence>" [origin]` when the hit's line carries a number, date
        or quote that its page holds in another sentence; else "". Inside the recall frame."""
        n = self.index._notes[h["id"]]
        drop = self._unheld(h["id"])
        got = excerpt.of(
            drop(n["body"]) if drop else n["body"], f"{h['title']} {h['summary'] or ''}"
        )
        return f' · "{got[0]}" {origin.tag(origin.AI if got[1] else og(h["id"]))}' if got else ""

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
