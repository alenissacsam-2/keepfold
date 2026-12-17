"""KeepfoldSetup.exe: installs Keepfold for the current user, no admin rights (docs/INSTALL.md).

Stdlib only. The exe bundles `payload/uv.exe` and `payload/keepfold-*.whl`
(installer/build.py); `uv tool install` then fetches Python 3.14 and the dependencies into the
install folder (pinned to uv.lock by `payload/constraints.txt`). `--uninstall` first takes
Keepfold out of the AI apps (`keepfold disconnect`, unless --keep-ai-apps), then deletes only what
install made, then the shortcuts, PATH entry, Start at login and registry key; never the vault
or ~/.keepfold. `--update` (the app's Update now) updates the existing
install without questions, after `--wait-pid` (the app) exits, then reopens the app. Over a
Cortex install (0.6.1 and older) it also runs `keepfold migrate` and retires the old install
(`retire_old`).
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

import setup_progress as sp
from setup_appdata import appdata
from setup_cortex import migrate, moved_text
from setup_delete import remove_later
from setup_install import install, version_of, wheel_in
from setup_locations import installed_dir, payload_dir, suggested_dir
from setup_names import ABOUT, EXE, KEPT, LOG, SetupError
from setup_processes import (
    end_brains,
    folders,
    in_use,
    in_use_all,
    in_use_text,
    parents,
    start_app,
    terminate,
    wait_pid,
)
from setup_uninstall import uninstall

"""KeepfoldSetup.exe: installs Keepfold for the current user, no admin rights (docs/INSTALL.md).

Stdlib only. The exe bundles `payload/uv.exe` and `payload/keepfold-*.whl`
(installer/build.py); `uv tool install` then fetches Python 3.14 and the dependencies into the
install folder (pinned to uv.lock by `payload/constraints.txt`). `--uninstall` first takes
Keepfold out of the AI apps (`keepfold disconnect`, unless --keep-ai-apps), then deletes only what
install made, then the shortcuts, PATH entry, Start at login and registry key; never the vault
or ~/.keepfold. `--update` (the app's Update now) updates the existing
install without questions, after `--wait-pid` (the app) exits, then reopens the app. Over a
Cortex install (0.6.1 and older) it also runs `keepfold migrate` and retires the old install
(`retire_old`).
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog=EXE, description="Install or uninstall Keepfold.")
    p.add_argument("--quiet", action="store_true", help="No window; the log says what happened.")
    p.add_argument("--dir", type=Path, default=None, help="Install folder.")
    p.add_argument("--no-shortcuts", action="store_true")
    p.add_argument("--no-path", action="store_true")
    p.add_argument("--no-registry", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    p.add_argument(
        "--keep-ai-apps",
        action="store_true",
        help="Uninstall without removing Keepfold from Claude and other AI apps.",
    )
    p.add_argument(
        "--remove-app-data",
        action="store_true",
        help="Uninstall also deletes Keepfold's data folders in ~/.keepfold "
        "(never the vault, never backups unless --remove-backups).",
    )
    p.add_argument(
        "--remove-backups",
        action="store_true",
        help="With --remove-app-data: also delete ~/.keepfold/backups.",
    )
    p.add_argument(
        "--update",
        action="store_true",
        help="Update the existing install without questions, then open the app.",
    )
    p.add_argument(
        "--wait-pid",
        type=int,
        default=None,
        help="First wait (up to 60 s) for this process to exit.",
    )
    a = p.parse_args(argv)
    a.dir = (a.dir or (installed_dir() if a.update else suggested_dir())).expanduser().resolve()
    if a.update:  # the PATH entry already points at the same files; shortcuts: make_shortcuts
        a.no_path = True
    return a


# ---- Windows: registry, PATH broadcast, shortcuts -------------------------------------------


# ---- Windows: the programs that hold files in the install folder ----------------------------


# ---- install and uninstall ------------------------------------------------------------------


# ---- an upgrade over Cortex (0.6.1 and older) -----------------------------------------------


# ---- the window -----------------------------------------------------------------------------


def ask_close(root, title: str, busy: list, verb: str, d: Path) -> bool:
    """Ask before ending the programs that hold the folder; OK ends exactly those."""
    import tkinter as tk
    from tkinter import ttk

    dlg, ok = tk.Toplevel(root), []
    dlg.title(title)
    dlg.transient(root)
    f = ttk.Frame(dlg, padding=16)
    f.pack(fill="both", expand=True)
    ttk.Label(
        f, text=in_use_text(busy) + f" Close them and {verb}?", wraplength=420, justify="left"
    ).pack(anchor="w")
    row = ttk.Frame(f)
    row.pack(anchor="e", pady=(12, 0))
    ttk.Button(
        row, text=f"Close them and {verb}", command=lambda: (ok.append(1), dlg.destroy())
    ).pack(side="left")
    ttk.Button(row, text="Cancel", command=dlg.destroy).pack(side="left", padx=(8, 0))
    dlg.grab_set()
    root.wait_window(dlg)
    if ok:
        terminate([pid for pid, _ in busy], d)  # install() and uninstall() check again
    return bool(ok)


def ask_app_data(root, title: str, opts: argparse.Namespace) -> None:
    """Two unticked boxes (data, backups) with the sizes; OK sets opts.remove_app_data /
    remove_backups. Closing the window leaves both off."""
    import tkinter as tk
    from tkinter import ttk

    home = Path.home() / ".keepfold"
    rows = [(p, n) for p, n, v in appdata.folders(home, appdata.config_vault(home)) if not v]
    data = sum(n for p, n in rows if p.name != appdata.BACKUPS)
    bak = sum(n for p, n in rows if p.name == appdata.BACKUPS)
    if not rows:
        return
    dlg = tk.Toplevel(root)
    dlg.title(title)
    dlg.transient(root)
    f = ttk.Frame(dlg, padding=16)
    f.pack(fill="both", expand=True)
    a, b = tk.BooleanVar(), tk.BooleanVar()
    ttk.Checkbutton(
        f,
        variable=a,
        text="Also remove Keepfold's data (models, logs, chat copies): " + appdata.human(data),
    ).pack(anchor="w")
    if bak:
        ttk.Checkbutton(
            f,
            variable=b,
            text="Also remove my backups: " + appdata.human(bak) + " (they cannot be recovered)",
        ).pack(anchor="w", pady=(6, 0))
    ttk.Label(f, text="Your vault is never removed.").pack(anchor="w", pady=(6, 0))

    def ok():
        opts.remove_app_data = a.get() or b.get()
        opts.remove_backups = b.get()
        dlg.destroy()

    ttk.Button(f, text="OK", command=ok).pack(anchor="e", pady=(12, 0))
    dlg.grab_set()
    root.wait_window(dlg)


def press_enter(focused, lit) -> None:
    """Enter runs the button that has keyboard focus (ttk buttons answer only Space), else the
    lit one (`lit`, or None)."""
    if focused is not None and focused.winfo_class() == "TButton":
        focused.invoke()
    elif lit:
        lit()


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
SIZE, DETAILS = {"update": (560, 380), "install": (560, 420)}, 190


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


def _dpi_aware() -> None:
    """Per-monitor DPI awareness before the Tk root, so text is sharp; older Windows falls
    back to system awareness, anything else to none."""
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except AttributeError, OSError:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except AttributeError, OSError:
            pass


def _dark_title(root) -> None:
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


def _place(root, w: int, h: int) -> None:
    """Centred, a little above the middle."""
    x, y = (root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 3
    root.geometry(f"{w}x{h}+{x}+{y}")


def _chrome(root, title: str) -> None:
    root.title(title)
    if ico := icon_path():
        try:
            root.iconbitmap(default=str(ico))  # never Tk's feather; dialogs get it too
        except Exception:  # noqa: BLE001 - a broken icon must not stop setup
            pass


def _style(root, c: dict, ui: tuple, px):
    from tkinter import ttk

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
    st.configure(
        "Lit.Horizontal.TProgressbar",
        background=c["lit"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        lightcolor=c["lit"],
        darkcolor=c["lit"],
        arrowsize=px(6),
    )  # clam's bar thickness
    st.configure(
        "Failed.Horizontal.TProgressbar",
        background=c["refresh"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        lightcolor=c["refresh"],
        darkcolor=c["refresh"],
        arrowsize=px(6),
    )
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
    return st


def window(opts: argparse.Namespace, say_file) -> int:
    """Install and update in one dark window: the steps, a progress bar with the time, plain
    status words, the log under Show details, and the in-use question and errors inside it."""
    import tkinter as tk
    from tkinter import ttk

    _dpi_aware()
    root = tk.Tk()
    if opts.uninstall:
        return uninstall_window(root, opts, say_file)
    c, mode = NIGHT, "update" if opts.update else "install"
    verb = "updated" if opts.update else "installed"
    try:
        version = version_of(wheel_in(payload_dir()))
    except SetupError:
        version = ""  # install() says what is missing
    _chrome(root, "Updating Keepfold" if opts.update else "Keepfold setup")
    scale = root.winfo_fpixels("1i") / 96

    def px(n: float) -> int:
        return round(n * scale)

    w, h = px(SIZE[mode][0]), px(SIZE[mode][1])
    wrap = px(SIZE[mode][0] - 48)
    root.configure(bg=c["ground"])
    root.resizable(False, False)
    _place(root, w, h)
    ui, small = ("Segoe UI", 10), ("Segoe UI", 9)
    _style(root, c, ui, px)

    def label(parent, text="", fg="ink", font=ui, **kw):
        kw.setdefault("anchor", "w")
        return tk.Label(
            parent,
            text=text,
            bg=kw.pop("bg", c["ground"]),
            fg=c[fg],
            font=font,
            justify="left",
            **kw,
        )

    main_ = tk.Frame(root, bg=c["ground"], width=w, height=h)
    main_.pack(fill="x")
    main_.pack_propagate(False)
    head = tk.Frame(main_, bg=c["ground"])
    head.pack(fill="x", padx=px(24), pady=(px(18), 0))
    label(head, "Keepfold", "lit", ("Segoe UI Semibold", 13)).pack(anchor="w")
    label(
        head,
        ("Updating to " + version if version else "Updating Keepfold")
        if opts.update
        else f"Installing {sp.keepfold(version)}",
        "ink2",
    ).pack(anchor="w")

    foot = tk.Frame(main_, bg=c["ground"])
    foot.pack(side="bottom", fill="x", padx=px(24), pady=(0, px(18)))
    body = tk.Frame(main_, bg=c["ground"])
    body.pack(fill="both", expand=True, padx=px(24), pady=(px(14), px(10)))

    bar_row = tk.Frame(foot, bg=c["ground"])
    bar_row.pack(fill="x")
    bar = ttk.Progressbar(bar_row, style="Lit.Horizontal.TProgressbar", maximum=1000)
    bar.pack(side="left", fill="x", expand=True)
    clock = label(bar_row, "", "ink3", small, width=10, anchor="e")
    clock.pack(side="right", padx=(px(12), 0))
    status = label(foot, "", wraplength=wrap)
    status.pack(fill="x", pady=(px(6), px(10)))
    row = tk.Frame(foot, bg=c["ground"])
    row.pack(fill="x")
    toggle = ttk.Button(row, text="Show details", style="Link.TButton", takefocus=True)
    toggle.pack(side="left")
    actions = tk.Frame(row, bg=c["ground"])
    actions.pack(side="right")

    details = tk.Frame(root, bg=c["ground"])
    log = tk.Text(
        details,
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
    scroll = ttk.Scrollbar(details, orient="vertical", command=log.yview)
    log.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    log.pack(side="left", fill="both", expand=True)

    def show_details(open_: bool | None = None) -> None:
        open_ = not details.winfo_ismapped() if open_ is None else open_
        if open_:
            details.pack(fill="both", expand=True, padx=px(24), pady=(0, px(18)))
        else:
            details.pack_forget()
        root.geometry(f"{w}x{h + px(DETAILS) * open_}")
        toggle.configure(text="Hide details" if open_ else "Show details")

    toggle.configure(command=show_details)

    # ---- the body: steps, or the in-use question, or the error -----------------------------
    rows: dict = {}
    steps_panel = tk.Frame(body, bg=c["ground"])
    folder = tk.StringVar(value=str(opts.dir))
    entry = ttk.Entry(steps_panel, textvariable=folder)
    if not opts.update:
        label(steps_panel, ABOUT, "ink2", small, wraplength=wrap).pack(fill="x", pady=(0, px(10)))
    for key, text in sp.steps(mode, version):
        r = tk.Frame(steps_panel, bg=c["ground"])
        mark = label(r, "○", "ink3", ("Segoe UI Symbol", 10), width=2)
        mark.pack(side="left")
        name = label(r, text, "ink3")
        name.pack(side="left", fill="x")
        rows[key] = (r, mark, name)
        r.pack(fill="x", pady=px(2))
        if key == "folder":
            entry.pack(fill="x", padx=(px(26), 0), pady=(px(2), px(6)))
    if opts.update:
        rows["close"][0].pack_forget()  # shown only when programs must close
    shown = {"panel": None}

    def swap(panel, expand: bool = True) -> None:
        old = shown["panel"]
        if old is panel:
            return
        if old is steps_panel:
            old.pack_forget()  # kept: it comes back
        elif old is not None:
            old.destroy()
        panel.pack(fill="both" if expand else "x", expand=expand, anchor="n")
        shown["panel"] = panel

    st = {"s": sp.start(mode, version), "failed": False, "t0": None, "t1": None}
    result = {"code": 1}
    lines: queue.Queue = queue.Queue()

    def paint() -> None:
        s, order = st["s"], list(sp.SPANS[mode])
        finished = s.fraction >= 1
        for key, (_, mark, name) in rows.items():
            i, cur = order.index(key), order.index(s.step)
            if i < cur or (i == cur and finished):
                mark.configure(text="✓", fg=c["ok"])
                name.configure(fg=c["ink2"])
            elif i == cur:
                mark.configure(
                    text="✕" if st["failed"] else "◐", fg=c["refresh"] if st["failed"] else c["lit"]
                )
                name.configure(fg=c["ink"])
            else:
                mark.configure(text="○", fg=c["ink3"])
                name.configure(fg=c["ink3"])
        bar["value"] = s.fraction * 1000
        if not st["failed"]:
            status.configure(text=s.status)

    def tick() -> None:
        if st["t0"] is not None:
            clock.configure(text=sp.elapsed((st["t1"] or time.monotonic()) - st["t0"]))
        root.after(500, tick)

    def say(line: str) -> None:
        say_file(line)
        lines.put(line)

    def drain() -> None:
        while not lines.empty():
            line = lines.get()
            log.configure(state="normal")
            log.insert("end", line + "\n")
            log.see("end")
            log.configure(state="disabled")
            st["s"] = sp.progress(st["s"], line)
        paint()

    def pump() -> None:
        drain()
        root.after(100, pump)

    keys = {"enter": None, "esc": None}

    def buttons(items: list, esc=None) -> dict:
        """(text, command, lit) in order; Enter: the focused button, else the lit one."""
        for b in actions.winfo_children():
            b.destroy()
        keys.update(enter=None, esc=esc)
        made = {}
        for text, cmd, lit in items:
            b = made[text] = ttk.Button(
                actions, text=text, command=cmd, style="Lit.TButton" if lit else "Quiet.TButton"
            )
            b.pack(side="left", padx=(px(8), 0))
            if lit:
                keys["enter"] = cmd
                b.focus_set()
        return made

    root.bind("<Return>", lambda _e: press_enter(root.focus_get(), keys["enter"]))
    root.bind("<Escape>", lambda _e: keys["esc"] and keys["esc"]())

    def run_in_thread(fn, then) -> None:
        def go():
            try:
                out = fn()
            except Exception as e:  # noqa: BLE001 - a failed wait or close: the error panel
                say_file(traceback.format_exc())
                root.after(0, finished, f"Something went wrong: {e}")
                return
            root.after(0, then, out)

        threading.Thread(target=go, daemon=True).start()

    # ---- the flow -------------------------------------------------------------------------
    def begin() -> None:
        if not opts.update:
            opts.dir = Path(folder.get()).expanduser().resolve()
            entry.configure(state="disabled")
            root.focus_set()  # off the field, so its amber focus ring goes
        st.update(failed=False, t0=st["t0"] or time.monotonic(), t1=None)
        swap(steps_panel)
        buttons([])
        if opts.update and opts.wait_pid and not st.get("waited"):
            st["waited"] = True
            say(f"waiting for process {opts.wait_pid} (the Keepfold app) to exit")
            run_in_thread(wait_app, lambda _: check_busy())
        else:
            check_busy()

    def wait_app() -> None:
        wait_pid(opts.wait_pid)
        for _ in range(10):  # its launcher, bin\keepfold-app.exe, exits a moment later
            if not in_use(opts.dir):
                break
            time.sleep(0.3)

    def check_busy() -> None:
        if busy := end_brains(
            in_use_all(opts.dir), lambda: in_use_all(opts.dir), *folders(opts.dir)
        ):
            ask_busy(busy)
        else:
            go()

    def ask_busy(busy: list) -> None:
        panel = tk.Frame(body, bg=c["ground"])
        label(panel, "Keepfold is in use. These programs must close first:").pack(fill="x")
        for group in sp.group_in_use(busy, parents()):
            label(panel, group, "ink2").pack(fill="x", padx=(px(16), 0), pady=(px(4), 0))
        swap(panel)
        st["t1"] = time.monotonic()
        st["s"] = st["s"]._replace(status="Nothing is closed until you choose.")

        def close_them() -> None:
            st["t1"] = None
            swap(steps_panel)
            if "close" in rows:
                rows["close"][0].pack(fill="x", pady=px(2), before=rows["install"][0])
            buttons([])
            n = len(busy)
            say(
                f"closing {n} program{'s' * (n != 1)} that use Keepfold: "
                + "; ".join(f"{path} (process {pid})" for pid, path in busy)
            )
            # only those still running from the folder; install() checks again
            run_in_thread(
                lambda: terminate([pid for pid, _ in busy], *folders(opts.dir)), lambda _: go()
            )

        def cancel() -> None:
            swap(steps_panel)
            st["s"] = st["s"]._replace(status=f"Keepfold was not {verb}.")
            paint()
            if not opts.update:
                entry.configure(state="normal")
            buttons(
                [
                    ("Update" if opts.update else "Install", begin, True),
                    ("Close", root.destroy, False),
                ],
                esc=root.destroy,
            )

        buttons(
            [("Close them and continue", close_them, True), ("Cancel", cancel, False)], esc=cancel
        )

    def go() -> None:
        def work():
            try:
                st["moved"] = install(opts.dir, opts, say)
            except SetupError as e:
                return str(e)
            except Exception as e:  # noqa: BLE001
                say_file(traceback.format_exc())
                return f"Something went wrong: {e}"
            return None

        run_in_thread(work, finished)

    def finished(err: str | None) -> None:
        drain()  # the lines install() said before it returned
        st["t1"] = time.monotonic()
        if err:
            return failed(err)
        result["code"] = 0
        if (moved := st.get("moved")) and moved[0]:
            return moved_note(moved)
        if opts.update:
            start_app(opts.dir)
            say("opened the Keepfold app")
            buttons([("Close", root.destroy, True)], esc=root.destroy)
            root.after(3000, root.destroy)
        else:
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

    def moved_note(moved: tuple) -> None:
        """Installed, but the Cortex data did not move: 2 (an old Cortex holds files) can be
        retried here, 1 points at keepfold doctor."""
        st["s"] = st["s"]._replace(status=moved_text(*moved))
        paint()
        if moved[0] == 2:
            buttons([("Retry", retry, True), ("Close", root.destroy, False)], esc=root.destroy)
        else:
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

    def retry() -> None:
        buttons([])

        def after(moved: tuple) -> None:
            drain()
            if moved[0]:
                return moved_note(moved)
            st["s"] = st["s"]._replace(status=f"Keepfold is {verb}.")
            paint()
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

        run_in_thread(lambda: migrate(opts.dir, say)[0], after)

    def failed(err: str) -> None:
        st["failed"] = True
        paint()
        status.configure(text="")
        panel = tk.Frame(body, bg=c["panel"])
        tk.Frame(panel, bg=c["refresh"], width=px(3)).pack(side="left", fill="y")
        inner = tk.Frame(panel, bg=c["panel"])
        inner.pack(side="left", fill="both", expand=True, padx=px(14), pady=px(12))
        label(
            inner, f"Keepfold was not {verb}.", "refresh", ("Segoe UI Semibold", 10), bg=c["panel"]
        ).pack(fill="x")
        label(inner, err, "ink", bg=c["panel"], wraplength=wrap - px(34)).pack(
            fill="x", pady=(px(4), 0)
        )
        label(
            inner,
            f"The full log is at {LOG}",
            "ink3",
            small,
            bg=c["panel"],
            wraplength=wrap - px(34),
        ).pack(fill="x", pady=(px(6), 0))
        swap(panel, expand=False)
        bar.configure(style="Failed.Horizontal.TProgressbar")
        made: dict = {}

        def copy_log() -> None:
            try:
                text = LOG.read_text(encoding="utf-8")
            except OSError:
                text = log.get("1.0", "end")
            root.clipboard_clear()
            root.clipboard_append(text)
            made["Copy log"].configure(text="Copied")

        def again() -> None:  # a folder that cannot hold Keepfold: pick another one
            entry.configure(state="normal")
            st["s"] = sp.start(mode, version)
            st.update(failed=False, t0=None, t1=None)
            clock.configure(text="")
            bar.configure(style="Lit.Horizontal.TProgressbar")
            swap(steps_panel)
            paint()
            buttons([("Install", begin, True), ("Cancel", root.destroy, False)], esc=root.destroy)
            entry.focus_set()

        items = [("Try again", again, True)] if not opts.update else []
        items += [("Copy log", copy_log, False), ("Close", root.destroy, opts.update)]
        made.update(buttons(items, esc=root.destroy))

    def open_app() -> None:
        start_app(opts.dir)
        root.destroy()

    swap(steps_panel)
    paint()
    if opts.update:
        root.after(200, begin)
    else:
        buttons([("Install", begin, True), ("Cancel", root.destroy, False)], esc=root.destroy)
        entry.focus_set()
        entry.icursor("end")
    _dark_title(root)
    pump()
    tick()
    root.mainloop()
    return result["code"]


def uninstall_window(root, opts: argparse.Namespace, say_file) -> int:
    """Uninstall keeps Windows' own questions (message boxes), with Keepfold's icon."""
    from tkinter import messagebox

    root.withdraw()
    _chrome(root, "Uninstall Keepfold")
    t = "Uninstall Keepfold"
    if not messagebox.askyesno(
        t,
        f"Remove Keepfold from {opts.dir}?\n\n"
        "Your vault (your notes) and your settings in ~/.keepfold "
        "are kept.",
    ):
        return 1
    if not opts.keep_ai_apps:
        opts.keep_ai_apps = not messagebox.askyesno(
            t,
            "Also remove Keepfold from Claude and other AI apps?\n\nYes is best: without "
            "Keepfold installed, they would show a Keepfold error each time they start.",
        )
    if not opts.remove_app_data:
        ask_app_data(root, t, opts)
    try:
        busy = end_brains(in_use(opts.dir), lambda: in_use(opts.dir), opts.dir)
        if busy and not ask_close(root, t, busy, "uninstall", opts.dir):
            return 1
        later = uninstall(opts.dir, opts, say_file)
    except Exception as e:  # noqa: BLE001
        say_file(traceback.format_exc())
        messagebox.showerror(t, f"{e}\n\nThe full log is at {LOG}")
        return 1
    messagebox.showinfo(t, f"Keepfold was removed.\n\n{KEPT}")
    if later:  # after the message: this exe exits right away, so cmd can delete it
        remove_later(opts.dir)
    return 0


def _wait_for_app(opts: argparse.Namespace, say_file) -> None:
    """Wait for `--wait-pid` (the Keepfold app) to exit, then for its launcher to let go of
    the install folder."""
    say_file(f"waiting for process {opts.wait_pid} (the Keepfold app) to exit")
    wait_pid(opts.wait_pid)
    for _ in range(10):  # its launcher, bin\keepfold-app.exe, exits a moment later
        if not in_use(opts.dir):
            break
        time.sleep(0.3)


def _run_quiet(opts: argparse.Namespace, say_file) -> int:
    """Install, update or uninstall without a window; the exit code."""
    try:
        if opts.uninstall:
            if uninstall(opts.dir, opts, say_file):
                remove_later(opts.dir)
            return 0
        if (moved := install(opts.dir, opts, say_file)) and moved[0]:
            say_file(moved_text(*moved))  # the install is done all the same
        if opts.update:
            start_app(opts.dir)
        return 0
    except Exception as e:  # noqa: BLE001
        say_file(traceback.format_exc() if not isinstance(e, SetupError) else f"error: {e}")
        return 1


def main(argv: list[str] | None = None) -> int:
    opts = parse_args(argv)
    logf = open(LOG, "w", encoding="utf-8", buffering=1)  # noqa: SIM115

    def say_file(line: str) -> None:
        logf.write(line + "\n")
        if sys.stdout is not None:
            print(line)

    if opts.wait_pid and (opts.quiet or not opts.update):  # the update window waits itself
        _wait_for_app(opts, say_file)
    if not opts.quiet:
        return window(opts, say_file)
    return _run_quiet(opts, say_file)


if __name__ == "__main__":
    sys.exit(main())
