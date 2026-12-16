"""Starting and stopping the app: the connection-capped server class, the server and its
`app.json` state file, the watch and auto-import threads, a second launch finding the running
app, and `run`, which serves until Quit."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from keepfold import ai_apps, atomic, update, vault_format
from keepfold.app import actions, news
from keepfold.secret_rules import log_exc as _log_exc
from keepfold.secret_rules import log_where as _log_where

from . import opener
from .application import App
from .http_handler import _handler
from .web import HOST

__all__ = (
    "IDLE_S",
    "UPDATE_FIRST_S",
    "UPDATE_EVERY_S",
    "WATCH_S",
    "WARM_STATUS",
    "PORT",
    "MAX_CONNECTIONS",
    "_Server",
    "make_server",
    "state_file",
    "_save_state",
    "_drop_state",
    "running_url",
    "show_window",
    "show_capture",
    "_ask_shown",
    "start_url",
    "start_migrations",
    "_warm",
    "start",
    "finish",
    "run",
)


IDLE_S = 30 * 60
UPDATE_FIRST_S, UPDATE_EVERY_S = 60, 6 * 3600  # the quiet update check: a minute in, then 6 h
WATCH_S = 5  # seconds between idle checks
WARM_STATUS = True  # `start` asks Status's slow probes at once (tests turn it off: conftest)
PORT = 47615  # tried first: one origin across launches keeps the page's theme and brain style


MAX_CONNECTIONS = 32  # open connections at once: one thread each


class _Server(ThreadingHTTPServer):
    """No port sharing: Windows binds a used port without SO_EXCLUSIVEADDRUSE, and the token
    would go to its owner. At most MAX_CONNECTIONS connections at once: a local program opening
    thousands of idle ones would otherwise start a thread for each; one over the cap is closed
    at once. Each handler's `timeout` bounds how long an idle one keeps its slot."""

    # POSIX SO_REUSEADDR only skips TIME_WAIT (a quick reopen keeps port 47615); on Windows
    # it would let a second listener take the live port
    allow_reuse_address = os.name != "nt"

    def __init__(self, *a, **kw):
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(*a, **kw)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread started, so none will release the slot
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_server(root: Path | None, port: int = 0) -> tuple[ThreadingHTTPServer, App]:
    """The app's server on 127.0.0.1 only (port 0 picks a free one)."""
    app = App(root)
    actions.sweep_uploads()  # left by an app that was killed before its `finally` ran
    actions.sweep_updates(update.prepared())  # installers an update already ran; a newer one
    # downloaded and still matching its checksum stays for Restart to update
    srv = _Server((HOST, port), _handler(app))
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv, app


def state_file() -> Path:
    return Path.home() / ".keepfold" / "app.json"


def _save_state(app: App) -> None:
    """~/.keepfold/app.json {port, token, pid}, owner-only: a second launch opens this app."""
    p = state_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    # owner-only: atomic.replace's temp file is created 0600 (POSIX)
    atomic.replace(
        p, json.dumps({"port": app.port, "token": app.token, "pid": os.getpid()}), newline=None
    )


def _drop_state(app: App) -> None:
    try:
        if json.loads(state_file().read_text(encoding="utf-8")).get("token") == app.token:
            state_file().unlink()
    except OSError, ValueError, AttributeError:
        pass


def running_url() -> str | None:
    """The link of a Keepfold app that runs now (app.json names it, its pid is alive and it
    answers with that key), else None: a stale or unreadable file is ignored. The pid comes
    first (D6): after a crash another user's program may hold the port, and the key goes to it."""
    import http.client

    from keepfold import pids

    try:
        s = json.loads(state_file().read_text(encoding="utf-8"))
        port, token, pid = int(s["port"]), str(s["token"]), s["pid"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    if type(pid) is not int or not pids.alive(pid):
        return None
    c = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        c.request("GET", "/api/job", headers={"Host": f"{HOST}:{port}", "X-Keepfold-Token": token})
        ok = c.getresponse().status == 200
    except OSError:
        return None
    finally:
        c.close()
    return f"http://{HOST}:{port}/?t={token}" if ok else None


def show_window(url: str) -> bool:
    """Ask the app at `url` (from running_url) to bring its window up; False when it has no
    window (the browser app) or does not answer."""
    return _ask_shown(url, "/api/window/show")


def show_capture(url: str) -> bool:
    """Ask the app at `url` to show its quick capture box; False as for show_window."""
    return _ask_shown(url, "/api/window/capture")


def _ask_shown(url: str, path: str) -> bool:
    import http.client

    u = urlsplit(url)
    token = (parse_qs(u.query).get("t") or [""])[0]
    c = http.client.HTTPConnection(HOST, u.port, timeout=10)
    try:
        c.request(
            "POST",
            path,
            body=b"{}",
            headers={
                "Host": u.netloc,
                "X-Keepfold-Token": token,
                "Content-Type": "application/json",
            },
        )
        r = c.getresponse()
        return r.status == 200 and json.loads(r.read()).get("shown") is True
    except OSError, ValueError:
        return False
    finally:
        c.close()


def start_url(app: App, now=None) -> str:
    """The page the app opens on when it starts: Home, or Tonight from 20:00 until the Keepfold
    day rolls over at 04:00 local time (the owner's choice), once a vault exists. `now`: a
    naive local datetime (tests); later navigation is never moved."""
    from datetime import datetime

    from keepfold.events import DAY_ROLLOVER

    h = (now or datetime.now()).hour
    night = (
        (h >= 20 or h < DAY_ROLLOVER.seconds // 3600)
        and app.root is not None
        and (app.root / ".keepfold").is_dir()
    )
    return f"http://{HOST}:{app.port}/" + (
        f"manage?t={app.token}#tonight" if night else f"?t={app.token}"
    )


def start_migrations(app: App) -> dict | None:
    """MIGa: `migrations.ensure` as a job when the vault's stamp has steps left (or none yet,
    or a stopped run's marker); nothing when it is current, too new or unreadable. Background
    writes during the run get vault_upgrading and retry at their next pass."""
    from keepfold import migrate, migrations, vault_format
    from keepfold.vault import Vault

    if migrate.source_checkout():
        if vault_format.AUTO_STAMP and vault_format.writable(app.root):
            vault_format.write_stamp(app._vault())
        return None
    st = vault_format.state(app.root)
    if st.status in ("too_new", "unreadable", "upgrading", "safe") or (
        st.status == "current" and not st.pending and "migrating" not in st.stamp
    ):
        return None
    root = app.root

    def run(job) -> dict:  # a stopped step leaves steps pending: the job says failed
        after = migrations.ensure(Vault(root), say=job.say)
        return {"ok": after.status == "current" and not after.pending}

    return app.jobs.start("Upgrading the notes", "status", run)


def _warm(root: Path | None) -> None:
    """The app's first search does not wait on the model: it loads at start, as the MCP
    server's does after its handshake (never a download; off in tests, WARM_EMBEDDER)."""
    from keepfold import mcp_server

    if mcp_server.WARM_EMBEDDER:
        mcp_server._warm_embedder(root)


def start(
    root: Path | None, *, port: int = 0, echo=print, idle: bool = True, safe: bool = False
) -> tuple[ThreadingHTTPServer, App, str]:
    """The app's server, app.json and its watch and auto-import threads, not yet serving: the
    caller runs `srv.serve_forever` and then `finish`. `idle`: stop after 30 minutes with no
    request and no job (the browser app; the desktop app runs until Quit). No `port`: PORT if
    it is free, else any free one. `safe` (G08, `keepfold app --safe`): the vault refuses every
    write (vault_format.SAFE), no brain port, and no watcher, import, update, backup or night
    thread starts; the pages, backup and export still work."""
    if safe:
        vault_format.SAFE = True
        os.environ["KEEPFOLD_NO_BRAIN"] = "1"  # this process (and its children) only
    try:
        srv, app = make_server(root, port or PORT)
    except OSError as e:
        if port:
            raise SystemExit(
                f"Port {port} is in use or not allowed ({e.strerror or e}). Pick "
                "another, or leave --port out for a free one."
            ) from None
        srv, app = make_server(root, 0)  # PORT is taken (a second Keepfold, another program)
    app.echo = echo
    url = start_url(app)
    try:
        _save_state(app)
    except OSError:  # no single-instance file: a second launch starts its own app
        _log_exc()
    try:  # D12 B1: the brain port, up while the app runs. R71 D: with a vault it is that vault's
        # brain (a running `keepfold brain` is asked to yield first, up to 10 s); without one
        # the window-level listener; no lock to be had: no brain, hooks use the one that has it
        from keepfold.app import brain

        has = app.root is not None and (app.root / ".keepfold").is_dir()
        if not safe:
            app.brain = brain.Brain(
                app.token, root=lambda: app.root, vault=app.root if has else None
            )
    except Exception:  # noqa: BLE001  (no brain: hooks take today's cold path)
        _log_exc()
    try:
        from keepfold import backup

        backup.sweep_snapshots()  # R37: a crashed backup's plain database copies, a day old
    except Exception:  # noqa: BLE001  (a leftover stays until the next start)
        _log_exc()
    try:
        news.start()  # a fresh install remembers this version, so it shows no What's new
    except Exception:  # noqa: BLE001  (an unwritable config only means no card; the app opens)
        _log_exc()
    try:
        actions.migrate_login(app.root if app.entry() else None)
    except Exception:  # noqa: BLE001  (Start at login stays as it was; the app still opens)
        _log_exc()
    if app.entry() is not None and not safe:
        try:  # D7 §2.5 (MIGa): the format migrations are the app's first job (a backup, the
            # steps, the stamp last), only when the vault needs them; a source checkout only
            # stamps, so a dev run never upgrades a real vault
            start_migrations(app)
        except Exception:  # noqa: BLE001  (a too_new or busy vault: tried at the next start)
            _log_exc()
        threading.Thread(
            target=_warm, args=(app.root,), daemon=True, name="keepfold-app-embedder"
        ).start()
    from keepfold.night import health, passes

    def watch():
        while not app.stop.wait(WATCH_S):
            if idle and time.monotonic() - app.last > IDLE_S and not app.jobs.running():
                echo("keepfold app: 30 minutes idle; stopping.")
                break
            app.drop_dry()
        app.stop.set()
        if not app.finished:  # after `finish`, shutdown() waits forever on a server never served
            srv.shutdown()

    def forget_due():  # R10: a //forget's sweep, queued by a hook or keepfold_prime
        if app.read_only():  # D7 §2.6: no background pass writes a vault that refuses writes
            return
        try:
            health.step("forget", app.forget_due, app)
        except Exception as e:  # noqa: BLE001  (the next pass tries again)
            echo(f"keepfold app: forgetting a //forget line failed: {_log_where(e)}")

    def auto():  # the live import: first after a minute, then every 10
        from keepfold import browse_serve

        wait = browse_serve.AUTO_FIRST_S
        forget_due()  # once at start, then with each pass
        while not app.stop.wait(wait):
            wait = browse_serve.AUTO_EVERY_S
            if app.read_only():
                continue
            try:
                health.step("live_import", app.auto_import, app)
            except Exception as e:  # noqa: BLE001  (the next check tries again)
                echo(
                    f"keepfold app: live import failed: {_log_where(e)}; retried in "
                    f"{browse_serve.AUTO_EVERY_S // 60} minutes"
                )
            try:  # R18: the watched folders' new and changed files; stats only when none
                health.step("watched_folders", app.watch_auto, app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(f"keepfold app: watched folders failed: {_log_where(e)}")
            forget_due()
            try:  # the rollup pages after the import; a stamp check when nothing changed
                if (
                    app.root is not None
                    and (app.root / ".keepfold").is_dir()
                    and not app.jobs.running()
                ):
                    from keepfold import rollups

                    health.step("rollups", lambda: rollups.run(app._vault()), app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(f"keepfold app: rollup pages failed: {_log_where(e)}")

    def tidy():  # D1-D3: the about-me sweep, at start and with each chat-import pass
        if app.read_only():
            return
        try:
            health.step("tidy", app.tidy_about_me, app)
        except Exception as e:  # noqa: BLE001  (the next pass tries again)
            echo(f"keepfold app: tidying the about-me lines failed: {_log_where(e)}")

    def chats():  # app.chat_import: the first pass a minute after start, then every 5 minutes
        from keepfold import chat_import

        wait = chat_import.FIRST_S
        tidy()
        while not app.stop.wait(wait):
            wait = chat_import.EVERY_S
            if app.read_only():  # imports, harvest, rules refresh: all write
                continue
            tidy()
            # the safety net reads the pages the last import wrote; first, since the import
            # below starts a job and the net waits while any job runs
            try:
                health.step("safety_net", app.safety_net_auto, app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(
                    f"keepfold app: the chat safety net failed: {_log_where(e)}; retried in "
                    f"{chat_import.EVERY_S // 60} minutes"
                )
            try:  # facts the owner stated in those chats, saved as about-me guesses
                from keepfold import fact_harvest

                health.step("fact_harvest", lambda: fact_harvest.auto(app), app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(f"keepfold app: saving facts from chats failed: {_log_where(e)}")
            try:
                health.step("chat_import", app.chat_import_auto, app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(f"keepfold app: automatic chat import check failed: {_log_where(e)}")
            try:  # plan v9 item 8: the Keepfold block in agents' rules files follows the core
                health.step("rules_refresh", lambda: ai_apps.refresh_rules(app.entry()), app)
            except Exception as e:  # noqa: BLE001  (the next pass tries again)
                echo(f"keepfold app: rules block refresh failed: {_log_where(e)}")
            passes.run_new(app)  # the night passes, while app.night is on (none yet)

    def updates():  # the quiet update check: a minute after start, then every 6 hours
        wait = UPDATE_FIRST_S
        while not app.stop.wait(wait):
            wait = UPDATE_EVERY_S
            try:
                health.step("updates", app.update_quietly, app, quiet=(update.UpdateError,))
            except Exception as e:  # noqa: BLE001  (offline, GitHub busy: the next check tries)
                echo(f"keepfold app: the update check failed: {_log_where(e)}")
            try:  # G12: the weekly encrypted backup, on the same 6-hourly pass
                health.step("auto_backup", app.auto_backup, app)
            except Exception as e:  # noqa: BLE001  (the next check tries again)
                echo(f"keepfold app: the weekly backup failed: {_log_where(e)}")

    threading.Thread(target=watch, daemon=True, name="keepfold-app-watch").start()
    if safe:  # no import, update, backup, forget or night thread; the idle watch stays
        return srv, app, url
    threading.Thread(target=auto, daemon=True, name="keepfold-app-auto-import").start()
    threading.Thread(target=chats, daemon=True, name="keepfold-app-chat-import").start()
    threading.Thread(target=updates, daemon=True, name="keepfold-app-updates").start()
    if WARM_STATUS:
        app.warm_status()
        if app.entry() is not None:  # the first page: its brain built before the window asks
            threading.Thread(
                target=app.warm_home, daemon=True, name="keepfold-app-warm-home"
            ).start()
    return srv, app, url


def finish(srv: ThreadingHTTPServer, app: App) -> None:
    """After serving: app.json, brain.json and unused uploads go; the ports close."""
    app.finished = True  # first: the watch thread wakes on stop
    app.stop.set()
    if getattr(app, "brain", None) is not None:
        app.brain.close()
    _drop_state(app)
    for uid in list(app.uploads):  # exports added but never imported
        app._drop(uid)
    srv.server_close()


def run(
    root: Path | None, *, open_browser: bool = True, port: int = 0, echo=print, safe: bool = False
) -> None:
    """Serve until Quit, Ctrl+C or 30 minutes with no request and no job."""
    srv, app, url = start(root, port=port, echo=echo, safe=safe)
    if safe:
        echo(vault_format.SAFE_TEXT)
    # the key (?t=) only when the link is the output (--no-open): logs get shared
    echo(f"Keepfold app: {url if not open_browser else url.split('?')[0]}")
    echo("It runs on this computer only. Close it with Quit on the page or Ctrl+C here.")
    if open_browser:
        opener._open(url)
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        finish(srv, app)
