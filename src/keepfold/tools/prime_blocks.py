"""The blocks keepfold_prime adds after the light blocks of `keepfold.prime.core`.

Each `put_*` step appends one block (playbooks, related pages, pages touched lately, visits, open
mistakes, intentions) to the shared parts within the one character budget `Pick.left`, and
records what it served or cut in `Pick.xr` for the X-ray. `core` is the `Keepfold` object whose
index, log and session the steps read; the order of the steps is `PrimeTools._prime_select`'s.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from keepfold import lesson_health, loops, origin, poison, prime, render, xray
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.prime import (
    LEGEND,
    PLAYBOOK_SAYS,
    PRIME_CAPS,
    PRIME_MAX,
    PRIME_PLAYBOOKS,
)
from keepfold.tools.hints import COVERAGE_SAYS, LATELY_HEAD
from keepfold.tools.limits import PRIME_LATELY, PRIME_MISTAKES, PRIME_POOL, PRIME_RECALLS

PRIME_VISITS = 3  # visit items a prime adds


def page_line(og, i: str, text: str) -> str:
    """`- [[id]] <origin tag> — <text>`: the text neutralised and framed by who wrote the page
    (`og(id)`, from stored provenance), as an AI app's page reads as quoted AI text."""
    return f"- [[{i}]] {origin.tag(og(i))} — " + poison.frame(origin.neutral(text), og(i))


def intention_line(og, r: dict) -> str:
    """One pending intention's line: its title and the cue that makes it due."""
    return f"- [[{r['id']}]] {origin.tag(og(r['id']))} — " + poison.frame(
        origin.neutral(render.plain(r["title"], 70))
        + f" (when: {origin.neutral(render.plain(r['trigger'], 40))})",
        og(r["id"]),
    )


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
    hits: list[dict] | None = None
    hub: str | None = None
    said: dict | None = None  # recall hit id -> its summary or title
    notes: dict | None = None  # the index's pages: no private or hidden one
    og: Callable | None = None  # page id -> who wrote it
    books: list[str] | None = None  # the playbook ids already served
    pcost: int = 0  # characters the Playbooks block cost
    shown: set[str] | None = None  # ids a block above served: out of Related and Lately
    q: Any = None  # what a date, an order or a service in the prompt asks for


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
    parts, left = (
        ([], [PRIME_MAX - room])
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
        )
    )
    if hand:
        parts.insert(0, hand)
        xr["served"]["handoff"] = [prime.HANDOFF_ID]
    return Pick(prompt, save, xs, xr, view.events, parts, left, prime.putter(parts, left))


def reserve_coverage(core, p: Pick) -> tuple[str, int]:
    """The coverage line and its room, kept from the start so it is last and never squeezed."""
    cov = core._coverage()
    room = len(f"## Coverage\n{_wrap('coverage', cov)}\n{COVERAGE_SAYS}") + 2 if cov else 0
    p.left[0] -= room
    return cov, room


def search(core, p: Pick, semantic, topics) -> None:
    """Recall the pages the prompt is about and the topic hub, then keep what the blocks read."""
    p.quiet = core._quiet()
    p.hits = semantic.search(core.index, p.prompt, PRIME_POOL, 1, quiet=p.quiet, save=p.save)[0]
    hub = topics.prompt_hub(
        core.index, semantic.embedder_at(core.vault.root), p.prompt, p.hits, p.save
    )
    p.hub = None if hub in p.xs["mute"] else hub
    p.said = {h["id"]: h.get("summary") or h["title"] for h in p.hits}
    p.notes = core.index._notes  # no private or hidden page, so none can be served below
    p.og = core._origin()  # a tag on each page line, from stored provenance


def put_intentions(core, p: Pick) -> None:
    """The pending intentions whose cue matches now (loops.active_intentions), at most 2 lines;
    the owner only. The candidates are kept while no page changes."""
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
    say = len(loops.INTENTION_SAYS) + 1
    lines = prime.fit(
        [intention_line(p.og, r) for r in act],
        "intentions",
        PRIME_CAPS["intentions"] - say,
        p.left[0] - say,
    )
    if lines:
        p.put(
            loops.INTENTION_HEAD,
            "\n".join(lines),
            "intentions",
            PRIME_CAPS["intentions"],
            loops.INTENTION_SAYS,
        )
        p.xr["served"]["intentions"] = [r["id"] for r in act[: len(lines)]]


def put_playbooks(core, p: Pick) -> None:
    """The playbooks the prompt matches lead, out of the Related budget, and are not repeated in
    Related or Lately."""
    before, found = p.left[0], core._playbooks(p.prompt, p.hits, p.notes, p.xs["mute"], p.evs)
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
    p.pcost = before - p.left[0]
    p.books = [i for i, _ in found[: len(lines)]]
    p.xr["served"]["playbooks"] = p.books
    p.xr["trimmed"]["playbooks"] = [i for i, _ in found[len(lines) :]]


def related_ids(core, p: Pick) -> list[str]:
    """The pages Related lists: the X-ray's pins, then the ranked recall hits. Pages already
    served as a block (the playbooks, the Attempt first problem) and me/ pages (their lines are
    the blocks above) stay out of Related and Lately."""
    from keepfold import topics

    notes, xs = p.notes, p.xs
    p.shown = set(p.books) | {
        m
        for b in p.parts
        if b.startswith(f"## {prime.ATTEMPT_HEAD}\n")
        for m in re.findall(r"\[\[([^\]|#^]+)", b)
    }
    # a date, an order or a service in the prompt filters and sorts the related pages
    # (keepfold.query), topped up past the pool by keyword within the range
    p.q = core._query(p.prompt)
    keep = core._q_keep(p.q, None)
    ranked = core._q_hits(p.q, p.hits, keep, PRIME_POOL) if keep is not None or p.q.sort else p.hits
    # the user's own statement above an outside page (not a me/ page: its lines are the blocks
    # above); the displayed tags stay `og`'s
    ranked = core._anchored(ranked, p.prompt, keep, p.evs, me=False, quiet=p.quiet)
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


def related_line(p: Pick, i: str) -> str:
    """One Related line; a project page also lists its open Done when items (`notes` holds no
    private, hidden or withheld page)."""
    n = p.notes[i]
    line = page_line(p.og, i, p.said.get(i) or n["fields"].get("summary") or n["title"])
    if n["kind"] == "project" and (t := prime.done_when(n["body"])):
        line += "\n" + poison.frame(t, p.og(i))
    return line


def put_lately_and_related(core, p: Pick, ids: list[str]) -> list[str]:
    """Pages touched lately, then Related; returns the Related lines that fit."""
    from keepfold import semantic

    notes, xs = p.notes, p.xs
    # pages touched lately, out of the Related budget; `notes` and the mutes keep private, hidden
    # and withheld pages out, as for Related
    recent = [
        i
        for i in core._lately(p.evs)
        if i in notes
        and i not in xs["mute"]
        and i not in ids
        and i not in p.shown
        and notes[i]["kind"] != "me"
        and i != p.hub
        and not semantic.is_chat(notes[i])
    ][:PRIME_LATELY]
    lat = prime.fit(
        [page_line(p.og, i, notes[i]["title"]) for i in recent],
        "lately",
        min(PRIME_CAPS["related"] // 2, PRIME_CAPS["related"] - p.pcost),
        p.left[0],
    )
    cost = p.pcost + (len(_wrap("lately", "\n".join(lat))) + len(LATELY_HEAD) + 6 if lat else 0)
    rel = prime.fit_tails(
        [related_line(p, i) for i in ids],  # fit_tails drops a tail before it drops a page
        "related",
        PRIME_CAPS["related"] - cost,
        p.left[0] - cost + p.pcost,
        "related",
    )
    if lat:  # before Related: it holds for the day, Related is this prompt's
        p.put(LATELY_HEAD, "\n".join(lat), "lately", cost)
    p.xr["served"]["lately"] = recent[: len(lat)]
    if rel:
        p.put(
            "Related",
            "\n".join(rel),
            "related",
            PRIME_CAPS["related"] - cost,
            prime.more(len(ids) - len(rel), "related"),
        )
    p.xr["served"]["related"], p.xr["trimmed"]["related"] = ids[: len(rel)], ids[len(rel) :]
    return rel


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
        [page_line(p.og, m, notes[m]["fields"].get("summary") or notes[m]["title"]) for m in ids],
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
