"""Quick capture's global hotkey: the choices per OS, the Windows message-loop thread (`Hotkey`),
the Mac Carbon registration (`MacHotkey`) and the GNOME custom shortcut (`GnomeHotkey`)."""

from __future__ import annotations

import ast
import ctypes
import os
import shlex
import sys
import threading

from keepfold.secret_rules import log_exc

from . import os_hooks
from .settings import _app_cfg, _merge_app

__all__ = (
    "MOD_ALT",
    "MOD_CONTROL",
    "MOD_WIN",
    "MOD_NOREPEAT",
    "VK_SPACE",
    "VK_K",
    "WM_QUIT",
    "WM_HOTKEY",
    "WM_APP",
    "HOTKEYS",
    "HOTKEY_DEFAULT",
    "MAC_CMD",
    "MAC_SHIFT",
    "MAC_OPTION",
    "MAC_CONTROL",
    "KVK_SPACE",
    "KVK_K",
    "KEYB",
    "HOTKEY_PRESSED",
    "MAC_HOTKEYS",
    "GNOME_HOTKEYS",
    "GNOME_SCHEMA",
    "GNOME_KB",
    "HOTKEY_NOTE",
    "hotkey_setting",
    "save_hotkey",
    "_user32",
    "Hotkey",
    "hotkey_label",
    "_gnome",
    "_hotkey",
    "_EventTypeSpec",
    "_EventHotKeyID",
    "_HANDLER",
    "_carbon",
    "MacHotkey",
    "_gnome_list",
    "_gsettings",
    "_gnome_binding",
    "GnomeHotkey",
)


# quick capture's global hotkey (app.hotkey in config.yaml): choice -> (modifiers, key, label)
MOD_ALT, MOD_CONTROL, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x8, 0x4000
VK_SPACE, VK_K = 0x20, 0x4B
WM_QUIT, WM_HOTKEY, WM_APP = 0x12, 0x312, 0x8000  # WM_APP: app.hotkey changed, register again
HOTKEYS = {
    "ctrl+alt+space": (MOD_CONTROL | MOD_ALT, VK_SPACE, "Ctrl+Alt+Space"),
    "win+alt+space": (MOD_WIN | MOD_ALT, VK_SPACE, "Win+Alt+Space"),
    "ctrl+alt+k": (MOD_CONTROL | MOD_ALT, VK_K, "Ctrl+Alt+K"),
    "off": None,
}
HOTKEY_DEFAULT = "ctrl+alt+space"
# the same choices on a Mac (Carbon: modifiers, virtual key code, label) and on GNOME (an
# accelerator for its custom keybinding, label)
MAC_CMD, MAC_SHIFT, MAC_OPTION, MAC_CONTROL = 0x100, 0x200, 0x800, 0x1000
KVK_SPACE, KVK_K = 0x31, 0x28
KEYB, HOTKEY_PRESSED = int.from_bytes(b"keyb", "big"), 5  # kEventClassKeyboard, ...HotKeyPressed
MAC_HOTKEYS = {
    "ctrl+alt+space": (MAC_CONTROL | MAC_OPTION, KVK_SPACE, "Ctrl+Option+Space"),
    # not Cmd+Option+Space: a stock Mac opens a Finder search window with it
    "win+alt+space": (MAC_CMD | MAC_SHIFT, KVK_SPACE, "Cmd+Shift+Space"),
    "ctrl+alt+k": (MAC_CONTROL | MAC_OPTION, KVK_K, "Ctrl+Option+K"),
    "off": None,
}
GNOME_HOTKEYS = {
    "ctrl+alt+space": ("<Control><Alt>space", "Ctrl+Alt+Space"),
    "win+alt+space": ("<Super><Alt>space", "Super+Alt+Space"),
    "ctrl+alt+k": ("<Control><Alt>k", "Ctrl+Alt+K"),
    "off": None,
}
GNOME_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
GNOME_KB = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/keepfold/"
HOTKEY_NOTE = (
    "The quick capture key works on GNOME. On this desktop, add a keyboard shortcut "
    "in its settings that runs: keepfold capture"
)


def hotkey_setting() -> str:
    """app.hotkey: one of HOTKEYS; a missing or unknown value is the default."""
    k = _app_cfg().get("hotkey")
    return k if isinstance(k, str) and k in HOTKEYS else HOTKEY_DEFAULT


def save_hotkey(body: dict) -> str:
    """Save `app.hotkey` from the page's body ({"hotkey": a HOTKEYS key}); ValueError otherwise."""
    k = body.get("hotkey")
    if not isinstance(k, str) or k not in HOTKEYS:
        raise ValueError(f"hotkey must be one of {', '.join(HOTKEYS)}")
    _merge_app(lambda a: {**a, "hotkey": k})
    return k


def _user32():  # tests replace this: never a real global hotkey in a test
    import ctypes

    return ctypes.windll.user32


class Hotkey:
    """Quick capture's global hotkey, on its own thread `keepfold-hotkey`: RegisterHotKey delivers
    WM_HOTKEY to the thread that registered it, so that thread owns a GetMessageW loop. `change`
    posts WM_APP (register app.hotkey again), `stop` posts WM_QUIT; the loop then ends with
    UnregisterHotKey. A combination another app holds leaves `taken` set and nothing else."""

    ID = 1

    def __init__(self, on_press):
        self.on_press = on_press
        self.key: str | None = None  # the choice registered (or tried)
        self.taken = False
        self.on = False  # registered now
        self.tid: int | None = None
        self.done = threading.Event()  # set after each (re-)registration
        self.thread: threading.Thread | None = None

    def label(self) -> str | None:
        """ "Ctrl+Alt+Space" while registered, else None (off, taken, not started)."""
        return HOTKEYS[self.key][2] if self.on and self.key else None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.loop, daemon=True, name="keepfold-hotkey")
        self.thread.start()
        self.done.wait(5)

    def _register(self, u) -> None:
        if self.on:
            u.UnregisterHotKey(None, self.ID)
            self.on = False
        self.key = hotkey_setting()
        spec = HOTKEYS[self.key]
        self.on = bool(spec) and bool(
            u.RegisterHotKey(None, self.ID, spec[0] | MOD_NOREPEAT, spec[1])
        )
        self.taken = bool(spec) and not self.on
        self.done.set()

    def loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        u = _user32()
        msg = wintypes.MSG()
        self.tid = threading.get_native_id()  # GetCurrentThreadId
        u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # makes the queue PostThreadMessage needs
        try:
            self._register(u)
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:  # 0: WM_QUIT, -1: error
                if msg.message == WM_HOTKEY:
                    try:
                        self.on_press()
                    except Exception:  # noqa: BLE001  (a failed show never ends the hotkey)
                        log_exc()
                elif msg.message == WM_APP:
                    self._register(u)
        finally:
            if self.on:
                u.UnregisterHotKey(None, self.ID)
                self.on = False
            self.done.set()

    def _post(self, message: int) -> bool:
        if self.tid is None or self.thread is None or not self.thread.is_alive():
            return False
        return bool(_user32().PostThreadMessageW(self.tid, message, 0, 0))

    def change(self) -> None:
        """Register app.hotkey again at once; returns once it has (or after 2 s)."""
        self.done.clear()
        if self._post(WM_APP):
            self.done.wait(2)

    def stop(self) -> None:
        self._post(WM_QUIT)
        if self.thread is not None:
            self.thread.join(2)


def hotkey_label(k: str) -> str:
    """A choice's name on this OS ("Off" for off)."""
    table = (
        MAC_HOTKEYS
        if sys.platform == "darwin"
        else GNOME_HOTKEYS
        if sys.platform.startswith("linux")
        else HOTKEYS
    )
    return table[k][-1] if table[k] else "Off"


def _gnome() -> bool:
    return sys.platform.startswith("linux") and "GNOME" in os.environ.get(
        "XDG_CURRENT_DESKTOP", ""
    ).upper().split(":")


def _hotkey(on_press):
    """This OS's quick capture key: None on Linux desktops other than GNOME (HOTKEY_NOTE)."""
    if sys.platform == "win32":
        return Hotkey(on_press)
    if sys.platform == "darwin":
        return MacHotkey(on_press)
    return GnomeHotkey() if _gnome() else None


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


# OSStatus (*)(EventHandlerCallRef, EventRef, void *userData)
_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def _carbon():  # tests replace this: never a real global hotkey in a test
    """Carbon's hotkey calls (HIToolbox), typed."""
    c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    p = ctypes.POINTER(ctypes.c_void_p)
    c.GetApplicationEventTarget.restype = ctypes.c_void_p
    c.GetApplicationEventTarget.argtypes = []
    c.InstallEventHandler.argtypes = [
        ctypes.c_void_p,
        _HANDLER,
        ctypes.c_ulong,
        ctypes.POINTER(_EventTypeSpec),
        ctypes.c_void_p,
        p,
    ]
    c.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        _EventHotKeyID,
        ctypes.c_void_p,
        ctypes.c_uint32,
        p,
    ]
    c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
    for f in (c.InstallEventHandler, c.RegisterEventHotKey, c.UnregisterEventHotKey):
        f.restype = ctypes.c_int32
    return c


class MacHotkey:
    """Quick capture's global hotkey on a Mac: Carbon's RegisterEventHotKey, which needs no
    Accessibility permission. Its handler sits on the application event target, so the main
    run loop (pywebview's NSApplication) delivers each press. `start` runs on the main thread
    before `webview.start`; `change` and `stop` hop to it. A taken combination: `taken`."""

    SIGNATURE = int.from_bytes(b"kpfd", "big")

    def __init__(self, on_press):
        self.on_press = on_press
        self.key: str | None = None
        self.taken = self.on = False
        self.ref, self.handler = ctypes.c_void_p(), ctypes.c_void_p()
        self.proc = _HANDLER(self._pressed)  # kept here: Carbon holds only the pointer
        self.done = threading.Event()
        self.c = None

    def label(self) -> str | None:
        return hotkey_label(self.key) if self.on and self.key else None

    def _pressed(self, _call, _event, _data) -> int:
        try:
            self.on_press()
        except Exception:  # noqa: BLE001  (a failed show never ends the hotkey)
            log_exc()
        return 0  # noErr

    def start(self) -> None:
        self.c = _carbon()
        spec = _EventTypeSpec(KEYB, HOTKEY_PRESSED)
        self.c.InstallEventHandler(
            self.c.GetApplicationEventTarget(),
            self.proc,
            1,
            ctypes.byref(spec),
            None,
            ctypes.byref(self.handler),
        )
        self._register()

    def _release(self) -> None:
        if self.on:
            self.c.UnregisterEventHotKey(self.ref)
            self.on = False

    def _register(self) -> None:
        self._release()
        self.key = hotkey_setting()
        spec = MAC_HOTKEYS[self.key]
        self.on = (
            bool(spec)
            and self.c.RegisterEventHotKey(
                spec[1],
                spec[0],
                _EventHotKeyID(self.SIGNATURE, 1),
                self.c.GetApplicationEventTarget(),
                0,
                ctypes.byref(self.ref),
            )
            == 0
        )
        self.taken = bool(spec) and not self.on
        self.done.set()

    def change(self) -> None:
        """Register app.hotkey again (on the main thread); returns once it has (or after 2 s)."""
        self.done.clear()
        os_hooks._on_main(self._register)
        self.done.wait(2)

    def stop(self) -> None:
        if threading.current_thread() is threading.main_thread():
            self._release()
        else:
            os_hooks._on_main(self._release)


def _gnome_list(text: str) -> list[str]:
    """gsettings' text of an `as` value (`@as []`, `['/a/', '/b/']`) as a list; ValueError for
    anything else, so a list never read is never rewritten."""
    t = text.strip().removeprefix("@as").strip()
    try:
        v = ast.literal_eval(t)
    except (ValueError, SyntaxError) as e:
        raise ValueError(f"not a gsettings string list: {text[:80]!r}") from e
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError(f"not a gsettings string list: {text[:80]!r}")
    return v


def _gsettings(*args: str) -> tuple[bool, str]:
    from keepfold import ai_apps

    return ai_apps._run(["gsettings", *args], timeout=10)


def _gnome_binding(accel: str | None) -> bool:
    """GNOME's custom keyboard shortcut running `keepfold capture` set to `accel`, or removed
    (None). Keepfold's path is added to or removed from the custom-keybindings list; every
    other entry stays. False when gsettings fails or the list cannot be read."""
    ok, out = _gsettings("get", GNOME_SCHEMA, "custom-keybindings")
    try:
        paths = _gnome_list(out) if ok else None
    except ValueError:
        paths = None
    if paths is None:
        return False
    entry = f"{GNOME_SCHEMA}.custom-keybinding:{GNOME_KB}"
    if accel is None:
        if GNOME_KB in paths:
            ok = _gsettings(
                "set", GNOME_SCHEMA, "custom-keybindings", repr([p for p in paths if p != GNOME_KB])
            )[0]
        return _gsettings("reset-recursively", entry)[0] and ok
    from keepfold import app_bundle, clients

    cli = app_bundle.cli_path()
    command = f"{shlex.quote(cli.as_posix() if cli else clients.keepfold_command())} capture"
    for key, value in (
        ("name", "Keepfold quick capture"),
        ("command", command),
        ("binding", accel),
    ):
        if not _gsettings("set", entry, key, repr(value))[0]:
            return False
    if GNOME_KB in paths:
        return True
    return _gsettings("set", GNOME_SCHEMA, "custom-keybindings", repr([*paths, GNOME_KB]))[0]


class GnomeHotkey:
    """Quick capture's key on GNOME: a custom keyboard shortcut that runs `keepfold capture`
    (works on Wayland too). Written when the key is on, removed when off; Quit keeps it, as
    `keepfold capture` starts the app."""

    taken = False  # GNOME does not say when another shortcut uses the same keys

    def __init__(self):
        self.key: str | None = None
        self.on = False

    def label(self) -> str | None:
        return hotkey_label(self.key) if self.on and self.key else None

    def start(self) -> None:
        self.change()

    def change(self) -> None:
        self.key = hotkey_setting()
        spec = GNOME_HOTKEYS[self.key]
        self.on = _gnome_binding(spec[0] if spec else None) and bool(spec)

    def stop(self) -> None:
        pass
