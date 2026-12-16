"""keepfold_context: the profile, preferences, projects and plans an AI app uses to tailor
an answer, within the context's character budget. Mixin of `ReadTools`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from keepfold import (
    access,
    cascade,
    levels,
    origin,
    planner,
    prime,
    render,
    xray,
)
from keepfold.events import local_day
from keepfold.index import (
    GLYPHS,
    _neutralise,
    _wrap,
)
from keepfold.prime import CONTEXT_MAX, NOT_RECORDED, WITHHELD
from keepfold.tools.framing import served_title
from keepfold.tools.limits import CONTEXT_CAPS
from keepfold.vault import is_private

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


class ContextTools:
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
