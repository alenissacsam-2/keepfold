"""The blocks keepfold_prime adds after the light blocks of `keepfold.prime.core`.

Each `put_*` step appends one block (playbooks, related pages, pages touched lately that the
prompt names, visits, open mistakes, intentions) to the shared parts within the one character
budget `Pick.left`, and records what it served or cut in `Pick.xr` for the X-ray. `core` is the
`Keepfold` object whose index, log and session the steps read; the order of the steps is
`PrimeTools._prime_select`'s.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Any

from keepfold import (
    away,
    lesson_health,
    loops,
    origin,
    pending,
    poison,
    prime,
    procedures,
    profiles,
    render,
    since_last,
    why,
    xray,
)
from keepfold.events import local_day
from keepfold.index import STOPWORDS, _wrap
from keepfold.prime import (
    LEGEND,
    PLAYBOOK_SAYS,
    PRIME_CAPS,
    PRIME_COVERAGE_KEEP,
    PRIME_PLAYBOOKS,
    PRIME_RELATED_MIN,
)
from keepfold.textnorm import WORD_RE
from keepfold.toolkit import serve
from keepfold.tools.hints import COVERAGE_SAYS, LATELY_HEAD
from keepfold.tools.limits import PRIME_LATELY, PRIME_MISTAKES, PRIME_POOL, PRIME_RECALLS
from keepfold.tools.read import copies
from keepfold.vault.schema import ENUMS

PRIME_VISITS = 3  # visit items a prime adds
RESURFACE_SHARED = 2  # words an idea due again shares with the prompt: one ("plan") is noise
RESURFACE_POOL = 200  # the most overdue ideas kept per day to match the prompt against
TYPED_KINDS = ("concept", "decision", "assessment", "project")  # what the keyphrase search finds
# what a message asks for, not what it is about; question words are index.STOPWORDS.
# The resume phrases ("where did I leave off on X") ask for the session, not the topic.
ASK_PHRASES = re.compile(
    r"\b(?:teach me|quiz me|test me|explain|i (?:do not|don'?t|dont) (?:get|understand)"
    r"|what was i working on|where did i leave off|where i left off|what was i doing"
    r"|carry on with|continue with|get back to|left off|leave off|pick up)\b",  # not a bare
    # "continue" or "back to": a student asks about Python's `continue` or goes "back to basics"
    re.IGNORECASE,
)
REVIEW_STATUSES = ("proposed", "accepted")  # a decision in these has a review that can be missed


def page_line(p: Pick, i: str, text: str, reason: str = "") -> str:
    """`- [[id]] <origin tag> <day><reason> — <text>`: the text neutralised and framed by who wrote
    the page (`p.og(i)`, from stored provenance), as an AI app's page reads as quoted AI text;
    then a decision's status and, when its review day has passed, that it was missed. `reason`:
    the ` [why: ...]` tag (`why_tag`), before the text so the text stays last."""
    from keepfold.topics import page_date

    n, who = p.notes[i], p.og(i)
    day = page_date(i, n["fields"], n["body"])
    line = f"- [[{i}]] {origin.tag(who)}" + (f" {day}" if day else "") + reason + " — "
    return line + poison.frame(origin.neutral(text), who) + _decision_state(n, p.today)


def _decision_state(n: dict, today: str) -> str:
    """` (proposed, review was due 2026-12-16)` for a decision, else "": the status, and the
    review day only when it is past and the decision still stands."""
    status = n["fields"].get("status")
    if n["kind"] != "decision" or status not in ENUMS["decision", "status"]:
        return ""
    due = loops.parse_day(n["fields"].get("review_on"))
    missed = status in REVIEW_STATUSES and due is not None and due.isoformat() < today
    return f" ({status}, review was due {due})" if missed else f" ({status})"


def keyphrase(prompt: str) -> str:
    """The prompt without what it asks for ("quiz me on knapsack" -> "knapsack"); "" when it asks
    for nothing in particular, so a search on it would only repeat the first."""
    words = WORD_RE.findall(ASK_PHRASES.sub(" ", prompt).lower())
    kept = [w for w in words if w not in STOPWORDS]
    return " ".join(kept) if len(kept) < len(WORD_RE.findall(prompt)) else ""


def merge_hits(first: list[dict], second: list[dict]) -> list[dict]:
    """`first` and `second` alternately, `first` leading, each page once."""
    out: dict[str, dict] = {}
    for pair in zip_longest(first, second):
        for h in pair:
            if h is not None:
                out.setdefault(h["id"], h)
    return list(out.values())


def intention_line(og, r: dict) -> str:
    """One pending intention's line: its title and the cue that makes it due; a proposed
    decision says so. The idea to look at again (`resurface`) has a lead-in and no cue."""
    title, lead = origin.neutral(render.plain(r["title"], 70)), ""
    if r.get("resurface"):
        lead = "Worth a look again: "
    else:
        cue = origin.neutral(render.plain(r["trigger"], 40))
        title += f" (when: {cue}{'; proposed decision' if r['kind'] == 'decision' else ''})"
    return f"- {lead}[[{r['id']}]] {origin.tag(og(r['id']))} — " + poison.frame(title, og(r["id"]))


def resurfaced_idea(core, p: Pick) -> dict | None:
    """The one idea due to be shown again (loops.resurface) that shares two words with the prompt,
    was not shown today and is not among the pages the search found (Related has those), as an
    intention row; None otherwise. The most overdue are kept per day while no page changes."""
    from keepfold.prime import matching

    due = core.index.memo(
        f"resurface-{p.today}",
        lambda: loops.resurface_pages(p.notes, p.today, RESURFACE_POOL, p.evs),
    )
    seen, want = loops.shown_days(p.evs), matching.stems(p.prompt)
    for r in due:
        if (
            r["id"] in p.notes
            and r["id"] not in p.said
            and p.today not in seen.get(r["id"], ())
            and len(want & matching.stems(f"{r['title']} {r['summary']}")) >= RESURFACE_SHARED
        ):
            return {"id": r["id"], "kind": r["kind"], "title": r["title"], "resurface": True}
    return None


def _unattributed(_id: str) -> str:
    """`Pick.og` until `search` sets it."""
    return origin.YOU


@dataclass
class Pick:
    """What `_prime_select` hands from one block to the next: the blocks so far, the budget left
    and what the search found."""

    prompt: str
    save: bool  # False: a dry run, which writes no cache and exposes nothing
    xs: dict  # the X-ray settings: `mute` and `pin`
    xr: dict  # {"served", "trimmed"}: the ids each block shows or cut
    evs: list[dict]
    parts: list[str]
    left: list[int]  # [characters left], shared with `put`
    put: Callable
    quiet: Any = None
    hits: list[dict] = field(default_factory=list)
    hub: str | None = None
    said: dict = field(default_factory=dict)  # recall hit id -> its summary or title
    notes: dict = field(default_factory=dict)  # the index's pages: no private or hidden one
    og: Callable[[str], str] = _unattributed  # page id -> who wrote it
    books: list[str] = field(default_factory=list)  # the playbook ids already served
    shown: set[str] = field(
        default_factory=set
    )  # ids a block above served: out of Related and Lately
    q: Any = None  # what a date, an order or a service in the prompt asks for
    today: str = ""  # the local day, for a decision's missed review
    arms: dict = field(default_factory=dict)  # page id -> how the search found it (a hit's `match`)
    view: Any = None  # the one read of the log `start` made (its events are `evs`)
    toolkit_room: int = 0  # kept from the start for the toolkit block; `put_toolkit` returns it


def start(core, prompt: str, related_only: bool, save: bool, take: bool | None) -> Pick:
    """The first blocks: handoff notes other apps left, then `prime.core`'s light blocks."""
    xs, xr = xray.settings(core.vault), {"served": {}, "trimmed": {}}
    view = core.log.view()  # one read of the log, shared and never mutated
    # notes other apps left lead the prime, once, for the owner only (never a reader); a dry run
    # (save False) leaves them, and its room is kept from the start
    hand, room = (
        ("", 0)
        if core.role != "owner"
        else prime.handoff_block(
            core.vault,
            core._scopes(),
            core.sessions.client,
            core._now(),
            take=save if take is None else take,
        )
    )
    total = profiles.prime_chars(core.vault, core.sessions.client)  # this AI app's budget
    keep = PRIME_RELATED_MIN + PRIME_COVERAGE_KEEP  # given back by `reserve_coverage`, Related
    tk_room = serve.reserve(
        core, prompt
    )  # a prompt that names a task kind keeps room for its skills
    keep += tk_room
    parts, left = (
        ([], [total - room - keep])
        if related_only
        else prime.core(
            core.vault,
            prompt,
            view,
            core._now(),
            core._withheld(),
            xr,
            core._allow(),
            core.sessions.client,
            letter=core.role == "owner",  # the morning letter: never a reader
            reserve=room,
            total=total,
            keep=keep,
        )
    )
    if hand:
        parts.insert(0, hand)
        xr["served"]["handoff"] = [prime.HANDOFF_ID]
    return Pick(
        prompt,
        save,
        xs,
        xr,
        view.events,
        parts,
        left,
        prime.putter(parts, left),
        today=local_day(core._now()),
        view=view,
        toolkit_room=tk_room,
    )


def reserve_coverage(core, p: Pick) -> tuple[str, int]:
    """The coverage line and its room, kept from the start so it is last and never squeezed:
    the PRIME_COVERAGE_KEEP `start` held back, less the room the line takes."""
    cov = core._coverage()
    room = len(f"## Coverage\n{_wrap('coverage', cov)}\n{COVERAGE_SAYS}") + 2 if cov else 0
    p.left[0] += PRIME_COVERAGE_KEEP - room
    return cov, room


def search(core, p: Pick, semantic, topics) -> None:
    """Recall the pages the prompt is about and the topic hub, then keep what the blocks read."""
    p.quiet = core._quiet()
    p.notes = core.index._notes  # no private or hidden page, so none can be served below
    phrase, embed = keyphrase(p.prompt), semantic.embedder_at(core.vault.root)
    semantic.prefetch_queries(core.index, embed, [p.prompt, phrase], bare=[p.prompt])
    p.hits = semantic.search(core.index, p.prompt, PRIME_POOL, 1, quiet=p.quiet, save=p.save)[0]
    hub = topics.prompt_hub(core.index, embed, p.prompt, p.hits, p.save)
    p.hub = None if hub in p.xs["mute"] else hub
    if phrase:  # the typed pages a chat about the message may outrank
        typed = semantic.search(
            core.index, phrase, PRIME_POOL, 1, quiet=p.quiet, save=p.save, keep=_typed_ids(core, p)
        )[0]
        p.hits = merge_hits(typed, p.hits)
    p.hits = pending.drop_pending(p.hits, p.notes, p.evs)  # bare, unlearned: not served
    p.hits = copies.collapse(p.hits, p.notes, tag=True)  # near copies: the newest, "+N copies"
    p.said = {h["id"]: h.get("summary") or h["title"] for h in p.hits}
    p.og = core._origin()  # a tag on each page line, from stored provenance


def _typed_ids(core, p: Pick) -> Callable[[str], bool]:
    """Whether a page id is of a TYPED_KINDS kind. The search asks it of every match, so the ids
    are one set, kept while no page changes, not a row read per match."""
    ids = core.index.memo(
        "typed-ids", lambda: frozenset(i for i, n in p.notes.items() if n["kind"] in TYPED_KINDS)
    )
    return ids.__contains__


def put_intentions(core, p: Pick) -> None:
    """The pending intentions whose cue matches now (loops.active_intentions), then an idea to
    look at again, at most INTENTION_MAX lines in all; the owner only. The candidates are kept
    while no page changes."""
    if core.role != "owner":
        return
    notes = p.notes
    act = loops.active_intentions(
        core.index.memo("intentions", lambda: loops.intentions(notes)),
        notes,
        local_day(core._now()),
        p.prompt,
        core.sessions.client,
    )
    idea = resurfaced_idea(core, p) if len(act) < loops.INTENTION_MAX else None
    if idea and idea["id"] not in {r["id"] for r in act}:
        act.append(idea)
    says = loops.INTENTION_SAYS + (loops.RESURFACE_SAYS if idea else "")
    lines = prime.fit(
        [intention_line(p.og, r) for r in act],
        "intentions",
        PRIME_CAPS["intentions"] - len(says) - 1,
        p.left[0] - len(says) - 1,
    )
    if lines:
        p.put(loops.INTENTION_HEAD, "\n".join(lines), "intentions", PRIME_CAPS["intentions"], says)
        p.xr["served"]["intentions"] = [r["id"] for r in act[: len(lines)]]


def put_playbooks(core, p: Pick) -> None:
    """The playbooks the prompt matches lead, and are not repeated in Related or Lately."""
    found = core._playbooks(p.prompt, p.hits, p.notes, p.xs["mute"], p.evs)
    say = len(PLAYBOOK_SAYS) + 1  # the instruction line follows the wrapped lines
    # Related keeps a fifth (a tag on each line); the outcome sentence of PLAYBOOK_SAYS is not
    # paid out of the lines' room
    cap = PRIME_CAPS["related"] * 4 // 5 + len(lesson_health.says())
    lines = prime.fit(
        [ln for _, ln in found[:PRIME_PLAYBOOKS]], "playbooks", cap - say, p.left[0] - say
    )
    if any(ln.endswith(" (ask)") for ln in lines) and not any(
        b.startswith("## How to read the claims\n") for b in p.parts
    ):
        p.put("How to read the claims", LEGEND)
    if lines:
        p.put("Playbooks", "\n".join(lines), "playbooks", cap, PLAYBOOK_SAYS)
    if not (p.parts and p.parts[-1].startswith("## Playbooks\n")):
        lines = []  # put found no room
    p.books = [i for i, _ in found[: len(lines)]]
    p.xr["served"]["playbooks"] = p.books
    p.xr["trimmed"]["playbooks"] = [i for i, _ in found[len(lines) :]]
    put_how(core, p, found[: len(lines)])


def put_how(core, p: Pick, served: list[tuple[str, str]]) -> None:
    """The "How you usually do this" block of the top served playbook, when the dispatch fold
    (keepfold.procedures) has something to say about it, after the Playbooks block."""
    how = prime.how_block(core.vault, served, procedures.cached_runs(core.log.view()), p.today)
    if how:
        p.put(prime.HOW_HEAD, how.text, "how", prime.HOW_CHARS, how.says)


def put_toolkit(core, p: Pick) -> None:
    """The "Your toolkit for this" block (keepfold.toolkit.serve) when the prompt names a kind of
    task the owner has skills for, or none installed; the owner only. Uses an embedding model
    only when one is already in memory (never a load, so a prime stays as fast)."""
    from keepfold import semantic

    p.left[0] += p.toolkit_room  # the room kept from the start is the block's now
    if len(p.prompt.split()) < 2:
        return
    tk = serve.for_core(core, p.prompt, embed=semantic.loaded_embedder(), view=p.view)
    if tk:
        p.put(serve.HEAD, tk.text, serve.ID, serve.TOOLKIT_CHARS, tk.says)
        p.xr["toolkit"] = list(tk.names)  # a skill name is no page id: kept out of `served`


def related_ids(core, p: Pick) -> list[str]:
    """The pages Related lists: the X-ray's pins, then the ranked recall hits. Pages already
    served as a block (the playbooks, the Attempt first problem) and me/ pages (their lines are
    the blocks above) stay out of Related and Lately."""
    from keepfold import topics

    notes, xs = p.notes, p.xs
    p.shown = (
        set(p.books)
        | set(p.xr["served"].get(since_last.ID, ()))
        | {
            m
            for b in p.parts
            if b.startswith(f"## {prime.ATTEMPT_HEAD}\n")
            for m in re.findall(r"\[\[([^\]|#^]+)", b)
        }
    )
    # a date, an order or a service in the prompt filters and sorts the related pages
    # (keepfold.query), topped up past the pool by keyword within the range
    p.q = core._query(p.prompt)
    keep = core._q_keep(p.q, None)
    ranked = (
        core._q_hits(p.q, p.hits, keep, PRIME_POOL)
        if keep is not None or p.q.sort or p.q.when
        else p.hits
    )
    # the user's own statement above an outside page (not a me/ page: its lines are the blocks
    # above); the displayed tags stay `og`'s
    ranked = core._anchored(ranked, p.prompt, keep, p.evs, me=False, quiet=p.quiet)
    p.arms = {h["id"]: h.get("match") for h in ranked}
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
                and h["id"] not in p.shown
            ][:PRIME_RECALLS]
        )
    )
    return [i for i in ids if i not in p.shown and notes[i]["kind"] != "me"]  # pins too


def why_codes(core, p: Pick, i: str, arm: str | None) -> list[str]:
    """The reasons page `i` is served (keepfold.why): its X-ray pin, a due review, open mistakes
    and the way the search found it (`arm`)."""
    return why.codes(arm, pinned=i in p.xs["pin"], state=core.index.states.get(i), today=p.today)


def why_tag(p: Pick, i: str, cs: list[str]) -> str:
    """The ` [why: ...]` tag of page `i`'s line, the question's words its title or summary holds
    named."""
    n = p.notes[i]
    words = why.shared(prime.terms(p.prompt), f"{n['title']} {n['fields'].get('summary') or ''}")
    return why.tag(cs, words)


def related_line(p: Pick, i: str, cs: list[str]) -> str:
    """One Related line, its reasons `cs` (`why_codes`) tagged; a project page also lists its open
    Done when items (`notes` holds no private, hidden or withheld page)."""
    n = p.notes[i]
    line = page_line(
        p, i, p.said.get(i) or n["fields"].get("summary") or n["title"], why_tag(p, i, cs)
    )
    if n["kind"] == "project" and (t := prime.done_when(n["body"])):
        line += "\n" + poison.frame(t, p.og(i))
    return line


def put_related_and_lately(core, p: Pick, ids: list[str]) -> list[str]:
    """Related first, in the room `start` kept for it (PRIME_RELATED_MIN), then Lately; returns
    the Related lines that fit."""
    p.left[0] += PRIME_RELATED_MIN  # the room kept from the start is Related's now
    cs = {i: why_codes(core, p, i, (p.arms or {}).get(i)) for i in ids}
    rel = prime.fit_tails(
        [related_line(p, i, cs[i]) for i in ids],  # fit_tails drops a tail before it drops a page
        "related",
        PRIME_RELATED_MIN,
        p.left[0],
        "related",
    )
    if rel:
        p.put(
            "Related",
            "\n".join(rel),
            "related",
            PRIME_RELATED_MIN,
            prime.more(len(ids) - len(rel), "related"),
        )
    p.xr["served"]["related"], p.xr["trimmed"]["related"] = ids[: len(rel)], ids[len(rel) :]
    p.xr["why"] = {i: why.join(cs[i]) for i in ids[: len(rel)] if cs[i]}  # codes, never words
    put_lately(core, p, ids)
    return rel


def put_lately(core, p: Pick, related: list[str]) -> None:
    """Pages touched lately whose title shares a word with the prompt, out of what Related left;
    `notes` and the mutes keep private, hidden and withheld pages out, as for Related."""
    from keepfold import semantic

    notes, xs, words = p.notes, p.xs, prime.terms(p.prompt)
    recent = [
        i
        for i in core._lately(p.evs)
        if i in notes
        and i not in xs["mute"]
        and i not in related
        and i not in p.shown
        and notes[i]["kind"] != "me"
        and i != p.hub
        and not semantic.is_chat(notes[i])
        and not words.isdisjoint(WORD_RE.findall(notes[i]["title"].lower()))  # whole words
    ][:PRIME_LATELY]
    lat = prime.fit(
        [
            page_line(p, i, notes[i]["title"], why_tag(p, i, why_codes(core, p, i, "lately")))
            for i in recent
        ],
        "lately",
        PRIME_CAPS["related"] // 2,
        p.left[0],
    )
    if lat:
        p.put(LATELY_HEAD, "\n".join(lat), "lately", PRIME_CAPS["related"] // 2)
    p.xr["served"]["lately"] = recent[: len(lat)]
    p.xr["why"].update({i: why.join(why_codes(core, p, i, "lately")) for i in recent[: len(lat)]})


def put_visits(core, p: Pick, served_ids: list[str]) -> None:
    """The videos and pages visited the prompt is about (public titles only); then expose the
    session for each outside page Related served (`served_ids`), unless this is a dry run."""
    seen = core._visits(p.prompt, p.q, limit=PRIME_VISITS, expose=False)
    core._prime_seen = bool(seen)  # a title served is outside text (`_visits`): exposes
    if p.save and seen:
        core.sessions.expose()
    vis = prime.fit(seen, "visits", PRIME_CAPS["related"] // 2, p.left[0])
    if vis:
        p.put("Visits", "\n".join(vis), "visits", PRIME_CAPS["related"] // 2)
    for i in served_ids if p.save else []:
        core._expose_on(i, p.notes[i]["kind"], p.notes[i]["fields"])


def put_mistakes(core, p: Pick) -> None:
    """The open mistakes on the hit concepts, as keepfold_context lists them. An AI app may have
    written a mistake page (keepfold_add), so its line has the origin tag too."""
    notes, mute = p.notes, p.xs["mute"]
    ids = list(
        dict.fromkeys(
            m
            for h in p.hits
            if h.get("kind") == "concept" and h.get("match") != "linked"
            for m in getattr(core.index.states.get(h["id"]), "open_mistakes", None) or []
            if notes.get(m, {}).get("kind") == "mistake" and m not in mute
        )
    )[:PRIME_MISTAKES]
    mis = prime.fit(
        [page_line(p, m, notes[m]["fields"].get("summary") or notes[m]["title"]) for m in ids],
        "mistakes",
        PRIME_CAPS["mistakes"],
        p.left[0],
        "mistake",
    )
    if mis:
        p.put(
            "Open mistakes",
            "\n".join(mis),
            "mistakes",
            PRIME_CAPS["mistakes"],
            prime.more(len(ids) - len(mis), "mistake"),
        )
    p.xr["served"]["mistakes"], p.xr["trimmed"]["mistakes"] = ids[: len(mis)], ids[len(mis) :]


def put_capture(core, p: Pick, related_only: bool, take: bool | None) -> None:
    """The chat-capture line, last so it is the first thing left out when room is short; the
    owner's full prime only."""
    core._prime_capture = False
    if core.role == "owner" and core._allow() is None and not related_only:
        line = prime.capture_line(
            core.vault, p.evs, core._now(), p.left[0], p.save if take is None else take
        )
        if line:
            p.parts.append(line)
            p.left[0] -= len(line) + 2
            core._prime_capture = True


def put_away(core, p: Pick, related_only: bool) -> None:
    """The "Back after a break" block (keepfold.away): after AWAY_DAYS with no activity of the
    user's own, the first full prime of the day offers at most MAX_PROPOSALS things that changed
    (the new decisions, reviews piled up, a clash that waits), never acting on them. The owner's
    own server only; before `put_since`, whose lines skip the decision this one names."""
    if related_only or core.role != "owner":
        return
    last = away.last_active(p.evs, p.today)
    if last is None or away.days_away(p.today, last[0]) < away.AWAY_DAYS:
        return
    if away.shown_today(core.vault, p.today):
        return
    mute = p.xs["mute"]
    news = away.new_decisions(p.evs, last[1], p.notes, mute)
    pile = away.piled(core.index.states, p.notes, p.today, mute)
    offers: list[tuple[str, list[str]]] = []  # (line, the page ids it names)
    if news:
        n = f"{len(news)} new decision{'s' * (len(news) != 1)}"
        latest = page_line(p, news[0], p.notes[news[0]]["title"])[2:]
        offers.append((f"- {n} since {last[0]}, the latest: {latest}", news[:1]))
    if pile >= away.PILED:
        offers.append((f"- {pile} reviews are due. Offer a short review.", []))
    if away.clash_waits(p.evs, p.today):
        offers.append((away.CLASH, []))
    offers = offers[: away.MAX_PROPOSALS]
    lines = prime.fit([ln for ln, _ in offers], away.ID, away.CAP, p.left[0] - len(away.SAYS) - 1)
    if lines:
        p.put(away.HEAD, "\n".join(lines), away.ID, away.CAP, away.SAYS)
        p.xr["served"][away.ID] = [i for _, ids in offers[: len(lines)] for i in ids]
        if p.save:
            p.xr["away"] = p.today  # the X-ray row: it shows once a day


def put_since(core, p: Pick, related_only: bool) -> None:
    """The "Since you last looked" block (keepfold.since_last): the pages added or changed since
    this app's previous prime, at most MAX_LINES, each page once and none a block above served.
    A full prime of the owner's own server only; nothing to say, no block. Titles are note text,
    so framed and wrapped like Related's."""
    if p.save:
        p.xr["upto"] = p.evs[-1]["id"] if p.evs else ""  # the next prime's cursor (X-ray row)
    if related_only or core.role != "owner":
        return
    since = since_last.last_look(core.vault, core.sessions.client)
    if since is None:
        return
    served = {i for ids in p.xr["served"].values() for i in ids}
    news = [
        (i, what)
        for i, what in since_last.changed(p.evs, since, p.notes)
        if i not in served and i not in p.xs["mute"]
    ]
    lines = prime.fit(
        [
            f"- {what}: " + page_line(p, i, p.notes[i]["title"])[2:]
            for i, what in news[: since_last.MAX_LINES]
        ],
        since_last.ID,
        since_last.CAP,
        p.left[0],
    )
    if lines:
        p.put(since_last.HEAD, "\n".join(lines), since_last.ID, since_last.CAP, since_last.SAYS)
        p.xr["served"][since_last.ID] = [i for i, _ in news[: len(lines)]]
