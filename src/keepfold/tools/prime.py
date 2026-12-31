"""keepfold_prime and keepfold_as_me: what an AI app reads about the user before it answers or
writes as them. A mixin of `keepfold.tools.keepfold.Keepfold`.

`keepfold_prime` adds the blocks about this prompt (playbooks, related pages, pages touched
lately, visits, open mistakes, coverage, the chat-capture line) to the light blocks that
`keepfold.prime.core` builds. All blocks share one character budget, so `_prime_select` puts them
in a fixed order and each step reads what the earlier ones left.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from keepfold import (
    claims,
    delta,
    lesson_health,
    origin,
    people,
    poison,
    prefetch,
    prime,
    render,
    share,
    tags,
    voice,
    xray,
)
from keepfold.events import local_day, pinned_view
from keepfold.index import _wrap
from keepfold.prime import PRIME_PROMPT, teacher
from keepfold.prime_hook import OFF_LINE
from keepfold.tools import prime_blocks, prime_teacher
from keepfold.tools.framing import page_label, served_title
from keepfold.tools.hints import AS_ME_NEXT, CHAT_NEXT, COVERAGE_SAYS, TAGS_NEXT
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    AS_ME_ASKS,
    AS_ME_TASK,
    COVERAGE_KINDS,
    COVERAGE_MAX,
    LATELY_DAYS,
)
from keepfold.vault import VaultError, invalid, scan_secrets

log = logging.getLogger(__name__)
SETTLE_IDS = 2  # tests or plans a full prime asks about, at most
CASCADE_ASKS = 3  # plans resting on a changed premise a full prime asks about, at most
SETTLE_AGAIN_DAYS = 3  # a test or plan asked about is not asked about again for this long
NEW_GROUND = (
    " New ground: little in the brain on this. Save what you teach (keepfold_log taught) and "
    "propose a topic."
)

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

# the coverage line names a page of these kinds by kind, not by its imported label
_SOURCE_BY_KIND = {"browse": "browsing", "journal": "journal"}


def _source_name(n: dict, label: str, is_chat) -> str:
    """The coverage line's name for the source of page `n`; `label`: its short imported label."""
    if n["kind"] in _SOURCE_BY_KIND:
        return _SOURCE_BY_KIND[n["kind"]]
    if label and is_chat(n):
        return f"{label} chats"
    return label or "notes"


def _span_text(source: str, first: str, last: str) -> str:
    """`source first to last`, `source first` for one month, `source` for no date."""
    return source + (f" {first}" if first else "") + (f" to {last}" if last != first else "")


def _coverage(index) -> str:
    """PrimeTools._coverage's walk over the index's pages."""
    from keepfold.semantic import is_chat
    from keepfold.topics import page_date

    span: dict[str, list] = {}
    for i, n in index.iter_notes(COVERAGE_KINDS):
        label = " ".join(page_label(n).split())[:30]
        s = span.setdefault(_source_name(n, label, is_chat), [0, "", ""])
        s[0] += 1
        if d := page_date(i, n["fields"], n["body"])[:7]:
            s[1], s[2] = min(s[1] or d, d), max(s[2], d)
    rows = sorted(span.items(), key=lambda kv: (-kv[1][0], kv[0]))
    out = [_span_text(k, a, b) for k, (_, a, b) in rows[:COVERAGE_MAX]]
    return ", ".join(out) + (
        f", +{len(rows) - COVERAGE_MAX} more sources" if len(rows) > COVERAGE_MAX else ""
    )


def _gated_ids(core, p, ids: list[str], semantic) -> list[str]:
    """`ids` (the pages Related lists) after the familiarity gate (semantic.familiarity): none
    but the X-ray's pins when no page stands out or the brain has little on the subject, which
    `p.xr["new_ground"]` then says. Only a prompt with enough content words is gated; a greeting
    or an ack (delta.trivial) is about nothing, so the pages that echo its words (a chat titled
    "hi") are dropped as well."""
    from keepfold.semantic import familiarity

    if delta.trivial(p.prompt):
        return [i for i in ids if i in p.xs["pin"]]
    if len(prime.terms(p.prompt)) < familiarity.MIN_WORDS:
        return ids
    got = familiarity.gate(
        core.index, semantic.embedder_at(core.vault.root), p.prompt, p.hits, p.save
    )
    if got.new_ground:
        p.xr["new_ground"] = True
    return [i for i in ids if i in p.xs["pin"]] if got.drop_related else ids


def _teacher_hits(hits: list[dict], teach: dict | None) -> list[dict]:
    """The hits an offer or a next question may use: only the Teacher block's concept when it
    names one, so `next` never asks about a concept the block did not."""
    cid = (teach or {}).get("concept")
    return [h for h in hits if h["id"] == cid] if cid else hits


def _new_ground(core, xr: dict, chat: str | None) -> bool:
    """Whether the gate found new ground (`_gated_ids`); that chat's later turns get the save
    reminder sooner (delta.ENCODE_EVERY)."""
    if chat and xr.get("new_ground"):
        vars(core).setdefault("_encode_chats", set()).add(chat)
    return bool(xr.get("new_ground"))


def _touched_ids(e: dict) -> list:
    """The page ids one event names: the page of a `change`, the ids of a `touch` log."""
    payload = e.get("payload")
    p = payload if isinstance(payload, dict) else {}
    c = p.get("change") if e.get("kind") == "change" else None
    if isinstance(c, dict):
        return [c.get("id")]
    return (p.get("ids") if e.get("kind") == "log" and p.get("kind") == "touch" else None) or []


def _xray_extra(settle: tuple, chat: str | None, xr: dict) -> dict:
    """The X-ray row's own keys: `asked` (the ids the AI app is asked about; `_asked_lately` reads
    them back), `chat` (what ack_rate counts primes by), `toolkit` (the skills shown), `why` (the
    reason codes of the pages shown, no text) and `upto` (the newest event it saw: since_last's
    cursor)."""
    return {
        "asked": [*(r["id"] for r in settle[0]), *(i for i, _ in settle[1])],
        **({"chat": chat} if chat else {}),
        **({"toolkit": xr["toolkit"]} if xr.get("toolkit") else {}),
        **({"why": xr["why"]} if xr.get("why") else {}),  # codes by page id (keepfold.why)
        **({"away": xr["away"]} if xr.get("away") else {}),  # the day the break block showed
        **({"upto": xr["upto"]} if "upto" in xr else {}),
    }


def _cache_hit(core, got: tuple, notes: Mapping[str, dict]) -> tuple[list[str], dict, list[dict]]:
    """A prime the brain's cache holds: a hit skips only the computation, so the exposures the
    miss made (a visit or an outside page served exposes the session) are made again."""
    parts, xr, hits, seen = got
    if seen:
        core.sessions.expose()
    for i in xr["served"].get("related", ()):  # an outside page served exposes, as the miss does
        core._expose_on(i, notes[i]["kind"], notes[i]["fields"])
    core._prime_stored = True
    return parts, xr, hits


def _cache_put(core, cache, k, mark, result: tuple) -> None:
    """Store a computed prime under `mark`, unless the vault moved while it ran: a stale entry
    would serve old pages. A cache that cannot be written is a miss, never an error."""
    try:
        if prefetch.marker(core) == mark:
            cache.put(k, mark, (*result, core._prime_seen))
            core._prime_stored = True
    except Exception as e:  # noqa: BLE001
        log.warning("prime cache not stored (%s)", type(e).__name__)


def _settle_sentence(rows: list[dict], still_ask: str) -> str:
    """The ask for the tests and plans in `rows`, then `still_ask` (plans resting on a changed
    premise) when there is one."""
    t = [f"[[{render.esc(r['id'])}]]" for r in rows if r["kind"] == "assessment"]
    p = [f"[[{render.esc(r['id'])}]]" for r in rows if r["kind"] == "track"]
    asks = (
        [f"how {' and '.join(t)} went (or {'its date' if len(t) == 1 else 'their dates'})"]
        if t
        else []
    ) + ([f"if {' and '.join(p)} {'is' if len(p) == 1 else 'are'} done"] if p else [])
    how = ["keepfold_log assessment_result", "set_field date"] if t else []
    how += ["set_field status done"] if p else []
    return (
        f" If it fits, ask once {' and '.join(asks)} and record it: "
        f"{', '.join(how[:-1]) + ', or ' if len(how) > 1 else ''}{how[-1]}."
        + (f" Ask too: {still_ask}" if still_ask else "")
    )


def _settle_text(rows: list[dict], on: list[tuple[str, str]]) -> str:
    """The ask for the tests and plans in `rows` and the plans in `on` (`_settle_picks`); "" when
    there are none."""
    still = " ".join(
        [
            *(f"Is [[{render.esc(i)}]] still on? {why}." for i, why in on),
            "If not, record it: set_field status done or dropped.",
        ]
    )
    if not rows:
        return f" If it fits, ask once: {still}" if on else ""
    return _settle_sentence(rows, still if on else "")


class PrimeTools(ToolHost):
    """keepfold_prime, keepfold_as_me, `_prime_select` and `_lately`."""

    def _coverage(self) -> str:
        """The sources the index holds, with their month ranges, most pages first: imports by
        `Source:` label, imported chats by app, browsing, journal and the user's own notes. Only
        what MCP sees: the index has no private page and no private browsing. "" when there is
        nothing. Kept while no page changes (`Index.memo`)."""
        index = self.index
        return index.memo("coverage", lambda: _coverage(index))

    def _lately(self, events: list[dict]) -> list[str]:
        """Page ids a `change` event (keepfold_add, keepfold_patch) or a `touch` log named in the
        last LATELY_DAYS local days, newest first; the caller filters what it may show."""
        since = (
            (datetime.fromisoformat(local_day(self._now())) - timedelta(days=LATELY_DAYS))
            .date()
            .isoformat()
        )
        out: list[str] = []
        for e in reversed(events):
            if str(e.get("day") or "") < since:
                continue
            out += [i for i in _touched_ids(e) if isinstance(i, str) and i not in out]
        return out

    def keepfold_prime(
        self, prompt: str, related_only: bool = False, ctx: Context | None = None
    ) -> dict[str, Any]:
        """The first call of every chat: the profile, the preference and personality lines
        that match the prompt, the contract core (keepfold.prime.core) and the top recalls within
        PRIME_MAX, plus the topic hub the prompt is about (topics.prompt_hub; none when
        unsure) unless this session logged it.
        `related_only` (a chat the hook primed) skips the light blocks. A full prime (a new
        chat) closes this owner process's open ambient session first and, in a Claude app
        Keepfold has no transcript of, starts the chat's live log with the prompt (_chat_log,
        returned as `chat`). Nothing else is written but the X-ray's row of served ids (no
        text, keepfold.xray), never a recall-log row. X-ray pins lead Related, mutes are left
        out."""
        with pinned_view():
            if not isinstance(prompt, str) or not prompt.strip():
                raise invalid("prompt must be the user's message.")
            prompt = prompt[:PRIME_PROMPT]
            # //off serves nothing and logs or saves nothing for this chat (LogTools._go_off);
            # no `chat` id, so its turns are never logged; other chats on this server go on
            if tags.off(prompt) or (
                related_only and self._chat and self._chat[0] in self._chats_off()
            ):
                # a full prime is a new chat; related_only goes on with the current one
                self._go_off(self._chat[0] if related_only and self._chat else None)
                self._owed.primed(None)
                return {"context": "", "next": OFF_LINE}
            chat = self._chat_log(prompt, new=not related_only)
            self._owed.primed(chat)
            self._prime_close_ambient(related_only)
            tagged = self._tags(prompt, hooked=related_only)
            parts, xr, hits = self._prime_picked(prompt, related_only)
            context = "\n\n".join(parts)
            if chat and not related_only:  # a later turn's delta never repeats these
                self._served(chat).update(c for c, _ in delta.claim_lines(self.vault, parts))
            settle = ([], []) if related_only else self._settle_picks()
            xray.record(
                self.vault,
                "keepfold_prime",
                self.sessions.client,
                xr["served"],
                xr["trimmed"],
                len(context),
                # the ids the AI app is asked about: `_asked_lately` reads them back, not the X-ray
                extra=_xray_extra(settle, chat, xr),
            )
            touch = xr["served"]["hub"]
            new_ground = _new_ground(self, xr, chat)
            teach = xr.get("teach")  # the moment; set only for the Student edition (prime_teacher)
            hits = _teacher_hits(hits, teach)
            attempt, offer = self._prime_attempt_or_offer(prompt, parts, hits, related_only)
            return self._said(
                self._query(prompt),
                {  # what a date or an order was read as
                    "context": context,
                    "touch": touch,
                    **({"chat": chat} if chat else {}),
                    **({"tags": tagged} if tagged else {}),
                    **({"teach": teach} if teach else {}),
                    "next": self._prime_next(
                        touch,
                        offer,
                        attempt=attempt,
                        related_only=related_only,
                        tagged=tagged,
                        chat=chat,
                        settle=settle,
                        teach=teach,
                        hits=hits,
                        new_ground=new_ground,
                    ),
                },
            )

    def _prime_close_ambient(self, related_only: bool) -> None:
        """A full prime starts a new chat, so it closes this owner process's open ambient
        session: one ambient session per chat, so undo is per chat."""
        s = self.sessions.current
        if not related_only and self.role == "owner" and s is not None and s.mode == "ambient":
            self.sessions.close(summary="auto-closed: new chat")
            self.session = None
            self._reset()

    def _prime_attempt_or_offer(
        self, prompt: str, parts: list[str], hits: list[dict], related_only: bool
    ) -> tuple[bool, str]:
        """(does the prime ask for an attempt, the concept offer or ""). One ask per chat: a
        named problem's Attempt first line (prime.core, or the hook's copy of it) wins over a due
        concept's offer."""
        attempt = (
            prime.named_problem(self.vault, prompt) is not None
            if related_only
            else any(b.startswith(f"## {prime.ATTEMPT_HEAD}\n") for b in parts)
        )
        offer = (
            ""
            if attempt
            else self._offer(
                [h["id"] for h in hits if h.get("kind") == "concept" and h.get("match") != "linked"]
            )
        )
        return attempt, offer

    def _prime_next(
        self,
        touch: list[str],
        offer: str,
        *,
        attempt: bool,
        related_only: bool,
        tagged,
        chat,
        settle: tuple[list[dict], list[tuple[str, str]]],
        teach: dict | None,
        hits: list[dict],
        new_ground: bool = False,
    ) -> str:
        """The `next` line of a prime: what the AI app does with the context, what to record, the
        moment's script (keepfold.prime.teacher) and the one ask this chat gets (a test or plan to
        settle, else a retrieval question)."""
        script = teacher.script(teach["moment"], prime_teacher.five(self)) if teach else ""
        asks_itself = bool(teach) and teach["moment"] in (
            teacher.TEACH,
            teacher.CLARIFY,
            teacher.SKIP,
        )
        offer = "" if asks_itself else offer  # their scripts open with a question of their own
        return (
            self._next(
                "Answer with this in mind; cite at most 2 pages as [[id]], only if they fit. "
                + (
                    f"If the message is substantive, record keepfold_log(kind='touch', "
                    f"payload={{'ids': {touch}}}) once. "
                    if touch
                    else "Nothing to touch. "
                )
                + "Record everything durable at once, unasked; about them: their own words -> "
                "keepfold_patch with user_confirmed=true, your inference without it (saved as "
                "a "
                "guess); ask only when it clashes with a line they gave."
                + (NEW_GROUND if new_ground else "")
                + offer
                + (f" {script}" if script else "")
                + (
                    ""
                    if related_only
                    else _settle_text(*settle)
                    + ("" if offer or attempt or asks_itself else self._next_question_ask(hits))
                )
            )
            + (TAGS_NEXT if tagged else "")
            + (CHAT_NEXT.format(chat=chat) if chat else "")
        )

    def _next_question_ask(self, hits: list[dict]) -> str:
        """A student's one next retrieval question (planner.next_question: a confident miss or
        the most overdue concept, with its past question); "" for another edition, a client
        with no learning pages, or when nothing is due. The concepts the prompt hit, and what
        they rest on, come first. The question is note text, so wrapped."""
        from keepfold import access, planner

        if self.role != "owner" or not access.scope_kind(self._scopes(), "assessment"):
            return ""
        prefer = {
            h["id"] for h in hits if h.get("kind") == "concept" and h.get("match") != "linked"
        }
        q = planner.next_question(
            self.vault, self.catalog, self.index.states, local_day(self._now()), prefer=prefer
        )  # the questions: levels' resumable fold
        if not q:
            return ""
        return (
            f" Offer one closed-book question first, ask how sure (1-4) before they answer, "
            f"skip it if they are busy: [[{render.esc(q['id'])}]] ({q['why']}). Asked before: "
            + _wrap(q["id"], q["question"][: render.CUE_CHARS])
        )

    def _settle_picks(self) -> tuple[list[dict], list[tuple[str, str]]]:
        """A full prime's one ask per chat: (at most SETTLE_IDS tests that need a date or a
        result, then plans past their deadline (planner.unsettled); at most CASCADE_ASKS plans
        resting on a changed premise (Keepfold._cascade) as (id, why)); none for an id asked about
        in the last SETTLE_AGAIN_DAYS (`_asked_lately`). The owner only, and tests only for a
        client whose profile has learning pages. With `prime.ask_gate` on, a test that tests no
        known concept is not asked about (planner.evsi)."""
        from keepfold import access, flags, planner
        from keepfold.planner import evsi

        if self.role != "owner":
            return [], []
        day, asked = local_day(self._now()), self._asked_lately()
        tests = access.scope_kind(self._scopes(), "assessment")
        every = planner.assessments(self.vault) if tests else []
        gate = flags.ask_gate()
        maps = {a["id"]: a["tests"] for a in every}
        rows = [
            r
            for r in planner.unsettled(every, day, planner.overdue_plans(self.vault, day))
            if r["id"] not in asked
            # with prime.ask_gate on, a test whose answer re-ranks nothing is not asked (evsi)
            and (
                not gate
                or r["kind"] != "assessment"
                or evsi.worth_asking(evsi.stake(self.catalog, maps[r["id"]]))
            )
        ][:SETTLE_IDS]
        notes, named = self.index._notes, asked | {r["id"] for r in rows}
        on = [
            (i, why)
            for i, (why, _) in sorted(self._cascade().items())
            if notes.get(i, {}).get("kind") == "track" and i not in named
        ][:CASCADE_ASKS]
        return rows, on

    def _asked_lately(self) -> set[str]:
        """The ids a prime asked about within SETTLE_AGAIN_DAYS: the `asked` ids of the X-ray
        rows (keepfold.xray) that many days back, so nothing more is stored."""
        since = (self._now() - timedelta(days=SETTLE_AGAIN_DAYS)).strftime(xray.TS)
        return {
            i
            for c in xray.calls(self.vault, since)
            if c.row.get("tool") == "keepfold_prime" and isinstance(c.row.get("asked"), list)
            for i in c.row["asked"]
            if isinstance(i, str)
        }

    def _prime_picked(
        self, prompt: str, related_only: bool = False, take: bool | None = None
    ) -> tuple[list[str], dict, list[dict]]:
        """`_prime_select`, through the brain's result cache (keepfold.prefetch) when this
        core has one. A hit skips only the computation: the exposures it made on a miss are
        made again, and everything `keepfold_prime` does after the selection runs as always.
        Nothing here may fail the call: a cache that cannot be read or written is a miss.
        `take` False (the prefetch): a handoff note is shown, not taken, and then nothing is
        stored."""
        cache, self._prime_stored = self.cache, False
        if cache is None:
            return self._prime_select(prompt, related_only)
        try:
            # the marker is read after this core took in what changed; a hit scans no page files
            self._refresh_index(scan=False)
            k = prefetch.key(self, "keepfold_prime", (prompt, related_only))
            got = cache.get(k, prefetch.marker(self))
            notes = self.index._notes
            if got is not None and any(i not in notes for i in got[1]["served"].get("related", ())):
                got = None  # the entry serves a page this core's view lacks: compute instead
            if got is None:  # a miss scans, as it always did; the entry is made under the marker
                self._refresh_index()  # read after that scan
                mark = prefetch.marker(self)
        except Exception as e:  # noqa: BLE001
            log.warning("prime cache skipped (%s)", type(e).__name__)
            return self._prime_select(prompt, related_only, take=take)
        if got is not None:
            return _cache_hit(self, got, notes)
        result = self._prime_select(prompt, related_only, take=take, refresh=False)
        # a handoff note is taken, the morning letter is served once a day (the X-ray row this
        # call writes is what says so) and a capture line is shown once: a hit must not repeat
        served = result[1]["served"]
        if not (
            served.get("handoff")
            or served.get("letter")
            or served.get("since")
            or result[1].get("away")
            or self._prime_capture
        ):
            _cache_put(self, cache, k, mark, result)
        return result

    def _prime_select(
        self,
        prompt: str,
        related_only: bool = False,
        save: bool = True,
        take: bool | None = None,
        refresh: bool = True,
    ) -> tuple[list[str], dict, list[dict]]:
        """keepfold_prime's selection: (its blocks, the X-ray's {served, trimmed} ids by block,
        the recall hits). It writes nothing itself but the index's snapshot; `save` False
        (dry_prime) also keeps recall and the topic hub from writing the vector cache. `take`
        (default: `save`): serving a handoff note removes it; `refresh` False: the caller just
        ran `_refresh_index`."""
        from keepfold import semantic, topics  # numpy and the model load on first use

        p = prime_blocks.start(self, prompt, related_only, save, take)
        if refresh:
            self._refresh_index()
        cov, cov_room = prime_blocks.reserve_coverage(self, p)
        prime_blocks.search(self, p, semantic, topics)
        prime_blocks.put_intentions(self, p)
        prime_blocks.put_playbooks(self, p)
        prime_blocks.put_toolkit(self, p)
        prime_teacher.put_teacher(self, p)
        prime_teacher.put_energy_offer(self, p)
        prime_blocks.put_away(self, p, related_only)  # before Since: its decision shows once
        prime_blocks.put_since(self, p, related_only)  # before Related, which skips its pages
        ids = _gated_ids(self, p, prime_blocks.related_ids(self, p), semantic)
        rel = prime_blocks.put_related_and_lately(self, p, ids)
        prime_blocks.put_visits(self, p, ids[: len(rel)])
        prime_blocks.put_mistakes(self, p)
        p.left[0] += cov_room
        if cov:
            p.put("Coverage", cov, "coverage", cov_room, COVERAGE_SAYS)
        prime_blocks.put_capture(self, p, related_only, take)
        p.xr["served"]["hub"] = [p.hub] if p.hub and p.hub not in self.touched else []
        return p.parts, p.xr, p.hits

    def _playbooks(
        self, prompt: str, hits: list[dict], notes: dict, mute: set[str], evs: list[dict]
    ) -> list[tuple[str, str]]:
        """prime.playbooks under this client's profile."""
        return prime.playbooks(
            self.vault,
            prompt,
            hits,
            notes,
            mute,
            self._scopes(),
            evs,
            self.sessions.client,
            lesson_health.cached(self.log.view()),
            list(self.index.playbook_scopes),
        )

    def keepfold_as_me(
        self,
        task: str,
        audience: str,
        act: str | None = None,
        channel: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """What writing as the user to `audience` may draw on, act-grade only; one event read;
        `_call` refuses it while the kill switch is on."""
        _check_as_me_args(task, audience, act, channel)
        person = people.get(self.vault, audience)
        if person is not None and not self._may_read_person(audience):
            person = None  # a person outside this app's spaces is as good as no page
        if audience.startswith(people.PREFIX) and person is None:
            raise VaultError(
                "unknown_id",
                f"No people page '{audience}'; add it with "
                "keepfold_add(kind='person') or use a tag such as professor.",
            )
        audiences = {audience, "everyone"} | (
            {person["relation"]} if person and person["relation"] else set()
        )
        events, now = list(self.log.iter_events()), self._now()
        served = self._served_claims(events)
        allowed = share.allowed(self.vault, audience) - self._withheld()
        lines = _as_me_lines(self.vault, events, served, allowed, audiences=audiences, now=now)
        aud = audiences - {"everyone"}
        samples = voice.exemplars(self.vault, aud, act, channel)
        ai = origin.ai_pages(events)  # what an AI app wrote carries its origin, as in recall
        out = {
            "self": _as_me_self(lines),
            "voice": {
                "card": lines.card,
                "exemplars": [_exemplar_row(s) for s in samples],
            },
            "unknowns": _as_me_unknowns(lines.asks, samples, lines.card, aud, audience),
            "fidelity": _as_me_fidelity(self.vault, aud, audience, lines.stale),
            "next": AS_ME_NEXT,
        }
        if person:
            out["person"] = _as_me_person(person, ai)
        self._access("as_me", task=task, audience=audience)
        return out


def _check_as_me_args(task: str, audience: str, act: str | None, channel: str | None) -> None:
    """Refuse a task, audience, act or channel keepfold_as_me cannot use; a task with a secret."""
    if not isinstance(task, str) or not task.strip() or len(task) > AS_ME_TASK:
        raise invalid(f"task must be 1 to {AS_ME_TASK} characters.")
    scan_secrets(task)
    voice.check_audience(audience)
    if act is not None and act not in voice.ACTS:
        raise invalid(f"act must be one of {', '.join(voice.ACTS)}.")
    if channel is not None and channel not in voice.CHANNELS:
        raise invalid(f"channel must be one of {', '.join(voice.CHANNELS)}.")


class _AsMeLines(NamedTuple):
    """The claim lines keepfold_as_me may use, split by where they go."""

    mine: list  # lines about the user, best first
    card: list  # the voice card's lines, the audience's own section after "everyone"
    asks: list  # (-score, -row, text) of the lines an AI app guessed: asked about, not used
    other: int  # lines left out because they are not confirmed
    withheld: int  # lines left out because the share tier does not reach this audience
    stale: int  # served-page lines older than their page's half-life


def _as_me_route(r: dict, audiences: set[str], allowed: set[str]) -> str | None:
    """Where claim row `r` goes for this audience: "voice", "self", "withheld", or None (it is
    not for this audience)."""
    if r["page"] == "voice":
        return "voice" if r["section"].lower() in audiences else None
    return "self" if r["page"] in allowed else "withheld"  # share tier: nothing else leaves


def _as_me_lines(vault, events, served: dict, allowed, *, audiences, now) -> _AsMeLines:
    """Sort the user's live claim lines into what keepfold_as_me serves (act-grade only)."""
    mine, card, asks, other, withheld, stale = [], [], [], 0, 0, 0
    every = claims.tiers(vault, events)
    # what no serving path uses: a replaced value, the older line of a waiting pair, unsafe lines
    held = prime.held(vault, events, local_day(now), every)
    old = claims.half_lived(every, events, local_day(now))
    for i, r in enumerate(every):
        if claims.expired(r["text"], local_day(now)) or xray.claim(r["id"]) in held:
            continue
        route = _as_me_route(r, audiences, allowed)
        if route is None:
            continue
        if route == "withheld":
            withheld += 1
            continue
        stale += r["id"] in old  # only goals, preferences, setup have a half-life: never voice
        label, score = served.get((r["page"], r["section"], r["text"]), ("", 0.5))
        if label.endswith(" (ask)"):
            asks.append((-score, -i, r["text"]))
        if not claims.act_grade(r, label):
            other += r["page"] != "voice"
            continue
        row = {"section": r["section"], "text": _wrap("claim", r["text"])}
        if route == "voice":
            card.append((r["section"].lower() == "everyone", -score, -i, row))
        else:
            mine.append((-score, -i, {"page": r["page"], **row}))
    return _AsMeLines(
        [x[-1] for x in sorted(mine)], [x[-1] for x in sorted(card)], asks, other, withheld, stale
    )


def _as_me_fidelity(vault, aud: set[str], audience: str, stale: int) -> str:
    """One line on how far to trust what keepfold_as_me served: this audience's (and its
    relation's) voice samples (none, few, enough) and the about-you lines past their
    half-life. A fold, nothing stored."""
    n = sum(voice.sample_count(vault, a) for a in aud)
    old = f"{stale} older than their half-life" if stale else "none older than their half-life"
    s = "s" * (n != 1)
    return f"voice for {audience}: {voice.sample_level(n)} ({n} sample{s}); about-you lines: {old}"


def _as_me_self(lines: _AsMeLines) -> dict:
    """The `self` part of keepfold_as_me's answer."""
    hint = (
        {
            "hint": f"{lines.other} more lines are not confirmed; confirm them in "
            "/keepfold reflect to use them here."
        }
        if lines.other
        else {}
    )
    return {
        "lines": lines.mine,
        "withheld": lines.withheld,
        "unconfirmed": lines.other,
        **hint,
    }


def _exemplar_row(s: dict) -> dict:
    """One voice sample as keepfold_as_me serves it: its labels plain, its text wrapped."""
    return {
        **{k: render.plain(str(s.get(k, "")), 80) for k in ("audience", "act", "channel", "day")},
        "origin": origin.AI if s.get("via") == "ai" else origin.YOU,
        "text": _wrap("voice", s["text"]),
    }


def _as_me_unknowns(asks: list, samples: list, card: list, aud: set[str], audience: str) -> list:
    """What keepfold_as_me could not find: lines to ask the user about and missing voice data."""
    unknowns = [_wrap("claim", t) for *_, t in sorted(asks)[:AS_ME_ASKS]]
    if not any(s.get("audience") in aud for s in samples):
        unknowns.append(f"no voice samples for {audience}")
    if not any(c["section"].lower() != "everyone" for c in card):
        unknowns.append(f"no voice card for {audience}")
    return unknowns


def _as_me_person(person: dict, ai: set) -> dict:
    """The audience's people page as keepfold_as_me serves it: the text wrapped and framed."""
    src = origin.AI if person["id"] in ai else origin.YOU
    return {
        "id": person["id"],
        "title": served_title(person["id"], person["title"], 80),
        "relation": person["relation"],
        "tier": person["tier"],
        "origin": src,
        "text": _wrap(person["id"], poison.frame(person["body"], src)),
    }
