"""The questions outside the install window: uninstall's own message boxes, the dialog that asks
before closing the programs that hold the folder, and the one that asks about Keepfold's data
folders. Uninstall keeps Windows' own questions, with Keepfold's icon.
"""

from __future__ import annotations

import argparse
import traceback
from pathlib import Path

from setup_appdata import appdata
from setup_delete import remove_later
from setup_names import KEPT, LOG
from setup_processes import end_brains, in_use, in_use_text, terminate
from setup_theme import set_chrome
from setup_uninstall import uninstall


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
    rows = [
        (p, n)
        for p, n, v in appdata.folders(home, appdata.config_vault(home))
        if not v and p.name not in appdata.KEPT  # this computer's own data stays
    ]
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
            text="Also remove my backups: "
            + appdata.human(bak)
            + " (they hold your private pages too, and cannot be recovered)",
        ).pack(anchor="w", pady=(6, 0))
    ttk.Label(f, text="Your vault is never removed.").pack(anchor="w", pady=(6, 0))

    def ok():
        opts.remove_app_data = a.get() or b.get()
        opts.remove_backups = b.get()
        dlg.destroy()

    ttk.Button(f, text="OK", command=ok).pack(anchor="e", pady=(12, 0))
    dlg.grab_set()
    root.wait_window(dlg)


def uninstall_window(root, opts: argparse.Namespace, say_file) -> int:
    """Uninstall keeps Windows' own questions (message boxes), with Keepfold's icon."""
    from tkinter import messagebox

    root.withdraw()
    set_chrome(root, "Uninstall Keepfold")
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
