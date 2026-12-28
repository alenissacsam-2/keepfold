"""keepfold_log: one thing that happened, as an event, a journal line or a ledger entry.

Each `kind` (touch, taught, self_report, assessment_result, problem_status, journal, chat turns,
the harvest and chat ledgers, void and others) has one `_log_*` method that checks its payload.
The server stamps `id`, `ts`, `day`, `source`, `predicted_p` and `grader.client`; none of them is
read from the payload. Also here: the //tags a user turn carries and the //off switch. A mixin of
`keepfold.tools.keepfold.Keepfold`; every write goes through `keepfold.vault` or the event log.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Literal, TypeGuard

from keepfold import (
    chats,
    claims,
    delta,
    learning_eval,
    levels,
    loops,
    planner,
    prime,
    render,
    retrieval,
    tags,
    voice,
    xray,
)
from keepfold.catalog import KINDS as CATALOG_KINDS
from keepfold.catalog import existing_id, inbox_add, page_slug, slugify
from keepfold.events import (
    check_assessment_result,
    lesson_outcome_payload,
    local_day,
    log_assessment,
    void_event,
)
from keepfold.prime import teacher
from keepfold.prime_hook import ASK_FRESH, ASKED, OFF, OFF_LINE, asks_reflect
from keepfold.skill_use import skill_use_payload
from keepfold.tools import prime_teacher
from keepfold.tools.framing import _pin_day, _same_company, served_title
from keepfold.tools.hints import MORE_NEXT, TAGS_NEXT
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    ASSESSMENT_KINDS,
    QUESTION_MAX,
    STUCK_TITLE,
    TOUCH_MAX,
    VERDICTS,
    WHY_MAX,
)
from keepfold.vault import ENUMS, ID_RE, VaultError, invalid, is_private

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


@dataclass
class _Logged:
    """What one `keepfold_log` kind wrote: the line to show, the concept it concerns (None:
    none, or one parked in the inbox) and the extra result fields (the new row's `id`)."""

    line: str
    cid: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _is_id_list(value: Any, most: int, least: int = 0) -> TypeGuard[list[str]]:
    """`value` is a list of `least` to `most` page ids."""
    return (
        isinstance(value, list)
        and least <= len(value) <= most
        and all(isinstance(x, str) and ID_RE.fullmatch(x) for x in value)
    )


def _check_hints(hints: Any) -> None:
    """`hints` (None: none given) is a whole number from 0 to 3."""
    if hints is not None and (
        isinstance(hints, bool) or not isinstance(hints, int) or not 0 <= hints <= 3
    ):
        raise invalid("hints must be a whole number from 0 to 3.")


def _concept_id(obj: str) -> str | None:
    """The concept id of a log object ('concept:<id>'); None for one parked in the inbox."""
    return obj.split(":", 1)[1] if obj.startswith("concept:") else None


def _journal_text(payload: dict) -> str:
    """A journal line's words (a <private> span dropped) with its mood and energy, 1 to 5."""
    text = " ".join(chats.drop_private(str(payload.get("text") or "")).split())
    if not text:
        raise invalid("journal needs payload.text.")
    for name in ("mood", "energy"):
        v = payload.get(name)
        if v is None:
            continue
        if type(v) is not int or not 1 <= v <= 5:
            raise invalid(f"{name} must be a whole number from 1 to 5.")
        text += f" · {name} {v}"
    return text


def _backdated(date_text: Any, text: str, day: str, hhmm: str) -> tuple[str, str, str]:
    """(text, day, hh:mm) of a journal line written for `date_text`, 2000-01-01 to today (`day`);
    a line for another day says when it was added and has no time."""
    if (
        not (isinstance(date_text, str) and len(date_text) == 10 and loops.parse_day(date_text))
        or not "2000-01-01" <= date_text <= day
    ):
        raise invalid("date must be YYYY-MM-DD, from 2000-01-01 to today.")
    if date_text == day:
        return text, day, hhmm
    return f"{text} (added {day})", date_text, "—"


class LogTools(ToolHost):
    """keepfold_log, `_tags` and `_tag`."""

    # -- the tool ---------------------------------------------------------------------------

    def keepfold_log(
        self,
        kind: Literal[
            "assessment_result",
            "self_report",
            "taught",
            "stuck",
            "problem_status",
            "capture",
            "journal",
            "chat_saved",
            "resurfaced",
            "need",
            "need_skip",
            "chat_learned",
            "reconfirm",
            "voice_sample",
            "touch",
            "harvested",
            "void",
            "spot_check",
            "chat_turn",
            "lesson_outcome",
            "skill_use",
        ],
        payload: dict[str, Any],
        key: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Record one thing that happened: a kind's `payload` becomes an event, a journal line
        or a ledger entry, with the server stamping its id, day, source and grader."""
        if kind in ("access", "retrieval", "cited", "revealed"):  # written by the server only
            raise invalid(f"{kind} entries are written by the server; they cannot be logged.")
        if not isinstance(payload, dict):
            raise invalid("payload must be an object.")
        if kind in ("need", "need_skip"):  # an old client's call; old events still load
            raise invalid(
                f"keepfold_log kind '{kind}' was removed (21 Nov 2026); nothing was "
                "written. Say the missing fact in one line instead."
            )
        if kind in (own_result := self._own_results(payload, key)):
            return own_result[kind]()
        logged = self._log_kind(kind, payload, key)
        hint = self.sessions.note("logged", logged.cid, log_kind=kind)
        plan = self._plan_line_next() if kind == "assessment_result" else ""
        return {
            "recorded": 1,
            **logged.extra,
            "display_line": logged.line,
            "next": self._next(MORE_NEXT) + hint + plan,
        }

    def _own_results(
        self, payload: dict, key: str | None
    ) -> dict[str, Callable[[], dict[str, Any]]]:
        """The kinds that answer with a result of their own, not the common one."""
        return {
            "void": lambda: self._void(payload),  # cancels one earlier event
            "journal": lambda: self._log_journal(payload),  # a note: no event, never in levels
            "touch": lambda: self._log_touch(payload, key),  # a repeat in a session writes nothing
            "harvested": lambda: self._log_harvested(payload, key),  # a retried key writes nothing
            "chat_turn": lambda: self._log_chat_turn(payload),  # the live chat log: no event
        }

    def _log_kind(self, kind: str, payload: dict, key: str | None) -> _Logged:
        """Write the row for `kind` and say what was written; a kind with no handler of its own
        is a problem status."""
        handlers = {  # each returns the line to show, or a _Logged when it has more to say
            "assessment_result": lambda: self._log_assessment(payload, key),
            "self_report": lambda: self._log_self_report(payload, key),
            "taught": lambda: self._log_taught(payload, key),
            "stuck": lambda: self._log_stuck(payload, key),
            "capture": lambda: self._log_capture(payload),
            "chat_saved": lambda: self._log_chat_saved(payload, key),
            "resurfaced": lambda: self._log_resurfaced(payload, key),
            "chat_learned": lambda: self._log_chat_learned(payload, key),
            "reconfirm": lambda: self._log_reconfirm(payload, key),
            "spot_check": lambda: self._log_spot_check(payload, key),
            "lesson_outcome": lambda: self._log_lesson_outcome(payload, key),
            "skill_use": lambda: self._log_skill_use(payload, key),
            "voice_sample": lambda: self._log_voice_sample(payload),
        }
        logged = handlers.get(kind, lambda: self._log_problem(payload, key))()
        return logged if isinstance(logged, _Logged) else _Logged(logged)

    # -- kinds that name a concept ------------------------------------------------------------

    def _log_self_report(self, payload: dict, key: str | None) -> _Logged:
        """The learner's own verdict on a concept; the server stamps `source` and `predicted_p`."""
        if payload.get("verdict") not in VERDICTS:
            raise invalid("self_report needs verdict: correct, partial or wrong.")
        _check_hints(payload.get("hints"))
        question = payload.get("question")
        if question is not None and (not isinstance(question, str) or len(question) > QUESTION_MAX):
            raise invalid(f"question must be text of {QUESTION_MAX} characters or fewer.")
        obj, made = self._log_concept(payload, "self_report")  # after the checks: it may create
        cid = _concept_id(obj)
        pl = {"kind": "self_report", "concept": obj.split(":", 1)[1], "verdict": payload["verdict"]}
        for name in ("hints", "note", "question"):
            if payload.get(name) is not None:
                pl[name] = payload[name]
        predicted = None
        if cid:  # server-stamped like ask and grade, so eval learning can pair it
            # _events also refreshes self._pc, read next
            predicted = levels.predicted_p(self._events(), cid, self._now(), self._pc)
        self._append(
            "log", {"object": obj, "payload": pl}, key, predicted_p=predicted, source="self"
        )
        name = self._shown(cid) if cid else render.esc(payload["concept"])
        return self._concept_logged(f"{name}: {payload['verdict']}", cid, made)

    def _log_taught(self, payload: dict, key: str | None) -> _Logged:
        """A concept the AI app taught, not yet checked."""
        summary = str(payload.get("summary") or "")
        if len(summary) > 300:
            raise invalid("summary must be 300 characters or fewer.")
        area = self._parent_area(payload.get("parent"))
        track = self._open_track(payload.get("track"))
        obj, made = self._log_concept(payload, "taught", area)  # after the checks: it may create
        cid = _concept_id(obj)
        pl = {"kind": "taught", **({"summary": summary} if summary else {})}
        if track and cid:
            pl["track"] = track
        self._append("taught", {"object": obj, "payload": pl}, key)
        retrieval.cite_links(self.vault, self.sessions.client, summary, "taught")
        if cid:
            t = self._title(cid)
            self.taught[cid] = served_title(cid, t, shown=t)  # `next` names it
            if self._chat:  # shortcut: only a chat this server logs counts turns; upgrade for hooks
                vars(self).setdefault("_exit_due", {})[cid] = (
                    self._chat[0],
                    self._chat_turns(self._chat[0]),
                )
            if track:
                self._add_step(track, cid, t)
            if summary:
                self._note_lesson(cid, summary)
        name = self._shown(cid) if cid else render.esc(payload["concept"])
        return self._concept_logged(f"Taught, not yet checked: {name}", cid, made)

    def _note_lesson(self, cid: str, summary: str) -> None:
        """The lesson's summary, dated, under the concept page's `## Notes` (text, never a number),
        so the page holds what was taught. The event is already written: a page that refuses the
        line (no Notes heading, too big, a secret) must not fail the log."""
        line = f"{local_day(self._now())}: {' '.join(summary.split())}"
        try:
            self.vault.append_to_section("concept", cid, "Notes", line)
        except VaultError:
            logging.getLogger(__name__).warning(
                "taught summary not noted on %s", cid, exc_info=True
            )

    def _log_stuck(self, payload: dict, key: str | None) -> _Logged:
        """Where the student is confused: an event on the concept and a mistake page linked to
        it (the page a grade's `new_mistake` makes). The fold does not count it open yet."""
        why = " ".join(str(payload.get("why") or "").split())
        if not why:
            raise invalid("stuck needs payload.why: what the student is stuck on, in one line.")
        if len(why) > WHY_MAX:
            raise invalid(f"why is {len(why)} characters; keep it to {WHY_MAX}.")
        obj, made = self._log_concept(payload, "stuck")  # after the checks: it may create
        cid = _concept_id(obj)
        if cid is None:
            return self._concept_logged("Stuck", cid, made)
        mid, _ = self._mint_mistake(cid, {"title": why[:STUCK_TITLE].rstrip(), "why": why})
        pl = {"kind": "stuck", "why": why, "mistake": mid}
        self._append("log", {"object": obj, "payload": pl}, key)
        return self._concept_logged(f"Stuck on {self._shown(cid)}, noted as {mid}", cid, made)

    def _parent_area(self, parent: Any) -> str | None:
        """The area id for a `parent` (None: none given): an area as it is, a domain as its area
        with most concepts. A hidden or unknown id fails like an unknown one."""
        if parent is None:
            return None
        if not isinstance(parent, str):
            raise invalid("parent must be an area or domain id.")
        pid = self.catalog.resolve(parent, ("area", "domain"), skip=self._hidden())
        if self.catalog.entries[pid].kind == "area":
            return pid
        entries = self.catalog.entries.values()
        areas = Counter({e.id: 0 for e in entries if e.kind == "area" and e.domain == pid})
        areas.update(e.parent for e in entries if e.kind == "concept" and e.parent in areas)
        if not areas:
            raise invalid(f"Domain {pid} has no area; add one with keepfold_add kind area.")
        return areas.most_common(1)[0][0]

    def _open_track(self, track: Any) -> str | None:
        """The id of a visible track named by `track` (None: none given); else unknown_id."""
        if track is None:
            return None
        if not isinstance(track, str) or not ID_RE.fullmatch(track):
            raise invalid("track must be a track page id.")
        if track in self._hidden() or is_private(self.vault.read("track", track)):
            raise VaultError("unknown_id", f"No track note '{track}'; check the id with find.")
        return track

    def _add_step(self, track: str, cid: str, title: str) -> None:
        """Append `- [ ] [[cid]] title` under the track's ## Steps unless the page links it."""
        with self.vault.lock():  # two lessons logged at once must not both add the step
            if f"[[{cid}]]" not in self.vault.read("track", track).body:
                self.vault.append_to_section("track", track, "Steps", f"- [ ] [[{cid}]] {title}")

    def _concept_logged(self, line: str, cid: str | None, made: bool) -> _Logged:
        """`line` for a row about concept `cid` (None: parked in the inbox), saying where a
        concept `made` by this call went."""
        if cid is None:
            return _Logged(line + " (added to inbox.md, not linked to a concept)")
        if not made:
            return _Logged(line, cid)
        entry = self.catalog.entries[cid]
        where = " › ".join(self._shown(i) for i in (entry.domain, entry.parent) if i)
        return _Logged(f"Created {self._shown(cid)} under {where}. " + line, cid, {"id": cid})

    def _log_concept(self, payload: dict, what: str, parent: str | None = None) -> tuple[str, bool]:
        """(object, created): 'concept:<id>' for a known or newly made concept (_link_names; a
        new one goes under area `parent`), else 'inbox:<slug>' (a secret or hidden name, parked
        in inbox.md). A name too long to be a concept is an error, never parked."""
        from keepfold.safety_net import NAME_CHARS, NAME_WORDS

        if not payload.get("concept"):
            raise invalid(f"{what} needs payload.concept.")
        [(name, cid, made)] = self._link_names(
            [payload["concept"]],
            text=str(payload.get("summary") or payload.get("note") or ""),
            parent=parent,
        )
        if cid:
            return f"concept:{cid}", made
        if len(name) > NAME_CHARS or len(name.split()) > NAME_WORDS:
            raise invalid(
                f"A concept name has at most {NAME_CHARS} characters and {NAME_WORDS} words; "
                f"this one has {len(name)} and {len(name.split())}. Use a short name and put "
                "the rest in summary."
            )
        return inbox_add(self.vault, name, f"keepfold_log {what}"), False

    def _log_resurfaced(self, payload: dict, key: str | None) -> str:
        """The ideas the AI app showed again."""
        ids = payload.get("ids")
        if not _is_id_list(ids, 20, 1):
            raise invalid("resurfaced needs payload.ids: 1 to 20 page ids.")
        for page in ids:
            self._refuse_unseen(page)
        self._append("log", {"payload": {"kind": "resurfaced", "ids": ids}}, key)
        return f"Recorded {len(ids)} resurfaced"

    def _log_lesson_outcome(self, payload: dict, key: str | None) -> str:
        """An app's verdict on a playbook it used (source tutor; the owner's CLI is
        external)."""
        self._refresh_index()
        pl = lesson_outcome_payload(self.vault, payload, hidden=self.index._private)
        self._append("log", {"payload": pl}, key)
        return f"Lesson outcome: {render.esc(pl['playbook'])} {pl['verdict']}"

    def _log_skill_use(self, payload: dict, key: str | None) -> str:
        """The names of the skills, tools and agents an app used on one task."""
        self._refresh_index()
        pl = skill_use_payload(self.vault, payload, hidden=self.index._private)
        self._append("log", {"payload": pl}, key)
        return f"Skill use: {len(pl['used'])} logged"

    def _log_voice_sample(self, payload: dict) -> _Logged:
        """A writing sample goes to voice/, not the event log. `via` is server-stamped
        (voice.fields keeps only its own keys): as_me says an AI app logged it, as the user's CLI
        import (no `via`) is the user's own."""
        sample_id = voice.add(
            self.vault, voice.SAMPLES, [{**voice.fields(payload), "via": "ai"}], self._now()
        )[0]
        return _Logged("Voice sample saved", extra={"id": sample_id})

    def _plan_line_next(self) -> str:
        """After a result: ask for one plan line (what changes before the next test), saved as a
        step on a track (append_to_section) so it is tied to a plan, never a loose note. The
        active plans are named so the AI app picks one; none: it asks, and never invents one."""
        ids = [
            t.id
            for t in self.vault.iter_notes("track")
            if not is_private(t) and not planner.ended(t)
        ][:3]
        where = self._phase_paths() if ids else {}
        named = [
            f"[[{i}]]"
            + (f" ({render.esc(where[i][0].title)}, phase {where[i][1]})" if i in where else "")
            for i in ids
        ]
        return (
            " Ask them in one line what they will change before the next test, then save "
            "it as a plan step: keepfold_patch(id=<plan>, op='append_to_section', "
            "target='Steps', text='- [ ] <their line>'). "
            + (f"Plans: {', '.join(named)}. If none fits, ask" if ids else "No plan yet: ask")
            + " which plan it belongs to, or make one with keepfold_add kind track. "
            "Never invent a plan."
        )

    def _log_touch(self, payload: dict, key: str | None) -> dict[str, Any]:
        """The user's message was about these pages (usually keepfold_prime's topic hubs). Each
        page is logged at most once per session, so a chat never counts a topic twice; no
        object, so levels and the planner ignore it."""
        ids = payload.get("ids")
        if not _is_id_list(ids, TOUCH_MAX, 1):
            raise invalid(f"touch needs payload.ids: 1 to {TOUCH_MAX} page ids.")
        self._refresh_index()
        if unknown := [x for x in ids if x not in self.index._notes]:
            raise VaultError(
                "unknown_id",
                f"No page {', '.join(unknown)}; use ids that "
                "keepfold_prime or keepfold_recall returned.",
            )
        new = [x for x in dict.fromkeys(ids) if x not in self.touched]
        if not new:
            return {
                "recorded": 0,
                "display_line": "Already recorded in this chat",
                "next": self._next(MORE_NEXT),
            }
        self._append("log", {"payload": {"kind": "touch", "ids": new}}, key)
        self.touched.update(new)
        hint = self.sessions.note("logged", log_kind="touch")
        return {
            "recorded": 1,
            "display_line": f"Topic touch: {', '.join(new)}",
            "next": self._next(MORE_NEXT) + hint,
        }

    def _log_reconfirm(self, payload: dict, key: str | None) -> str:
        """The user's answer to "still yours?" about a line saved unasked. A yes in a
        reflect the user started, in a clean session, promotes an `agent` or `exposed` line to
        `confirmed` (`claims.tiers`); `promote` is server-stamped, never read from input. A no
        changes nothing (the user retires the line with keepfold_patch)."""
        if payload.get("verdict") not in ("yes", "no"):
            raise invalid("reconfirm needs payload.verdict: yes or no.")
        cid = claims.resolve(self.vault, payload.get("claim"), local_day(self._now()))
        reflect = payload["verdict"] == "yes" and self.live_session.mode == "reflect"
        promote = reflect and not self.live_session.exposed and self._asked_reflect()
        self._append(
            "log",
            {
                "payload": {
                    "kind": "reconfirm",
                    "claim": cid,
                    "verdict": payload["verdict"],
                    **({"promote": True} if promote else {}),
                    # Still true in the Keepfold app
                    **({"confirm": "clicked"} if self.app_clicks else {}),
                }
            },
            key,
        )
        return f"Still true: {payload['verdict']} (^{cid})" + (
            "; still marked (ask): no sign the user asked for this reflect, so Still true in the "
            "Keepfold app confirms it"
            if reflect and not promote and not self.live_session.exposed
            else ""
        )

    def _asked_reflect(self) -> bool:
        """Did the user ask for this reflect? A logged user turn says so, or the prompt hook saw
        the user ask within ASK_FRESH (prime_hook.ASKED). The atlas's Keepfold report, 2 Dec: a
        model that starts a reflect itself must not promote its own guess."""
        if any(asks_reflect(t) for t in self._user_turns()):
            return True
        try:
            return time.time() - (self.vault.root / ASKED).stat().st_mtime < ASK_FRESH
        except OSError:
            return False

    def _log_spot_check(self, payload: dict, key: str | None) -> str:
        """The user's verdict on a model-graded answer from the reflect pack. A
        flip voids the grade and regrades it as a self_report (source self, no predicted_p, so
        eval learning does not pair it); `was` is copied from the grade event, never read from
        input. The void, the regrade and the spot_check row are written under one vault lock."""
        eid, verdict = payload.get("event_id"), payload.get("verdict")
        if not isinstance(eid, str) or verdict not in VERDICTS:
            raise invalid(
                "spot_check needs payload {event_id, verdict}: a spot_check row's "
                "event_id and the user's verdict (correct, partial or wrong)."
            )
        with self.vault.lock():  # reentrant: each append below takes it again
            if key is not None and self.log.has_key(key):  # a retry after a lost reply
                return "Spot-check: already recorded"
            hide = planner.hidden(self.vault, self.catalog)
            if eid not in {
                r["event_id"] for r in learning_eval.spot_checks(self._events(), None, hide)
            }:
                raise invalid(
                    f"Event '{eid}' is not a model-graded answer left to spot-check; "
                    "take event_id from keepfold_reflect's spot_check."
                )
            target = next(e for e in self.log.iter_events() if e["id"] == eid)
            was = target.get("verdict")
            if verdict != was:
                self._regrade(target, was, verdict)
            self._append(
                "log",
                {"payload": {"kind": "spot_check", "event": eid, "verdict": verdict, "was": was}},
                key,
            )
        return f"Spot-check: {'kept' if verdict == was else f'flipped {was} to {verdict}'}"

    def _regrade(self, target: dict, was: str | None, verdict: str) -> None:
        """A spot-check flip: void the model's grade `target` and log the user's verdict in its
        place as a self_report that keeps the item's splits and links (so eval and levels still
        see the ask) and is folded on the grade's own day."""
        self._void(
            {"event_id": target["id"], "reason": f"spot-check: user flipped {was} to {verdict}"}
        )
        pl = {
            "kind": "self_report",
            "concept": target["object"].split(":", 1)[1],
            "verdict": verdict,
        }
        if isinstance(target.get("hints"), int):
            pl["hints"] = target["hints"]
        # server-written, never tool input
        pl["note"], pl["regrade_of"] = "spot-check flip", target["id"]
        self._append(
            "log",
            {"object": target["object"], **self._regrade_links(target), "payload": pl},
            source="self",
        )

    def _regrade_links(self, target: dict) -> dict[str, Any]:
        """The item fields (type, confidence, question, links) a regrade copies from the grade
        `target` or, where it has none, from the ask it answered."""
        ask = {}
        if target.get("ref"):
            ask = next(
                (
                    e
                    for e in self.log.iter_events()
                    if e["kind"] == "ask" and e["id"] == target.get("ref")
                ),
                {},
            )
        same = {
            k: v
            for k in (
                "item_type",
                "confidence",
                "question",
                "problem",
                "also",
                "targets_mistakes",
                "ref",
            )
            if (v := target.get(k, ask.get(k))) is not None
        }
        if mistakes := list(
            dict.fromkeys(
                [*(ask.get("targets_mistakes") or []), *(target.get("targets_mistakes") or [])]
            )
        ):
            same["targets_mistakes"] = mistakes  # the grade's and its ask's, as the fold
        return same

    def _log_capture(self, payload: dict) -> str:
        """An ingest: one log.md line; no event."""
        pages = payload.get("pages")
        if not _is_id_list(pages, 50):
            raise invalid("capture needs payload.pages: a list of up to 50 page ids.")
        rid = payload.get("resource")
        if not isinstance(rid, str) or not ID_RE.fullmatch(rid):
            raise invalid(
                "capture needs payload.resource: the id of the resource page the pages came from."
            )
        for page in (*pages, rid):
            self._refuse_unseen(page)
        title = str(self.vault.read("resource", rid).fields.get("title") or rid)
        self.vault.append_log(
            local_day(self._now()), "capture", f"{render.plain(title, 80)} ({len(pages)} pages)"
        )
        return f"Captured {served_title(rid, title, shown=render.esc(title))}: {len(pages)} pages"

    @staticmethod
    def _chat_ref(payload: dict, kind: str) -> tuple[str, str]:
        """The checked (source, chat_id) of a chat ledger payload."""
        source, chat_id = payload.get("source"), payload.get("chat_id")
        if source not in chats.SOURCES:
            raise invalid(f"{kind} needs payload.source: one of {', '.join(chats.SOURCES)}.")
        if not isinstance(chat_id, str) or not chat_id.strip() or len(chat_id) > 300:
            raise invalid(f"{kind} needs payload.chat_id (the chat's id, up to 300 chars).")
        return source, chat_id

    def _log_chat_saved(self, payload: dict, key: str | None) -> str:
        """The dedupe ledger for /keepfold save and history: an event, a log.md line and a
        journal line. Levels ignore it (no concept)."""
        source, chat_id = self._chat_ref(payload, "chat_saved")
        title, pages = payload.get("title"), payload.get("pages", [])
        if not isinstance(title, str) or not title.strip():
            raise invalid("chat_saved needs payload.title.")
        if not _is_id_list(pages, 50):
            raise invalid("chat_saved payload.pages must be a list of up to 50 page ids.")
        saved = chats.saved_ids(self.log.iter_events())
        if payload.get("again") is not True and (source, chat_id) in saved:
            raise VaultError("already_saved", f"Chat {chat_id} was already saved.")
        self._append(
            "log",
            {
                "payload": {
                    "kind": "chat_saved",
                    "source": source,
                    "chat_id": chat_id,
                    "title": title,
                    "pages": pages,
                }
            },
            key,
        )
        now = self._now()
        day, name = local_day(now), render.plain(title, 80)
        self.vault.append_log(day, "chat", f"{name} ({len(pages)} pages)")
        self.vault.append_journal(
            day, f"{now.astimezone():%H:%M}", f"Saved chat: {name} ({len(pages)} pages)"
        )
        shown = served_title(chat_id, title, shown=render.esc(title))
        return f"Saved chat {shown}: {len(pages)} pages"

    def _log_harvested(self, payload: dict, key: str | None) -> dict[str, Any]:
        """The harvest ledger: one event per bundle (chats already logged are dropped) and a
        log.md line, no journal line (the month pages exist). Outcome `skipped` takes a hub or
        area id instead and drops its subtree from the queue; a void re-queues either."""
        from keepfold import harvest

        if key is not None and self.log.has_key(key):  # a retry after a crash or lost reply
            return {
                "recorded": 0,
                "display_line": "Already recorded",
                "next": self._next(MORE_NEXT),
            }
        outcome = payload.get("outcome", "harvested")
        if outcome not in harvest.OUTCOMES:
            raise invalid("harvested payload.outcome must be harvested, empty or skipped.")
        self._refresh_index()
        notes = self.index._notes
        if outcome == "skipped":
            pl, what, said = self._harvest_skipped(payload, notes)
        else:
            pl, what, said = self._harvest_bundle(payload, notes, outcome)
        self._append("log", {"payload": pl}, key)
        self.vault.append_log(local_day(self._now()), "harvest", what)
        hint = self.sessions.note("logged", log_kind="harvested")
        return {
            "recorded": 1,
            "display_line": f"Harvest: {said}",
            "next": self._next(MORE_NEXT) + hint,
        }

    def _harvest_skipped(self, payload: dict, notes: Mapping[str, dict]) -> tuple[dict, str, str]:
        """(payload, log.md line, line shown) for a skipped hub or area, which `payload.hub`
        names; a private hub is named in neither line."""
        from keepfold import harvest, topics

        hub = payload.get("hub")
        private = isinstance(hub, str) and harvest.private_hub(self.vault, hub, notes)
        if not private and not (
            isinstance(hub, str) and hub in notes and topics.is_hub(notes[hub])
        ):
            raise invalid("A skipped harvest needs payload.hub: a topic hub or area id.")
        pl = {"kind": "harvested", "outcome": "skipped", "hub": hub}
        if private:
            return pl, "skipped a private hub", render.esc("skipped a private hub")
        title = notes[hub]["title"]
        what = f"skipped {render.plain(title, 80)}"
        return pl, what, "skipped " + served_title(hub, title, 80, shown=render.esc(title, 80))

    def _harvest_bundle(
        self, payload: dict, notes: Mapping[str, dict], outcome: str
    ) -> tuple[dict, str, str]:
        """(payload, log.md line, line shown) for a bundle of imported chats, as the bundle
        served them: the chats not harvested yet, their dupes and the pages and lines found."""
        from keepfold import harvest

        ids, dupes = payload.get("chats"), payload.get("dupes") or {}
        pages, found = payload.get("pages", []), payload.get("found", 0)
        if isinstance(found, list):  # the lines themselves; store their count
            found = len(found)
        if isinstance(pages, list):  # dogfood r4: "me/personality" means "personality"
            pages = [x.removeprefix("me/") if isinstance(x, str) else x for x in pages]
        ids = self._check_harvest_chats(ids, dupes, notes)
        if not _is_id_list(pages, harvest.PAGES_MAX):
            raise invalid(
                f"harvested payload.pages: up to {harvest.PAGES_MAX} bare page "
                "ids (personality, not me/personality)."
            )
        if type(found) is not int or not 0 <= found <= harvest.FOUND_MAX:
            raise invalid(
                f"harvested payload.found: the number of about-me lines "
                f"proposed, 0-{harvest.FOUND_MAX}."
            )
        done = harvest.fold(self.log.iter_events())[0]
        new = [x for x in dict.fromkeys(ids) if x not in done]
        if not new:
            raise VaultError(
                "already_harvested", "Every chat in payload.chats is harvested already."
            )
        pl = {
            "kind": "harvested",
            "outcome": outcome,
            "chats": new,
            "dupes": {c: k for c, k in dupes.items() if c in new},
            "pages": pages,
            "found": found,
        }
        line = f"{len(new)} chats → {len(pages)} pages"
        return pl, line, line

    def _check_harvest_chats(self, ids: Any, dupes: Any, notes: Mapping[str, dict]) -> list[str]:
        """`ids` are imported chat pages and `dupes` maps each copy to its keeper (both in `ids`,
        from the same day and app); returns `ids`, now known to be a list of page ids."""
        from keepfold import harvest, semantic

        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= harvest.CHATS_MAX
            or not all(
                isinstance(x, str) and x in notes and semantic.is_chat(notes[x]) for x in ids
            )
        ):
            raise invalid(
                f"harvested needs payload.chats: 1 to {harvest.CHATS_MAX} "
                "imported chat page ids, as the bundle served them."
            )
        if not isinstance(dupes, dict) or not all(
            isinstance(c, str)
            and c != k
            and c in ids
            and k in ids
            and self._chat_key(notes[c], c) == self._chat_key(notes[k], k)
            for c, k in dupes.items()
        ):
            raise invalid(
                "harvested payload.dupes maps a copy to its keeper: both in "
                "chats, from the same day and app."
            )
        return ids

    @staticmethod
    def _chat_key(n: dict, id: str) -> tuple[str, str]:
        from keepfold import topics

        return topics.page_date(id, n["fields"], n["body"]), topics.page_source(n["body"])

    def _log_chat_learned(self, payload: dict, key: str | None) -> str:
        """A past chat was read for what it says about the user."""
        source, chat_id = self._chat_ref(payload, "chat_learned")
        found = payload.get("found")
        if type(found) is not int or not 0 <= found <= 100:
            raise invalid("chat_learned needs payload.found: the number of lines proposed, 0-100.")
        self._append(
            "log",
            {
                "payload": {
                    "kind": "chat_learned",
                    "source": source,
                    "chat_id": chat_id,
                    "found": found,
                }
            },
            key,
        )
        return f"Learned from chat {render.esc(chat_id)}: {found} proposed"

    def _log_chat_turn(self, payload: dict) -> dict[str, Any]:
        user, gist = payload.get("user"), payload.get("gist") or ""
        if not isinstance(user, str) or not user.strip():
            raise invalid("chat_turn needs payload.user: the user's new message, verbatim.")
        if not isinstance(gist, str):
            raise invalid("chat_turn payload.gist must be text: your last answer in one line.")
        cid = self._turn_chat(payload.get("chat"))
        if self._is_off(cid) or tags.off(user):  # nothing logged, served or saved
            self._go_off(cid)
            return {"recorded": 0, "display_line": OFF_LINE, "next": OFF_LINE}
        retrieval.cite_links(self.vault, self.sessions.client, gist, "link")
        cid = self._chat_log(user, gist, payload.get("chat"))
        tagged = {"tags": t} if (t := self._tags(user)) else {}
        more = TAGS_NEXT if tagged else ""
        if cid is None:
            return {
                "recorded": 0,
                **tagged,
                "display_line": "Not logged here: Keepfold saves "
                "this app's chats from its own transcripts (or this server is not the "
                "owner's).",
                "next": "Continue; no chat_turn calls are needed in this app." + more,
            }
        ctx = self._turn_delta(cid, user)
        line, teach = prime_teacher.turn(self, user, self._served(cid))
        turns = self._chat_turns(cid)
        ctx = "\n\n".join(x for x in (ctx, line, self._exit_check(cid, user, turns)) if x)
        nudge = delta.nudge(turns, cid in vars(self).get("_encode_chats", ()))
        return {
            "recorded": 1,
            "chat": cid,
            **tagged,
            **({"context": ctx} if ctx else {}),
            **({"teach": teach} if teach else {}),
            "display_line": "Chat logged",
            "next": ("Answer with `context` in mind; log" if ctx else "Continue; log")
            + f" the next turn the same way (chat '{cid}')."
            + (f" {nudge}" if nudge else "")
            + more,
        }

    def _exit_check(self, cid: str, user: str, turns: int) -> str:
        """The one-line exit check for a concept taught in chat `cid` two user turns ago and not
        graded since; "" otherwise. Each taught event is nudged once (the entry is dropped)."""
        due = vars(self).get("_exit_due", {})
        if not due or delta.trivial(user) or not prime_teacher.active(self):
            return ""
        for concept, (chat, at) in list(due.items()):
            if chat != cid or turns - at < delta.EXIT_AFTER:
                continue
            del due[concept]
            events = list(self.log.iter_events())
            if teacher.taught_facts(events, concept)[1] and concept in self.taught:
                return delta.teach_block(delta.EXIT_CHECK.format(title=self.taught[concept]))
        return ""

    def _chats_off(self) -> set[str]:
        """The chats a //off turned memory off for on this server (in memory)."""
        return vars(self).setdefault("_off_chats", set())

    def _is_off(self, cid: str | None) -> bool:
        """Chat `cid` is off: on this server, or by the marker an earlier server run left (a
        restart keeps an off chat off)."""
        return cid in self._chats_off() or bool(
            cid and chats.LIVE_ID.fullmatch(cid) and (self.vault.root / OFF / cid).is_file()
        )

    def _turn_chat(self, chat) -> str | None:
        """The live chat a chat_turn joins, as _chat_log picks it (its `chat` when that live log
        exists, else this server's current chat), without logging anything."""
        if (
            isinstance(chat, str)
            and chats.LIVE_ID.fullmatch(chat)
            and (chats.export_root() / chats.LIVE / f"{chat}.jsonl").is_file()
        ):
            return chat
        return self._chat[0] if self._chat else None

    def _go_off(self, cid: str | None) -> None:
        """Chat `cid` (None: one not logged yet, a placeholder that names no live log) is
        off on this server and becomes its current chat, so a later turn with no chat id is
        not logged either; a live log's id is marked too (prime_hook.OFF), so chat_import
        skips it. Other chats on this server are untouched."""
        off = self._chats_off()
        cid = cid or f"off-{len(off)}"  # never chats.LIVE_ID
        self._chat = (cid, time.monotonic())
        if cid not in off and chats.LIVE_ID.fullmatch(cid):  # LIVE_ID: a safe file name
            try:
                self.vault.write_text(self.vault.root / OFF / cid, "")
            except VaultError, OSError:  # still off here; the import may take its log
                logging.getLogger(__name__).warning("//off marker not written", exc_info=True)
        off.add(cid)

    def _turn_delta(self, cid: str, user: str) -> str:
        """The Profile and Preferences lines a turn brings that its chat was not served
        (keepfold.delta, from prime.core with this client's scopes and withheld pages), recorded
        in the X-ray; "" for a greeting, an ack, a slash command, none or an error."""
        if delta.trivial(user):
            return ""
        try:
            parts, _ = prime.core(
                self.vault,
                user,
                list(self.log.iter_events()),
                self._now(),
                self._withheld(),
                {},
                self._allow(),
                self.sessions.client,
            )
            seen = self._served(cid)
            text, ids = delta.lines(self.vault, user, parts, seen)
        except Exception:  # noqa: BLE001  (the turn is logged either way)
            logging.getLogger(__name__).warning("chat_turn delta skipped", exc_info=True)
            return ""
        seen.update(ids)
        if ids:
            xray.record(
                self.vault, "chat_turn", self.sessions.client, {"preferences": ids}, {}, len(text)
            )
        return text

    @staticmethod
    def _chat_turns(cid: str) -> int:
        """The user turns in chat `cid`'s live log; 0 when it cannot be read."""
        return chats.user_turns(cid)  # a method still: tests/snapshots/keepfold_dir.json lists it

    def _tags(self, user: str, hooked: bool = False) -> list[str]:
        """Act on the //tags in a user turn (keepfold.tags); the display lines. `hooked`
        (keepfold_prime related_only): the prime hook saved them moments ago, maybe before the
        04:00 day change, so an hour ago's day key counts as saved too. The text came
        from the model, so its tags only propose (tags.SAID["mcp"])."""
        found = tags.find(user)
        now = self._now()
        if hooked:
            before = local_day(now - timedelta(hours=1))
            found = [(t, x) for t, x in found if not self.log.has_key(tags.key(t, x, before))]
        day = local_day(now)
        return (
            tags.apply(self, [(t, x, day) for t, x in found], said=tags.SAID["mcp"])
            if found
            else []
        )

    def _tag(self, tag: str, text: str, said: bool, key: str | None = None) -> dict[str, Any]:
        """One //tag, through `_call` (its `key` dedupes); an exposed chat only proposes."""
        return tags.act(self, tag, text, said and not self.live_session.exposed)

    def _log_journal(self, payload: dict) -> dict[str, Any]:
        """A journal line: a note, not evidence, so it writes no event and never enters levels or
        the planner. `date` backdates it; the events keep the real day."""
        text = _journal_text(payload)
        now = self._now()
        day, hhmm = local_day(now), f"{now.astimezone():%H:%M}"
        if payload.get("date") is not None:  # a backdated line
            text, day, hhmm = _backdated(payload["date"], text, day, hhmm)
        if _pin_day(self):  # as of the line's own day (a backdated line's, not today's)
            from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

            text = dates.pin(text, date.fromisoformat(day))
        self.vault.append_journal(day, hhmm, text)
        # `page`, not `id`: origin.ai_pages tags the day an AI app wrote a line into as `AI`,
        # while undo and the exposed fold (which read `id`) see this change as they always did
        hint = self.sessions.note("journal", change={"tool": "journal", "page": day})
        return {
            "recorded": 1,
            "display_line": f"Journal {day}: logged",
            "next": self._next(MORE_NEXT) + hint,
        }

    def _open_assessment(self, payload: dict, akind: str | None) -> str | None:
        """3 Dec: the id of the one pending or taken assessment of payload.company (same kind or
        none, same date or none) that a result sent without payload.assessment is for, so it does
        not make a second page beside it; the page's date is set when it has none. None when no
        page matches; more than one is refused, naming them."""
        company, day = payload.get("company"), payload.get("date")
        if not isinstance(company, str) or not company.strip():
            return None
        from keepfold.tools.add import ASSESSMENT_KIND_FOLD

        def kind(f):  # a page added before the fold ("online assessment") is still an oa
            k = str(f.get("kind") or "").strip().lower()
            return ASSESSMENT_KIND_FOLD.get(k, k)

        me = {"company": company}
        found = [
            n
            for n in self.vault.iter_notes("assessment")
            if not is_private(n)
            and n.id not in self._space_held()
            and _same_company(me, n.fields)
            and (akind is None or kind(n.fields) in ("", akind))
            and n.fields.get("outcome", "pending") in ("pending", "taken")
            and (not day or not n.fields.get("date") or str(n.fields["date"])[:10] == day)
        ]
        if len(found) > 1:
            raise invalid("Pass payload.assessment: one of " + ", ".join(n.id for n in found) + ".")
        if not found:
            return None
        if day and not found[0].fields.get("date"):
            self.vault.set_field("assessment", found[0].id, "date", day)
        return found[0].id

    def _log_assessment(self, payload: dict, key: str | None) -> str:
        """A result for an assessment (an online test, mock or interview); `outcome` says how far
        it got. The page is `payload.assessment`, the one open one of that company, or a new one."""
        outcome = payload.get("outcome")
        if not isinstance(outcome, str) or outcome not in ENUMS[("assessment", "outcome")]:
            raise invalid(
                "outcome must be pending (not taken yet), taken (done, result not out), "
                "pass, fail or unknown."
            )
        akind = payload.get("assessment_kind")
        if akind is not None and (not isinstance(akind, str) or akind not in ASSESSMENT_KINDS):
            raise invalid("assessment_kind must be oa, mock, interview or test.")
        aid = self._assessment_id(payload, akind)
        check_assessment_result(
            payload.get("score"), payload.get("date")
        )  # before felt_weak hits the inbox
        err = payload.get("error_type")
        if err is not None and (not isinstance(err, str) or err not in planner.ERROR_TYPES):
            raise invalid("error_type must be approach, time, edge_case or careless.")
        sections = planner.check_sections(payload.get("sections"))
        weak = self._felt_weak_ids(payload.get("felt_weak") or [])
        log_assessment(
            self.log,
            session=self.live_session.id,
            source="tutor",
            assessment=str(aid),
            outcome=outcome,
            score=payload.get("score"),
            company=payload.get("company"),
            kind=akind,
            date=payload.get("date"),
            felt_weak=weak or None,
            key=key,
            error_type=err,
            sections=sections,
            mode=self.live_session.mode,
            grader=self._grader(),
            now=self._now(),
        )
        return f"Assessment {render.esc(aid)}: {outcome}" + (
            f" ({planner.ERROR_TYPES[err]})" if err else ""
        )

    def _assessment_id(self, payload: dict, akind: str | None) -> str:
        """The assessment page a result is for: `payload.assessment`, the one open assessment of
        that company, or an id made from the company, kind and date."""
        aid = (
            payload.get("assessment")
            or self._open_assessment(payload, akind)
            or slugify(
                "-".join(
                    str(payload[k])
                    for k in ("company", "assessment_kind", "date")
                    if payload.get(k)
                )
            )
        )
        if not aid or not ID_RE.fullmatch(str(aid)):
            raise invalid("Pass payload.assessment (an id), or company, assessment_kind and date.")
        if payload.get("assessment"):  # an app limited to some spaces: one of its own pages
            self._refuse_unseen(aid, "assessment")
        elif aid in self._space_held():
            raise self._no_page(aid)
        return aid

    def _felt_weak_ids(self, felt: Any) -> list[str]:
        """The concept ids (or inbox objects) for the names the learner felt weak on."""
        weak = []
        # a bare string ("None", "DP") was iterated letter by letter into the inbox
        for name in [felt] if isinstance(felt, str) else felt:
            if str(name).strip().lower() in ("", "none", "null"):
                continue
            try:
                weak.append(self.catalog.resolve(name, CATALOG_KINDS))
            except VaultError:  # an unknown name becomes a concept, as in taught
                [(_, cid, _)] = self._link_names([name])
                weak.append(cid or inbox_add(self.vault, name, "felt weak in an assessment"))
        return weak

    def _log_problem(self, payload: dict, key: str | None) -> str:
        """A problem's status (todo, attempted, solved), with the hints it took."""
        status, h = payload.get("status"), payload.get("hints")
        if not isinstance(status, str) or status not in ENUMS[("problem", "status")]:
            raise invalid("status must be todo, attempted or solved.")
        _check_hints(h)
        pid = self._problem_id(payload, status)
        obj = f"problem:{pid}"
        pl = {"kind": "problem_status", "problem": pid, "status": status}
        if h is not None:
            pl["hints"] = h
        self._append("log", {"object": obj, "payload": pl}, key)
        self.vault.set_field("problem", pid, "status", status)
        if status == "solved":
            self.vault.set_field("problem", pid, "solved_on", local_day(self._now()))
        return f"Problem {render.esc(pid)}: {status}"

    def _problem_id(self, payload: dict, status: str) -> str:
        """The problem page payload.problem names (an id or a title). An unknown one is created
        with that title, linked to payload.concepts (names, through _link_names); never in review
        mode, which keeps the unknown_id error."""
        name = " ".join(str(payload.get("problem") or "").split())
        for i in (
            name,
            existing_id(name, lambda s: self.vault.path_for("problem", s).is_file()),
        ):
            if i and ID_RE.fullmatch(i) and self.vault.path_for("problem", i).is_file():
                if i in self._space_held():  # outside the app's spaces: as if it were missing
                    raise self._no_page(name)
                return i
        if self._narrowed():  # it may not make one here: a missing and a hidden page read alike
            raise self._no_page(name)
        if not page_slug(name) or self.live_session.mode == "review":
            return self._problem(name).partition(":")[2]  # unknown_id with a hint
        return self._create_problem(payload, name, status)

    def _create_problem(self, payload: dict, name: str, status: str) -> str:
        """A new problem page `name`, linked to the concepts `payload.concepts` names; the id of
        the existing page when it has exactly this title."""
        cs = payload.get("concepts")
        names = [cs] if isinstance(cs, str) else cs if isinstance(cs, list) else []
        linked = [
            f"[[{c}]]"
            for _, c, _ in self._link_names(names, text=name, weak="a problem's concepts")
            if c
        ]
        fields = {"status": status, **({"concepts": linked} if linked else {})}
        try:
            pid = self._add_note("problem", name, None, fields, False)
        except VaultError as e:
            if e.code != "duplicate_suggested":
                raise
            if same := self._same_title(e.did_you_mean or [], name):
                return same  # the page exists: nothing was created
            pid = self._add_note("problem", name, None, fields, True)  # only a similar title
        self.sessions.note(
            "added",
            change={"tool": "add", "id": pid, "kind": "problem", "op": "create", "target": None},
        )
        return pid

    def _same_title(self, candidates: list[str], title: str) -> str | None:
        """The first problem page among `candidates` that has exactly `title`."""
        return next(
            (
                d
                for d in candidates
                if self.vault.path_for("problem", d).is_file()
                and str(self.vault.read("problem", d).fields.get("title") or "").casefold()
                == title.casefold()
            ),
            None,
        )

    def _void(self, payload: dict) -> dict[str, Any]:
        event_id, reason = payload.get("event_id"), payload.get("reason")
        if not isinstance(event_id, str) or not event_id:
            raise invalid("void needs payload {event_id, reason}: the id of the event to cancel.")
        pending = next((e for e in self.log.iter_events() if e.get("id") == event_id), None)
        if (
            isinstance(pl := (pending or {}).get("payload"), dict)
            and pl.get("kind") == "forget_due"
            and not self.app_clicks
        ):
            raise invalid(
                "A pending //forget is cancelled only by the user's Undo click in the Keepfold "
                "app (Needs you); a void cannot cancel it."
            )
        if not isinstance(reason, str):  # void_event refuses it the same way
            raise invalid("reason is required.")
        _, target = void_event(
            self.log,
            session=self.live_session.id,
            event_id=event_id,
            reason=reason,
            source="tutor",
            mode=self.live_session.mode,
            now=self._now(),
        )
        self.sessions.note(
            "voided",
            change={
                "tool": "void",
                "id": event_id,
                "kind": target.get("kind", "event"),
                "reason": reason.strip(),
            },
        )
        return {"voided": event_id, "next": self._next(MORE_NEXT)}
