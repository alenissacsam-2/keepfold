"""Shared fixtures and helpers. Plain helpers (`git`, `events`, `run`, `note`, `tiers`,
`FakeEmbed`) are imported with `from conftest import ...`; a file whose tests all need the
isolated `home` sets `pytestmark = pytest.mark.usefixtures("home")`."""

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import numpy as np
import pytest
from hypothesis import settings

# property tests check results, not speed (the perf marks time things): Hypothesis's 200 ms
# per-example deadline failed a stopword-phrase test on a box at 99 % CPU
settings.register_profile("keepfold", deadline=None)
settings.load_profile("keepfold")

# typer forces colour (ANSI codes inside --help text) under these, GitHub Actions sets the first;
# tests read plain help, as a terminal user does. Before any test module imports typer
for _name in ("GITHUB_ACTIONS", "FORCE_COLOR", "PY_COLORS"):
    os.environ.pop(_name, None)

# the brain is on by default (K1); tests serve in-process unless they ask for the brain
# (test_mcp_brain.py, test_mcp_failover.py and brain_transport.py clear this)
os.environ["KEEPFOLD_NO_BRAIN"] = "1"

# a test run over SSH must not trip the remote guard (keepfold.remote_guard); its tests set these
for _name in ("SSH_CONNECTION", "SSH_CLIENT"):
    os.environ.pop(_name, None)

# newer git starts maintenance in the background after a commit, which creates and removes
# .git/objects/maintenance.lock while a test copies or snapshots a vault; off for the whole
# session, in the env so the git every subprocess runs sees it too
_n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
for _i, (_key, _value) in enumerate((("maintenance.auto", "false"), ("gc.auto", "0")), _n):
    os.environ[f"GIT_CONFIG_KEY_{_i}"], os.environ[f"GIT_CONFIG_VALUE_{_i}"] = _key, _value
os.environ["GIT_CONFIG_COUNT"] = str(_n + 2)

# the expected days assume a zone at or east of UTC (a day rolls over at 04:00 local): pin UTC,
# as CI runs, so a machine in the Americas gets the same days (issue 2: a Mac in Los Angeles
# failed 11 date tests). Subprocesses inherit TZ; this process reads it again here


def set_zone(name: str) -> None:
    """Make `name` (a POSIX TZ string) the zone of this process and of its subprocesses."""
    os.environ["TZ"] = name
    if hasattr(time, "tzset"):
        time.tzset()
    else:  # Windows: the C runtime reads TZ again here
        ctypes.cdll.ucrtbase._tzset()


set_zone("UTC0")


# the time-zone matrix (tests/test_time_zones.py): a POSIX TZ string each. The C runtime on
# Windows applies only a fixed offset or the US rules, so the Auckland rule is a Linux/Mac case
ZONES = {
    "UTC": "UTC0",
    "IST": "IST-5:30",
    "PST": "PST8PDT",
    "Auckland": "NZST-12NZDT,M9.5.0/2,M4.1.0/3",
}


# the offset (hours) each zone has on 2026-12-26 12:00 UTC, to tell a zone that took from one
# the OS ignored
PROBE = {"UTC": 0, "IST": 5.5, "PST": -8, "Auckland": 13}


def use_zone(name: str) -> None:
    """Set the zone `name` of ZONES, or skip the test when this OS cannot apply it."""
    set_zone(ZONES[name])
    got = datetime(2026, 12, 26, 12, tzinfo=UTC).astimezone().utcoffset()
    if got != timedelta(hours=PROBE[name]):
        set_zone("UTC0")
        pytest.skip(f"this OS cannot apply {ZONES[name]} (offset {got})")


@pytest.fixture(params=ZONES)
def zone(request):
    """The suite's zone is UTC; this runs the test in each zone of ZONES and puts UTC back."""
    use_zone(request.param)
    yield request.param
    set_zone("UTC0")


def process_state() -> dict:
    """Process-wide state a test must hand back: the clock functions (memlife's wallclock shim
    swaps them), the zone, the pinned config, a rebuild's shared view and `events.local_day`."""
    import datetime as dt

    from keepfold import events, levels, taint

    return {
        "time.time": time.time,
        "datetime.datetime": dt.datetime,
        "datetime.date": dt.date,
        "TZ": os.environ.get("TZ"),
        "taint pinned config": taint._PINNED.get(),
        "levels.sharing() block": levels.shared(),
        "events.local_day": events.local_day,
    }


def restore_process_state(before: dict) -> None:
    """Put `process_state()`'s values back."""
    import datetime as dt

    from keepfold import events, taint
    from keepfold.levels import items

    time.time = before["time.time"]
    dt.datetime, dt.date = before["datetime.datetime"], before["datetime.date"]
    events.local_day = before["events.local_day"]
    set_zone(before["TZ"] or "UTC0")
    items._share.set(before["levels.sharing() block"])
    taint._PINNED.set(before["taint pinned config"])


@pytest.fixture(autouse=True)
def _aa_no_leaked_process_state(request):
    """Fails the test that leaves the clock, zone, pinned config, shared view or `local_day`
    changed, and puts them back: an xdist worker runs many tests in one process, and a leak
    would otherwise fail some later test (test_planner's failed-assessment boost, 28 Dec).
    pytest sets up a conftest's autouse fixtures in name order, so the `_aa` prefix puts this
    one before `_keep_model_settings` and the others that create `monkeypatch`: it is then torn
    down after `monkeypatch` undoes the test's patches (CI 52399482525: 179 false failures)."""
    before = process_state()
    yield
    now = process_state()
    if bad := [k for k in now if now[k] is not before[k] and now[k] != before[k]]:
        restore_process_state(before)
        pytest.fail(f"{request.node.nodeid} left process state changed: {', '.join(bad)}")


FIXTURES = Path(__file__).parent / "fixtures"
CONTRACT = "# Teaching contract\n\n- Ask before you teach.\n- Keep **answers** short — ✓\n"


def shard_of(nodeid: str, total: int) -> int:
    """1-based shard of a test: a stable hash of its FILE (loadgroup groups stay together)."""
    return zlib.crc32(nodeid.split("::")[0].encode()) % total + 1


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Timing benchmarks need the machine to themselves: under `-n` the other workers load every
    core and the bounds fail, so they skip there and run serially with `-m perf`.

    `--dist loadgroup` must put every `xdist_group("browser")` test on one worker. xdist 3.8 does it
    by writing `item._nodeid`, which pytest 9.2 no longer reads (`nodeid` comes from `item._id`), so
    the group was spread over every worker and four WebGL Chromes loaded the runner at once: the
    brain tests ran past their 120 s watchdog one after the other (CI run 49104426738, Windows).
    Here the suffix xdist meant to add is written where pytest 9.2 reads it."""
    spec = config.getoption("shard")
    if spec:  # `--shard=I/N` (CI splits the suite over N jobs); unset keeps every test
        i, n = (int(x) for x in spec.split("/"))
        keep, drop = [], []  # one pass: `it not in keep` was quadratic over ~21k tests
        for it in items:
            (keep if shard_of(it.nodeid, n) == i else drop).append(it)
        config.hook.pytest_deselected(items=drop)
        items[:] = keep
    if os.environ.get("PYTEST_XDIST_WORKER"):
        skip = pytest.mark.skip(reason="timing benchmark: run alone with uv run pytest -m perf")
        for item in items:
            if "perf" in item.keywords:
                item.add_marker(skip)
    try:
        from _pytest.nodeid import NodeId
    except ImportError:  # an older pytest: xdist's own suffix works
        return
    if getattr(config.option, "loadgroup", False):
        for item in items:
            marks = item.iter_markers("xdist_group")
            names = {str(m.args[0] if m.args else m.kwargs.get("name", "default")) for m in marks}
            suffix = "@" + "_".join(sorted(names))
            if names and not item.nodeid.endswith(suffix):
                item._id = NodeId.parse(item.nodeid + suffix)


# `server.start`'s loops end with `finish` (they wait on `app.stop`); every other `keepfold-app-*`
# thread is a job (`Jobs.start`: an import, a backup, a pass over the vault) that runs to its end
JOB_FREE = (
    "keepfold-app-watch",
    "keepfold-app-auto-import",
    "keepfold-app-chat-import",
    "keepfold-app-routines",
    "keepfold-app-bot",
    "keepfold-app-updates",
    "keepfold-app-warm-home",
    "keepfold-app-warm-status",
    "keepfold-app-warm-routes",
    "keepfold-app-http",
)
# the brain's threads after a prime answer (prefetch, the embedder warm-up): each one ends
AFTER_ANSWER = ("keepfold-prefetch", "keepfold-brain-warm")


def end_app_jobs(wait_s: float = 5.0) -> None:
    """Wait for the app's job threads, and the brain's after-answer threads, to end. A test that
    starts one (a chat import through `app.chat_import_auto()`) and returns leaves it reading the
    vault's events and keys while the next tests of its xdist worker run: it called the next
    test's patched credential store (test_credstore saw a read before its key file was there),
    and a prefetch on another test's vault called the next test's patched `semantic.embedder_at`
    (test_always_tier on CI)."""
    end = time.monotonic() + wait_s
    for t in threading.enumerate():
        if (
            t.name.startswith("keepfold-app-") and t.name not in JOB_FREE or t.name in AFTER_ANSWER
        ) and t.is_alive():
            t.join(max(0.0, end - time.monotonic()))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """After the test body, before its fixtures go: the job it started ends in its `home`."""
    try:
        return (yield)
    finally:
        end_app_jobs()
        _clear_prefetch()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """After the fixtures go, again: a brain's loop sends its answer before it schedules the
    prefetch (`brain_host.prime_op`), so a test can end before that thread exists. Its fixture's
    `close()` joins the loop, so by now every prefetch it scheduled is started, and it ends here
    (on macOS CI one called the next test's patched `semantic.embedder_at`)."""
    try:
        return (yield)
    finally:
        end_app_jobs()
        _clear_prefetch()


def _clear_prefetch() -> None:
    pf = sys.modules.get("keepfold.prefetch")
    if pf is not None:  # a core the prefetch built on this test's vault must not outlive it
        pf.clear()


def pytest_addoption(parser):
    g = parser.getgroup("keepfold gates")
    g.addoption(
        "--shard", metavar="I/N", default="", help="run only shard I of N, split by test file"
    )
    g.addoption(
        "--gate-report",
        metavar="PATH",
        default=None,
        help="write {gate: {passed, failed, skipped, tests}} for every gate-marked test",
    )
    g.addoption(
        "--gate-must",
        metavar="G1,G2",
        default="",
        help="exit non-zero when a named gate has no test, a skip or a failure",
    )


class GateRecorder:
    """Registered only when --gate-report or --gate-must is given, so a plain run is unchanged.
    The gate ids ride on each report's user_properties, which xdist carries to the controller."""

    def __init__(self, config):
        self.config = config
        self.path = config.getoption("gate_report")
        self.must = [g.strip() for g in config.getoption("gate_must").split(",") if g.strip()]
        self.seen: dict[str, dict[str, str]] = {}  # gate -> {nodeid: passed|failed|skipped}

    def pytest_collection_modifyitems(self, items):
        for item in items:
            for m in item.iter_markers("gate"):
                item.user_properties.extend(("gate", str(a)) for a in m.args)

    def pytest_runtest_logreport(self, report):
        outcome = (
            "failed"
            if report.failed
            else "skipped"
            if report.skipped
            else ("passed" if report.when == "call" else None)
        )
        for key, gate in report.user_properties:
            if key == "gate" and outcome:
                tests = self.seen.setdefault(gate, {})
                rank = ("passed", "skipped", "failed")
                if tests.get(report.nodeid) is None or rank.index(outcome) > rank.index(
                    tests[report.nodeid]
                ):
                    tests[report.nodeid] = outcome

    def problems(self) -> list[str]:
        out = []
        for g in self.must:
            got = self.seen.get(g, {})
            bad = {n: o for n, o in got.items() if o != "passed"}
            if not got:
                out.append(f"gate {g}: no test ran")
            out += [f"gate {g}: {o} {n}" for n, o in bad.items()]
        return out

    def _controller(self):
        return not hasattr(self.config, "workerinput")

    def pytest_sessionfinish(self, session):
        if self._controller() and self.problems() and session.exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter):
        if not self._controller():
            return
        if self.path:
            report = {
                g: {
                    "passed": list(t.values()).count("passed"),
                    "failed": list(t.values()).count("failed"),
                    "skipped": list(t.values()).count("skipped"),
                    "tests": t,
                }
                for g, t in sorted(self.seen.items())
            }
            Path(self.path).write_text(json.dumps(report, indent=2), encoding="utf-8")
        for line in self.problems():
            terminalreporter.write_line(f"GATE MUST FAILED: {line}", red=True)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "gate(id): proves release gate `id` (--gate-report, --gate-must in tests/conftest.py)",
    )
    if config.getoption("gate_report") or config.getoption("gate_must"):
        config.pluginmanager.register(GateRecorder(config), "keepfold-gates")


@pytest.fixture(autouse=True, scope="session")
def _real_config_unwritten():
    """A module or session fixture runs before the function-scoped _no_real_home below, so a
    taint.write_config there would rewrite the real ~/.keepfold/config.yaml (a demo vault once
    became the installed app's vault that way). Such a write fails the test instead."""
    from keepfold import kfhome, taint

    real = kfhome.home().resolve()  # ~/.keepfold, or the KEEPFOLD_HOME this session started with
    write = taint.write_config

    def guarded(data):
        if taint._config_path().parent.resolve() == real:
            raise RuntimeError(f"a test wrote the real {real}: patch Path.home first")
        return write(data)

    mp = pytest.MonkeyPatch()
    mp.setattr(taint, "write_config", guarded)
    yield real
    mp.undo()


@pytest.fixture(autouse=True)
def _no_real_home(tmp_path_factory, monkeypatch):
    """Tests never read or write the real ~/.keepfold (the vault pointer every chat reads),
    ~/.claude or the Claude desktop configs. Per-file `home` fixtures override this with their
    own folder; this one uses a separate temp dir so it never collides with tmp_path."""
    h = tmp_path_factory.mktemp("home")
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    for var in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):  # clients.py, doctor.py
        monkeypatch.setenv(var, str(h / var))
    # the other coding agents' homes (chats.codex_files...) follow Path.home() too
    for var in (
        "KEEPFOLD_VAULT",
        "KEEPFOLD_HOME",  # a test that wants a sandbox home sets it itself
        "CLAUDE_PROJECT_DIR",
        "CODEX_HOME",
        "GEMINI_CLI_HOME",
        "COPILOT_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    # git reads ~/.gitconfig from HOME; commits still need an identity
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "Test")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "test@example.invalid")
    return h


@pytest.fixture(autouse=True)
def _keep_model_settings(monkeypatch):
    """`keepfold model build` sets semantic.ARENA for its own process; in a test run that
    would reach every later test in the worker. Each test starts from, and restores, the default."""
    from keepfold import semantic

    monkeypatch.setattr(semantic, "ARENA", semantic.ARENA)


@pytest.fixture(autouse=True)
def _release_index_stores(tmp_path):
    """An index store a test opened starts a check thread that opens its file 60 s later, and
    the store stays in the process registry: that open would land inside whichever test runs
    then on this xdist worker (test_localstate's handle checks). Release this test's stores."""
    yield
    from keepfold.index_store import registry

    registry.release_root(tmp_path)


@pytest.fixture(autouse=True)
def _no_real_truststore(monkeypatch):
    """`keepfold model download` injects the OS certificate store into ssl for its process
    (cli._download_setup): in a test worker that would replace ssl.SSLContext for every later
    test (test_webfetch's TLS fake then misses). The import fails here; a test that wants a
    truststore sets its own fake (tests/test_download_net.py)."""
    monkeypatch.setitem(sys.modules, "truststore", None)


@pytest.fixture(autouse=True)
def _launch_has_tty(monkeypatch):
    """pytest's captured stderr is no terminal: off Windows `launch._log_to` would then send a
    test's output, and sys.stdout for the rest of the run, to the log file."""
    monkeypatch.setattr("keepfold.app.launch._tty", lambda: True)


@pytest.fixture(autouse=True)
def _cli_prompts_have_a_terminal(monkeypatch):
    """`common.ask` and `common.prompt` exit 2 when stdin is no terminal, and CliRunner's input is
    none. A test that feeds a prompt through `input=` works as at a terminal;
    tests/test_cli_prompts.py overrides this to check the exit."""
    monkeypatch.setattr("keepfold.cli.common.is_terminal", lambda: True)


@pytest.fixture(autouse=True)
def _own_temp_folder(tmp_path_factory, monkeypatch):
    """The 'system temp folder' is a separate empty dir, so the vaults tests keep in tmp_path
    are not 'in a temporary folder' (the warning in status/_init); a test that wants one
    monkeypatches tempfile.gettempdir itself."""
    import tempfile

    t = tmp_path_factory.mktemp("systemp")
    monkeypatch.setattr(tempfile, "tempdir", str(t))  # what gettempdir() returns once set


@pytest.fixture(autouse=True)
def _no_real_installs(tmp_path_factory, monkeypatch):
    """Tests find git only on PATH (never in the real Program Files or the registry's PATH),
    and never the real LM Studio `lms` on PATH (a test must not run it)."""
    from keepfold import session

    monkeypatch.setenv("ProgramFiles", str(tmp_path_factory.mktemp("programfiles")))
    monkeypatch.setattr(session, "_registry_path", lambda: "")
    monkeypatch.setattr(session, "extra_path", lambda: "")  # never real Homebrew, ~/.local/bin
    from keepfold import clients

    monkeypatch.setattr(clients, "_registry_install", lambda: None)  # never the real install
    real = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda cmd, *a, **k: None if cmd == "lms" else real(cmd, *a, **k)
    )


@pytest.fixture(autouse=True)
def _no_real_run_key(monkeypatch):
    """Tests never read or write the real HKCU Run key (Start at login, Start with Windows): an
    in-memory dict of value name -> command instead. Returns the dict."""
    from keepfold.app import status

    run: dict = {}
    monkeypatch.setattr(status, "run_get", lambda name=status.LOGIN_TASK: run.get(name))
    monkeypatch.setattr(
        status, "run_set", lambda v, name=status.LOGIN_TASK: run.__setitem__(name, v)
    )
    monkeypatch.setattr(status, "run_delete", lambda name=status.LOGIN_TASK: run.pop(name, None))
    return run


class FakeUser32:
    """The user32 calls quick capture's hotkey thread makes (keepfold.app.desktop.Hotkey): a
    message queue per process, `held` combinations another app holds, and every call
    recorded in `calls`. `press()` is a WM_HOTKEY."""

    def __init__(self, held=()):
        import queue

        self.q, self.held, self.calls, self.registered = queue.Queue(), set(held), [], set()

    def PeekMessageW(self, *a):  # noqa: N802
        return 0

    def RegisterHotKey(self, hwnd, id, mods, vk):  # noqa: N802, A002
        self.calls.append(("register", mods, vk))
        if (mods, vk) in self.held:
            return 0
        self.registered.add(id)
        return 1

    def UnregisterHotKey(self, hwnd, id):  # noqa: N802, A002
        self.calls.append(("unregister",))
        self.registered.discard(id)
        return 1

    def GetMessageW(self, pmsg, hwnd, lo, hi):  # noqa: N802
        m = self.q.get()
        pmsg._obj.message = m
        return 0 if m == 0x12 else 1  # WM_QUIT

    def PostThreadMessageW(self, tid, m, w, lp):  # noqa: N802
        self.q.put(m)
        return 1

    def press(self):
        self.q.put(0x312)  # WM_HOTKEY


@pytest.fixture(autouse=True)
def _no_real_hotkey(monkeypatch):
    """Tests never register a real global hotkey: the desktop app's hotkey thread gets a
    FakeUser32. Returns it."""
    from keepfold.app import desktop

    fake = FakeUser32()
    monkeypatch.setattr(desktop, "_user32", lambda: fake)
    return fake


class FakeCarbon:
    """The Carbon calls the Mac hotkey makes (keepfold.app.desktop.MacHotkey), in `calls`;
    `held` (modifiers, key code) pairs another app holds; `press()` runs the installed handler."""

    def __init__(self):
        self.calls, self.held, self.handler, self.registered = [], set(), None, set()

    def GetApplicationEventTarget(self):  # noqa: N802
        self.calls.append(("target",))
        return 7

    def InstallEventHandler(self, target, proc, n, spec, data, out):  # noqa: N802
        s = spec._obj
        self.calls.append(("install", target, n, s.eventClass, s.eventKind))
        self.handler = proc
        return 0

    def RegisterEventHotKey(self, code, mods, hkid, target, opts, out):  # noqa: N802
        self.calls.append(("register", mods, code, target))
        if (mods, code) in self.held:
            return -9878  # eventHotKeyExistsErr
        out._obj.value = 100 + code
        self.registered.add(out._obj.value)
        return 0

    def UnregisterEventHotKey(self, ref):  # noqa: N802
        self.calls.append(("unregister",))
        self.registered.discard(ref.value)
        return 0

    def press(self):
        return self.handler(None, None, None)


@pytest.fixture(autouse=True)
def _no_real_carbon(monkeypatch):
    """Tests never register a real Mac hotkey nor write a real GNOME keybinding: a FakeCarbon,
    main-thread hops run at once, and no GNOME session. Returns the FakeCarbon."""
    from keepfold.app import desktop

    fake = FakeCarbon()
    monkeypatch.setattr(desktop, "_carbon", lambda: fake)
    monkeypatch.setattr(desktop, "_on_main", lambda fn: fn())
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    return fake


@pytest.fixture(autouse=True)
def _no_real_windows_hello(monkeypatch):
    """Tests never show a real Windows Hello prompt: the Private switch's tests mock it."""
    from keepfold.app import hello

    def refuse(*a, **k):
        raise AssertionError("a test reached the real Windows Hello prompt")

    monkeypatch.setattr(hello, "verify", refuse)


@pytest.fixture(autouse=True)
def _no_real_chat_export(tmp_path_factory, monkeypatch):
    """Tests never see the user's imported chat exports or Claude Code transcripts."""
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(tmp_path_factory.mktemp("chat-export")))
    monkeypatch.setenv("KEEPFOLD_CHATS_DIR", str(tmp_path_factory.mktemp("claude-projects")))
    monkeypatch.setenv("KEEPFOLD_DOWNLOADS_DIR", str(tmp_path_factory.mktemp("downloads")))


@pytest.fixture(autouse=True)
def _status_probes_fresh(monkeypatch):
    """Status's kept probes are asked every time in tests (a test changes a fake runner and
    reads Status again); test_app's cache test puts `status.kept` back. No warm-up thread at
    `start` either: one that outlived its test could run the real probes."""
    from keepfold.app import server, status

    monkeypatch.setattr(status, "kept", lambda key, fn, **kw: fn())
    monkeypatch.setattr(server, "WARM_STATUS", False)
    # nor a fact-harvest piggyback after a Chat turn (test_fact_harvest.py turns it on)
    monkeypatch.setattr(server, "PIGGYBACK", False)
    # the Claude Code row: never a real `keepfold --version` (the venv's keepfold is on PATH) or
    # the real system PATH; tests/test_status_copies.py sets its own
    from keepfold import update
    from keepfold.app import winpath

    monkeypatch.setattr(status, "keepfold_version", lambda exe: update.current())
    # the disk row: never the real BitLocker/LUKS probe (seconds); tests/test_disk_warning.py
    # sets its own answer
    from keepfold import fde

    monkeypatch.setattr(fde, "cached", lambda path, **kw: fde.Status("on", "faked", "faked"))
    monkeypatch.setattr(winpath, "in_system", lambda folder: False)


@pytest.fixture(autouse=True)
def _log_rows_land(monkeypatch):
    """A test's queued X-ray and recall-log rows (keepfold.logwriter) are written before its
    patches are undone and its temp folder can go; tests that read those files directly call
    logwriter.flush() first. A reader waits up to 30 s here, not the app's 2: a loaded test
    machine can take longer than 2 s to write a row, and the test would read it stale. Exit
    waits as long: a stalled CI runner (CI, 25 Dec: frozen for over ten seconds) must not make a
    test that waits on its own rows see "not written at exit"; a hang guard, not a contract."""
    from keepfold import logwriter

    monkeypatch.setattr(logwriter, "FLUSH_S", 30.0)
    monkeypatch.setattr(logwriter, "EXIT_S", 120.0)
    yield
    logwriter.flush()


@pytest.fixture(autouse=True)
def _no_auto_stamp(monkeypatch):
    """`keepfold init` and the app write no format stamp in tests, so a vault holds only the
    files a test expects; tests/test_vault_format.py turns it on."""
    from keepfold import vault_format

    monkeypatch.setattr(vault_format, "AUTO_STAMP", False)


@pytest.fixture(autouse=True)
def _relayed_cutoff_later(monkeypatch):
    """Tests write relayed yeses on the real clock; keep them act-grade whatever the date.
    Tests of the cutoff (claims.late_relay) set claims.RELAYED_FROM themselves."""
    from keepfold import claims

    monkeypatch.setattr(claims, "RELAYED_FROM", "9999-12-31")


@pytest.fixture(autouse=True)
def _mcp_client_sees_all(monkeypatch):
    """An MCP test client that passes no `client_info` is named like a local model app, which
    the default agent profile gives every scope (keepfold.profiles), so it sees what the SDK's
    default name "mcp" saw before profiles: "mcp" is now an unknown, restricted client
    (tests/test_agent_context.py). Not a Claude or cloud name: no chat log, private search ok."""
    from mcp.client import session
    from mcp.types import Implementation

    monkeypatch.setattr(
        session, "DEFAULT_CLIENT_INFO", Implementation(name="lmstudio-test", version="0")
    )


@pytest.fixture(autouse=True)
def _no_real_embedder(monkeypatch):
    """Tests never load the real embedding model (keepfold_add now embeds new pages to file them
    under a topic); they inject a FakeEmbed as semantic._embedder. No build_server warm-up
    thread either: one that outlived its test could call the unpatched loader. A search embeds
    what it lacks within its budgets, as before FILL_LATER (no fill thread outlives a test),
    every query is embedded again (no QUERY_LRU), and every tool call rescans the vault (tests
    write pages directly, not through Keepfold)."""
    from keepfold import graph, mcp_server, semantic
    from keepfold.tools import engine, restart

    monkeypatch.setattr(graph, "FILL_LATER", False)  # name keys fill inline, on no thread
    monkeypatch.setattr(mcp_server, "WARM_EMBEDDER", False)
    monkeypatch.setattr(engine, "RESCAN_S", 0.0)
    monkeypatch.setattr(semantic, "FILL_LATER", False)
    monkeypatch.setattr(semantic, "HOLD", False)
    monkeypatch.setattr(semantic, "QUERY_LRU", 0)  # tests count the texts each call embeds
    semantic._QUERIES.clear()
    # a source edit during the run must not turn every tool into restart_needed
    monkeypatch.setattr(restart, "CODE_MTIME", float("inf"))
    monkeypatch.setattr(semantic, "_embedder", None)
    for held in ("_main", "_capped"):  # a model an earlier test loaded is not this test's
        monkeypatch.setattr(semantic, held, semantic._Held(getattr(semantic, held).load))
    real = semantic.load_embedder
    monkeypatch.setattr(
        semantic,
        "load_embedder",
        lambda download=False: real(download) if semantic._embedder is not None else None,
    )


@pytest.fixture
def relayed_yes_counts(monkeypatch):
    """A model's `user_confirmed` revise counts as the user's own, for tests about what a
    confirmed revise does (the guard itself: tests/test_patch_relay_guards.py)."""
    from keepfold.tools.patch.gates import PatchGates

    monkeypatch.setattr(PatchGates, "_yes_evidenced", lambda self, call: True)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder at tmp_path/home, for tests that look inside it: HOME, Path.home(),
    APPDATA and LOCALAPPDATA (doctor and clients never read the real Claude configs), no
    XDG_CONFIG_HOME."""
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    for var in ("LOCALAPPDATA", "APPDATA"):
        monkeypatch.setenv(var, str(h / var))
    for var in ("XDG_CONFIG_HOME", "HERMES_HOME"):  # a real Hermes home is never touched
        monkeypatch.delenv(var, raising=False)
    return h


def windows_browsers(monkeypatch) -> None:
    """Browser history found where these tests plant it, under %LOCALAPPDATA% and %APPDATA% as
    on Windows, on every OS (macOS and Linux look in ~ otherwise: test_browse_v7 covers that)."""
    from functools import partial

    from keepfold.browse import sources

    monkeypatch.setattr(sources, "discover", partial(sources.discover, platform="win32"))


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


def _vault(tmp_path, *, commit, contract=False):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".gitignore").write_text(".keepfold/*\n")
    if contract:
        (r / "me/teaching-contract.md").write_bytes(CONTRACT.encode())
    git(r, "init", "-q")
    if commit:
        git(r, "add", "-A")
        git(r, "commit", "-q", "-m", "init")
    return r


@pytest.fixture
def chats_dir(tmp_path, monkeypatch):
    """fixtures/chats as KEEPFOLD_CHATS_DIR, with fixed old mtimes (alpha/aaaa, alpha/bbbb, beta
    newest last): a fresh checkout's mtimes would make the newest look live (chats.LIVE_SECONDS)."""
    d = tmp_path / "projects"
    shutil.copytree(FIXTURES / "chats", d)
    for i, rel in enumerate(
        ("D--proj-alpha/aaaa-1111", "D--proj-alpha/bbbb-2222", "D--proj-beta/cccc-3333")
    ):
        os.utime(d / f"{rel}.jsonl", (1_000_000 + i, 1_000_000 + i))
    monkeypatch.setenv("KEEPFOLD_CHATS_DIR", str(d))
    return d


@pytest.fixture
def root(tmp_path):
    """vault_mini with the test CONTRACT, in a git repo with one commit."""
    return _vault(tmp_path, commit=True, contract=True)


@pytest.fixture
def root_committed(tmp_path):
    """vault_mini as shipped, in a git repo with one commit."""
    return _vault(tmp_path, commit=True)


@pytest.fixture
def root_plain(tmp_path):
    """vault_mini as shipped, in a fresh git repo with no commits."""
    return _vault(tmp_path, commit=False)


# how `run` reaches the server: "inproc" (the SDK's in-memory connection) or "brain"
# (the proxy and the vault's brain, on a thread: tests/brain_transport.py). test_mcp_brain's
# parametrized suite sets it; KEEPFOLD_TEST_TRANSPORT=brain runs any MCP test file that way.
TRANSPORT = [os.environ.get("KEEPFOLD_TEST_TRANSPORT", "inproc")]


def run(root, body, role="owner"):
    """Run `body(call)` against a fresh server: over the SDK's in-memory connection, or (when
    TRANSPORT is "brain") through mcp_proxy to the vault's brain."""
    from contextlib import ExitStack

    from mcp import Client

    from keepfold.mcp_server import build_server
    from keepfold.vault import Vault

    with ExitStack() as stack:
        if TRANSPORT[0] == "brain":
            from brain_transport import BrainTransport, brain_up

            stack.enter_context(brain_up(root))
            target = BrainTransport(root, role)
        else:
            target = build_server(Vault(root), role)

        async def main():
            async with Client(target) as client:

                async def call(name, args=None):
                    r = await client.call_tool(name, args or {})
                    assert not r.is_error, r.content
                    out = r.structured_content
                    assert out.get("next"), out  # every result, success or error, has `next`
                    return out

                await body(call)

        anyio.run(main)


def events(root):
    """Every event line in the vault, file by file."""
    out = []
    for p in sorted((root / "events").glob("*/*/*.jsonl")):
        out += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    return out


def pipeline_patch(root, **args):
    """A keepfold_patch the way Keepfold's own passes (fact harvest, night, imports) make it: in
    process, with no MCP client, so an about-me guess on me/profile is written, not a card."""
    from keepfold.tools.keepfold import Keepfold
    from keepfold.vault import Vault

    k = Keepfold(Vault(root))
    return k._call("keepfold_patch", k.keepfold_patch, args)


def tiers(root):
    """{claim text: tier} over the vault's me/* claims."""
    from keepfold import claims
    from keepfold.events import EventLog
    from keepfold.vault import Vault

    v = Vault(root)
    return {r["text"].split(" (")[0]: r["tier"] for r in claims.tiers(v, EventLog(v).iter_events())}


# The fake embedder: words on the same axis mean the same thing; other words count for nothing.
AXES = {
    "vehicle": 0,
    "automobile": 0,
    "car": 0,
    "motor": 0,
    "recipe": 1,
    "kitchen": 1,
    "cooking": 1,
    "pasta": 1,
}


class FakeEmbed:
    def __init__(self):
        self.texts: list[str] = []

    def __call__(self, texts):
        self.texts += texts
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in re.findall(r"\w+", t.lower()):
                if w in AXES:
                    out[k, AXES[w]] += 1
        return out


def note(root, rel, front, body):
    """Write root/rel as a page with front matter `front` (YAML lines) and `body`."""
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\n{front}---\n{body}\n", encoding="utf-8", newline="\n")  # LF on every OS
    return p


def write_snapshot(vault, catalog=None) -> None:
    """`.keepfold/index-snapshot.json` as the in-memory index used to write it, for the tests of
    what still reads that file (the hooks, the dashboard, the store's one-time import). Built
    from an index with a store of its own, so the folder gets no index.db from this."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    idx = Index(vault, catalog or Catalog.load(vault), save=False)
    idx.save = True  # only for the file: its store is private, in memory
    idx.save_snapshot()
    idx.close()


def has_plain_magic(data: bytes, *texts: bytes) -> bool:
    """Is `data` a plain zip or SQLite file, or does it hold one of `texts`? For asserting that an
    age-sealed file is ciphertext. The 4-byte zip signatures turn up by chance in random bytes
    (about 1 in 2**32 per offset), so one alone proves nothing; a real zip has a local header
    and an end record, so two or more do."""
    return (
        any(m in data for m in (b"SQLite format 3\0", *texts))
        or data.count(b"PK\x03\x04") + data.count(b"PK\x05\x06") >= 2
    )


@pytest.fixture(autouse=True)
def _ui_language_en(monkeypatch):
    """The OS UI language never leaks into a test: Python UI strings resolve to English unless a
    test sets its own KEEPFOLD_LANG (keepfold.i18n)."""
    monkeypatch.setenv("KEEPFOLD_LANG", "en")


from conftest_remote import fake_remote  # noqa: E402,F401  (the keepfold remote fake-ssh fixture)
