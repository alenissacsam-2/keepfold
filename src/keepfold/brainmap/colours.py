"""Lobe colours: eight validated slots, chosen so lobes that touch are far apart.

`_slots` scores slot choices with the fixed SLOT_DE distance table (worst case over normal and
colour-blind vision) by backtracking, then `_hex` and `_shade` turn a slot into a hex colour."""

from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache

import numpy as np

__all__ = [
    "LIGHT",
    "DARK",
    "SLOT_DE",
    "SLOT_GOAL",
    "SLOT_FLOOR",
    "SLOT_RING",
    "SLOT_BUDGET",
    "SLOT_ROUNDS",
    "_shade",
    "_hex",
    "_D",
    "_slots",
    "_slots_once",
    "_worth",
    "_improve",
]

# the 8 lobe colour slots, validated 12 Dec: paper (light) and stage (dark, what a blob's `color`
# carries) hexes; SLOT_DE[a][b] = the worst case over both sets and normal, deutan, protan and
# tritan vision of the OKLab x100 distance (diagonal 0). A touching pair aims at SLOT_GOAL and keeps
# SLOT_FLOOR where it can; SLOT_RING is the tie-break order of the slots (1 2 3 4 5 6 8 7)
LIGHT = ("#3d73b6", "#48823b", "#945798", "#767700", "#007fa6", "#966800", "#00887b", "#7163b2")

DARK = ("#6295d4", "#6da361", "#b47ab7", "#969841", "#32a0c5", "#b58a3a", "#20a89b", "#9186d1")

SLOT_DE = (
    (0, 17.6, 5.4, 20.9, 2.5, 21.3, 9.4, 0.7),
    (17.6, 0, 12.2, 3.3, 14.8, 4.4, 7.9, 16.9),
    (5.4, 12.2, 0, 15.8, 2.7, 16.7, 3.9, 4.0),
    (20.9, 3.3, 15.8, 0, 18.0, 0.6, 11.4, 20.4),
    (2.5, 14.8, 2.7, 18.0, 0, 18.6, 6.9, 1.8),
    (21.3, 4.4, 16.7, 0.6, 18.6, 0, 12.4, 21.3),
    (9.4, 7.9, 3.9, 11.4, 6.9, 12.4, 0, 8.7),
    (0.7, 16.9, 4.0, 20.4, 1.8, 21.3, 8.7, 0),
)

SLOT_GOAL, SLOT_FLOOR, SLOT_RING, SLOT_BUDGET = 8, 6, (0, 1, 2, 3, 4, 5, 7, 6), 20000

SLOT_ROUNDS = 8  # the most rounds of the lobes under the goal choosing again


def _shade(light: float, chroma: float, hue: float, used: list[str]) -> str:
    """The lobe's colour, a shade darker per clash with `used` (a hue shared by lobes that do
    not touch). Below lightness -1 every shade is black, so the search stops there and the
    colour may repeat; without that stop, many grey lobes never ended the build."""
    c = _hex(light, chroma, hue)
    while c in used and light > -1:
        light -= 0.03
        c = _hex(light, chroma, hue)
    return c


@lru_cache(maxsize=1 << 12)  # a recolour after a lobe reorder asks again for the same shades
def _hex(light: float, chroma: float, hue: float) -> str:
    """OKLCH to an sRGB hex colour; chroma is reduced until it fits the gamut."""
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    for _ in range(60):
        lms = (
            np.array(
                [
                    [1, 0.3963377774, 0.2158037573],
                    [1, -0.1055613458, -0.0638541728],
                    [1, -0.0894841775, -1.2914855480],
                ]
            )
            @ (light, a, b)
        ) ** 3
        rgb = (
            np.array(
                [
                    [4.0767416621, -3.3077115913, 0.2309699292],
                    [-1.2684380046, 2.6097574011, -0.3413193965],
                    [-0.0041960863, -0.7034186147, 1.7076147010],
                ]
            )
            @ lms
        )
        if rgb.min() >= 0 and rgb.max() <= 1:
            break
        a, b = 0.95 * a, 0.95 * b
    rgb = np.clip(rgb, 0, 1)
    s = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return "#" + "".join(f"{round(float(x) * 255):02x}" for x in s)


_D = np.array(SLOT_DE, float)


def _slots(
    adj: np.ndarray, order: list[int], stored: dict[int, int], improve: bool = True
) -> dict[int, int]:
    """`_slots_once`; a colouring from nothing is polished by `_slots_once` again on its own
    result while that finds a strictly better one, so that a layout's stored slots are a fixed
    point: a rebuild from them (a restart) changes nothing. Each step gains on `_worth`, so it
    ends; SLOT_ROUNDS is only a guard. (With slots stored the one pass stands: lobes held at the
    floor must not move.)"""
    slot = _slots_once(adj, order, stored, improve)
    for _ in range(0 if stored else SLOT_ROUNDS):
        again = _slots_once(adj, order, slot, improve)
        if again == slot:
            break
        slot = again
    return slot


def _slots_once(
    adj: np.ndarray, order: list[int], stored: dict[int, int], improve: bool = True
) -> dict[int, int]:
    """A slot (0-7) for each lobe of `order` (the angle order, the first-pass preference: lobe
    number t starts its ring order at slot SLOT_RING[t % 8]), so that touching lobes are as far
    apart as SLOT_DE allows. With nothing `stored` (the lobe's slot in the layout), a search
    with backtracking (fewest slots left first) looks for every touching pair at SLOT_GOAL or more,
    then at SLOT_FLOOR (no search with a 4-clique among the lobes: the pairs at 6 or more have
    none). Failing that, or with slots stored, a greedy pass in DSatur order gives each new lobe
    the slot of the best worst distance to its touching lobes; then lobes under the goal choose
    again, till none moves, but a stored slot holds while it scores SLOT_FLOOR or more. Ties: the
    stored slot, the ring order, the least used slot. Last (unless `improve` is off) `_improve`
    moves single lobes and swaps pairs while the whole map gets strictly better."""
    colouring = _Colouring(adj, order, stored)
    left = [k for k in order if k not in colouring.slot]
    if not stored and not colouring.has_clique() and colouring.search_goals(left):
        return colouring.slot
    colouring.slot = dict(stored)
    colouring.greedy(left)
    # a stored lobe at the floor once the new lobes are in stays as it is, whatever moves around it
    held = {k for k in stored if colouring.score(k, colouring.slot[k]) >= SLOT_FLOOR}
    colouring.choose_again(held)
    near, slot = colouring.near, colouring.slot
    slot = _improve(near, order, held, slot) if improve else slot
    # a complete stored colouring stays unless the new one is strictly better: the greedy rounds
    # can trade a pair for a worse map, and rebuilding from the stored slots then flip-flopped
    if all(k in stored for k in order) and _worth(near, order, slot) <= _worth(near, order, stored):
        return dict(stored)
    return slot


def _support(dom: int, comp: list[int]) -> int:
    """The slots compatible with a slot in `dom` (both bit masks): `comp[t]` is those of slot t."""
    sup = 0
    for t in range(8):
        if dom >> t & 1:
            sup |= comp[t]
    return sup


class _Colouring:
    """One run of `_slots_once`: the touching lobes, the slots given so far, the search steps."""

    def __init__(self, adj: np.ndarray, order: list[int], stored: dict[int, int]):
        self.adj, self.order, self.stored = adj, order, stored
        self.rank = {k: t for t, k in enumerate(order)}
        self.near = {k: [j for j in order if j != k and adj[k, j]] for k in order}
        self.slot = dict(stored)
        self.steps = 0

    def score(self, k: int, s: int):
        """The smallest distance between slot `s` and the slots of lobe `k`'s touching lobes."""
        return min((_D[s, self.slot[j]] for j in self.near[k] if j in self.slot), default=np.inf)

    def best(self, k: int) -> int:
        """The slot of the best worst distance for lobe `k`. Ties: the stored slot, the ring
        order, the least used slot."""
        used = Counter(self.slot.values())
        ring = [SLOT_RING[(self.rank[k] + i) % 8] for i in range(8)]
        return max(
            ring,
            key=lambda s: (self.score(k, s), s == self.stored.get(k), -ring.index(s), -used[s]),
        )

    def dsatur(self, left: list[int]) -> int:
        """The lobe with most distinct slots among its touching lobes, then most touching lobes,
        then first in `order`."""
        near, slot = self.near, self.slot
        return max(
            left,
            key=lambda k: (
                len({slot[j] for j in near[k] if j in slot}),
                len(near[k]),
                -self.rank[k],
            ),
        )

    def has_clique(self) -> bool:
        """Whether any 4 lobes touch each other: no goal colouring is searched for then (the
        pairs at 6 or more have none)."""
        near = self.near
        return any(
            self.adj[np.ix_(c, c)].any()
            for a in self.order
            for b in near[a]
            if a < b
            if len(c := [j for j in near[a] if j in near[b]]) > 1
        )

    def narrow(self, k: int, s: int, comp: list[int], dom: dict, saved: dict) -> bool:
        """Arc consistency over the lobes left once `k` takes slot `s`; False: a lobe has none.
        `dom` is a bit mask per lobe of the slots it may still take, `saved` what to restore."""
        saved.setdefault(k, dom[k])
        dom[k] = 1 << s
        queue = [k]
        while queue:
            u = queue.pop()
            sup = _support(dom[u], comp)
            for v in self.near[u]:
                if v not in self.slot and (new := dom[v] & sup) != dom[v]:
                    saved.setdefault(v, dom[v])
                    dom[v] = new
                    if not new:
                        return False
                    queue.append(v)
        return True

    # shortcut: depth = lobe count (fine below ~900); a goal colouring needing over SLOT_BUDGET
    # steps is missed and the floor holds
    def search(self, left: list[int], comp: list[int], dom: dict) -> bool:
        """Backtracking, the lobe with the fewest slots left first."""
        if not left:
            return True
        near, rank = self.near, self.rank
        k = min(left, key=lambda k: (dom[k].bit_count(), -len(near[k]), rank[k]))
        rest = [j for j in left if j != k]
        for i in range(8):
            s = SLOT_RING[(rank[k] + i) % 8]
            if not dom[k] >> s & 1:
                continue
            self.steps += 1
            if self.steps > SLOT_BUDGET:
                return False
            self.slot[k], saved = s, {}
            if self.narrow(k, s, comp, dom, saved) and self.search(rest, comp, dom):
                return True
            dom.update(saved)
            del self.slot[k]
        return False

    def search_goals(self, left: list[int]) -> bool:
        """Look for every touching pair at SLOT_GOAL or more, then at SLOT_FLOOR."""
        for goal in (SLOT_GOAL, SLOT_FLOOR):
            self.steps = 0
            self.slot.clear()  # a search that ran out of budget leaves lobes placed
            comp = [sum(1 << t for t in range(8) if _D[u, t] >= goal) for u in range(8)]
            if self.search(left, comp, dict.fromkeys(self.order, 255)):
                return True
        return False

    def greedy(self, left: list[int]) -> None:
        """Each new lobe, in DSatur order, takes the slot of the best worst distance."""
        while left:
            k = self.dsatur(left)
            left.remove(k)
            self.slot[k] = self.best(k)

    def choose_again(self, held: set[int]) -> None:
        """The lobes under the goal choose again, till none moves; a lobe in `held` stays."""
        for _ in range(SLOT_ROUNDS):
            moved = False
            for k in self.order:
                cur = self.score(k, self.slot[k])
                if cur < SLOT_GOAL and k not in held:
                    s = self.best(k)
                    if self.score(k, s) > cur:
                        self.slot[k], moved = s, True
            if not moved:
                break


def _worth(near, order, slot) -> tuple:
    """A colouring's (worst touching distance, minus the pairs under SLOT_FLOOR, minus those
    under SLOT_GOAL, sum of distances): the tuple `_improve` climbs."""
    d = [_D[slot[k], slot[j]] for k in order for j in near[k] if k < j]
    if not d:
        return (np.inf, 0, 0, 0.0)
    return (min(d), -sum(x < SLOT_FLOOR for x in d), -sum(x < SLOT_GOAL for x in d), sum(d))


def _improve(near, order, held, slot) -> dict[int, int]:
    """Hill climbing on the whole map's (worst touching distance, minus the pairs under
    SLOT_FLOOR, minus those under SLOT_GOAL, sum of distances), compared as a tuple: a lobe takes
    another slot, or two lobes swap slots, only for a strict gain, so the worst pair never gets
    worse. A lobe in `held` (stored, at SLOT_FLOOR or more) never moves. At most SLOT_BUDGET
    moves tried, in a fixed order: no randomness."""
    a = np.array([k for k in order for j in near[k] if k < j])
    b = np.array([j for k in order for j in near[k] if k < j])
    if not len(a):
        return slot
    climb = _Climb(order, held, slot, a, b)
    climb.run()
    return {k: int(climb.sl[t]) for t, k in enumerate(order)}


class _Climb:
    """The state of `_improve`: a slot per lobe row, the touching pairs as rows, moves tried."""

    def __init__(self, order, held, slot, a, b):
        self.order, self.held = order, held
        at = {k: t for t, k in enumerate(order)}
        self.sl = np.array([slot[k] for k in order])
        self.ea, self.eb = (np.array([at[x] for x in e]) for e in (a, b))
        self.mine = [np.flatnonzero((self.ea == t) | (self.eb == t)) for t in range(len(order))]
        self.cur, self.tries = self.value(), 0

    def value(self) -> tuple:
        """The whole map's (worst touching distance, minus the pairs under SLOT_FLOOR, minus
        those under SLOT_GOAL, sum of distances)."""
        d = _D[self.sl[self.ea], self.sl[self.eb]]
        return d.min(), -(d < SLOT_FLOOR).sum(), -(d < SLOT_GOAL).sum(), d.sum()

    def free(self, t: int) -> bool:
        return self.order[t] not in self.held

    def run(self) -> None:
        """Move lobes, then swap pairs, until a round gains nothing or the moves run out."""
        gain = True
        while gain and self.tries < SLOT_BUDGET:
            moved = self.move_lobes()
            swapped = self.swap_lobes()
            gain = moved or swapped

    def move_lobes(self) -> bool:
        """Each free lobe tries every other slot (the ring order from the one after its own)
        and keeps the best strict gain."""
        sl, gain = self.sl, False
        for t in range(len(self.order)):
            if not self.mine[t].size or not self.free(t):
                continue
            was, win = sl[t], None
            for i in range(1, 8):
                s = SLOT_RING[(SLOT_RING.index(was) + i) % 8]
                sl[t], self.tries = s, self.tries + 1
                if (v := self.value()) > self.cur:
                    self.cur, win = v, s
            sl[t] = was if win is None else win
            gain |= win is not None
        return gain

    def swap_lobes(self) -> bool:
        """Two free lobes swap slots when that is a strict gain."""
        sl, gain, n = self.sl, False, len(self.order)
        for t in range(n):
            for u in range(t + 1, n):
                if (
                    sl[t] == sl[u]
                    or self.tries >= SLOT_BUDGET
                    or not (self.mine[t].size or self.mine[u].size)
                    or not (self.free(t) and self.free(u))
                ):
                    continue
                sl[t], sl[u], self.tries = sl[u], sl[t], self.tries + 1
                if (v := self.value()) > self.cur:
                    self.cur, gain = v, True
                else:
                    sl[t], sl[u] = sl[u], sl[t]
        return gain
