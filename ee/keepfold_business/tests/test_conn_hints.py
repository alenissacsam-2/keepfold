"""R51 Y2: the two hints `conn_sync` sets on a connector before its ACL pass.

- `c.due`: the scope keys the pass is about to walk, in walk order (`scopes_due`).
- `c.mapped`: the upstream ids mapped to an active Keepfold user for this connector (never a pending
  `login:` row, never a user who is not active).

A kind that reads neither behaves exactly as before. A fake kind and the fake clock; no network."""

from __future__ import annotations

from test_conn_sync import CID, U1, U2, Log, Web, World, _env  # noqa: F401 (_env is autouse)


class Spy(Web):
    """A kind that reads the hints: it records them at each `acl` call."""

    def acl(self, http, scope, etag):
        self.up.seen.append((scope, self.due, self.mapped))
        return super().acl(http, scope, etag)


class Frozen(Web):
    """A kind that cannot take attributes: the hint is skipped, the pass still runs."""

    def __setattr__(self, name, value):
        if name in ("due", "mapped"):
            raise AttributeError(name)
        super().__setattr__(name, value)


def _world(root, cls):
    w = World(root, cls=cls)
    w.up.seen = []
    w.up.scope("repo:1", [U1, U2])
    w.up.scope("repo:2", [U2])
    w.up.scope("repo:pub", public=True)
    for k, s in (("issue:1:1", "repo:1"), ("issue:2:1", "repo:2"), ("issue:9:1", "repo:pub")):
        w.up.add(k, s)
    return w


def _map(w):
    t = w.team
    a, b, c, d = (t.users_add(f"{n}@firm.test") for n in "abcd")
    t.conn_ids_set(CID, "1", a, "admin", "t")
    t.conn_ids_set(CID, "2", b, "email", "t")
    t.conn_ids_set(CID, "3", c, "admin", "t")
    t.conn_ids_set(CID, "login:dora", d, "admin", "t")  # pending: grants and probes nobody
    t.connectors_add("other", "fake", {}, ["*"], "t")
    t.conn_ids_set("other", "9", a, "admin", "t")  # another connector's id: never in this set
    t.users_set(c, status="disabled")


def test_the_hints_name_the_scopes_in_walk_order_and_the_active_mapped_exts(team_root):
    w = _world(team_root, Spy)
    _map(w)
    w.sync()
    assert [s for s, _, _ in w.up.seen] == ["repo:1", "repo:2", "repo:pub"]
    for _, due, mapped in w.up.seen:
        assert due == ("repo:1", "repo:2", "repo:pub") and isinstance(due, tuple)
        assert mapped == frozenset({"1", "2"})


def test_the_hints_are_set_per_pass_and_follow_a_change_of_scopes_and_mapping(team_root):
    w = _world(team_root, Spy)
    w.sync()
    assert w.up.seen[0][1:] == (("repo:1", "repo:2", "repo:pub"), frozenset())  # nobody mapped
    w.up.seen.clear()
    _map(w)
    w.up.scope("repo:1", [U1])  # a new ACL: repo:1 is re-read, the other two are unchanged
    w.advance(minutes=11)
    w.sync()
    assert w.up.seen and all(m == frozenset({"1", "2"}) for _, _, m in w.up.seen)
    assert all(set(d) >= {s for s, _, _ in w.up.seen} for _, d, _ in w.up.seen)


def _outcome(w):
    r = w.sync()
    s = w.store()
    try:
        rows = {
            k: s._q("SELECT * FROM scopes WHERE ext=?", (k,))
            for k in ("repo:1", "repo:2", "repo:pub")
        }
    finally:
        s.close()
    return ({k: v for k, v in r.items()}, rows, w.keys(U1), w.keys(U2), w.stored())


def test_a_kind_that_ignores_the_hints_behaves_exactly_as_before(team_root, tmp_path):
    """The same scene with and without a mapped identity, and with a kind that cannot take the
    attributes at all: every count, ACL row and visible key is the same."""
    w1 = _world(team_root, Log)
    _map(w1)
    got = _outcome(w1)
    assert got[2:] == (
        {"issue:1:1", "issue:9:1"},
        {"issue:1:1", "issue:2:1", "issue:9:1"},
        {"issue:1:1", "issue:2:1", "issue:9:1"},
    )
    root2 = tmp_path / "team2"
    for d in ("server", "users", "spaces"):
        (root2 / d).mkdir(parents=True)
    assert _outcome(_world(root2, Log)) == got  # nobody mapped at all: the very same outcome


def test_a_kind_that_cannot_take_attributes_still_runs(team_root):
    w = _world(team_root, Frozen)
    r = w.sync()
    assert r["error"] == "none" and r["acls"] == 3 and w.keys(U1) == {"issue:1:1", "issue:9:1"}
