"""The Review view: every board's cards as shown text, the badge count and Today's 5. The app
(app/routes/review.py) calls `view`; nothing here writes. Each board is built by one function."""

from __future__ import annotations

import datetime as dt

from keepfold import claims
from keepfold.render import plain

from . import (
    aging,
    changes,
    claim_rows,
    contra_flags,
    guarded,
    inbox,
    limits,
    monthly_cap,
    near_copies,
    pin_core,
    producers,
    repeats,
)

__all__ = (
    "view",
    "_today",
)


def view(vault, events, today: str, legacy: dict | None = None, private: bool = False) -> dict:
    """The Review view: every text is shown text (`_shown`). D4: the badge `count` is the
    Today's 5 cards still unanswered; `more` counts every board's cards. R3-4: a
    single inference (a waiting line other than a teaching rule that fewer than SIGHTINGS
    chats proposed) leaves the view SINGLE_DAYS after its stamp (inbox.md keeps it), and
    `today` orders at most TODAY_MAX cards a day (`_today`). RR-10: a `paused` producer's
    cards (`ledger`) are not offered; `paused` lists them for the Status line. G5b-4: a claim
    line on a card that chats said again carries `said` {times, last} (`reinforced`)."""
    events = list(events)
    led = producers.ledger(events, legacy)
    off = {p for p, x in led.items() if x["paused"]}
    hidden = claim_rows._private(vault)
    rows = [r for r in claims.tiers(vault, events) if r["page"] not in hidden]  # writes nothing
    inferred = {
        r["id"] for r in rows if r["tier"] in limits.INFERRED
    }  # A23: the lines shown as guesses

    def guess(cid) -> dict:
        return {"guess": True} if cid in inferred else {}

    expired = [
        {"page": r["page"], "id": r["id"], "text": claim_rows._shown(r["text"]), "until": until}
        for r in rows
        if (until := claims.expired(r["text"], today))
    ]
    seen, cut = (
        inbox._proposals(events),
        (dt.date.fromisoformat(today) - dt.timedelta(days=limits.SINGLE_DAYS)).isoformat(),
    )

    def single(p: dict) -> bool:
        return (
            p["page"] != "teaching-contract"
            and len(seen.get((p["page"], changes.text_hash(p["text"])), {}).get("sessions", ()))
            < limits.SIGHTINGS
        )

    waiting = [
        {
            **p,
            "section": plain(p["section"], 80),
            "text": claim_rows._shown(p["text"]),
            "single": single(p),
            "guess": True,
        }  # A23: a waiting line is an unconfirmed guess
        for p in inbox.pending(vault, today)
        if not (single(p) and (p["since"] or "~") < cut)
        and inbox.producer_of(seen, p["page"], p["text"]) not in off
    ]
    waiting = [
        {
            **{k: v for k, v in g.items() if k != "members"},
            "keys": [m["key"] for m in g["members"]],
        }  # D5: one card per near-copy group
        for page in dict.fromkeys(p["page"] for p in waiting)
        for g in near_copies.collapse([p for p in waiting if p["page"] == page])
    ]
    known = claim_rows.known_texts(vault)
    back = repeats.reinforced(events, known)

    def said(cid: str) -> dict:  # G5b-4: how often chats said the line, a fold (`reinforced`)
        x = back.get(cid)
        return {"said": {"times": len(x["sessions"]), "last": x["last"]}} if x else {}

    old = [{**x, **said(x["id"])} for x in aging.stale(rows, events, today, known)]

    def side(r: dict) -> dict:
        return {
            "page": r["page"],
            "id": r["id"],
            "text": claim_rows._shown(r["text"]),
            **said(r["id"]),
            **guess(r["id"]),
        }

    current = [r for r in rows if not claims.expired(r["text"], today)]  # = live_rows
    pairs = [
        {"key": c["key"], "why": c["why"], "left": side(c["left"]), "right": side(c["right"])}
        for c in near_copies.conflicts(current, events, known)
    ]
    from keepfold import corrections, more_sources  # read imported pages: only the Review asks

    rules = [
        {
            "key": x["key"],
            "text": claim_rows._shown(x["text"]),
            "chats": x["chats"],
            "page": x["page"],
        }
        for x in ([] if "corrections" in off else corrections.proposals(vault, events, current))
    ]
    decisions = [
        {**x, "project": plain(x["project"], 80), "subject": plain(x["subject"], limits.SHOWN)}
        for x in ([] if "decisions" in off else more_sources.decision_proposals(vault, events))
    ]
    from keepfold import tags  # it imports this module

    forget = [
        {
            "key": g["key"],
            "keys": [m["key"] for m in g["members"]],
            "text": plain(g["text"], limits.SHOWN),
            "candidates": list(
                {c["id"]: side(c) for m in g["members"] for c in m["candidates"]}.values()
            ),
        }
        for g in near_copies.collapse(
            [] if "forget" in off else tags.forget_cards(vault, events, today)
        )
    ]
    from keepfold import sources

    imports = [
        {**x, "title": plain(x["title"], limits.SHOWN)} for x in sources.edited_pages(vault, events)
    ]
    unsafe = [
        {
            "key": g["key"],
            "page": g["page"],
            "id": g["id"],
            "what": g["what"],
            "keys": [m["key"] for m in g["members"]],
            "ids": [m["id"] for m in g["members"]],
            "invisible": claims.invisible(g["what"]),
            "command": bool(g.get("command")),
            **guess(g["id"]),
            "text": claim_rows._shown("".join(c for c in g["text"] if c.isprintable())),
        }
        for g in near_copies.collapse(
            [x for x in guarded.unsafe_lines(vault, events) if x["page"] not in hidden]
        )
    ]
    outside = [
        {
            "key": x["key"],
            "page": x["page"],
            "section": plain(x["section"] or "", 80),
            "id": x["id"],
            **guess(x["id"]),
            "text": claim_rows._shown(
                "".join(c for c in claims.strip_id(x["line"]).removeprefix("- ") if c.isprintable())
            ),
        }
        for x in guarded.outside_lines(vault, events)
        if x["page"] not in hidden
    ]
    spare = monthly_cap._spare_left(
        events, today
    )  # G7: crowded first, then unused, within the month's cap
    lines, window = monthly_cap.crowded(vault, current) if spare else ([], 0)
    crowd = [
        {**side(x), "cut": x["cut"], "seen": x["seen"], "window": window} for x in lines[:spare]
    ]
    # R82 L4: the unhealthy playbooks share the monthly cap, after the crowded lines
    sick = (
        monthly_cap.unhealthy(vault, events, today)[: spare - len(crowd)]
        if spare > len(crowd)
        else []
    )
    room = spare - len(crowd) - len(sick)
    books, calls, since = monthly_cap.unused(vault, events, today) if room > 0 else ([], 0, None)
    books = [{**x, "calls": calls, "since": since} for x in books[:room]]
    pin = [
        {**side(x), "proofs": x["proofs"], "apps": x["apps"], "served": x["served"]}
        for x in pin_core.promote(vault, current, events, today)
    ]  # R28a: one a month at most
    marked = {x["id"] for x in (*old, *unsafe, *outside, *crowd, *pin) if x.get("guess")}
    marked |= {s["id"] for c in pairs for s in (c["left"], c["right"]) if s.get("guess")}
    marked |= {c["id"] for g in forget for c in g["candidates"] if c.get("guess")}
    left = max(
        0,
        limits.TODAY_MAX
        - producers.answered_today(events, today, {r["id"] for r in rows if r["page"] == "goals"}),
    )
    contra = (
        [] if "night_contra" in off else contra_flags.contra_cards(vault, events, today, private)
    )
    first = (
        [{"type": "unsafe", "key": x["key"]} for x in unsafe]  # G6: always asked, first
        + [{"type": guarded.OUTSIDE, "key": x["key"]} for x in outside]
    )  # R5a: likewise
    goal = [
        {"type": limits.GOAL, "key": x["key"]} for x in old if x.get("ask")
    ]  # 1b: next, when room
    today_ = first + (goal + _today(waiting, pairs, rules, contra))[: max(0, left - len(first))]
    from keepfold.night import cards  # CHAT-SORTING-3DEC §7: the unsorted chats' cards

    sort = [] if cards.PRODUCER in off else cards.view(vault, events)
    return {
        "pending": waiting,
        "chats": sort,
        "expired": expired,
        "stale": old,
        "conflicts": pairs,
        "contra": contra,
        "rules": rules,
        "decisions": decisions,
        "forget": forget,
        "imports": imports,
        "unsafe": unsafe,
        guarded.OUTSIDE: outside,
        "crowded": crowd,
        "unhealthy": sick,
        "unused": books,
        "promote": pin,
        "today": today_,
        "today_left": left,
        "paused": [{"producer": p, "label": limits.PRODUCERS[p], **led[p]} for p in sorted(off)],
        "count": len(today_),  # D4: the badge counts only Today's 5 still unanswered
        "guesses": len(waiting) + len(marked),  # A23: cards about a guess, in every board
        "more": len(waiting)
        + len(expired)
        + len(old)
        + len(pairs)
        + len(contra)
        + len(rules)
        + len(decisions)
        + len(forget)
        + len(imports)
        + len(unsafe)
        + len(outside)
        + len(crowd)
        + len(sick)
        + len(books)
        + len(pin)
        + len(sort),
    }


def _today(
    waiting: list[dict], pairs: list[dict], rules: list[dict], contra: list[dict] = ()
) -> list[dict]:
    """R3-4's order, as {type, key} of cards in the boards (after G6's unsafe lines, which
    `view` puts first): teaching-rule proposals, then contradiction pairs, repeated
    corrections, and last the other waiting lines that 2+ chats proposed (a single inference
    never)."""
    rule = [p for p in waiting if p["page"] == "teaching-contract"]
    return (
        [{"type": "pending", "key": p["key"]} for p in rule]
        + [{"type": "conflict", "key": c["key"]} for c in pairs]
        + [{"type": limits.CONTRA, "key": c["key"]} for c in contra]
        + [{"type": "rule", "key": x["key"]} for x in rules]
        + [
            {"type": "pending", "key": p["key"]}
            for p in waiting
            if p not in rule and not p["single"]
        ]
    )
