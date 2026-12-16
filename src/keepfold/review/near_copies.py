"""Lines that say the same or opposite things. `settle` is what Keepfold retires itself
(near-copies, recorded update pairs, the owner's line over a guess) and which pairs it asks about;
`conflicts` shows a few of those cards; `copies`, `collapse` and `group` make one card of a group
of near-identical lines. The app's Keep buttons and tools.tidy call these."""

from __future__ import annotations

import itertools

from keepfold import claims

from . import facts, limits, similarity

__all__ = (
    "pair_key",
    "owned",
    "rank",
    "kept_cover",
    "settle",
    "conflicts",
    "copies",
    "collapse",
    "group",
)


def pair_key(a: dict, b: dict) -> str:
    """A conflict pair's key: both `page/id`, sorted, so either order is the same pair."""
    return claims.pair_key((a["page"], a["id"]), (b["page"], b["id"]))


def owned(r: dict) -> bool:
    """D1/D2: the owner's own line (typed, legacy, or confirmed/approved), not a chat's
    inference (`INFERRED`)."""
    return r.get("tier") not in limits.INFERRED


def rank(r: dict) -> tuple:
    """D1: of near-duplicate lines the highest stays: the owner's over an inferred one, then
    the newer (its tier's day), then the longer, then the later line on its page."""
    return (owned(r), str(r.get("day") or ""), len(claims.norm(r["text"])), r.get("line_no", 0))


def kept_cover(rows: list[dict], events, known: dict | None = None):
    """D5: (covered(i, j), score, cut, no) over `rows`: covered when the user kept both of
    that pair (a `keep_both` change) or of a pair whose two lines are each near-duplicates of
    the two kept ones (`known`: `known_texts`)."""
    _, kept = claims.recorded_pairs(events)
    known = known or {}
    sides = [[tuple(s.split("/", 1)) for s in k.split("|")] for k in kept]
    sides = [s for s in sides if len(s) == 2 and all(x in known for x in s)]
    texts = [r["text"] for r in rows] + [known[x] for s in sides for x in s]
    score, cut = similarity.scorer(texts)
    no = [facts.negated(t) for t in texts]
    n = len(rows)

    def near(i: int, k: int) -> bool:  # W1: only a line saying the same facts
        return score(i, k) >= cut and facts.same_facts(texts[i], texts[k])

    def covered(i: int, j: int) -> bool:
        if pair_key(rows[i], rows[j]) in kept:
            return True
        return any(
            (near(i, a) and near(j, a + 1)) or (near(i, a + 1) and near(j, a))
            for a in range(n, len(texts), 2)
        )

    return covered, score, cut, no


def settle(rows: list[dict], events, known: dict | None = None, skip=frozenset()) -> dict:
    """D1, D2, D5 over `rows` (tiered live claim rows, none private): {retire: [{retire, keep,
    why, newer}] with raw rows, cards: [{key, why, left, right}]} (why `opposite`, `maybe_update`
    or `maybe_opposite`). `newer` (R13a, `since_for`): whether `keep` is a recorded pair's newer
    line; None when no pair says.
    - a recorded pair (claims.recorded_pairs) whose lines agree: the newer stays, unless the
      older is the owner's and the newer inferred (why `update` or `supersedes`); a guessed
      `update` pair is applied only when `same_facts` or `opposed` (W1), else it is a card
      (why `maybe_update`, the older line left), so prime.held's hold can end;
    - lines on one page that say the same facts (`scorer` cut and `same_facts`): the one
      `rank` puts first stays (why `duplicate`), so n copies are one line;
    - two of the lines left that are `opposed` (or a recorded pair exactly one of which is
      negated): the owner's stays over an inferred one (why `opposite`); two of the owner's or two
      inferred are a card, one per pair of near-copy groups;
    - W1b: two lines left on one page, at least the `scorer` cut, exactly one negated but not
      `opposed` ("Likes spicy food" / "Doesn't like very spicy Thai food"): a card (why
      `maybe_opposite`) whoever wrote them, never retired by itself.
    `conflicts` shows SHOWN_PAIRS cards at a time. A pair the user kept both of (`kept_cover`)
    or whose key is in `skip` is left alone, and so is a line whose `page/id` is in `skip`
    (an automatic retire the user undid)."""
    events = list(events)
    covered, score, cut, no = kept_cover(rows, events, known)
    recorded, _ = claims.recorded_pairs(events)
    at = {(r["page"], r["id"]): i for i, r in enumerate(rows)}
    out, gone, forced = [], set(), []

    def free(i: int, j: int) -> bool:
        return pair_key(rows[i], rows[j]) not in skip and not covered(i, j)

    def kept(i: int) -> bool:  # the user undid Keepfold retiring this line: never again
        return f"{rows[i]['page']}/{rows[i]['id']}" in skip

    def drop(i: int, k: int, why: str, newer: bool | None = None) -> None:
        out.append({"retire": rows[i], "keep": rows[k], "why": why, "newer": newer})
        gone.add(i)

    asks = []  # W1b: guessed updates left alone: a card, so prime.held's hold on the older ends
    for old, new, why, _ in recorded.values():
        o, n = at.get(old), at.get(new)
        if o is None or n is None or o in gone or n in gone or not free(o, n):
            continue
        a, b = rows[o]["text"], rows[n]["text"]
        if why == "update" and not (facts.same_facts(a, b) or facts.opposed(a, b)):
            asks.append((o, n))  # W1: a guessed pair that would lose a fact: both stay
            continue
        if no[o] != no[n]:
            forced.append((o, n))
        elif owned(rows[o]) and not owned(rows[n]):
            if not kept(n):
                drop(n, o, why, False)
        elif not kept(o):
            drop(o, n, why, True)
    rep: dict[int, int] = {}  # a line -> the kept line it near-duplicates
    keep: list[int] = []
    for i in sorted(
        (i for i in range(len(rows)) if i not in gone), key=lambda i: rank(rows[i]), reverse=True
    ):
        k = next(
            (
                k
                for k in keep
                if rows[k]["page"] == rows[i]["page"]
                and score(i, k) >= cut
                and facts.same_facts(rows[i]["text"], rows[k]["text"])
                and free(i, k)
            ),
            None,
        )
        if k is None or kept(i):
            keep.append(i)
        else:
            rep[i] = k
            drop(i, k, "duplicate")
    keep.sort()
    pairs = [(rep.get(a, a), rep.get(b, b)) for a, b in forced]
    by: dict[frozenset, list[int]] = {}  # opposed lines share their bag less `_POLE`
    for a in keep:
        by.setdefault(facts._facts(rows[a]["text"])[0] - facts._POLE, []).append(a)
    pairs += sorted(
        (a, b)
        for g in by.values()
        for x, a in enumerate(g)
        for b in g[x + 1 :]
        if facts.opposed(rows[a]["text"], rows[b]["text"])
    )
    cards, seen = [], set()
    for a, b in pairs:
        if a == b or a in gone or b in gone or frozenset((a, b)) in seen or not free(a, b):
            continue
        seen.add(frozenset((a, b)))
        if owned(rows[a]) != owned(rows[b]):
            lose, win = (b, a) if owned(rows[a]) else (a, b)
            if not kept(lose):
                drop(lose, win, "opposite")
        else:
            cards.append((a, b, "opposite"))
    for a, b in asks:  # older left, newer right: the app's Y keeps the right line
        if frozenset((a, b)) not in seen:
            seen.add(frozenset((a, b)))
            cards.append((a, b, "maybe_update"))
    # W1b: lines on one page as close as `scorer`'s cut, exactly one negated, not `opposed`:
    # they may clash, so a card whoever wrote them, never a retire
    sides: dict[str, tuple] = {}
    for a in keep:
        if a not in gone:
            sides.setdefault(rows[a]["page"], ([], []))[no[a]].append(a)
    for yes, nay in sides.values():
        for a, b in sorted(tuple(sorted(p)) for p in itertools.product(yes, nay)):
            if (
                frozenset((a, b)) not in seen
                and score(a, b) >= cut
                and free(a, b)
                and not facts.opposed(rows[a]["text"], rows[b]["text"])
            ):
                seen.add(frozenset((a, b)))
                cards.append((a, b, "maybe_opposite"))
    return {
        "retire": out,
        "cards": [
            {"key": pair_key(rows[a], rows[b]), "why": why, "left": rows[a], "right": rows[b]}
            for a, b, why in cards
            if a not in gone and b not in gone
        ],
    }


def conflicts(rows: list[dict], events: list[dict], known: dict | None = None) -> list[dict]:
    """D2: up to SHOWN_PAIRS pairs of `rows` (live, shown claim rows) that clash and Keepfold
    does not settle itself (`settle`'s cards: an opposite pair of two of the owner's lines or
    two inferred ones, a guessed update left alone, a pair that may clash), as {key, why,
    left, right} with raw rows; Keep first or second retires the other line, Keep both
    covers near-copies of the pair too (`kept_cover`)."""
    return settle(rows, events, known)["cards"][: limits.SHOWN_PAIRS]


def copies(rows: list[dict], r: dict) -> list[dict]:
    """D5: `r` and the `rows` on its page that say the same (the `scorer` cut, W1
    `same_facts`), `r` first: what Keep first or second on a conflict card retires."""
    same = [
        x
        for x in rows
        if x["page"] == r["page"] and x["id"] != r["id"] and facts.same_facts(x["text"], r["text"])
    ]  # W1: never a line holding another fact
    score, cut = similarity.scorer([r["text"], *(x["text"] for x in same)])
    return [r, *(x for i, x in enumerate(same, 1) if score(0, i) >= cut)]


def collapse(items: list[dict], text=lambda x: x["text"]) -> list[dict]:
    """D5: near-identical `items` (the `scorer` cut, W1 `same_facts`) as one: the first of each
    group, with `members` (the group, itself first). A click on it covers every member."""
    if not items:
        return []
    texts = [text(x) for x in items]
    score, cut = similarity.scorer(texts)
    groups: list[list[int]] = []
    for i in range(len(items)):
        g = next(
            (
                g
                for g in groups
                if score(g[0], i) >= cut and facts.same_facts(texts[g[0]], texts[i])
            ),
            None,
        )  # W1: the same facts only
        if g is None:
            groups.append([i])
        else:
            g.append(i)
    return [{**items[g[0]], "members": [items[i] for i in g]} for g in groups]


def group(items: list[dict], want, field: str = "key", text=lambda x: x["text"]) -> list:
    """D5: the `field` values of the `collapse` group of `items` holding the item whose `field`
    is `want`, that one first; [want] when none holds it."""
    for g in collapse(items, text):
        got = [m[field] for m in g["members"]]
        if want in got:
            return [want, *(x for x in got if x != want)]
    return [want]
