"""keepfold_prime and keepfold_as_me: what an AI app reads about the user before it answers or
writes as them. A mixin of `keepfold.tools.keepfold.Keepfold`."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from keepfold import (
    claims,
    delta,
    lesson_health,
    loops,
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
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.prime import (
    LEGEND,
    PLAYBOOK_SAYS,
    PRIME_CAPS,
    PRIME_MAX,
    PRIME_PLAYBOOKS,
    PRIME_PROMPT,
)
from keepfold.prime_hook import OFF_LINE
from keepfold.tools.framing import page_label, served_title
from keepfold.tools.hints import AS_ME_NEXT, CHAT_NEXT, COVERAGE_SAYS, LATELY_HEAD, TAGS_NEXT
from keepfold.tools.limits import (
    AS_ME_ASKS,
    AS_ME_TASK,
    COVERAGE_KINDS,
    COVERAGE_MAX,
    LATELY_DAYS,
    PRIME_LATELY,
    PRIME_MISTAKES,
    PRIME_POOL,
    PRIME_RECALLS,
)
from keepfold.vault import VaultError, invalid, scan_secrets

log = logging.getLogger(__name__)
PRIME_VISITS = 3  # SEARCH3: visit items a prime adds
SETTLE_IDS = 2  # tests or plans a full prime asks about, at most
CASCADE_ASKS = 3  # plans resting on a changed premise a full prime asks about, at most

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


def _coverage(index) -> str:
    """PrimeTools._coverage's walk over the index's pages."""
    from keepfold.semantic import is_chat
    from keepfold.topics import page_date

    span: dict[str, list] = {}
    for i, n in index.iter_notes(COVERAGE_KINDS):
        label = " ".join(page_label(n).split())[:30]
        name = (
            "browsing"
            if n["kind"] == "browse"
            else "journal"
            if n["kind"] == "journal"
            else f"{label} chats"
            if label and is_chat(n)
            else label or "notes"
        )
        s = span.setdefault(name, [0, "", ""])
        s[0] += 1
        if d := page_date(i, n["fields"], n["body"])[:7]:
            s[1], s[2] = min(s[1] or d, d), max(s[2], d)
    rows = sorted(span.items(), key=lambda kv: (-kv[1][0], kv[0]))
    out = [
        k + (f" {a}" if a else "") + (f" to {b}" if b != a else "")
        for k, (_, a, b) in rows[:COVERAGE_MAX]
    ]
    return ", ".join(out) + (
        f", +{len(rows) - COVERAGE_MAX} more sources" if len(rows) > COVERAGE_MAX else ""
    )


class PrimeTools:
    """keepfold_prime, keepfold_as_me, `_prime_select` and `_lately`."""

    def _coverage(self) -> str:
        """RR-5: the sources the index holds, with their month ranges, most pages first:
        imports by `Source:` label, imported chats by app, browsing, journal and the user's
        own notes. Only what MCP sees: the index has no private page and no private browsing.
        "" when there is nothing. Kept while no page changes (`Index.memo`)."""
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
            p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
            c = p.get("change") if e.get("kind") == "change" else None
            ids = (
                [c.get("id")]
                if isinstance(c, dict)
                else (p.get("ids") if e.get("kind") == "log" and p.get("kind") == "touch" else None)
            )
            out += [i for i in ids or [] if isinstance(i, str) and i not in out]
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
        if not isinstance(prompt, str) or not prompt.strip():
            raise invalid("prompt must be the user's message.")
        prompt = prompt[:PRIME_PROMPT]
        # A24: //off serves nothing and logs or saves nothing for this chat (LogTools._go_off);
        # no `chat` id, so its turns are never logged; other chats on this server go on
        if tags.off(prompt) or (related_only and self._chat and self._chat[0] in self._chats_off()):
            # a full prime is a new chat; related_only goes on with the current one
            self._go_off(self._chat[0] if related_only and self._chat else None)
            return {"context": "", "next": OFF_LINE}
        chat = self._chat_log(prompt, new=not related_only)
        s = self.sessions.current
        if not related_only and self.role == "owner" and s is not None and s.mode == "ambient":
            # a full prime starts a new chat: one ambient session per chat, so undo is per chat
            self.sessions.close(summary="auto-closed: new chat")
            self.session = None
            self._reset()
        tagged = self._tags(prompt, hooked=related_only)
        # R5a's baseline is format step 0006's (keepfold.migrations), no longer taken here
        parts, xr, hits = self._prime_picked(prompt, related_only)
        context = "\n\n".join(parts)
        if chat and not related_only:  # G3: a later turn's delta never repeats these
            self._served(chat).update(c for c, _ in delta.claim_lines(self.vault, parts))
        xray.record(
            self.vault,
            "keepfold_prime",
            self.sessions.client,
            xr["served"],
            xr["trimmed"],
            len(context),
        )
        touch = xr["served"]["hub"]
        # one ask per chat: a named problem's Attempt first line (prime.core, or the hook's
        # copy of it) wins over a due concept's offer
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
        return self._said(
            self._query(prompt),
            {  # what a date or an order was read as
                "context": context,
                "touch": touch,
                **({"chat": chat} if chat else {}),
                **({"tags": tagged} if tagged else {}),
                "next": self._next(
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
                    + offer
                    + (
                        ""
                        if related_only
                        else self._settle_ask()
                        + ("" if offer or attempt else self._next_question_ask())
                    )
                )
                + (TAGS_NEXT if tagged else "")
                + (CHAT_NEXT.format(chat=chat) if chat else ""),
            },
        )

    def _next_question_ask(self) -> str:
        """A student's one next retrieval question (planner.next_question: a confident miss or
        the most overdue concept, with its past question); "" for another edition, a client
        with no learning pages, or when nothing is due. The question is note text, so wrapped."""
        from keepfold import access, planner

        if self.role != "owner" or not access.scope_kind(self._scopes(), "assessment"):
            return ""
        q = planner.next_question(
            self.vault, self.catalog, self.index.states, local_day(self._now())
        )  # the questions: levels' resumable fold
        if not q:
            return ""
        return (
            f" Offer one closed-book question first, ask how sure (1-4) before they answer, "
            f"skip it if they are busy: [[{render.esc(q['id'])}]] ({q['why']}). Asked before: "
            + _wrap(q["id"], q["question"][: render.CUE_CHARS])
        )

    def _settle_ask(self) -> str:
        """A full prime's one ask per chat: at most SETTLE_IDS tests that need a date or a
        result, then plans past their deadline (planner.unsettled), then at most CASCADE_ASKS
        plans resting on a changed premise (Keepfold._cascade: "Is [[plan]] still on? [[test]]
        is done."); "" when there are none. The owner only, and tests only for a client whose
        profile has learning pages."""
        from keepfold import access, planner

        if self.role != "owner":
            return ""
        day = local_day(self._now())
        tests = access.scope_kind(self._scopes(), "assessment")
        rows = planner.unsettled(
            planner.assessments(self.vault) if tests else [],
            day,
            planner.overdue_plans(self.vault, day),
        )[:SETTLE_IDS]
        notes, asked = self.index._notes, {r["id"] for r in rows}
        on = [
            f"Is [[{render.esc(i)}]] still on? {why}."
            for i, (why, _) in sorted(self._cascade().items())
            if notes.get(i, {}).get("kind") == "track" and i not in asked
        ][:CASCADE_ASKS]
        still = " ".join([*on, "If not, record it: set_field status done or dropped."])
        if not rows:
            return f" If it fits, ask once: {still}" if on else ""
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
            + (f" Ask too: {still}" if on else "")
        )

    def _prime_picked(
        self, prompt: str, related_only: bool = False, take: bool | None = None
    ) -> tuple[list[str], dict, list[dict]]:
        """`_prime_select`, through the brain's result cache (R56, keepfold.prefetch) when this
        core has one. A hit skips only the computation: the exposures it made on a miss (a
        visit or an outside page served exposes the session) are made again, and everything
        `keepfold_prime` does after the selection runs as always. Nothing here may fail the
        call: a cache that cannot be read or written is a miss. `take` False (the prefetch):
        a handoff note is shown, not taken, and then nothing is stored."""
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
            parts, xr, hits, seen = got
            if seen:
                self.sessions.expose()
            for i in xr["served"].get("related", ()):  # SEC8, as the miss does
                self._expose_on(i, notes[i]["kind"], notes[i]["fields"])
            self._prime_stored = True
            return parts, xr, hits
        parts, xr, hits = self._prime_select(prompt, related_only, take=take, refresh=False)
        # a handoff note is taken, the morning letter is served once a day (the X-ray row this
        # call writes is what says so) and a capture line is shown once: a hit must not repeat
        if not (xr["served"].get("handoff") or xr["served"].get("letter") or self._prime_capture):
            try:
                if prefetch.marker(self) == mark:  # nothing moved while it ran: else a stale entry
                    cache.put(k, mark, (parts, xr, hits, self._prime_seen))
                    self._prime_stored = True
            except Exception as e:  # noqa: BLE001
                log.warning("prime cache not stored (%s)", type(e).__name__)
        return parts, xr, hits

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

        xs, xr = xray.settings(self.vault), {"served": {}, "trimmed": {}}
        view = self.log.view()  # one read of the log, shared and never mutated
        evs = view.events
        # HANDOFF: notes other apps left lead the prime, once, for the owner only (never a
        # reader); a dry run (save False) leaves them, and its room is kept from the start
        hand, room = (
            ("", 0)
            if self.role != "owner"
            else prime.handoff_block(
                self.vault,
                self._scopes(),
                self.sessions.client,
                self._now(),
                take=save if take is None else take,
            )
        )
        parts, left = (
            ([], [PRIME_MAX - room])
            if related_only
            else prime.core(
                self.vault,
                prompt,
                view,
                self._now(),
                self._withheld(),
                xr,
                self._allow(),
                self.sessions.client,
                letter=self.role == "owner",  # LETTERP: never a reader
                reserve=room,
            )
        )
        if hand:
            parts.insert(0, hand)
            xr["served"]["handoff"] = [prime.HANDOFF_ID]
        put = prime.putter(parts, left)
        if refresh:
            self._refresh_index()
        # RR-5: the coverage line goes last, its room kept from the start
        cov = self._coverage()
        room = len(f"## Coverage\n{_wrap('coverage', cov)}\n{COVERAGE_SAYS}") + 2 if cov else 0
        left[0] -= room
        quiet = self._quiet()
        hits = semantic.search(self.index, prompt, PRIME_POOL, 1, quiet=quiet, save=save)[0]
        hub = topics.prompt_hub(
            self.index, semantic.embedder_at(self.vault.root), prompt, hits, save
        )
        hub = None if hub in xs["mute"] else hub
        said = {h["id"]: h.get("summary") or h["title"] for h in hits}
        notes = self.index._notes  # no private or hidden page, so none can be served below
        og = self._origin()  # R05: a tag on each page line, from stored provenance
        # R08: the pending intentions whose cue matches now (loops.active_intentions), at most
        # 2 lines; the owner only. The candidates are kept while no page changes.
        if self.role == "owner":
            act = loops.active_intentions(
                self.index.memo("intentions", lambda: loops.intentions(notes)),
                notes,
                local_day(self._now()),
                prompt,
                self.sessions.client,
            )
            say = len(loops.INTENTION_SAYS) + 1
            lines = prime.fit(
                [
                    f"- [[{r['id']}]] {origin.tag(og(r['id']))} — "
                    + poison.frame(
                        origin.neutral(render.plain(r["title"], 70))
                        + f" (when: {origin.neutral(render.plain(r['trigger'], 40))})",
                        og(r["id"]),
                    )
                    for r in act
                ],
                "intentions",
                PRIME_CAPS["intentions"] - say,
                left[0] - say,
            )
            if lines:
                put(
                    loops.INTENTION_HEAD,
                    "\n".join(lines),
                    "intentions",
                    PRIME_CAPS["intentions"],
                    loops.INTENTION_SAYS,
                )
                xr["served"]["intentions"] = [r["id"] for r in act[: len(lines)]]
        # G4: the playbooks the prompt matches lead, out of the Related budget, and are not
        # repeated in Related or Lately
        before, found = left[0], self._playbooks(prompt, hits, notes, xs["mute"], evs)
        say = len(PLAYBOOK_SAYS) + 1  # the instruction line follows the wrapped lines
        # Related keeps a fifth (R05: a tag on each line); L3: the outcome sentence of
        # PLAYBOOK_SAYS is not paid out of the lines' room
        cap = PRIME_CAPS["related"] * 4 // 5 + len(lesson_health.says())
        lines = prime.fit(
            [ln for _, ln in found[:PRIME_PLAYBOOKS]], "playbooks", cap - say, left[0] - say
        )
        if any(ln.endswith(" (ask)") for ln in lines) and not any(
            p.startswith("## How to read the claims\n") for p in parts
        ):
            put("How to read the claims", LEGEND)
        if lines:
            put("Playbooks", "\n".join(lines), "playbooks", cap, PLAYBOOK_SAYS)
        if not (parts and parts[-1].startswith("## Playbooks\n")):
            lines = []  # put found no room
        pcost = before - left[0]
        books = ([i for i, _ in found[: len(lines)]], [i for i, _ in found[len(lines) :]])
        xr["served"]["playbooks"], xr["trimmed"]["playbooks"] = books
        # L10: pages already served as a block (the playbooks, the Attempt first problem) and
        # me/ pages (their lines are the blocks above, or the hook's) stay out of Related and
        # Lately
        shown = set(books[0]) | {
            m
            for b in parts
            if b.startswith(f"## {prime.ATTEMPT_HEAD}\n")
            for m in re.findall(r"\[\[([^\]|#^]+)", b)
        }
        # a date, an order or a service in the prompt filters and sorts the related pages
        # (keepfold.query), topped up past the pool by keyword within the range
        q = self._query(prompt)
        keep = self._q_keep(q, None)
        ranked = self._q_hits(q, hits, keep, PRIME_POOL) if keep is not None or q.sort else hits
        # S10b: the user's own statement above an outside page (not a me/ page: its lines are
        # the blocks above); the displayed tags below stay `og`'s
        ranked = self._anchored(ranked, prompt, keep, evs, me=False, quiet=quiet)
        ids = list(
            dict.fromkeys(  # X-ray pins first, then the ranked hits
                [i for i in sorted(xs["pin"]) if i in notes and not topics.is_hub(notes[i])]
                + [
                    h["id"]
                    for h in ranked
                    if (n := notes.get(h["id"]))
                    and not topics.is_hub(n)
                    and n["kind"] != "me"
                    and h["id"] not in xs["mute"]
                    and h["id"] not in shown
                ][:PRIME_RECALLS]
            )
        )
        ids = [i for i in ids if i not in shown and notes[i]["kind"] != "me"]  # pins too
        # RR-21: pages touched lately, out of the Related budget; `notes` and the mutes keep
        # private, hidden and withheld pages out, as for Related
        recent = [
            i
            for i in self._lately(evs)
            if i in notes
            and i not in xs["mute"]
            and i not in ids
            and i not in shown
            and notes[i]["kind"] != "me"
            and i != hub
            and not semantic.is_chat(notes[i])
        ][:PRIME_LATELY]
        lat = prime.fit(
            [
                f"- [[{i}]] {origin.tag(og(i))} — "
                + poison.frame(origin.neutral(notes[i]["title"]), og(i))
                for i in recent
            ],
            "lately",
            min(PRIME_CAPS["related"] // 2, PRIME_CAPS["related"] - pcost),
            left[0],
        )
        cost = pcost + (len(_wrap("lately", "\n".join(lat))) + len(LATELY_HEAD) + 6 if lat else 0)
        # DONEW: a project page also lists its open Done when items (notes holds no private,
        # hidden or withheld page; fit_tails drops the tail before it drops a page)
        rel = prime.fit_tails(
            [
                f"- [[{i}]] {origin.tag(og(i))} — "
                + poison.frame(
                    origin.neutral(
                        said.get(i) or notes[i]["fields"].get("summary") or notes[i]["title"]
                    ),
                    og(i),
                )
                + (
                    ("\n" + poison.frame(t, og(i)))
                    if notes[i]["kind"] == "project" and (t := prime.done_when(notes[i]["body"]))
                    else ""
                )
                for i in ids
            ],
            "related",
            PRIME_CAPS["related"] - cost,
            left[0] - cost + pcost,
            "related",
        )
        if lat:  # before Related: it holds for the day, Related is this prompt's
            put(LATELY_HEAD, "\n".join(lat), "lately", cost)
        xr["served"]["lately"] = recent[: len(lat)]
        if rel:
            put(
                "Related",
                "\n".join(rel),
                "related",
                PRIME_CAPS["related"] - cost,
                prime.more(len(ids) - len(rel), "related"),
            )
        xr["served"]["related"], xr["trimmed"]["related"] = ids[: len(rel)], ids[len(rel) :]
        # SEARCH3: the videos and pages visited the prompt is about (public titles only)
        seen = self._visits(prompt, q, limit=PRIME_VISITS, expose=False)
        self._prime_seen = bool(seen)  # a title served is outside text (`_visits`): SEC8
        if save and seen:
            self.sessions.expose()
        vis = prime.fit(seen, "visits", PRIME_CAPS["related"] // 2, left[0])
        if vis:
            put("Visits", "\n".join(vis), "visits", PRIME_CAPS["related"] // 2)
        for i in (
            ids[: len(rel)] if save else []
        ):  # SEC8: an outside page served exposes; no dry run
            self._expose_on(i, notes[i]["kind"], notes[i]["fields"])
        # open mistakes on the hit concepts, as keepfold_context lists them
        ids = list(
            dict.fromkeys(
                m
                for h in hits
                if h.get("kind") == "concept" and h.get("match") != "linked"
                for m in getattr(self.index.states.get(h["id"]), "open_mistakes", None) or []
                if notes.get(m, {}).get("kind") == "mistake" and m not in xs["mute"]
            )
        )[:PRIME_MISTAKES]
        # R70: an AI app wrote a mistake page (keepfold_add), so its line has the origin tag too
        mis = prime.fit(
            [
                f"- [[{m}]] {origin.tag(og(m))} — "
                + poison.frame(
                    origin.neutral(notes[m]["fields"].get("summary") or notes[m]["title"]), og(m)
                )
                for m in ids
            ],
            "mistakes",
            PRIME_CAPS["mistakes"],
            left[0],
            "mistake",
        )
        if mis:
            put(
                "Open mistakes",
                "\n".join(mis),
                "mistakes",
                PRIME_CAPS["mistakes"],
                prime.more(len(ids) - len(mis), "mistake"),
            )
        xr["served"]["mistakes"], xr["trimmed"]["mistakes"] = ids[: len(mis)], ids[len(mis) :]
        left[0] += room
        if cov:
            put("Coverage", cov, "coverage", room, COVERAGE_SAYS)
        # CAPTURE: last, so it is the first thing left out when room is short; owner's full prime
        self._prime_capture = False
        if self.role == "owner" and self._allow() is None and not related_only:
            line = prime.capture_line(
                self.vault, evs, self._now(), left[0], save if take is None else take
            )
            if line:
                parts.append(line)
                left[0] -= len(line) + 2
                self._prime_capture = True
        xr["served"]["hub"] = [hub] if hub and hub not in self.touched else []
        return parts, xr, hits

    def _playbooks(
        self, prompt: str, hits: list[dict], notes: dict, mute: set[str], evs: list[dict]
    ) -> list[tuple[str, str]]:
        """G4: prime.playbooks under this client's profile."""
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
        """PHASE4 V3: what writing as the user to `audience` may draw on, act-grade only; one
        event read; `_call` refuses it while the kill switch is on."""
        if not isinstance(task, str) or not task.strip() or len(task) > AS_ME_TASK:
            raise invalid(f"task must be 1 to {AS_ME_TASK} characters.")
        scan_secrets(task)
        voice.check_audience(audience)
        if act is not None and act not in voice.ACTS:
            raise invalid(f"act must be one of {', '.join(voice.ACTS)}.")
        if channel is not None and channel not in voice.CHANNELS:
            raise invalid(f"channel must be one of {', '.join(voice.CHANNELS)}.")
        person = people.get(self.vault, audience)
        if audience.startswith(people.PREFIX) and person is None:
            raise VaultError(
                "unknown_id",
                f"No people page '{audience}'; add it with "
                "keepfold_add(kind='person') or use a tag such as professor.",
            )
        tags = {audience, "everyone"} | (
            {person["relation"]} if person and person["relation"] else set()
        )
        events, now = list(self.log.iter_events()), self._now()
        served = self._served_claims(events)
        allowed = share.allowed(self.vault, audience) - self._withheld()
        mine, card, asks, other, withheld = [], [], [], 0, 0
        every = claims.tiers(self.vault, events)
        replaced = prime.implicit_fold(self.vault, events, every)[0]  # S07: a replaced value
        for i, r in enumerate(every):
            if claims.expired(r["text"], local_day(now)) or r["id"] in replaced:  # agenda 4
                continue
            if r["page"] == "voice":
                if r["section"].lower() not in tags:
                    continue
            elif r["page"] not in allowed:  # share tier: nothing of it leaves the server
                withheld += 1
                continue
            label, score = served.get((r["page"], r["section"], r["text"]), ("", 0.5))
            if label.endswith(" (ask)"):
                asks.append((-score, -i, r["text"]))
            if not claims.act_grade(r, label):
                other += r["page"] != "voice"
                continue
            row = {"section": r["section"], "text": _wrap("claim", r["text"])}
            if r["page"] == "voice":
                card.append((r["section"].lower() == "everyone", -score, -i, row))
            else:
                mine.append((-score, -i, {"page": r["page"], **row}))
        mine, card = [x[-1] for x in sorted(mine)], [x[-1] for x in sorted(card)]
        aud = tags - {"everyone"}
        samples = voice.exemplars(self.vault, aud, act, channel)
        ai = origin.ai_pages(events)  # R70: what an AI app wrote carries its origin, as in recall
        unknowns = [_wrap("claim", t) for *_, t in sorted(asks)[:AS_ME_ASKS]]
        if not any(s.get("audience") in aud for s in samples):
            unknowns.append(f"no voice samples for {audience}")
        if not any(c["section"].lower() != "everyone" for c in card):
            unknowns.append(f"no voice card for {audience}")
        out = {
            "self": {
                "lines": mine,
                "withheld": withheld,
                "unconfirmed": other,
                **(
                    {
                        "hint": f"{other} more lines are not confirmed; confirm them in "
                        "/keepfold reflect to use them here."
                    }
                    if other
                    else {}
                ),
            },
            "voice": {
                "card": card,
                "exemplars": [
                    {
                        **{
                            k: render.plain(str(s.get(k, "")), 80)
                            for k in ("audience", "act", "channel", "day")
                        },
                        "origin": origin.AI if s.get("via") == "ai" else origin.YOU,
                        "text": _wrap("voice", s["text"]),
                    }
                    for s in samples
                ],
            },
            "unknowns": unknowns,
            "next": AS_ME_NEXT,
        }
        if person:
            src = origin.AI if person["id"] in ai else origin.YOU
            out["person"] = {
                "id": person["id"],
                "title": served_title(person["id"], person["title"], 80),
                "relation": person["relation"],
                "tier": person["tier"],
                "origin": src,
                "text": _wrap(person["id"], poison.frame(person["body"], src)),
            }
        self._access("as_me", task=task, audience=audience)
        return out
