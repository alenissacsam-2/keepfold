"""The setup window's look: the dark colours (the redesign's night tokens), the window sizes, the
ttk styles, per-monitor DPI, the dark title bar, Keepfold's icon and its mark. Pure setup of Tk;
it starts no install step.
"""

from __future__ import annotations

import sys
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import ttk

# the redesign's dark tokens (world/tokens.css): frame, field, card, text, rule. "lit" is paper on
# dark (the primary button, the bar, the title); vermilion is the mascot's alone. ok and refresh are
# the green and rose index-tab hues; every state also has a glyph or a word, never colour alone.
NIGHT = {
    "ground": "#0C0C0B",
    "panel": "#1B1917",
    "band": "#2A2723",
    "ink": "#F1ECE2",
    "ink2": "#CFC7B8",
    "ink3": "#A39B8D",
    "lit": "#F1ECE2",
    "rule": "#3D3833",
    "refresh": "#D88FB0",
    "ok": "#8DBF8A",
}
LIT_HOVER, BAND_HOVER, PAPER_INK = "#FAF7F0", "#35312C", "#141414"  # lighter; button text
# the window (install has the About lines too) and the open log, in 96-dpi pixels
SIZE, DETAILS = {"update": (560, 424), "install": (560, 464)}, 190


def icon_path() -> Path | None:
    """Keepfold's .ico: beside the bundled payload (build.py), else the package's own."""
    here = Path(__file__).resolve().parent
    for p in (
        Path(getattr(sys, "_MEIPASS", here)) / "keepfold.ico",
        here.parent / "src" / "keepfold" / "assets" / "keepfold.ico",
    ):
        if p.is_file():
            return p
    return None


def logo_path(scale: float) -> Path | None:
    """Keepfold's mark as a PNG (installer/assets; beside the payload in the exe): the one of 48,
    72 or 96 px tall nearest to 48 logical pixels at `scale`."""
    here = Path(__file__).resolve().parent
    height = min((48, 72, 96), key=lambda n: abs(n - 48 * scale))
    for folder in (Path(getattr(sys, "_MEIPASS", here)), here / "assets"):
        if (p := folder / f"keepfold-mark-{height}.png").is_file():
            return p
    return None


def load_logo(scale: float) -> tk.PhotoImage | None:
    """The mark for the window (after the Tk root exists), or None: setup goes on without it."""
    if p := logo_path(scale):
        with suppress(Exception):
            return tk.PhotoImage(file=str(p))
    return None


def make_dpi_aware() -> None:
    """Per-monitor DPI awareness before the Tk root, so text is sharp; older Windows falls
    back to system awareness, anything else to none."""
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except AttributeError, OSError:
        with suppress(AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


def use_dark_title(root) -> None:
    """A dark title bar (DWMWA_USE_IMMERSIVE_DARK_MODE: 20, 19 on early Windows 10)."""
    import ctypes

    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                return
    except AttributeError, OSError:
        pass


def place_centred(root, w: int, h: int) -> None:
    """Centred, a little above the middle."""
    x, y = (root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 3
    root.geometry(f"{w}x{h}+{x}+{y}")


def set_chrome(root, title: str) -> None:
    root.title(title)
    if ico := icon_path():
        # never Tk's feather; dialogs get it too. A broken icon must not stop setup.
        with suppress(Exception):
            root.iconbitmap(default=str(ico))


def apply_style(root, c: dict, ui: tuple, px):
    """The ttk styles of the window: clam, whose colours can all be set, in the night colours."""
    st = ttk.Style(root)
    st.theme_use("clam")  # the one built-in theme whose colours can all be set
    st.configure(
        ".",
        background=c["ground"],
        foreground=c["ink"],
        font=ui,
        bordercolor=c["rule"],
        focuscolor=c["ink"],
    )
    _button_styles(st, c, px)
    _bar_styles(st, c, px)
    _field_styles(st, c, px)
    return st


def _button_styles(st, c: dict, px) -> None:
    """The primary (Lit), secondary (Quiet) and link buttons."""
    # the focus ring: a white border outside, the button's own text colour in the dotted inner box
    for name, bg, fg, hover, inner in (
        ("Lit", c["lit"], PAPER_INK, LIT_HOVER, PAPER_INK),
        ("Quiet", c["band"], c["ink"], BAND_HOVER, c["ink"]),
    ):
        st.configure(
            f"{name}.TButton",
            background=bg,
            foreground=fg,
            padding=(px(16), px(6)),
            bordercolor=bg,
            lightcolor=bg,
            darkcolor=bg,
            focuscolor=inner,
            focusthickness=2,
            relief="flat",
        )
        st.map(
            f"{name}.TButton",
            background=[("pressed", bg), ("active", hover)],
            lightcolor=[("active", hover)],
            darkcolor=[("active", hover)],
            bordercolor=[("focus", "#FFFFFF")],
        )
    st.configure(
        "Link.TButton",
        background=c["ground"],
        foreground=c["ink2"],
        padding=(px(2), px(4)),
        bordercolor=c["ground"],
        lightcolor=c["ground"],
        darkcolor=c["ground"],
        focuscolor=c["ink2"],
        relief="flat",
    )
    st.map("Link.TButton", foreground=[("active", c["lit"])], background=[("active", c["ground"])])


def _bar_styles(st, c: dict, px) -> None:
    """The progress bar: paper while it runs, rose once it failed."""
    for name, colour in (("Lit", c["lit"]), ("Failed", c["refresh"])):
        st.configure(
            f"{name}.Horizontal.TProgressbar",
            background=colour,
            troughcolor=c["panel"],
            bordercolor=c["panel"],
            lightcolor=colour,
            darkcolor=colour,
            arrowsize=px(6),  # clam's bar thickness
        )


def _field_styles(st, c: dict, px) -> None:
    """The folder field and the log's scrollbar."""
    st.configure(
        "TEntry",
        fieldbackground=c["panel"],
        foreground=c["ink"],
        insertcolor=c["ink"],
        bordercolor=c["rule"],
        lightcolor=c["panel"],
        darkcolor=c["panel"],
        padding=(px(8), px(5)),
        selectbackground=c["lit"],
        selectforeground=PAPER_INK,
    )
    st.map(
        "TEntry",
        bordercolor=[("disabled", c["rule"]), ("focus", c["lit"])],
        fieldbackground=[("disabled", c["ground"])],
        foreground=[("disabled", c["ink3"])],
    )
    st.configure(
        "Vertical.TScrollbar",
        background=c["band"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        arrowcolor=c["ink3"],
        lightcolor=c["band"],
        darkcolor=c["band"],
    )
    # clam greys a disabled scrollbar (a short log) light: keep it dark
    st.map(
        "Vertical.TScrollbar",
        background=[("disabled", c["band"]), ("active", BAND_HOVER)],
        arrowcolor=[("disabled", c["ink3"])],
    )
