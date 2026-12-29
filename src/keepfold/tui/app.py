"""The keepfold shell: `main()` opens the terminal, plays the intro over the real start-up work,
unfolds into Home, and runs the loop (keys -> state -> one frame per tick) until the learner
quits. The terminal is put back on every way out (return, Ctrl+C, a crash, a signal).

Stdlib and the `tui` modules at import; the heavy parts load inside the boot thread. The intro
and the fold transitions live in `tui.intro` and `tui.fold`; a build without them cuts straight
to Home. Tests drive `main` through `Seams` (fake terminal, scripted keys, a fake clock).
"""

from __future__ import annotations

import contextlib
import importlib
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from keepfold.tui import boot, commands, jobs
from keepfold.tui import keys as keys_mod
from keepfold.tui import term as term_mod
from keepfold.tui.canvas import CREASE, Canvas, Screen, Style, detect_depth
from keepfold.tui.cells import text_width
from keepfold.tui.messages import say
from keepfold.tui.state import Shell

TICK_S = 1 / 60  # the loop's poll: keys wait at most this long
MOTIONS = ("full", "reduced", "off")
HALF = 0.5  # reduced motion plays the transitions at half length


def _wait_enter(prompt: str) -> None:
    """Block until the learner presses Enter (the terminal is theirs again, in cooked mode)."""
    with contextlib.suppress(EOFError, OSError):  # no stdin left to wait on: carry on
        input(f"\n{prompt} ")


@dataclass
class Seams:
    """What a test replaces: the terminal, the keys, the clock, the pause between frames, whether
    work runs on threads, the boot's shared record, and the two calls that need a real terminal."""

    term: term_mod.Term | None = None
    keys: Any = None
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    threaded: bool = True
    ctx: boot.Ctx | None = None
    attached: Callable[[list[str]], int] = jobs.run_attached
    wait_enter: Callable[[str], None] = _wait_enter


@dataclass
class Settings:
    """What the config and the environment say about how the shell looks and moves."""

    motion: str
    style: Style
    intro: bool


def read_settings(env: dict[str, str], *, no_motion: bool) -> Settings:
    """`shell.motion`, `shell.colour`, `shell.accent` and `shell.intro` from the config; the
    `--no-motion` flag and KEEPFOLD_NO_MOTION=1 switch the motion off. Bad values fall back."""
    from keepfold import taint

    block = taint.config().get("shell")
    block = block if isinstance(block, dict) else {}
    motion = block.get("motion")
    motion = motion if motion in MOTIONS else "full"
    if no_motion or env.get("KEEPFOLD_NO_MOTION") == "1":
        motion = "off"
    accent = (
        str(block.get("accent")) if block.get("accent") in ("vermilion", "ink") else "vermilion"
    )
    colour = str(block.get("colour")) if block.get("colour") in ("auto", "16", "none") else "auto"
    return Settings(motion, Style(detect_depth(env, colour), accent), block.get("intro") != "never")


def _transition(name: str) -> ModuleType | None:
    """`tui.intro` or `tui.fold`, or None when this build does not have it yet."""
    try:
        return importlib.import_module(f"keepfold.tui.{name}")
    except ModuleNotFoundError as e:
        if e.name != f"keepfold.tui.{name}":
            raise  # the module is there and one of its own imports is missing: a real bug
        return None


def _print_help() -> int:
    """This console cannot draw the shell: print today's help instead."""
    from keepfold.cli import app

    app(["--help"])  # exits 0 through click's SystemExit
    return 0


@dataclass
class Session:
    """The live pieces of one run: the terminal, the screen over it, the key source, the seams."""

    term: term_mod.Term
    screen: Screen
    keys: Any
    seams: Seams

    def size(self) -> tuple[int, int]:
        return self.term.size()

    def now(self) -> float:
        return self.seams.clock()

    def pause(self) -> None:
        self.seams.sleep(TICK_S)


# ---------- opening ----------


def _boot_done(main: boot.Boot, elapsed: float, *, joined: bool) -> bool:
    cap = boot.CAP_JOINED if joined else boot.CAP_LOCAL
    return main.critical_done() or elapsed >= cap


def _centered(message: str, width: int, height: int) -> Canvas:
    """A blank screen with one line of text in the middle."""
    canvas = Canvas(width, height)
    canvas.put((width - text_width(message)) // 2, height // 2, message, fg=CREASE)
    return canvas


def _wait_for_boot(main: boot.Boot, session: Session, *, joined: bool) -> str:
    """No intro: a one-line wait until the start-up steps are done. Returns the letters typed."""
    typed: list[str] = []
    started = time.monotonic()
    while True:
        for key in session.keys.read():
            if key == "C-C":
                raise KeyboardInterrupt
            if len(key) == 1 and key.isprintable():
                typed.append(key)
        if _boot_done(main, time.monotonic() - started, joined=joined):
            return "".join(typed)
        session.screen.show(_centered(say("boot.waiting"), *session.size()))
        session.pause()


def _open(main: boot.Boot, session: Session, settings: Settings, *, joined: bool) -> str:
    """The intro over the start-up work (or a plain wait); the letters typed while it ran."""
    intro = _transition("intro") if settings.intro else None
    if intro is None:
        return _wait_for_boot(main, session, joined=joined)
    return intro.play(session.screen, session.keys, main, joined=joined, mode=settings.motion)


def _unfold(shell: Shell, session: Session) -> str | None:
    """The fold opening up onto Home; keys typed meanwhile are the shell's. 'quit' on Ctrl+C."""
    fold = _transition("fold")
    if fold is None or shell.motion == "off":
        return None
    length = fold.FOLD_S * (HALF if shell.motion == "reduced" else 1.0)
    started = time.monotonic()
    while (progress := (time.monotonic() - started) / length) < 1:
        now = session.now()
        for key in session.keys.read():
            if shell.handle(key, now) == commands.QUIT:
                return commands.QUIT
        width, height = session.size()
        session.screen.show(fold.unfold(shell.canvas(width, height, now), progress))
        session.pause()
    return None


# ---------- the loop ----------


def _fold_out(shell: Shell, session: Session) -> None:
    fold = _transition("fold")
    if fold is not None:
        draw = lambda: shell.canvas(*session.size(), session.now())  # noqa: E731
        fold.out(session.screen, draw, shell.motion)


def _run_suspended(action: commands.Suspend, shell: Shell, session: Session) -> None:
    """Give the terminal to a command that asks questions, then take it back and redraw."""
    _fold_out(shell, session)
    session.term.restore()
    code = session.seams.attached(action.argv)
    session.seams.wait_enter(say("suspend.back"))
    session.term.__enter__()  # alternate screen and raw input again
    session.screen.invalidate()
    session.keys.read()  # whatever was typed while the command ran is not ours
    shell.after_suspend(action.name, code, session.now())


def _loop(shell: Shell, session: Session) -> None:
    """Keys, finished jobs, then one frame when anything on screen changed."""
    last, dirty = None, True
    while True:
        now = session.now()
        for key in session.keys.read():
            dirty = True
            if shell.handle(key, now) == commands.QUIT:
                return
        dirty = shell.spawner.pump() or dirty
        while shell.actions:
            _run_suspended(shell.actions.pop(0), shell, session)
            dirty = True
        size = session.size()
        signature = shell.signature(now, size)
        if dirty or signature != last:
            session.screen.show(shell.canvas(*size, now))
            last, dirty = signature, False
        session.pause()


def _version() -> str:
    from keepfold import brain_proto

    try:
        return brain_proto.dist_version("keepfold")
    except Exception:  # noqa: BLE001  a missing dist-info must not stop the shell opening
        return ""


def _finish_boot(main: boot.Boot, session: Session) -> None:
    """Quitting during a vault upgrade waits for it (a cut upgrade must not be left half done)."""
    if not main.must_finish():
        main.stop()
        return
    session.screen.show(_centered(say("quit.finishing"), *session.size()))
    main.join()


def _run(session: Session, settings: Settings) -> None:
    """Boot, open, loop, close: everything between entering and restoring the terminal."""
    from keepfold import remote

    joined = remote.joined()
    ctx = session.seams.ctx or boot.Ctx(joined=joined)
    main, warm = boot.start(joined, ctx)
    try:
        with boot.fast_switch():
            typed = _open(main, session, settings, joined=joined)
        spawner = jobs.Spawner(threaded=session.seams.threaded)
        shell = Shell(ctx, warm=warm, motion=settings.motion, spawner=spawner, version=_version())
        shell.set_text(typed, session.now())
        if _unfold(shell, session) != commands.QUIT:
            _loop(shell, session)
        _fold_out(shell, session)
    finally:
        _finish_boot(main, session)


def main(force: bool = False, no_motion: bool = False, *, seams: Seams | None = None) -> int:
    """Run the shell and return its exit code. `force` and `no_motion` come from `keepfold
    shell`; whether bare `keepfold` may open the shell at all is decided before this is called."""
    del force  # the entry and the `shell` command have already passed the gate
    seams = seams or Seams()
    settings = read_settings(dict(os.environ), no_motion=no_motion)
    term = seams.term or term_mod.Term()
    keys = seams.keys or keys_mod.open_keys()
    try:
        with term:
            _run(Session(term, Screen(term, settings.style), keys, seams), settings)
    except term_mod.TermError:
        return _print_help()
    except KeyboardInterrupt:
        pass  # Ctrl+C during the intro: the terminal is already restored
    except Exception as e:  # noqa: BLE001  one stderr line and the crash log, never a traceback
        _report_crash(e)
        return 1
    finally:
        keys.close()
    print(say("quit.line"))
    return 0


def _report_crash(error: Exception) -> None:
    from keepfold import crashlog

    crashlog.record("tui", error)
    print(say("boot.crash", error=type(error).__name__), file=sys.stderr)
