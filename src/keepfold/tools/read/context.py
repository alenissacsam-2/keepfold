"""keepfold_context: the profile, preferences, projects and plans an AI app uses to tailor
an answer, within the context's character budget. Mixin of `ReadTools`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from keepfold import (
    access,
    cascade,
    levels,
    origin,
    planner,
    prime,
    render,
    topic_gaps,
    xray,
)
from keepfold.events import local_day
from keepfold.index import (
    GLYPHS,
    _neutralise,
    _wrap,
)
from keepfold.planner import remedial
from keepfold.prime import CONTEXT_MAX, NOT_RECORDED, WITHHELD, teacher
from keepfold.toolkit import serve
from keepfold.tools.framing import served_title
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import CONTEXT_CAPS
from keepfold.topics import page_date
from keepfold.vault import is_private

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


@dataclass
class _Context:
    """One keepfold_context call: the block writer (`put`, within the character budget `left`),
    which pages each block served or trimmed, and what a topic found."""

    put: Callable[..., None]
    left: list[int]  # the characters still free, in a one-item list the writer updates
    claims_served: list = field(default_factory=list)  # the claim lines already served
    mute: set[str] = field(default_factory=set)  # pages the owner's X-ray mutes
    served: dict[str, list[str]] = field(default_factory=dict)
    trimmed: dict[str, list[str]] = field(default_factory=dict)
    q: Any = None  # the topic's parsed words
    embed: Any = None  # the embedder, or None for a keyword search
    hits: list[dict] = field(default_factory=list)
    concepts: list[dict] = field(default_factory=list)
    evs: list[dict] | None = None  # the one read of the log the topic and projects blocks share


class ContextTools(ToolHost):
    """keepfold_context and the plan lines it serves."""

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
        """What an AI app needs to tailor an answer: the user's profile, the pages on `topic`,
        active projects and plans, and the preferences of `scope`, within a character budget."""
        parts: list[str] = []
        left = [CONTEXT_MAX]
        call = _Context(put=prime.putter(parts, left), left=left)
        summary = self._put_profile(call)
        call.mute = xray.settings(self.vault)["mute"]
        call.served["profile"] = ["me/profile"] if summary else []
        if topic:
            self._put_topic(call, topic)
        if scope in ("all", "projects") and access.scope_kind(self._scopes(), "project"):
            self._put_projects(call)
        got: list = []
        self._personality_prefs(
            scope, call.put, served=call.claims_served, asks=" (ask)" in summary, lines=got
        )
        context = "\n\n".join(parts)
        for (
            cid,
            line,
        ) in got:  # a claim line is served if it survived the char budget whole
            (call.served if _neutralise(line) + "\n" in context else call.trimmed).setdefault(
                "claims", []
            ).append(cid)
        xray.record(
            self.vault,
            "keepfold_context",
            self.sessions.client,
            call.served,
            call.trimmed,
            len(context),
        )
        return self._context_result(call, topic, context)

    def _put_profile(self, call: _Context) -> str:
        """The Profile block (or why it is missing); returns the profile summary."""
        hide = "profile" in self._withheld()
        claims_served = call.claims_served = self._served_claims()
        summary = (
            ""
            if hide
            else prime.profile_summary(
                self.vault, local_day(self._now()), claims_served, self._held()
            )
        )
        call.put(
            "Profile",
            summary or (WITHHELD.format(n=1) if hide else f"me/profile.md: {NOT_RECORDED}"),
            "me/profile" if summary else None,
            CONTEXT_CAPS["profile"],
        )
        return summary

    def _put_topic(self, call: _Context, topic: str) -> None:
        """The blocks for a topic: its concepts with their state, the related pages (trimmed to
        the budget whole lines at a time, the least relevant first), what held on a date the
        topic names and the pages the user visited."""
        self._refresh_index()
        q, embed, hits = self._topic_hits(topic, call.mute)
        call.q, call.embed, call.hits = q, embed, hits
        # Topic concepts come from the recall hits; an all-words match misses phrases
        call.concepts = self._topic_concepts(topic, hits, embed, call.mute)
        call.served["topic"] = [h["id"] for h in call.concepts]
        call.evs = list(self.log.iter_events())
        lines = self._concept_lines(call.concepts, call.evs)
        call.put(
            f"Topic: {render.esc(topic)}",
            "\n".join(lines) or "No matching concepts.",
            cap=CONTEXT_CAPS["topic"],
        )
        if gap := self._gap_lines([h["id"] for h in call.concepts]):
            call.put("Gaps", "\n".join(gap), "gaps", CONTEXT_CAPS["gaps"], topic_gaps.SAYS)
        asks = self._cascade(call.evs, topic)
        og = self._origin(call.evs)
        rel = [
            f"- [[{h['id']}]] {origin.tag(og(h['id']))}{self._day(h['id'])}"
            f"{cascade.line(asks.get(h['id']))}"
            f" — {origin.neutral(str(h.get('summary') or h['title']))}"
            for h in hits
        ]
        while rel and len(_wrap("related", "\n".join(rel))) + 12 > min(
            CONTEXT_CAPS["related"], call.left[0]
        ):  # 12: the "## Related\n" head
            rel.pop()  # trim whole lines, last (least relevant) first
        if rel:
            call.put("Related", "\n".join(rel), "related", CONTEXT_CAPS["related"])
        ids = [h["id"] for h in hits]
        call.served["related"], call.trimmed["related"] = ids[: len(rel)], ids[len(rel) :]
        if held := self._as_of(q, call.evs):  # the claim lines that held in its range
            call.put("As of", held, "as-of", CONTEXT_CAPS["related"])
        if seen := self._visits(topic, q):  # the videos and pages visited
            call.put("Visits", "\n".join(seen), "visits", CONTEXT_CAPS["related"])
        if tk := serve.for_core(self, topic, embed=embed):  # the owner's skills and taste
            call.put(serve.HEAD, tk.text, serve.ID, serve.TOOLKIT_CHARS, tk.says)

    def _day(self, id: str) -> str:
        """` 2026-12-03` for a page that has a date (what held when), else ""."""
        n = self.index._notes[id]
        day = page_date(id, n["fields"], n["body"])
        return f" {day}" if day else ""

    def _gap_lines(self, concept_ids: list[str]) -> list[str]:
        """What the user has not shown on these concepts (keepfold.topic_gaps), as `- [[id]]` lines
        (titles escaped; wrap them); only what this client may see."""
        hide = self._hidden()
        return topic_gaps.lines(
            concept_ids,
            self.index.states,
            self.catalog,
            self.index._notes,
            lambda r: self._sees(r, hide),
        )

    def _topic_hits(self, topic: str, mute: set[str]) -> tuple[Any, Any, list[dict]]:
        """(the topic's parsed words, the embedder or None, the topic's hits): by meaning when
        a model is set up, else by keyword. A date or an order in the topic filters and sorts;
        the owner's X-ray mutes are left out."""
        from keepfold import (
            semantic,  # numpy and the model load only when a topic is asked
        )

        embed = semantic.embedder_at(self.vault.root)
        q = self._query(topic)
        keep = self._q_keep(q, None)
        pool = 5 if keep is None and not q.sort else semantic.MAX_LIMIT
        hits = (
            semantic.recall(self.index, q.topic, embed, pool, 1, quiet=self._quiet(), typed=topic)
            if embed
            else self.index.related(q.topic, pool)
        )
        if pool != 5:
            hits = self._q_hits(q, hits, keep, 5)
        self._note_recall("keepfold_context", topic, [h["id"] for h in hits])
        return q, embed, [h for h in hits if h["id"] not in mute]

    def _topic_concepts(self, topic: str, hits: list[dict], embed, mute: set[str]) -> list[dict]:
        """Up to three concept hits for the topic: from the recall hits with a model, else the
        concepts whose words match."""
        if embed:
            return [h for h in hits if h["kind"] == "concept"][:3]
        return [
            h
            for h in self.index.find(topic, "concept", 3)
            or self.index.find(topic, "concept", 3, any_word=True)
            if h["id"] not in mute
        ]

    def _concept_lines(self, concepts: list[dict], events: list[dict]) -> list[str]:
        """One line per concept: state glyph, title, next due day (and how many days past it),
        gap note, what it rests on with those states, the last taught line, open mistakes."""
        lines, hide, today = [], self._hidden(), local_day(self._now())
        for h in concepts:
            st = self.index.states.get(h["id"])
            due, note = getattr(st, "next_due", None), levels.gap_note(st)
            mistakes = [
                str(m) for m in getattr(st, "open_mistakes", None) or [] if self._sees(str(m), hide)
            ]
            name = served_title(h["id"], h["title"], shown=render.esc(h["title"]))
            lines.append(
                f"- {GLYPHS[self.index._state(h['id'])]} {name} ({h['id']})"
                + (f" · next due {due}" if due else "")
                + _overdue(due, today)
                + (f" · {note}" if note else "")
                + self._rests_on(h["id"], hide)
                + self._go_back(h["id"], events, hide)
                + _last_taught(events, h["id"])
                + (f" · open mistakes: {', '.join(mistakes)}" if mistakes else "")
            )
        return lines

    def _rests_on(self, cid: str, hide: set[str]) -> str:
        """` · needs: A (Not started), B (Solid)` for the prerequisites this client may see."""
        entry = self.catalog.entries.get(cid)
        need = [
            f"{render.esc(self.catalog.entries[r].title, 40)} "
            f"({levels.LABEL[self.index._state(r)]})"
            for r in (entry.requires if entry else ())
            if r in self.catalog.entries and self._sees(r, hide)
        ]
        return f" · needs: {', '.join(need)}" if need else ""

    def _go_back(self, cid: str, events: list[dict], hide: set[str]) -> str:
        """` · Go back to A first: ...` when `cid` was missed and a prerequisite this client may
        see is weak (`planner.remedial`); else "". Titles are note text, so escaped."""
        route = remedial.route(
            self.catalog,
            self.index.states,
            events,
            cid,
            lambda r: self._sees(r, hide),
        )
        if route is None:
            return ""
        titles = {s.id: render.esc(self.catalog.entries[s.id].title, 40) for s in route.steps}
        return f" · {remedial.says(route, titles)}"

    def _put_projects(self, call: _Context) -> None:
        """The active projects and the plans and tests that are not projects (3 Dec); titles
        are note text, so wrapped alike."""
        self._refresh_index()
        og = self._origin(call.evs)
        lines = [
            f"- {origin.neutral(str(n.fields.get('title') or n.id))} "
            f"{origin.tag(og(n.id))}"
            + (f" — {origin.neutral(str(n.fields['summary']))}" if n.fields.get("summary") else "")
            for n in self.vault.iter_notes("project")
            if n.fields.get("status") == "active" and not is_private(n)
        ]
        call.put(
            "Active projects",
            "\n".join(lines) or "none",
            "projects" if lines else None,
            CONTEXT_CAPS["projects"],
        )
        for label, plan_lines in self._plan_lines():
            if plan_lines:
                call.put(
                    label,
                    "\n".join(plan_lines),
                    label.lower().replace(" ", "-"),
                    CONTEXT_CAPS["projects"],
                )

    def _context_result(self, call: _Context, topic: str | None, context: str) -> dict[str, Any]:
        """The context with its `next`; a topic with no match also says what was searched."""
        out: dict[str, Any] = {"context": context}
        lead = ""
        if topic and (
            not call.hits
            or call.embed
            and all(h["match"] not in ("similar", "dated") for h in call.hits)
        ):
            out["searched"] = self._searched(
                (), None, "keyword + meaning" if call.embed else "keyword", False
            )
            lead = self._absent(out["searched"], bool(call.hits), "")
        out["next"] = self._next(
            lead
            + "Use this to tailor your answer; save durable new facts with keepfold_patch."
            + (self._offer([h["id"] for h in call.concepts]) if topic else "")
        )
        return self._said(call.q, out)

    def _plan_lines(self) -> list[tuple[str, list[str]]]:
        """keepfold_context's ("Plans", up to 3 lines) and ("Coming up", up to 3 lines): the
        active tracks grouped by learning path, each with its deadline and next step, the ones
        resting on a changed premise last and marked (ask) (cascade), and the pending tests from
        today."""
        today = local_day(self._now())
        dead = {d["id"]: d["date"] for d in planner.deadlines(self.vault, today)}
        self._refresh_index()
        asks = self._cascade()
        rows = sorted(planner.plans(self.vault, self.catalog), key=lambda p: p["id"] in asks)
        where = self._phase_paths() if rows else {}  # the paths fold only when there are plans
        by_path: dict[str, list[str]] = {}
        for p in rows:
            path = where[p["id"]][0].title if p["id"] in where else p["title"]
            by_path.setdefault(path, []).append(
                f"[[{p['id']}]]"
                + cascade.line(asks.get(p["id"]))
                + (f" (deadline {dead[p['id']]})" if p["id"] in dead else "")
                + (f" · next: {p['steps'][0]['title']}" if p["steps"] else "")
            )
        plans = [f"- {path}: {'; '.join(phases)}" for path, phases in by_path.items()]
        soon = [
            f"- [[{a['id']}]] " + " ".join(filter(None, (a["company"], a["kind"], a["date"])))
            for a in planner.assessments(self.vault)
            if not a["private"]
            and a["outcome"] in (None, "pending")
            and (a["date"] or "")[:10] >= today
        ]
        return [("Plans", plans[:3]), ("Coming up", soon[:3])]


def _overdue(due: str | None, today: str) -> str:
    """` (N days overdue)` when `due` is past; else "". Nothing about a concept not yet due."""
    days = (date.fromisoformat(today) - date.fromisoformat(str(due)[:10])).days if due else 0
    return f" ({days} day{'s' * (days != 1)} overdue)" if days > 0 else ""


def _last_taught(events: list[dict], cid: str) -> str:
    """` · taught <day>: <what the AI app said>` (its words, so escaped; at most 60 characters)."""
    last, _ = teacher.taught_facts(events, cid)
    if not last:
        return ""
    text = origin.neutral(render.esc(last[1], 60))
    return f" · taught {last[0]}" + (f": {text}" if text else "")
