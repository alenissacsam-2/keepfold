"""`run`: starts the app server and builds the window, the tray, the hotkey and the notifier,
then blocks in the window toolkit's loop until Quit. Falls back to the browser app when no
window is possible."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from keepfold import i18n
from keepfold.app import server
from keepfold.secret_rules import log_exc

from . import caption, os_hooks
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
    "_clamp",
    "run",
    "_smoke_deadline",
)


# the AppUserModelID, also on the shortcuts: pins and groups as Keepfold
APP_ID = "Keepfold.Learner"
SIZE, MIN_SIZE = (1200, 800), (640, 480)
# the ground behind a window until the page paints: the page ground, --ground in
# web/src/shell/tokens.css (light, and the dark box); tests/test_desktop_login_notify.py keeps the
# two in step
LIGHT_GROUND, DARK_GROUND = "#fae5d9", "#09080c"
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


def _work_areas(webview) -> list[tuple[int, int, int, int]]:
    """Each screen's (x, y, width, height); on Windows the main screen is its work area
    (the taskbar left out)."""
    areas = [(s.x, s.y, s.width, s.height) for s in webview.screens]
    if sys.platform == "win32" and areas:
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
            i = next((i for i, a in enumerate(areas) if a[:2] == (0, 0)), 0)
            areas[i] = (r.left, r.top, r.right - r.left, r.bottom - r.top)
    return areas


def _clamp(geom: dict, areas: list[tuple[int, int, int, int]]) -> dict:
    """The size no bigger than the screen's work area and the place inside it, so a restored
    window never spills past the screen's bottom or edge (a saved place on a smaller or
    rearranged screen, or the taskbar's strip)."""
    if not areas:
        return geom
    x, y = geom.get("x"), geom.get("y")

    def holds(a) -> bool:
        return x is not None and a[0] <= x < a[0] + a[2] and a[1] <= y < a[1] + a[3]

    ax, ay, aw, ah = next((a for a in areas if holds(a)), areas[0])
    out = {**geom, "width": min(geom["width"], aw), "height": min(geom["height"], ah)}
    if x is not None:
        out["x"] = max(ax, min(x, ax + aw - out["width"]))
        out["y"] = max(ay, min(y, ay + ah - out["height"]))
    return out


def _geometry(webview) -> dict:
    """The remembered size, and place while it is still on a screen (a monitor may be gone)."""
    w = load_state().get("window")
    out = {"width": SIZE[0], "height": SIZE[1]}
    try:
        width, height, x, y = (int(w[k]) for k in ("width", "height", "x", "y"))
    except KeyError, TypeError, ValueError:
        return _clamp(out, _work_areas(webview))
    if width >= MIN_SIZE[0] and height >= MIN_SIZE[1]:
        out.update(width=width, height=height)
    if any(
        s.x <= x < s.x + s.width - 100 and s.y <= y < s.y + s.height - 100 for s in webview.screens
    ):
        out.update(x=x, y=y)
    return _clamp(out, _work_areas(webview))


def _no_window_fallback(root, error, *, hidden: bool, port: int, echo, smoke: bool) -> None:
    """No window is possible: say why, then run the browser app (nothing when hidden, at login)."""
    echo(f"Keepfold app: no app window ({type(error).__name__}: {error}); using the browser")
    if smoke:
        raise SystemExit(1) from None
    if not hidden:  # at login: no browser tab nobody asked for
        server.run(root, port=port, echo=echo)


def _add_tray_and_logout_watch(d: Desktop, echo) -> None:
    """The tray icon, the logout watch and the Windows lock and sleep watch; each is optional
    and its absence is noted."""
    try:
        d.tray = _tray(d)
    except Exception as e:  # noqa: BLE001  (no tray: closing the window quits)
        echo(f"Keepfold app: no tray icon ({type(e).__name__}: {e})")
    try:
        d.logout_watch = os_hooks._watch_logout(d.quit)
    except Exception as e:  # noqa: BLE001  (no pyobjc or gi: the OS ends the app as before)
        echo(f"Keepfold app: logout is not watched ({type(e).__name__}: {e})")
    try:  # Windows locking or sleeping relocks the Private switch
        d.session_watch = os_hooks._watch_session(d.app.lock)
    except Exception:  # noqa: BLE001  (no pythonnet or SystemEvents: the switch relocks on idle)
        log_exc()


def _create_windows(d: Desktop, webview, url: str, *, hidden: bool):
    """The main window and the hidden quick-capture box, with the handlers that keep Keepfold in
    the tray. Returns the main window's events."""
    d.win = webview.create_window(
        "Keepfold",
        url,
        hidden=hidden,
        min_size=MIN_SIZE,
        background_color=caption.ground(),  # the saved (or guessed) sky phase's top stop
        text_select=True,
        js_api=caption.SkyApi(lambda: d.win),
        **_geometry(webview),
    )
    ev = d.win.events

    def dress() -> None:  # a caption bar with no icon or title, in the sky's colour
        caption.bare(d.win)
        caption.tint(d.win, caption.saved_phase())

    ev.loaded += dress
    ev.closing += d.closing
    ev.minimized += d.minimized
    ev.maximized += lambda: setattr(d, "state", "maximized")
    ev.restored += lambda: setattr(d, "state", "normal")
    parts = urlsplit(url)  # quick capture's box: made now, hidden, shown by the hotkey
    d.box = webview.create_window(
        "Quick capture",
        f"{parts.scheme}://{parts.netloc}/capture?t={d.app.token}",
        hidden=True,
        frameless=True,
        on_top=True,
        resizable=False,
        easy_drag=False,  # a drag in the text field selects text; the header's drag region moves it
        width=BOX[0],
        height=BOX[1],
        background_color=window_ground(),
    )
    d.box.events.closing += d.box_closing
    d.sleep_later(d.box)  # hidden until the first press: no awake renderer meanwhile
    return ev


def _start_hotkey(d: Desktop, echo) -> None:
    """Quick capture's global hotkey; on a Mac it is registered here, on the main thread."""
    try:
        d.hotkey = _hotkey(d.capture)
        if d.hotkey is not None:
            d.hotkey.start()
            d.refresh_tray()  # its Quick capture text names the key
    except Exception as e:  # noqa: BLE001  (no Carbon: the tray's Quick capture still works)
        d.hotkey = None
        echo(f"Keepfold app: no quick capture key ({type(e).__name__}: {e})")


def _watch_how_started(d: Desktop, hidden: bool, echo) -> None:
    """A hidden start sleeps the page until the window is first opened; a Mac login item (which
    passes no --hidden) is told apart from a launch by the user."""
    if hidden:  # Start with Windows: the page sleeps until the window is first opened
        d.sleep_later()
        return
    from keepfold import app_bundle

    if app_bundle._mac_app():  # its login item passes no --hidden: tell from the launch
        try:
            d.launch_watch = os_hooks._when_launched(d.launched)
        except Exception as e:  # noqa: BLE001  (no pyobjc: the window shows)
            echo(f"Keepfold app: a login start is not told apart ({e})")


def _start_window_threads(d: Desktop, hidden: bool, smoke: bool, echo) -> None:
    """The thread that ends the window at Quit, and the smoke check or first-load watch."""
    threading.Thread(target=d.end, daemon=True, name="keepfold-end").start()
    if smoke:
        threading.Thread(target=d.smoke, args=(echo,), daemon=True, name="keepfold-smoke").start()
    elif not hidden and sys.platform != "win32":  # WebView2 failing raises below instead
        threading.Thread(
            target=d.watch_first_load, args=(echo,), daemon=True, name="keepfold-first-load"
        ).start()


def _serve_windows(d: Desktop, webview, url: str, *, hidden: bool, smoke: bool, echo) -> None:
    """Build the windows and block this (main) thread in the toolkit's loop until they close."""
    ev = _create_windows(d, webview, url, hidden=hidden)
    _start_hotkey(d, echo)
    _watch_how_started(d, hidden, echo)
    menu = {}
    if d.tray is None and sys.platform != "win32":
        menu = {"menu": _window_menu(d, webview.menu)}
        ev.closed += d.quit  # the hidden box would keep webview.start running
    _start_window_threads(d, hidden, smoke, echo)
    webview.start(icon=str(_window_icon()), **menu)


def _stop_everything(d: Desktop, srv, app, *, smoke: bool) -> None:
    """After the window loop: stop the hotkey, the server and the tray, and clean up."""
    app.stop.set()
    if d.hotkey is not None:
        d.hotkey.stop()
    if d.session_watch is not None:
        try:
            d.session_watch()  # unsubscribe from SystemEvents
        except Exception:  # noqa: BLE001  (the process ends next)
            log_exc()
    srv.shutdown()
    if d.tray is not None:
        d.tray.stop()
    server.finish(srv, app)
    if smoke:
        _smoke_deadline(False)


def run(
    root: Path | None, *, hidden: bool = False, port: int = 0, echo=print, smoke: bool = False
) -> None:
    """The desktop app until Quit; `hidden` starts it in the tray (Start with Windows). With no
    window possible, the browser app as `keepfold app` runs it (nothing when hidden). `smoke`:
    Desktop.smoke, then exit 1 unless it passed; no first-run Start at login."""
    try:
        webview = _webview()
    except Exception as e:  # noqa: BLE001  (ImportError, pythonnet's errors, no WebView2)
        _no_window_fallback(root, e, hidden=hidden, port=port, echo=echo, smoke=smoke)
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
    _add_tray_and_logout_watch(d, echo)
    notes = Notifier(app, d.notify)
    app.jobs.on_end = notes.job_ended
    threading.Thread(target=notes.loop, args=(echo,), daemon=True, name="keepfold-notify").start()
    echo(f"Keepfold app: {url.split('?')[0]}")  # never the key (?t=): stdout may be a shared log
    echo(i18n.t("Closing the window keeps Keepfold in the tray; Quit there stops it."))
    try:
        _serve_windows(d, webview, url, hidden=hidden, smoke=smoke, echo=echo)
    except Exception as e:  # noqa: BLE001  (WebView2 failed to start: the page in the browser)
        echo(f"Keepfold app: the window failed ({type(e).__name__}: {e}); using the browser")
        d.win = None
        if not hidden and not smoke:
            d.show()
        app.stop.wait()  # the tray's Open Keepfold now opens the browser
    finally:
        _stop_everything(d, srv, app, smoke=smoke)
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
