"""WB5: `keepfold mcp` does no background work before it answers `initialize`. The owner's
start-up work (sweep, catalog sync) runs on a thread after it, only on a `current` vault and
only while the Keepfold app is not running; a failure there is a night.health row, never an
error the client sees. `session.sweep` folds the levels once for every orphan."""

import json
import os
import threading
from datetime import timedelta
from pathlib import Path

import anyio
from mcp import Client
from test_session import T0, _orphan, kinds

from keepfold import mcp_server, planner, vault_format
from keepfold import session as sm_mod
from keepfold.events import EventLog, local_day
from keepfold.night import health
from keepfold.session import sweep
from keepfold.vault import Vault


def _spy(monkeypatch, gate: threading.Event | None = None):
    calls = []

    def fake_sweep(v, *a, **k):
        calls.append(("sweep", threading.current_thread().name))
        if gate is not None:
            assert gate.wait(10)
        return []

    monkeypatch.setattr(sm_mod, "sweep", fake_sweep)
    monkeypatch.setattr(mcp_server, "catalog_sync",
                        lambda v, if_changed=False: calls.append(("catalog_sync", "")) or {})
    return calls


def _serve(root, during=None):
    """Handshake, one tool call (and `during()` while connected); then wait for the work."""
    server = mcp_server.build_server(Vault(root), "owner")
    core = server.keepfold
    assert core.stamping is None  # nothing started before `initialize`

    async def main():
        async with Client(server) as client:
            r = await client.call_tool("keepfold_find", {"query": "pointers"})
            assert not r.is_error, r.content
            if during:
                during()

    anyio.run(main)
    if core.stamping is not None:
        core.stamping.join(15)
        assert not core.stamping.is_alive()
    return core


def test_no_start_up_work_while_the_app_runs(root, monkeypatch):
    vault_format.write_stamp(Vault(root))
    calls = _spy(monkeypatch)
    brain = Path.home() / ".keepfold" / "brain.json"  # conftest's temp home
    brain.parent.mkdir(parents=True, exist_ok=True)
    brain.write_text(json.dumps({"port": 1, "v": [1], "pid": os.getpid(), "hook": False}))
    _serve(root)
    assert calls == []
    brain.write_text(json.dumps({"port": 1, "v": [1], "pid": 0, "hook": False}))  # a dead app
    _serve(root)
    assert [c[0] for c in calls] == ["sweep", "catalog_sync"]


def test_initialize_answers_before_the_sweep_runs(root, monkeypatch):
    vault_format.write_stamp(Vault(root))
    gate = threading.Event()
    calls = _spy(monkeypatch, gate)

    def blocked():  # a tool call answered while the sweep still waits on the gate
        assert calls in ([], [("sweep", "keepfold-start-work")])
        gate.set()

    _serve(root, blocked)
    assert calls == [("sweep", "keepfold-start-work"), ("catalog_sync", "")]


def test_no_start_up_work_on_a_vault_that_is_not_current(root, monkeypatch):
    calls = _spy(monkeypatch)
    _serve(root)  # no format stamp (AUTO_STAMP is off in tests): needs_upgrade
    assert calls == []


def test_a_failing_sweep_is_a_health_row_not_a_client_error(root, monkeypatch):
    vault_format.write_stamp(Vault(root))

    def boom(v, *a, **k):
        raise RuntimeError("INJECTED-SECRET-17")

    monkeypatch.setattr(sm_mod, "sweep", boom)
    _serve(root)
    view = health.view(Vault(root).root)
    rows = {p["name"]: p for p in view["passes"]}
    assert rows["sweep"]["fails"] == 1 and rows["sweep"]["last_error"] == "RuntimeError"
    assert rows["catalog_sync"]["fails"] == 0 and rows["catalog_sync"]["last_ok"]  # still ran
    assert "INJECTED-SECRET-17" not in json.dumps(view)


def test_n_orphans_cost_one_before_fold(root, monkeypatch):
    concepts = ("two-pointers", "arrays-basics", "secret-diary")
    sids = [_orphan(root, T0 - timedelta(hours=3 + i), c) for i, c in enumerate(concepts)]
    every = list(EventLog(Vault(root)).iter_events())
    folds, befores = [], {}
    real_states, real_end = planner.current_states, sm_mod._end

    def states(vault, today, catalog=None, events=None):
        if events is not None:  # the `before` fold; _end's `after` folds the whole log
            folds.append(today)
        return real_states(vault, today, catalog, events)

    def end(vault, evlog, **kw):
        befores[kw["sid"]] = kw["before"]
        return real_end(vault, evlog, **kw)

    monkeypatch.setattr(planner, "current_states", states)
    monkeypatch.setattr(sm_mod, "_end", end)
    assert sorted(sweep(Vault(root), lambda: T0)) == sorted(sids)
    assert len(folds) == 1
    day = local_day(T0)
    for sid, c in zip(sids, concepts, strict=True):
        assert kinds(root, sid) == ["grade", "close"]
        own_out = real_states(Vault(root), day,
                              events=[e for e in every if e.get("session") != sid])[0]
        b, want = befores[sid].get(c), own_out.get(c)
        assert (b and b.state) == (want and want.state), (sid, c)  # its own grade left out
