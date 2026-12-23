"""The main window's caption bar takes the colour of the page's sky (Windows 11, build 22000+)
and draws no icon or title, so it reads as part of the page. The page tells the app its phase
through `SkyApi.sky`. Every failure is silent: the caption is a nicety, never a reason for the
app to break."""

from __future__ import annotations

import logging
import sys
import threading
import time

from .settings import load_state, save_state

__all__ = (
    "PHASES",
    "colorref",
    "mix",
    "phase_now",
    "saved_phase",
    "ground",
    "bare",
    "tint",
    "fade",
    "SkyApi",
)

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


FRAME_S = 1 / 60  # a fade repaints the caption about once a frame
LONGEST_MS = 2000  # the longest delay or fade the page may ask for

_painted: tuple[str, str] | None = None  # the (caption, text) colours DWM took last
_newest = 0  # bumped by every tint and fade: an older fade stops at its next step
_lock = threading.Lock()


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


def mix(a: str, b: str, k: float) -> str:
    """'#RRGGBB' a part `k` (0 to 1) of the way from `a` to `b`, channel by channel."""
    pa, pb = bytes.fromhex(a.lstrip("#")), bytes.fromhex(b.lstrip("#"))
    return "#" + bytes(round(x + (y - x) * k) for x, y in zip(pa, pb, strict=True)).hex().upper()


def _paint(window, colors: tuple[str, str], me: int) -> bool:
    """Set the caption and caption-text colours for claim `me`; True when DWM accepted both.
    The claim is checked under the lock that every newer claim needs, so a paint that lost its
    claim never reaches DWM and never overwrites `_painted`."""
    global _painted
    try:
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes

        hwnd = window.native.Handle.ToInt32()
        set_attr = ctypes.windll.dwmapi.DwmSetWindowAttribute
        ok = True
        with _lock:
            if _newest != me:
                return False
            for attr, color in zip((DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR), colors, strict=True):
                value = wintypes.DWORD(colorref(color))
                hr = set_attr(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
                ok = ok and hr == 0  # non-zero: an older build ignores the attribute
            if ok:
                _painted = colors
        return ok
    except Exception as e:  # noqa: BLE001  (no handle, no dwmapi: the plain caption stays)
        log.debug("caption tint skipped: %s: %s", type(e).__name__, e)
        return False


def _claim() -> int:
    """A new paint owns the caption: any running fade stops at its next step."""
    global _newest
    with _lock:
        _newest += 1
        return _newest


def tint(window, phase: str) -> bool:
    """Paint the caption bar for `phase` at once; True when DWM accepted both colours."""
    if phase not in PHASES:
        return False
    return _paint(window, PHASES[phase], _claim())


def fade(window, phase: str, delay_ms: float, ms: float) -> threading.Thread | None:
    """Fade the caption to `phase` over `ms`, starting `delay_ms` from now: the page's theme wash
    crosses the top edge of the window then, so the bar changes with the page under it, not
    before it. With nothing painted yet (or no fade time) it paints in one step after the delay.
    A newer tint or fade stops it."""
    if phase not in PHASES:
        return None
    start, me, end = _painted, _claim(), PHASES[phase]
    snap = start is None or ms <= 0
    if snap and delay_ms <= 0:
        _paint(window, end, me)
        return None

    def run() -> None:
        time.sleep(delay_ms / 1000)
        if snap:
            _paint(window, end, me)
            return
        began = time.monotonic()
        while _newest == me:
            k = min(1.0, (time.monotonic() - began) * 1000 / ms)
            e = k * k * (3 - 2 * k)  # smoothstep: the bar eases in and out of the change
            _paint(window, (mix(start[0], end[0], e), mix(start[1], end[1], e)), me)
            if k >= 1:
                return
            time.sleep(FRAME_S)

    t = threading.Thread(target=run, name="caption-fade", daemon=True)
    t.start()
    return t


class SkyApi:
    """The page's bridge (pywebview exposes every public method): `sky` and nothing else."""

    def __init__(self, get_window) -> None:
        self._get_window = get_window

    def sky(self, phase, paint=None, delay=None, ms=None) -> bool:
        """The page's sky phase changed: tint the caption and remember the phase for the next start.

        `paint` is the caption the page wants over its sky now (the Brain's dark stage asks for
        night in a light sky); only `phase` is remembered. `delay` and `ms` (milliseconds, both
        or neither) fade the caption in step with the page's theme change; without them it
        changes at once."""
        if not isinstance(phase, str) or phase not in PHASES:
            return False
        if paint is not None and (not isinstance(paint, str) or paint not in PHASES):
            return False
        timed = all(
            isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= LONGEST_MS
            for v in (delay, ms)
        )
        if timed:
            fade(self._get_window(), paint or phase, delay, ms)
        else:
            tint(self._get_window(), paint or phase)
        try:
            save_state("sky", phase)
        except OSError as e:
            log.debug("sky phase not saved: %s", e)
        return True
