"""hit_slots.HEAT_T (E1.2): the heat-kernel weights of a graph walk, on a made-up graph."""

import math
from types import SimpleNamespace

import pytest

from keepfold.semantic import hit_slots, links

# s - a - x, s - b, and a hub h with five spokes that s also touches
EDGES = {
    "s": ["a", "b", "h"],
    "a": ["s", "x"],
    "b": ["s"],
    "x": ["a"],
    "h": ["s", "p1", "p2", "p3", "p4"],
    "p1": ["h"],
    "p2": ["h"],
    "p3": ["h"],
    "p4": ["h"],
}
INDEX = SimpleNamespace(_notes=dict.fromkeys(EDGES, {}))


@pytest.fixture(autouse=True)
def graph(monkeypatch):
    monkeypatch.setattr(links, "_neighbours", lambda _i, p: [(n, "mentions") for n in EDGES[p]])


def walk(t, hops, **kw):
    linked = {}
    old = hit_slots.HEAT_T
    hit_slots.HEAT_T = t
    try:
        hit_slots._walk_from(INDEX, "s", 1.0, hops, {}, linked, quiet=kw.get("quiet"), keep=None)
    finally:
        hit_slots.HEAT_T = old
    return {n: sc for n, (sc, _) in linked.items()}


def test_one_hop_shares_the_seeds_mass_between_its_edges():
    got = walk(1.0, 1)
    assert got == {"a": pytest.approx(1 / 3), "b": pytest.approx(1 / 3), "h": pytest.approx(1 / 3)}


def test_two_hops_add_t_squared_over_two_and_a_hub_dilutes_its_spokes():
    got = walk(1.0, 2)
    assert got["x"] == pytest.approx(1 / 3 * 1 / 2 / math.factorial(2))
    assert got["p1"] == pytest.approx(1 / 3 * 1 / 5 / 2)
    assert got["a"] == pytest.approx(1 / 3)  # no second walk reaches a: s is excluded


def test_a_dropped_neighbour_still_counts_in_the_degree():
    got = walk(1.0, 1, quiet={"b": 0})
    assert "b" not in got and got["a"] == pytest.approx(1 / 3)


def test_off_by_default_the_flat_decay_stays():
    assert hit_slots.HEAT_T is None
    linked = {}
    hit_slots._walk_from(INDEX, "s", 1.0, 2, {}, linked, quiet=None, keep=None)
    assert linked["a"][0] == 0.5 and linked["x"][0] == 0.25
