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
from typing import TYPE_CHECKING

from keepfold import pkgforward
from keepfold.app import server, status  # noqa: F401  (tests read desktop.server)

from . import entry, hotkeys, notifier, os_hooks, settings, tray, window

# Dependency order: each module imports only the ones before it.
_MODULES = (settings, os_hooks, hotkeys, notifier, window, tray, entry)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .entry import (  # noqa: F401
        APP_ID,
        DARK_GROUND,
        LIGHT_GROUND,
        MIN_SIZE,
        SIZE,
        SMOKE_DEADLINE_S,
        _clamp,
        _geometry,
        _smoke_deadline,
        _webview,
        run,
        window_ground,
    )
    from .hotkeys import (  # noqa: F401
        _HANDLER,
        GNOME_HOTKEYS,
        GNOME_KB,
        GNOME_SCHEMA,
        HOTKEY_DEFAULT,
        HOTKEY_NOTE,
        HOTKEY_PRESSED,
        HOTKEYS,
        KEYB,
        KVK_K,
        KVK_SPACE,
        MAC_CMD,
        MAC_CONTROL,
        MAC_HOTKEYS,
        MAC_OPTION,
        MAC_SHIFT,
        MOD_ALT,
        MOD_CONTROL,
        MOD_NOREPEAT,
        MOD_WIN,
        VK_K,
        VK_SPACE,
        WM_APP,
        WM_HOTKEY,
        WM_QUIT,
        GnomeHotkey,
        Hotkey,
        MacHotkey,
        _carbon,
        _EventHotKeyID,
        _EventTypeSpec,
        _gnome,
        _gnome_binding,
        _gnome_list,
        _gsettings,
        _hotkey,
        _user32,
        hotkey_label,
        hotkey_setting,
        save_hotkey,
    )
    from .notifier import (  # noqa: F401
        _GAPP,
        _MAC,
        _NOTE_LOCK,
        EVERY_S,
        EXAM_DAYS,
        FIRST_S,
        KEEP_DAYS,
        LETTER_HOURS,
        Notifier,
        _letter_note,
        _notify_linux,
        _notify_mac,
        daily_notes,
    )
    from .os_hooks import (  # noqa: F401
        AE_LOGIN,
        AE_PROP,
        GWL_EXSTYLE,
        SM_SHUTTINGDOWN,
        WS_EX_TOOLWINDOW,
        _app_terminating,
        _appkit,
        _box_origin,
        _gio,
        _hide,
        _hold,
        _login_launch,
        _native,
        _on_main,
        _place,
        _place_box_mac,
        _show,
        _show_box,
        _shutting_down,
        _sleep,
        _tray_host,
        _unc,
        _watch_logout,
        _watch_session,
        _when_launched,
    )
    from .settings import (  # noqa: F401
        APPROVE,
        AUTOSTART,
        AUTOSTART_ID,
        DESKTOP_ID,
        NOTIFY,
        OPT_IN,
        SM_APPROVAL,
        SM_ENABLED,
        _app_cfg,
        _autostart_supported,
        _lock,
        _merge_app,
        _smapp,
        autostart_args,
        autostart_command,
        autostart_file,
        autostart_label,
        autostart_state,
        load_state,
        notify_settings,
        save_notify,
        save_state,
        set_autostart,
        state_file,
        update_check,
    )
    from .tray import (  # noqa: F401
        _BOX,
        _HAIR,
        _LEGS,
        CREASE,
        EYE,
        FLAP,
        GREIGE,
        ICON,
        ICON_PNG,
        INK,
        LEG,
        SAVES,
        VERMILION,
        _icon_image,
        _pts,
        _tray,
        _window_icon,
        _window_menu,
        mark,
    )
    from .window import BOX, BOX_MAX, FIRST_LOAD_S, SLEEP_S, SMOKE_LOAD_S, SMOKE_SHOW_S, Desktop  # noqa: F401

pkgforward.install(__name__, _MODULES)
