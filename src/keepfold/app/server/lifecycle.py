"""Starting and stopping the app: the connection-capped server class, the server and its
`app.json` state file, the watch and auto-import threads, a second launch finding the running
app, and `run`, which serves until Quit."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit

from keepfold import atomic, i18n, localstate, ownerfile, update, vault_format
from keepfold.app import actions, news
from keepfold.app_running import running_url, state_file
from keepfold.secret_rules import log_exc as _log_exc

from . import opener
from .application import App
from .http_handler import _handler
from .loops import auto, bot, chats, routines, updates, watch
from .web import HOST

__all__ = (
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
    "open_browser",
    "page_id",
    "page_link",
    "nonce_link",
    "_ask_shown",
    "start_url",
    "start_migrations",
    "_warm",
    "start",
    "finish",
    "run",
)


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

    # the listen backlog: socketserver's default 5 refuses a burst (a page load fires about 12
    # requests at once; a busy handler starves the accept loop) with ConnectionRefused; 64 queues it
    request_queue_size = 64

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


def _save_state(app: App) -> None:
    """~/.keepfold/app.json {port, token, wake_token, ls, pid}, owner-only: a second launch finds
    this app. Both keys hold the WAKE token (`token` stays for an older MCP server's brain
    fallback); the session token is never written anywhere. `ls`: this app reads the
    local-state pointer (keepfold.localstate), which the mover asks an app for."""
    p = state_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    # owner-only: atomic.replace's temp file is 0600 (POSIX); `secure` sets the Windows ACL
    state = {
        "port": app.port,
        "token": app.wake_token,
        "wake_token": app.wake_token,
        "ls": localstate.PROTOCOL,
    }
    # the temp file is secured while it is empty, so the key never sits in a file others can read
    atomic.replace(
        p, json.dumps({**state, "pid": os.getpid()}), newline=None, prepare=ownerfile.secure
    )
    ownerfile.secure(p)  # no-op when the rename kept the temp's owner-only permissions


def _drop_state(app: App) -> None:
    """Remove app.json when it is this app's. The file is renamed aside first, so what is read
    is what was at the path and nothing another app writes meanwhile is deleted; one that is not
    ours goes back unless a newer file is already there."""
    p = state_file()
    mine = p.with_name(f".{p.name}.{secrets.token_hex(4)}.drop")
    try:
        p.replace(mine)  # app.json is not a vault file
    except OSError:
        return
    try:
        ours = json.loads(mine.read_text(encoding="utf-8")).get("wake_token") == app.wake_token
    except OSError, ValueError, AttributeError:
        ours = False
    if not ours:
        with contextlib.suppress(OSError):  # link fails when a newer app.json is there
            os.link(mine, p)
    mine.unlink(missing_ok=True)


def show_window(url: str, page: str = "") -> bool:
    """Ask the app at `url` (from running_url) to bring its window up, on page `page` (an id)
    when given; False when it has no window (the browser app) or does not answer."""
    return _ask_shown(url, "/api/window/show", body={"read": page} if page else None)


def show_capture(url: str) -> bool:
    """Ask the app at `url` to show its quick capture box; False as for show_window."""
    return _ask_shown(url, "/api/window/capture")


def open_browser(url: str, page: str = "") -> bool:
    """Ask the app at `url` to open its own page in the browser (it mints the single-use link
    itself; none crosses this call), on page `page` (an id) when given; False when it does not
    answer."""
    return _ask_shown(url, "/api/window/open-browser", "opened", {"read": page} if page else None)


def page_id(body: dict) -> str:
    """The `read` page id of a window request, "" when absent; ValueError when it is no id."""
    pid = body.get("read")
    if pid is None:
        return ""
    if not isinstance(pid, str) or not pid or len(pid) > 200:
        raise ValueError("Pick a page.")
    return pid


def page_link(url: str, page: str) -> str:
    """`url` with its fragment set to `#read=<page>` (the id only, URL-quoted): the reader opens
    that page once the app has loaded (web/src/dash/App.tsx)."""
    return urlunsplit(urlsplit(url)._replace(fragment="read=" + quote(page, safe="")))


def nonce_link(app: App, url: str) -> str:
    """`url` (from start_url) with its `?t=` session key swapped for a launch nonce: what the
    browser is opened with, so no usable key sits in a command line or the history."""
    u = urlsplit(url)
    return urlunsplit(u._replace(query=urlencode({"o": app.mint_nonce()})))


def _ask_shown(url: str, path: str, key: str = "shown", body: dict | None = None) -> bool:
    import http.client

    u = urlsplit(url)
    token = (parse_qs(u.query).get("t") or [""])[0]
    c = http.client.HTTPConnection(HOST, u.port, timeout=10)
    try:
        c.request(
            "POST",
            path,
            body=json.dumps(body or {}).encode(),
            headers={
                "Host": u.netloc,
                "X-Keepfold-Token": token,
                "Content-Type": "application/json",
            },
        )
        r = c.getresponse()
        return r.status == 200 and json.loads(r.read()).get(key) is True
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
    """`migrations.ensure` as a job when the vault's stamp has steps left (or none yet,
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
        ok = after.status == "current" and not after.pending
        if ok:  # after the format steps, never beside them
            _move_state(root, job.say)
        return {"ok": ok}

    return app.jobs.start("Upgrading the notes", "status", run)


def _move_state(root: Path, say) -> dict | None:
    """`localstate_move.auto` when this vault's own stores still sit in the vault folder (or an
    older Keepfold wrote some back), as part of a job; its answer, else None."""
    from keepfold import localstate_move

    if not localstate_move.needed(root):
        return None
    return localstate_move.auto(root, say=say)


def start_local_move(app: App) -> dict | None:
    """The move of this computer's stores out of the vault folder as an app job, when there is
    one to do (`start_migrations` did it itself when it started a job). Nothing in a source
    checkout; a refusal is tried again an hour later at the earliest."""
    from keepfold import localstate_move

    root = app.root
    if not localstate_move.needed(root) or vault_format.state(root).status != "current":
        return None

    def run(job) -> dict:
        got = localstate_move.auto(root, say=job.say)
        job.say(got["message"] or got["state"])
        return {"ok": got["state"] not in ("refused", "busy")}

    return app.jobs.start("Moving this computer's data out of the vault", "status", run)


def _warm(root: Path | None) -> None:
    """The app's first search does not wait on the model: it loads at start, as the MCP
    server's does after its handshake (never a download; off in tests, WARM_EMBEDDER)."""
    from keepfold import mcp_server

    if mcp_server.WARM_EMBEDDER:
        mcp_server._warm_embedder(root)


def _quietly(step, *args) -> None:
    """Run one start-up step and return what it returns. A failure is logged (type and place
    only) and the app starts anyway: each step is something the app can do without (a failed
    step returns None)."""
    try:
        return step(*args)
    except Exception:  # noqa: BLE001  (the step's own fallback is noted where it is passed)
        _log_exc()
        return None


def _sweep_tmp(app: App) -> None:
    """Temp files a killed writer left in the vault's folders (older than an hour)."""
    app._vault().sweep_tmp()


def _start_lan(app: App) -> None:
    """The same-network listener, when `sync.lan.listen` is on and this device is on the list;
    otherwise nothing opens. The Devices page starts and stops it when the switch changes."""
    from keepfold.sync.lan import server

    server.start_if_enabled(app._vault())


def _start_brain(app: App, safe: bool) -> None:
    """The brain port, up while the app runs: with a vault it is that vault's brain (a running
    `keepfold brain` is asked to yield first, up to 10 s); without one the window-level
    listener. No lock to be had: no brain, and the hooks use the one that has it."""
    from keepfold.app import brain

    has = app.root is not None and (app.root / ".keepfold").is_dir()
    if safe:
        return
    try:
        # protocol 1 is keyed by the wake token (app.json's `token`); it goes in 1.2
        vault = app.root if has else None
        app.brain = brain.Brain(app.wake_token, root=lambda: app.root, vault=vault)
    except brain.BrainHeld:  # not a failure: the hooks use the brain that holds the vault
        print(
            "keepfold app: another Keepfold brain holds this vault, so this app runs without its "
            "own (the prompt hook uses that one)",
            file=sys.stderr,
        )


def _sweep_snapshots() -> None:
    """Delete a crashed backup's plain database copies, a day old."""
    from keepfold import backup

    backup.sweep_snapshots()


def _migrate_login(app: App) -> None:
    actions.migrate_login(app.root if app.entry() else None)


def _bind_server(root: Path | None, port: int) -> tuple[ThreadingHTTPServer, App]:
    """The server on `port`, else on PORT if it is free, else on any free port."""
    try:
        return make_server(root, port or PORT)
    except OSError as e:
        if port:
            raise SystemExit(
                f"Port {port} is in use or not allowed ({e.strerror or e}). Pick "
                "another, or leave --port out for a free one."
            ) from None
        return make_server(root, 0)  # PORT is taken (a second Keepfold, another program)


def _start_steps(app: App, safe: bool) -> None:
    """The start-up work besides the server itself; each step may fail on its own."""
    _quietly(_start_brain, app, safe)
    _quietly(_sweep_snapshots)
    _quietly(news.start)  # a fresh install remembers this version, so it shows no What's new
    _quietly(_migrate_login, app)  # Start at login stays as it was if this fails
    if app.entry() is not None and not safe:
        # the format migrations are the app's first job (a backup, the steps, the stamp last),
        # only when the vault needs them; a source checkout only stamps, so a dev run never
        # upgrades a real vault. A too-new or busy vault is tried again at the next start.
        if _quietly(start_migrations, app) is None:  # else its job moves the stores at its end
            _quietly(start_local_move, app)
        _quietly(_sweep_tmp, app)
        _quietly(_start_lan, app)
        threading.Thread(
            target=_warm, args=(app.root,), daemon=True, name="keepfold-app-embedder"
        ).start()


def _start_threads(srv, app: App, idle: bool, echo, safe: bool) -> None:
    """The watch thread and, unless `safe`, the import, update and warm-up threads."""
    threading.Thread(
        target=watch, args=(app, srv, idle, echo), daemon=True, name="keepfold-app-watch"
    ).start()
    if safe:  # no import, update, backup, forget or night thread; the idle watch stays
        return
    threading.Thread(
        target=auto, args=(app, echo), daemon=True, name="keepfold-app-auto-import"
    ).start()
    threading.Thread(
        target=chats, args=(app, echo), daemon=True, name="keepfold-app-chat-import"
    ).start()
    threading.Thread(
        target=routines, args=(app, echo), daemon=True, name="keepfold-app-routines"
    ).start()
    threading.Thread(target=bot, args=(app, echo), daemon=True, name="keepfold-app-bot").start()
    threading.Thread(
        target=updates, args=(app, echo), daemon=True, name="keepfold-app-updates"
    ).start()
    if WARM_STATUS:
        app.warm_status()
        threading.Thread(
            target=app.warm_routes, daemon=True, name="keepfold-app-warm-routes"
        ).start()
        if app.entry() is not None:  # the first page: its brain built before the window asks
            threading.Thread(
                target=app.warm_home, daemon=True, name="keepfold-app-warm-home"
            ).start()


def start(
    root: Path | None, *, port: int = 0, echo=print, idle: bool = True, safe: bool = False
) -> tuple[ThreadingHTTPServer, App, str]:
    """The app's server, app.json and its watch and auto-import threads, not yet serving: the
    caller runs `srv.serve_forever` and then `finish`. `idle`: stop after 30 minutes with no
    request and no job (the browser app; the desktop app runs until Quit). No `port`: PORT if
    it is free, else any free one. `safe` (`keepfold app --safe`): the vault refuses every
    write (vault_format.SAFE), no brain port, and no watcher, import, update, backup or night
    thread starts; the pages, backup and export still work."""
    if safe:
        vault_format.SAFE = True
        os.environ["KEEPFOLD_NO_BRAIN"] = "1"  # this process (and its children) only
    srv, app = _bind_server(root, port)
    app.echo = echo
    url = start_url(app)
    try:
        _save_state(app)
    except OSError:  # no single-instance file: a second launch starts its own app
        _log_exc()
    _start_steps(app, safe)
    _start_threads(srv, app, idle, echo, safe)
    return srv, app, url


def finish(srv: ThreadingHTTPServer, app: App) -> None:
    """After serving: app.json, brain.json and unused uploads go; the ports close."""
    app.finished = True  # first: the watch thread wakes on stop
    app.stop.set()
    from keepfold.sync.lan import server

    server.stop()
    if getattr(app, "brain", None) is not None:
        app.brain.close()
    _drop_state(app)
    for uid in list(app.uploads):  # exports added but never imported
        app._drop(uid)
    srv.server_close()


def _stop_at_eof(srv: ThreadingHTTPServer) -> None:
    with contextlib.suppress(OSError, ValueError):
        while sys.stdin.buffer.read(4096):
            pass  # nothing is expected; only the end matters
    srv.shutdown()


def run(
    root: Path | None,
    *,
    open_browser: bool = True,
    port: int = 0,
    echo=print,
    safe: bool = False,
    exit_with_stdin: bool = False,
    page: str = "",
) -> None:
    """Serve until Quit, Ctrl+C, 30 minutes with no request and no job, or (`exit_with_stdin`,
    for `keepfold remote app`) stdin reaching EOF, which is the ssh session ending. `page`: a
    page id the opened browser lands on (the shell's search, Enter)."""
    srv, app, url = start(root, port=port, echo=echo, safe=safe)
    if exit_with_stdin:
        threading.Thread(
            target=_stop_at_eof, args=(srv,), daemon=True, name="keepfold-app-stdin"
        ).start()
    if safe:
        echo(vault_format.SAFE_TEXT)
    # the key (?t=) only when the link is the output (--no-open): logs get shared
    echo(f"Keepfold app: {url if not open_browser else url.split('?')[0]}")
    echo(i18n.t("It runs on this computer only. Close it with Quit on the page or Ctrl+C here."))
    if open_browser:
        opener._open(nonce_link(app, page_link(url, page) if page else url))
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        finish(srv, app)
