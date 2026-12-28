"""The Review view: every board's cards as shown text, the badge count and Today's 5. The app
(app/routes/review.py) calls `view`; nothing here writes. Each board is built by one function."""

from __future__ import annotations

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
    siblings,
)

__all__ = (
    "_BOARD_ORDER",
    "_Context",
    "view",
    "tag_groups",
    "_today",
)

# the boards in the order the view lists them
_BOARD_ORDER = (
    "pending",
    "chats",
    "expired",
    "stale",
    "conflicts",
    "contra",
    "rules",
    "decisions",
    "forget",
    "forgetting",
    "retire_asks",
    "forget_asks",
    "imports",
    "unsafe",
    "interview",
    guarded.OUTSIDE,
    "crowded",
    "unhealthy",
    "unused",
    "promote",
)


# the boards that are housekeeping (filing suggestions); every other card is about you
TIDY = ("chats",)


def tag_groups(view: dict) -> dict:
    """Mark each card of `view`'s boards `group` ("tidy" or "about_you") and set `groups` to the
    cards per group. The app calls it again once it has added the night cards."""
    n = {"about_you": 0, "tidy": 0}
    for k in (*_BOARD_ORDER, "night", "sync_copies"):
        g = "tidy" if k in TIDY else "about_you"
        for x in view.get(k) or ():
            x["group"] = g
            n[g] += 1
    view["groups"] = n
    return view


class _Context:
    """What the boards of one `view` share: the vault, the log, the day, the producers paused,
    and the live claim rows with what the log says about them. Reading the rows writes nothing."""

    def __init__(self, vault, events: list[dict], today: str, off: set[str]) -> None:
        self.vault, self.events, self.today, self.off = vault, events, today, off
        self.hidden = claim_rows._private(vault)
        self.rows = [r for r in claims.tiers(vault, events) if r["page"] not in self.hidden]
        self.inferred = {r["id"] for r in self.rows if r["tier"] in limits.INFERRED}
        self.known = claim_rows.known_texts(vault)
        self.served = repeats.served_first(vault)
        self.back = repeats.reinforced(events, self.known, self.served)
        self.current = [r for r in self.rows if not claims.expired(r["text"], today)]

    def guess(self, cid) -> dict:
        """`guess: True` for a line shown as a guess (an AI app's inference)."""
        return {"guess": True} if cid in self.inferred else {}

    def said(self, cid: str) -> dict:
        """How often chats said the line, a fold (`reinforced`): {said: {times, last}} or {}."""
        x = self.back.get(cid)
        return {"said": {"times": len(x["sessions"]), "last": x["last"]}} if x else {}

    def side(self, r: dict) -> dict:
        """A claim row as one side of a card."""
        return {
            "page": r["page"],
            "id": r["id"],
            "text": claim_rows._shown(r["text"]),
            **self.said(r["id"]),
            **self.guess(r["id"]),
        }


def _printable(text: str) -> str:
    """`text` without control or invisible characters, for a card that shows a line as written."""
    return "".join(c for c in text if c.isprintable())


def _expired(ctx: _Context) -> list[dict]:
    return [
        {"page": r["page"], "id": r["id"], "text": claim_rows._shown(r["text"]), "until": until}
        for r in ctx.rows
        if (until := claims.expired(r["text"], ctx.today))
    ]


def _is_single(p: dict, seen: dict) -> bool:
    """A waiting line other than a teaching rule that fewer than SIGHTINGS chats proposed."""
    sessions = seen.get((p["page"], changes.text_hash(p["text"])), {}).get("sessions", ())
    return p["page"] != "teaching-contract" and len(sessions) < limits.SIGHTINGS


def _waiting(ctx: _Context) -> list[dict]:
    """The waiting lines: a single inference leaves SINGLE_DAYS after its stamp (inbox.md keeps
    it), a paused producer's lines are not offered, near-copies are one card."""
    seen = inbox._proposals(ctx.events)
    cut = changes.days_before(ctx.today, limits.SINGLE_DAYS)
    waiting = [
        {
            **p,
            "section": plain(p["section"], 80),
            "text": claim_rows._shown(p["text"]),
            "single": _is_single(p, seen),
            "guess": True,  # a waiting line is an unconfirmed guess
        }
        for p in inbox.pending(ctx.vault, ctx.today)
        if not (_is_single(p, seen) and (p["since"] or "~") < cut)
        and inbox.producer_of(seen, p["page"], p["text"]) not in ctx.off
    ]
    return [
        near_copies.merged(g, keys=[m["key"] for m in g["members"]])
        for page in dict.fromkeys(p["page"] for p in waiting)
        for g in near_copies.collapse([p for p in waiting if p["page"] == page])
    ]


def _stale_cards(ctx: _Context) -> list[dict]:
    old = aging.stale(ctx.rows, ctx.events, ctx.today, ctx.known, ctx.served)
    return [{**x, **ctx.said(x["id"])} for x in old]


def _conflict_cards(ctx: _Context) -> list[dict]:
    return [
        {
            "key": c["key"],
            "why": c["why"],
            "left": ctx.side(c["left"]),
            "right": ctx.side(c["right"]),
        }
        for c in near_copies.conflicts(ctx.current, ctx.events, ctx.known)
    ]


def _rule_cards(ctx: _Context) -> list[dict]:
    from keepfold import corrections  # reads imported pages: only the Review asks

    found = (
        []
        if "corrections" in ctx.off
        else corrections.proposals(ctx.vault, ctx.events, ctx.current)
    )
    return [
        {
            "key": x["key"],
            "text": claim_rows._shown(x["text"]),
            "chats": x["chats"],
            "page": x["page"],
        }
        for x in found
    ]


def _decision_cards(ctx: _Context) -> list[dict]:
    from keepfold import more_sources  # reads imported pages: only the Review asks

    found = [] if "decisions" in ctx.off else more_sources.decision_proposals(ctx.vault, ctx.events)
    return [
        {**x, "project": plain(x["project"], 80), "subject": plain(x["subject"], limits.SHOWN)}
        for x in found
    ]


def _forget_cards(ctx: _Context) -> list[dict]:
    from keepfold import tags  # it imports this package

    found = [] if "forget" in ctx.off else tags.forget_cards(ctx.vault, ctx.events, ctx.today)
    return [
        {
            "key": g["key"],
            "keys": [m["key"] for m in g["members"]],
            "text": plain(g["text"], limits.SHOWN),
            "candidates": list(
                {c["id"]: ctx.side(c) for m in g["members"] for c in m["candidates"]}.values()
            ),
        }
        for g in near_copies.collapse(found)
    ]


def _forgetting_cards(ctx: _Context) -> list[dict]:
    """The //forget sweeps inside their grace (forget.waiting): Undo cancels one."""
    from keepfold import forget

    return [
        {"key": x["key"], "text": plain(x["text"], limits.SHOWN), "hours": x["hours"]}
        for x in reversed(forget.waiting(ctx.events))
    ]


def _retire_cards(ctx: _Context) -> list[dict]:
    from keepfold import tags  # it imports this package

    return [
        {"key": x["key"], **ctx.side(x)} for x in tags.retire_asks(ctx.vault, ctx.events, ctx.today)
    ]


def _forget_ask_cards(ctx: _Context) -> list[dict]:
    """What an AI app proposed to forget (forget_ask): the user's Approve removes exactly these."""
    from keepfold import forget_ask

    asks = sorted(forget_ask.read(ctx.vault).items(), key=lambda x: -x[1]["ts"])
    return [
        {
            "key": code,
            "items": [
                {"id": i["id"], "kind": i["kind"], "label": plain(i["label"], limits.SHOWN)}
                for i in e["items"]
            ],
        }
        for code, e in asks
    ]


def _import_cards(ctx: _Context) -> list[dict]:
    from keepfold import sources

    return [
        {**x, "title": plain(x["title"], limits.SHOWN)}
        for x in sources.edited_pages(ctx.vault, ctx.events)
    ]


def _unsafe_cards(ctx: _Context) -> list[dict]:
    flagged = [
        x for x in guarded.unsafe_lines(ctx.vault, ctx.events) if x["page"] not in ctx.hidden
    ]
    sibs = siblings.of_flagged(ctx.vault, ctx.events, flagged)
    return [
        {
            "key": g["key"],
            "page": g["page"],
            "id": g["id"],
            "what": g["what"],
            "siblings": [s for m in g["members"] for s in sibs.get(m["key"], [])],
            "keys": [m["key"] for m in g["members"]],
            "ids": [m["id"] for m in g["members"]],
            "invisible": claims.invisible(g["what"]),
            "command": bool(g.get("command")),
            **ctx.guess(g["id"]),
            "text": claim_rows._shown(_printable(g["text"])),
        }
        for g in near_copies.collapse(flagged)
    ]


def _interview_cards(ctx: _Context) -> list[dict]:
    """The "about you" interview's next question, while the brain is still young (fewer than
    INTERVIEW_BELOW live lines) and a question is unsettled. Never one of Today's 5."""
    from keepfold import interview

    nxt = interview.status(ctx.vault)["next"]
    if not nxt or len(ctx.rows) >= limits.INTERVIEW_BELOW:
        return []
    return [{**nxt, "key": nxt["id"], "of": len(interview.QUESTIONS)}]


def _outside_cards(ctx: _Context) -> list[dict]:
    return [
        {
            "key": x["key"],
            "page": x["page"],
            "section": plain(x["section"] or "", 80),
            "id": x["id"],
            **ctx.guess(x["id"]),
            "text": claim_rows._shown(_printable(claims.strip_id(x["line"]).removeprefix("- "))),
        }
        for x in guarded.outside_lines(ctx.vault, ctx.events)
        if x["page"] not in ctx.hidden
    ]


def _capped_cards(ctx: _Context) -> tuple[list[dict], list[dict], list[dict]]:
    """(crowded, unhealthy, unused) cards, which share the month's cap in that order."""
    spare = monthly_cap._spare_left(ctx.events, ctx.today)
    lines, window = monthly_cap.crowded(ctx.vault, ctx.current) if spare else ([], 0)
    crowd = [
        {**ctx.side(x), "cut": x["cut"], "seen": x["seen"], "window": window} for x in lines[:spare]
    ]
    sick = []
    if spare > len(crowd):
        sick = monthly_cap.unhealthy(ctx.vault, ctx.events, ctx.today)[: spare - len(crowd)]
    room = spare - len(crowd) - len(sick)
    books, calls, since = [], 0, None
    if room > 0:
        books, calls, since = monthly_cap.unused(ctx.vault, ctx.events, ctx.today)
    return crowd, sick, [{**x, "calls": calls, "since": since} for x in books[:room]]


def _pin_cards(ctx: _Context) -> list[dict]:
    """The "Pin it to Core?" card: one a month at most."""
    return [
        {**ctx.side(x), "proofs": x["proofs"], "apps": x["apps"], "served": x["served"]}
        for x in pin_core.promote(ctx.vault, ctx.current, ctx.events, ctx.today)
    ]


def _guess_ids(boards: dict[str, list[dict]]) -> set[str]:
    """The ids of the claim lines shown as a guess on any board."""
    one_side = (
        *boards["stale"],
        *boards["unsafe"],
        *boards[guarded.OUTSIDE],
        *boards["crowded"],
        *boards["promote"],
    )
    marked = {x["id"] for x in one_side if x.get("guess")}
    for c in boards["conflicts"]:
        marked |= {s["id"] for s in (c["left"], c["right"]) if s.get("guess")}
    for g in boards["forget"]:
        marked |= {c["id"] for c in g["candidates"] if c.get("guess")}
    return marked


def _today_cards(ctx: _Context, boards: dict[str, list[dict]]) -> tuple[list[dict], int]:
    """(Today's cards, how many of the day's TODAY_MAX are left): the unsafe and outside lines
    first (always asked), then the Still your goal? card, then `_today`'s order."""
    goals = {r["id"] for r in ctx.rows if r["page"] == "goals"}
    left = max(0, limits.TODAY_MAX - producers.answered_today(ctx.events, ctx.today, goals))
    first = [{"type": "unsafe", "key": x["key"]} for x in boards["unsafe"]]
    first += [{"type": guarded.OUTSIDE, "key": x["key"]} for x in boards[guarded.OUTSIDE]]
    goal = [{"type": limits.GOAL, "key": x["key"]} for x in boards["stale"] if x.get("ask")]
    pairs = boards["conflicts"]
    if len(pairs) > 1:  # AI apps' use breaks ties inside this tier only; equal use keeps the order
        used = repeats.use(ctx.vault, ctx.events, ctx.today, ctx.known)
        pairs = sorted(
            pairs,
            key=lambda c: -sum(used.get(c[s]["id"], {}).get("n", 0) for s in ("left", "right")),
        )
    rest = goal + _today(boards["pending"], pairs, boards["rules"], boards["contra"])
    return first + rest[: max(0, left - len(first))], left


def view(vault, events, today: str, legacy: dict | None = None, private: bool = False) -> dict:
    """The Review view: every text is shown text (`_shown`). The badge `count` is the Today's 5
    cards still unanswered; `more` counts every board's cards. A single inference (a waiting line
    other than a teaching rule that fewer than SIGHTINGS chats proposed) leaves the view
    SINGLE_DAYS after its stamp (inbox.md keeps it), and `today` orders at most TODAY_MAX cards a
    day (`_today`). A `paused` producer's cards (`ledger`) are not offered; `paused` lists them for
    the Status line. A claim line on a card that chats said again carries `said` {times, last}
    (`reinforced`)."""
    events = list(events)
    led = producers.ledger(events, legacy)
    off = {p for p, x in led.items() if x["paused"]}
    ctx = _Context(vault, events, today, off)
    boards: dict[str, list[dict]] = {}
    boards["pending"] = _waiting(ctx)
    boards["expired"] = _expired(ctx)
    boards["stale"] = _stale_cards(ctx)
    boards["conflicts"] = _conflict_cards(ctx)
    boards["rules"] = _rule_cards(ctx)
    boards["decisions"] = _decision_cards(ctx)
    boards["forget"] = _forget_cards(ctx)
    boards["forgetting"] = _forgetting_cards(ctx)
    boards["retire_asks"] = _retire_cards(ctx)
    boards["forget_asks"] = _forget_ask_cards(ctx)
    boards["imports"] = _import_cards(ctx)
    boards["unsafe"] = _unsafe_cards(ctx)
    boards["interview"] = _interview_cards(ctx)
    boards[guarded.OUTSIDE] = _outside_cards(ctx)
    boards["crowded"], boards["unhealthy"], boards["unused"] = _capped_cards(ctx)
    boards["promote"] = _pin_cards(ctx)
    boards["contra"] = (
        [] if "night_contra" in off else contra_flags.contra_cards(vault, events, today, private)
    )
    from keepfold.night import cards  # the unsorted chats' cards

    boards["chats"] = [] if cards.PRODUCER in off else cards.view(vault, events)
    today_, left = _today_cards(ctx, boards)
    paused = [{"producer": p, "label": limits.PRODUCERS[p], **led[p]} for p in sorted(off)]
    return tag_groups(
        {
            **{k: boards[k] for k in _BOARD_ORDER},
            "today": today_,
            "today_left": left,
            "paused": paused,
            "count": len(today_),  # the badge counts only Today's 5 still unanswered
            "guesses": len(boards["pending"]) + len(_guess_ids(boards)),  # cards about a guess
            "more": sum(
                len(c) for k, c in boards.items() if k != "interview"
            ),  # a question is no chore
        }
    )


def _today(
    waiting: list[dict], pairs: list[dict], rules: list[dict], contra: list[dict] = ()
) -> list[dict]:
    """The order, as {type, key} of cards in the boards (after the unsafe lines, which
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
