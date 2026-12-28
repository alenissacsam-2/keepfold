"""Reconsolidation windows: a claim line that an AI app was served in this chat is open to a
revise by that chat; a line it was not served is never edited by it. A revise inside the window
is a `change` event with `op: reconsolidate`, naming the chat and the decisions it fades.

In: the X-ray rows of what the client was served, claim and decision text, the event log.
Out: whether a line is open (`covers`), whether a new wording is about the same attribute
(`touches`), the decisions that said the old wording (`fade_targets`), and the pages the log has
faded (`faded`, a K memo over the change events). Nothing is stored in a note: the weight a faded
page loses is `semantic.page_weights.FADED_WEIGHT`, read from the events at ranking time.

Light: no keepfold.semantic, so `semantic.page_weights` may import it. `keepfold.review.facts` is
imported inside the functions that compare lines.
"""

from __future__ import annotations

from collections.abc import Mapping

from keepfold import foldcache
from keepfold.cascade import STALE

OP = "reconsolidate"
FADE_MAX = 20  # decisions one revise may fade
# a decision says the old wording when this share of the old line's content words is in its text
SAYS = 0.6

FADED_SPEC = foldcache.Spec(
    "reconsolidate.faded", ("keepfold.reconsolidate",), frozenset({"change", "void"}), "none", False
)


def served_ids(rows: list[dict], client: str | None, chat: str | None) -> set[str]:
    """Every id the X-ray `rows` (oldest first) say `client` was served in this chat. A live chat
    (`chat`) starts at the row that names it, so a chat no row names was served nothing; an app
    with no live chat gets all the rows given. A page is its bare id (`me/profile` for a whole
    me/ page), a claim line is `^c-…`."""
    mine = [r for r in rows if r.get("client") == (client or "unknown")]
    if chat:
        mine = mine[next((i for i, r in enumerate(mine) if r.get("chat") == chat), len(mine)) :]
    return {
        i
        for r in mine
        for ids in (r.get("served") or {}).values()
        for i in ids
        if isinstance(i, str)
    }


def covers(served: set[str], page: str, claim: str) -> bool:
    """Was claim line `claim` of me/`page` served: by its id, or with its whole page."""
    return f"^{claim}" in served or f"me/{page}" in served


def touches(old: str, new: str) -> bool:
    """The new wording is about the old line's attribute: the two share a content word (the
    stemmed bag with the negation and opposite-pair words out, so "likes tea" and "dislikes tea"
    share "tea"). Never by cosine alone: lines with no word in common are two facts however close
    a model scores them."""
    from keepfold.review import facts

    return bool(facts._bag(old) & facts._bag(new))


def _says(text: str, line: str, other: str) -> bool:
    """`text` says `line` rather than `other`: the same polarity as `line`, at least SAYS of its
    content words, and every word that tells `line` from `other`."""
    from keepfold.review import facts

    bag, rest, said = facts._bag(line), facts._bag(other), facts._bag(text)
    return (
        bool(bag)
        and facts.negated(text) == facts.negated(line)
        and len(bag & said) / len(bag) >= SAYS
        and (bag - rest) <= said
    )


def fade_targets(notes: Mapping[str, dict], old: str, new: str) -> list[str]:
    """The ids of the live decisions in `notes` (the index's) that say `old`, the wording a
    revise replaced, and not `new`: they are the older near-duplicates of the revised line, so a
    ranking weighs them less. A revise that only adds words to the line fades none. At most
    FADE_MAX, in id order."""
    from keepfold.review import facts

    if not (facts._bag(old) - facts._bag(new)) and facts.negated(old) == facts.negated(new):
        return []
    out = []
    for id, n in sorted(notes.items()):
        if n["kind"] != "decision" or str(n["fields"].get("status")) in STALE:
            continue
        text = f"{n['title']} {n['fields'].get('summary') or ''}"
        if _says(text, old, new) and not _says(text, new, old):
            out.append(id)
    return out[:FADE_MAX]


def _faded(events: list[dict], ctx) -> frozenset[str]:
    """The page ids of the `faded` lists of the change events (not voided) with `op:
    reconsolidate`."""
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    out: set[str] = set()
    for e in events:
        payload = e.get("payload") if e.get("kind") == "change" else None
        change = payload.get("change") if isinstance(payload, dict) else None
        if isinstance(change, dict) and change.get("op") == OP and e.get("id") not in voided:
            out.update(i for i in change.get("faded") or () if isinstance(i, str))
    return frozenset(out)


foldcache.memo(FADED_SPEC, _faded)


def faded(view) -> frozenset[str]:
    """The pages the log has faded, over the log's View (a K memo: a touch or a chat turn leaves
    it valid). Undoing the revise (a void) brings them back."""
    return foldcache.get(view, FADED_SPEC, None)
