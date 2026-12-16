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
    "_Settling",
    "settle",
    "conflicts",
    "copies",
    "collapse",
    "group",
    "merged",
)


def pair_key(a: dict, b: dict) -> str:
    """A conflict pair's key: both `page/id`, sorted, so either order is the same pair."""
    return claims.pair_key((a["page"], a["id"]), (b["page"], b["id"]))


def owned(r: dict) -> bool:
    """The owner's own line (typed, legacy, or confirmed/approved), not a chat's
    inference (`INFERRED`)."""
    return r.get("tier") not in limits.INFERRED


def rank(r: dict) -> tuple:
    """Of near-duplicate lines the highest stays: the owner's over an inferred one, then
    the newer (its tier's day), then the longer, then the later line on its page."""
    return (owned(r), str(r.get("day") or ""), len(claims.norm(r["text"])), r.get("line_no", 0))


def kept_cover(rows: list[dict], events, known: dict | None = None):
    """(covered(i, j), score, cut, no) over `rows`: covered when the user kept both of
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

    def near(i: int, k: int) -> bool:  # Only a line saying the same facts
        return score(i, k) >= cut and facts.same_facts(texts[i], texts[k])

    def covered(i: int, j: int) -> bool:
        if pair_key(rows[i], rows[j]) in kept:
            return True
        return any(
            (near(i, a) and near(j, a + 1)) or (near(i, a + 1) and near(j, a))
            for a in range(n, len(texts), 2)
        )

    return covered, score, cut, no


class _Settling:
    """One `settle` run: the rows, what the user already answered and the lines retired so far."""

    def __init__(self, rows: list[dict], events: list[dict], known: dict | None, skip) -> None:
        self.rows, self.skip = rows, skip
        self.covered, self.score, self.cut, self.no = kept_cover(rows, events, known)
        self.recorded, _ = claims.recorded_pairs(events)
        self.at = {(r["page"], r["id"]): i for i, r in enumerate(rows)}
        self.out: list[dict] = []  # the retires
        self.gone: set[int] = set()  # indexes of the lines retired

    def free(self, i: int, j: int) -> bool:
        """Is the pair (i, j) open to a decision: not skipped, not covered by a Keep both?"""
        return pair_key(self.rows[i], self.rows[j]) not in self.skip and not self.covered(i, j)

    def kept(self, i: int) -> bool:
        """Did the user undo Keepfold retiring this line? Then never again."""
        return f"{self.rows[i]['page']}/{self.rows[i]['id']}" in self.skip

    def drop(self, i: int, k: int, why: str, newer: bool | None = None) -> None:
        """Retire line i in favour of line k."""
        self.out.append({"retire": self.rows[i], "keep": self.rows[k], "why": why, "newer": newer})
        self.gone.add(i)

    def retire_recorded(self) -> tuple[list, list]:
        """Apply the recorded update and supersede pairs. Returns (asks, forced): the guessed
        pairs left alone as cards, and the pairs exactly one of which is negated, which the
        opposed step decides."""
        asks, forced = [], []
        for old, new, why, _ in self.recorded.values():
            o, n = self.at.get(old), self.at.get(new)
            if o is None or n is None or o in self.gone or n in self.gone or not self.free(o, n):
                continue
            a, b = self.rows[o]["text"], self.rows[n]["text"]
            if why == "update" and not (facts.same_facts(a, b) or facts.opposed(a, b)):
                asks.append((o, n))  # a guessed pair that would lose a fact: both stay
            elif self.no[o] != self.no[n]:
                forced.append((o, n))
            else:
                self._retire_older(o, n, why)
        return asks, forced

    def _retire_older(self, o: int, n: int, why: str) -> None:
        """The newer line stays, unless the older is the owner's and the newer inferred."""
        if owned(self.rows[o]) and not owned(self.rows[n]):
            if not self.kept(n):
                self.drop(n, o, why, False)
        elif not self.kept(o):
            self.drop(o, n, why, True)

    def retire_duplicates(self) -> tuple[dict[int, int], list[int]]:
        """Lines on one page that say the same facts: the one `rank` puts first stays. Returns
        (rep: a retired line -> the kept line it near-duplicates, the kept lines in row order)."""
        rep: dict[int, int] = {}
        keep: list[int] = []
        left = (i for i in range(len(self.rows)) if i not in self.gone)
        rows, score, cut, same_facts, free = (
            self.rows,
            self.score,
            self.cut,
            facts.same_facts,
            self.free,
        )
        for i in sorted(left, key=lambda i: rank(rows[i]), reverse=True):
            page, text = rows[i]["page"], rows[i]["text"]
            k = next(
                (
                    k
                    for k in keep
                    if rows[k]["page"] == page
                    and score(i, k) >= cut
                    and same_facts(text, rows[k]["text"])
                    and free(i, k)
                ),
                None,
            )
            if k is None or self.kept(i):
                keep.append(i)
            else:
                rep[i] = k
                self.drop(i, k, "duplicate")
        keep.sort()
        return rep, keep

    def opposed_pairs(self, keep: list[int], rep: dict[int, int], forced: list) -> list:
        """The pairs to decide: the forced ones (through `rep`), then every `opposed` pair of the
        lines kept. Opposed lines share their bag less `_POLE`, so only each group is compared."""
        pairs = [(rep.get(a, a), rep.get(b, b)) for a, b in forced]
        by: dict[frozenset, list[int]] = {}
        for a in keep:
            by.setdefault(facts.opposed_key(self.rows[a]["text"]), []).append(a)
        pairs += sorted(
            (a, b)
            for g in by.values()
            for x, a in enumerate(g)
            for b in g[x + 1 :]
            if facts.opposed(self.rows[a]["text"], self.rows[b]["text"])
        )
        return pairs

    def decide(self, pairs: list, asks: list) -> tuple[list, set]:
        """Opposite pairs: the owner's line stays over an inferred one; two of the owner's or two
        inferred are a card. Then the guessed updates left alone (older left, newer right: the
        app's Y keeps the right line). Returns (cards, the pairs seen)."""
        cards: list[tuple[int, int, str]] = []
        seen: set[frozenset] = set()
        for a, b in pairs:
            if self._open(a, b, seen):
                seen.add(frozenset((a, b)))
                self._decide_opposite(a, b, cards)
        for a, b in asks:
            if frozenset((a, b)) not in seen:
                seen.add(frozenset((a, b)))
                cards.append((a, b, "maybe_update"))
        return cards, seen

    def _open(self, a: int, b: int, seen: set) -> bool:
        """Is (a, b) a pair still to decide: two lines, both still here, not seen, not skipped?"""
        if a == b or a in self.gone or b in self.gone or frozenset((a, b)) in seen:
            return False
        return self.free(a, b)

    def _decide_opposite(self, a: int, b: int, cards: list) -> None:
        if owned(self.rows[a]) == owned(self.rows[b]):
            cards.append((a, b, "opposite"))
            return
        lose, win = (b, a) if owned(self.rows[a]) else (a, b)
        if not self.kept(lose):
            self.drop(lose, win, "opposite")

    def maybe_opposite(self, keep: list[int], cards: list, seen: set) -> None:
        """Lines on one page as close as `scorer`'s cut, exactly one negated, not `opposed`: they
        may clash, so a card whoever wrote them, never a retire."""
        sides: dict[str, tuple] = {}
        for a in keep:
            if a not in self.gone:
                sides.setdefault(self.rows[a]["page"], ([], []))[self.no[a]].append(a)
        for yes, nay in sides.values():
            for a, b in sorted(tuple(sorted(p)) for p in itertools.product(yes, nay)):
                if self._may_clash(a, b, seen):
                    seen.add(frozenset((a, b)))
                    cards.append((a, b, "maybe_opposite"))

    def _may_clash(self, a: int, b: int, seen: set) -> bool:
        return (
            frozenset((a, b)) not in seen
            and self.score(a, b) >= self.cut
            and self.free(a, b)
            and not facts.opposed(self.rows[a]["text"], self.rows[b]["text"])
        )

    def result(self, cards: list) -> dict:
        """{retire, cards}: the cards of pairs whose lines both stayed, with their raw rows."""
        return {
            "retire": self.out,
            "cards": [
                {
                    "key": pair_key(self.rows[a], self.rows[b]),
                    "why": why,
                    "left": self.rows[a],
                    "right": self.rows[b],
                }
                for a, b, why in cards
                if a not in self.gone and b not in self.gone
            ],
        }


def settle(rows: list[dict], events, known: dict | None = None, skip=frozenset()) -> dict:
    """What Keepfold retires itself and which pairs it asks about, over `rows` (tiered live claim
    rows, none private): {retire: [{retire, keep, why, newer}] with raw rows, cards: [{key, why,
    left, right}]} (why `opposite`, `maybe_update` or `maybe_opposite`). `newer` (`since_for`):
    whether `keep` is a recorded pair's newer line; None when no pair says.
    - a recorded pair (claims.recorded_pairs) whose lines agree: the newer stays, unless the
      older is the owner's and the newer inferred (why `update` or `supersedes`); a guessed
      `update` pair is applied only when `same_facts` or `opposed`, else it is a card (why
      `maybe_update`, the older line left), so prime.held's hold can end;
    - lines on one page that say the same facts (`scorer` cut and `same_facts`): the one `rank`
      puts first stays (why `duplicate`), so n copies are one line;
    - two of the lines left that are `opposed` (or a recorded pair exactly one of which is
      negated): the owner's stays over an inferred one (why `opposite`); two of the owner's or two
      inferred are a card, one per pair of near-copy groups;
    - two lines left on one page, at least the `scorer` cut, exactly one negated but not `opposed`
      ("Likes spicy food" / "Doesn't like very spicy Thai food"): a card (why `maybe_opposite`)
      whoever wrote them, never retired by itself.
    `conflicts` shows SHOWN_PAIRS cards at a time. A pair the user kept both of (`kept_cover`) or
    whose key is in `skip` is left alone, and so is a line whose `page/id` is in `skip` (an
    automatic retire the user undid)."""
    events = list(events)
    run = _Settling(rows, events, known, skip)
    asks, forced = run.retire_recorded()
    rep, keep = run.retire_duplicates()
    cards, seen = run.decide(run.opposed_pairs(keep, rep, forced), asks)
    run.maybe_opposite(keep, cards, seen)
    return run.result(cards)


def conflicts(rows: list[dict], events: list[dict], known: dict | None = None) -> list[dict]:
    """Up to SHOWN_PAIRS pairs of `rows` (live, shown claim rows) that clash and Keepfold
    does not settle itself (`settle`'s cards: an opposite pair of two of the owner's lines or
    two inferred ones, a guessed update left alone, a pair that may clash), as {key, why,
    left, right} with raw rows; Keep first or second retires the other line, Keep both
    covers near-copies of the pair too (`kept_cover`)."""
    return settle(rows, events, known)["cards"][: limits.SHOWN_PAIRS]


def copies(rows: list[dict], r: dict) -> list[dict]:
    """`r` and the `rows` on its page that say the same (the `scorer` cut and
    `same_facts`), `r` first: what Keep first or second on a conflict card retires."""
    same = [
        x
        for x in rows
        if x["page"] == r["page"] and x["id"] != r["id"] and facts.same_facts(x["text"], r["text"])
    ]  # Never a line holding another fact
    score, cut = similarity.scorer([r["text"], *(x["text"] for x in same)])
    return [r, *(x for i, x in enumerate(same, 1) if score(0, i) >= cut)]


def collapse(items: list[dict], text=lambda x: x["text"]) -> list[dict]:
    """Near-identical `items` (the `scorer` cut and `same_facts`) as one: the first of each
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
        )  # The same facts only
        if g is None:
            groups.append([i])
        else:
            g.append(i)
    return [{**items[g[0]], "members": [items[i] for i in g]} for g in groups]


def group(items: list[dict], want, field: str = "key", text=lambda x: x["text"]) -> list:
    """The `field` values of the `collapse` group of `items` holding the item whose `field`
    is `want`, that one first; [want] when none holds it."""
    for g in collapse(items, text):
        got = [m[field] for m in g["members"]]
        if want in got:
            return [want, *(x for x in got if x != want)]
    return [want]


def merged(g: dict, **extra) -> dict:
    """The first item of a `collapse` group without its `members`, with `extra` fields added."""
    return {**{k: v for k, v in g.items() if k != "members"}, **extra}
