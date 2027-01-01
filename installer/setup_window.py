"""The install and update window: the steps, a progress bar with the time, plain status words,
the log under Show details, and the in-use question and the errors inside it, all in one dark
window that runs install() on a thread.
"""

from __future__ import annotations

import argparse
import queue
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import ttk

import setup_progress as sp
from setup_cortex import migrate, moved_text
from setup_dialogs import uninstall_window
from setup_install import install, version_of, wheel_in
from setup_locations import payload_dir
from setup_names import ABOUT, LOG, SetupError
from setup_processes import (
    end_brains,
    folders,
    in_use,
    in_use_all,
    parents,
    start_app,
    terminate,
    wait_pid,
)
from setup_theme import (
    DETAILS,
    NIGHT,
    PAPER_INK,
    SIZE,
    apply_style,
    load_logo,
    make_dpi_aware,
    place_centred,
    set_chrome,
    use_dark_title,
)

UI_FONT, SMALL_FONT = ("Segoe UI", 10), ("Segoe UI", 9)


def press_enter(focused, lit) -> None:
    """Enter runs the button that has keyboard focus (ttk buttons answer only Space), else the
    lit one (`lit`, or None)."""
    if focused is not None and focused.winfo_class() == "TButton":
        focused.invoke()
    elif lit:
        lit()


def label(parent, text="", fg="ink", font=UI_FONT, **kw) -> tk.Label:
    """A left-aligned label in the night colours; `fg` is a NIGHT key, `bg` the ground."""
    kw.setdefault("anchor", "w")
    return tk.Label(
        parent,
        text=text,
        bg=kw.pop("bg", NIGHT["ground"]),
        fg=NIGHT[fg],
        font=font,
        justify="left",
        **kw,
    )


def payload_version() -> str:
    """The bundled wheel's version; empty when the payload is incomplete (install() says what
    is missing)."""
    try:
        return version_of(wheel_in(payload_dir()))
    except SetupError:
        return ""


def window(opts: argparse.Namespace, say_file) -> int:
    """Install and update in one dark window: the steps, a progress bar with the time, plain
    status words, the log under Show details, and the in-use question and errors inside it."""
    make_dpi_aware()
    root = tk.Tk()
    if opts.uninstall:
        return uninstall_window(root, opts, say_file)
    return SetupWindow(root, opts, say_file).run()


class SetupWindow:
    """The window of one install or update run. `say_file` writes the log file; every line also
    goes to the log under Show details, which is where the progress bar reads its steps from."""

    def __init__(self, root, opts: argparse.Namespace, say_file) -> None:
        self.root, self.opts, self.say_file = root, opts, say_file
        self.mode = "update" if opts.update else "install"
        self.verb = "updated" if opts.update else "installed"
        self.version = payload_version()
        set_chrome(root, "Updating Keepfold" if opts.update else "Keepfold setup")
        self.scale = root.winfo_fpixels("1i") / 96
        width, height = SIZE[self.mode]
        self.w, self.h, self.wrap = self.px(width), self.px(height), self.px(width - 48)
        root.configure(bg=NIGHT["ground"])
        root.resizable(False, False)
        place_centred(root, self.w, self.h)
        apply_style(root, NIGHT, UI_FONT, self.px)
        self.progress = sp.start(self.mode, self.version)  # the steps' state, from the log lines
        self.failed = False
        self.t0 = self.t1 = None  # the clock's start and stop (time.monotonic)
        self.waited = False  # --wait-pid is waited for once
        self.moved = None  # install()'s (exit code, message) over a Cortex install
        self.code = 1  # the exit code: 0 once installed
        self.lines: queue.Queue = queue.Queue()
        self.keys = {"enter": None, "esc": None}
        self.shown = None  # the panel in the body
        self.rows: dict = {}
        self.failed_buttons: dict = {}
        self._build_frames()
        self._build_footer()
        self._build_details()
        self._build_steps()
        root.bind("<Return>", lambda _e: press_enter(root.focus_get(), self.keys["enter"]))
        root.bind("<Escape>", lambda _e: self.keys["esc"] and self.keys["esc"]())

    def px(self, n: float) -> int:
        """`n` 96-dpi pixels in this screen's pixels."""
        return round(n * self.scale)

    # ---- the widgets ----------------------------------------------------------------------

    def _build_frames(self) -> None:
        """The title block, and the footer and body frames under it."""
        c, px = NIGHT, self.px
        main = tk.Frame(self.root, bg=c["ground"], width=self.w, height=self.h)
        main.pack(fill="x")
        main.pack_propagate(False)
        head = tk.Frame(main, bg=c["ground"])
        head.pack(fill="x", padx=px(24), pady=(px(18), 0))
        brand = tk.Frame(head, bg=c["ground"])
        brand.pack(anchor="w", pady=(0, px(16)))
        self.logo = load_logo(self.scale)  # kept here: Tk drops an image nothing holds
        if self.logo:
            tk.Label(brand, image=self.logo, bg=c["ground"], bd=0).pack(side="left")
        label(brand, "Keepfold", "lit", ("Segoe UI Semibold", 15)).pack(side="left", padx=px(12))
        label(head, self._subtitle(), "ink2").pack(anchor="w")
        self.foot = tk.Frame(main, bg=c["ground"])
        self.foot.pack(side="bottom", fill="x", padx=px(24), pady=(0, px(18)))
        self.body = tk.Frame(main, bg=c["ground"])
        self.body.pack(fill="both", expand=True, padx=px(24), pady=(px(14), px(10)))

    def _subtitle(self) -> str:
        """The line under the title."""
        if self.opts.update:
            return "Updating to " + self.version if self.version else "Updating Keepfold"
        return f"Installing {sp.keepfold(self.version)}"

    def _build_footer(self) -> None:
        """The progress bar and clock, the status line, Show details and the action buttons."""
        c, px, foot = NIGHT, self.px, self.foot
        bar_row = tk.Frame(foot, bg=c["ground"])
        bar_row.pack(fill="x")
        self.bar = ttk.Progressbar(bar_row, style="Lit.Horizontal.TProgressbar", maximum=1000)
        self.bar.pack(side="left", fill="x", expand=True)
        self.clock = label(bar_row, "", "ink3", SMALL_FONT, width=10, anchor="e")
        self.clock.pack(side="right", padx=(px(12), 0))
        self.status = label(foot, "", wraplength=self.wrap)
        self.status.pack(fill="x", pady=(px(6), px(10)))
        row = tk.Frame(foot, bg=c["ground"])
        row.pack(fill="x")
        self.toggle = ttk.Button(row, text="Show details", style="Link.TButton", takefocus=True)
        self.toggle.pack(side="left")
        self.actions = tk.Frame(row, bg=c["ground"])
        self.actions.pack(side="right")

    def _build_details(self) -> None:
        """The log under Show details; it opens below the window's own height."""
        c, px = NIGHT, self.px
        self.details = tk.Frame(self.root, bg=c["ground"])
        self.log = tk.Text(
            self.details,
            height=1,
            bg=c["panel"],
            fg=c["ink2"],
            font=("Consolas", 9),
            bd=0,
            highlightthickness=0,
            wrap="word",
            padx=px(8),
            pady=px(6),
            state="disabled",
            insertbackground=c["ink"],
            selectbackground=c["lit"],
            selectforeground=PAPER_INK,
        )
        scroll = ttk.Scrollbar(self.details, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.toggle.configure(command=self.show_details)

    def _build_steps(self) -> None:
        """The body's steps panel: the About text (install), the steps, and the folder field."""
        c, px = NIGHT, self.px
        self.steps_panel = tk.Frame(self.body, bg=c["ground"])
        self.folder = tk.StringVar(value=str(self.opts.dir))
        self.entry = ttk.Entry(self.steps_panel, textvariable=self.folder)
        if not self.opts.update:
            label(self.steps_panel, ABOUT, "ink2", SMALL_FONT, wraplength=self.wrap).pack(
                fill="x", pady=(0, px(10))
            )
        for key, text in sp.steps(self.mode, self.version):
            self._build_step_row(key, text)
        if self.opts.update:
            self.rows["close"][0].pack_forget()  # shown only when programs must close

    def _build_step_row(self, key: str, text: str) -> None:
        """One step: its mark, its name, and (the install folder step) the folder field."""
        row = tk.Frame(self.steps_panel, bg=NIGHT["ground"])
        mark = label(row, "○", "ink3", ("Segoe UI Symbol", 10), width=2)
        mark.pack(side="left")
        name = label(row, text, "ink3")
        name.pack(side="left", fill="x")
        self.rows[key] = (row, mark, name)
        row.pack(fill="x", pady=self.px(2))
        if key == "folder":
            self.entry.pack(fill="x", padx=(self.px(26), 0), pady=(self.px(2), self.px(6)))

    def show_details(self, *, open_: bool | None = None) -> None:
        """Open or close the log (the Show details button toggles)."""
        open_ = not self.details.winfo_ismapped() if open_ is None else open_
        if open_:
            self.details.pack(fill="both", expand=True, padx=self.px(24), pady=(0, self.px(18)))
        else:
            self.details.pack_forget()
        self.root.geometry(f"{self.w}x{self.h + self.px(DETAILS) * open_}")
        self.toggle.configure(text="Hide details" if open_ else "Show details")

    def swap(self, panel, *, expand: bool = True) -> None:
        """Show `panel` in the body; the steps panel is kept for later, any other is destroyed."""
        old = self.shown
        if old is panel:
            return
        if old is self.steps_panel:
            old.pack_forget()  # kept: it comes back
        elif old is not None:
            old.destroy()
        panel.pack(fill="both" if expand else "x", expand=expand, anchor="n")
        self.shown = panel

    def buttons(self, items: list, *, esc=None) -> dict:
        """(text, command, lit) in order; Enter: the focused button, else the lit one."""
        for b in self.actions.winfo_children():
            b.destroy()
        self.keys.update(enter=None, esc=esc)
        made = {}
        for text, cmd, lit in items:
            b = made[text] = ttk.Button(
                self.actions,
                text=text,
                command=cmd,
                style="Lit.TButton" if lit else "Quiet.TButton",
            )
            b.pack(side="left", padx=(self.px(8), 0))
            if lit:
                self.keys["enter"] = cmd
                b.focus_set()
        return made

    def offer_open(self) -> None:
        """Installed: Open Keepfold (the lit button) or Close."""
        self.buttons(
            [("Open Keepfold", self.open_app, True), ("Close", self.root.destroy, False)],
            esc=self.root.destroy,
        )

    # ---- progress: the steps, the clock and the log ---------------------------------------

    def paint(self) -> None:
        """The steps' marks, the bar and the status line from the progress so far."""
        s, order = self.progress, list(sp.SPANS[self.mode])
        finished = s.fraction >= 1
        for key, (_, mark, name) in self.rows.items():
            i, cur = order.index(key), order.index(s.step)
            if i < cur or (i == cur and finished):
                mark.configure(text="✓", fg=NIGHT["ok"])
                name.configure(fg=NIGHT["ink2"])
            elif i == cur:
                mark.configure(
                    text="✕" if self.failed else "◐",
                    fg=NIGHT["refresh"] if self.failed else NIGHT["lit"],
                )
                name.configure(fg=NIGHT["ink"])
            else:
                mark.configure(text="○", fg=NIGHT["ink3"])
                name.configure(fg=NIGHT["ink3"])
        self.bar["value"] = s.fraction * 1000
        if not self.failed:
            self.status.configure(text=s.status)

    def tick(self) -> None:
        """The clock, twice a second."""
        if self.t0 is not None:
            self.clock.configure(text=sp.elapsed((self.t1 or time.monotonic()) - self.t0))
        self.root.after(500, self.tick)

    def say(self, line: str) -> None:
        """A line for the log file and, once drained, the log under Show details."""
        self.say_file(line)
        self.lines.put(line)

    def drain(self) -> None:
        """Move the said lines into the log, advance the steps by each, and repaint."""
        while not self.lines.empty():
            line = self.lines.get()
            self.log.configure(state="normal")
            self.log.insert("end", line + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
            self.progress = sp.progress(self.progress, line)
        self.paint()

    def pump(self) -> None:
        """Drain the said lines, ten times a second."""
        self.drain()
        self.root.after(100, self.pump)

    def run_in_thread(self, fn, then) -> None:
        """Run `fn` off the window's thread; `then(result)` runs on it, or the error panel."""

        def go():
            try:
                out = fn()
            except Exception as e:  # noqa: BLE001 - a failed wait or close: the error panel
                self.say_file(traceback.format_exc())
                self.root.after(0, self.finished, f"Something went wrong: {e}")
                return
            self.root.after(0, then, out)

        threading.Thread(target=go, daemon=True).start()

    # ---- the flow -------------------------------------------------------------------------

    def run(self) -> int:
        """Show the window until it closes; the exit code."""
        self.swap(self.steps_panel)
        self.paint()
        if self.opts.update:
            self.root.after(200, self.begin)
        else:
            self.buttons(
                [("Install", self.begin, True), ("Cancel", self.root.destroy, False)],
                esc=self.root.destroy,
            )
            self.entry.focus_set()
            self.entry.icursor("end")
        use_dark_title(self.root)
        self.pump()
        self.tick()
        self.root.mainloop()
        return self.code

    def begin(self) -> None:
        """Install or Update: take the folder, wait for the app (update), look for busy programs."""
        opts = self.opts
        if not opts.update:
            opts.dir = Path(self.folder.get()).expanduser().resolve()
            self.entry.configure(state="disabled")
            self.root.focus_set()  # off the field, so its amber focus ring goes
        self.failed, self.t0, self.t1 = False, self.t0 or time.monotonic(), None
        self.swap(self.steps_panel)
        self.buttons([])
        if opts.update and opts.wait_pid and not self.waited:
            self.waited = True
            self.say(f"waiting for process {opts.wait_pid} (the Keepfold app) to exit")
            self.run_in_thread(self.wait_app, lambda _: self.check_busy())
        else:
            self.check_busy()

    def wait_app(self) -> None:
        """Wait for `--wait-pid`, then for its launcher to let go of the folder."""
        opts = self.opts
        wait_pid(opts.wait_pid)
        for _ in range(10):  # its launcher, bin\keepfold-app.exe, exits a moment later
            if not in_use(opts.dir):
                break
            time.sleep(0.3)

    def check_busy(self) -> None:
        """Programs that hold the folder get a question; none: go."""
        opts = self.opts
        if busy := end_brains(
            in_use_all(opts.dir), lambda: in_use_all(opts.dir), *folders(opts.dir)
        ):
            self.ask_busy(busy)
        else:
            self.go()

    def ask_busy(self, busy: list) -> None:
        """The in-use question, inside the window: Close them and continue, or Cancel."""
        px = self.px
        panel = tk.Frame(self.body, bg=NIGHT["ground"])
        label(panel, "Keepfold is in use. These programs must close first:").pack(fill="x")
        for group in sp.group_in_use(busy, parents()):
            label(panel, group, "ink2").pack(fill="x", padx=(px(16), 0), pady=(px(4), 0))
        self.swap(panel)
        self.t1 = time.monotonic()
        self.progress = self.progress._replace(status="Nothing is closed until you choose.")
        self.buttons(
            [
                ("Close them and continue", lambda: self.close_them(busy), True),
                ("Cancel", self.cancel_busy, False),
            ],
            esc=self.cancel_busy,
        )

    def close_them(self, busy: list) -> None:
        """OK to the in-use question: end exactly those programs, then go."""
        opts = self.opts
        self.t1 = None
        self.swap(self.steps_panel)
        if "close" in self.rows:
            self.rows["close"][0].pack(fill="x", pady=self.px(2), before=self.rows["install"][0])
        self.buttons([])
        n = len(busy)
        self.say(
            f"closing {n} program{'s' * (n != 1)} that use Keepfold: "
            + "; ".join(f"{path} (process {pid})" for pid, path in busy)
        )
        # only those still running from the folder; install() checks again
        self.run_in_thread(
            lambda: terminate([pid for pid, _ in busy], *folders(opts.dir)), lambda _: self.go()
        )

    def cancel_busy(self) -> None:
        """Cancel on the in-use question: back to the steps, nothing closed."""
        self.swap(self.steps_panel)
        self.progress = self.progress._replace(status=f"Keepfold was not {self.verb}.")
        self.paint()
        if not self.opts.update:
            self.entry.configure(state="normal")
        self.buttons(
            [
                ("Update" if self.opts.update else "Install", self.begin, True),
                ("Close", self.root.destroy, False),
            ],
            esc=self.root.destroy,
        )

    def go(self) -> None:
        """Run install() on a thread."""
        self.run_in_thread(self.work, self.finished)

    def work(self) -> str | None:
        """install(), on the thread: None when it worked, else the error the panel shows."""
        try:
            self.moved = install(self.opts.dir, self.opts, self.say)
        except SetupError as e:
            return str(e)
        except Exception as e:  # noqa: BLE001
            self.say_file(traceback.format_exc())
            return f"Something went wrong: {e}"
        return None

    def finished(self, err: str | None) -> None:
        """install() returned: the error panel, the Cortex note, or the way out."""
        self.drain()  # the lines install() said before it returned
        self.t1 = time.monotonic()
        if err:
            return self.fail(err)
        self.code = 0
        if (moved := self.moved) and moved[0]:
            return self.moved_note(moved)
        if self.opts.update:
            start_app(self.opts.dir)
            self.say("opened the Keepfold app")
            self.buttons([("Close", self.root.destroy, True)], esc=self.root.destroy)
            self.root.after(3000, self.root.destroy)
        else:
            self.offer_open()
        return None

    def moved_note(self, moved: tuple) -> None:
        """Installed, but the Cortex data did not move: 2 (an old Cortex holds files) can be
        retried here, 1 points at keepfold doctor."""
        self.progress = self.progress._replace(status=moved_text(*moved))
        self.paint()
        if moved[0] == 2:
            self.buttons(
                [("Retry", self.retry, True), ("Close", self.root.destroy, False)],
                esc=self.root.destroy,
            )
        else:
            self.offer_open()

    def retry(self) -> None:
        """Run `keepfold migrate` again."""
        self.buttons([])
        self.run_in_thread(lambda: migrate(self.opts.dir, self.say)[0], self.after_retry)

    def after_retry(self, moved: tuple) -> None:
        """The retried migrate answered."""
        self.drain()
        if moved[0]:
            return self.moved_note(moved)
        self.progress = self.progress._replace(status=f"Keepfold is {self.verb}.")
        self.paint()
        self.offer_open()
        return None

    def open_app(self) -> None:
        start_app(self.opts.dir)
        self.root.destroy()

    # ---- the error panel ------------------------------------------------------------------

    def fail(self, err: str) -> None:
        """The error inside the window, with the log's path, Copy log and Close (Try again: an
        install over a folder that cannot hold Keepfold)."""
        self.failed = True
        self.paint()
        self.status.configure(text="")
        self.swap(self._error_panel(err), expand=False)
        self.bar.configure(style="Failed.Horizontal.TProgressbar")
        items = [("Try again", self.again, True)] if not self.opts.update else []
        items += [
            ("Copy log", self.copy_log, False),
            ("Close", self.root.destroy, self.opts.update),
        ]
        self.failed_buttons.update(self.buttons(items, esc=self.root.destroy))

    def _error_panel(self, err: str) -> tk.Frame:
        """The panel with a rose edge: what failed, in plain words, and where the full log is."""
        c, px = NIGHT, self.px
        panel = tk.Frame(self.body, bg=c["panel"])
        tk.Frame(panel, bg=c["refresh"], width=px(3)).pack(side="left", fill="y")
        inner = tk.Frame(panel, bg=c["panel"])
        inner.pack(side="left", fill="both", expand=True, padx=px(14), pady=px(12))
        wrap = self.wrap - px(34)
        label(
            inner,
            f"Keepfold was not {self.verb}.",
            "refresh",
            ("Segoe UI Semibold", 10),
            bg=c["panel"],
        ).pack(fill="x")
        label(inner, err, "ink", bg=c["panel"], wraplength=wrap).pack(fill="x", pady=(px(4), 0))
        label(
            inner,
            f"The full log is at {LOG}",
            "ink3",
            SMALL_FONT,
            bg=c["panel"],
            wraplength=wrap,
        ).pack(fill="x", pady=(px(6), 0))
        return panel

    def copy_log(self) -> None:
        """Copy the whole log file (else what the window shows) to the clipboard."""
        try:
            text = LOG.read_text(encoding="utf-8")
        except OSError:
            text = self.log.get("1.0", "end")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.failed_buttons["Copy log"].configure(text="Copied")

    def again(self) -> None:  # a folder that cannot hold Keepfold: pick another one
        self.entry.configure(state="normal")
        self.progress = sp.start(self.mode, self.version)
        self.failed, self.t0, self.t1 = False, None, None
        self.clock.configure(text="")
        self.bar.configure(style="Lit.Horizontal.TProgressbar")
        self.swap(self.steps_panel)
        self.paint()
        self.buttons(
            [("Install", self.begin, True), ("Cancel", self.root.destroy, False)],
            esc=self.root.destroy,
        )
        self.entry.focus_set()
