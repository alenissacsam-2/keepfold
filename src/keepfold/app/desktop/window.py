"""The `Desktop` object: the main window and the quick-capture box (show, hide, sleep, quit), the
relations between them and the tray, and the release build's `--smoke` check."""

from __future__ import annotations

import json
import sys
import threading

from keepfold.app import server
from keepfold.i18n import t
from keepfold.secret_rules import log_exc

from . import notifier, os_hooks, settings
from .hotkeys import Hotkey
from .os_hooks import _app_terminating, _hide, _hold, _native, _place, _place_box_mac, _show, _sleep
from .settings import autostart_state, save_state

__all__ = (
    "SLEEP_S",
    "BOX",
    "BOX_MAX",
    "SMOKE_LOAD_S",
    "SMOKE_SHOW_S",
    "FIRST_LOAD_S",
    "Desktop",
)


SLEEP_S = 60  # this long in the tray, the page sleeps (WebView2's TrySuspendAsync)
BOX = (560, 120)  # the quick-capture box, CSS px
BOX_MAX = 440  # its height with the `?` hits listed
# `--smoke` (release-apps.yml): wait this long for the page to load, then keep the window up this
# long for CI's screenshot
SMOKE_LOAD_S, SMOKE_SHOW_S = 60, 15
FIRST_LOAD_S = 60  # Mac/Linux: a shown start whose page has not loaded by then uses the browser


class Desktop:
    """One running app's window and tray icon (threads: see the module doc)."""

    def __init__(self, app, url: str):
        self.app, self.url = app, url
        self.win = self.tray = None
        self.session_watch = None  # unsubscribes the Windows lock and sleep watch (entry)
        self.box = None  # the quick-capture box: a second window, made once, shown and hidden
        self.box_h = BOX[1]  # its height now (size_box)
        self.box_up = False  # the box is shown (a resize would show a hidden window)
        self.hotkey: Hotkey | None = None
        self.quitting, self.state = False, "normal"  # normal | minimized | maximized
        self.fresh = False  # started hidden and never shown: the first show loads start_url
        self.smoke_ok = False

    def show(self, frag: str = "") -> bool:
        """Bring the window up (Open Keepfold, a second launch); with no window, the browser.
        The page is the one for now (server.start_url: Tonight in the evening) in a new tab or
        on the first show after a hidden start; a window already seen keeps its page. `frag`
        ("#read=<id>", `open_page`): the window's hash is set to it (`_go`)."""
        if self.win is None:
            self.app.open_in_browser(
                server.start_url(self.app) if not frag else self._dash_url(frag)
            )
            return True
        _hold(True)
        if frag:
            self._go(frag)
        elif self.fresh:
            self.fresh = False
            self.win.load_url(server.start_url(self.app))
        if not _native(self.win, _show):
            self.win.show()
        if self.state == "minimized":
            self.win.restore()
        return True

    def watch_first_load(self, echo=print, wait: float = FIRST_LOAD_S) -> None:
        """Mac/Linux, a shown start: a window whose page never loads (GTK or Cocoa failing
        quietly, as a bad icon did) leaves the page in the browser, so the app is never
        a process with no window. The tray, or Quit on the page, still quits."""
        w = self.win
        if w is None or w.events.loaded.wait(wait) or self.app.stop.is_set():
            return
        echo("Keepfold app: the window did not open; using the browser")
        self.app.open_in_browser(server.start_url(self.app))

    def closing(self) -> bool:
        """The window's X (pywebview's closing event; False cancels the close): remember its
        place and hide it, Keepfold stays in the tray. Quit, a shutdown or no tray closes it."""
        if self.state == "normal":
            try:
                save_state("window", _place(self.win))
            except Exception:  # noqa: BLE001  (a place not remembered never blocks closing)
                log_exc()
        if self.quitting or self.tray is None or os_hooks._shutting_down():
            return True
        if self._mac_quit():
            return False
        # hidden from another thread: this handler runs on the GUI thread inside FormClosing
        threading.Thread(target=self.hide, daemon=True, name="keepfold-hide").start()
        return False

    def hide(self) -> None:
        """To the tray; SLEEP_S later, still there, its page sleeps: WebView2 pauses its
        timers and animations and lets Windows take the renderer's memory back, and wakes it
        when the window shows."""
        _hold(False)
        if _native(self.win, _hide):
            self.sleep_later()
        else:
            self.win.hide()

    def capture(self) -> bool:
        """The hotkey or the tray's Quick capture: show the box, its input focused."""
        if self.box is None:
            return False
        if sys.platform == "darwin":
            try:
                _place_box_mac(self.box)
            except Exception:  # noqa: BLE001  (shown where it was rather than not at all)
                log_exc()
        if not _native(self.box, os_hooks._show_box):
            self.box.show()
        self.box_up = True
        return True

    def _go(self, frag: str, path: str = "/") -> None:
        """The window to the dashboard address `frag`. A page already loaded only gets the hash
        (its hashchange opens the reader or the page: no reload, nothing redrawn); one never
        loaded, or one that cannot run script, loads the address."""
        w, fresh, self.fresh = self.win, self.fresh, False
        if not fresh:
            try:
                w.evaluate_js("location.hash = " + json.dumps(frag))
                return
            except Exception:  # noqa: BLE001  (a page that cannot be told is loaded instead)
                log_exc()
        w.load_url(self._dash_url(frag, path))

    def _dash_url(self, frag: str, path: str = "/") -> str:
        return f"http://{server.HOST}:{self.app.port}{path}?t={self.app.token}{frag}"

    def open_page(self, pid: str) -> bool:
        """The box's hit: the dashboard opens that page's reader (the hash only, no reload);
        the dashboard reads `#read=<id>` once its pages are in."""
        from urllib.parse import quote

        return self.show("#read=" + quote(pid, safe=""))

    def size_box(self, h: int) -> bool:
        """The box's height to `h` CSS px, between BOX's and BOX_MAX; its top edge stays
        (pywebview's default fix point). Only while shown: SetWindowPos would show a hidden
        window. False: no box, hidden, or a backend that cannot resize (the list scrolls then)."""
        if self.box is None:
            return False
        h = max(BOX[1], min(h, BOX_MAX))
        try:
            if not self.box_up:
                return False
            if h != self.box_h:
                self.box.resize(BOX[0], h)
                self.box_h = h
            return True
        except Exception:  # noqa: BLE001  (a backend without resize: the list scrolls)
            log_exc()
            return False

    def hide_box(self) -> bool:
        """Esc, Enter's saved line or the box losing focus: hide it (its text stays); SLEEP_S
        later, still hidden, its page sleeps as the main window's does. A grown box shrinks
        back first (while shown), so the next show centres the one size."""
        if self.box is None:
            return False
        if self.box_h != BOX[1]:
            self.size_box(BOX[1])
        if _native(self.box, _hide):
            self.sleep_later(self.box)
        else:
            self.box.hide()
        self.box_up = False
        return True

    def box_closing(self) -> bool:
        """Alt+F4 on the box hides it; only Quit closes it."""
        if self.quitting:
            return True
        if not self._mac_quit():
            threading.Thread(target=self.hide_box, daemon=True, name="keepfold-hide").start()
        return False

    def _mac_quit(self) -> bool:
        """Mac: Cmd+Q, or Quit in the app or Dock menu, quits as Mac users
        expect; only the red button hides. pywebview asks every window's closing handler inside
        its AppDelegate's applicationShouldTerminate_, the red button only that window's. The
        OS's terminate is cancelled and the menu-bar Quit's clean stop runs instead."""
        if sys.platform != "darwin" or not _app_terminating():
            return False
        self.quit()
        return True

    def saves(self) -> bool:
        """The tray's Recent saves: the window on Tonight, whose Saves board lists
        what each app saved today, with Undo."""
        if self.win is None:
            self.app.open_in_browser(self._dash_url("#tonight", "/manage"))
            return True
        self._go("#tonight", "/manage")
        return self.show()

    def capture_label(self) -> str:
        """The tray item's text, with the hotkey's name when there is one."""
        key = self.hotkey.label() if self.hotkey is not None else None
        return t("Quick capture ({key})", key=key) if key else t("Quick capture")

    def change_hotkey(self) -> None:
        """app.hotkey changed: register it again now, and the tray's text follows."""
        if self.hotkey is not None:
            self.hotkey.change()
        self.refresh_tray()

    def sleep_later(self, win=None) -> None:
        """SLEEP_S from now, `win` (the main window by default, or the capture box) sleeps if
        it is still hidden (`_sleep`); a show in between keeps it awake."""
        w = win or self.win
        t = threading.Timer(SLEEP_S, lambda: self.quitting or _native(w, _sleep))
        t.daemon = True
        t.start()

    def minimized(self) -> None:
        """The window was minimised: note it. The Private switch stays open."""
        self.state = "minimized"

    def end(self) -> None:
        """keepfold-end: once the app stops, close the window (that ends `webview.start`)."""
        self.app.stop.wait()
        self.quitting = True
        if self.hotkey is not None:
            self.hotkey.stop()  # WM_QUIT: its thread unregisters the key
        for w in (self.box, self.win):  # the main window last: that ends webview.start
            if w is None:
                continue
            try:
                w.events.shown.wait(30)  # a window not yet started cannot be destroyed
                w.destroy()
            except Exception:  # noqa: BLE001  (already gone)
                log_exc()

    def quit(self) -> None:
        """Quit in the tray or the window's menu, and logging out on Mac and Linux."""
        self.quitting = True  # from now on a close closes: the OS's quit at logout never waits
        self.app.quit({})  # cancels a running job and sets app.stop

    def notify(self, text: str) -> None:
        """Show a notification through the OS's own centre (the tray icon on Windows)."""
        if sys.platform == "darwin":
            notifier._notify_mac(text)
        elif sys.platform.startswith("linux"):
            notifier._notify_linux(text)
        elif self.tray is not None:
            self.tray.notify(text, "Keepfold")

    def toggle_autostart(self) -> None:
        """The tray item: flip Start at login, and tell the user what the OS asks next."""
        try:
            if note := settings.set_autostart(not autostart_state()["enabled"]).get("note"):
                self.notify(note)  # a Mac login item the user must allow
        except (OSError, ValueError) as e:
            self.notify(str(e)[:200])
        self.refresh_tray()

    def launched(self) -> None:
        """The Mac app finished launching: a login start (no --hidden there) goes to the menu
        bar, as `--hidden` does. With no menu-bar icon the window stays: no way back to it."""
        if self.tray is not None and os_hooks._login_launch():
            self.fresh = True
            self.hide()

    def refresh_tray(self) -> None:
        """Draw the tray menu's text again (after a setting or the language changes); a no-op
        without a tray icon."""
        if self.tray is not None:
            self.tray.update_menu()

    def smoke(self, echo=print) -> None:
        """keepfold-smoke (`--smoke`, the release build's check): the window's page loaded and
        the app answers on its own address with its key (running_url, as a second launch
        checks); then the window stays up SMOKE_SHOW_S for a screenshot, and the app quits."""
        w = self.win  # None once the window failed
        self.smoke_ok = (
            w is not None
            and bool(w.events.loaded.wait(SMOKE_LOAD_S))
            and server.running_url() is not None
        )
        echo(f"Keepfold app: smoke {'ok' if self.smoke_ok else 'FAILED'}")
        if self.smoke_ok:
            self.app.stop.wait(SMOKE_SHOW_S)
        self.quit()
