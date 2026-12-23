"""The desktop app (`keepfold-app`): the app page in its own window, with a tray icon.

Threads. pywebview's GUI (WinForms with Edge WebView2, Cocoa, GTK) must own the main thread;
pystray's Windows icon runs its own message loop on any thread:
- main: `webview.start()`, the window's GUI loop, until the window is destroyed; on a Mac (the
  menu-bar icon) and Linux (AppIndicator) it also drives the tray icon (`run_detached`);
- keepfold-app-http: the app server (`server.start` adds its auto-import and watch threads; the
  desktop app has no idle stop);
- keepfold-tray: the tray icon (Open Keepfold, Start with Windows, Quit) and its notifications,
  Windows only;
- keepfold-notify: the once-a-day notifications (reviews due, an exam in 3 days or tomorrow);
- keepfold-hotkey: quick capture's global hotkey (`Hotkey`, Windows), a GetMessageW loop that
  shows the capture box (a second, hidden window) on each press; Quit posts it WM_QUIT. A Mac's
  `MacHotkey` (Carbon) runs on the main thread's loop instead; GNOME's (`GnomeHotkey`) is a
  system shortcut running `keepfold capture`;
- keepfold-end: waits for `app.stop` (Quit in the tray or on the page, an update) and destroys
  the window, which ends the main thread's GUI loop; `run` then stops the rest;
- keepfold-smoke: only with `--smoke` (the release build's check, `Desktop.smoke`).
Closing the window only hides it, and its page sleeps a minute later (`Desktop.hide`). With no
tray (Linux without a StatusNotifierWatcher) the tray's items are in the window's menu and
closing it quits. Logging out or shutting down quits (`_shutting_down` on Windows,
`_watch_logout` on Mac and Linux). Windows locking or sleeping relocks the Private switch
(`_watch_session`); minimising or hiding the window does not. Without pywebview or the WebView2
runtime the app opens in the browser, as `keepfold app` does.

The code lives in the submodules; this package re-exports every name the old single module had,
so `desktop.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `settings` (desktop.json, Start at login, app: keys), `os_hooks` (the window toolkits'
thin edge), `hotkeys`, `notifier`, `window` (`Desktop`), `tray` (the logo and the tray icon) and
`entry` (`run`).
"""

import sys  # noqa: F401  (tests patch desktop.sys.platform)

from keepfold import pkgforward
from keepfold.app import server, status  # noqa: F401  (tests read desktop.server)

from . import entry, hotkeys, notifier, os_hooks, settings, tray, window

# Dependency order: each module imports only the ones before it.
_MODULES = (settings, os_hooks, hotkeys, notifier, window, tray, entry)
pkgforward.install(__name__, _MODULES)
