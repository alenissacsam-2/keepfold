"""The main window's caption bar takes the colour of the page's sky (Windows 11, build 22000+)
and draws no icon or title, so it reads as part of the page. The page tells the app its phase
through `SkyApi.sky`. Every failure is silent: the caption is a nicety, never a reason for the
app to break."""

from __future__ import annotations

import logging
import sys
import time

from .settings import load_state, save_state

__all__ = ("PHASES", "colorref", "phase_now", "saved_phase", "ground", "bare", "tint", "SkyApi")

log = logging.getLogger(__name__)

DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR = 35, 36
WTA_NONCLIENT, WTNCA_NODRAWCAPTION, WTNCA_NODRAWICON, WTNCA_NOSYSMENU = 1, 0x1, 0x2, 0x4
INK, STAR = "#17151C", "#F4F2F7"
# phase -> (caption = the sky's top stop, caption text); DESIGN.md
PHASES = {
    "dawn": ("#FBF2E9", INK),
    "day": ("#F2F7FF", INK),
    "dusk": ("#EDE3EA", INK),
    "night": ("#111014", STAR),
}


def colorref(hex_color: str) -> int:
    """'#RRGGBB' as the COLORREF 0x00BBGGRR that DWM takes."""
    h = hex_color.lstrip("#")
    return int(h[4:6] + h[2:4] + h[0:2], 16)


def phase_now(hour: int | None = None) -> str:
    """The hour-of-day guess used before the page has reported a phase."""
    h = time.localtime().tm_hour if hour is None else hour
    if 5 <= h < 7:
        return "dawn"
    if 7 <= h < 17:
        return "day"
    return "dusk" if 17 <= h < 19 else "night"


def saved_phase() -> str:
    """The phase the page last reported, else the hour guess."""
    p = load_state().get("sky")
    return p if isinstance(p, str) and p in PHASES else phase_now()


def ground(phase: str | None = None) -> str:
    """The colour the window paints before the page does."""
    return PHASES[phase or saved_phase()][0]


def bare(window) -> bool:
    """Draw no icon and no title in the caption bar; the taskbar and Alt+Tab keep both, and a
    right-click on the bar still opens the window menu. True when the theme accepted it."""
    try:
        if sys.platform != "win32":
            return False
        import ctypes

        class WtaOptions(ctypes.Structure):
            _fields_ = (("flags", ctypes.c_uint32), ("mask", ctypes.c_uint32))

        # Windows 11 still draws the icon unless NOSYSMENU is set too; it only drops the icon's
        # click menu (Alt+Space never reached it: WebView2 holds the keyboard)
        hide = WTNCA_NODRAWCAPTION | WTNCA_NODRAWICON | WTNCA_NOSYSMENU
        opts = WtaOptions(hide, hide)
        hwnd = window.native.Handle.ToInt32()
        hr = ctypes.windll.uxtheme.SetWindowThemeAttribute(
            hwnd, WTA_NONCLIENT, ctypes.byref(opts), ctypes.sizeof(opts)
        )
        return hr == 0
    except Exception as e:  # noqa: BLE001  (no handle, no uxtheme: the plain caption stays)
        log.debug("caption icon and title kept: %s: %s", type(e).__name__, e)
        return False


def tint(window, phase: str) -> bool:
    """Paint the caption bar for `phase`; True when DWM accepted both colours."""
    try:
        if sys.platform != "win32" or phase not in PHASES:
            return False
        import ctypes
        from ctypes import wintypes

        hwnd = window.native.Handle.ToInt32()
        set_attr = ctypes.windll.dwmapi.DwmSetWindowAttribute
        ok = True
        for attr, color in zip((DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR), PHASES[phase], strict=True):
            value = wintypes.DWORD(colorref(color))
            hr = set_attr(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
            ok = ok and hr == 0  # non-zero: an older build ignores the attribute
        return ok
    except Exception as e:  # noqa: BLE001  (no handle, no dwmapi: the plain caption stays)
        log.debug("caption tint skipped: %s: %s", type(e).__name__, e)
        return False


class SkyApi:
    """The page's bridge (pywebview exposes every public method): `sky` and nothing else."""

    def __init__(self, get_window) -> None:
        self._get_window = get_window

    def sky(self, phase, paint=None) -> bool:
        """The page's sky phase changed: tint the caption and remember the phase for the next start.

        `paint` is the caption the page wants over its sky now (the Brain's dark stage asks for
        night in a light sky); only `phase` is remembered."""
        if not isinstance(phase, str) or phase not in PHASES:
            return False
        if paint is not None and (not isinstance(paint, str) or paint not in PHASES):
            return False
        tint(self._get_window(), paint or phase)
        try:
            save_state("sky", phase)
        except OSError as e:
            log.debug("sky phase not saved: %s", e)
        return True
