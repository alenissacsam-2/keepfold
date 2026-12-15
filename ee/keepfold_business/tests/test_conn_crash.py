"""R45 C3, plan §3 crash test: a full sync is failed at every call number k (the fake upstream
raising an error, the fake upstream killing the process, and the store's own write calls killing
it), then a clean sync runs. After every crash:

- what members see is a subset of what they saw before, plus items of scopes that became fully
  verified (and an item of a scope that is not `ok` is never seen);
- no partial ACL is visible: each scope's readers are exactly its old or its new set;
- no item is deleted by a reconcile that did not finish (and a deletion that is not an upstream
  event or a lost scope waits for its scope's reconcile to complete);
- the clean sync that follows ends in the same state as a sync that never crashed."""

from __future__ import annotations

from datetime import timedelta

import pytest
from keepfold_business import conn_store
from keepfold_business.conn_store import ConnStore
from test_conn_sync import (  # noqa: F401 (_env is an autouse fixture)
    U1,
    U2,
    U3,
    Crash,
    World,
    _env,
)

CFG = {"stale_after_minutes": 1440, "reconcile_every_minutes": 60}
WHO = [(U1,), (U2,), (U3,), ()]
OLD = {"A": {U1, U2}, "B": {U2}, "C": {U1}, "D": {"*"}}
NEW = {"A": {U2}, "B": {U2}, "D": {"*"}, "N": {"*"}, "M": {U1}}
STAY = {"A1", "A2", "B2", "D1"}  # nothing ever deletes these
STORE_OPS = (
    "put_item",
    "delete_item",
    "set_acl",
    "confirm",
    "fail_scope",
    "gone_scope",
    "reconcile_scopes",
    "set_cursor",
    "begin_run",
    "end_run",
    "delete_aged",
)


def build(root) -> World:
    for d in ("server", "users", "spaces"):  # the folders `business init` leaves
        (root / d).mkdir(parents=True)
    w = World(root, CFG)
    w.stale = timedelta(minutes=1440)
    up = w.up
    up.scope("A", [U1, U2])
    up.scope("B", [U2])
    up.scope("C", [U1])
    up.scope("D", public=True)
    for key, scope in (
        ("A1", "A"),
        ("A2", "A"),
        ("B1", "B"),
        ("B2", "B"),
        ("C1", "C"),
        ("D1", "D"),
        ("D2", "D"),
    ):
        up.add(key, scope)
    w.sync()
    return w


def mutate(w: World) -> None:
    up = w.up
    w.advance(minutes=61)  # every pass is due, nothing is stale (1440 min)
    up.scope("A", [U2])  # u1 revoked
    up.remove("B1")  # a deletion with its event
    del up.scopes["C"]  # a scope lost, its item with it
    del up.items["C1"]
    up.scope("N", public=True)
    up.add("N1", "N")
    up.add("N2", "N")
    up.scope("M", [U1])
    up.add("M1", "M")
    del up.items["D2"]  # a deletion with no event: only a finished reconcile can see it


def snapshot(w: World) -> dict:
    s = w.store()
    try:
        stored = dict(s._q("SELECT i.ext, sc.ext FROM items i JOIN scopes sc ON sc.sid = i.scope"))
        acls: dict[str, set] = {}
        for scope, p in s._q(
            "SELECT s.ext, r.principal FROM scopes s JOIN readers r ON r.acl = s.acl"
        ):
            acls.setdefault(scope, set()).add(p)
        return {
            "stored": stored,
            "states": {x["ext"]: x["state"] for x in s.scopes()},
            "acls": acls,
            "rec": {sc: s.get_cursor(f"rec:{sc}") for sc in "ABCD"},
            "visible": {p: w.keys(*p) for p in WHO},
        }
    finally:
        s.close()


def check(w: World, before: dict, t1) -> None:
    now = snapshot(w)
    new_items = {"N1", "N2"}
    for p in WHO:
        allowed = before["visible"][p] | new_items | ({"M1"} if U1 in p else set())
        assert now["visible"][p] <= allowed, p  # never more than before, plus verified new scopes
    hidden = {k for k, sc in now["stored"].items() if now["states"].get(sc) != "ok"}
    for p in WHO:
        assert not now["visible"][p] & hidden, p  # an item of an unverified scope is never seen
    for scope, readers in now["acls"].items():
        assert readers in (OLD.get(scope), NEW.get(scope)), scope  # whole ACLs only
    assert STAY <= set(now["stored"])
    for key, scope in (("D2", "D"), ("C1", "C")):
        if key not in now["stored"]:  # gone: a lost scope, or a reconcile that finished
            done = (now["rec"][scope] or "") >= conn_store.stamp(t1)
            assert now["states"].get(scope) == "gone" or done


def run_crash(root, mode, k, monkeypatch):
    w = build(root)
    before = snapshot(w)
    mutate(w)
    t1 = w.clock()
    n = [0]
    try:
        with monkeypatch.context() as m:
            if mode == "error":
                w.up.fail_at = {w.up.calls + k}
            elif mode == "kill":
                w.up.crash_at = {w.up.calls + k}
            else:
                for name in STORE_OPS:
                    real = getattr(ConnStore, name)

                    def wrap(self, *a, _real=real, **kw):
                        n[0] += 1
                        if n[0] == k:
                            raise Crash
                        return _real(self, *a, **kw)

                    m.setattr(ConnStore, name, wrap)
            w.sync()
    except Crash:
        pass
    w.up.fail_at, w.up.crash_at = set(), set()
    check(w, before, t1)
    w.advance(minutes=31)  # past any backoff
    w.sync()
    return w


def reference(root):
    w = build(root)
    mutate(w)
    calls = w.up.calls
    w.sync()
    return w, snapshot(w), w.up.calls - calls


def same_end(a: dict, b: dict) -> None:
    assert set(a["stored"]) == set(b["stored"]) and a["visible"] == b["visible"]
    assert a["states"] == b["states"] and a["acls"] == b["acls"]


def test_the_reference_sync_ends_as_designed(tmp_path):
    _, ref, calls = reference(tmp_path / "ref")
    assert ref["visible"][(U1,)] == {"D1", "M1", "N1", "N2"}
    assert ref["visible"][(U2,)] == {"A1", "A2", "B2", "D1", "N1", "N2"}
    assert ref["visible"][()] == {"D1", "N1", "N2"}
    assert ref["states"]["C"] == "gone" and "C1" not in ref["stored"] and "D2" not in ref["stored"]
    assert calls >= 20


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["error", "kill"])
def test_crash_at_every_upstream_call(tmp_path, monkeypatch, mode):
    _, ref, calls = reference(tmp_path / "ref")
    for k in range(1, calls + 2):  # the last k never fires: a clean run is also checked
        w = run_crash(tmp_path / f"{mode}{k}", mode, k, monkeypatch)
        same_end(snapshot(w), ref)


@pytest.mark.slow
def test_crash_at_every_store_write(tmp_path, monkeypatch):
    ref_root = tmp_path / "ref"
    w = build(ref_root)
    mutate(w)
    count = [0]
    with monkeypatch.context() as m:
        for name in STORE_OPS:
            real = getattr(ConnStore, name)

            def wrap(self, *a, _real=real, **kw):
                count[0] += 1
                return _real(self, *a, **kw)

            m.setattr(ConnStore, name, wrap)
        w.sync()
    ref = snapshot(w)
    assert count[0] > 30
    for k in range(1, count[0] + 2):
        same_end(snapshot(run_crash(tmp_path / f"s{k}", "store", k, monkeypatch)), ref)
