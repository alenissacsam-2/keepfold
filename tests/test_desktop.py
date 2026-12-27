"""The desktop app (keepfold/app/desktop/) with fake pywebview and pystray modules: window and
tray, close hides, Quit ends everything, a second launch shows the window, no idle stop, the
browser fallback, and the tray and logout behaviour."""

import os
import sys
import threading
import time
import types
from datetime import datetime

import pytest
from _app_helpers import daytime
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault
from _desktop_helpers import FakeIcon, FakeMenu, FakeWindow, _until, fake_webview
from _desktop_helpers import gui as gui

from keepfold.app import desktop, launch, server

pytestmark = pytest.mark.usefixtures("home")


def test_window_tray_close_hides_second_launch_shows_and_quit_ends(
    gui, vault, monkeypatch, _no_real_run_key, capsys
):
    """The window shows the app's own link; X hides it (the server and tray stay); a second
    `keepfold-app` brings it up, `--hidden` does nothing; no idle stop; Quit in the tray closes
    the window, ends the loop, stops the tray, removes app.json and remembers the place. Nothing
    fails on the way: no "window failed" fallback and no traceback once keepfold-end is done."""
    monkeypatch.setattr(server, "IDLE_S", 0)  # the browser app would stop at once
    monkeypatch.setattr(server, "WATCH_S", 0.05)
    daytime(monkeypatch)
    seen = {}

    def start(wv):
        w = wv.windows[0]
        w.events.shown.set()
        url = server.running_url()
        seen["url"], seen["kw"] = url, w.kw
        time.sleep(0.3)  # several idle checks
        seen["alive"] = server.running_url() == url
        assert w.events.closing.set() == [False]  # the X: cancelled, then hidden
        _until(lambda: "hide" in w.calls)
        assert server.running_url() == url
        monkeypatch.setattr(sys, "argv", ["keepfold-app.exe"])
        launch.main()  # a second launch
        monkeypatch.setattr(sys, "argv", ["keepfold-app.exe", "--hidden"])
        launch.main()  # Start with Windows while it runs: nothing
        seen["calls"] = list(w.calls)
        icon = FakeIcon.made[0]
        seen["menu"] = [(FakeIcon.text(i), i.default) for i in icon.menu.items]
        icon.item("Quit").action()
        assert w.destroyed.wait(10) and wv.windows[1].destroyed.wait(10)

    gui(start)
    lines = []
    desktop.run(vault, echo=lines.append)
    # the window opens on the session link; running_url is the wake link: the same address, no key
    assert seen["url"] and seen["kw"]["url"].split("?")[0] == seen["url"].split("?")[0]
    assert seen["kw"]["url"] != seen["url"] and seen["kw"]["title"] == "Keepfold"
    assert sys.modules["webview"].start_kw == {"icon": str(desktop._window_icon())}
    assert seen["kw"]["hidden"] is False and seen["kw"]["width"] == desktop.SIZE[0]
    assert seen["alive"] is True
    assert seen["calls"] == ["hide", "show"]
    # the hotkey: Windows, a Mac (a FakeCarbon), not Linux off GNOME (conftest: no GNOME here)
    key = {"win32": " (Ctrl+Alt+Space)", "darwin": " (Ctrl+Option+Space)"}.get(sys.platform, "")
    assert seen["menu"] == [
        ("Open Keepfold", True),
        (f"Quick capture{key}", False),
        (desktop.SAVES, False),
        (desktop.autostart_label(), False),
        ("Quit", False),
    ]
    # nothing starts at login without a click (the guide's box), not even the first start
    assert FakeIcon.made[0].stopped.is_set() and _no_real_run_key == {}
    assert not server.state_file().exists() and server.running_url() is None
    assert desktop.load_state()["window"] == {"width": 1000, "height": 700, "x": 50, "y": 60}
    assert any("tray" in s for s in lines)
    token = seen["kw"]["url"].split("?t=")[1]  # the window opens with the key, the log has none
    assert token and not any(token in s for s in lines)
    for t in threading.enumerate():
        if t.name == "keepfold-end":
            t.join(60)
    assert not any("failed" in s for s in lines) and "Traceback" not in capsys.readouterr().err


def test_hidden_start_and_the_remembered_place(gui, vault, monkeypatch):
    """`--hidden` creates the window hidden; a remembered size is reused, a place off every
    screen is not; a too-small size falls back to the default."""
    desktop.save_state("window", {"width": 900, "height": 650, "x": 5000, "y": 10})
    kws = []

    def start(wv):
        kws.append(wv.windows[0].kw)
        FakeIcon.made[-1].item("Quit").action()
        wv.windows[0].events.shown.set()
        assert wv.windows[0].destroyed.wait(10)

    gui(start)
    desktop.run(vault, hidden=True, echo=lambda s: None)
    assert kws[0]["hidden"] is True and (kws[0]["width"], kws[0]["height"]) == (900, 650)
    assert "x" not in kws[0]
    wv = fake_webview(None)
    desktop.save_state("window", {"width": 900, "height": 650, "x": 100, "y": 80})
    assert desktop._geometry(wv) == {"width": 900, "height": 650, "x": 100, "y": 80}
    desktop.save_state("window", {"width": 100, "height": 650, "x": 100, "y": 80})
    assert desktop._geometry(wv)["width"] == desktop.SIZE[0]
    desktop.save_state("window", "junk")
    assert desktop._geometry(wv) == {"width": desktop.SIZE[0], "height": desktop.SIZE[1]}


def test_a_restored_window_is_clamped_to_the_work_area():
    """A saved size or place that would spill past the work area (the taskbar strip, a smaller
    screen) is pulled inside it; no window is needed."""
    area = [(0, 0, 1920, 1040)]
    low = {"width": 1200, "height": 800, "x": 100, "y": 500}
    assert desktop._clamp(low, area) == {**low, "y": 240}
    assert desktop._clamp({"width": 3000, "height": 2000}, area) == {"width": 1920, "height": 1040}
    fits = {"width": 900, "height": 650, "x": 100, "y": 80}
    assert desktop._clamp(fits, area) == fits
    assert desktop._clamp({"width": 900, "height": 650}, []) == {"width": 900, "height": 650}


def test_a_hidden_start_opens_on_the_page_for_the_time_it_is_shown(gui, vault, monkeypatch):
    """Started hidden at 09:00 (Start with Windows), opened from the tray at 21:00: Tonight.
    Only that first show loads the page; later ones keep where the owner is."""
    clock, orig = [datetime(2026, 11, 20, 9)], server.start_url
    monkeypatch.setattr(server, "start_url", lambda app, now=None: orig(app, clock[0]))
    seen = {}

    def start(wv):
        w = wv.windows[0]
        seen["first"] = w.kw["url"]
        clock[0] = datetime(2026, 11, 20, 21)
        for _ in range(2):
            FakeIcon.made[-1].item("Open Keepfold").action()
        seen["calls"] = list(w.calls)
        FakeIcon.made[-1].item("Quit").action()
        w.events.shown.set()
        assert w.destroyed.wait(10)

    gui(start)
    desktop.run(vault, hidden=True, echo=lambda s: None)
    assert "#tonight" not in seen["first"]
    (load, url), *rest = seen["calls"]
    assert load == "load" and url.endswith("#tonight") and rest == ["show", "show"]


@pytest.mark.parametrize("loads", [True, False])
def test_smoke_checks_the_page_and_the_address_then_quits(gui, vault, monkeypatch, loads):
    """`--smoke` (release-apps.yml): the page loaded and the app answers on its address, so it
    says ok and quits by itself; a page that never loads exits 1. Never Start at login."""
    monkeypatch.setattr(desktop, "SMOKE_LOAD_S", 0.2)
    monkeypatch.setattr(desktop, "SMOKE_SHOW_S", 0)
    import faulthandler

    armed = []  # a stuck check dumps its threads and exits instead of hanging CI (dry run 2)
    monkeypatch.setattr(
        faulthandler, "dump_traceback_later", lambda t, exit, file: armed.append((t, exit))
    )
    monkeypatch.setattr(faulthandler, "cancel_dump_traceback_later", lambda: armed.append("off"))

    def start(wv):
        if loads:
            wv.windows[0].events.loaded.set()
        assert armed == [(desktop.SMOKE_DEADLINE_S, True)]  # armed before the window
        assert wv.windows[0].destroyed.wait(10)  # nobody clicks Quit

    gui(start)
    lines = []
    if loads:
        desktop.run(vault, echo=lines.append, smoke=True)
    else:
        with pytest.raises(SystemExit) as e:
            desktop.run(vault, echo=lines.append, smoke=True)
        assert e.value.code == 1
    assert ("Keepfold app: smoke ok" in lines) is loads
    assert ("Keepfold app: smoke FAILED" in lines) is not loads
    assert server.running_url() is None
    assert armed == [(desktop.SMOKE_DEADLINE_S, True), "off"]  # never fires after a finished check


@pytest.mark.parametrize("loads,stopped", [(True, False), (False, False), (False, True)])
def test_a_window_whose_page_never_loads_opens_the_browser(monkeypatch, loads, stopped):
    """Mac/Linux: a shown window whose page never loads (GTK or Cocoa failing quietly) leaves
    the page in the browser, so the app is never a process with no window. A loaded window, or
    an app already stopping, opens nothing."""
    opened, lines = [], []
    monkeypatch.setattr(desktop.server, "start_url", lambda app: "http://x/#home")
    app = types.SimpleNamespace(stop=threading.Event(), open_in_browser=opened.append)
    d = desktop.Desktop(app, "http://x")
    d.win = FakeWindow()
    if loads:
        d.win.events.loaded.set()
    if stopped:
        app.stop.set()
    d.watch_first_load(lines.append, wait=0.05)
    browser = not loads and not stopped
    assert opened == (["http://x/#home"] if browser else [])
    assert lines == (
        ["Keepfold app: the window did not open; using the browser"] if browser else []
    )


def test_close_without_a_tray_or_while_windows_shuts_down_really_closes(monkeypatch):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.win = FakeWindow()
    monkeypatch.setattr(desktop, "_shutting_down", lambda: False)
    assert d.closing() is True  # no tray to come back from
    d.tray = FakeIcon("keepfold", None, "Keepfold", FakeMenu())
    monkeypatch.setattr(desktop, "_shutting_down", lambda: True)
    assert d.closing() is True  # never blocks sign-out or shutdown
    d.state = "minimized"
    d.show()
    assert d.win.calls == ["show", "restore"]


def test_linux_close_reads_the_gtk_window_itself(monkeypatch):
    """Trial build 4: GTK runs the closing handler on its own thread, where pywebview's w.width
    waits for that thread forever (Quit and the X froze the app). On Linux the place comes from
    the Gtk.Window (`w.native`); this window has no pywebview getters at all."""
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop, "_shutting_down", lambda: False)
    gtk = types.SimpleNamespace(get_size=lambda: (900, 650), get_position=lambda: (40, 30))
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.win = types.SimpleNamespace(native=gtk)
    assert d.closing() is True  # no tray: the X closes
    assert desktop.load_state()["window"] == {"width": 900, "height": 650, "x": 40, "y": 30}


def test_mac_cmd_q_quits_where_the_red_button_hides(monkeypatch):
    """Owner, 28 Nov: Cmd+Q, or Quit in the app or Dock menu, quits as Mac users expect; the red
    button still hides to the menu bar. Off a Mac the same stack only hides."""
    quits = []
    d = desktop.Desktop(types.SimpleNamespace(quit=quits.append, lock=lambda: None), "http://x")
    d.win, d.tray = FakeWindow(), FakeIcon("keepfold", None, "Keepfold", FakeMenu())
    monkeypatch.setattr(desktop, "_shutting_down", lambda: False)
    monkeypatch.setattr(desktop.Desktop, "hide", lambda self: None)
    monkeypatch.setattr(desktop.Desktop, "hide_box", lambda self: None)

    def applicationShouldTerminate_():  # pywebview's AppDelegate asks every window, box first
        return d.box_closing(), d.closing()

    monkeypatch.setattr(desktop.sys, "platform", "win32")
    assert applicationShouldTerminate_() == (False, False) and quits == []
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    assert d.closing() is False and quits == []  # the red button: hidden, still running
    assert applicationShouldTerminate_() == (False, True)  # the OS's terminate is cancelled
    assert quits == [{}] and d.quitting  # once; the menu-bar Quit's clean stop ends the app


def test_the_tray_tells_the_page_it_is_hidden_and_it_sleeps_until_shown(monkeypatch):
    """M2: WinForms' Hide left the WebView2 page visible (its 3D brain and polls ran on); the
    control is hidden first, while the form still shows, so WebView2 hides the page. SLEEP_S
    later, still in the tray, the page sleeps (TrySuspendAsync); a show in between keeps it
    awake. Showing makes the control visible again (WebView2 wakes the page)."""
    log = []
    system = types.ModuleType("System")  # pythonnet's delegate: Func[Type](fn) is fn here
    system.Type = object
    system.Func = {object: lambda fn: fn}
    monkeypatch.setitem(sys.modules, "System", system)

    class Control:
        Visible = True
        CoreWebView2 = types.SimpleNamespace(TrySuspendAsync=lambda: log.append("suspend"))

        def __setattr__(self, k, v):
            log.append(f"control {'shown' if v else 'hidden'}")
            object.__setattr__(self, k, v)

    class Form:
        Visible = True
        browser = types.SimpleNamespace(webview=Control())

        def Invoke(self, fn):  # noqa: N802  (WinForms names)
            log.append("gui")
            fn()

        def Hide(self):  # noqa: N802
            log.append("form hidden")
            self.Visible = False

        def Show(self):  # noqa: N802
            log.append("form shown")
            self.Visible = True

        def Activate(self):  # noqa: N802
            log.append("activate")

    monkeypatch.setattr(desktop, "SLEEP_S", 0.1)
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.win = FakeWindow()
    d.win.native = Form()
    d.hide()
    assert log == ["gui", "control hidden", "form hidden"] and d.win.calls == []
    _until(lambda: "suspend" in log)
    assert log[3:] == ["gui", "suspend"]
    del log[:]
    d.show()
    assert log == ["gui", "form shown", "control shown", "activate"] and d.win.calls == []
    d.hide()
    d.show()  # back before SLEEP_S: the page stays awake
    time.sleep(0.3)
    assert "suspend" not in log
    d.win.native.Visible = False  # started hidden (run's sleep_later): never shown, it sleeps
    d.sleep_later()
    _until(lambda: "suspend" in log)
    d.quitting = True  # Quit within SLEEP_S: no call to a window being destroyed
    del log[:]
    d.hide()
    time.sleep(0.3)
    assert log == ["gui", "control hidden", "form hidden"]
    assert desktop._native(FakeWindow(), lambda f, c: log.append("ran")) is False  # not WinForms


def test_the_capture_box_sleeps_while_hidden_and_a_show_keeps_it_awake(monkeypatch):
    """UX-A: the quick-capture box is a second WebView2 window, hidden nearly all the time:
    SLEEP_S after it is hidden, still hidden, its page sleeps; shown again before that, it
    stays awake. (Its placement, _show_box, is WinForms only: _show stands in.)"""
    log = []
    system = types.ModuleType("System")
    system.Type = object
    system.Func = {object: lambda fn: fn}
    monkeypatch.setitem(sys.modules, "System", system)
    monkeypatch.setattr(desktop, "_show_box", desktop._show)
    monkeypatch.setattr(desktop, "SLEEP_S", 0.1)

    class Control:
        Visible = True
        CoreWebView2 = types.SimpleNamespace(TrySuspendAsync=lambda: log.append("suspend"))

    class Form:
        Visible = False  # made hidden
        browser = types.SimpleNamespace(webview=Control())

        def Invoke(self, fn):  # noqa: N802  (WinForms names)
            fn()

        def Hide(self):  # noqa: N802
            self.Visible = False

        def Show(self):  # noqa: N802
            self.Visible = True

        def Activate(self):  # noqa: N802
            pass

    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.win, d.box = FakeWindow(), FakeWindow()
    d.box.native = Form()
    d.sleep_later(d.box)  # as run does once the box is made
    _until(lambda: log == ["suspend"])
    del log[:]
    assert d.capture() and d.box.native.Visible
    assert d.hide_box() and not d.box.native.Visible
    _until(lambda: log == ["suspend"])  # hidden SLEEP_S: asleep
    del log[:]
    d.capture()
    d.hide_box()
    d.capture()  # shown again before SLEEP_S: no suspend
    time.sleep(0.3)
    assert log == [] and d.box.native.Visible and d.box.calls == []


def test_minimise_and_hide_to_the_tray_keep_the_private_switch_open(gui, vault, monkeypatch):
    """The Private switch stays open when the window is minimised or hidden to the tray: only
    Windows locking or sleeping, a restart, the lock button or 30 idle minutes relock it."""
    apps, seen, real = [], {}, server.start

    def start_server(*a, **k):
        srv, app, url = real(*a, **k)
        apps.append(app)
        return srv, app, url

    def start(wv):
        w = wv.windows[0]
        w.events.shown.set()
        for event in ("minimized", "closing"):  # closing: the X hides it to the tray
            apps[0].private_until = time.monotonic() + 600  # unlocked
            getattr(w.events, event).set()
            seen[event] = apps[0].private_unlocked
        FakeIcon.made[-1].item("Quit").action()
        assert w.destroyed.wait(10)

    monkeypatch.setattr(server, "start", start_server)
    gui(start)
    desktop.run(vault, echo=lambda s: None)
    assert seen == {"minimized": True, "closing": True}


def test_windows_locking_or_sleeping_relocks_the_private_switch(gui, vault, monkeypatch):
    """`run` hands the app's lock to the session watch and unsubscribes it at Quit."""
    watched, stopped, seen = [], [], {}
    monkeypatch.setattr(
        desktop, "_watch_session", lambda lock: watched.append(lock) or (lambda: stopped.append(1))
    )

    def start(wv):
        d = wv.windows[0].events.closing.fns[0].__self__  # the Desktop
        seen["same"] = watched == [d.app.lock]
        d.app.private_until = time.monotonic() + 600
        watched[0]()  # Windows locks
        seen["locked"] = not d.app.private_unlocked
        FakeIcon.made[-1].item("Quit").action()
        assert wv.windows[0].destroyed.wait(10)

    gui(start)
    desktop.run(vault, echo=lambda s: None)
    assert seen == {"same": True, "locked": True} and stopped == [1]


def test_the_session_watch_calls_lock_for_a_lock_or_a_suspend_only(monkeypatch):
    """The Windows hook behind SystemEvents (a fake of it here, as pythonnet gives it): the
    lock and the suspend call `lock`, nothing else does, and `unwatch` unsubscribes both."""

    class Event:
        def __init__(self):
            self.fns = []

        def __iadd__(self, fn):
            self.fns.append(fn)
            return self

        def __isub__(self, fn):
            self.fns.remove(fn)
            return self

    class SystemEvents:
        SessionSwitch, PowerModeChanged = Event(), Event()

    win32 = types.ModuleType("Microsoft.Win32")
    win32.SystemEvents = SystemEvents
    win32.SessionSwitchEventHandler = win32.PowerModeChangedEventHandler = lambda fn: fn
    win32.SessionSwitchReason = types.SimpleNamespace(SessionLock="lock", SessionUnlock="unlock")
    win32.PowerModes = types.SimpleNamespace(Suspend="suspend", Resume="resume")
    clr = types.ModuleType("clr")
    clr.AddReference = lambda name: None
    for name, mod in (
        ("clr", clr),
        ("Microsoft", types.ModuleType("Microsoft")),
        ("Microsoft.Win32", win32),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(sys, "platform", "win32")
    locks = []
    unwatch = desktop._watch_session(lambda: locks.append(1))
    (switch,), (power,) = SystemEvents.SessionSwitch.fns, SystemEvents.PowerModeChanged.fns
    switch(None, types.SimpleNamespace(Reason="unlock"))
    power(None, types.SimpleNamespace(Mode="resume"))
    assert locks == []
    switch(None, types.SimpleNamespace(Reason="lock"))
    power(None, types.SimpleNamespace(Mode="suspend"))
    assert locks == [1, 1]
    unwatch()
    assert SystemEvents.SessionSwitch.fns == [] and SystemEvents.PowerModeChanged.fns == []
    monkeypatch.setattr(sys, "platform", "darwin")  # Mac and Linux: not watched (a shortcut)
    assert desktop._watch_session(lambda: None) is None


def test_no_pywebview_or_no_webview2_falls_back_to_the_browser(gui, vault, monkeypatch):
    runs = []
    monkeypatch.setattr(server, "run", lambda root, port, echo: runs.append(root))
    monkeypatch.setitem(sys.modules, "webview", None)  # import webview fails
    lines = []
    desktop.run(vault, echo=lines.append)
    assert runs == [vault] and "no app window (ModuleNotFoundError" in lines[0]
    desktop.run(vault, hidden=True, echo=lines.append)  # at login: no browser tab
    assert runs == [vault]
    monkeypatch.setattr(sys, "platform", "win32")
    gui(lambda wv: pytest.fail("no window without WebView2"), renderer="mshtml")
    desktop.run(vault, echo=lines.append)
    assert runs == [vault, vault] and "WebView2" in lines[-1]


def test_a_window_that_fails_to_start_opens_the_browser(gui, vault, fakes, monkeypatch):

    def start(wv):
        threading.Thread(
            target=lambda: (
                _until(lambda: any(c[0] == "open" for c in fakes)),
                FakeIcon.made[0].item("Open Keepfold").action(),  # the tray opens the browser too
                FakeIcon.made[0].item("Quit").action(),
            )
        ).start()
        raise RuntimeError("WebView2 failed")

    gui(start)
    lines = []
    desktop.run(vault, echo=lines.append)
    opened = [c[1] for c in fakes if c[0] == "open"]
    # the browser gets a launch nonce, never the session key
    assert len(opened) == 2 and all("?o=" in u and "t=" not in u for u in opened)
    assert any("window failed" in s for s in lines)
    assert not server.state_file().exists()


@pytest.mark.parametrize(
    "platform",
    [
        "darwin",
        "linux",
        pytest.param(
            "win32",
            marks=pytest.mark.skipif(sys.platform != "win32", reason="the real Windows run path"),
        ),
    ],
)
def test_the_tray_starts_per_os_before_the_window(gui, vault, monkeypatch, platform):
    """Mac and Linux: pystray's run_detached() on the main thread before webview.start(), whose
    GUI loop then drives the icon; Linux asks for the AppIndicator backend.
    Windows: icon.run() on its own keepfold-tray thread, as before."""
    monkeypatch.setattr(sys, "platform", platform)
    main, seen = threading.current_thread().name, {}

    def start(wv):
        icon = FakeIcon.made[-1]
        if platform == "win32":
            _until(lambda: icon.ran_on is not None)
        seen["tray"], seen["start"] = icon.ran_on, threading.current_thread().name
        seen["backend"] = os.environ.get("PYSTRAY_BACKEND")
        icon.item("Quit").action()
        assert wv.windows[0].destroyed.wait(10)

    gui(start)
    desktop.run(vault, echo=lambda s: None)
    want = ("run", "keepfold-tray") if platform == "win32" else ("run_detached", main)
    assert seen == {
        "tray": want,
        "start": main,
        "backend": "appindicator" if platform == "linux" else None,
    }


def test_no_tray_host_on_linux_closing_quits_and_the_menu_has_the_tray_items(
    gui, vault, monkeypatch
):
    """No StatusNotifierWatcher on D-Bus (GNOME without the AppIndicator extension): no icon,
    the tray's items are in the window's own menu, and closing the window ends the app."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(desktop, "_tray_host", lambda: False)
    seen = {}

    def start(wv):
        w, box = wv.windows
        seen["icon"] = wv.start_kw["icon"]  # GTK can't read the .ico's compressed sizes: no window
        (menu,) = wv.start_kw["menu"]
        seen["menu"] = (menu.title, [i.title for i in menu.items])
        d = w.events.closing.fns[0].__self__  # the Desktop: its closing handler's owner
        seen["quit"] = next(i.fn for i in menu.items if i.title == "Quit") == d.quit
        seen["closing"] = w.events.closing.set()  # the X: really closes, nothing to hide to
        w.events.closed.set()  # pywebview: the window is gone, the hidden box is not
        assert box.destroyed.wait(10)

    gui(start)
    lines = []
    desktop.run(vault, echo=lines.append)
    assert FakeIcon.made == [] and any("no tray icon" in s for s in lines)
    assert seen["menu"] == (
        "Keepfold",
        ["Open Keepfold", "Quick capture", desktop.SAVES, "Start at login", None, "Quit"],
    )
    assert seen["closing"] == [True] and seen["quit"] is True
    assert seen["icon"] == str(desktop.ICON_PNG)
    assert not server.state_file().exists()  # the app ended: app.json removed


def test_logout_quits_as_the_tray_quit_does(gui, vault, monkeypatch):
    """Mac and Linux: the logout watch gets the tray's own Quit (Desktop.quit). Once it fires
    the window closes when asked instead of hiding, so the OS's quit at logout never waits."""
    monkeypatch.setattr(sys, "platform", "darwin")
    quits, watched, orig = [], [], desktop.Desktop.quit
    monkeypatch.setattr(desktop.Desktop, "quit", lambda self: (quits.append(1), orig(self)))
    monkeypatch.setattr(desktop, "_watch_logout", watched.append)
    seen = {}

    def start(wv):
        d = wv.windows[0].events.closing.fns[0].__self__  # the Desktop
        seen["same"] = watched == [d.quit]
        watched[0]()  # the user logs out
        seen["closing"] = d.closing()  # the OS asks the window to close: yes, not hidden
        assert wv.windows[0].destroyed.wait(10)

    gui(start)
    desktop.run(vault, echo=lambda s: None)
    assert seen == {"same": True, "closing": True} and quits == [1]
    assert not server.state_file().exists()
    FakeIcon.made[-1].item("Quit").action()  # the tray's Quit: the same Desktop.quit
    assert quits == [1, 1]


def test_the_logout_watch_mac_and_linux_never_holds_logout_up(monkeypatch):
    """The OS hooks behind the replaceable `_appkit` and `_gio`: a Mac observes
    NSWorkspaceWillPowerOffNotification; Linux listens to logind for PrepareForShutdown(true)
    and its own session's removal. Each only calls quit. `_tray_host` asks D-Bus for a
    StatusNotifierWatcher; no D-Bus at all is no tray."""
    quits = []
    center = types.SimpleNamespace(added=[])

    def observe(name, obj, queue, block):
        center.added.append((name, obj, queue))
        center.block = block
        return "token"

    center.addObserverForName_object_queue_usingBlock_ = observe
    appkit = types.SimpleNamespace(
        NSWorkspaceWillPowerOffNotification="NSWorkspaceWillPowerOffNotification",
        NSWorkspace=types.SimpleNamespace(
            sharedWorkspace=lambda: types.SimpleNamespace(notificationCenter=lambda: center)
        ),
    )
    monkeypatch.setattr(desktop, "_appkit", lambda: appkit)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert desktop._watch_logout(lambda: quits.append("mac")) == "token"
    assert center.added == [("NSWorkspaceWillPowerOffNotification", None, None)]
    center.block(object())
    assert quits == ["mac"]

    subs, owner = [], [":1.42"]

    def proxy(*a):
        if owner[0] == "boom":
            raise OSError("no session bus")
        return types.SimpleNamespace(args=a, get_name_owner=lambda: owner[0])

    bus = types.SimpleNamespace(signal_subscribe=lambda *a: subs.append(a) or 7)
    gio = types.SimpleNamespace(
        BusType=types.SimpleNamespace(SYSTEM="system", SESSION="session"),
        DBusSignalFlags=types.SimpleNamespace(NONE=0),
        DBusProxyFlags=types.SimpleNamespace(
            DO_NOT_LOAD_PROPERTIES=1, DO_NOT_CONNECT_SIGNALS=2, DO_NOT_AUTO_START=4
        ),
        bus_get_sync=lambda kind, cancellable: bus if kind == "system" else None,
        DBusProxy=types.SimpleNamespace(new_for_bus_sync=proxy),
    )
    monkeypatch.setattr(desktop, "_gio", lambda: gio)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_ID", "3")
    del quits[:]
    assert desktop._watch_logout(lambda: quits.append("linux")) is bus
    (sub,) = subs
    assert sub[:6] == (
        "org.freedesktop.login1",
        "org.freedesktop.login1.Manager",
        None,
        "/org/freedesktop/login1",
        None,
        0,
    )

    def signal(name, *args):
        sub[6](
            bus,
            ":1.1",
            "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager",
            name,
            types.SimpleNamespace(unpack=lambda: args),
        )

    signal("PrepareForShutdown", False)  # a shutdown cancelled: nothing
    signal("SessionRemoved", "4", "/org/freedesktop/login1/session/_34")  # someone else
    signal("SessionNew", "3", "/org/freedesktop/login1/session/_33")
    assert quits == []
    signal("PrepareForShutdown", True)
    signal("SessionRemoved", "3", "/org/freedesktop/login1/session/_33")
    assert quits == ["linux", "linux"]
    monkeypatch.setattr(sys, "platform", "win32")
    assert desktop._watch_logout(lambda: quits.append("win")) is None  # _shutting_down there

    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop._tray_host() is True
    owner[0] = None
    assert desktop._tray_host() is False
    owner[0] = "boom"
    assert desktop._tray_host() is False


def test_a_loaded_window_gets_a_hash_for_a_hit_and_the_wrap_up_and_a_fresh_one_loads(gui, vault):
    """The quick-capture hit and the tray's Wrap-up set the window's hash (the page opens the
    reader or the page itself, no reload); a window never loaded, or one that cannot run script,
    loads the address."""
    seen = {}

    def start(wv):
        w = wv.windows[0]
        w.evaluate_js = lambda js: w.calls.append(("js", js))
        d = seen["desktop"]
        d.fresh = False  # a hidden start is fresh until its first show
        d.open_page("a b")
        d.saves()
        d.fresh = True
        d.open_page("c")  # never loaded: the address, with the key
        w.evaluate_js = lambda js: 1 / 0
        d.saves()  # cannot run script: loaded
        seen["calls"] = [c for c in w.calls if c != "show"]
        FakeIcon.made[-1].item("Quit").action()
        w.events.shown.set()
        assert w.destroyed.wait(10)

    gui(start)
    orig = desktop.Desktop.__init__
    desktop.Desktop.__init__ = lambda self, *a, **k: (
        orig(self, *a, **k),
        seen.update(desktop=self),
    )[0]
    try:
        desktop.run(vault, hidden=True, echo=lambda s: None)
    finally:
        desktop.Desktop.__init__ = orig
    js1, js2, (l1, url1), (l2, url2) = seen["calls"]
    assert js1 == ("js", 'location.hash = "#read=a%20b"') and js2 == (
        "js",
        'location.hash = "#tonight"',
    )
    assert l1 == l2 == "load" and "/?t=" in url1 and url1.endswith("#read=c")
    assert "/manage?t=" in url2 and url2.endswith("#tonight")
