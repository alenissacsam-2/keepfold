"""The shell's boot runner (tui/boot.py): step records and their order, failure states, the
intro's end rule and hard caps, joined mode (no local vault), and no writes under the vault.
Fake steps for the runner; the real steps run on the fixture vault (Path.home is the tests' temp
home, see conftest `_no_real_home`)."""

import sys
import threading
from types import SimpleNamespace

import pytest

from keepfold.tui import boot, hubcall
from keepfold.tui.boot import FAIL, OK, RUNNING, SKIPPED, WARN, Boot, Ctx, Outcome, Planned


def _run(plan, ctx=None, clock=None):
    b = Boot(plan, ctx, **({"clock": clock} if clock else {}))
    b.start()
    b.join(5)
    return b


def test_steps_run_in_order_and_are_recorded():
    seen = []

    def make(name, out):
        def fn(ctx):
            seen.append(name)
            return out

        return fn

    b = _run(
        [
            Planned("a", make("a", "detail-a")),
            Planned("b", make("b", None)),
            Planned("c", make("c", Outcome(WARN, "careful"))),
        ]
    )
    assert seen == ["a", "b", "c"] and b.finished
    assert [(s.label, s.state, s.detail) for s in b.steps] == [
        ("a", OK, "detail-a"),
        ("b", OK, ""),
        ("c", WARN, "careful"),
    ]
    assert all(s.ms >= 0 for s in b.steps) and b.unfinished() == []


def test_a_failing_step_is_marked_and_the_rest_still_run():
    def boom(ctx):
        raise ValueError("/secret/path and note text")

    b = _run([Planned("x", boom), Planned("y", lambda ctx: "fine")])
    x, y = b.steps
    assert (x.state, x.detail) == (FAIL, "ValueError")  # the type, never the message
    assert (y.state, y.detail) == (OK, "fine")
    assert b.critical_done()


def test_stop_skips_the_steps_not_started():
    gate = threading.Event()
    b = Boot([Planned("slow", lambda ctx: gate.wait(5) and None), Planned("never", lambda c: "x")])
    b.start()
    while not b.steps or b.steps[0].state != RUNNING:
        pass
    b.stop()
    gate.set()
    b.join(5)
    assert [(s.label, s.state) for s in b.steps] == [("slow", OK), ("never", SKIPPED)]
    assert b.critical_done()  # a skipped step does not hold the intro


def test_elapsed_is_live_while_running_and_fixed_after():
    now = [100.0]
    gate = threading.Event()
    b = Boot([Planned("hub", lambda ctx: gate.wait(5) and None)], clock=lambda: now[0])
    b.start()
    while not b.steps or b.steps[0].state != RUNNING:
        pass
    now[0] = 101.25
    assert b.steps[0].elapsed_ms(now[0]) == 1250
    gate.set()
    b.join(5)
    assert b.steps[0].elapsed_ms(999.0) == b.steps[0].ms == 1250


def test_intro_end_rule_and_hard_caps():
    gate = threading.Event()
    plan = [
        Planned("config", lambda ctx: "en"),
        Planned("hub", lambda ctx: gate.wait(30) and None),  # critical, hangs
        Planned("index", lambda ctx: "ok", critical=False),
    ]
    b = Boot(plan)
    b.start()
    while len(b.steps) < 2 or b.steps[1].state != RUNNING:
        pass
    assert not b.critical_done() and [s.label for s in b.unfinished()] == ["hub"]
    assert not boot.intro_may_end(boot.INTRO_MIN + 1, b, joined=False)  # waits for the hub ...
    assert boot.intro_may_end(boot.CAP_LOCAL, b, joined=False)  # ... until the 6 s cap
    assert not boot.intro_may_end(boot.CAP_LOCAL, b, joined=True)  # joined: 12 s
    assert boot.intro_may_end(boot.CAP_JOINED, b, joined=True)
    gate.set()
    b.join(5)
    assert not boot.intro_may_end(
        boot.INTRO_MIN - 0.01, b, joined=False
    )  # never before the minimum
    assert boot.intro_may_end(boot.INTRO_MIN, b, joined=False)


def test_a_slow_noncritical_step_never_holds_the_intro():
    gate = threading.Event()
    b = Boot(
        [
            Planned("config", lambda ctx: "en"),
            Planned("model", lambda c: gate.wait(30) and None, critical=False),
        ]
    )
    b.start()
    while len(b.steps) < 2 or b.steps[1].state != RUNNING:
        pass
    assert boot.intro_may_end(boot.INTRO_MIN, b, joined=False)
    gate.set()
    b.join(5)


def test_a_hold_step_tells_quit_to_wait():
    gate, inside = threading.Event(), threading.Event()

    def migrate(ctx):
        inside.set()
        gate.wait(5)

    b = Boot([Planned("vault", migrate, hold=True)])
    assert not b.must_finish()
    b.start()
    inside.wait(5)
    assert b.must_finish()
    gate.set()
    b.join(5)
    assert not b.must_finish()


def test_fast_switch_restores_the_interval():
    before = sys.getswitchinterval()
    with boot.fast_switch():
        assert sys.getswitchinterval() == pytest.approx(boot.SWITCH_INTERVAL)
    assert sys.getswitchinterval() == pytest.approx(before)


def test_plan_labels_local_and_joined():
    assert [p.label for p in boot.plan(False)] == ["config", "vault", "home", "index", "brain"]
    assert [p.label for p in boot.plan(True)] == ["config", "hub", "home"]
    local = {p.label: p for p in boot.plan(False)}
    assert local["vault"].hold and not local["index"].critical and not local["brain"].critical


# ---- the real steps -------------------------------------------------------------------------


def _files(root):
    return {
        str(p.relative_to(root)): (p.stat().st_mtime_ns, p.stat().st_size)
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and not p.name.endswith(("-wal", "-shm"))
    }


def test_local_steps_on_the_fixture_vault_write_nothing(root):
    from keepfold import index_store
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    Index(Vault(root), Catalog.load(Vault(root)))  # a server run built the store ...
    index_store.release_root(root)  # ... this process has not opened it
    ctx = Ctx(vault_arg=root)
    before = _files(root)
    keep = [p for p in boot.plan(False) if p.label in ("config", "vault", "home", "brain")]
    b = _run(keep, ctx)
    assert [(s.label, s.state) for s in b.steps] == [
        ("config", OK),
        ("vault", OK),
        ("home", OK),
        ("brain", OK),
    ]
    assert ctx.root == root and ctx.home["pages"] > 0 and b.steps[3].detail == "off"
    assert _files(root) == before


def test_no_vault_set_up_fails_the_vault_step_and_skips_the_rest(monkeypatch):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    keep = [p for p in boot.plan(False) if p.label in ("config", "vault", "home", "brain")]
    b = _run(keep, Ctx())
    assert [(s.label, s.state, s.detail) for s in b.steps] == [
        ("config", OK, b.steps[0].detail),
        ("vault", FAIL, "not_set_up"),
        ("home", SKIPPED, "no_vault"),
        ("brain", SKIPPED, "no_vault"),
    ]


def test_a_busy_vault_is_retried_then_reported(root, monkeypatch):
    from keepfold import migrate, migrations, vault_format

    calls = []
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(migrate, "source_checkout", lambda: False)
    monkeypatch.setattr(
        migrations,
        "ensure",
        lambda v, say, wait: calls.append(wait) or SimpleNamespace(status="upgrading"),
    )
    monkeypatch.setattr(boot.time, "sleep", lambda s: None)
    got = boot.step_vault(Ctx(vault_arg=root))
    assert got == Outcome(WARN, "vault_busy") and calls == [boot.VAULT_WAIT_S] * boot.VAULT_TRIES


def test_unreadable_config_warns_and_uses_defaults(monkeypatch):
    from keepfold import taint

    monkeypatch.setattr(taint, "config_error", lambda: "config.yaml: bad line")
    ctx = Ctx()
    assert boot.step_config(ctx) == Outcome(WARN, "config_unreadable") and isinstance(ctx.cfg, dict)


def test_joined_boot_reads_the_hub_and_never_opens_a_local_vault(monkeypatch):
    from keepfold import vault as vault_mod
    from keepfold.remote import config, status

    asked = []
    server = {"version": "1", "vault_ok": True}
    monkeypatch.setattr(config, "load", lambda: SimpleNamespace(host="hub"))
    monkeypatch.setattr(status, "probe", lambda cfg, cap: asked.append(cap) or (server, None, 42))
    monkeypatch.setattr(vault_mod, "vault_dir", lambda p: pytest.fail("a local vault was opened"))
    monkeypatch.setattr(hubcall, "home", lambda cfg: hubcall.Reply(None, hubcall.OLD_HUB))
    ctx = Ctx(joined=True)
    main, warm = boot.start(True, ctx)
    main.join(5)
    assert warm is None
    assert [(s.label, s.state, s.detail) for s in main.steps] == [
        ("config", OK, main.steps[0].detail),
        ("hub", OK, "42 ms"),
        ("home", WARN, "old_hub"),
    ]
    assert asked == [boot.HUB_CAP_S]
    assert ctx.hub == {"server": server, "error": None, "ms": 42, "home_problem": "old_hub"}
    assert ctx.root is None and ctx.home is None


def test_hub_errors_show_their_class_and_the_unjoined_state(monkeypatch):
    from keepfold.remote import config, status

    monkeypatch.setattr(config, "load", lambda: SimpleNamespace(host="hub"))
    err = {"class": "timeout", "line": "no answer"}
    monkeypatch.setattr(status, "probe", lambda cfg, cap: ({}, err, 8000))
    assert boot.step_hub(Ctx(joined=True)) == Outcome(FAIL, "timeout")
    monkeypatch.setattr(config, "load", lambda: None)
    assert boot.step_hub(Ctx(joined=True)) == Outcome(FAIL, "not_joined")


def test_the_model_thread_waits_for_the_vault_and_never_downloads(root, monkeypatch):
    seen = []
    monkeypatch.setattr(boot, "step_model", lambda ctx: seen.append(ctx.root) or Outcome(OK, "x"))
    monkeypatch.setattr(boot, "step_index", lambda ctx: Outcome(OK, "ready"))
    main, warm = boot.start(False, Ctx(vault_arg=root))
    main.join(10)
    warm.join(10)
    assert seen == [root] and warm.steps[0].state == OK


def test_the_model_step_without_a_model_is_a_warning(root, monkeypatch):
    from keepfold import semantic

    monkeypatch.setattr(semantic, "downloaded", lambda preset: False)
    monkeypatch.setattr(semantic, "warm_up", lambda r: pytest.fail("loaded a model"))
    assert boot.step_model(Ctx(root=root)) == Outcome(WARN, "not_downloaded")
