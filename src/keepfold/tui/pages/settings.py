"""Settings: the list of settings on the left; the selected one's choices and what each does on
the right. A change shows on the next frame and is stored in config.yaml (`tui.prefs`).

The values are read once, when the page is opened, by a worker (the draw loop never touches
disk); a change is applied to the shell at once and written by a worker. A write that fails puts
the old value back and says so.
"""

from __future__ import annotations

import os
import threading

from keepfold.tui import prefs
from keepfold.tui.canvas import CREASE, DIM, GHOST, PAPER, SEL, VERM, Canvas
from keepfold.tui.cells import truncate
from keepfold.tui.messages import STRINGS, say
from keepfold.tui.pages.base import Page

LABEL_W = 14
_WRITE_LOCK = threading.Lock()  # one config write at a time, so the last change is the last stored


def _label(key: str) -> str:
    return say(f"settings.{key}")


def _option(key: str, option: str) -> str:
    """An option as shown: translated where the table has a word for it (a value, or a language
    named in the UI language); a language the `@meta` marks as a draft reads "hi (draft)"."""
    word = f"settings.lang.{option}" if key == prefs.LANGUAGE else f"settings.value.{option}"
    shown = say(word) if word in STRINGS else option
    if key == prefs.LANGUAGE and option in prefs.DRAFT_CODES:  # read off the draw loop, by `read`
        return f"{shown} ({say('settings.draft')})"
    return shown


def _about(key: str, value: str) -> str:
    """What a choice does; '' for one the table has no sentence for (a language code)."""
    text = f"settings.{key}.{value}"
    return say(text) if text in STRINGS else ""


def apply(shell, key: str, value: str) -> None:
    """Make a setting show on the next frame: the loop reads `shell.motion` and `shell.style`."""
    shell.prefs[key] = value
    if key == "shell.motion":
        shell.motion = value
    elif key in ("shell.colour", "shell.accent"):
        shell.style = prefs.style_for(shell.prefs, os.environ)


def _store_shown(shell, key: str) -> None:
    """Write what the page shows for `key` now. Each change runs this on its own thread, and the
    threads may run in any order; writing the value as read under the lock (not the one the change
    carried) makes the last write to run store the newest choice."""
    with _WRITE_LOCK:
        prefs.write(key, shell.prefs[key])


def change(shell, step: int, now: float) -> None:
    """The selected setting takes its next (or previous) choice, then is stored."""
    key = prefs.KEYS[shell.pref_sel]
    options = shell.pref_options[key]
    old = shell.prefs[key]
    new = options[(options.index(old) + step) % len(options)]
    if new == old:
        return
    apply(shell, key, new)

    def done(result: object) -> None:
        if isinstance(result, Exception):
            if shell.prefs[key] == new:  # a newer choice is on screen and gets stored: keep it
                apply(shell, key, old)
            shell.toast_at(say("settings.failed", name=_label(key)), now)

    shell.spawner.spawn(lambda: _store_shown(shell, key), done, keep=True)


def load(shell) -> None:
    """Read the values and choices from the config, off the draw loop."""

    def done(result: object) -> None:
        if isinstance(result, tuple):
            shell.prefs, shell.pref_options = result

    shell.spawner.spawn(prefs.read, done)


class Settings(Page):
    name, label, fkey = "settings", "Settings", "F6"
    summary_key = "page.settings"

    def head(self, shell, now: float) -> tuple[str, str]:
        return self.title(), say("settings.summary", n=len(prefs.KEYS))

    def hints(self, shell) -> list[tuple[str, str]]:
        return [
            ("\u2191\u2193", say("settings.hint.choose")),
            ("\u2190\u2192", say("settings.hint.change")),
            ("enter", say("settings.hint.next")),
        ]

    def enter(self, shell, now: float) -> None:
        load(shell)

    def keys(self, shell, key: str, now: float) -> bool:
        if shell.text or shell.prefs is None:
            return False
        if key in ("UP", "DOWN"):
            shell.pref_sel = (shell.pref_sel + (1 if key == "DOWN" else -1)) % len(prefs.KEYS)
        elif key in ("LEFT", "RIGHT", "ENTER"):
            change(shell, -1 if key == "LEFT" else 1, now)
        else:
            return False
        return True

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        if shell.prefs is None:
            canvas.put(grid.x, grid.top, say("settings.loading"), fg=DIM)
            return
        list_w = min(40, grid.w // 2)
        _draw_list(canvas, shell, grid, list_w)
        detail_x = grid.x + list_w + 6
        for y in range(grid.top, grid.bot + 1):
            canvas.put(detail_x - 3, y, "\u2502", fg=GHOST)
        _draw_detail(canvas, shell, detail_x, grid, grid.x + grid.w - detail_x)


def _draw_list(canvas: Canvas, shell, grid, width: int) -> None:
    step = 2 if grid.bot - grid.top + 1 >= 2 * len(prefs.KEYS) - 1 else 1
    for i, key in enumerate(prefs.KEYS):
        on = i == shell.pref_sel
        row, bg = grid.top + i * step, SEL if on else None
        if row > grid.bot:
            break
        canvas.put(grid.x, row, " " * width, bg=bg)
        if on:
            canvas.put(grid.x, row, "\u258c", fg=VERM, bg=bg)
        canvas.put(grid.x + 2, row, _label(key), fg=PAPER if on else CREASE, bg=bg, bold=on)
        value = truncate(_option(key, shell.prefs[key]), width - LABEL_W - 3)
        canvas.put(grid.x + 2 + LABEL_W, row, value, fg=PAPER if on else DIM, bg=bg)


def _draw_detail(canvas: Canvas, shell, x: int, grid, width: int) -> None:
    key = prefs.KEYS[shell.pref_sel]
    canvas.put(x, grid.top, _label(key), fg=PAPER, bold=True)
    canvas.put(x, grid.top + 1, truncate(say(f"settings.{key}.about"), width), fg=DIM)
    step = 2 if grid.bot - grid.top >= 3 + 2 * len(shell.pref_options[key]) else 1
    for i, option in enumerate(shell.pref_options[key]):
        on = option == shell.prefs[key]
        row = grid.top + 3 + i * step
        if row > grid.bot:
            break
        canvas.put(x, row, "\u25cf" if on else "\u25cb", fg=VERM if on else DIM, bold=on)
        canvas.put(x + 2, row, _option(key, option), fg=PAPER if on else CREASE, bold=on)
        if step == 2:
            canvas.put(x + 2, row + 1, truncate(_about(key, option), width - 2), fg=DIM)
