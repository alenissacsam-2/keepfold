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
    rank = {k: t for t, k in enumerate(order)}
    near = {k: [j for j in order if j != k and adj[k, j]] for k in order}
    slot = dict(stored)

    def score(k, s):
        return min((_D[s, slot[j]] for j in near[k] if j in slot), default=np.inf)

    def best(k):
        used = Counter(slot.values())
        ring = [SLOT_RING[(rank[k] + i) % 8] for i in range(8)]
        return max(ring, key=lambda s: (score(k, s), s == stored.get(k), -ring.index(s), -used[s]))

    def dsatur(left):  # most distinct slots among touching lobes, then most touching, then `order`
        return max(
            left,
            key=lambda k: (len({slot[j] for j in near[k] if j in slot}), len(near[k]), -rank[k]),
        )

    steps = [0]

    def narrow(k, s, comp, dom, saved):  # arc consistency over the lobes left; False: one has none
        saved.setdefault(k, dom[k])
        dom[k] = 1 << s
        queue = [k]
        while queue:
            u = queue.pop()
            sup = 0
            for t in range(8):
                if dom[u] >> t & 1:
                    sup |= comp[t]
            for v in near[u]:
                if v not in slot and (new := dom[v] & sup) != dom[v]:
                    saved.setdefault(v, dom[v])
                    dom[v] = new
                    if not new:
                        return False
                    queue.append(v)
        return True

    # shortcut: depth = lobe count (fine below ~900); a goal colouring needing over SLOT_BUDGET
    # steps is missed and the floor holds; `dom` = bit mask of the slots a lobe may still take
    def search(left, comp, dom):
        if not left:
            return True
        k = min(left, key=lambda k: (dom[k].bit_count(), -len(near[k]), rank[k]))  # fewest first
        rest = [j for j in left if j != k]
        for i in range(8):
            s = SLOT_RING[(rank[k] + i) % 8]
            if not dom[k] >> s & 1:
                continue
            steps[0] += 1
            if steps[0] > SLOT_BUDGET:
                return False
            slot[k], saved = s, {}
            if narrow(k, s, comp, dom, saved) and search(rest, comp, dom):
                return True
            dom.update(saved)
            del slot[k]
        return False

    left = [k for k in order if k not in slot]
    clique = any(
        adj[np.ix_(c, c)].any()
        for a in order
        for b in near[a]
        if a < b
        if len(c := [j for j in near[a] if j in near[b]]) > 1
    )
    if not stored and not clique:
        for goal in (SLOT_GOAL, SLOT_FLOOR):
            steps[0] = 0
            slot.clear()  # a search that ran out of budget leaves lobes placed
            comp = [sum(1 << t for t in range(8) if _D[u, t] >= goal) for u in range(8)]
            if search(left, comp, dict.fromkeys(order, 255)):
                return slot
    slot = dict(stored)
    while left:
        k = dsatur(left)
        left.remove(k)
        slot[k] = best(k)
    # a stored lobe at the floor once the new lobes are in stays as it is, whatever moves around it
    held = {k for k in stored if score(k, slot[k]) >= SLOT_FLOOR}
    for _ in range(SLOT_ROUNDS):  # the lobes under the goal choose again, till none moves
        moved = False
        for k in order:
            cur = score(k, slot[k])
            if cur < SLOT_GOAL and k not in held:
                s = best(k)
                if score(k, s) > cur:
                    slot[k], moved = s, True
        if not moved:
            break
    slot = _improve(near, order, held, slot) if improve else slot
    # a complete stored colouring stays unless the new one is strictly better: the greedy rounds
    # can trade a pair for a worse map, and rebuilding from the stored slots then flip-flopped
    if all(k in stored for k in order) and _worth(near, order, slot) <= _worth(near, order, stored):
        return dict(stored)
    return slot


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
    at = {k: t for t, k in enumerate(order)}
    sl = np.array([slot[k] for k in order])
    ea, eb = (np.array([at[x] for x in e]) for e in (a, b))
    mine = [np.flatnonzero((ea == t) | (eb == t)) for t in range(len(order))]

    def value():
        d = _D[sl[ea], sl[eb]]
        return d.min(), -(d < SLOT_FLOOR).sum(), -(d < SLOT_GOAL).sum(), d.sum()

    def free(t):
        return order[t] not in held

    cur, tries, gain = value(), 0, True
    while gain and tries < SLOT_BUDGET:
        gain = False
        for t in range(len(order)):
            if not mine[t].size or not free(t):
                continue
            was, win = sl[t], None
            for i in range(1, 8):  # the ring order from the slot after its own
                s = SLOT_RING[(SLOT_RING.index(was) + i) % 8]
                sl[t], tries = s, tries + 1
                if (v := value()) > cur:
                    cur, win = v, s
            sl[t] = was if win is None else win
            gain |= win is not None
        for t in range(len(order)):
            for u in range(t + 1, len(order)):
                if (
                    sl[t] == sl[u]
                    or tries >= SLOT_BUDGET
                    or not (mine[t].size or mine[u].size)
                    or not (free(t) and free(u))
                ):
                    continue
                sl[t], sl[u], tries = sl[u], sl[t], tries + 1
                if (v := value()) > cur:
                    cur, gain = v, True
                else:
                    sl[t], sl[u] = sl[u], sl[t]
    return {k: int(sl[t]) for t, k in enumerate(order)}
