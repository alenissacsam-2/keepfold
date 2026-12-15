"""MIG: the vault format migrations (keepfold.migrations, D7 §2.1-2.5): each step's done(), the
engine's journal in the stamp's `applied`, a rerun after a kill at every step, the old-release
zips (tests/fixtures/vaults), the triggers and their source-checkout guard. Synthetic vaults
under a temp HOME only."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from harness.invariants import check
from typer.testing import CliRunner

from keepfold import backup, migrate, migrations, review, session, vault_format
from keepfold.cli import FORMAT_KEEP, TMP_IGNORE, app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

VAULTS = Path(__file__).parent / "fixtures" / "vaults"
IDS = [s.id for s in migrations.STEPS]
CLI = [sys.executable, "-I", "-c", "from keepfold.cli import app; app()"]


def unzip(tag: str, dest: Path) -> Path:
    with zipfile.ZipFile(VAULTS / f"{tag}.zip") as z:
        z.extractall(dest)
    if tag == "v0.6.1":  # the last .cortex layout: the Cortex move comes first
        assert migrate.vault(dest)["state"] == "done"
    return dest


@pytest.fixture
def old(tmp_path, monkeypatch):
    """The v0.7.0 zip unzipped: an unstamped vault with git, as 0.7.0 left it."""
    monkeypatch.setattr(migrate, "_SEEN", set())
    return unzip("v0.7.0", tmp_path / "vault")


def step(id_):
    return next(s for s in migrations.STEPS if s.id == id_)


def format_events(root):
    return [
        e["payload"]
        for e in EventLog(Vault(root)).iter_events("cli")
        if e["kind"] == "change" and e.get("payload", {}).get("note") == "format"
    ]


def stamp(root) -> dict:
    return json.loads((root / vault_format.STAMP).read_text(encoding="utf-8"))


def migrate_zips(root) -> list[Path]:
    return backup.zips(backup.folder(root), "migrate")


def snapshot(root: Path) -> dict:
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def migrated_ok(root) -> None:
    s = stamp(root)
    assert vault_format.applied_ids(s) == IDS and "migrating" not in s
    assert s["last_migrated_by"] and s["last_migrated_at"]
    st = vault_format.state(root)
    assert (st.status, st.pending) == ("current", ())


# ---- each step's done() ---------------------------------------------------------------------


def test_gitignore_step(old):
    v = Vault(old)
    (old / ".gitignore").write_text(".keepfold/*\n!.keepfold/config.yaml\n", encoding="utf-8")
    assert not step("0001-gitignore").done(v)
    step("0001-gitignore").run(v, print)
    lines = (old / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert lines[:3] == [".keepfold/*", "!.keepfold/config.yaml", FORMAT_KEEP]
    assert TMP_IGNORE in lines
    assert step("0001-gitignore").done(v)
    (old / ".gitignore").unlink()  # none at all: init's whole file
    assert not step("0001-gitignore").done(v)
    step("0001-gitignore").run(v, print)
    assert step("0001-gitignore").done(v)


def test_sweep_tmp_step(old):
    v = Vault(old)
    stale, fresh = old / "notes" / ".x.md.abc.tmp", old / ".keepfold" / ".y.json.def.tmp"
    for p in (stale, fresh):
        p.write_text("torn", encoding="utf-8")
    os.utime(stale, (time.time() - 7200, time.time() - 7200))
    assert not step("0002-sweep-tmp").done(v)
    step("0002-sweep-tmp").run(v, print)
    assert step("0002-sweep-tmp").done(v)
    assert not stale.exists() and fresh.exists()  # under an hour: a writer may own it


def test_browse_legacy_step(old):
    v = Vault(old)
    assert step("0003-browse-legacy").done(v)  # no browse folder at all
    p = old / ".keepfold" / "browse" / "verdicts.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"abc": "learning"}), encoding="utf-8")
    assert not step("0003-browse-legacy").done(v)
    step("0003-browse-legacy").run(v, print)
    assert step("0003-browse-legacy").done(v)
    assert not p.exists() and p.with_name("verdicts.json.migrated").is_file()


def test_retire_dashboard_step(old):
    v = Vault(old)
    assert step("0005-retire-dashboard").done(v)
    (old / migrations.DASHBOARD).write_text("<html>old</html>", encoding="utf-8")
    assert not step("0005-retire-dashboard").done(v)
    step("0005-retire-dashboard").run(v, print)
    assert step("0005-retire-dashboard").done(v)
    assert [
        p.read_text(encoding="utf-8")
        for p in (old / ".keepfold" / "backups").glob("dashboard-*.html")
    ] == ["<html>old</html>"]


def test_baselines_step_and_the_guard_falls_back_on_its_event(old):
    v = Vault(old)
    (old / review.GUARD_FILE).unlink()  # as a vault no prime ever touched
    assert not step(migrations.BASELINE_STEP).done(v)
    step(migrations.BASELINE_STEP).run(v, print)
    assert step(migrations.BASELINE_STEP).done(v)
    lines = json.loads((old / review.GUARD_FILE).read_text(encoding="utf-8"))["lines"]
    evs = list(EventLog(v).iter_events())
    assert review.logged_baseline(evs) == lines
    step(migrations.BASELINE_STEP).run(v, print)  # idempotent: no second event
    assert (
        sum(e.get("payload", {}).get("note") == "guard_baseline" for e in EventLog(v).iter_events())
        == 1
    )
    (old / review.GUARD_FILE).unlink()  # the file gone: the log's copy still guards
    ok = review.guard(v, evs)[0]
    assert ok is not None and all(set(lines[p]) <= ok[p] for p in lines)


def test_the_guard_fails_closed_after_step_0006(old):
    v = Vault(old)
    (old / review.GUARD_FILE).unlink()
    assert review.guard(v, [])[0] is None  # not migrated: no baseline, nothing withheld
    (old / vault_format.STAMP).write_text(
        json.dumps({"format": 1, "applied": [{"id": migrations.BASELINE_STEP}]}), encoding="utf-8"
    )
    assert review.guard(v, [])[0] == {p: set() for p in review.GUARDED}


@pytest.mark.skipif(session.git_exe() is None, reason="needs git")
def test_git_fsync_step(old):
    v = Vault(old)
    session._git(old, "config", "--unset", "core.fsync")
    assert not step("0007-git-fsync").done(v)
    step("0007-git-fsync").run(v, print)
    assert step("0007-git-fsync").done(v)
    assert session._git(old, "config", "core.fsync").stdout.strip() == "committed"
    shutil.rmtree(old / ".git")
    assert step("0007-git-fsync").done(v)  # no repo: nothing to set


# ---- the engine -------------------------------------------------------------------------------


@pytest.mark.parametrize("tag", ["v0.6.1", "v0.7.0"])
def test_old_zips_migrate_and_replay_the_same(tag, tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "_dev", False)  # Vault() may finish a Cortex move
    monkeypatch.setattr(migrate, "_SEEN", set())
    plain, root = unzip(tag, tmp_path / "plain"), unzip(tag, tmp_path / "vault")
    session._git(root, "config", "user.email", "keepfold@localhost")
    session._git(root, "config", "user.name", "Keepfold")
    assert [s.id for s in migrations.plan(root)] == IDS
    st = migrations.ensure(Vault(root))
    assert (st.status, st.pending) == ("current", ())
    migrated_ok(root)
    assert len(migrate_zips(root)) == 1
    assert [len(e["applied"]) for e in format_events(root)] == [0, len(IDS)]  # A5's, then ours
    if session.git_exe():
        log = session._git(root, "log", "--format=%s").stdout.splitlines()
        assert log[0] == "keepfold: format 1"
        assert vault_format.STAMP in session._git(root, "ls-files").stdout.splitlines()
    before = snapshot(root)
    assert migrations.ensure(Vault(root)) == st  # current: nothing written, no new backup
    assert snapshot(root) == before and len(migrate_zips(root)) == 1
    replays = [CliRunner().invoke(app, ["replay", "--vault", str(r)]) for r in (plain, root)]
    assert all(r.exit_code == 0 for r in replays), [r.output for r in replays]
    assert replays[0].output == replays[1].output and "Learning: 1" in replays[1].output
    assert check(root) == []


def test_a_failed_step_is_recorded_by_class_and_retried(old, monkeypatch):
    def boom(v, say):
        raise ValueError("C:/Users/someone/private path")

    real = migrations.STEPS
    monkeypatch.setattr(
        migrations,
        "STEPS",
        tuple(
            migrations.Step(s.id, s.title, lambda v: False, boom)
            if s.id == "0005-retire-dashboard"
            else s
            for s in real
        ),
    )
    st = migrations.ensure(Vault(old))
    assert st.status == "current" and st.pending == (
        "0005-retire-dashboard",
        "0006-baselines",
        "0007-git-fsync",
    )
    m = stamp(old)["migrating"]
    assert m["failed"]["step"] == "0005-retire-dashboard" and m["failed"]["error"] == "ValueError"
    assert "pid" not in m and "private" not in json.dumps(stamp(old))
    Vault(old).create_note("note", "still-writable", {"title": "Still"}, "body")
    monkeypatch.setattr(migrations, "STEPS", real)
    migrations.ensure(Vault(old))
    migrated_ok(old)
    assert [z.name for z in migrate_zips(old)] == [m["backup"]]  # the first run's backup, reused


def test_other_threads_and_processes_see_upgrading(old, monkeypatch):
    go, inside = threading.Event(), threading.Event()

    real = step("0001-gitignore")

    def wait(v, say):
        inside.set()
        assert go.wait(30)
        real.run(v, say)

    monkeypatch.setattr(
        migrations,
        "STEPS",
        tuple(
            migrations.Step(s.id, s.title, s.done, wait) if s is real else s
            for s in migrations.STEPS
        ),
    )
    (old / ".gitignore").write_text(".keepfold/*\n", encoding="utf-8")
    t = threading.Thread(target=migrations.ensure, args=(Vault(old),), kwargs={"say": print})
    t.start()
    try:
        assert inside.wait(30)
        assert vault_format.state(old).status == "upgrading"
        with pytest.raises(VaultError) as e:  # another Vault (an MCP server's) answers at once
            Vault(old).create_note("note", "during", {"title": "During"}, "body")
        assert e.value.code == "vault_upgrading"
        assert migrations.ensure(Vault(old)).status == "upgrading"  # a second run touches nothing
    finally:
        go.set()
        t.join(30)
    migrated_ok(old)
    Vault(old).create_note("note", "after", {"title": "After"}, "body")


def test_a_dead_holders_marker_is_not_upgrading(old):
    (old / vault_format.STAMP).write_text(
        json.dumps(
            {
                "format": 1,
                "applied": [],
                "migrating": {
                    "pid": 2**22 + 7,
                    "host": __import__("socket").gethostname(),
                    "born": 1.0,
                },
            }
        ),
        encoding="utf-8",
    )
    (old / ".keepfold" / "lock").write_text(f"{2**22 + 7} 1.000000 elsewhere 1")
    assert vault_format.state(old).status == "current"


def test_a_crashed_run_resumes_in_process(old, monkeypatch):
    """The journal: a run stopped after step 2 (its marker's pid gone) resumes at step 3."""
    monkeypatch.setattr(
        migrations, "_crash", lambda k: (_ for _ in ()).throw(SystemExit(86)) if k == 2 else None
    )
    with pytest.raises(SystemExit):
        migrations.ensure(Vault(old))
    s = stamp(old)
    assert vault_format.applied_ids(s) == IDS[:2] and s["migrating"]["pid"] == os.getpid()
    monkeypatch.setattr(migrations, "_crash", lambda k: None)
    migrations.ensure(Vault(old))
    migrated_ok(old)
    assert len(migrate_zips(old)) == 1


@pytest.mark.slow  # two keepfold processes and two replays per k
@pytest.mark.gate("G18")
@pytest.mark.parametrize("k", range(len(IDS) + 1))
def test_a_kill_after_every_step_then_a_rerun_finishes(old, k):
    """G18 crash consistency: KEEPFOLD_MIGRATE_CRASH_AFTER=k kills `keepfold migrate` right
    after step k is journaled (0: after the backup); the rerun finishes, the vault is sound."""
    env = {n: x for n, x in os.environ.items() if not n.upper().startswith("KEEPFOLD_")}

    def run(**extra):
        return subprocess.run(
            [*CLI, "migrate", "--vault", str(old)],
            env={**env, **extra},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )

    p = run(**{migrations.CRASH_ENV: str(k)})
    assert p.returncode == 86 and f"CRASHPOINT {migrations.CRASH_ENV}={k}" in p.stderr, p.stderr
    assert vault_format.applied_ids(stamp(old)) == IDS[:k]
    assert vault_format.state(old).status == "current"  # a dead run's marker blocks nothing
    p = run()
    assert p.returncode == 0, p.stdout + p.stderr
    migrated_ok(old)
    assert len(migrate_zips(old)) == 1
    assert sum(bool(e["applied"]) for e in format_events(old)) == 1
    assert check(old) == []


# ---- triggers, the source-checkout guard, --dry-run --------------------------------------------


@pytest.fixture
def stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)


def test_automatic_triggers_skip_a_source_checkout(old, stamping):
    from keepfold.mcp_server import _stamp

    assert migrate.source_checkout()
    r = CliRunner().invoke(app, ["replay", "--vault", str(old)])
    assert r.exit_code == 0, r.output
    assert not (old / vault_format.STAMP).exists() and not migrate_zips(old)
    _stamp(Vault(old))  # the server: A5's stamp only
    assert vault_format.applied_ids(stamp(old)) == [] and not migrate_zips(old)


def test_automatic_triggers_run_when_installed(old, tmp_path, stamping, monkeypatch):
    from keepfold.mcp_server import _stamp

    monkeypatch.setattr(migrate, "_dev", False)
    r = CliRunner().invoke(app, ["replay", "--vault", str(old)])
    assert r.exit_code == 0, r.output
    assert "Upgrading the notes" in r.output and "Learning: 1" in r.output
    migrated_ok(old)
    other = unzip("v0.7.0", tmp_path / "other")
    _stamp(Vault(other))
    migrated_ok(other)
    hooked = unzip("v0.7.0", tmp_path / "hooked")  # the hooks' sweep never migrates
    assert CliRunner().invoke(app, ["session", "sweep", "--vault", str(hooked)]).exit_code == 0
    assert not (hooked / vault_format.STAMP).exists()


def test_explicit_migrate_runs_in_a_source_checkout(old):
    assert migrate.source_checkout()
    r = CliRunner().invoke(app, ["migrate", "--vault", str(old)])
    assert r.exit_code == 0, r.output
    assert "Vault format up to date." in r.output
    migrated_ok(old)
    r = CliRunner().invoke(app, ["migrate", "--json", "--vault", str(old)])
    assert json.loads(r.stdout)["vaults"][0]["format"] == {
        "state": "current",
        "detail": "Vault format 1.",
        "pending": [],
    }


def test_dry_run_writes_nothing(old, home):
    before = snapshot(old)
    r = CliRunner().invoke(app, ["migrate", "--dry-run", "--vault", str(old)])
    assert r.exit_code == 0, r.output
    assert f"would run {', '.join(IDS)}" in r.output
    r = CliRunner().invoke(app, ["migrate", "--dry-run", "--json", "--vault", str(old)])
    assert json.loads(r.stdout)["vaults"][0]["steps"] == IDS
    assert snapshot(old) == before and not (home / ".keepfold" / "backups").exists()


def test_prime_no_longer_takes_the_baseline(old):
    from conftest import run

    (old / review.GUARD_FILE).unlink()

    async def body(call):
        await call("keepfold_prime", {"prompt": "hello"})

    run(old, body)
    assert not (old / review.GUARD_FILE).exists()


def test_the_app_runs_the_upgrade_as_its_first_job_only_when_needed(old, stamping, monkeypatch):
    """MIGa: the app's start (server.start_migrations) runs ensure as a job, once, when steps are
    left; a current vault starts no job; a source checkout only stamps."""
    from types import SimpleNamespace

    from keepfold.app import server

    def fake_app(root):
        return SimpleNamespace(root=root, jobs=server.Jobs(), _vault=lambda: Vault(root))

    dev = fake_app(old)
    assert server.start_migrations(dev) is None and dev.jobs.cur is None  # a source checkout
    assert vault_format.applied_ids(stamp(old)) == [] and not migrate_zips(old)
    monkeypatch.setattr(migrate, "_dev", False)
    a = fake_app(old)
    assert server.start_migrations(a)["job"] == "Upgrading the notes"
    for _ in range(600):
        if not a.jobs.running():
            break
        time.sleep(0.05)
    assert a.jobs.cur.error is None and a.jobs.cur.result == {"ok": True}
    migrated_ok(old)
    again = fake_app(old)
    assert server.start_migrations(again) is None and again.jobs.cur is None
