"""The desktop app's Start with Windows and start at login per OS (with the fake Run key from
conftest), its notifications (once a day, private notes left out, job ends) and their settings
API, the window mark, the alert dialog and the log."""

import json
import shlex
import sys
import threading
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _app_helpers import call
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault
from _desktop_helpers import FakeIcon, FakeMenu, FakeWindow, _until
from _desktop_helpers import gui as gui
from _desktop_helpers import win32 as win32
from conftest import note

from keepfold.app import desktop, launch, server, status
from keepfold.levels import ConceptState

pytestmark = pytest.mark.usefixtures("home")


def test_start_with_windows_on_and_off_only_by_a_click(win32, _no_real_run_key):
    """No first-start default; the guide's ticked box (or the tray) sets it."""
    assert not hasattr(desktop, "first_run")
    assert desktop.autostart_state() == {
        "supported": True,
        "enabled": False,
        "label": "Start with Windows",
    }
    assert status.config().get("app", {}).get("autostart_asked") is None
    assert desktop.set_autostart(True)["enabled"] is True
    assert _no_real_run_key == {desktop.AUTOSTART: win32}
    assert status.config()["app"]["autostart_asked"] is True
    assert desktop.set_autostart(False) == {
        "supported": True,
        "enabled": False,
        "label": "Start with Windows",
    }
    assert _no_real_run_key == {}


def test_start_with_windows_needs_the_app_exe_and_windows(
    win32, tmp_path, monkeypatch, _no_real_run_key
):
    (tmp_path / "bin" / "keepfold-app.exe").unlink()
    with pytest.raises(ValueError, match="keepfold-app.exe"):
        desktop.set_autostart(True)
    assert _no_real_run_key == {}
    assert status.config().get("app", {}).get("autostart_asked") is None  # not a choice made
    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop.autostart_state() == {
        "supported": False,
        "enabled": False,
        "label": "Start at login",
    }
    with pytest.raises(ValueError):
        desktop.set_autostart(True)


def _keepfold_app(monkeypatch, platform: str) -> str:
    """The frozen Keepfold app (update.mode() "app") on `platform`, its executable under ~."""
    from keepfold import update

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(update, "mode", lambda: "app")
    exe = (Path.home() / "Keepfold.app" / "Contents" / "MacOS" / "Keepfold").as_posix()
    monkeypatch.setattr(sys, "executable", exe)
    return exe


def _exec_line(f: Path) -> str:
    return next(s for s in f.read_text(encoding="utf-8").splitlines() if s.startswith("Exec="))


class FakeSMApp:
    """SMAppService.mainAppService(): status() 0 not registered, 1 enabled, 2 requires
    approval; register and unregister answer (ok, NSError) as pyobjc does."""

    def __init__(self, status=0, fail=None):
        self.st, self.fail, self.calls = status, fail, []

    def status(self):
        return self.st

    def _answer(self, name, st):
        self.calls.append(name)
        if self.fail:
            return False, types.SimpleNamespace(localizedDescription=lambda: self.fail)
        self.st = st
        return True, None

    def registerAndReturnError_(self, err):
        return self._answer("register", 1)

    def unregisterAndReturnError_(self, err):
        return self._answer("unregister", 0)


def test_mac_app_autostart_uses_smappservice(monkeypatch):
    """The frozen Mac app is its own login item (SMAppService.mainAppService), not a
    LaunchAgent; switching removes the plist Task 13 wrote."""
    _keepfold_app(monkeypatch, "darwin")
    svc = FakeSMApp()
    monkeypatch.setattr(desktop, "_smapp", lambda: svc)
    plist = Path.home() / "Library" / "LaunchAgents" / "io.github.alenissacsam-2.keepfold.plist"
    assert desktop.autostart_file() == plist
    plist.parent.mkdir(parents=True)
    plist.write_text("<plist/>", encoding="utf-8")  # Task 13's
    assert desktop.autostart_state() == {
        "supported": True,
        "enabled": False,
        "label": "Start at login",
    }
    desktop.set_autostart(True)
    assert svc.calls == ["register"] and not plist.exists()
    assert desktop.autostart_state()["enabled"] is True
    assert status.config()["app"]["autostart_asked"] is True
    assert desktop.set_autostart(False)["enabled"] is False
    assert svc.calls == ["register", "unregister"]
    svc.fail = "Operation not permitted"
    with pytest.raises(ValueError, match="Operation not permitted"):
        desktop.set_autostart(True)
    assert desktop.set_autostart(False)["enabled"] is False  # not registered: off is off


def test_mac_app_autostart_waiting_for_approval_says_where(monkeypatch, gui):
    """Status 2 (requires approval: switched off in System Settings) is not on, and says where
    to allow it; the tray's toggle shows that note."""
    _keepfold_app(monkeypatch, "darwin")
    svc = FakeSMApp(status=2)
    monkeypatch.setattr(desktop, "_smapp", lambda: svc)
    state = desktop.autostart_state()
    assert state["enabled"] is False
    assert "System Settings > General > Login Items" in state["note"]
    svc.fail = "Operation not permitted"  # register while unapproved: no error, the note
    assert desktop.set_autostart(True)["note"] == state["note"]
    shown = []  # a Mac notification goes through the notification center, not the tray
    monkeypatch.setattr(desktop, "_notify_mac", shown.append)
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.tray = FakeIcon("k", None, "Keepfold", FakeMenu())
    d.toggle_autostart()
    assert shown == [state["note"]]


def test_linux_app_autostart_uses_stable_launcher(monkeypatch, tmp_path):
    """The .deb's /usr/bin/keepfold-app picks the newest copy at each login; the frozen
    executable's own path is versioned and goes away after an update."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    _keepfold_app(monkeypatch, "linux")
    monkeypatch.setattr(sys, "executable", "/home/u/.local/share/keepfold/app/0.7.0/keepfold-app")
    f = tmp_path / "xdg" / "autostart" / "io.github.alenissacsam_2.keepfold.desktop"
    assert desktop.autostart_file() == f
    desktop.set_autostart(True)
    assert _exec_line(f) == 'Exec="/usr/bin/keepfold-app" "--hidden"'
    assert shlex.split(_exec_line(f).removeprefix("Exec=")) == ["/usr/bin/keepfold-app", "--hidden"]
    assert f.read_text(encoding="utf-8").startswith("[Desktop Entry]\nType=Application\n")
    assert desktop.autostart_state()["enabled"] is True
    desktop.set_autostart(False)
    assert not f.exists()


def test_linux_autostart_file_in_an_odd_home(monkeypatch, tmp_path):
    """Review focus 2: a home folder with a space and a non-ASCII letter still gets the entry."""
    h = tmp_path / "Ana María l"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    _keepfold_app(monkeypatch, "linux")
    desktop.set_autostart(True)
    f = desktop.autostart_file()
    assert f.parent == h / ".config" / "autostart" and f.is_file()


def test_login_launch_starts_hidden(gui, vault, monkeypatch):
    """The Mac app's login item passes no --hidden: when NSApp finishes launching, a launch
    Apple Event marked 'lgit' (keyAELaunchedAsLogInItem) hides the window; anything else, or
    no way to tell, leaves it shown."""
    _keepfold_app(monkeypatch, "darwin")
    login = [True]
    monkeypatch.setattr(desktop, "_login_launch", lambda: login[0])
    for at_login, want in ((True, ["hide"]), (False, [])):
        login[0], hooks, seen = at_login, [], {}
        monkeypatch.setattr(desktop, "_when_launched", hooks.append)

        def start(wv, hooks=hooks, seen=seen):
            (hook,) = hooks
            hook()  # NSApplicationDidFinishLaunchingNotification
            w = wv.windows[0]
            seen["calls"] = list(w.calls)
            seen["fresh"] = w.events.closing.fns[0].__self__.fresh
            FakeIcon.made[-1].item("Quit").action()
            assert w.destroyed.wait(10)

        gui(start)
        desktop.run(vault, echo=lambda s: None)
        assert seen == {"calls": want, "fresh": at_login}
    hooks = []
    monkeypatch.setattr(desktop, "_when_launched", hooks.append)

    def quit_now(wv):
        FakeIcon.made[-1].item("Quit").action()
        assert wv.windows[0].destroyed.wait(10)

    gui(quit_now)
    desktop.run(vault, hidden=True, echo=lambda s: None)  # --hidden: nothing to tell apart
    assert hooks == []


def test_login_launch_reads_the_launch_apple_event(monkeypatch):
    """`_login_launch`: keyAEPropData of the current Apple Event is 'lgit'; no event, another
    value or any error is False (the window shows)."""
    events = []

    def event(code):
        prop = types.SimpleNamespace(enumCodeValue=lambda: code)
        return types.SimpleNamespace(
            paramDescriptorForKeyword_=lambda k: (
                prop if k == int.from_bytes(b"prop", "big") else None
            )
        )

    manager = types.SimpleNamespace(currentAppleEvent=lambda: events[-1])
    appkit = types.SimpleNamespace(
        NSAppleEventManager=types.SimpleNamespace(sharedAppleEventManager=lambda: manager)
    )
    monkeypatch.setattr(desktop, "_appkit", lambda: appkit)
    events.append(event(int.from_bytes(b"lgit", "big")))
    assert desktop._login_launch() is True
    events.append(event(int.from_bytes(b"xxxx", "big")))
    assert desktop._login_launch() is False
    events.append(None)  # not inside the launch event
    assert desktop._login_launch() is False
    monkeypatch.setattr(desktop, "_appkit", lambda: 1 / 0)
    assert desktop._login_launch() is False

    center, ran = types.SimpleNamespace(), []

    def observe(name, obj, queue, block):
        center.args, center.block = (name, obj, queue), block
        return "token"

    center.addObserverForName_object_queue_usingBlock_ = observe
    appkit = types.SimpleNamespace(
        NSApplicationDidFinishLaunchingNotification="didFinish",
        NSNotificationCenter=types.SimpleNamespace(defaultCenter=lambda: center),
    )
    monkeypatch.setattr(desktop, "_appkit", lambda: appkit)
    assert desktop._when_launched(lambda: ran.append(1)) == "token"
    assert center.args == ("didFinish", None, None)  # queue None: on the posting (main) thread
    center.block(object())
    assert ran == [1]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_autostart_unsupported_in_dev_mode_off_windows(monkeypatch, platform):
    from keepfold import update

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(update, "mode", lambda: "dev")
    assert desktop.autostart_state() == {
        "supported": False,
        "enabled": False,
        "label": "Start at login",
    }
    with pytest.raises(ValueError, match="Start at login comes with the Keepfold app."):
        desktop.autostart_args()
    with pytest.raises(ValueError, match="comes with the Keepfold app"):
        desktop.set_autostart(True)
    assert not desktop.autostart_file().exists()  # a PyPI install: nothing to start
    assert status.config().get("app", {}).get("autostart_asked") is None


# status.login_text's output, captured from the code before render_login was factored out
_GOLDEN_LOGIN = {
    (
        "darwin",
        False,
    ): '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n\t<key>Label</key>\n\t<string>keepfold-browse-receiver</string>\n\t<key>ProgramArguments</key>\n\t<array>\n\t\t<string>/opt/kf bin/keepfold</string>\n\t\t<string>browse</string>\n\t\t<string>serve</string>\n\t\t<string>--vault</string>\n\t\t<string>/home/ana mar\xeda/v "q" $x %y `z` \\w &amp; &lt;t&gt;</string>\n\t</array>\n\t<key>RunAtLoad</key>\n\t<true/>\n</dict>\n</plist>\n',  # noqa: E501
    (
        "linux",
        True,
    ): '[Unit]\nDescription=Keepfold browse receiver\n\n[Service]\nExecStart="/opt/kf bin/keepfold" "browse" "serve" "--vault" "/home/ana mar\xeda/v \\"q\\" $$x %%y `z` \\\\w & <t>"\n\n[Install]\nWantedBy=default.target\n',  # noqa: E501
    (
        "linux",
        False,
    ): '[Desktop Entry]\nType=Application\nName=Keepfold browse receiver\nExec="/opt/kf bin/keepfold" "browse" "serve" "--vault" "/home/ana mar\xeda/v \\\\"q\\\\" \\\\$x %%y \\\\`z\\\\` \\\\\\\\w & <t>"\nNoDisplay=true\n',  # noqa: E501
}


@pytest.mark.parametrize(("platform", "systemd"), list(_GOLDEN_LOGIN))
def test_login_text_unchanged(monkeypatch, platform, systemd):
    from pathlib import PurePosixPath

    monkeypatch.setattr("keepfold.clients.keepfold_command", lambda: "/opt/kf bin/keepfold")
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(status, "_systemd", lambda: systemd)
    root = PurePosixPath('/home/ana maría/v "q" $x %y `z` \\w & <t>')
    assert status.login_text(root) == _GOLDEN_LOGIN[(platform, systemd)]


def test_label_per_os(monkeypatch, gui):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    for platform, want in (
        ("win32", "Start with Windows"),
        ("darwin", "Start at login"),
        ("linux", "Start at login"),
    ):
        monkeypatch.setattr(sys, "platform", platform)
        assert desktop.autostart_label() == want
        assert desktop.autostart_state()["label"] == want  # the page's label
        icon = desktop._tray(d)  # the tray's item
        assert [FakeIcon.text(i) for i in icon.menu.items][3] == want
        icon.stop()


@pytest.fixture
def served(vault):
    srv, app = server.make_server(vault)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield app
    srv.shutdown()
    srv.server_close()


def test_the_app_api_for_autostart_notify_and_window(served, win32, _no_real_run_key):
    app = served
    assert call(app, "GET", "/api/app/autostart")[1] == {
        "supported": True,
        "enabled": False,
        "label": "Start with Windows",
    }
    assert call(app, "POST", "/api/app/autostart", {"enabled": True})[1]["enabled"] is True
    assert _no_real_run_key == {desktop.AUTOSTART: win32}
    assert call(app, "POST", "/api/app/autostart", {"enabled": "yes"})[0] == 400
    assert call(app, "GET", "/api/app/notify")[1] == {
        "reviews": True,
        "exams": True,
        "jobs": True,
        "updates": True,
        "letter": False,
        "system_off": False,
    }
    assert call(app, "POST", "/api/app/notify", {"jobs": False})[1]["jobs"] is False
    assert desktop.notify_settings() == {
        "reviews": True,
        "exams": True,
        "jobs": False,
        "updates": True,
        "letter": False,
    }
    for bad in ({}, {"bogus": True}, {"jobs": "no"}):
        assert call(app, "POST", "/api/app/notify", bad)[0] == 400
    assert call(app, "POST", "/api/window/show", {})[1] == {"shown": False}  # browser app
    assert call(app, "POST", "/api/window/show", {}, token=False)[0] == 401
    d = desktop.Desktop(app, "http://x")
    d.win, d.tray = FakeWindow(), FakeIcon("keepfold", None, "Keepfold", FakeMenu())
    app.desktop = d
    assert call(app, "POST", "/api/window/show", {})[1] == {"shown": True}
    assert d.win.calls == ["show"]
    call(app, "POST", "/api/app/autostart", {"enabled": False})
    assert d.tray.updates == 1  # the tray's tick follows the page


def test_idle_stop_only_in_the_browser_app(vault, monkeypatch):
    monkeypatch.setattr(server, "IDLE_S", 0)
    monkeypatch.setattr(server, "WATCH_S", 0.05)
    for idle in (False, True):
        srv, app, url = server.start(vault, idle=idle, echo=lambda s: None)
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05})
        t.start()
        assert app.stop.wait(0.4) is idle  # the browser app stops; the desktop app does not
        app.stop.set()  # Quit
        t.join(5)
        assert not t.is_alive()
        server.finish(srv, app)


NOON = datetime(2026, 11, 17, 12, tzinfo=UTC)  # the Acme OA (vault_mini) is on 2026-11-20


@pytest.fixture
def due(vault, monkeypatch):
    """two-pointers and the private secret-diary are due; a private exam is in 3 days too."""
    from keepfold import planner

    note(
        vault,
        "assessments/hidden-exam.md",
        'id: "hidden-exam"\ncompany: "HiddenCorp"\n'
        'date: "2026-11-20"\noutcome: "pending"\nprivate: true\n',
        "# Hidden",
    )
    states = {c: ConceptState(c, state="needs_refresh") for c in ("two-pointers", "secret-diary")}
    states["arrays-basics"] = ConceptState("arrays-basics", state="solid", next_due="2099-01-01")
    monkeypatch.setattr(planner, "current_states", lambda *a, **k: (states, {}))
    return vault


def _notifier(root):
    sent = []
    app = types.SimpleNamespace(root=root, entry=dict, stop=threading.Event())
    return desktop.Notifier(app, sent.append), sent


def test_daily_notes_once_a_day_without_private_ones(due):
    n, sent = _notifier(due)
    n.daily(NOON)
    assert sent == ["1 review due today", "Acme test in 3 days"]
    n.daily(NOON)  # the same day: nothing again
    assert len(sent) == 2
    n.daily(NOON.replace(day=18))  # the next day: reviews again, no exam (2 days to go)
    n.daily(NOON.replace(day=19))  # tomorrow
    assert sent[2:] == ["1 review due today", "1 review due today", "Acme test tomorrow"]
    assert not any("Hidden" in s or "Private" in s or "secret" in s for s in sent)
    assert set(desktop.load_state()["notified"].values()) <= {
        "2026-11-17",
        "2026-11-18",
        "2026-11-19",
    }


def test_daily_notes_follow_the_settings(due):
    desktop.save_notify({"reviews": False})
    n, sent = _notifier(due)
    n.daily(NOON)
    assert sent == ["Acme test in 3 days"]
    desktop.save_notify({"exams": False})
    n.daily(NOON.replace(day=19))
    assert sent == ["Acme test in 3 days"]
    n.app.entry = lambda: None  # no vault yet: nothing at all
    desktop.save_notify({"reviews": True, "exams": True})
    n.daily(NOON.replace(day=19))
    assert sent == ["Acme test in 3 days"]


def test_job_ends_notify_finished_or_failed_not_cancelled():
    n, sent = _notifier(None)
    jobs = server.Jobs()
    ended = []

    def on_end(job):
        n.job_ended(job)
        ended.append(job)

    jobs.on_end = on_end

    def run(name, section, fn):  # until on_end ran: `running` clears before it, so a loaded
        k = len(ended) + 1  # machine could otherwise reorder the notes
        jobs.start(name, section, fn)
        _until(lambda: len(ended) >= k, timeout=30.0)

    run("Backing up the vault", "vault", lambda job: {"ok": True})
    run("Running the doctor", "vault", lambda job: {"ok": False})
    run("Importing", "setup", lambda job: 1 / 0)

    def cancelled(job):
        job.cancel()
        return {"cancelled": True}

    run("Downloading", "setup", cancelled)
    assert sent == [
        "Backing up the vault finished",
        "Running the doctor failed",
        "Importing failed",
    ]
    desktop.save_notify({"jobs": False})
    run("Backing up the vault", "vault", lambda job: {"ok": True})
    assert len(sent) == 3


def test_the_tray_notifies_and_toggles_start_with_windows(win32, _no_real_run_key):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.tray = FakeIcon("keepfold", desktop._icon_image(), "Keepfold", FakeMenu())
    assert d.tray.image.size == (64, 64)
    d.notify("3 reviews due today")
    assert d.tray.notes == ["3 reviews due today"]
    d.toggle_autostart()
    assert _no_real_run_key == {desktop.AUTOSTART: win32} and d.tray.updates == 1
    d.toggle_autostart()
    assert _no_real_run_key == {}


class FakeUNCenter:
    """UNUserNotificationCenter: the authorization answer is given by the test (`answer`)."""

    def __init__(self):
        self.asked, self.sent = [], []

    def requestAuthorizationWithOptions_completionHandler_(self, options, done):
        self.asked.append(options)
        self.answer = done

    def addNotificationRequest_withCompletionHandler_(self, request, done):
        self.sent.append(request)


class FakeUNContent:
    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self

    def setTitle_(self, t):
        self.title = t

    def setBody_(self, b):
        self.body = b


@pytest.fixture
def unc(monkeypatch, home):
    """A Mac with a fake UserNotifications, fresh authorization state and no real osascript."""
    center = FakeUNCenter()
    un = types.SimpleNamespace(
        UNAuthorizationOptionAlert=4,
        UNAuthorizationOptionSound=2,
        UNUserNotificationCenter=types.SimpleNamespace(currentNotificationCenter=lambda: center),
        UNMutableNotificationContent=FakeUNContent,
        UNNotificationRequest=types.SimpleNamespace(
            requestWithIdentifier_content_trigger_=lambda i, c, t: (c.title, c.body, t)
        ),
    )
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "_unc", lambda: un)
    monkeypatch.setattr(desktop, "_MAC", {"granted": None, "pending": None})
    monkeypatch.setattr(launch, "_run_alert", lambda argv: pytest.fail("ran osascript"))
    return center


def test_mac_notifies_through_user_notifications_asking_once(unc):
    """The first notification asks for authorization; notifications sent while it is asked
    wait for the answer; later ones never ask again. Under Keepfold's own name, not the tray."""
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.tray = FakeIcon("keepfold", None, "Keepfold", FakeMenu())
    d.notify("3 reviews due today")
    d.notify("An exam tomorrow")
    assert unc.asked == [4 | 2] and unc.sent == []
    unc.answer(True, None)
    d.notify("Importing finished")
    assert unc.asked == [6]
    assert unc.sent == [
        ("Keepfold", t, None)
        for t in ("3 reviews due today", "An exam tomorrow", "Importing finished")
    ]
    assert d.tray.notes == [] and desktop.load_state()["notify_denied"] is False


def test_mac_denied_drops_notifications_and_notes_it(unc, served):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.notify("3 reviews due today")
    unc.answer(False, None)
    d.notify("An exam tomorrow")
    assert unc.asked == [6] and unc.sent == []
    assert desktop.load_state()["notify_denied"] is True
    assert call(served, "GET", "/api/app/notify")[1]["system_off"] is True


@pytest.mark.parametrize("broken", [ImportError, RuntimeError])
def test_mac_falls_back_to_osascript_without_the_framework(unc, monkeypatch, broken):
    """No UserNotifications (or no bundle, so no center): osascript's display notification,
    the text an AppleScript string in an argv list."""
    ran = []

    def unavailable():
        raise broken("no UserNotifications")

    monkeypatch.setattr(desktop, "_unc", unavailable)
    monkeypatch.setattr(launch, "_run_alert", ran.append)
    desktop.Desktop(types.SimpleNamespace(), "http://x").notify('say "hi"; rm -rf ~')
    assert ran == [
        ["osascript", "-e", 'display notification "say \\"hi\\"; rm -rf ~" with title "Keepfold"']
    ]


class FakeGApp:
    made = []

    def __init__(self, app_id, flags):
        self.app_id, self.flags, self.registered, self.sent = app_id, flags, 0, []
        FakeGApp.made.append(self)

    def register(self, cancellable):
        self.registered += 1
        return True

    def send_notification(self, nid, n):
        self.sent.append((nid, n.title, n.body))


class FakeGNotification:
    def __init__(self, title):
        self.title = title

    def set_body(self, body):
        self.body = body


@pytest.fixture
def gnote(monkeypatch):
    FakeGApp.made = []
    gio = types.SimpleNamespace(
        ApplicationFlags=types.SimpleNamespace(NON_UNIQUE=32),
        Application=types.SimpleNamespace(new=FakeGApp),
        Notification=types.SimpleNamespace(new=FakeGNotification),
    )
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(desktop, "_gio", lambda: gio)
    monkeypatch.setattr(desktop, "_GAPP", [])
    monkeypatch.setattr(launch, "_run_alert", lambda argv: pytest.fail("ran notify-send"))
    return FakeGApp.made


def test_linux_notifies_through_one_gio_application_with_the_desktop_id(gnote):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.notify("3 reviews due today")
    d.notify("An exam tomorrow")
    (app,) = gnote
    assert (app.app_id, app.flags, app.registered) == ("io.github.alenissacsam_2.keepfold", 32, 1)
    assert app.app_id == desktop.DESKTOP_ID
    assert app.sent == [
        (None, "Keepfold", "3 reviews due today"),
        (None, "Keepfold", "An exam tomorrow"),
    ]


def test_linux_falls_back_to_notify_send_without_gio(gnote, monkeypatch):
    ran = []

    def no_gi():
        raise ImportError("No module named 'gi'")

    monkeypatch.setattr(desktop, "_gio", no_gi)
    monkeypatch.setattr(launch, "_run_alert", ran.append)
    desktop.Desktop(types.SimpleNamespace(), "http://x").notify('say "hi"; rm -rf ~')
    assert ran == [["notify-send", "--app-name=Keepfold", "Keepfold", 'say "hi"; rm -rf ~']]

    def missing(argv):
        raise FileNotFoundError("notify-send")

    monkeypatch.setattr(launch, "_run_alert", missing)
    desktop.Desktop(types.SimpleNamespace(), "http://x").notify("dropped, quietly")


def test_desktop_json_is_written_whole(home):
    desktop.save_state("window", {"width": 1})
    desktop.save_state("notified", {"a": "2026-11-19"})
    assert json.loads(desktop.state_file().read_text()) == {
        "window": {"width": 1},
        "notified": {"a": "2026-11-19"},
    }
    assert [p.name for p in desktop.state_file().parent.iterdir() if p.name.endswith(".tmp")] == []


def test_the_mark_is_the_box_at_every_size_and_the_ico_is_drawn_from_it():
    """The logo: the mascot's box on a clear ground (greige face, ink face with two paper eyes, the
    vermilion flap). keepfold.ico is `mark` at every size (scripts/make_icon.py); the tray icon too.
    """
    from PIL import Image

    for size in (16, 24, 32, 48, 256):
        img = desktop.mark(size)
        assert img.size == (size, size) and img.getpixel((0, 0))[3] < 40  # a clear corner
        colours = {c[:3] for n, c in img.getcolors(size * size) if c[3] == 255}
        assert any(max(c) < 40 for c in colours) and any(min(c) > 225 for c in colours), size
        assert any(c[0] > 180 and c[1] < 130 and c[2] < 100 for c in colours), size  # the flap
    ico = Image.open(desktop.ICON)
    for size in (16, 24, 32, 48, 64, 128, 256):
        got = ico.ico.getimage((size, size)).convert("RGBA")
        assert got.tobytes() == desktop.mark(size).tobytes(), size
    png = Image.open(desktop.ICON_PNG)  # Linux's window icon, a plain PNG GTK can read
    assert png.format == "PNG" and png.convert("RGBA").tobytes() == desktop.mark(256).tobytes()
    assert desktop._icon_image().tobytes() == desktop.mark(64).tobytes()


def _lum(rgb):
    v = [x / 255 for x in rgb]
    v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def test_the_mark_follows_the_size_rules():
    """Legs from 48 px, none at 16 to 32; the crease is gone at 16; the eyes stay 2 px across."""

    def has(img, f):
        return any(f(c) for _, c in img.getcolors(img.size[0] ** 2) if c[3] > 200)

    def crease(c):
        return abs(c[0] - 0xB9) < 6 and abs(c[1] - 0xB1) < 6 and abs(c[2] - 0xA1) < 6

    def eye(c):
        return min(c[:3]) > 235

    for size in (16, 24, 32):
        img = desktop.mark(size)
        box = img.getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
        assert box[2] - box[0] >= 0.8 * size, size  # no legs: the box fills the width
        assert has(img, eye), size
    assert not has(desktop.mark(16), crease) and has(desktop.mark(24), crease)
    box = desktop.mark(48).getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
    assert box[3] - box[1] >= 46 and box[2] - box[0] <= 0.78 * 48  # legs: tall and narrow
    big = desktop.mark(256)
    assert big.getpixel((176, 136))[:3] == (0x14, 0x14, 0x14)  # the ink face
    assert big.getpixel((49, 96))[:3] == (0xDD, 0xD6, 0xC9)  # the greige face


def test_start_with_windows_runs_keepfold_exe_when_installed(win32, tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "Keepfold.exe").write_bytes(b"MZ")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))  # the tool venv
    want = f'"{tmp_path / "app" / "Keepfold.exe"}" -m keepfold.app.launch --hidden'
    assert desktop.autostart_command() == want


def test_log_redirects_without_tty_off_windows(monkeypatch):
    from pathlib import Path

    log = Path.home() / ".keepfold" / "logs" / "app.log"
    monkeypatch.setattr(launch, "_tty", lambda: True)
    monkeypatch.setattr(sys, "platform", "linux")
    out = sys.stdout
    launch._log_to("app.log")  # a terminal: output stays there
    assert sys.stdout is out and not log.exists()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launch, "_tty", lambda: False)
    launch._log_to("app.log")  # Windows with a console stays as it was
    assert sys.stdout is out and not log.exists()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "stdout", out)  # monkeypatch restores the real streams afterwards
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    launch._log_to("app.log")  # started from the dock or app menu: no terminal
    try:
        assert sys.stdout is not out and sys.stderr is sys.stdout
        print("hello")
    finally:
        sys.stdout.close()
    assert "hello" in log.read_text(encoding="utf-8")


def test_quote_applescript():
    assert launch._quote_applescript('a "b" \\ c') == '"a \\"b\\" \\\\ c"'


@pytest.mark.parametrize(
    ("platform", "have", "want"),
    [
        (
            "darwin",
            set(),
            [
                "osascript",
                "-e",
                'display alert "Keepfold" message "say \\"hi\\"; rm -rf ~" as critical',
            ],
        ),
        ("linux", {"zenity", "notify-send"}, ["zenity", "--error", "--text", 'say "hi"; rm -rf ~']),
        ("linux", {"notify-send"}, ["notify-send", "Keepfold", 'say "hi"; rm -rf ~']),
    ],
)
def test_alert_off_windows_runs_the_os_dialog_with_the_text_as_an_argument(
    monkeypatch, platform, have, want
):
    ran = []
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(
        launch.shutil, "which", lambda name: f"/usr/bin/{name}" if name in have else None
    )
    monkeypatch.setattr(launch, "_run_alert", ran.append)
    launch._alert('say "hi"; rm -rf ~')
    assert ran == [want]


def test_alert_on_linux_without_a_dialog_tool_writes_stderr(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launch.shutil, "which", lambda name: None)
    monkeypatch.setattr(launch, "_run_alert", lambda argv: pytest.fail("ran a program"))
    launch._alert("Keepfold could not start.")
    assert "Keepfold could not start." in capsys.readouterr().err


def test_alert_falls_back_to_stderr_when_the_dialog_fails(monkeypatch, capsys):
    def broken(argv):
        raise OSError("no display")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(launch, "_run_alert", broken)
    launch._alert("Keepfold could not start.")
    assert "Keepfold could not start." in capsys.readouterr().err


def test_log_rotates_to_dot_1_masks_secrets_and_stamps_lines(tmp_path, monkeypatch):
    import re

    path = tmp_path / "app.log"
    path.write_text("old crash\n" * 5, encoding="utf-8")
    monkeypatch.setattr(launch, "LOG_MAX", 20)
    log = launch._Log(path)  # over the cap at launch: kept as app.log.1, not erased
    assert path.with_name("app.log.1").read_text(encoding="utf-8").startswith("old crash")
    log.write("api_key=sk-abcdefghijklmnopqrstuvwxyz0123456789\n")
    log.write("second line that pushes the file past the cap\n")
    log.write("third\n")  # past the cap while running: rotates again
    log.close()
    assert "third" in path.read_text(encoding="utf-8")
    old = path.with_name("app.log.1").read_text(encoding="utf-8")
    assert "second line" in old and "sk-abcdefghij" not in old and "[redacted]" in old
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d hi", launch.stamp("hi"))


@pytest.mark.parametrize(("light", "want"), [(0, "#09080c"), (1, "#fae5d9"), (None, "#fae5d9")])
def test_the_windows_paint_the_ground_of_the_os_theme(monkeypatch, light, want):
    """Both windows start on kraft or the dark box, by the OS theme (Windows: AppsUseLightTheme);
    elsewhere kraft. The tray icon keeps its own dark square."""
    reg = types.ModuleType("winreg")
    reg.HKEY_CURRENT_USER = 1

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def open_key(*a):
        return Key()

    def query(k, name):
        if light is None:
            raise OSError("no such value")
        assert name == "AppsUseLightTheme"
        return (light, 4)

    reg.OpenKey, reg.QueryValueEx = open_key, query
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setattr(sys, "platform", "win32")
    assert desktop.window_ground() == want
    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop.window_ground() == desktop.LIGHT_GROUND


def test_window_ground_matches_the_page_ground():
    """The window colour before the page paints is the page ground (--ground) in each theme."""
    import re

    css = (Path(__file__).parent.parent / "web" / "src" / "shell" / "tokens.css").read_text(
        encoding="utf-8"
    )
    kraft = lambda block: re.search(r"--ground:\s*(#[0-9a-fA-F]{6})", block).group(1).lower()  # noqa: E731
    light = kraft(css)  # the first one in the file is the light theme
    dark = kraft(css[css.index("@utility kf-night {") :])  # the night set, said once
    assert (light, dark) == (desktop.LIGHT_GROUND, desktop.DARK_GROUND)
    # the class rule and the system rule (no script) both apply that set
    system = css[css.index(":root:not([data-theme=\"light\"]) {") :]
    assert system.split("}")[0].count("@apply kf-night;") == 1
    assert ':root[data-theme="dark"] {\n  @apply kf-night;' in css
