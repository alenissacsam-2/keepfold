"""The teacher step of keepfold_prime and chat_turn: gather what the card says about the concept a
message names, put the card as a block and describe the moment as the structured `teach` field.

`core` is the `Keepfold` object whose index, log and catalog the steps read. The card text is
note text (titles, mistake pages, what an AI app said it taught), so it is neutralised here and
wrapped as the Teacher block; `keepfold.prime.teacher` holds the rules and the wording.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from types import SimpleNamespace

from keepfold import (
    access,
    claims,
    delta,
    flags,
    levels,
    origin,
    planner,
    poison,
    profiles,
    render,
    xray,
)
from keepfold.events import local_day
from keepfold.planner import remedial, unsure
from keepfold.prime import teacher
from keepfold.prime.memo import fold_ctx

WATCH_MAX = 100  # characters of the open mistake's Pattern and Fix
SUMMARY_MAX = 120
NEEDS_MAX = 3
LOW_RECALL = 0.5  # under this retrievability a concept is likely forgotten


def active(core) -> bool:
    """The Student edition's owner, for a client that may see learning pages."""
    return (
        core.role == "owner"
        and flags.edition() == "student"
        and access.scope_kind(core._scopes(), "assessment")
    )


def five(core) -> bool:
    """Does this app have the five-tool profile (no study tools)?"""
    return profiles.tools(core.vault, core.sessions.client) == "five"


def first_concept(core, hits: list[dict], notes: dict, mute: set[str]) -> str | None:
    """The first recalled concept the card may be about: a real match (not a page that only
    links to one), in the catalog, visible to this client and not muted."""
    entries = core.catalog.entries
    for h in hits:
        i = h["id"]
        real = h.get("kind") == "concept" and h.get("match") != "linked"
        if real and i in notes and i in entries and i not in mute:
            return i
    return None


def _text(text: str, limit: int, who: str = origin.YOU) -> str:
    """Note text as one safe line: markup stripped, bracket lookalikes neutralised, framed as
    quoted text when an AI app wrote it and it reads as an instruction."""
    return poison.frame(origin.neutral(render.plain(text, limit)), who)


def _section(body: str, name: str) -> str:
    m = re.search(rf"^## {name}\n(.*?)(?=^## |\Z)", body, re.MULTILINE | re.DOTALL)
    return " ".join(m[1].split()) if m else ""


def _watch(st, notes: dict, mute: set[str], og) -> str:
    """The first open mistake of the concept that the client may see: its Pattern and Fix."""
    for m in getattr(st, "open_mistakes", None) or []:
        n = notes.get(m)
        if n is None or n["kind"] != "mistake" or m in mute:
            continue
        pattern, fix = _section(n["body"], "Pattern"), _section(n["body"], "Fix")
        return _text(f"{pattern} Fix: {fix}" if fix else pattern or n["title"], WATCH_MAX, og(m))
    return ""


def _back(core, p, cid: str) -> str:
    """ "Go back to A first: ..." when `cid` was missed and a prerequisite is weak; else ""."""
    r = remedial.route(core.catalog, core.index.states, p.evs, cid, may_name=p.notes.__contains__)
    titles = {s.id: _text(core.catalog.entries[s.id].title, 30) for s in r.steps} if r else {}
    return remedial.says(r, titles) if r else ""


def _checked_days(st, today: str) -> int | None:
    last = getattr(st, "last_review", None)
    return None if last is None else (date.fromisoformat(today) - last.date()).days


def _style(core, today: str, prompt: str = "", xr: dict | None = None) -> str:
    """The learning style lines the student likes (teacher.style_slots, from the fold-cached claim
    rows), joined; the dropped ones go to `xr["style"]` (then `teach.style_dropped`) as
    claim ids with their reasons."""
    rows = claims.cached_tiers(core.log.view(), fold_ctx(core.vault, today, core.sessions.client))
    kept, drops = teacher.style_slots(rows, lambda r: origin.claim(r) == origin.YOU, prompt)
    if xr is not None and drops:
        xr["style"] = [{"id": r["id"], "why": why} for r, why in drops]
    return "; ".join(_text(claims.strip_since(r["text"]), 50) for r in kept)


def facts(core, cid: str, p, *, full: bool) -> teacher.Facts:
    """What the card says about `cid`. `p`: the prime's Pick (notes, mutes, origin, day, events);
    only the day is read for the one-line card, the rest only for a full one."""
    st, e = core.index.states.get(cid), core.catalog.entries[cid]
    f = teacher.Facts(
        cid,
        _text(e.title, 40),
        levels.label(st),
        checked=_checked_days(st, p.today),
        forgotten=getattr(st, "retrievability", None) is not None
        and st.retrievability < LOW_RECALL,
    )
    if not full:
        return f
    notes = p.notes
    f.needs = [
        f"{_text(core.catalog.entries[r].title, 40)} ({levels.label(core.index.states.get(r))})"
        for r in e.requires
        if r in notes and r in core.catalog.entries
    ][:NEEDS_MAX]
    f.back = _back(core, p, cid)
    f.watch = _watch(st, notes, p.xs["mute"], p.og)
    last, times = teacher.taught_facts(p.evs, cid)
    if last:
        f.taught = (last[0], _text(last[1], SUMMARY_MAX, origin.AI) or "(no summary)")
    f.times = times if getattr(st, "unchecked", False) else 0
    f.checked_ever = bool(getattr(st, "attempts", 0))
    f.style = _style(core, p.today, getattr(p, "prompt", ""), getattr(p, "xr", None))
    return f


def _unsure(core, p) -> str:
    """The card's unsure line: the topics the student left unsure or skipped that this client
    may see (visible, not muted), "" for none. A fold of the events (`planner.unsure`)."""
    if not any(map(unsure.is_mark, p.evs)):  # nearly every prime: nothing to fold
        return ""
    entries = core.catalog.entries
    titles = [
        _text(entries[m.concept].title, 30)
        for m in unsure.open_marks(p.evs, levels.problem_concepts(core.vault))
        if m.concept in entries and m.concept in p.notes and m.concept not in p.xs["mute"]
    ]
    return teacher.unsure_line(titles)


def put_teacher(core, p) -> None:
    """The Teacher block (a full card for a teach or clarify message, one line for any other)
    and `xr["teach"]`, the moment as a field the AI app can act on. Nothing for another
    edition. The block is put before Related, so it takes only the room the fixed blocks left."""
    if not active(core):
        return
    m, cid = teacher.moment(p.prompt), first_concept(core, p.hits, p.notes, p.xs["mute"])
    line = _unsure(core, p)
    text = ""
    if cid:
        full = m in (teacher.TEACH, teacher.CLARIFY)
        f = facts(core, cid, p, full=full)
        f.unsure = line
        text = teacher.card(f, full, p.left[0])
    elif line:  # no concept named: the unsure line alone
        text = teacher.unsure_block(line, p.left[0])
    if text:
        p.put("Teacher", text, "teacher", teacher.CARD_MAX)
    dropped = p.xr.pop("style", [])  # written by _style while the card was built
    if field := teach_field(core, m, cid):
        p.xr["teach"] = {**field, **({"style_dropped": dropped} if dropped else {})}


def put_energy_offer(core, p) -> None:
    """A one-line "Today" block offering the short plan after a low-energy journal line. It
    offers only: the plan is never switched here. Keepfold's own words, so not wrapped."""
    if active(core) and (line := planner.energy_offer(core.vault, p.today)):
        p.put("Today", line, None, 120)


def teach_field(core, m: str, cid: str | None) -> dict:
    """`{moment, concept, next_calls}`: what the moment is and the calls it may lead to; {} when
    there is no concept and no moment, so nothing an app could act on."""
    if cid is None and m == teacher.UNKNOWN:
        return {}
    return {"moment": m, "concept": cid, "next_calls": teacher.next_calls(m, five(core))}


def turn(core, user: str, seen: set[str]) -> tuple[str, dict]:
    """A later turn of a primed chat (chat_turn): (the one card line for a concept the message
    names that the chat was not served, wrapped; the `teach` field). ("", {}) for another
    edition, a greeting or an ack. `seen` takes the concept, so a chat is told once."""
    if not active(core) or delta.trivial(user):
        return "", {}
    try:
        core._refresh_index()
        notes, mute = core.index._notes, xray.settings(core.vault)["mute"]
        hits = core.index.find(user, "concept", 3) or core.index.find(
            user, "concept", 3, any_word=True
        )
        cid = first_concept(core, hits, notes, mute)
        line = ""
        if cid and f"teach:{cid}" not in seen:
            seen.add(f"teach:{cid}")
            p = SimpleNamespace(today=local_day(core._now()))
            line = delta.teach_block(teacher.card(facts(core, cid, p, full=False), full=False))
        return line, teach_field(core, teacher.moment(user), cid)
    except Exception:  # noqa: BLE001  (the turn is logged either way, as `_turn_delta`)
        logging.getLogger(__name__).warning("chat_turn teacher skipped", exc_info=True)
        return "", {}
