"""keepfold_recall: search by meaning, with the extras a recall adds (what held on a past
day, the user's standing needs, visited pages) and the draft check. Mixin of `ReadTools`."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from keepfold import (
    access,
    anchor,
    cascade,
    claims,
    excerpt,
    origin,
    prime,
    retrieval,
    review,
    supersede,
    topic_gaps,
    why,
    xray,
)
from keepfold import session as session_mod
from keepfold.events import local_day
from keepfold.index import (
    STOPWORDS,
    _edge_targets,
    _wrap,
)
from keepfold.toolkit import serve
from keepfold.tools.framing import (
    _hit_ids,
    served_title,
)
from keepfold.tools.hints import CHECK_NEXT, CHECK_UNBUILT, CHECK_UNCHECKED
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    CHECK_CHARS,
    CHECK_MIN,
    CHECK_SENTENCES,
    EVIDENCE,
    SENTENCE_RE,
)
from keepfold.tools.read import copies
from keepfold.topics import page_date
from keepfold.vault import invalid, is_private

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

log = logging.getLogger(__name__)

VISITS_MAX = 5  # visit items a recall, find or context adds

ALSO_MAX, ALSO_CHARS = 3, 300  # phrasings an `also` holds, and the length of each
AS_OF_MAX = 5  # claim lines an "as of" question's answer holds


def _as_of_words(text: str) -> set[str]:
    """The stems of the words of `text` that name its subject: no stopword, generic query word
    or number."""
    from keepfold import query as query_mod
    from keepfold.textnorm import WORD_RE, normalize_for_search

    return {
        review._stem(w)
        for w in WORD_RE.findall(normalize_for_search(text.lower()))
        if w not in STOPWORDS
        and w not in query_mod._GENERIC
        and w not in query_mod._GENERIC_IN
        and not w.isdigit()
    }


@dataclass
class _Recall:
    """One keepfold_recall call: the question and its filters, then what the steps find.
    `sentences`, `explicit` and `held_day` come from the as_of/check arguments; `q` and `keep`
    from the question's words; the rest from the search and from reading the log."""

    query: str
    limit: int
    hops: int
    check: bool
    chats: bool
    since: str | None
    until: str | None
    source: str | None
    sentences: list[str] = field(default_factory=list)
    explicit: bool = False  # an as_of was given
    held_day: tuple[str, str] | None = None  # its (first, last) day; None: after today
    q: Any = None  # keepfold.query's reading of the words (None for a check)
    keep: Any = None  # the filter the question and since/until/source make
    hits: list[dict] = field(default_factory=list)
    notice: str | None = None
    evs: list[dict] = field(default_factory=list)
    outside: set[str] = field(default_factory=set)  # pages that came from outside text
    asks: dict = field(default_factory=dict)  # per page, a plan resting on a changed premise
    og: Any = None  # origin tag per page id
    ranked: list[dict] = field(default_factory=list)  # the hits as ranked, before the anchors
    also: list[str] = field(default_factory=list)  # the caller's other phrasings (untrusted text)

    @property
    def topic(self) -> str:
        """The question's own words: the topic left after a date, order or service is read out."""
        return self.q.topic if self.q else self.query


def _also(also: list[str] | str | None, query: str) -> list[str]:
    """The caller's other phrasings: text, never instructions. At most ALSO_MAX, each cut to
    ALSO_CHARS, blanks and repeats of the question dropped."""
    if isinstance(also, str):
        also = [also]
    if also is not None and not isinstance(also, list):
        raise invalid("also is a list of phrasings (text).")
    out: list[str] = []
    for t in also or []:
        t = " ".join(str(t).split())[:ALSO_CHARS]
        if t and t != query and t not in out:
            out.append(t)
    return out[:ALSO_MAX]


def _with_also(search, also: list[str]):
    """`semantic.search`, also run for each phrasing in `also`: a page keeps its best score over
    the runs (ties: the question's own rank), the notice is the question's. No `also`: `search`."""
    if not also:
        return search

    def both(index, topic, limit, *a, **kw):
        hits, notice = search(index, topic, limit, *a, **kw)
        best = {h["id"]: (i, h) for i, h in reversed(list(enumerate(hits)))}
        for text in also:
            for i, h in enumerate(search(index, text, limit, *a, **kw)[0]):
                if h["id"] not in best or h["score"] > best[h["id"]][1]["score"]:
                    best[h["id"]] = (i, h)
        merged = sorted(best.values(), key=lambda t: (-t[1]["score"], t[0]))
        return [h for _, h in merged[:limit]], notice

    return both


class RecallTools(ToolHost):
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
        also: list[str] | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Search by meaning: the pages that best answer `query`, with the passage of each top
        hit, what it adds (what held on a past day, the user's needs, visited pages) and, when
        nothing fits, what the search covered. `check`: vet text written as the user instead.
        `also`: up to ALSO_MAX other phrasings of the question (an English rewrite of a question
        in another language); each is searched too and a page keeps its best score."""
        call = _Recall(query, limit, hops, check, chats, since, until, source)
        call.also = [] if check else _also(also, query)
        call.sentences = self._check_sentences(query) if check else []
        call.explicit = not check and as_of is not None  # as_of beats the question's range
        call.held_day = self._as_of_range(as_of) if as_of is not None and call.explicit else None
        self._refresh_index()
        # a date, an order or a service in the words filters and sorts (keepfold.query); a
        # check is the user's own text, never a search question
        call.q = None if check else self._query(query)
        call.keep = self._q_keep(call.q, self._keep(since, until, source))
        call.hits, call.notice = self._recall_search(call)
        if not check:  # a check is a draft to vet, not a search: no eval row
            self._note_recall("keepfold_recall", query, [h["id"] for h in call.hits])
        self._recall_serve(call)
        if not check:  # after the serving order: the newest restatement leads its group
            call.hits = copies.collapse(call.hits, self.index._notes)
        out = self._recall_out(call)
        if not check:
            self._add_evidence(call, out)
        if call.notice:
            out["notice"] = call.notice
        self._add_next(call, out)
        self._add_extras(call, out)
        xray.record(
            self.vault,
            "keepfold_recall",
            self.sessions.client,  # ids only
            {"recalled": _hit_ids(call.hits)},
            {},
            len(str(out.get("text") or "")),
        )
        return self._said(call.q, out, True)

    def _check_sentences(self, text: str) -> list[str]:
        """The sentences of text written as the user, to check against their
        levels; a text too long to vet at once is refused."""
        sentences = [t for s in SENTENCE_RE.split(text or "") if (t := s.strip(" \t-*•"))]
        if len(text or "") > CHECK_CHARS or len(sentences) > CHECK_SENTENCES:
            raise invalid(
                f"check takes at most {CHECK_SENTENCES} sentences and "
                f"{CHECK_CHARS:,} characters; check the text in parts."
            )
        return sentences

    def _recall_search(self, call: _Recall) -> tuple[list[dict], str | None]:
        """The ranked pages and the search's notice. The filter runs inside the rank, so it
        picks from every match, not the top MAX_LIMIT."""
        from keepfold import (
            semantic,  # numpy and the model load on first use, not at start
        )

        q, keep = call.q, call.keep
        picks = keep is not None or bool(q and q.sort)  # the filter or sort reads the pool
        search = _with_also(semantic.search, call.also)
        hits, notice = search(
            self.index,
            call.topic,
            semantic.MAX_LIMIT if picks else call.limit,
            call.hops,
            chats=call.chats,
            quiet=self._quiet(),
            near=not picks,
            keep=keep,
            typed=call.query,
        )
        if keep is not None or q is not None and (q.sort or q.when):

            def fill(n: int) -> list[dict]:  # the same search with the range left out
                return search(
                    self.index,
                    q.topic,
                    n,
                    call.hops,
                    chats=call.chats,
                    quiet=self._quiet(),
                    near=True,
                    keep=self._q_keep(
                        q, self._keep(call.since, call.until, call.source), soft=True
                    ),
                    typed=call.query,
                )[0]

            cap = max(1, min(semantic.MAX_LIMIT, int(call.limit)))
            hits = self._q_hits(q, hits, keep, cap, fill)
        return hits, notice

    def _recall_serve(self, call: _Recall) -> None:
        """Read what serving the hits needs (one read of the log) and put them in the order the
        user sees them."""
        hits = call.hits
        call.evs = list(self.log.iter_events()) if hits else []  # one read for the three below
        call.outside = session_mod.exposed_pages(call.evs) if hits else set()
        call.asks = self._cascade(call.evs, call.topic) if hits and not call.check else {}
        call.og = self._origin(call.evs) if hits else None
        call.ranked = hits  # the weak verdict reads the ranked list, not the anchors
        if not hits or call.check:
            return
        from keepfold import semantic

        q = call.q
        # a chat hit whose matched words sit in a pasted web quote is `web`
        call.og = origin.for_query(
            call.og, self.index._notes, semantic._words(call.topic), anchor.tokens
        )
        if not (q.between or q.sort or call.explicit):  # the newest own restatement first
            hits = supersede.latest_first(
                hits,
                q.topic,
                call.query,
                call.og,
                self.index._notes,
                lambda want: self._holding(want, hits, call.keep, call.chats),
            )
        # the user's own statement on the question goes directly above an outside hit
        call.hits = anchor.serve(
            self.index,
            self.vault,
            hits,
            call.topic,
            evs=call.evs,
            og=call.og,
            keep=call.keep,
            quiet=self._quiet(),
            outside=call.outside,
            ai_lines=self._ai_lines_for(call.evs),
        )

    def _recall_out(self, call: _Recall) -> dict[str, Any]:
        """The hits as rows and as the wrapped text the AI app reads."""
        hits, og = call.hits, call.og
        tags = {h["id"]: self._why_tag(call, h) for h in hits}
        lines = "\n".join(
            f"- [[{h['id']}]] {origin.neutral(str(h['title']))}{copies.note(h)} "
            + origin.tag(og(h["id"]))
            + (anchor.ANCHOR_SAYS if h.get("anchor_for") else "")
            + (" (from outside text)" if h["id"] in call.outside else "")
            + (" (outside the dates asked)" if h.get("outside") else "")
            + tags[h["id"]]  # after the origin's own labels, before the text
            + cascade.line(call.asks.get(h["id"]))
            + (f" — {origin.neutral(str(h['summary']))}" if h["summary"] else "")
            + ("" if call.check else self._excerpt(h, og))
            for h in hits
        )
        # the shared index scores with every page's statistics, so a client with a
        # withhold set gets the rank order only: a number could probe the pages it may not see
        keys = (
            ("id", "kind", "match", "via", "outside", "anchor_for")
            if self.index._withheld
            else ("id", "kind", "score", "match", "via", "outside", "anchor_for")
        )
        return {
            "hits": [
                {
                    **{k: h[k] for k in keys if k in h},
                    "origin": og(h["id"]),
                    **self._when(h["id"]),
                    **({"ask": call.asks[h["id"]][0]} if h["id"] in call.asks else {}),
                }
                for h in hits
            ],
            "text": _wrap("recall", lines) if hits else "",
        }

    def _why_tag(self, call: _Recall, h: dict) -> str:
        """The hit's ` [why: ...]` tag (keepfold.why): a due review, open mistakes, the arm it was
        found by and the question's words its title or summary holds. "" for a draft check."""
        if call.check:
            return ""
        cs = why.codes(
            h.get("match"),
            state=self.index.states.get(h["id"]),
            today=local_day(self._now()),
        )
        words = why.shared(prime.terms(call.topic), f"{h['title']} {h['summary'] or ''}")
        return why.tag(cs, words)

    def _when(self, id: str) -> dict[str, str]:
        """A hit row's page `date` and, for a decision, its `status`: what an app needs to tell a
        current page from an old one without reading it."""
        n = self.index._notes[id]
        got = {"date": page_date(id, n["fields"], n["body"])}
        if n["kind"] == "decision" and n["fields"].get("status"):
            got["status"] = str(n["fields"]["status"])
        return {k: v for k, v in got.items() if v}

    def _add_evidence(self, call: _Recall, out: dict[str, Any]) -> None:
        """The evidence of the top hits, where in the page and what, and the relative
        days a chat's text resolves to."""
        from keepfold import (
            reldates,  # here: not before `initialize` (test_budgets)
            semantic,
        )

        for h, row in zip(call.hits[:EVIDENCE], out["hits"], strict=False):
            n: dict[str, Any] = self.index._notes[h["id"]]
            if (body := self._passage_body(h["id"])) != n["body"]:
                n = {**n, "body": body}
            row["at"], text = semantic.passage(n, h.get("at", 0), call.query)
            row["passage"] = _wrap(h["id"], text)
            self._expose_on(h["id"], n["kind"], n["fields"])
        words = semantic._words(call.query)
        for h, row in zip(call.hits, out["hits"], strict=False):  # a chat's relative days, resolved
            if got := reldates.lines(self._passage_body(h["id"]), words):
                row["dates"] = _wrap(h["id"], "\n".join(got))

    def _weak_verdict(self, call: _Recall) -> tuple[str, bool]:
        """(the question's word that no page has, whether the answer is weak). Weak when,
        with the model, no hit cleared the meaning floor (keyword or linked hits only); a
        range's own pages, listed for a question with no words, are not. When the cosine does
        not count (no model, or Fast on a Hindi question), every hit is a keyword one, so a word
        in no page and a thin top decide it (semantic.weak_word). With the model, a name in no
        page is weak too: a near miss clears the floor."""
        from keepfold import semantic

        words, ranked = call.topic, call.ranked
        embed = semantic.embedder_at(self.vault.root)
        # a sort or a range listing ("dated") answers by the filter, not by the words
        listed = bool(call.q and call.q.sort) or any(h["match"] == "dated" for h in ranked)
        gap = "" if call.check or listed else semantic.weak_word(self.index, words, ranked, embed)
        weak = bool(gap)
        if embed is not None and semantic.cosine_counts(words, embed):
            weak = (
                weak
                or bool(ranked)
                and not call.notice
                and all(h["match"] not in ("similar", "dated") for h in ranked)
            )
        return gap, weak

    def _add_next(self, call: _Recall, out: dict[str, Any]) -> None:
        """`next`: read a hit, or (nothing fits) what the search covered and how to go on."""
        gap, weak = self._weak_verdict(call)
        if call.hits and not weak:
            out["next"] = self._next(
                "Call keepfold_read on an id for details (with a hit's at= "
                "to read around its passage); cite pages as [[id]]."
            )
            return
        out["searched"] = self._searched(
            (), call.keep, "keyword" if call.notice else "keyword + meaning", call.chats
        )
        if not call.check:  # a weak answer says whether the brain probably holds something
            from keepfold.semantic import fok  # here: numpy loads on first use

            out["fok"] = fok.of(self.index, call.topic)
        out["next"] = self._next(
            self._absent(
                out["searched"],
                weak,
                (f'No page has "{gap}"; these hits share only other words. ' if gap else "")
                + "Try other words"
                + ("." if call.chats else " or chats=true."),
            )
        )

    def _add_extras(self, call: _Recall, out: dict[str, Any]) -> None:
        """What a recall adds to its pages: the draft check's verdicts, or the lines that held on
        the asked day, the user's standing needs and the pages they visited."""
        if call.check:
            out["checks"] = self._checks(call.sentences)
            out["next"] = CHECK_NEXT
            # an empty checks list then proves nothing
            if notice := self._check_notice(call.sentences):
                out["notice"] = notice
            return
        held = (
            ""
            if call.explicit and call.held_day is None
            else self._as_of(call.q, call.evs or None, call.held_day)
        )
        if held:
            out["as_of"] = _wrap("as_of", held)  # the lines that held in the range
        if standing := self._needs(call.query):  # a request gets the user's needs
            out["needs"] = _wrap(
                "needs",
                "\n".join(f"- [[{pid}]] ({day}) {text}" for day, pid, text in standing),
            )
        if seen := self._visits(call.topic, call.q):
            out["visits"] = _wrap("visits", "\n".join(seen))  # no page ids
        concepts = [h["id"] for h in call.hits if h["kind"] == "concept" and h["match"] != "linked"]
        if gap := self._gap_lines(concepts[:3]):  # what the pages above do not show yet
            out["gaps"] = _wrap("gaps", "\n".join(gap)) + "\n" + topic_gaps.SAYS
        if serve.wanted(call.query) and (tk := serve.for_core(self, call.query)):
            out["toolkit"] = serve.wrapped(tk)  # the owner's skills and taste for this kind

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
        """For a question that names a past range ("where did I live in July 2026"), the
        claim lines about its words that held then, as plain lines (wrap them): `claims.
        valid_between` over the me/ pages this client may see (live and `## Past`) and the log,
        folded now; nothing is stored. "" when the question has no range or words of its own,
        or no line held in the range (so a later line is never served as an earlier fact). `day`: an
        explicit (lo, hi) that replaces the question's own range (keepfold_recall's `as_of`)."""
        rng = day or (q.between if q else None)
        if q is None or rng is None or q.bare or self._core_only():
            return ""
        want = _as_of_words(q.topic)
        if not want:
            return ""
        rows = self._visible_claim_rows()
        today = local_day(self._now())
        found = claims.valid_between(
            rows,
            claims.written_days(evs if evs is not None else self.log.iter_events()),
            *rng,
            today,
        )
        found = sorted(
            ((len(want & _as_of_words(claims.bare(r["text"]))), r) for r in found),
            key=lambda x: (-x[0], x[1]["start"] or "", x[1]["page"]),
        )
        lines = (  # a line an import or hand edit left twice is said once
            f"- [[{r['page']}]] {origin.neutral(claims.bare(r['text']))} "
            f"({r['start'] or 'earlier'} to {r['end'] or 'now'})"
            for hit, r in found
            if hit
        )
        return "\n".join(list(dict.fromkeys(lines))[:AS_OF_MAX])

    def _visible_claim_rows(self) -> list[dict]:
        """The claim lines (live and `## Past`) of the me/ pages this client may see, without the
        lines every serving path holds back and with the ` [AI]` tags off."""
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
            drop = self._unheld(page)
            body = drop(n["body"]) if drop else n["body"]
            rows += claims.parse(
                page,
                "".join(
                    ln.removesuffix(" " + tag) if ln.rstrip().endswith(tag) else ln
                    for ln in body.splitlines(keepends=True)
                ),
            )
        return rows

    def _visits(
        self,
        text: str,
        q,
        meaning: bool = True,
        limit: int = VISITS_MAX,
        expose: bool = True,
    ) -> list[str]:
        """The visit items (a video or page visited) for `text` that a public day page
        may show now (`browse.items.search` as viewer "mcp": never a private or local-only
        title), within `q`'s range and services, earliest or latest first when it asks, as
        plain lines (wrap them); [] for a client that gets no page (core only). Each line cites
        its public day page when one is on disk. A title served is outside text: with
        `expose` (not a dry prime) the session is exposed, as by a browse page."""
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
        """The user's standing needs (keepfold.needs) when `query` asks the assistant to act
        or choose; else none. Folded from the pages at call time, nothing stored."""
        from keepfold import needs

        if not needs.request(query):
            return []
        return needs.standing(self.index, local_day(self._now()))

    def _check_notice(self, sentences: list[str]) -> str | None:
        """Why a check cannot flag the draft, or None when every sentence can be judged: no
        meaning model (the setup guidance), its vectors not built yet, or a sentence whose
        cosine does not count (a check's "similar" match needs the cosine)."""
        from keepfold import semantic

        embed = semantic.embedder_at(self.vault.root)
        if embed is None:
            return semantic.NOT_SET_UP
        active = semantic.presets.active(self.vault.root)
        if not semantic.presets.complete(active, self.vault.root):
            return CHECK_UNBUILT
        if all(semantic.cosine_counts(s, embed) for s in sentences):
            return None
        return CHECK_UNCHECKED

    def _checks(self, sentences: list[str]) -> list[dict]:
        """Per sentence, the top concept hit (recall's scoring and floors; private pages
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
            if hit is not None:
                out.append(self._check_row(s, hit, applied))
        return out

    def _check_row(self, sentence: str, hit: dict, applied: set[str]) -> dict:
        """The verdict on one sentence from its concept `hit`: ok when the concept is solid or
        the user applied it in a project, else hedge (still learning) or unverified. A solid
        concept no checked answer backs is hedged: an AI app's grade or its key proves nothing."""
        cid = hit["id"]
        st = self._state(self.index.states, cid)
        s = self.index.states.get(cid)
        ai_only, key_only = getattr(s, "ai_only", False), getattr(s, "key_only", False)
        row = {
            "sentence": sentence,
            "concept": cid,
            "title": served_title(cid, hit["title"], 80),
            "state": st,
        }
        if (st == "solid" and not ai_only and not key_only) or cid in applied:
            row["verdict"] = "ok"
            if cid in applied:
                row["applied"] = True
        else:
            hedge = st in ("learning", "needs_refresh") or st == "solid"
            row["verdict"] = "hedge" if hedge else "unverified"
            if st == "solid":
                row["graded"] = "key-checked" if key_only else "AI only"
        return row

    def _passage_body(self, id: str) -> str:
        """A page's text as a passage or an excerpt may quote it: a me/ page without the lines
        every serving path holds back and without its `## Past` and `## Not me` sections."""
        body = self.index._notes[id]["body"]
        if drop := self._unheld(id):
            body = drop(body)
        return claims.live_text(body) if self.index._notes[id]["kind"] == "me" else body

    def _excerpt(self, h: dict, og) -> str:
        """` · "<one verbatim sentence>" [origin]` when the hit's line carries a number, date
        or quote that its page holds in another sentence; else "". Inside the recall frame."""
        got = excerpt.of(self._passage_body(h["id"]), f"{h['title']} {h['summary'] or ''}")
        return f' · "{got[0]}" {origin.tag(origin.AI if got[1] else og(h["id"]))}' if got else ""

    def _note_recall(self, tool: str, query: str, ids: list[str]) -> None:
        from keepfold import recall_log

        rid = recall_log.log_recall(self.vault, tool, query, ids)
        self._recalls = [*self._recalls[-19:], (time.monotonic(), rid, ids)]

    def _log_open(self, id: str) -> None:
        """A read within WINDOW_S of a recall in this process: an "opened" row linked to the
        latest recent recall that returned `id`, else to the latest recent one."""
        from keepfold import recall_log

        now = time.monotonic()
        recent = [r for r in self._recalls if now - r[0] <= recall_log.WINDOW_S]
        if recent:
            rid = next((r[1] for r in reversed(recent) if id in r[2]), recent[-1][1])
            recall_log.log_open(self.vault, rid, id)

    def _note_open(self, id: str) -> None:
        """A read: its recall-log row (`_log_open`) and the `cited` event of a page an answer
        showed (retrieval.cite_read, which finds that answer in any process)."""
        self._log_open(id)
        retrieval.cite_read(self.vault, self.sessions.client, id)
