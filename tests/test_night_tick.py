"""W2-6, consolidation that runs: a tick when a session closes (night.tick), `night run --all`,
and the doctor / Status line for a night that has not run (night.health.gap).

A tick is a background thread, so these tests prove it never escapes: the thread is joined in the
test, a module fixture starts none, and a tick over real passes writes nothing outside the vault."""

import shutil
import threading
import time
import types
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import FIXTURES, note
from typer.testing import CliRunner

from keepfold import doctor, flags, mcp_server, taint
from keepfold.app import status
from keepfold.cli import app as cli_app
from keepfold.events import local_day
from keepfold.night import cards, health, ledger, passes, tick
from keepfold.session import SessionManager
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    """The tick waits for an idle PC on mains (night.tick.queue); these tests run on one."""
    from keepfold.browse import titles

    monkeypatch.setattr(titles, "idle", lambda *a: True)
    monkeypatch.setattr(titles, "plugged_in", lambda: True)


def _ticks() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == tick.THREAD and t.is_alive()]


def _join() -> None:
    for t in _ticks():
        t.join(10)
    assert not _ticks()


def _until(cond, what):
    end = time.monotonic() + 10
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.01)


@pytest.fixture
def stub(monkeypatch):
    """One registered pass that records the budget it was given and waits on `gate`."""
    seen = types.SimpleNamespace(budgets=[], gate=threading.Event())
    seen.gate.set()

    def fn(app, until):
        seen.budgets.append(until - time.monotonic())
        seen.gate.wait(10)
        return {}

    monkeypatch.setattr(passes, "_passes", {"stub_a": fn})
    monkeypatch.setattr(health, "PASSES", {**health.PASSES, "stub_a": "Stub A"})
    monkeypatch.setattr(health, "_mem", {})
    monkeypatch.setattr(health, "_saved", {})
    yield seen
    seen.gate.set()
    _join()


def _manager(root) -> SessionManager:
    m = SessionManager(Vault(root))
    m.after_close = tick.queue
    return m


def _round(m: SessionManager) -> dict:
    m.start()
    return m.close()


# ---- the tick ---------------------------------------------------------------------------------


def test_closing_a_session_runs_one_tick_with_the_pass_cap(root, stub):
    assert flags.night() is True  # night unset: on
    card = _round(_manager(root))
    _join()
    assert card["session"] and len(stub.budgets) == 1
    assert passes.CAP_S - 5 < stub.budgets[0] <= passes.CAP_S
    assert not passes.TICK.locked()


def test_the_close_answers_before_the_tick_is_done(root, stub):
    stub.gate.clear()
    card = _round(_manager(root))  # returns while the pass still waits
    assert card["session"]
    _until(lambda: stub.budgets, "the tick never started")
    assert len(_ticks()) == 1 and passes.TICK.locked()
    stub.gate.set()
    _join()


def test_two_closes_in_a_row_do_not_run_two_ticks_at_once(root, stub):
    stub.gate.clear()
    m = _manager(root)
    _round(m)
    _until(lambda: stub.budgets, "the tick never started")
    _round(m)  # the first tick still runs
    assert len(_ticks()) == 1 and len(stub.budgets) == 1
    stub.gate.set()
    _join()
    assert len(stub.budgets) == 1
    _round(m)  # once it ended, the next close ticks again
    _join()
    assert len(stub.budgets) == 2


def test_no_tick_when_the_night_passes_are_off(root, home, stub):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("app: {night: false}\n", encoding="utf-8")
    _round(_manager(root))
    assert _ticks() == [] and stub.budgets == []
    assert tick.queue(root) is False


def test_a_failing_hook_never_breaks_the_close(root, monkeypatch):
    monkeypatch.setattr(flags, "night", lambda: 1 / 0)
    assert _round(_manager(root))["session"]  # tick.queue swallows it


def test_only_the_mcp_server_turns_the_tick_on(root, monkeypatch):
    assert SessionManager(Vault(root)).after_close is None
    assert mcp_server.build_server(Vault(root)).keepfold.sessions.after_close is None
    from keepfold import forget

    monkeypatch.setattr(forget, "sweep_synced", lambda *a, **k: None)
    server = mcp_server.build_server(Vault(root))
    hooks = []
    server.run = lambda transport: hooks.append(server.keepfold.sessions.after_close)
    monkeypatch.setattr(mcp_server, "build_server", lambda *a, **k: server)
    mcp_server.serve(Vault(root))
    assert hooks == [tick.queue]
    assert server.keepfold.sessions.after_close is None  # off again as the process ends


# ---- a test's tick never escapes it -----------------------------------------------------------


@pytest.fixture(scope="module")
def module_vault(tmp_path_factory):
    """A module-scoped vault whose session is opened and closed in the fixture, with `Path.home`
    patched because this scope runs before the function-scoped home fixtures."""
    mp = pytest.MonkeyPatch()
    base = tmp_path_factory.mktemp("module_night")
    mp.setattr(Path, "home", classmethod(lambda cls: base / "home"))
    root = base / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    _round(SessionManager(Vault(root)))
    _round(mcp_server.build_server(Vault(root)).keepfold.sessions)
    yield root
    mp.undo()


def test_a_module_fixture_starts_no_tick(module_vault):
    assert _ticks() == [] and not passes.TICK.locked()


def test_a_tick_over_the_real_passes_writes_only_in_the_vault(root, home):
    _round(SessionManager(Vault(root)))  # makes the vault's .keepfold, which a tick needs
    before = {p.relative_to(home) for p in home.rglob("*")}
    assert tick.queue(root)
    _join()
    assert {p.relative_to(home) for p in home.rglob("*")} == before
    assert not passes.TICK.locked()
    assert any(p["last_run"] for p in health.view(root)["passes"] if p["name"] in passes._passes)


# ---- night run --all --------------------------------------------------------------------------


def _night(*args):
    return CliRunner().invoke(cli_app, ["night", *args])


def test_night_run_all_runs_every_pass_once_with_the_cap_and_goes_on_after_a_failure(
    root, monkeypatch
):
    budgets = {}

    def good(name):
        return lambda app, until: budgets.update({name: until - time.monotonic()}) or {"done": 2}

    def bad(app, until):
        raise RuntimeError("boom")

    monkeypatch.setattr(passes, "_passes", {"one": good("one"), "two": bad, "three": good("three")})
    monkeypatch.setattr(
        health, "PASSES", {**health.PASSES, "one": "One", "two": "Two", "three": "Three"}
    )
    monkeypatch.setattr(health, "_mem", {})
    r = _night("run", "--all", "--vault", str(root))
    assert r.exit_code == 0, r.output
    assert "one: filed 2" in r.output and "two: failed (RuntimeError)" in r.output
    assert "three: filed 2" in r.output and "boom" not in r.output
    assert set(budgets) == {"one", "three"}
    assert all(passes.CAP_S - 5 < b <= passes.CAP_S for b in budgets.values())
    one = _night("run", "--pass", "two", "--vault", str(root))
    assert one.exit_code != 0  # a single pass still fails the command


# ---- the gap line -----------------------------------------------------------------------------


def _ran(root, days_ago: int, name="lint", counts=None) -> str:
    """A ledger row for pass `name`, `days_ago` days back; its day."""
    # the ledger stamps the 04:00 day (local_day), which date.today() is not before 04:00
    day = (date.fromisoformat(local_day(datetime.now(UTC))) - timedelta(days=days_ago)).isoformat()
    led = ledger.Ledger(Vault(root))
    try:
        led.run(name, day, 1.0, 2.0, "ok", counts or {})
    finally:
        led.close()
    return day


@pytest.fixture
def unfiled(monkeypatch):
    n = [cards.REGROW + 50]
    monkeypatch.setattr(health, "_unfiled_chats", lambda root: n[0])
    monkeypatch.setattr(health, "_mem", {})
    return n


def test_doctor_warns_on_a_four_day_gap_and_the_unfiled_count(root, unfiled):
    day = _ran(root, 4)
    assert health.gap(root) == (day, 150)
    status_, name, detail, fix = doctor.check_night_gap(root)
    assert (status_, name) == ("WARN", "Night passes")
    assert detail == f"Night passes have not run since {day}; 150 chats unfiled"
    assert "keepfold night run --all" in fix


def test_no_warning_within_three_days_or_with_the_night_off(root, home, unfiled):
    _ran(root, 3)
    assert health.gap(root) is None
    assert doctor.check_night_gap(root)[:3] == ("PASS", "Night passes", "on")
    _ran(root, 4, name="edges")  # newer rows of the other passes count: still no gap
    taint.write_config({"app": {"night": False}})
    assert health.gap(root) is None and doctor.check_night_gap(root)[2] == "off"


def test_the_unfiled_count_must_have_grown_by_regrow_since_the_last_file_run(root, unfiled):
    day = _ran(root, 5, name="file", counts={"left": 120, "below": 10})
    unfiled[0] = 120 + 10 + cards.REGROW - 1
    assert health.gap(root) is None
    unfiled[0] += 1
    assert health.gap(root) == (day, unfiled[0])


def test_a_night_that_never_ran_says_yet(root, unfiled):
    (root / ".keepfold").mkdir(exist_ok=True)
    assert health.gap(root) == (None, 150)
    assert health.gap_text((None, 150)) == "Night passes have not run yet; 150 chats unfiled"
    unfiled[0] = cards.REGROW - 1
    assert health.gap(root) is None  # few chats: nothing to warn about


def test_the_unfiled_count_is_the_chats_no_topic_holds(root):
    for i in range(2):
        note(
            root,
            f"resources/chat-{i}.md",
            f'title: "chat {i}"\nkind: resource\nrelated: []\n',
            f"# chat {i}\n\nTimeline: [[2026-03-01]] · Source: ChatGPT · Date: 2026-03-04\n\nHi.\n",
        )
    assert health._unfiled_chats(root) == 2


def test_status_and_night_status_carry_the_same_line(root, unfiled):
    day = _ran(root, 4)
    row = status.board.night_gap_row(root)
    assert row["id"] == "night-gap" and row["state"] == "warn"
    assert row["value"] == f"Night passes have not run since {day}; 150 chats unfiled"
    assert any(r["id"] == "night-gap" for r in status.rows(root))
    out = _night("status", "--vault", str(root)).output
    assert f"Night passes have not run since {day}; 150 chats unfiled" in out
    unfiled[0] = 0
    assert status.board.night_gap_row(root) is None


def test_the_gap_counts_the_four_oclock_day(root, unfiled, monkeypatch):
    """At 02:00 UTC it is still the day before: a run 4 calendar days back is 3 days ago."""
    _ran(root, 0, counts={})  # make the ledger; then replace its row's day with a fixed one
    led = ledger.Ledger(Vault(root))
    try:
        led.db.execute("UPDATE runs SET day = '2026-12-23'")
        led.db.commit()
    finally:
        led.close()

    class Clock(datetime):
        now_at = datetime(2026, 12, 27, 2, 0, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.now_at

    monkeypatch.setattr(health, "datetime", Clock)
    assert health.gap(root) is None
    Clock.now_at = datetime(2026, 12, 27, 4, 0, tzinfo=UTC)
    assert health.gap(root) == ("2026-12-23", 150)
