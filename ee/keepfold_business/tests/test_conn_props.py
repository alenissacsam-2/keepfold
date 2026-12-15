"""R45 C2 property tests (Hypothesis, 500 examples each): the store against a plain Python oracle
of D5 and D6. A world is random scopes (ok, stale, unknown, gone), reader sets (`*` only on public
scopes), group closures and items; each property builds it through the store's API."""

from __future__ import annotations

import tempfile
from datetime import timedelta

import conn_kit
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from keepfold_business import conn
from keepfold_business.conn_store import ConnStore

CID = "gh"
STALE = timedelta(minutes=60)
USERS = [conn.principal(CID, "u", str(i)) for i in range(4)]
GROUPS = [conn.principal(CID, "g", f"g{i}") for i in range(2)]
DOMAIN = conn.principal(CID, "d", "x.com")
POOL = [*USERS, *GROUPS, DOMAIN]
CLOCK = conn_kit.Clock()
PROP = settings(max_examples=500, deadline=None, suppress_health_check=list(HealthCheck))

scope_spec = st.fixed_dictionaries(
    {
        "state": st.sampled_from(["ok", "stale", "unknown", "gone"]),
        "public": st.booleans(),
        "readers": st.sets(st.sampled_from(POOL)),
        "items": st.integers(0, 4),
    }
)
worlds = st.fixed_dictionaries(
    {
        "scopes": st.lists(scope_spec, min_size=1, max_size=4),
        "members": st.sets(st.tuples(st.sampled_from(GROUPS), st.sampled_from(USERS))),
    }
)
callers = st.lists(st.sets(st.sampled_from(POOL)), min_size=1, max_size=4)


def _age(sp) -> timedelta:
    return timedelta(minutes=10 if sp["state"] == "ok" else 120)


def _readers(sp) -> set[str]:
    return set(sp["readers"]) | ({"*"} if sp["public"] else set())


class World:
    """A store built from a spec, and the oracle's own copy of what is visible."""

    def __init__(self, spec):
        self.dir = tempfile.TemporaryDirectory()
        self.s = ConnStore.writer(self.dir.name, CID, "fake", CLOCK)
        self.spec, self.items = spec, {}  # iid -> scope index
        self.readers = {}  # scope index -> readers, for a scope that is ok and fresh
        s = self.s
        for n, sp in enumerate(spec["scopes"]):
            for k in range(sp["items"]):
                iid, _ = s.put_item(
                    conn.ItemText(
                        f"k{n}-{k}",
                        f"repo:{n}",
                        "issue",
                        f"t{n}{k}",
                        "alpha beta",
                        "",
                        "",
                        "member",
                        "",
                    ),
                    1,
                )
                self.items[iid] = n
            if sp["state"] in ("ok", "stale", "gone"):
                s.set_acl(f"repo:{n}", _readers(sp), sp["public"], at=CLOCK() - _age(sp))
                if sp["state"] == "ok":
                    self.readers[n] = _readers(sp)
                if sp["state"] == "gone":
                    s.gone_scope(f"repo:{n}")
                    self.items = {i: m for i, m in self.items.items() if m != n}
        s.set_members(sorted(spec["members"]))

    def oracle(self, mine) -> set[str]:
        me = set(mine) | {"*"} | {g for g, m in self.spec["members"] if m in mine}
        return {i for i, n in self.items.items() if n in self.readers and self.readers[n] & me}

    def search(self, mine, stale=STALE) -> list[str]:
        return [h["iid"] for h in self.s.search(mine, "alpha", stale_after=stale, limit=200)]

    def readable(self, mine) -> set[str]:
        return {i for i in self.items if self.s.read(mine, i, stale_after=STALE)}

    def close(self):
        self.s.close()
        self.dir.cleanup()


@PROP
@given(worlds, callers)
def test_search_and_read_equal_the_oracle(spec, who):
    w = World(spec)
    try:
        for mine in who:
            want = w.oracle(mine)
            assert set(w.search(mine)) == want
            assert w.readable(mine) == want
    finally:
        w.close()


@PROP
@given(worlds, callers, st.integers(0, 3))
def test_an_unmapped_principal_changes_nobodys_view(spec, who, n):
    w = World(spec)
    try:
        before = [w.search(m) for m in who]
        sp = spec["scopes"][n % len(spec["scopes"])]
        if sp["state"] in ("ok", "stale"):
            extra = {conn.principal(CID, "u", "nobody"), conn.principal(CID, "g", "none")}
            w.s.set_acl(
                f"repo:{n % len(spec['scopes'])}",
                _readers(sp) | extra,
                sp["public"],
                at=CLOCK() - _age(sp),
            )
        assert [w.search(m) for m in who] == before
    finally:
        w.close()


@PROP
@given(worlds, callers, st.integers(0, 3), st.sampled_from(["reader", "fail", "clock", "bound"]))
def test_nothing_that_removes_access_grows_a_view(spec, who, n, how):
    w = World(spec)
    try:
        before = [set(w.search(m)) for m in who]
        n %= len(spec["scopes"])
        sp = spec["scopes"][n]
        stale = STALE
        if how == "reader" and sp["state"] in ("ok", "stale"):
            keep = set(sorted(sp["readers"])[:-1]) | ({"*"} if sp["public"] else set())
            w.s.set_acl(f"repo:{n}", keep, sp["public"], at=CLOCK() - _age(sp))
        elif how == "fail":
            w.s.fail_scope(f"repo:{n}", "http_502")
        elif how == "clock":
            w.s.clock = conn_kit.Clock("2026-12-08T15:00:00Z")  # three hours on
        else:
            stale = timedelta(minutes=15)
        for m, b in zip(who, before, strict=True):
            assert set(w.search(m, stale)) <= b
    finally:
        w.close()


@PROP
@given(worlds, callers)
def test_non_interference_a_view_is_the_same_without_what_it_cannot_see(spec, who):
    w = World(spec)
    try:
        for mine in who:
            ranked = w.search(mine)
            for iid in set(w.items) - set(ranked):  # delete everything this caller cannot see
                assert w.s.delete_item(w.s.key_of(iid))
            w.items = {i: n for i, n in w.items.items() if i in ranked}
            assert w.search(mine) == ranked  # same ids, same order
        assert w.s.check() == []
    finally:
        w.close()


@PROP
@given(
    worlds,
    st.integers(0, 3),
    st.one_of(
        st.just("*"),
        st.sampled_from(["c:other:u:1", "c:gh:x:1", "u-01ARZ3NDEKTSV4RRFFQ69G5FAV", ""]),
        st.text(max_size=20).map(lambda t: f"c:other:u:{t}"),
        st.text(max_size=30),
    ),
)
def test_the_writer_refuses_star_on_private_and_foreign_principals(spec, n, bad):
    w = World(spec)
    try:
        who = [[], USERS[:1], USERS, POOL]
        before = [w.search(m) for m in who]
        n %= len(spec["scopes"])
        if conn.reader_ok(CID, bad, False):  # a valid own principal is the one case allowed
            return
        with pytest.raises(ValueError):
            w.s.set_acl(f"repo:{n}", {USERS[0], bad}, False)
        assert [w.search(m) for m in who] == before
        if bad != "*":  # `*` is fine on a public scope, but nothing foreign is
            with pytest.raises(ValueError):
                w.s.set_acl(f"repo:{n}", {bad}, True)
    finally:
        w.close()
