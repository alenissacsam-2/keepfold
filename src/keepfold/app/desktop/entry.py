"""`run`: starts the app server and builds the window, the tray, the hotkey and the notifier,
then blocks in the window toolkit's loop until Quit. Falls back to the browser app when no
window is possible."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from keepfold.app import server

from . import os_hooks
from .hotkeys import _hotkey
from .notifier import Notifier
from .os_hooks import _hold
from .settings import load_state
from .tray import _tray, _window_icon, _window_menu
from .window import BOX, Desktop

__all__ = (
    "APP_ID",
    "SIZE",
    "MIN_SIZE",
    "LIGHT_GROUND",
    "DARK_GROUND",
    "SMOKE_DEADLINE_S",
    "_webview",
    "window_ground",
    "_geometry",
    "run",
    "_smoke_deadline",
)


# the AppUserModelID, also on the shortcuts: pins and groups as Keepfold
APP_ID = "Keepfold.Learner"
SIZE, MIN_SIZE = (1200, 800), (640, 480)
# the ground behind a window until the page paints: the page ground, --color-kraft in theme.css
# (light, and the dark box); tests/test_desktop.py keeps the two in step
LIGHT_GROUND, DARK_GROUND = "#ddd6c9", "#1b1917"
SMOKE_DEADLINE_S = 180  # a check stuck past this dumps every thread's stack and exits 1


def _webview():
    """pywebview drawing with Edge WebView2, or an exception that says why not."""
    import webview

    if sys.platform == "win32":  # webview.guilib is None until start(); initialize() is reused
        if webview.initialize().renderer != "edgechromium":  # MSHTML cannot run the app page
            raise RuntimeError("the Microsoft Edge WebView2 Runtime is not installed")
    return webview


def window_ground() -> str:
    """The colour both windows paint before the page does: the dark box when the OS is in its dark
    theme (Windows: HKCU AppsUseLightTheme is 0), else kraft. The page's own choice of theme (the
    toggle, kept in localStorage) cannot be known before it loads, so a user who overrides the OS
    sees this colour for a frame."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows"
                r"\CurrentVersion\Themes\Personalize",
            ) as k:
                if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0:
                    return DARK_GROUND
        except OSError:  # no such value (an old Windows): light
            pass
    return LIGHT_GROUND


def _geometry(webview) -> dict:
    """The remembered size, and place while it is still on a screen (a monitor may be gone)."""
    w = load_state().get("window")
    out = {"width": SIZE[0], "height": SIZE[1]}
    try:
        width, height, x, y = (int(w[k]) for k in ("width", "height", "x", "y"))
    except KeyError, TypeError, ValueError:
        return out
    if width >= MIN_SIZE[0] and height >= MIN_SIZE[1]:
        out.update(width=width, height=height)
    if any(
        s.x <= x < s.x + s.width - 100 and s.y <= y < s.y + s.height - 100 for s in webview.screens
    ):
        out.update(x=x, y=y)
    return out


def run(
    root: Path | None, *, hidden: bool = False, port: int = 0, echo=print, smoke: bool = False
) -> None:
    """The desktop app until Quit; `hidden` starts it in the tray (Start with Windows). With no
    window possible, the browser app as `keepfold app` runs it (nothing when hidden). `smoke`:
    Desktop.smoke, then exit 1 unless it passed; no first-run Start at login."""
    try:
        webview = _webview()
    except Exception as e:  # noqa: BLE001  (ImportError, pythonnet's errors, no WebView2)
        echo(f"Keepfold app: no app window ({type(e).__name__}: {e}); using the browser")
        if smoke:
            raise SystemExit(1) from None
        if not hidden:  # at login: no browser tab nobody asked for
            server.run(root, port=port, echo=echo)
        return
    if smoke:
        _smoke_deadline(True)
    # before any window: the taskbar shows and pins Keepfold, not Python
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    srv, app, url = server.start(root, port=port, echo=echo, idle=False)
    d = app.desktop = Desktop(app, url)
    d.fresh = hidden
    _hold(not hidden)
    threading.Thread(
        target=srv.serve_forever,
        kwargs={"poll_interval": 0.5},
        daemon=True,
        name="keepfold-app-http",
    ).start()
    try:
        d.tray = _tray(d)
    except Exception as e:  # noqa: BLE001  (no tray: closing the window quits)
        echo(f"Keepfold app: no tray icon ({type(e).__name__}: {e})")
    try:
        d.logout_watch = os_hooks._watch_logout(d.quit)
    except Exception as e:  # noqa: BLE001  (no pyobjc or gi: the OS ends the app as before)
        echo(f"Keepfold app: logout is not watched ({type(e).__name__}: {e})")
    notes = Notifier(app, d.notify)
    app.jobs.on_end = notes.job_ended
    threading.Thread(target=notes.loop, args=(echo,), daemon=True, name="keepfold-notify").start()
    echo(f"Keepfold app: {url.split('?')[0]}")  # never the key (?t=): stdout may be a shared log
    echo("Closing the window keeps Keepfold in the tray; Quit there stops it.")
    try:
        d.win = webview.create_window(
            "Keepfold",
            url,
            hidden=hidden,
            min_size=MIN_SIZE,
            background_color=window_ground(),
            **_geometry(webview),
        )
        ev = d.win.events
        ev.closing += d.closing
        ev.minimized += d.minimized
        ev.maximized += lambda: setattr(d, "state", "maximized")
        ev.restored += lambda: setattr(d, "state", "normal")
        parts = urlsplit(url)  # quick capture's box: made now, hidden, shown by the hotkey
        d.box = webview.create_window(
            "Quick capture",
            f"{parts.scheme}://{parts.netloc}/capture?t={app.token}",
            hidden=True,
            frameless=True,
            on_top=True,
            resizable=False,
            width=BOX[0],
            height=BOX[1],
            background_color=window_ground(),
        )
        d.box.events.closing += d.box_closing
        d.sleep_later(d.box)  # hidden until the first press: no awake renderer meanwhile
        try:
            d.hotkey = _hotkey(d.capture)
            if d.hotkey is not None:  # on a Mac: here, on the main thread
                d.hotkey.start()
                d.refresh_tray()  # its Quick capture text names the key
        except Exception as e:  # noqa: BLE001  (no Carbon: the tray's Quick capture still works)
            d.hotkey = None
            echo(f"Keepfold app: no quick capture key ({type(e).__name__}: {e})")
        if hidden:  # Start with Windows: the page sleeps until the window is first opened
            d.sleep_later()
        else:
            from keepfold import app_bundle

            if app_bundle._mac_app():  # its login item passes no --hidden: tell from the launch
                try:
                    d.launch_watch = os_hooks._when_launched(d.launched)
                except Exception as e:  # noqa: BLE001  (no pyobjc: the window shows)
                    echo(f"Keepfold app: a login start is not told apart ({e})")
        menu = {}
        if d.tray is None and sys.platform != "win32":
            menu = {"menu": _window_menu(d, webview.menu)}
            ev.closed += d.quit  # the hidden box would keep webview.start running
        threading.Thread(target=d.end, daemon=True, name="keepfold-end").start()
        if smoke:
            threading.Thread(
                target=d.smoke, args=(echo,), daemon=True, name="keepfold-smoke"
            ).start()
        elif not hidden and sys.platform != "win32":  # WebView2 failing raises below instead
            threading.Thread(
                target=d.watch_first_load, args=(echo,), daemon=True, name="keepfold-first-load"
            ).start()
        # blocks this (main) thread until the window is destroyed
        webview.start(icon=str(_window_icon()), **menu)
    except Exception as e:  # noqa: BLE001  (WebView2 failed to start: the page in the browser)
        echo(f"Keepfold app: the window failed ({type(e).__name__}: {e}); using the browser")
        d.win = None
        if not hidden and not smoke:
            d.show()
        app.stop.wait()  # the tray's Open Keepfold now opens the browser
    finally:
        app.stop.set()
        if d.hotkey is not None:
            d.hotkey.stop()
        srv.shutdown()
        if d.tray is not None:
            d.tray.stop()
        server.finish(srv, app)
        if smoke:
            _smoke_deadline(False)
    if smoke and not d.smoke_ok:
        raise SystemExit(1)


def _smoke_deadline(on: bool) -> None:
    """`--smoke` only: a check stuck anywhere, even before the window, writes every thread's
    stack to stderr (the app log) and exits 1 after SMOKE_DEADLINE_S, so CI fails with the
    cause instead of hanging until its job timeout. faulthandler's watchdog needs no GIL."""
    import faulthandler

    try:
        if on:
            faulthandler.dump_traceback_later(SMOKE_DEADLINE_S, exit=True, file=sys.stderr)
        else:
            faulthandler.cancel_dump_traceback_later()
    except AttributeError, ValueError, OSError:  # a stderr with no fileno: no deadline
        pass
