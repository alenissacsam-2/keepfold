"""keepfold_start and its home card, keepfold_ask, keepfold_grade and keepfold_end: a study session.

A mixin of `keepfold.tools.keepfold.Keepfold`. The tools take a mode, a concept, a question, an
answer or a verdict from the model and write `ask` and `grade` events through the event log; the
server stamps `id`, `ts`, `day`, `source`, `predicted_p` and the grader's client, so none of
them comes from tool input. Note text that reaches an answer goes through `served_title`.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from keepfold import (
    access,
    chats,
    flags,
    learning_eval,
    levels,
    loops,
    planner,
    prime,
    render,
    unlock,
)
from keepfold.catalog import existing_id, page_slug
from keepfold.contract import MAX_CHARS as CONTRACT_MAX
from keepfold.events import SESSION_RE, STUDY_MODES, _check_fields, live, local_day
from keepfold.index import TRUNCATED, _wrap
from keepfold.planner.bisect import Bisect
from keepfold.prime import CONTEXT_MAX
from keepfold.reflect import unconfirmed
from keepfold.tools.framing import served_title
from keepfold.tools.hints import (
    ASK_FOCUS,
    ASK_NEXT,
    HOME_UNLEARNED,
    HOME_WAITING,
    MOCK_BRIEF,
    MOCK_NEXT,
    MORE_NEXT,
    PAPER_EMPTY_NEXT,
    PAPER_NEXT,
    START_NEXT,
    SWEEP_NEXT,
)
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    ASK_LONG,
    ASK_TRAPS,
    QUIZ_MAX,
    WATCHED_PAGES,
    WHY_MAX,
    ItemType,
    Verdict,
)
from keepfold.vault import ID_RE, VaultError, invalid, is_private

LOOP_LATE_DAYS = 7  # an open loop this many days past its due is asked about on the home card
StartMode = Literal[
    "home",
    "learn",
    "review",
    "log",
    "short",
    "about",
    "week",
    "capture",
    "reflect",
    "project",
    "save",
    "history",
    "sweep",
    "mock",
]

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


def _titled(rows: list[dict]) -> list[dict]:
    """Plan rows with their note text (`title`; `why`, which a track's title or an exam's company
    reaches) plain of links and images, and framed when it reads as an instruction; the rest of a
    safe row is as the planner made it."""
    out = []
    for r in rows:
        framed = {
            k: served_title(str(r.get("id") or "title"), r[k], shown=render.plain(r[k], n))
            for k, n in (("title", 120), ("why", 200))
            if isinstance(r.get(k), str)
        }
        out.append({**r, **framed})
    return out


def _check_minutes_use(minutes: int | None, mode: str, paper: bool) -> None:
    """`minutes` belongs to a learn, short or review plan, or to a mock paper."""
    if minutes is not None and not paper and mode not in ("learn", "short", "review"):
        raise invalid(
            "minutes is for a learn, short or review plan, or a mock paper "
            "(mode 'mock', topic 'paper')."
        )


def _start_next(mode: str, topic: str | None, nxt: str, contract: str) -> str:
    """The start card's `next` line: the mode's own text, then the focus, the short-session
    offer and a note when the teaching contract was cut."""
    if topic and mode in ("learn", "short"):
        nxt = f"Focus: {topic}. " + nxt
    if mode == "short":
        nxt += " Offer to stop after 5 items."
    if contract.endswith(TRUNCATED):
        nxt += (
            f" The teaching contract was cut at {CONTRACT_MAX:,} characters; suggest the "
            "user runs `keepfold doctor` and trims me/teaching-contract.md."
        )
    return nxt


def _loop_lines(open_loops: list[dict]) -> list[str]:
    """Open loops as home-card lines, with the due date of every one that is not an idea."""
    return [
        r["title"] + (f" (due {r['due']})" if r["due"] and r["loop_type"] != "idea" else "")
        for r in open_loops
    ]


def _late_loops(open_loops: list[dict], today_s: str) -> int:
    """How many open loops that are not ideas are LOOP_LATE_DAYS or more past their due day."""
    late = (date.fromisoformat(today_s) - timedelta(days=LOOP_LATE_DAYS)).isoformat()
    return sum(
        1 for r in open_loops if r["loop_type"] != "idea" and r["due"] and r["due"][:10] < late
    )


def _check_batch_call(hints: int, *per_item: Any) -> None:
    """A batch takes only concept and key on the call; every other value goes on each item."""
    if hints or any(x is not None for x in per_item):
        raise invalid(
            "With items (a batch), put answers and verdicts on each item; "
            "only concept and key go on the call."
        )


def _home_next(unlearned: int, waiting: int) -> str:
    """The home card's `next` line: the mode's text, then what to offer about past chats."""
    return (
        START_NEXT["home"]
        + (HOME_UNLEARNED if unlearned else "")
        + (HOME_WAITING if unlearned or waiting else "")
        + (" If chats are left, offer to read 5 more." if unlearned else "")
    )


DISPUTED_NEXT = (
    "The answer did not match the item's answer_key, so it counts as partial until the learner "
    "confirms it in the app (a spot check); do not tell them it is correct. "
)


def _grade_next(mode: str, verdict: str, unnamed_miss: bool) -> str:
    """The `next` line after one grade: what the tutor does with this verdict in this mode."""
    if mode == "mock":
        return MOCK_NEXT
    if unnamed_miss and verdict == "wrong":
        return "Confident miss: ask what went wrong, then pass new_mistake when you re-test."
    if verdict == "correct":
        return "Ask the next question (keepfold_ask), or move on."
    if mode == "sweep":
        return SWEEP_NEXT
    return "Teach the gap briefly, then re-test with a new keepfold_ask."


def _quiz_next(mode: str, right: int, total: int) -> str:
    """The `next` line after a graded batch."""
    if mode == "mock":
        return MOCK_NEXT
    if right == total:
        return MORE_NEXT
    if mode == "sweep":
        return SWEEP_NEXT
    return "Teach the missed items, then re-test."


def _concept_id(fields: dict) -> str:
    """The concept id of an item's `object` (`concept:<id>`)."""
    return fields["object"].split(":", 1)[1]


class StudyTools(ToolHost):
    """keepfold_start, keepfold_ask, keepfold_grade and keepfold_end."""

    def keepfold_start(
        self,
        mode: StartMode = "home",
        topic: str | None = None,
        model: str | None = None,
        minutes: int | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        paper = mode == "mock" and (topic or "").lower().split()[:1] == ["paper"]
        _check_minutes_use(minutes, mode, paper)
        minutes = planner.check_minutes(minutes, planner.PAPER_PRESETS if paper else None)
        s = self.sessions.start(mode, topic, model, adopt=True)
        self.session = s
        self._reset()
        today_s = local_day(s.started)
        events = self._events()  # one read for the fold, the plan and the home forecast gate
        states, mistakes = planner.current_states(self.vault, today_s, self.catalog, events)
        if mode == "home":
            return self._home(s, states, mistakes, today_s, events)
        today = planner.today(
            self.vault, self.catalog, states, now=s.started, mode=mode, topic=topic, events=events
        )
        if minutes and not paper:  # the plan's tail that does not fit goes
            today = planner.fit(today, minutes)
        hide = self._hidden()
        display = self._start_card(
            mode, today, today_s, states=states, mistakes=mistakes, events=events, hide=hide
        )
        extra: dict[str, Any] = {}
        if mode == "week":
            display += self._week_block(extra, s, events, hide)
        if minutes and not paper:
            display += f"\n**Time:** {planner.budget_note(today, minutes)}"
        nxt = START_NEXT[mode]
        if paper:  # a practice paper the assistant writes from `paper`
            minutes = minutes or planner.PAPER_MINUTES
            shown, nxt = self._paper_block(extra, s, states, minutes)
            display += shown
        contract = self._contract(topic, today)
        nxt = _start_next(mode, topic, nxt, contract)
        return {
            "session": s.id,
            "mode": mode,
            "display": display,
            "brief": self._start_brief(mode, s, extra),
            "contract": contract,
            "today": _titled(today),
            **extra,
            "next": nxt,
        }

    def _start_brief(self, mode: str, s, extra: dict) -> str:
        """BRIEF.md for the start card (a mock adds its own brief and a server stamp)."""
        brief = render.brief_text(self._raw("BRIEF.md"))
        if mode != "mock":
            return brief
        # the model has no clock; one server stamp keys every phase
        extra["stamp"] = s.started.astimezone(UTC).strftime("%Y%m%d%H%M%S")
        return MOCK_BRIEF + "\n\n" + brief

    def _start_card(
        self,
        mode: str,
        today: list[dict],
        today_s: str,
        *,
        states: dict,
        mistakes: dict,
        events: list[dict],
        hide: set,
    ) -> str:
        """The start card: today's plan, assessments, open mistakes, deadlines, applications."""
        notes = list(self.vault.iter_notes("mistake"))
        titles = {n.id: str(n.fields.get("title") or n.id) for n in notes}
        # private mistakes and those about a private subject stay off the card
        hush = planner.hidden_mistakes(mistakes, hide)
        open_m = sorted(
            (m for m in mistakes.values() if m.status == "open" and m.id not in hush),
            key=lambda m: (-m.count, m.id),
        )
        return render.start_card(
            mode=mode,
            today=today,
            assessments=planner.assessments(self.vault),
            open_mistakes=[(titles.get(m.id, m.id), m.count) for m in open_m],
            date=today_s,
            deadlines=planner.deadlines(self.vault, today_s),
            overdue=planner.overdue_plans(self.vault, today_s),
            applications=self._applications(today_s),
            next_q=planner.next_question(self.vault, self.catalog, states, today_s, events),
        )

    def _week_block(self, extra: dict, s, events: list[dict], hide: set) -> str:
        """The week's card text; `extra["week"]` gets the week, its confidence and offloading
        mirrors and the forecast check."""
        w = extra["week"] = planner.week_summary(self.vault, self.catalog, now=s.started)
        text = (
            f"\n**This week:** {w['sessions']} sessions · {w['grades']} answers, "
            f"{w['correct']} correct · {len(w['changed'])} concepts moved"
        )
        # display-only, over all answers so far, never fed to scheduling
        w["confidence"] = learning_eval.confidence_mirror(events, self._pc, hide)
        if lines := learning_eval.mirror_lines(w["confidence"]):
            text += "\n**How sure vs how often right** (all answers so far):\n" + "\n".join(
                f"- {line}" for line in lines
            )
        w["offload"] = learning_eval.offload_mirror(events, self._pc, hide)
        w["forecast_check"] = planner.forecast_check(events)
        for line in (
            learning_eval.offload_line(w["offload"]),
            planner.forecast_line(w["forecast_check"]),
        ):
            text += f"\n{line}" if line else ""
        return text

    def _paper_block(self, extra: dict, s, states: dict, minutes: int) -> tuple[str, str]:
        """The practice paper's card text and `next` line; `extra["paper"]` gets its questions."""
        p = extra["paper"] = planner.mock_paper(
            self.vault, self.catalog, states, now=s.started, minutes=minutes
        )
        text = f"\n**Practice paper:** {len(p)} questions, {planner.budget_note(p, minutes)}"
        extra["paper"] = _titled(p)
        return text, PAPER_NEXT if p else PAPER_EMPTY_NEXT

    def _home(
        self, s, states: dict, mistakes: dict, today_s: str, events: list[dict]
    ) -> dict[str, Any]:
        """The lean /keepfold start: a map, the contract's core rules and the preferences."""
        from keepfold import dashboard  # lazy: the brain's imports stay off the server's start

        hide = self._hidden()
        hush = planner.hidden_mistakes(mistakes, hide)
        ranked = self._ranked_domains(states, hide)
        due = self._due_concepts(states, hide, today_s)
        open_loops = sorted(loops.loops(self.vault), key=lambda r: r["loop_type"] == "idea")
        week = planner.week_summary(self.vault, self.catalog, now=s.started)
        moved = [c for c in week["changed"] if c["after"] == "solid" and c["id"] not in hide]
        practiced = [
            c for c in week["changed"] if c["after"] == "practiced" and c["id"] not in hide
        ]
        # past chats to learn from; none on a team server (they are this computer's)
        unlearned = chats.unlearned_count(self._learned()) if self.home_reads else 0
        display = render.home_card(
            domains=[(self._title(d), *n) for d, n in ranked],
            due=[self._title(cid) for cid, _ in due],
            open_mistakes=sum(
                1 for m in mistakes.values() if m.status == "open" and m.id not in hush
            ),
            projects=self._active_projects(),
            loops=_loop_lines(open_loops),
            ideas=[
                r["title"] + (f" \u2014 {r['summary']}" if r["summary"] else "")
                for r in loops.resurface(self.vault, today_s, 2)
            ],
            coming_up=self._coming_up(states, hide, today_s, events, s.started),
            solid=[c["title"] for c in moved if c["before"] != "needs_refresh"],
            back=[c["title"] for c in moved if c["before"] == "needs_refresh"],
            practiced=[c["title"] for c in practiced],
            resolved=len(week["mistakes_resolved"]),
            unconfirmed=(waiting := len(unconfirmed(self.vault, today_s)[0])),
            revisit=[r["id"] for r in loops.follow_ups(self.vault, today_s)],
            edits=self._ambient_edits(s.id),
            unlearned=unlearned,
            undated=self._undated(today_s),
            studies=dashboard.studies(self.vault, events),
            overdue=[p["id"] for p in planner.overdue_plans(self.vault, today_s)],
            late_loops=_late_loops(open_loops, today_s),
            next_stage=[r["id"] for r in self._applications(today_s) if r["why"]],
            taught_unchecked=sum(
                getattr(st, "unchecked", False) for c, st in states.items() if c not in hide
            ),
        )
        return {
            "session": s.id,
            "mode": "home",
            "display": display,
            "unlearned": unlearned,
            "contract": self._contract(None, []),
            "preferences": self._home_preferences(),
            "next": _home_next(unlearned, waiting),
        }

    def _ranked_domains(self, states: dict, hide: set) -> list[tuple[str, list[int]]]:
        """(domain, [in progress, solid, not started, practiced]) for each domain with a visible
        concept, the busiest first; Solid counts checked work only."""
        by_domain: dict[str, list[int]] = {}
        for cid, e in self.catalog.entries.items():
            if e.kind != "concept" or cid in hide:
                continue
            st = levels.state_name(states.get(cid))
            by_domain.setdefault(e.domain, [0, 0, 0, 0])[
                {"solid": 1, "not_started": 2, "practiced": 3}.get(st, 0)
            ] += 1
        return sorted(by_domain.items(), key=lambda kv: (-(kv[1][0] + kv[1][1] + kv[1][3]), kv[0]))

    def _due_concepts(self, states: dict, hide: set, today_s: str) -> list:
        """(concept id, state) for every visible concept due today, those needing a refresh
        first."""
        return sorted(
            (
                (cid, st)
                for cid, st in states.items()
                if cid not in hide and planner.is_due(st, today_s)
            ),
            key=lambda kv: (kv[1].state != "needs_refresh", str(kv[1].next_due or ""), kv[0]),
        )

    def _active_projects(self) -> list[str]:
        """Titles of the active, non-private projects this client's scopes may see."""
        return [
            str(n.fields.get("title") or n.id)
            for n in self.vault.iter_notes("project")
            if n.fields.get("status") == "active"
            and not is_private(n)
            and access.scope_kind(self._scopes(), "project")
        ]

    def _coming_up(
        self, states: dict, hide: set, today_s: str, events: list[dict], now: datetime
    ) -> dict | None:
        """The soonest pending, non-private assessment within planner.WINDOW days, with the
        dashboard's readiness counts (tested concepts that are Solid of those tested) and,
        once calibrated, the recall forecast for its day (before that, `calibrating`)."""
        private = {n.id for n in self.vault.iter_notes("assessment") if is_private(n)}
        up = [
            a
            for a in planner._upcoming(self.vault, datetime.fromisoformat(today_s).date())
            if a["days"] <= planner.WINDOW and a["id"] not in private
        ]
        if not up:
            return None
        tested = [c for c in planner._weights(self.catalog, up[0]["tests"]) if c not in hide]
        self._store_forecast(up[0], states, events)
        # the recall forecast joins the Solid count only once MIN_PAIRS cold forecasts with
        # history show it beats the base rate
        pairs, ok = learning_eval.calibrated(events, self._pc)
        return {
            **up[0],
            "total": len(tested),
            "more": len(up) - 1,
            "solid": sum(levels.state_name(states.get(c)) == "solid" for c in tested),
            "practiced": sum(levels.state_name(states.get(c)) == "practiced" for c in tested),
            "forecast": planner.recall_on_day(self.vault, self.catalog, states, up[0], now)
            if ok
            else None,
            "calibrating": None if ok else {"n": pairs, "need": learning_eval.MIN_PAIRS},
        }

    def _store_forecast(self, assessment: dict, states: dict, events: list[dict]) -> None:
        """Log the test's forecast (checked Solid only) the first time its day is within the
        window, once per test; the result logged later is checked against it."""
        if planner.has_forecast(events, assessment["id"]):
            return
        if payload := planner.forecast_payload(self.vault, self.catalog, states, assessment):
            self._append("log", {"object": f"assessment:{assessment['id']}", "payload": payload})

    def _applications(self, today_s: str) -> list[dict]:
        """The placement pipeline (planner.applications) this client may see: none without the
        career scope, and no eligibility (read from me/profile) without the profile's."""
        scopes = self._scopes()
        if not access.scope_kind(scopes, "application"):
            return []
        rows = planner.applications(self.vault, today_s)
        if access.scope_page(scopes, "profile"):
            return rows
        return [{**r, "eligibility": None} for r in rows]

    def _undated(self, today_s: str) -> list[str]:
        """Non-private tests that need a date or a result (planner.unsettled): the exam clock
        skips them until one goes in. `unknown` outcomes are never listed."""
        return [r["id"] for r in planner.unsettled(planner.assessments(self.vault), today_s)]

    def _ambient_edits(self, sid: str) -> list[dict]:
        """Sessions outside a /keepfold study mode that patched the teaching contract or
        the profile since the previous home start, latest first."""
        found: dict[str, dict] = {}
        for e in self.log.iter_events():
            if e.get("kind") == "open" and e.get("mode") == "home" and e.get("session") != sid:
                found = {}
            p = e.get("payload") if e.get("kind") == "change" else None
            c = p.get("change") if isinstance(p, dict) else None
            if (
                isinstance(c, dict)
                and c.get("tool") == "patch"
                and c.get("kind") == "me"
                and c.get("id") in WATCHED_PAGES
                and e.get("mode") not in STUDY_MODES
                and SESSION_RE.match(str(e.get("session")))
            ):
                r = found.setdefault(e["session"], {"session": e["session"], "pages": []})
                r["day"] = e.get("day", "")
                if WATCHED_PAGES[c["id"]] not in r["pages"]:
                    r["pages"].append(WATCHED_PAGES[c["id"]])
        return sorted(found.values(), key=lambda r: r["day"], reverse=True)

    def _contract(self, topic: str | None, today: list[dict]) -> str:
        """The teaching contract, domain overrides scoped to the topic and today's top 5; ""
        for a client that may not get the page (private, or outside its profile)."""
        if "teaching-contract" in self._withheld():
            return ""
        ids = [i["id"] for i in today[:5] if i.get("id")]
        if topic:
            with contextlib.suppress(VaultError):
                ids.append(self.catalog.resolve(topic, ("concept", "area", "domain")))
        return prime.contract(
            self.vault, {self.catalog.entries[i].domain for i in ids if i in self.catalog.entries}
        )

    def _home_preferences(self) -> str:
        """Personality + preferences as keepfold_context(scope="all") builds them, capped alike."""
        parts: list[str] = []
        self._personality_prefs("all", prime.putter(parts, [CONTEXT_MAX]), nag=True)
        return "\n\n".join(parts)

    def keepfold_ask(
        self,
        concept: str,
        item_type: ItemType,
        question: str,
        *,
        answer_key: str | None = None,
        problem: str | None = None,
        also: list[str] | None = None,
        targets_mistakes: list[str] | None = None,
        variant_of: str | None = None,
        key: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        hide = self._hidden()
        fields = self._item_fields(
            concept=concept,
            question=question,
            item_type=item_type,
            problem=problem,
            also=also,
            hide=hide,
        )
        cid = _concept_id(fields)
        if answer_key is not None:
            fields["answer_key"] = answer_key
        if targets_mistakes:
            fields["targets_mistakes"] = targets_mistakes
        if variant_of:
            self._check_variant_of(variant_of, cid)
            fields["variant_of"] = variant_of
        events = self._events()
        p = levels.predicted_p(events, cid, self._now(), self._pc)
        ev = self._append("ask", fields, key, predicted_p=p)
        hint = self.sessions.note("asked", cid)
        self.pending.add(ev["id"])
        nxt = ASK_NEXT + hint + self._ask_nudges(cid, question, targets_mistakes, events, hide)
        # predicted_p stays on the event only; showing it to the tutor anchors grading
        return {"item_id": ev["id"], "next": nxt}

    def _check_variant_of(self, item_id: str, cid: str) -> None:
        """`variant_of` must name a live ask this client may see on the same concept; a
        graded original is fine (a probe transforms a question already passed)."""
        for ev in live(self.log.iter_events()):
            if ev["id"] == item_id and ev.get("kind") == "ask":
                if ev.get("object") == f"concept:{cid}" and self._sees(cid):
                    return
                break
        raise invalid(  # one message for unknown, private and other-concept ids: no oracle
            f"variant_of '{item_id}' is not an item id of this concept; pass the item_id of "
            "the question this one transforms (keepfold_ask on the same concept)."
        )

    def _ask_nudges(
        self, cid: str, question: str, targets_mistakes: list[str] | None, events: list, hide: set
    ) -> str:
        """What the tutor is told after an ask: keep the question short, and the open or
        linked mistakes it could target in a later ask."""
        nxt = ""
        if len(question) > ASK_LONG or question.count("?") >= 2:
            nxt += ASK_FOCUS
        open_m = [
            m
            for m in getattr(self._fold(events).get(cid), "open_mistakes", None) or []
            if self._sees(m, hide)
        ]
        if open_m and not targets_mistakes:
            nxt += f" Open mistakes here: {', '.join(open_m)}; target them in a later ask."
        if not targets_mistakes and (traps := self._trap_notes(cid, open_m)):
            nxt += (
                f" Mistake notes linked here: {', '.join(traps)}; ask one as a trap "
                "in a later ask (targets_mistakes)."
            )
        return nxt

    def _trap_notes(self, cid: str, open_m: list[str]) -> list[str]:
        """Imported mistake notes linked to the concept that no grade has opened yet."""
        idx = self.index
        idx.refresh()
        return sorted(
            m
            for m in idx.linked_mistakes(cid)
            if m not in open_m
            and ID_RE.fullmatch(m)
            and idx._notes.get(m, {}).get("kind") == "mistake"
        )[:ASK_TRAPS]

    def keepfold_grade(
        self,
        learner_answer: str | None = None,
        *,
        item_id: str | None = None,
        concept: str | None = None,
        question: str | None = None,
        item_type: ItemType | None = None,
        problem: str | None = None,
        also: list[str] | None = None,
        verdict: Verdict | None = None,
        confidence: int | None = None,
        hints: int = 0,
        mistakes: list[str] | None = None,
        new_mistake: dict | None = None,
        targets_mistakes: list[str] | None = None,
        key: str | None = None,
        items: list[dict[str, Any]] | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        if items is not None:  # a batch: concept and key apply to the call, the rest per item
            per_item = (learner_answer, item_id, question, item_type, problem, also, verdict)
            _check_batch_call(hints, *per_item, confidence, mistakes, new_mistake, targets_mistakes)
            return self._quiz_result(items, concept, key)
        if learner_answer is None:
            raise invalid("learner_answer is required (or items for a batch).")
        covered = self._bisect_items(item_id, concept, also) if flags.study_bisect() else None
        fields, answer_key, problem_ref = self._graded_item(
            item_id,
            concept=concept,
            question=question,
            item_type=item_type,
            problem=problem,
            also=also,
        )
        cid = _concept_id(fields)
        fields["learner_answer"] = learner_answer
        disputed = self._graded(fields, learner_answer, verdict, answer_key)
        fields["hints"] = hints
        if confidence is not None:
            fields["confidence"] = confidence
        if targets_mistakes:  # a grade with no ask; the fold unions it with an ask's
            fields["targets_mistakes"] = targets_mistakes
        mistakes = list(mistakes or [])
        # never lose evidence: a confident miss without a named mistake is recorded, then nudged
        unnamed_miss = (
            fields["verdict"] == "wrong" and confidence == 4 and not mistakes and not new_mistake
        )
        _check_fields({**fields, "mistakes": mistakes})  # validate before a note is created
        out = self._new_mistake(cid, new_mistake, mistakes) if new_mistake else {}
        if mistakes:
            fields["mistakes"] = list(dict.fromkeys(mistakes))
        events = self._events()
        p = levels.predicted_p(events, cid, self._now(), self._pc)
        ev = self._append("grade", fields, key, predicted_p=p)
        out |= self._released(problem_ref)
        res = self._grade_result(
            cid, ev, events, item_id, out, unnamed_miss=unnamed_miss, disputed=disputed
        )
        if covered and self.live_session.mode != "mock":
            self._bisect_step(res, covered, ev["verdict"], ev["id"])
        return res

    def _bisect_items(self, item_id, concept, also) -> list[str]:
        """The concept ids a single grade covers (`study.bisect` only), the ask's or the call's."""
        if item_id:
            ask, hide = self._ask_event(item_id), self._hidden()
            ids = (ask["object"], *ask.get("also", []))  # `also` is not hidden with the object
            return [i for i in ids if self._sees(i.partition(":")[2], hide)]
        if concept:
            hide = self._hidden()
            return [f"concept:{self._concept(c, hide)}" for c in [concept, *(also or [])]]
        return []

    def _bisect_step(self, out: dict, items: list[str], verdict: str, ev_id: str) -> None:
        """`study.bisect`: a wrong answer on a several-concept item starts a narrowing; a grade
        on the probe's concepts feeds it. The next probe or the weak concept goes on `out`. A
        keyed retry returns the first event: its step is not run twice, its lines are repeated."""
        if (seen := self.bisect_seen) and seen[0] == ev_id:
            out.update(seen[1])
            out["next"] += seen[2]
            return
        extra, tail = self._bisect_lines(items, verdict)
        self.bisect_seen = (ev_id, extra, tail)
        out.update(extra)
        out["next"] += tail

    def _bisect_lines(self, items: list[str], verdict: str) -> tuple[dict, str]:
        """Run the grade through the state machine: (the reply's new fields, the `next` text)."""
        b = self.bisect
        if b and b.probe and sorted(items) == sorted(f"concept:{c}" for c in b.probe):
            b.record(verdict == "correct")
        elif verdict == "wrong" and len(set(items)) > 1:
            b = self.bisect = Bisect([i.partition(":")[2] for i in items])
        else:
            return {}, ""
        if b.culprit:
            return (
                {"bisect_culprit": b.culprit},
                f" Weak concept found by probing: {b.culprit}. Teach it, then re-test.",
            )
        if (probe := b.probe) is not None:  # no culprit yet, so the next probe is set
            first, *rest = probe
            return (
                {"bisect_probe": probe},
                f" Several concepts sat behind this miss. Ask one short probe over only "
                f"{', '.join(probe)} (keepfold_ask concept={first}"
                f"{', also=' + str(rest) if rest else ''}), then grade it.",
            )
        return {}, ""

    def _graded_item(
        self, item_id, *, concept, question, item_type, problem, also
    ) -> tuple[dict, Any, str | None]:
        """The fields of the item a single grade is for, the ask's answer key (None when the
        grade has no ask) and the `problem:<id>` it is on, if any: by `item_id` from keepfold_ask,
        else by concept and question."""
        if item_id:
            ask = self._ask_event(item_id)
            return (
                {"object": ask["object"], "ref": item_id},
                ask.get("answer_key"),
                ask.get("problem"),
            )
        if concept and question:
            fields = self._item_fields(
                concept=concept, question=question, item_type=item_type, problem=problem, also=also
            )
            return fields, None, fields.get("problem")
        if concept or question:  # half an item is a malformed call, not a missing ask
            raise invalid("Pass item_id from keepfold_ask, or both concept and question.")
        raise VaultError(
            "ask_first",
            "Nothing to grade yet. Ask the question first (keepfold_ask), then grade the answer "
            "with its item_id; or pass concept and question.",
        )

    def _released(self, problem_ref: str | None) -> dict[str, Any]:
        """`{released: ...}`: the Solution, rubric and past mistakes of the problem a grade was
        on, which a read held back until this attempt (unlock.py); {} when it has none."""
        pid = (problem_ref or "").partition("problem:")[2]
        n = self.index._notes.get(pid)
        if not n or n["kind"] != "problem" or not unlock.is_held(n["body"]):
            return {}
        mistakes = self.index.linked_mistakes(pid)
        text = _wrap(pid, unlock.split(n["body"])[1].strip())
        return {"released": {"problem": pid, "text": text, "mistakes": mistakes}}

    def _grade_result(
        self,
        cid: str,
        ev: dict,
        events: list,
        item_id: str | None,
        out: dict,
        *,
        unnamed_miss: bool,
        disputed: bool = False,
    ) -> dict[str, Any]:
        """The answer to a grade just written: the state before and after, a display line and
        the `next` line. `out` carries the mistake the call just made, if any."""
        prior = [e for e in events if e["id"] != ev["id"]]  # a retry's grade is in events
        before, after = self._fold(prior), self._fold([*prior, ev])
        hint = self.sessions.note("graded", cid)
        self.pending.discard(item_id)
        self.taught.pop(cid, None)
        state = self._state(after, cid)
        note = levels.gap_note(after.get(cid))
        out = {
            "state_before": self._state(before, cid),
            "state_after": state,
            "display_line": self._line(cid, state) + (f" · {note}" if note else ""),
            **out,
        }
        if ev.get("model_verdict"):
            out["verdict"] = ev["verdict"]
        out["next"] = self._next(_grade_next(self.live_session.mode, ev["verdict"], unnamed_miss))
        if disputed and (ev.get("grader") or {}).get("client") != levels.APP_CLIENT:
            # the key did not match: partial in the fold until the owner's click says yes
            out["awaiting_confirmation"] = True
            out["display_line"] += " · waiting for the learner to confirm"
            out["next"] = DISPUTED_NEXT + out["next"]
        if out.get("similar_mistakes"):
            out["next"] += (
                f" Similar mistakes exist ({', '.join(out['similar_mistakes'])}); "
                "if one is the same pattern, tag later answers with its id instead."
            )
        out["next"] += hint
        return out

    def _new_mistake(self, cid: str, spec: dict, mistakes: list[str]) -> dict[str, Any]:
        """Mint the mistake a grade names; its id joins `mistakes` (in place) and the answer
        names it and any similar ones."""
        mid, similar = self._mint_mistake(cid, spec)
        mistakes.append(mid)
        return {"mistake": mid, **({"similar_mistakes": similar} if similar else {})}

    def _mint_mistake(self, cid: str, spec: dict) -> tuple[str, list[str]]:
        """Create a mistake note for `cid` unless that exact id exists; return (id, similar ids)."""
        title, why = str(spec.get("title") or "").strip(), str(spec.get("why") or "").strip()
        if len(why) > WHY_MAX:
            raise invalid(f"new_mistake.why is {len(why)} characters; keep it to {WHY_MAX}.")
        if not page_slug(title):
            raise invalid("new_mistake.title needs at least one letter or digit.")
        domain = self.catalog.entries[cid].domain if cid in self.catalog.entries else ""

        def full(s: str) -> str:
            return (f"{domain}.{s}" if domain else s)[:81].rstrip("-.")

        mid = full(existing_id(title, lambda s: self.vault.path_for("mistake", full(s)).is_file()))
        self.index.refresh()
        similar = [h["id"] for h in self.index.find(title, "mistake", 4) if h["id"] != mid][:3]
        if self.vault.path_for("mistake", mid).is_file():
            return mid, similar
        self.vault.create_note(
            "mistake",
            mid,
            {"title": title, "concepts": [f"[[{cid}]]"]},
            f"# {title}\n\n## Pattern\n{why}\n\n## Fix\n\n## Seen\n",
        )
        self.sessions.note("added", change={"tool": "add", "id": mid, "kind": "mistake"})
        self.new_mistakes.append(title)
        return mid, similar

    def _quiz_result(
        self, items: list[dict[str, Any]], concept: str | None, key: str | None
    ) -> dict[str, Any]:
        """Grade a batch: every item is checked before anything is written, then all are."""
        if not 1 <= len(items) <= QUIZ_MAX:
            raise invalid(f"Send 1 to {QUIZ_MAX} items.")
        hide = self._hidden()
        disputed: list[int] = []  # numbers of the items a key did not match but the model passed
        batch = [self._quiz_item(i, it, concept, hide, disputed) for i, it in enumerate(items, 1)]
        events = self._events()
        new = self._append_batch(batch, events, key)
        ids = {e["id"] for e in new}
        prior = [e for e in events if e["id"] not in ids]  # a retry's grades are in events
        before, after = self._fold(prior), self._fold([*prior, *new])
        hint = ""
        for f in batch:
            cid = _concept_id(f)
            hint += self.sessions.note("graded", cid)
            self.pending.discard(f.get("ref"))
            self.taught.pop(cid, None)
        per = [
            {"id": c, "state_before": self._state(before, c), "state_after": self._state(after, c)}
            for c in dict.fromkeys(_concept_id(f) for f in batch)
        ]
        right = sum(f["verdict"] == "correct" for f in batch)
        mode = self.live_session.mode
        if (
            mode != "mock"
            and not self.asked_confidence  # how sure: asked on 2 mock phases only
            and all(f.get("confidence") is None for f in batch)
        ):
            self.asked_confidence = True
            hint += " Next time, collect how sure (1-4) per question."
        out = {
            "recorded": len(batch),
            "per_concept": per,
            "display": self._quiz_card(right, len(batch), per, after),
            "next": self._next(_quiz_next(mode, right, len(batch))) + hint,
        }
        if disputed and self.sessions.client != levels.APP_CLIENT:
            out["awaiting_confirmation"] = disputed
            out["next"] = DISPUTED_NEXT + f"Items: {disputed}. " + out["next"]
        return out

    def _quiz_item(
        self, i: int, it: Any, concept: str | None, hide: set, disputed: list[int]
    ) -> dict:
        """The checked fields of batch item number `i`."""
        if not isinstance(it, dict):
            raise invalid(f"Item {i} must be an object.")
        if it.get("item_id"):
            ask = self._ask_event(it["item_id"])
            fields = {"object": ask["object"], "ref": it["item_id"]}
            answer_key = ask.get("answer_key")
        else:
            name = it.get("concept") or concept
            if not name:
                raise invalid(f"Item {i} has no concept; pass concept on the item or the call.")
            fields = self._item_fields(
                concept=name,
                question=str(it.get("question", "")),
                item_type=it.get("item_type"),
                hide=hide,
            )
            answer_key = None
        answer = str(it.get("answer", ""))
        fields["learner_answer"] = answer
        verdict = it.get("verdict")
        if verdict is None and isinstance(it.get("correct"), bool):
            verdict = "correct" if it["correct"] else "wrong"
        if self._graded(fields, answer, verdict, answer_key):
            disputed.append(i)
        for name in ("confidence", "hints", "mistakes"):
            if it.get(name) is not None:
                fields[name] = it[name]
        _check_fields(fields)  # the whole batch is valid before anything is written
        return fields

    def _append_batch(self, batch: list[dict], events: list, key: str | None) -> list[dict]:
        """Append one grade event per item under one lock; item i takes the key `<key>:<i>`."""
        now = self._now()
        new = []
        with self.vault.lock():
            for i, fields in enumerate(batch, 1):
                p = levels.predicted_p(events, _concept_id(fields), now, self._pc)
                key_i = None if key is None else f"{key}:{i}"
                new.append(self._append("grade", fields, key_i, predicted_p=p))
        return new

    def _quiz_card(self, right: int, total: int, per: list[dict], after: dict) -> str:
        """The quiz's display text: the score, then one line per concept that moved."""
        lines = [f"Quiz: {right}/{total} correct"]
        for p in per:
            note = levels.gap_note(after.get(p["id"]))
            lines.append(
                f"- {self._shown(p['id'])} "
                f"{levels.GLYPH[p['state_before']]} → {levels.GLYPH[p['state_after']]} "
                f"{levels.LABEL[p['state_after']]}" + (f" · {note}" if note else "")
            )
        return "\n".join(lines)

    def keepfold_end(self, summary: str = "", ctx: Context | None = None) -> dict[str, Any]:
        new_mistakes = list(self.new_mistakes)
        res = self.sessions.close(summary)
        self._reset()
        display = render.end_card(
            counts=res["counts"],
            moved=res["moved"],
            unchecked=[u["title"] for u in res["unchecked"]],
            new_mistakes=new_mistakes,
            next_items=res["today"],
            plan_cleared=not res["today"],
            duration_min=res["minutes"],
            changes=res["changes"],
            not_committed=res.get("not_committed", []),
        )
        return {
            "display": display,
            "counts": res["counts"],
            "unchecked": [u["id"] for u in res["unchecked"]],
            "commit": res["commit"],
            "not_committed": res.get("not_committed", []),
            "next": "session closed",
        }
