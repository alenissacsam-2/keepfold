"""Routines (keepfold.routines): triggers on a fake clock, once-per-slot across restarts, one
catch-up, backoff, quiet, `before`, the dry run, the closed action list, the app loop and the
CLI. A tick is a fresh call each time: all memory is `.keepfold/routines-state.json`, so two
ticks stand for two app starts."""

import hashlib
import os
import threading
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from conftest import note
from typer.testing import CliRunner

from keepfold import flags, routines
from keepfold.app.server import loops
from keepfold.cli import app as cli_app
from keepfold.night import health
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
REVIEW = "Time for your review."


@pytest.fixture
def vault(root):
    (root / ".keepfold").mkdir(exist_ok=True)
    return Vault(root)


@pytest.fixture
def sent():
    return []


@pytest.fixture
def app(vault, sent):
    return types.SimpleNamespace(
        root=vault.root,
        stop=threading.Event(),
        jobs=types.SimpleNamespace(running=lambda: False),
        read_only=lambda: "",
        echo=lambda s: sent.append(("echo", s)),
        desktop=types.SimpleNamespace(notify=sent.append),
        reviewing=threading.Lock(),
    )


def rule(rid="r", trigger="daily 18:00", action="notify", **more):
    return {"id": rid, "trigger": trigger, "action": action, "on": True, **more}


def at(day, hhmm="00:00"):
    return datetime.fromisoformat(f"2026-12-{day:02d}T{hhmm}:00")  # 24 Dec 2026 is a Thursday


def tree(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def mark_call(root: Path, when: datetime) -> None:
    d = root / ".keepfold" / "clients"
    d.mkdir(parents=True, exist_ok=True)
    (d / "claude-code.txt").write_text("claude-code", encoding="utf-8")
    os.utime(d / "claude-code.txt", (when.timestamp(), when.timestamp()))


def test_a_daily_rule_fires_once_per_slot_across_restarts(vault, app, sent):
    routines.save(vault, [rule()])
    assert routines.tick(app, at(24, "17:00")) == []  # first sight: the 18:00 slot is ahead
    assert routines.tick(app, at(24, "18:05")) == ["r"]
    assert routines.tick(app, at(24, "18:20")) == []  # a restart in the same slot
    assert routines.tick(app, at(24, "23:59")) == []
    assert routines.tick(app, at(25, "18:00")) == ["r"]
    assert sent == [REVIEW, REVIEW]


def test_a_new_rule_never_fires_for_a_slot_that_began_before_it(vault, app, sent):
    routines.save(vault, [rule()])
    assert routines.tick(app, at(24, "20:00")) == []
    assert routines.tick(app, at(24, "21:00")) == []
    assert routines.tick(app, at(25, "18:01")) == ["r"]


def test_three_days_off_gives_exactly_one_catch_up(vault, app, sent):
    routines.save(vault, [rule()])
    routines.tick(app, at(24, "17:00"))
    assert routines.tick(app, at(27, "20:00")) == ["r"]
    assert routines.tick(app, at(27, "20:30")) == []
    assert sent == [REVIEW]


def test_weekly_fires_on_its_day_only(vault, app):
    routines.save(vault, [rule("w", "weekly sun 18:00")])
    routines.tick(app, at(24, "12:00"))
    assert routines.tick(app, at(27, "17:59")) == []
    assert routines.tick(app, at(27, "18:01")) == ["w"]
    assert routines.tick(app, at(27, "18:02")) == []  # one fire per slot
    assert routines.tick(app, at(28, "18:01")) == []
    assert routines.tick(app, at(31, "18:01")) == []  # the next Sunday is 3 Jan


def test_every_n_hours_counts_from_the_epoch_so_a_restart_keeps_the_slot(vault, app):
    routines.save(vault, [rule("e", "every 2h")])
    slot = datetime.fromtimestamp(1_800_000_000 // 7200 * 7200)  # a slot start, any time zone
    routines.tick(app, slot - timedelta(hours=1))
    assert routines.tick(app, slot + timedelta(minutes=1)) == ["e"]
    assert routines.tick(app, slot + timedelta(minutes=90)) == []
    assert routines.tick(app, slot + timedelta(hours=2, minutes=1)) == ["e"]


def test_a_failing_action_backs_off_to_six_hours_then_recovers(vault, app, sent, monkeypatch):
    calls = []

    def boom(app, r):
        calls.append(1)
        if len(calls) < 12:
            raise RuntimeError("SECRET note text")

    monkeypatch.setitem(routines._hooks, "boom", boom)
    routines.save(vault, [rule("b", "every 1h", "boom")])
    now = at(24, "10:00")
    routines.tick(app, now)
    now += timedelta(hours=1, minutes=1)
    assert routines.tick(app, now) == [] and len(calls) == 1  # failed
    st = routines.state(vault)["b"]
    assert st["fails"] == 1 and st["retry"] == now.timestamp() + routines.BACKOFF_S
    assert all("SECRET" not in str(m) for m in sent)  # the safe cause only
    assert routines.tick(app, now + timedelta(seconds=60)) == []  # waiting
    assert len(calls) == 1
    waits = []
    for _ in range(10):  # each retry fails again and doubles the wait
        now = datetime.fromtimestamp(routines.state(vault)["b"]["retry"] + 1)
        routines.tick(app, now)
        s = routines.state(vault)["b"]
        waits.append(round(s["retry"] - now.timestamp()))
    assert waits[:4] == [600, 1200, 2400, 4800] and max(waits) == routines.BACKOFF_MAX_S
    now = datetime.fromtimestamp(routines.state(vault)["b"]["retry"] + 1)
    assert routines.tick(app, now) == ["b"]  # the 12th call succeeds
    assert routines.state(vault)["b"]["fails"] == 0 and routines.state(vault)["b"]["ok"] is True


def test_quiet_waits_for_silence_and_fires_once_per_silence(vault, app, sent):
    routines.save(vault, [rule("q", "quiet 10m")])
    t0 = at(24, "09:00")
    routines.tick(app, t0)
    assert (
        routines.tick(app, t0 + timedelta(minutes=30)) == []
    )  # no call at all: nothing to wait out
    mark_call(vault.root, t0 + timedelta(minutes=60))
    assert routines.tick(app, t0 + timedelta(minutes=65)) == []  # 5 quiet minutes
    assert routines.tick(app, t0 + timedelta(minutes=71)) == ["q"]
    assert routines.tick(app, t0 + timedelta(minutes=90)) == []  # the same silence
    mark_call(vault.root, t0 + timedelta(minutes=100))
    assert routines.tick(app, t0 + timedelta(minutes=115)) == ["q"]


def test_a_quiet_gate_holds_a_time_slot(vault, app):
    routines.save(vault, [rule("n", "daily 02:00", "notify", quiet=30)])
    routines.tick(app, at(24, "23:00"))
    mark_call(vault.root, at(25, "01:50"))
    assert routines.tick(app, at(25, "02:05")) == []  # 15 quiet minutes
    assert routines.tick(app, at(25, "02:21")) == ["n"]  # the slot waited for the silence
    assert routines.tick(app, at(25, "02:40")) == []


def test_before_fires_n_days_before_an_assessment_once(vault, app, sent):
    note(vault.root, "assessments/a-exam.md", "company: Uni\ndate: 2026-12-30\nkind: exam\n", "# a")
    routines.save(vault, [rule("b", "before a-exam 3d", template="deadline")])
    assert routines.tick(app, at(26, "09:00")) == []  # 4 days to go
    assert routines.tick(app, at(27, "09:00")) == ["b"]
    assert routines.tick(app, at(28, "09:00")) == []
    assert sent == ["A deadline is near. Open Keepfold to see it."]


def test_the_dry_run_writes_nothing(vault, app, sent):
    routines.save(vault, [rule(), rule("e", "every 1h")])
    routines.tick(app, at(24, "10:00"))
    before = tree(vault.root)
    rows = routines.dry_run(vault, at(24, "18:30"))
    assert [(r["id"], r["fires"]) for r in rows] == [("r", True), ("e", True)]
    res = CliRunner().invoke(cli_app, ["routines", "test", "--vault", str(vault.root)])
    assert res.exit_code == 0, res.output
    assert tree(vault.root) == before and sent == []  # no file changed, no action ran


def test_the_defaults_apply_with_no_file_and_not_for_business(vault, monkeypatch):
    ids = [r["id"] for r in routines.load(vault)]
    assert ids == ["weekly-review", "night", "backup", "heartbeat", "reminders"]
    assert not any("error" in r for r in routines.load(vault))
    monkeypatch.setattr(flags, "edition", lambda: "business")
    assert routines.load(vault) == []


def test_a_bad_rule_is_ignored_and_says_why(vault, app, sent):
    routines.save(
        vault,
        [
            rule("a", "hourly"),
            rule("b", action="shell"),
            rule("c", quiet=0),
            rule("d", template="x"),
            rule("e"),
            rule("e"),
        ],
    )
    got = {r["id"]: r.get("error") for r in routines.load(vault)}
    assert all(got[k] for k in "abcd") and "one of notify" in got["b"]
    assert [r.get("error") for r in routines.load(vault)][4:] == [None, "this id is used twice"]
    routines.tick(app, at(24, "17:00"))
    assert routines.tick(app, at(25, "18:01")) == ["e"]


def test_the_action_list_is_closed_and_hooks_register_once(vault, app, monkeypatch):
    monkeypatch.setattr(routines, "_hooks", {})
    monkeypatch.setattr(routines, "LABELS", dict(routines.LABELS))
    got = []
    routines.register_action("ping", lambda a, r: got.append(r["id"]) or {"n": 1}, "Ping")
    assert routines.actions() == (*routines.ACTIONS, "ping")
    assert routines.LABELS["ping"] == "Ping"
    for bad in ("ping", "notify", "bad name"):
        with pytest.raises(ValueError):
            routines.register_action(bad, lambda a, r: None, "x")
    routines.save(vault, [rule("p", "every 1h", "ping")])
    routines.tick(app, at(24, "10:00"))
    assert routines.tick(app, at(24, "11:01")) == ["p"] and got == ["p"]


def test_status_shows_the_last_run(vault, app, monkeypatch):
    monkeypatch.setattr(health, "PASSES", dict(health.PASSES))
    routines.save(vault, [rule("r", "every 1h")])
    routines.tick(app, at(24, "10:00"))
    routines.tick(app, at(24, "11:01"))
    row = next(p for p in health.view(vault.root)["passes"] if p["name"] == "routine_notify")
    assert row["last_ok"] and row["state"] == "ok" and row["counts"] == {"sent": 1}


def test_the_loop_stops_within_a_second_of_quit(vault, app, monkeypatch):
    monkeypatch.setattr(routines, "POLL_S", 60)
    th = threading.Thread(target=loops.routines, args=(app, print), name="keepfold-app-routines")
    th.start()
    time.sleep(0.1)
    app.stop.set()
    th.join(1.0)
    assert not th.is_alive()


def test_the_loop_ticks_each_poll_and_a_failure_does_not_end_it(vault, app, sent, monkeypatch):
    calls = []

    def tick(a):
        calls.append(1)
        raise RuntimeError("SECRET")

    monkeypatch.setattr(routines, "POLL_S", 0.01)
    monkeypatch.setattr(routines, "tick", tick)
    th = threading.Thread(target=loops.routines, args=(app, sent.append))
    th.start()
    time.sleep(0.2)
    app.stop.set()
    th.join(1.0)
    assert len(calls) >= 2 and any("routines failed" in str(m) for m in sent)
    assert not any("SECRET" in str(m) for m in sent)


def test_the_cli_sets_switches_and_lists(vault):
    def run(*args):
        res = CliRunner().invoke(cli_app, ["routines", *args, "--vault", str(vault.root)])
        return res.exit_code, res.output

    assert "weekly-review: on" in run("list")[1]
    assert run("off", "night")[0] == 0
    assert run("set", "lab", "--trigger", "daily 20:15", "--action", "notify")[0] == 0
    out = run("list")[1]
    assert "night: off" in out and "lab: on, daily 20:15 -> notify" in out
    assert [r["on"] for r in routines.load(vault) if r["id"] == "night"] == [False]
    assert run("set", "lab", "--trigger", "soon", "--action", "notify")[0] == 2
    assert run("set", "lab", "--trigger", "daily 20:15", "--action", "shell")[0] == 2
    assert run("on", "nope")[0] == 2  # all three: invalid_argument
    assert run("run", "lab")[0] == 0


def test_no_mcp_tool_sets_a_routine():
    from keepfold import mcp_text

    assert not [k for k in mcp_text.DESCRIPTIONS if "routine" in k]


def test_the_check_notifies_only_on_findings(vault, app, sent):
    assert routines.run_action(app, rule(action="check")) == {"due": 0}
    assert sent == []
    note(
        vault.root,
        "loops/l-due.md",
        "title: Lab\nloop_type: commitment\nstatus: open\ndue: 2020-01-01\n",
        "# l",
    )
    assert routines.run_action(app, rule(action="check")) == {"due": 1}
    assert sent == ["1 thing is due. Open Keepfold to see it."]


def test_the_week_sends_counts_only(vault, app, sent):
    out = routines.run_action(app, rule(action="week"))
    assert set(out) == {"sessions", "grades", "correct"}
    assert sent == [
        f"This week: {out['sessions']} sessions, {out['correct']} of {out['grades']} answers right."
    ]


def test_backup_import_and_night_skip_or_run_safely(vault, app, monkeypatch):
    from keepfold import backup
    from keepfold.night import passes

    monkeypatch.setattr(backup, "encrypted", lambda: False)
    assert routines.run_action(app, rule(action="backup")) == {"skipped": 1}
    done = []
    monkeypatch.setattr(backup, "encrypted", lambda: True)
    monkeypatch.setattr(backup, "backup", lambda root, reason: done.append(reason))
    assert routines.run_action(app, rule(action="backup")) == {"backups": 1} and done == ["auto"]
    assert routines.run_action(app, rule(action="import")) == {"skipped": 1}  # no watch_auto
    app.watch_auto = lambda: [{}, {}]
    assert routines.run_action(app, rule(action="import")) == {"folders": 2}
    monkeypatch.setattr(passes, "run_new", lambda a: done.append("night"))
    assert routines.run_action(app, rule(action="night")) == {"ran": 1} and done[-1] == "night"
