"""PLAN 5.7 / a failing background step shows on Status (night.health), by its error's type
name only; the night-pass hook (night.passes); every thread `src/` starts is a known one."""

import ast
import logging
import re
import threading
import time
import types
from pathlib import Path

import pytest
from test_app import app as app
from test_app import call
from test_app import fakes as fakes
from test_app import vault as vault

from keepfold import (
    ai_apps,
    ann_usearch,
    brainmap,
    browse_serve,
    chat_import,
    edge_history,
    fact_harvest,
    flags,
    logchain,
    rollups,
)
from keepfold.app import server, status
from keepfold.dashboard import files as dash_files
from keepfold.night import commitments, extract, health, hubs, ledger, passes
from keepfold.night import file as night_file
from keepfold.night import lint as night_lint
from keepfold.night import nli as night_nli
from keepfold.toolkit import store as toolkit_store
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
SECRET = "INJECTED-SECRET-91"
STEPS = tuple(health.PASSES)  # the steps the app wraps today
# each step's callee, patched with a stub: (object, attribute)
CALLEES = {
    "live_import": (server.App, "auto_import"),
    "watched_folders": (server.App, "watch_auto"),
    "forget": (server.App, "forget_due"),
    "rollups": (rollups, "run"),
    "tidy": (server.App, "tidy_about_me"),
    "safety_net": (server.App, "safety_net_auto"),
    "fact_harvest": (fact_harvest, "auto"),
    "chat_import": (server.App, "chat_import_auto"),
    "rules_refresh": (ai_apps, "refresh_rules"),
    "updates": (server.App, "update_quietly"),
    "piggyback": (fact_harvest, "after_chat"),
    "extract": (extract, "tick"),
    "file": (night_file, "run"),
    "lint": (night_lint, "run"),
    "edges": (edge_history, "run"),
    "brain": (brainmap, "refresh"),
    "ann": (ann_usearch, "night"),
    "nli": (night_nli, "run"),
    "index": (dash_files, "write_index"),
    "toolkit": (toolkit_store, "maintain"),
    "commitments": (commitments, "tick"),
    "tidyups": (hubs, "run"),
    "logchain": (logchain, "checkpoint"),
}
REGISTERED = dict(passes._passes)  # the night passes src/ registers (run with app.night on)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """Health starts empty in each test; no night pass is registered."""
    monkeypatch.setattr(health, "_mem", {})
    monkeypatch.setattr(health, "_saved", {})
    monkeypatch.setattr(health, "PASSES", dict(health.PASSES))
    monkeypatch.setattr(passes, "_passes", {})


@pytest.fixture
def failing(monkeypatch):
    """Every wrapped step's callee stubbed: it raises RuntimeError(SECRET) while its name is in
    the returned set. The loops tick every 20 ms."""
    names: set = set()
    for name, (obj, attr) in CALLEES.items():

        def stub(*a, _n=name, **k):
            if _n in names:
                raise RuntimeError(SECRET)

        monkeypatch.setattr(obj, attr, stub)
    for obj, attr in (
        (browse_serve, "AUTO_FIRST_S"),
        (browse_serve, "AUTO_EVERY_S"),
        (chat_import, "FIRST_S"),
        (chat_import, "EVERY_S"),
        (server, "UPDATE_FIRST_S"),
        (server, "UPDATE_EVERY_S"),
        (fact_harvest, "PIGGY_WAIT_S"),
    ):
        monkeypatch.setattr(obj, attr, 0.02)
    monkeypatch.setattr(server, "PIGGYBACK", True)
    monkeypatch.setattr(passes, "_passes", dict(REGISTERED))
    monkeypatch.setattr(flags, "night", lambda: True)
    return names


def _pass(root, name) -> dict:
    return next(p for p in health.view(root)["passes"] if p["name"] == name)


def _until(cond, what):
    end = time.monotonic() + 30
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.02)


def _tick(app, name):
    if name == "piggyback":  # after a Chat turn, not on a timer
        _until(lambda: (t := app.piggyback()) is not None and (t.join(10) or True), "no piggyback")


@pytest.mark.gate("G21")
@pytest.mark.parametrize("name", STEPS)
def test_a_failing_step_shows_its_type_on_status_after_one_tick_and_clears(
    name, vault, home, failing, capfd
):
    log = home / ".keepfold" / "logs" / "app.log"
    log.parent.mkdir(parents=True, exist_ok=True)

    def echo(s):
        with log.open("a", encoding="utf-8") as f:
            f.write(s + "\n")

    failing.add(name)
    srv, app, _ = server.start(vault, idle=False, echo=echo)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        _tick(app, name)
        _until(lambda: _pass(vault, name)["fails"] >= 1, f"{name} never failed")
        _, st, raw, _ = call(app, "GET", "/api/status")
        row = next(r for r in st["rows"] if r["id"] == f"pass-{name}")
        assert row["label"] == health.PASSES[name] and row["value"].endswith("(RuntimeError)")
        _, night, nraw, _ = call(app, "GET", "/api/night")
        p = next(p for p in night["passes"] if p["name"] == name)
        assert p["last_error"] == "RuntimeError" and p["fails"] >= 1
        assert SECRET.encode() not in raw + nraw
        assert {q["name"] for q in night["passes"]} >= set(STEPS)
        failing.clear()
        _tick(app, name)
        _until(lambda: _pass(vault, name)["fails"] == 0, f"{name} never healed")
        _, st, raw, _ = call(app, "GET", "/api/status")
        assert not [r for r in st["rows"] if r["id"].startswith("pass-")]
        assert _pass(vault, name)["last_ok"] is not None and SECRET.encode() not in raw
    finally:
        app.stop.set()
        srv.shutdown()
        server.finish(srv, app)
    out = capfd.readouterr()
    assert SECRET not in log.read_text(encoding="utf-8") + out.out + out.err


def _app(root, read_only=""):
    return types.SimpleNamespace(root=root, read_only=lambda: read_only)


def _boom():
    raise RuntimeError(SECRET)


def _fail(app, n, name="chat_import"):
    for _ in range(n):
        with pytest.raises(RuntimeError):
            health.step(name, _boom, app)


@pytest.mark.gate("G21")
def test_the_row_turns_warn_at_3_in_a_row_and_bad_after_a_day(vault):
    app = _app(vault)
    assert status.pass_rows(vault) == []
    _fail(app, 1)
    assert status.pass_rows(vault) == [
        {
            "id": "pass-chat_import",
            "label": "Chat import",
            "state": "ok",
            "value": "failed (RuntimeError)",
            "detail": "Keepfold tries again on its next pass.",
            "action": None,
            "word": "Retrying",
        }
    ]
    _fail(app, 1)
    assert status.pass_rows(vault)[0]["state"] == "ok"
    _fail(app, 1)
    (row,) = status.pass_rows(vault)
    assert row["state"] == "warn" and row["value"].startswith("failed 3 times since ")
    assert "word" not in row  # warn and bad keep their own words (Check, Failed)
    health._mem[str(vault)]["chat_import"]["first_fail"] -= health.BAD_S
    (row,) = status.pass_rows(vault)
    assert row["state"] == "bad" and "more than a day" in row["detail"] and "word" not in row
    assert health.step("chat_import", lambda: 7, app) == 7
    assert status.pass_rows(vault) == []
    assert SECRET not in repr(health.view(vault))


@pytest.mark.gate("G21")
def test_one_failure_reads_retrying_on_status_and_in_copy_details(app):
    _fail(app, 1, "live_import")
    _, st, raw, _ = call(app, "GET", "/api/status")
    (row,) = [r for r in st["rows"] if r["id"].startswith("pass-")]
    assert (row["word"], row["state"], row["value"]) == ("Retrying", "ok", "failed (RuntimeError)")
    report = call(app, "GET", "/api/status/report")[1]["text"]
    assert "- Live import: Retrying" in report.splitlines()
    assert SECRET.encode() not in raw and SECRET not in report


def test_being_offline_is_not_a_failing_update_check(vault):
    from keepfold import update

    app = _app(vault)

    def offline():
        raise update.UpdateError("GitHub can't be reached")

    for _ in range(5):
        with pytest.raises(update.UpdateError):
            health.step("updates", offline, app, quiet=(update.UpdateError,))
    assert _pass(vault, "updates")["fails"] == 0 and status.pass_rows(vault) == []
    assert not (vault / ledger.PATH).exists()  # no run row either
    with pytest.raises(RuntimeError):
        health.step("updates", _boom, app, quiet=(update.UpdateError,))
    (row,) = status.pass_rows(vault)
    assert row["id"] == "pass-updates" and row["value"] == "failed (RuntimeError)"
    led = ledger.Ledger(Vault(vault))
    try:
        assert [r["outcome"] for r in led.runs("updates")] == ["RuntimeError"]
    finally:
        led.close()


@pytest.mark.gate("G21")
def test_a_failing_step_still_shows_after_a_restart(vault):
    app = _app(vault)
    health.step("updates", lambda: None, app)
    _fail(app, 2, "tidy")
    runs = ledger.Ledger(Vault(vault))
    try:
        rows = runs.runs()
    finally:
        runs.close()
    assert [r["outcome"] for r in rows] == ["RuntimeError", "RuntimeError", "ok"]
    assert SECRET not in repr(rows)
    health._mem.clear()  # a new process
    p = _pass(vault, "tidy")
    assert (p["fails"], p["last_error"], p["state"]) == (2, "RuntimeError", "ok")
    assert p["first_fail"] is not None and _pass(vault, "updates")["last_ok"] is not None
    health.step("tidy", lambda: None, app)
    health._mem.clear()
    assert _pass(vault, "tidy")["fails"] == 0


def test_a_healthy_step_writes_a_ledger_row_at_most_hourly(vault):
    app = _app(vault)
    for _ in range(3):
        health.step("rollups", lambda: None, app)
    led = ledger.Ledger(Vault(vault))
    try:
        assert len(led.runs("rollups")) == 1
    finally:
        led.close()


def test_a_read_only_vault_keeps_health_in_memory_only(vault):
    _fail(_app(vault, "too new"), 1)
    assert _pass(vault, "chat_import")["fails"] == 1
    assert not (vault / ledger.PATH).exists()


def test_view_reads_no_ledger_into_being(vault):
    """GET /api/night and Status write nothing: no ledger file is created by a read."""
    assert _pass(vault, "updates") == {
        "name": "updates",
        "label": "Update check",
        "last_ok": None,
        "fails": 0,
        "first_fail": None,
        "last_error": None,
        "waiting": None,
        "counts": None,
        "last_run": None,
        "state": "ok",
    }
    assert not (vault / ledger.PATH).exists()


def test_a_waiting_tick_is_not_ok_and_keeps_the_last_result(vault):
    """CHAT-SORTING-3DEC: the file pass's waiting tick used to read as a healthy run."""
    from collections import Counter

    app = _app(vault)
    health.step("file", lambda: Counter(done=2, unsure=7, left=7), app)
    ok = _pass(vault, "file")["last_ok"]
    health.step("file", lambda: Counter(waiting=1, wait_model=1), app)
    p = _pass(vault, "file")
    assert (p["waiting"], p["counts"], p["last_ok"]) == (
        "wait_model",
        {"done": 2, "unsure": 7, "left": 7},
        ok,
    )
    assert p["last_run"] >= ok and p["state"] == "ok" and p["fails"] == 0
    health._mem.clear()  # a new process reads it back from the ledger
    p = _pass(vault, "file")
    assert (p["waiting"], p["counts"]["unsure"]) == ("wait_model", 7)
    led = ledger.Ledger(Vault(vault))
    try:
        assert [r["outcome"] for r in led.runs("file")] == ["waiting", "ok"]
    finally:
        led.close()


# ---- the night-pass hook ------------------------------------------------------------------


def _hook_app(root):
    app = server.App(root)
    lines = []
    app.echo = lines.append
    return app, lines


def test_a_tick_that_cannot_start_logs_place_and_type_never_the_message(vault, monkeypatch, caplog):
    from keepfold import flags
    from keepfold.night import tick

    class CannotStart:
        """The real threading module, except that a thread cannot start."""

        def __getattr__(self, name):
            return getattr(threading, name)

        @staticmethod
        def Thread(*a, **k):
            raise RuntimeError(SECRET)

    monkeypatch.setattr(flags, "night", lambda: True)
    monkeypatch.setattr(tick, "_calm", lambda: True)
    monkeypatch.setattr(tick, "threading", CannotStart())
    with caplog.at_level(logging.ERROR, logger="keepfold.night"):
        assert tick.queue(vault) is False
    (rec,) = [r for r in caplog.records if "night tick not started" in r.getMessage()]
    msg = rec.getMessage()
    assert re.search(r"RuntimeError \(.*test_pass_failures\.py:\d+\)$", msg), msg
    assert SECRET not in msg and rec.exc_info is None


def test_run_new_runs_registered_passes_only_with_night_on_writable_and_no_job(vault, monkeypatch):
    from keepfold import flags

    app, lines = _hook_app(vault)
    ran = []
    passes.register(
        "night_a", lambda a, until: ran.append(("a", until > time.monotonic())), "Night A"
    )
    passes.register("night_b", lambda a, until: _boom(), "Night B")
    passes.register("night_c", lambda a, until: ran.append(("c", True)), "Night C")
    with pytest.raises(ValueError):
        passes.register("night_a", lambda a, until: None, "again")
    with pytest.raises(ValueError):
        passes.register("not a token", lambda a, until: None, "bad")
    monkeypatch.setattr(flags, "night", lambda: False)
    passes.run_new(app)  # app.night off
    assert ran == [] and lines == []
    monkeypatch.setattr(flags, "night", lambda: True)
    monkeypatch.setattr(server.App, "read_only", lambda self: "too new")
    passes.run_new(app)
    assert ran == []
    monkeypatch.setattr(server.App, "read_only", lambda self: "")
    monkeypatch.setattr(app.jobs, "running", lambda: True)
    passes.run_new(app)
    assert ran == []
    monkeypatch.setattr(app.jobs, "running", lambda: False)
    passes.run_new(app)
    assert ran == [("a", True), ("c", True)]
    (line,) = lines  # the type and the file:line that raised it; never the message
    where = r"RuntimeError \(.*test_pass_failures\.py:\d+\)"
    assert re.fullmatch(rf"keepfold app: the night pass night_b failed: {where}", line)
    assert SECRET not in line
    assert _pass(vault, "night_b")["last_error"] == "RuntimeError"
    assert [r["label"] for r in status.pass_rows(vault)] == ["Night B"]


def test_with_no_registered_pass_run_new_reads_no_config(vault, monkeypatch):
    from keepfold import flags

    app, lines = _hook_app(vault)
    monkeypatch.setattr(flags, "night", lambda: pytest.fail("read app.night"))
    passes.run_new(app)
    assert lines == []


# ---- every thread src/ starts is a known one ----------------------------------------------

SRC = Path(__file__).resolve().parents[1] / "src" / "keepfold"
# (file under src/keepfold, the target's source) -> why it is its own thread
THREADS = {
    ("egress.py", "work"): "the DNS lookup under a 5 s cap (S21): a resolver that never answers "
    "leaves one daemon thread, never a stuck request",
    ("brain_host.py", "_local_state"): "moves this computer's own stores out of the vault after "
    "the brain publishes (S7 localstate_move.ensure), off the handshake so a slow move never "
    "holds a hook",
    ("localstate_move.py", "_write_entry"): "the announce registry entry, written off the MCP "
    "proxy's start so it never waits for the vault import (S7)",
    ("brain_host.py", "self._run"): "a vault brain's listener on 127.0.0.1 (WB1, R71 D)",
    ("tui/boot.py", "self._run"): "the shell's start-up steps (config, hub, vault, home data), "
    "one daemon thread so the intro draws while they run; they read, plus the one-time vault "
    "format upgrade, which quit waits for",
    ("tui/jobs.py", "self._run"): "the shell's child commands and quick capture, one daemon "
    "thread each so the screen keeps drawing; the result returns to the loop's own thread",
    ("app/desktop/hotkeys.py", "self.loop"): "the global hotkey's message loop",
    ("app/desktop/caption.py", "run"): "the title bar's colour fade, timed to the theme wash",
    ("app/desktop/window.py", "self.hide"): "hides the window off the window toolkit's thread",
    ("app/desktop/window.py", "self.hide_box"): "hides the capture box off the toolkit's thread",
    ("app/desktop/tray.py", "icon.run"): "the tray icon's own event loop",
    ("app/desktop/entry.py", "srv.serve_forever"): "the desktop app's HTTP server",
    ("app/desktop/entry.py", "notes.loop"): "the reminders and update notices loop",
    ("app/desktop/entry.py", "d.end"): "quits off the window toolkit's thread",
    ("app/desktop/entry.py", "d.smoke"): "the release workflow's GUI smoke check",
    ("app/desktop/entry.py", "d.watch_first_load"): "watches that the first page loads",
    ("brain_host.py", "_warm_up"): "loads the embedder for the warm hook's meaning rank, off "
    "the prime (WB4)",
    ("foldcache.py", "_commit"): "writes a fold checkpoint slot off the call (R72 T6); a failure "
    "is logged once and the fold runs in memory",
    ("sync/lan/server.py", "_name_lookup"): "this computer's hostname lookup for its LAN "
    "addresses, so a slow resolver (mDNS on macOS) never blocks a request (1 s wait at most)",
    ("sync/lan/server.py", "self._accept_loop"): "the LAN sync listener's accept loop "
    "(sync.lan.listen), off the caller",
    ("sync/lan/server.py", "self._session"): "one paired device's LAN sync session, so a slow "
    "peer never holds the accept loop",
    ("sync/lan/discover.py", "self._loop"): "the LAN discovery responder's UDP loop",
    ("app/hello.py", "_front"): "brings the Windows Hello prompt to the front while it waits",
    ("app/routes/system.py", "warm"): "Status and Setup's slow probes, once at start",
    ("app/server/lifecycle.py", "app.warm_routes"): "the first reads of Copy details, Connect, "
    "Local model and Review, once at start, after the status probes",
    ("app/server/jobs.py", "body"): "a Job, one at a time (Jobs.start)",
    (
        "app/server/application.py",
        "go",
    ): "the Chat turn's fact-harvest piggyback; its step is in health",
    (
        "app/server/http_handler.py",
        "stream.keepalive",
    ): "keeps a streamed Chat answer's connection alive",
    ("app/server/lifecycle.py", "watch"): "the idle stop and the dry index's drop",
    ("app/server/lifecycle.py", "auto"): "the live import loop; each step through night.health",
    ("app/server/lifecycle.py", "chats"): "the chat import loop; each step through night.health",
    (
        "app/server/lifecycle.py",
        "routines",
    ): "the owner's timed rules; each action through night.health",
    ("app/server/lifecycle.py", "updates"): "the quiet update check; its step through night.health",
    (
        "app/server/lifecycle.py",
        "bot",
    ): "the phone bot's long poll; idle, with no request, until bot.enabled is true",
    (
        "app/server/lifecycle.py",
        "app.warm_home",
    ): "builds the first Home page before the window asks",
    ("app/status/cache.py", "_refresh"): "refreshes a stale kept Status probe in the background",
    ("graph.py", "_run"): "fills the name keys of the graph at background priority, off a query "
    "(R60 G1); a failure is logged by type and the next query starts it again",
    ("tools/engine.py", "self._build_index"): "the search index build, off the handshake",
    ("mcp_server.py", "_warm_embedder"): "loads the embedder after the first request",
    ("mcp_server.py", "_warm_prime"): "the first prime's imports, rules and event-log read, "
    "after the first request",
    ("mcp_server.py", "_start_work"): "the format stamp, sweep and catalog sync, off the "
    "handshake; its steps through night.health (WB5)",
    ("night/tick.py", "passes.run_new"): "one night tick after a session closes (the MCP server "
    "only, night.tick); its steps through night.health, one tick at a time (passes.TICK)",
    ("forget/resweep.py", "run"): "applies the forgets another device synced in, off the MCP "
    "server's start (sweep_synced, wait=False)",
    (
        "index_store/connection.py",
        "self._check_main",
    ): "the index file's quick_check on a connection of its own, beside "
    "the first reads; a failure makes the next sync quarantine the file",
    (
        "index_store/scanner.py",
        "self._scan_loop",
    ): "the scan for outside edits of a store of 20,000 pages "
    "or more, off the tool calls (F1); stopped by release",
    ("cascade.py", "self._run"): "the chat fold of a vault above CHAT_SYNC_MAX resource pages "
    "(ChatFlags, S4 B1); a read serves the last result meanwhile; ended by the store's release",
    ("logwriter.py", "_run"): "writes the X-ray and recall-log rows after the tool answers",
    ("more_sources.py", "self._pump"): "reads a child process's output pipe",
    ("mcp_proxy.py", "self._pump"): "reads the in-process fallback child's stdout into a queue, so "
    "readline can time out (_Child)",
    ("mcp_proxy.py", "pump"): "the proxy's copy of the client's stdin lines to the brain (R71 G); "
    "the other direction runs on its main thread",
    ("prime_hook.py", "contextvars.copy_context().run"): "the prime hook's work, as the caller, "
    "joined with a time budget",
    ("prefetch.py", "_run"): "computes the MCP call a hook answer predicts, after the answer is "
    "sent (R56); one at a time (_BUSY), a failure is logged by type",
    ("semantic/model_memory.py", "loop"): "unloads an idle model",
    (
        "semantic/vector_fill.py",
        "_fill",
    ): "embeds the chunks a search found missing, as background work",
    ("app/server/lifecycle.py", "_warm"): "loads the search model at the app's start",
    (
        "gpu/client.py",
        "lambda: box.append(p.stdout.readline())",
    ): "reads the GPU child's hello so the handshake can time out (R64); killed on a timeout",
    ("remote/relay.py", "read"): "reads the client's lines for its first request so the proxy can "
    "answer it with the reason there is no server; the caller waits at most ANSWER_WAIT_S",
    ("remote/app_link.py", "_pump"): "reads one pipe of the `remote app` ssh child into a queue, "
    "so the link can be waited for with a timeout; ends when the child's pipe closes",
    ("remote/transport.py", "self._drain"): "keeps the last lines of the ssh child's stderr, so a "
    "full pipe never stalls the child and a failure can say why",
    (
        "remote/transport.py",
        "_drain",
    ): "reads `run`'s ssh stdout up to RUN_OUT_CAP (ending ssh past "
    "it) and keeps the tail of its stderr, so no reply grows without bound",
    ("remote/transport.py", "_feed"): "writes `run`'s stdin payload off the main thread so a full "
    "pipe cannot stall the wall clock",
    ("app/server/lifecycle.py", "_stop_at_eof"): "`keepfold app --exit-with-stdin`: ends the "
    "server when stdin reaches EOF, which is the ssh session of `remote app` ending",
}


@pytest.mark.gate("G21")
def test_every_thread_src_starts_is_on_the_allow_list():
    found = set()
    for f in SRC.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and (
                getattr(n.func, "attr", None) == "Thread" or getattr(n.func, "id", None) == "Thread"
            ):
                target = next((ast.unparse(k.value) for k in n.keywords if k.arg == "target"), None)
                found.add((f.relative_to(SRC).as_posix(), target))
    assert found - THREADS.keys() == set(), "a new thread: add it with its reason"
    assert THREADS.keys() - found == set(), "a thread is gone: drop it from the list"
    assert all(why.strip() and "\n" not in why for why in THREADS.values())


def test_a_background_failure_logs_type_and_file_line_never_the_message():
    from keepfold.secret_rules import log_where

    try:
        raise RuntimeError(SECRET)
    except RuntimeError as e:
        line = log_where(e)
    assert line.startswith("RuntimeError (") and "test_pass_failures.py:" in line
    assert SECRET not in line
