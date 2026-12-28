"""The desktop app's saved settings: `~/.keepfold/desktop.json` (the window's place and the
notifications already sent), Start with Windows or at login on each OS, and the `app:` keys of
config.yaml (update check, notifications)."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from keepfold import atomic
from keepfold.app import status
from keepfold.i18n import t

__all__ = (
    "AUTOSTART",
    "AUTOSTART_ID",
    "DESKTOP_ID",
    "SM_ENABLED",
    "SM_APPROVAL",
    "APPROVE",
    "NOTIFY",
    "OPT_IN",
    "_lock",
    "state_file",
    "load_state",
    "save_state",
    "_app_cfg",
    "_merge_app",
    "autostart_command",
    "autostart_label",
    "autostart_file",
    "autostart_args",
    "_autostart_supported",
    "_smapp",
    "autostart_state",
    "set_autostart",
    "update_check",
    "notify_settings",
    "save_notify",
)


AUTOSTART = "Keepfold"  # the HKCU Run value: `"<Keepfold.exe>" -m keepfold.app.launch --hidden`
AUTOSTART_ID = "io.github.alenissacsam-2.keepfold"  # the app's LaunchAgent label (bundle id)
DESKTOP_ID = "io.github.alenissacsam_2.keepfold"  # its .desktop name (no "-" after a dot)
SM_ENABLED, SM_APPROVAL = 1, 2  # SMAppServiceStatusEnabled, ...RequiresApproval
APPROVE = "Allow Keepfold in System Settings > General > Login Items to start it at login."
# app.notify in config.yaml: on by default, but OPT_IN ones only when explicitly true
NOTIFY = ("reviews", "exams", "jobs", "updates", "letter")
OPT_IN = ("letter",)  # the morning letter's notification is silent unless turned on

_lock = threading.Lock()


# ---- ~/.keepfold/desktop.json: the window's place and the notifications already sent ----------


def state_file() -> Path:
    """The file holding the window's place and the notifications already sent."""
    return Path.home() / ".keepfold" / "desktop.json"


def load_state() -> dict:
    """desktop.json as a dict ({} when missing or unreadable)."""
    try:
        d = json.loads(state_file().read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def save_state(key: str, value) -> None:
    """Set one key of desktop.json (atomic.replace; no fsync: saved on every window move)."""
    with _lock:
        d = {**load_state(), key: value}
        p = state_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(p, json.dumps(d), fsync=False, newline=None)


def _app_cfg() -> dict:
    a = status.config().get("app")
    return a if isinstance(a, dict) else {}


def _merge_app(fn) -> None:
    """`app:` in config.yaml becomes fn(app) (its other keys kept), under the config lock."""
    from keepfold import taint

    taint.write_config(
        lambda cfg: {"app": fn(cfg["app"] if isinstance(cfg.get("app"), dict) else {})}
    )


# ---- Start with Windows -----------------------------------------------------------------------


def autostart_command() -> str:
    """`Keepfold.exe -m keepfold.app.launch --hidden` (installed), else `keepfold-app --hidden`
    (beside `keepfold`): Keepfold starts in the tray, window hidden."""
    from keepfold.app.launch import installed_app

    if app := installed_app():
        return f'"{app}" -m keepfold.app.launch --hidden'
    from keepfold import clients

    keepfold = Path(clients.keepfold_command())
    exe = keepfold.with_name("keepfold-app" + keepfold.suffix)
    if not exe.is_file():
        raise ValueError(
            f"{exe.name} is not beside {keepfold.name}; reinstall Keepfold to start "
            "it with Windows."
        )
    return f'"{exe}" --hidden'


def autostart_label() -> str:
    """The setting's name, in the tray and on the page."""
    return t("Start with Windows") if sys.platform == "win32" else t("Start at login")


def autostart_file() -> Path | None:
    """Start at login on Linux (an XDG autostart entry) and the Mac's old LaunchAgent (removed:
    the Mac app is its own login item now, `_smapp`); None on Windows
    (the Run value) and elsewhere."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"{AUTOSTART_ID}.plist"
    if sys.platform.startswith("linux"):
        xdg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return xdg / "autostart" / f"{DESKTOP_ID}.desktop"
    return None


def autostart_args() -> list[str]:
    """What the Linux login entry runs: the .deb's stable launcher, starting in the tray, never
    this version's own path (an update replaces it)."""
    from keepfold import update

    if update.mode() != "app":
        raise ValueError("Start at login comes with the Keepfold app.")
    from keepfold import app_bundle

    return [app_bundle.LINUX_APP.as_posix(), "--hidden"]


def _autostart_supported() -> bool:
    from keepfold import update

    return sys.platform == "win32" or (autostart_file() is not None and update.mode() == "app")


def _smapp():  # tests replace this: never the real login items in a test
    """The frozen Mac app as its own login item (SMAppService, macOS 13+). A
    LaunchAgent shows as "Unknown Developer" and notifies again after every update."""
    from ServiceManagement import SMAppService

    return SMAppService.mainAppService()


def autostart_state() -> dict:
    """Whether Start at login is offered and on here, its label, and a note when the Mac asks
    the user to allow it."""
    from keepfold import app_bundle

    if app_bundle._mac_app():
        st = _smapp().status()
        out = {"supported": True, "enabled": st == SM_ENABLED, "label": autostart_label()}
        return {**out, "note": APPROVE} if st == SM_APPROVAL else out
    on = _autostart_supported()
    if sys.platform == "win32":
        enabled = status.run_get(AUTOSTART) is not None
    else:
        enabled = on and autostart_file().is_file()
    return {"supported": on, "enabled": enabled, "label": autostart_label()}


def _set_mac_login_item(enabled: bool) -> None:
    """Register or unregister the Mac app as its own login item (SMAppService)."""
    svc = _smapp()
    ok, err = (svc.registerAndReturnError_ if enabled else svc.unregisterAndReturnError_)(None)
    # registered but waiting for approval counts as on; autostart_state says where
    if not ok and (svc.status() in (SM_ENABLED, SM_APPROVAL)) != enabled:
        why = err.localizedDescription() if err is not None else "no reason given"
        raise ValueError(f"Start at login could not be turned {'on' if enabled else 'off'}: {why}")
    autostart_file().unlink(missing_ok=True)  # the LaunchAgent this replaces


def _set_windows_run_value(enabled: bool) -> None:
    """Add or remove the Run value that starts Keepfold hidden in the tray at sign-in."""
    if enabled:
        status.run_set(autostart_command(), AUTOSTART)
    else:
        status.run_delete(AUTOSTART)


def _set_login_file(enabled: bool) -> None:
    """Write or delete the Linux XDG autostart entry (or the Mac LaunchAgent's file)."""
    if (f := autostart_file()) is None:
        raise ValueError("Start at login is not offered on this system.")
    if not enabled:
        f.unlink(missing_ok=True)
        return
    kind = f.suffix
    text = status.render_login(
        kind, AUTOSTART_ID if kind == ".plist" else "Keepfold", autostart_args()
    )
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8", newline="\n")


def set_autostart(enabled: bool) -> dict:
    """Start with Windows (Start at login on Mac and Linux) on or off, only on the user's click
    (the first-run guide's ticked box, the tray, Settings). Either choice counts as made
    (`autostart_asked`), so the guide's box shows it next time instead of its default."""
    from keepfold import app_bundle

    if app_bundle._mac_app():
        _set_mac_login_item(enabled)
    elif sys.platform == "win32":
        _set_windows_run_value(enabled)
    else:
        _set_login_file(enabled)
    _merge_app(lambda a: {**a, "autostart_asked": True})
    return autostart_state()


# ---- notifications ----------------------------------------------------------------------------


def update_check() -> bool:
    """`app.update_check`: the quiet update check, off unless set to true (28 Dec: the owner chose
    off by default; a saved value stays as it is)."""
    return _app_cfg().get("update_check") is True


def notify_settings() -> dict:
    """Which notifications are on: each of NOTIFY, with the OPT_IN ones off unless set to true."""
    n = _app_cfg().get("notify")
    n = n if isinstance(n, dict) else {}
    return {k: n.get(k) is True if k in OPT_IN else n.get(k) is not False for k in NOTIFY}


def save_notify(body: dict) -> dict:
    """Turn notifications on or off from the page's body ({name: bool}); ValueError otherwise."""
    if not body or set(body) - set(NOTIFY) or not all(isinstance(v, bool) for v in body.values()):
        raise ValueError(f"send true or false for any of {', '.join(NOTIFY)}")

    def merge(a: dict) -> dict:
        old = a.get("notify") if isinstance(a.get("notify"), dict) else {}
        return {**a, "notify": {**old, **body}}

    _merge_app(merge)
    return notify_settings()
