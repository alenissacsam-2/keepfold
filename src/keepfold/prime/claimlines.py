"""Serving claim lines: their labels, the ones held back, and the lines of one me/ page.

Every claim line carries a tier (the user's own, or an AI app's guess). Here the tier becomes
the label a line is served with, the lines held back while a Review card waits are found, and
`claim_items` lists the lines of one me/ page, best first. Part of `keepfold.prime`.
"""

from __future__ import annotations

import re

from keepfold import cascade, claims, implicit, origin, poison, review, xray
from keepfold.vault import Vault, is_private, read_notes

from . import pages

__all__ = [
    "LEGEND",
    "ASK_WEIGHT",
    "implicit_fold",
    "served_claims",
    "held",
    "_app",
    "cross_app",
    "claim_ids",
    "_guess_framed",
    "claim_items",
]

LEGEND = "(ask) = check with the user. [AI] guess; unmarked = [you]."
ASK_WEIGHT = 0.3  # an (ask) line ranks at this fraction of a plain one


def implicit_fold(
    vault: Vault, events, rows: list[dict] | None = None, today: str | None = None
) -> tuple[set[str], dict[str, str]]:
    """`keepfold.implicit.fold` over the live claim lines of the non-private me/ pages:
    ({claim ids of the older lines an unmarked newer value replaces}, {id of the newer line: its
    "was X, now Y? (ask)" label}). `rows`: claims.tiers' result when the caller has it."""
    rows = claims.tiers(vault, events) if rows is None else rows
    if not any(implicit.values(r["text"])[0] for r in rows):
        return set(), {}
    hidden = {n.id for n in read_notes(vault, "me") if is_private(n)}
    return implicit.fold(
        [r for r in rows if r["page"] not in hidden and claims.is_live(r, today)],
        claims.written_days(events),
        review.owned,
    )


def served_claims(
    vault: Vault, events: list[dict], rows: list[dict] | None = None, today: str | None = None
) -> dict:
    """{(page, section, text): (label, score)} for each live claim, by tier alone.
    The user's own lines (typed, legacy, confirmed) are served plain; (ask) for agent or
    exposed, or a yes the model relayed from claims.RELAYED_FROM, ranked below plain lines.
    A me/goals line that rests on a changed one (cascade.goal_lines) is (ask) too.
    `rows`: claims.tiers' result when the caller has it. With local day `today`, a line
    older than its page's half-life (claims.half_lived) is (ask) too; none without it.
    The newer line of an implicit supersede (implicit.fold) is labelled "was X, now Y? (ask)"
    and keeps its plain rank; its older line is held (`held`)."""
    out = {}
    every = claims.rows(vault)
    hidden = (
        {n.id for n in read_notes(vault, "me") if is_private(n)}
        if any(r["status"] == "past" and r["page"] in cascade.PAGES for r in every)
        else set()
    )
    stale = cascade.goal_lines(every, hidden)
    rows = claims.tiers(vault, events) if rows is None else rows
    old = claims.half_lived(rows, events, today) if today else set()
    moved = implicit_fold(vault, events, rows, today)[1]
    for r in rows:
        ask = (
            origin.claim(r) == origin.AI
            or (r["page"] == cascade.GOALS and r["id"] in stale)
            or r["id"] in old
        )
        out[r["page"], r["section"], r["text"]] = (
            moved.get(r["id"]) or (" (ask)" if ask else ""),
            0.5 * (ASK_WEIGHT if ask and r["id"] not in moved else 1),
        )
    return out


def _held_by_review(vault: Vault, events: list[dict], today: str, rows) -> set[str]:
    """The claim ids and card keys of lines the Review cards hold: lines flagged unsafe,
    lines changed outside Keepfold, and the older line of an implicit supersede."""
    out = {xray.claim(x["id"]) for x in review.unsafe_lines(vault, events)}
    for x in review.outside_lines(vault, events):
        out.add(x["key"])
        if x["id"]:
            out.add(xray.claim(x["id"]))
    return out | {xray.claim(i) for i in implicit_fold(vault, events, rows, today)[0]}


def _pair_holds(pair: tuple, tier: dict, lines: list[dict]) -> bool:
    """Does the recorded (old, new, why, rule) pair hold its older line back? A weak guess holds
    nothing: both lines are served."""
    old, new, why, rule = pair
    if why != "update":
        return True
    owner_vs_guess = not review.owned(tier.get(old, {})) or review.owned(tier.get(new, {}))
    return owner_vs_guess and (rule == review.RULE or review.still_guessed(old, new, lines))


def _held_by_pairs(vault: Vault, events: list[dict], today: str, rows, pairs: dict) -> set[str]:
    """The older line of each recorded pair that is held while both lines are live on
    non-private pages."""
    hidden = {n.id for n in read_notes(vault, "me") if is_private(n)}
    lines = [r for r in claims.rows(vault) if claims.is_live(r, today) and r["page"] not in hidden]
    live = {(r["page"], r["id"]) for r in lines}
    waiting = [p for p in pairs.values() if p[0] in live and p[1] in live]
    tier = {}
    if any(p[2] == "update" for p in waiting):
        tier = {
            (r["page"], r["id"]): r for r in (claims.tiers(vault, events) if rows is None else rows)
        }
    return {xray.claim(w[0][1]) for w in waiting if _pair_holds(w, tier, lines)}


def held(vault: Vault, events, today: str, rows: list[dict] | None = None) -> set[str]:
    """The `^c-…` ids of lines held back while a Review card waits: the older line of each
    recorded pair (claims.recorded_pairs: `update_of`, `supersedes`), both lines live on
    non-private pages; prime and keepfold_context serve only the newer line until the user keeps
    both or one. Not the owner's own line of a guessed `update_of` pair whose newer line is
    inferred: an AI app's guess never hides what the owner said. Nor of a guessed pair recorded
    with no `rule` (before 5 Dec) that today's rule would not make (review.still_guessed); its
    Review card stays. A guess made under review.RULE is trusted as recorded, even by meaning
    with no model in memory.
    Every line review.unsafe_lines flags is held until Keep, and every line review.outside_lines
    finds (changed outside Keepfold), by its claim id and by its card key (`me/setup` lines that
    are no claim, `claim_items`). Every serving path (prime, keepfold_context, the delta, packs
    and rules files, Chat's About block) mutes these. Derived from events at read time; nothing
    stored. `rows`: claims.tiers' result when the caller has it."""
    events = list(events)
    out = _held_by_review(vault, events, today, rows)
    pairs, _ = claims.recorded_pairs(events)
    if not pairs:
        return out
    return out | _held_by_pairs(vault, events, today, rows, pairs)


def _app(name) -> str:
    """An AI app's name as profiles.norm compares it."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def cross_app(vault: Vault, events, client: str | None, rows: list[dict] | None = None) -> set[str]:
    """The `^c-…` ids of the inferred about-me lines (tier agent or exposed) written in a
    session of another AI app than `client`: the session's `open` event names its app
    (session.py, the MCP handshake). An unknown `client` (None, "") gets none of them; a line
    whose session names no app (an old one, a harvest from imports) is served as before. The
    owner's Still true or Approve (tier confirmed) ends the hold. `rows`: claims.tiers'."""
    events = list(events)
    apps = {
        e.get("session"): _app(e["payload"].get("client"))
        for e in events
        if e.get("kind") == "open"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("client")
    }
    if not apps:
        return set()
    me = _app(client)
    return {
        xray.claim(r["id"])
        for r in (claims.tiers(vault, events) if rows is None else rows)
        if r["tier"] in ("agent", "exposed")
        and r["session"] in apps
        and (not me or apps[r["session"]] != me)
    }


def claim_ids(vault: Vault) -> dict:
    """{(page, section, text): `^c-…`} for every claim line (xray's claim id form)."""
    return {(r["page"], r["section"], r["text"]): xray.claim(r["id"]) for r in claims.rows(vault)}


def _guess_framed(line: str, label: str) -> str:
    """A claim list line (`- text`) served `(ask)` that reads as an instruction (keepfold.
    poison) is served as quoted AI text. shortcut: a user's own line that went stale is `(ask)`
    too and is quoted the same way; its words are unchanged, so only the framing differs."""
    return "- " + poison.frame(line[2:], origin.AI if label else origin.YOU) if label else line


def _section_items(
    page: str, head: str, lines: list[str], *, served: dict, today: str, ids, mute, use
) -> list[tuple]:
    """[(score, labelled list line, labelled?, `^c-…` id or None)] of one `## ` section's live
    list lines, best first, ties by `use` and then newest first. A line whose own `(until …)` day
    is before `today` or whose id is muted is left out; lines lose their `(since …)` stamp."""
    items = []
    for ln in reversed(
        [
            ln
            for ln in lines
            if ln.startswith("- ") and not claims.expired(claims.strip_id(ln), today)
        ]
    ):
        key = (page, head[3:].strip(), claims.strip_id(ln)[2:].strip())
        cid = (ids or {}).get(key)
        if cid in mute:
            continue
        label, score = served.get(key, ("", 0.5))
        items.append(
            (
                score,
                _guess_framed(origin.neutral(claims.strip_since(claims.strip_id(ln))), label)
                + label,
                bool(label),
                cid,
            )
        )
    # stable: ties stay newest first
    items.sort(key=lambda x: (-x[0], -(use or {}).get(x[3], 0)))
    return items


def claim_items(
    vault: Vault,
    page: str,
    keep,
    served: dict,
    today: str,
    ids: dict | None = None,
    mute: set[str] = frozenset(),
    use: dict | None = None,
) -> list[tuple]:
    """Per kept `## ` section of me/<page> (heading line, other lines, `_section_items`); never
    `## Past`, `## Not me`, a line whose own `(until …)` day is before `today` or one whose id
    (`ids`) is muted. On a review.GUARDED page a heading or line whose card key is muted is left
    out. `keep(name)`: does the section's lowercase name count? `use`: `use_order`."""
    note = pages.me(vault, page)
    out = []
    guarded = page in review.GUARDED and mute
    for sec in pages._sections(note.body if note else ""):
        head, _, rest = sec.partition("\n")
        name = head[3:].strip().lower()
        lines = [ln.rstrip() for ln in rest.splitlines() if ln.strip()]
        if guarded:
            if review.line_key(page, head) in mute:
                continue
            lines = [ln for ln in lines if review.line_key(page, ln) not in mute]
        if lines and name not in claims.RESERVED and keep(name):
            items = _section_items(
                page, head, lines, served=served, today=today, ids=ids, mute=mute, use=use
            )
            out.append((head, [ln for ln in lines if not ln.startswith("- ")], items))
    return out
