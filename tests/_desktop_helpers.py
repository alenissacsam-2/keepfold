"""What the desktop-app tests (test_desktop*.py) share: the fake pywebview and pystray modules,
the `gui` and `win32` fixtures and the small wait helper. Nothing here is collected as a test."""

import sys
import threading
import time
import types

import pytest
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault

from keepfold.app import desktop
from keepfold.app.desktop import entry


class FakeEvent:
    """pywebview's window event: handlers added with +=, `set` runs them."""

    def __init__(self):
        self.fns, self.flag = [], threading.Event()

    def __iadd__(self, fn):
        self.fns.append(fn)
        return self

    def set(self):
        self.flag.set()
        return [fn() for fn in self.fns]

    def wait(self, timeout=None):
        return self.flag.wait(timeout)


class FakeWindow:
    def __init__(self, **kw):
        self.kw, self.calls, self.destroyed = kw, [], threading.Event()
        self.events = types.SimpleNamespace(
            **{
                k: FakeEvent()
                for k in (
                    "closing",
                    "closed",
                    "minimized",
                    "maximized",
                    "restored",
                    "shown",
                    "loaded",
                )
            }
        )
        self.width, self.height, self.x, self.y = 1000, 700, 50, 60

    def show(self):
        self.calls.append("show")

    def hide(self):
        self.calls.append("hide")

    def restore(self):
        self.calls.append("restore")

    def load_url(self, url):
        self.calls.append(("load", url))

    def destroy(self):  # as WinForms: Close() raises the closing event first
        if False not in self.events.closing.set():
            self.destroyed.set()


def fake_webview(start, renderer="edgechromium"):
    wv = types.ModuleType("webview")
    wv.windows = []
    wv.screens = [types.SimpleNamespace(x=0, y=0, width=1920, height=1080)]
    wv.guilib = None  # as in pywebview: the module attribute is None until start()
    wv.initialize = lambda: types.SimpleNamespace(renderer=renderer)
    wv.menu = types.SimpleNamespace(  # webview.menu: Menu(title, items), MenuAction(title, fn)
        Menu=lambda title, items: types.SimpleNamespace(title=title, items=items),
        MenuAction=lambda title, fn: types.SimpleNamespace(title=title, fn=fn),
        MenuSeparator=lambda: types.SimpleNamespace(title=None),
    )

    def create_window(title, url, **kw):
        w = FakeWindow(title=title, url=url, **kw)
        wv.windows.append(w)
        return w

    wv.create_window = create_window

    def start_gui(**kw):
        wv.start_kw = kw
        # as pywebview: start() shows every window, a hidden one shown and hidden at once, so
        # each one's `shown` fires (without it keepfold-end waited 30 s on the capture box)
        for w in wv.windows:
            w.events.shown.flag.set()
        return start(wv)

    wv.start = start_gui
    return wv


class FakeItem:
    def __init__(self, text, action, default=False, checked=None):
        self.text, self.action, self.default, self.checked = text, action, default, checked


class FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = [i for i in items if isinstance(i, FakeItem)]


class FakeIcon:
    made: list = []

    def __init__(self, name, image, title, menu):
        self.image, self.title, self.menu = image, title, menu
        self.notes, self.updates, self.stopped = [], 0, threading.Event()
        self.ran_on = None  # the thread that ran run() or run_detached()
        FakeIcon.made.append(self)

    def run(self):
        self.ran_on = ("run", threading.current_thread().name)
        self.stopped.wait()

    def run_detached(self):  # Mac and Linux: the GUI loop that webview.start runs drives it
        self.ran_on = ("run_detached", threading.current_thread().name)

    def stop(self):
        self.stopped.set()

    def notify(self, text, title):
        self.notes.append(text)

    def update_menu(self):
        self.updates += 1

    def item(self, text):
        return next(i for i in self.menu.items if FakeIcon.text(i) == text)

    @staticmethod
    def text(i):  # pystray: an item's text may be a callable, given the item
        return i.text(i) if callable(i.text) else i.text


@pytest.fixture
def gui(monkeypatch):
    """Fake pystray; `install(start)` puts a fake webview whose start() runs `start(wv)`. A tray
    host is there (Linux) and logout is not watched (Mac and Linux)."""
    tray = types.ModuleType("pystray")
    tray.Icon, tray.Menu, tray.MenuItem = FakeIcon, FakeMenu, FakeItem
    monkeypatch.setitem(sys.modules, "pystray", tray)
    FakeIcon.made = []
    monkeypatch.setattr(desktop, "_shutting_down", lambda: False)
    monkeypatch.setattr(desktop, "_tray_host", lambda: True)
    monkeypatch.setattr(desktop, "_watch_logout", lambda quit: None)
    monkeypatch.setattr(desktop, "_watch_session", lambda lock: None)
    monkeypatch.setattr(desktop, "_when_launched", lambda fn: None)
    monkeypatch.delenv("PYSTRAY_BACKEND", raising=False)  # Linux sets it: restored afterwards
    # the fake screens only: on Windows the real work area (a CI runner's small screen) clamps
    monkeypatch.setattr(
        entry, "_work_areas", lambda wv: [(s.x, s.y, s.width, s.height) for s in wv.screens]
    )

    def install(start, renderer="edgechromium"):
        wv = fake_webview(start, renderer)
        monkeypatch.setitem(sys.modules, "webview", wv)
        return wv

    return install


@pytest.fixture
def win32(monkeypatch, tmp_path):
    """Windows, with `keepfold.exe` and `keepfold-app.exe` in a temp bin folder."""
    monkeypatch.setattr(sys, "platform", "win32")
    exe = tmp_path / "bin" / "keepfold.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    (exe.parent / "keepfold-app.exe").write_bytes(b"MZ")
    monkeypatch.setattr("keepfold.clients.keepfold_command", lambda: str(exe))
    return f'"{exe.with_name("keepfold-app.exe")}" --hidden'


def _until(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)
