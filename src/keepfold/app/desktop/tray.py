"""The Keepfold logo drawn with Pillow at any size, the tray icon with its menu, and the window
menu that stands in for it when there is no tray."""

from __future__ import annotations

import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from keepfold.i18n import t

from . import os_hooks
from .settings import autostart_label, autostart_state
from .window import Desktop

__all__ = (
    "SAVES",
    "ICON",
    "ICON_PNG",
    "GREIGE",
    "INK",
    "CREASE",
    "FLAP",
    "VERMILION",
    "EYE",
    "LEG",
    "_pts",
    "_BOX",
    "_LEGS",
    "_HAIR",
    "mark",
    "_icon_image",
    "_window_icon",
    "_tray",
    "_window_menu",
)


ICON = Path(__file__).resolve().parents[2] / "assets" / "keepfold.ico"  # scripts/make_icon.py
# Linux's window icon: GTK's gdk-pixbuf cannot read the .ico's PNG-compressed sizes, and a
# window whose icon fails to load is never made (a blank, hung GUI smoke test)
ICON_PNG = ICON.with_suffix(".png")


# The logo, drawn from the owner's box art (docs/images/brand/mascot/keepfold.svg, 140 x 192 units
# with legs). A shape is (colour, flat x y list); the lid's rounded end is a short polygon.
GREIGE, INK, CREASE, FLAP = "#ddd6c9", "#141414", "#b9b1a1", "#f3efe6"
VERMILION, EYE = "#e2492b", "#f6f2ea"
LEG = "#7d766a"  # one tone, 3:1 or more on both #f3f3f3 and #202020 (one .ico serves both themes)


def _pts(flat: str) -> tuple[tuple[int, int], ...]:
    n = [int(v) for v in flat.split()]
    return tuple(zip(n[::2], n[1::2], strict=True))


_BOX = tuple(
    (c, _pts(p))
    for c, p in (
        (INK, "131 125 161 92 178 103 215 94 205 110 256 128 182 147"),
        (GREIGE, "161 92 230 74 236 75 239 81 236 87 233 88 179 103 170 104"),  # the lid
        (GREIGE, "189 111 205 107 256 128 224 133"),
        (GREIGE, "131 125 182 147 182 226 131 203"),
        (CREASE, "131 125 157 174 182 226 155 176"),  # the one crease line
        (CREASE, "182 147 156 177 131 203 158 174"),
        (INK, "182 147 256 128 256 206 182 226"),
        (VERMILION, "175 125 204 118 204 131 182 147"),
        (FLAP, "131 125 159 118 193 133 182 147"),
    )
)
_LEGS = tuple(
    _pts(p)
    for p in (
        "154 214 166 218 149 257 141 257",
        "188 225 198 222 197 246 190 246",
        "220 216 230 213 245 257 237 257",
    )
)
_HAIR = _pts("182 147 256 128 256 206 182 226")  # a crease round the ink face, for a dark tray


SAVES = "Recent saves"  # the tray item opening Tonight's Saves board (what each app saved today)
_SUPERSAMPLE = 4  # the logo is drawn at 4x and scaled down


@dataclass(frozen=True)
class _Scale:
    """Where the logo's art units land on the canvas: `p` maps one point of the art."""

    x0: float
    y0: float
    unit: float
    ox: float
    oy: float

    def p(self, pt):
        return ((pt[0] - self.x0) * self.unit + self.ox, (pt[1] - self.y0) * self.unit + self.oy)


def _draw_box(draw, scale: _Scale, size: int, *, legs: bool, tiny: bool) -> None:
    """The legs (from 48 px up), the box's faces and the crease round its ink face."""
    p = scale.p
    if legs:
        for leg in _LEGS:
            draw.polygon([p(q) for q in leg], fill=LEG)
    for i, (colour, poly) in enumerate(_BOX):
        # no lifted lid at 32 px and under (Logo.tsx keeps it to 17: crisper on the web)
        if (size <= 32 and i == 1) or (tiny and i in (4, 5)):
            continue
        draw.polygon([p(q) for q in poly], fill=colour)
    draw.line(
        [p(q) for q in _HAIR], fill=CREASE, width=max(1, round(6.3 * scale.unit)), joint="curve"
    )


def _draw_eyes(draw, scale: _Scale, size: int, *, tiny: bool) -> None:
    """The two eyes, larger at 16 px and under."""
    # an eye is 2 px across at least
    r = max((9 if tiny else 6.5 if size <= 32 else 5) * scale.unit, _SUPERSAMPLE)
    for cx, cy in ((204, 178), (237, 169)) if tiny else ((203, 176), (238, 166)):
        c = scale.p((cx, cy))
        draw.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=EYE)


def mark(size: int):
    """The Keepfold logo at `size` px (Pillow, already a dependency): the mascot's box on a clear
    ground. Legs from 48 px up; 17 to 47 px the box alone; at 16 px or less the lid and the crease
    go and the eyes grow. The tray, the window, the shortcuts and Keepfold.exe all use it
    (scripts/make_icon.py writes assets/keepfold.ico)."""
    from PIL import Image, ImageDraw

    k = _SUPERSAMPLE
    legs, tiny = size >= 48, size <= 16
    x0, y0, w, h = (125, 101, 136, 130) if tiny else (124, 68, 140, 192 if legs else 162)
    unit = size * k / max(w, h)
    ox, oy = (size * k - w * unit) / 2, (size * k - h * unit) / 2
    scale = _Scale(x0, y0, unit, ox, oy)
    img = Image.new("RGBA", (size * k, size * k), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _draw_box(draw, scale, size, legs=legs, tiny=tiny)
    _draw_eyes(draw, scale, size, tiny=tiny)
    return img.resize((size, size), Image.LANCZOS)


def _icon_image():
    """The tray icon: the logo at 64 px."""
    return mark(64)


def _window_icon() -> Path:
    return ICON_PNG if sys.platform.startswith("linux") else ICON


def _tray(d: Desktop):
    """The tray icon (a left click is Open Keepfold): on Windows on its own thread; on a Mac
    and Linux made on the main thread before `webview.start()`, whose loop then runs it."""
    linux = sys.platform.startswith("linux")
    if linux:
        if not os_hooks._tray_host():
            raise RuntimeError("nothing on this desktop shows tray icons")
        os.environ.setdefault("PYSTRAY_BACKEND", "appindicator")  # read when pystray loads
    import pystray

    item = pystray.MenuItem
    icon = pystray.Icon(
        "keepfold",
        _icon_image(),
        "Keepfold",
        pystray.Menu(
            item(lambda _: t("Open Keepfold"), lambda: d.show(), default=True),
            item(lambda _: d.capture_label(), lambda: d.capture()),
            item(lambda _: t(SAVES), lambda: d.saves()),
            item(
                lambda _: autostart_label(),
                lambda: d.toggle_autostart(),
                checked=lambda _: autostart_state()["enabled"],
            ),
            pystray.Menu.SEPARATOR,
            item(lambda _: t("Quit"), lambda: d.quit()),
        ),
    )
    if linux or sys.platform == "darwin":
        icon.run_detached()
    else:
        threading.Thread(target=icon.run, daemon=True, name="keepfold-tray").start()
    return icon


def _window_menu(d: Desktop, menu) -> list:
    """With no tray, its items in the window's own menu (pywebview's `webview.menu`)."""
    return [
        menu.Menu(
            "Keepfold",
            [
                menu.MenuAction(t("Open Keepfold"), d.show),
                menu.MenuAction(d.capture_label(), d.capture),
                menu.MenuAction(t(SAVES), d.saves),
                menu.MenuAction(autostart_label(), d.toggle_autostart),
                menu.MenuSeparator(),
                menu.MenuAction(t("Quit"), d.quit),
            ],
        )
    ]
