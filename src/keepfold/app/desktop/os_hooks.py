"""The thin edge to each OS's window toolkit: Windows (WinForms and WebView2 calls on the GUI
thread, sign-out detection), Mac (AppKit) and Linux (Gio). Each probe is a small function a
test replaces, so no test touches a real toolkit."""

from __future__ import annotations

import ctypes
import os
import sys

from keepfold.secret_rules import log_exc

__all__ = (
    "AE_PROP",
    "AE_LOGIN",
    "SM_SHUTTINGDOWN",
    "GWL_EXSTYLE",
    "WS_EX_TOOLWINDOW",
    "_on_main",
    "_shutting_down",
    "_appkit",
    "_gio",
    "_unc",
    "_tray_host",
    "_watch_logout",
    "_watch_session",
    "_when_launched",
    "_place",
    "_app_terminating",
    "_login_launch",
    "_native",
    "_hide",
    "_show",
    "_show_box",
    "_box_origin",
    "_place_box_mac",
    "_sleep",
    "_hold",
)


# the Mac launch Apple Event's keyAEPropData is keyAELaunchedAsLogInItem at a login start
AE_PROP, AE_LOGIN = int.from_bytes(b"prop", "big"), int.from_bytes(b"lgit", "big")
SM_SHUTTINGDOWN = 0x2000
GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80


def _on_main(fn) -> None:  # tests replace this
    """fn() on the Mac's main thread, in the NSApplication loop `webview.start` runs."""
    from PyObjCTools import AppHelper

    AppHelper.callAfter(fn)


# ---- the window and the tray -----------------------------------------------------------------


def _shutting_down() -> bool:  # tests replace this
    """Windows is signing out or shutting down: the window must close, not hide."""
    if sys.platform != "win32":
        return False

    return bool(ctypes.windll.user32.GetSystemMetrics(SM_SHUTTINGDOWN))


def _appkit():  # tests replace this
    """pyobjc's AppKit, on a Mac only (pywebview's Cocoa window brings it)."""
    import AppKit

    return AppKit


def _gio():  # tests replace this
    """PyGObject's Gio, on Linux only (pywebview's GTK window brings it)."""
    from gi.repository import Gio

    return Gio


def _unc():  # tests replace this
    """pyobjc's UserNotifications, on a Mac only."""
    import UserNotifications

    return UserNotifications


def _tray_host() -> bool:  # tests replace this
    """Linux: something shows tray icons, a StatusNotifierWatcher on the session bus (Ubuntu's
    AppIndicator extension, KDE); False without one or without D-Bus."""
    try:
        gio = _gio()
        f = gio.DBusProxyFlags
        return (
            gio.DBusProxy.new_for_bus_sync(
                gio.BusType.SESSION,
                f.DO_NOT_LOAD_PROPERTIES | f.DO_NOT_CONNECT_SIGNALS | f.DO_NOT_AUTO_START,
                None,
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                None,
            ).get_name_owner()
            is not None
        )
    except Exception:  # noqa: BLE001  (no gi, no session bus: no tray)
        return False


def _watch_logout(quit):  # tests replace this
    """Mac and Linux: logging out or shutting down calls `quit` (the tray's Quit), so the app
    ends cleanly. It only listens, never inhibits, so it never holds either up. Returns what
    keeps the watch alive; None on Windows, where `_shutting_down` does this."""
    if sys.platform == "darwin":  # posted on the main thread before the OS asks apps to quit
        ak = _appkit()
        return (
            ak.NSWorkspace.sharedWorkspace()
            .notificationCenter()
            .addObserverForName_object_queue_usingBlock_(
                ak.NSWorkspaceWillPowerOffNotification, None, None, lambda _note: quit()
            )
        )
    if not sys.platform.startswith("linux"):
        return None
    gio, me = _gio(), os.environ.get("XDG_SESSION_ID")

    def on_signal(_bus, _sender, _path, _iface, name, params):
        args = params.unpack()
        if (name == "PrepareForShutdown" and args[0]) or (
            name == "SessionRemoved" and me and args[0] == me
        ):
            quit()

    bus = gio.bus_get_sync(gio.BusType.SYSTEM, None)  # logind; signals reach the GTK loop
    bus.signal_subscribe(
        "org.freedesktop.login1",
        "org.freedesktop.login1.Manager",
        None,
        "/org/freedesktop/login1",
        None,
        gio.DBusSignalFlags.NONE,
        on_signal,
    )
    return bus


def _watch_session(lock):  # tests replace this
    """Windows: `lock()` when Windows locks or the PC goes to sleep (SystemEvents' SessionSwitch
    and PowerModeChanged, pythonnet from pywebview's WinForms backend). Returns the function that
    unsubscribes; None elsewhere. A failure is logged and the watch is skipped."""
    # shortcut: Mac and Linux are not watched; a Mac needs the "com.apple.screenIsLocked" and
    # NSWorkspaceWillSleepNotification observers, Linux logind's Lock and PrepareForSleep signals
    # (as `_watch_logout` reads them); add them when those editions ship a Private switch.
    if sys.platform != "win32":
        return None
    import clr  # pythonnet

    clr.AddReference("System")  # SystemEvents is in System.dll on .NET Framework
    from Microsoft.Win32 import (
        PowerModeChangedEventHandler,
        PowerModes,
        SessionSwitchEventHandler,
        SessionSwitchReason,
        SystemEvents,
    )

    def on_switch(_sender, e) -> None:
        if e.Reason == SessionSwitchReason.SessionLock:
            lock()

    def on_power(_sender, e) -> None:
        if e.Mode == PowerModes.Suspend:
            lock()

    switch, power = SessionSwitchEventHandler(on_switch), PowerModeChangedEventHandler(on_power)
    SystemEvents.SessionSwitch += switch
    SystemEvents.PowerModeChanged += power

    def unwatch() -> None:
        SystemEvents.SessionSwitch -= switch
        SystemEvents.PowerModeChanged -= power

    return unwatch


def _when_launched(fn):  # tests replace this
    """Mac: fn() when NSApp finishes launching (inside webview.start), the only time the launch
    Apple Event is current. Returns what keeps the observer alive."""
    ak = _appkit()
    return ak.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
        ak.NSApplicationDidFinishLaunchingNotification, None, None, lambda _note: fn()
    )


def _place(w) -> dict:
    """The window's size and place, from its closing handler. GTK runs that handler on its own
    thread, where pywebview's w.width and w.x queue work for that same thread and wait for it
    forever (Quit, or the X, froze the app), so there read the Gtk.Window."""
    native = getattr(w, "native", None)
    if sys.platform.startswith("linux") and hasattr(native, "get_size"):
        (width, height), (x, y) = native.get_size(), native.get_position()
    else:
        width, height, x, y = w.width, w.height, w.x, w.y
    return {"width": width, "height": height, "x": x, "y": y}


def _app_terminating() -> bool:
    """True when called from inside pywebview's applicationShouldTerminate_ (Cocoa runs the
    closing handlers synchronously, on its own stack)."""
    f = sys._getframe(1)
    while f is not None:
        if f.f_code.co_name == "applicationShouldTerminate_":
            return True
        f = f.f_back
    return False


def _login_launch() -> bool:  # tests replace this
    """Mac: this start is a login item's, its launch Apple Event marked 'lgit'. False when that
    cannot be told, so the window shows."""
    try:
        ev = _appkit().NSAppleEventManager.sharedAppleEventManager().currentAppleEvent()
        prop = ev.paramDescriptorForKeyword_(AE_PROP) if ev is not None else None
        return prop is not None and prop.enumCodeValue() == AE_LOGIN
    except Exception:  # noqa: BLE001  (no pyobjc, no event: a normal start)
        return False


def _native(win, fn) -> bool:
    """fn(form, control) on the GUI thread, given pywebview's WinForms form and its Edge WebView2
    control; False, with nothing run, for another backend or a window already gone."""
    form = getattr(win, "native", None)
    control = getattr(getattr(form, "browser", None), "webview", None)
    if not hasattr(type(control), "CoreWebView2"):  # its value: only on the GUI thread
        return False
    try:
        from System import Func, Type  # pythonnet: pywebview's WinForms backend loaded it

        form.Invoke(Func[Type](lambda: fn(form, control)))
        return True
    except Exception:  # noqa: BLE001  (closing at Quit; pythonnet's errors)
        log_exc()
        return False


def _hide(form, control) -> None:
    # WinForms' Hide alone leaves WebView2's page visible (document.hidden false: its 3D brain
    # and polls ran on, docs/benchmarks/memory.md); hiding the control while the form is still
    # shown sets the WebView2 IsVisible false, so the page knows and can sleep
    control.Visible = False
    form.Hide()


def _show(form, control) -> None:
    form.Show()
    control.Visible = True  # IsVisible again: a sleeping page wakes
    form.Activate()


def _show_box(form, control) -> None:
    """The quick-capture box: kept out of the taskbar (a tool window, set while hidden, so
    the form keeps its handle and its WebView2), centred on the monitor with the mouse, a
    third of the way down, then shown and focused."""

    from System.Drawing import Point  # pythonnet, loaded by pywebview's WinForms backend
    from System.Windows.Forms import Cursor, Screen

    if not form.Visible:
        u, hwnd = ctypes.windll.user32, ctypes.c_void_p(form.Handle.ToInt64())
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, u.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_TOOLWINDOW)
    area = Screen.FromPoint(Cursor.Position).WorkingArea
    form.Location = Point(
        area.X + (area.Width - form.Width) // 2, area.Y + area.Height // 3 - form.Height // 2
    )
    _show(form, control)
    control.Focus()


def _box_origin(mouse, screens, size) -> tuple[float, float]:
    """Mac: the box's bottom-left corner (Cocoa's y runs up), centred on the screen holding
    `mouse`, a third of the way down its visible area, as on Windows. `screens`: (frame,
    visibleFrame) pairs of (x, y, width, height), the main screen first (the fallback)."""
    mx, my = mouse
    _, (x, y, w, h) = next(
        (
            s
            for s in screens
            if s[0][0] <= mx <= s[0][0] + s[0][2] and s[0][1] <= my <= s[0][1] + s[0][3]
        ),
        screens[0],
    )
    return x + (w - size[0]) / 2, y + h * 2 / 3 - size[1] / 2


def _place_box_mac(win) -> None:
    """Move the box to the screen with the mouse (on the main thread, before its show)."""

    def place():
        ak = _appkit()
        rect = lambda r: (r.origin.x, r.origin.y, r.size.width, r.size.height)  # noqa: E731
        m, f = ak.NSEvent.mouseLocation(), win.native.frame().size
        x, y = _box_origin(
            (m.x, m.y),
            [(rect(s.frame()), rect(s.visibleFrame())) for s in ak.NSScreen.screens()],
            (f.width, f.height),
        )
        win.native.setFrameOrigin_(ak.NSPoint(x, y))

    _on_main(place)


def _sleep(form, control) -> None:
    if not form.Visible and control.CoreWebView2 is not None:  # still hidden, WebView2 ready
        control.CoreWebView2.TrySuspendAsync()


def _hold(shown: bool) -> None:
    """The window shown keeps the search model loaded (semantic.HOLD); hidden in the tray, the
    idle drop applies again."""
    from keepfold import semantic

    semantic.HOLD = shown
