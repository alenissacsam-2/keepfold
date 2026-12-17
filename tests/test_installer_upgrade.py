"""KeepfoldSetup.exe: the upgrade over a Cortex 0.6.1 or older install, the setup window's pure
parts (installer/setup_progress.py) and window, and Keepfold's idle brain daemons never
blocking an uninstall or an update."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "win32":  # installer/app_exe.py needs Windows' ctypes (HRESULT) to import
    pytest.skip("KeepfoldSetup.exe (installer/) is Windows only", allow_module_level=True)

from _installer_helpers import (
    ICO,
    ROOT,
    _fake_links,
    _install_tree,
    _patch,
    app_exe,
    setup_app,
    setup_cortex,
    setup_install,
    setup_locations,
    setup_names,
    setup_processes,
    setup_theme,
    setup_uninstall,
    setup_window,
    sp,
)
from _installer_helpers import _no_real_system as _no_real_system
from _installer_helpers import calls as calls
from _installer_helpers import payload as payload
from _installer_helpers import upgrade as upgrade

REAL_TERMINATE = setup_processes.terminate

# ---- an upgrade over Cortex (0.6.1 and older) -------------------------------------------------


OLD_KEY = setup_names.OLD_UNINSTALL_KEY


def _cortex_install(d: Path) -> Path:
    """What CortexSetup.exe 0.6.1 left in `d`."""
    for sub in ("bin", "tools/cortex-learner/app", "python/cpython-3.12", "cache"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    for name in (
        "uv.exe",
        "constraints.txt",
        "CortexSetup.exe",
        setup_names.OLD_MARKER,
        "cortex_learner-0.6.1-py3-none-any.whl",
        "bin/cortex.exe",
        "bin/cortex-app.exe",
        "bin/cortex-receiver.exe",
        "tools/cortex-learner/app/Cortex.exe",
    ):
        (d / name).write_bytes(b"x")
    return d


def _old_default(tmp_path, monkeypatch) -> Path:
    """%LOCALAPPDATA% of a user whose name has a space and an accent; returns Programs\\Cortex
    there (not made)."""
    local = tmp_path / "Users" / "José Smith" / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return local / "Programs" / "Cortex"


def test_upgrade_from_the_default_folder(tmp_path, payload, calls, upgrade, monkeypatch):
    """C:\\Users\\José Smith\\AppData\\Local\\Programs\\Cortex: Keepfold goes to
    Programs\\Keepfold, the data moves, then the old folder, shortcut, PATH entry and uninstall
    entry go and Start with Windows / Start at login start Keepfold instead."""
    old = _cortex_install(_old_default(tmp_path, monkeypatch))
    upgrade.keys[OLD_KEY] = old
    vault = r"C:\Users\José Smith\Cortex"
    old_app = old / "tools" / "cortex-learner" / "app" / "Cortex.exe"
    upgrade.run.update(
        {
            "Cortex": f'"{old_app}" -m cortex.app.launch --hidden',
            "Cortex browse receiver": f'"{old / "bin" / "cortex-receiver.exe"}" --vault "{vault}"',
            "OneDrive": "o",
        }
    )
    _patch(monkeypatch, "get_user_path", lambda: f"C:\\a;{old / 'bin'}")
    menu, desk = _fake_links(monkeypatch, tmp_path)
    menu.with_name(setup_names.OLD_LNK).write_text(str(old_app))
    desk.with_name(setup_names.OLD_LNK).write_text(r"C:\Elsewhere\Cortex.exe")  # not this one's
    opts = setup_app.parse_args([])
    d = opts.dir
    assert d == (old.parent / "Keepfold").resolve()
    said = []
    assert setup_install.install(d, opts, said.append, src=payload) == (0, "Moved.")
    assert not old.exists() and (d / setup_names.MARKER).is_file()
    assert upgrade.run == {
        "OneDrive": "o",
        "Keepfold": f'"{app_exe.path(d)}" -m keepfold.app.launch --hidden',
        "Keepfold browse receiver": f'"{d / "bin" / "keepfold-receiver.exe"}" --vault "{vault}"',
    }
    assert upgrade.keys == {setup_names.UNINSTALL_KEY: d}  # the old entry is gone
    assert not menu.with_name(setup_names.OLD_LNK).exists()
    assert desk.with_name(setup_names.OLD_LNK).exists()
    # migrate only after the new install, and the old install goes only after it answered
    assert [c[0] for c in calls] == ["run", "exe", "path", "lnk", "reg", "migrate", "path", "unreg"]
    assert calls[5][1] == [str(d / "bin" / "keepfold.exe"), "migrate", "--json"]
    assert calls[6] == ("path", "C:\\a") and calls[7] == ("unreg", OLD_KEY)
    assert said[-1] == "Keepfold is installed."


def test_upgrade_in_a_custom_folder_keeps_the_folder(tmp_path, payload, calls, upgrade):
    """C:\\Cortex, chosen by the user: Keepfold goes into the same folder, which is never
    renamed; only the files with the old names go."""
    old = _cortex_install(tmp_path / "My Cortex")
    (old / "notes.txt").write_text("mine")
    upgrade.keys[OLD_KEY] = old
    opts = setup_app.parse_args([])
    d = opts.dir
    assert d == old.resolve()
    assert setup_install.install(d, opts, lambda s: None, src=payload) == (0, "Moved.")
    assert sorted(p.name for p in d.iterdir()) == [
        "bin",
        "constraints.txt",
        "keepfold-0.2.0-py3-none-any.whl",
        "keepfold-install.txt",
        "notes.txt",
        "python",
        "tools",
        "uv.exe",
    ]
    assert list((d / "bin").iterdir()) == list((d / "tools").iterdir()) == []
    assert (d / "notes.txt").read_text() == "mine"
    assert upgrade.keys == {setup_names.UNINSTALL_KEY: d}
    # one PATH entry, the same folder's bin: nothing to drop
    assert [c[0] for c in calls] == ["run", "exe", "path", "lnk", "reg", "migrate", "unreg"]


def test_upgrade_asks_before_closing_a_running_cortex(
    tmp_path, payload, calls, upgrade, monkeypatch
):
    old = _cortex_install(_old_default(tmp_path, monkeypatch)).resolve()
    upgrade.keys[OLD_KEY] = old
    busy = [(7, str(old / "tools" / "cortex-learner" / "app" / "Cortex.exe"))]
    _patch(monkeypatch, "in_use", lambda d, procs=None: busy if d == old else [])
    d = setup_app.parse_args([]).dir
    assert setup_processes.in_use_all(d) == busy and setup_processes.folders(d) == [d, old]
    with pytest.raises(setup_names.SetupError, match=r"by 1 program .*Cortex\.exe \(process 7\)"):
        setup_install.install(d, setup_app.parse_args([]), lambda s: None, src=payload)
    assert calls == [] and (old / setup_names.OLD_MARKER).is_file() and not d.exists()
    # the window names the old programs as it names Keepfold's
    progs = [
        (1, str(old / "bin" / "cortex.exe")),
        *busy,
        (3, str(old / "bin" / "cortex-app.exe")),
        (4, str(old / "bin" / "cortex-receiver.exe")),
    ]
    assert sp.group_in_use(progs, {}) == [
        "Claude's Keepfold connection (1)",
        "The Keepfold window (2)",
        "The browsing receiver (1)",
    ]


def test_upgrade_without_start_with_windows_creates_none(tmp_path, payload, calls, upgrade):
    old = _cortex_install(tmp_path / "Cortex")
    upgrade.keys[OLD_KEY] = old
    upgrade.run["OneDrive"] = "o"
    opts = setup_app.parse_args([])
    setup_install.install(opts.dir, opts, lambda s: None, src=payload)
    assert upgrade.run == {"OneDrive": "o"} and ("task", setup_names.OLD_LOGIN) not in calls


def test_upgrade_carries_the_old_scheduled_task_over(tmp_path, payload, calls, upgrade):
    """Versions before the Run value started the receiver from Task Scheduler."""
    old = _cortex_install(tmp_path / "Cortex")
    upgrade.keys[OLD_KEY] = old
    upgrade.task = 'browse serve --vault "D:\\Notes Vault"'
    opts = setup_app.parse_args([])
    setup_install.install(opts.dir, opts, lambda s: None, src=payload)
    recv = opts.dir / "bin" / "keepfold-receiver.exe"
    assert upgrade.run == {"Keepfold browse receiver": f'"{recv}" --vault "D:\\Notes Vault"'}
    assert ("task", "Cortex browse receiver") in calls and upgrade.task is None


def test_receiver_command_keeps_the_vault():
    d = Path(r"C:\K")
    recv = r'"C:\K\bin\keepfold-receiver.exe"'
    assert (
        setup_cortex.receiver_command(d, r'"C:\C\bin\cortex.exe" browse serve --vault "V"')
        == recv + ' --vault "V"'
    )
    assert setup_cortex.receiver_command(d, "") == recv


def test_a_crash_midway_then_a_rerun_finishes(tmp_path, payload, calls, upgrade, monkeypatch):
    """Setup dies after the new install, before the data moved: nothing old is gone yet. A
    locked old file later keeps the old marker and entry. Each rerun picks up where it was."""
    old = _cortex_install(_old_default(tmp_path, monkeypatch))
    upgrade.keys[OLD_KEY] = old
    upgrade.run["Cortex"] = "old"
    real_drop = setup_install.drop_old_files

    def power_cut(*a, **k):
        raise RuntimeError("power cut")

    _patch(monkeypatch, "drop_old_files", power_cut)
    d = setup_app.parse_args([]).dir
    with pytest.raises(RuntimeError):
        setup_install.install(d, setup_app.parse_args([]), lambda s: None, src=payload)
    assert (old / setup_names.OLD_MARKER).is_file() and OLD_KEY in upgrade.keys
    assert upgrade.run == {"Cortex": "old"} and ("migrate" not in [c[0] for c in calls])
    _patch(monkeypatch, "drop_old_files", real_drop)

    real_rmtree = shutil.rmtree

    def locked(p, **k):
        if Path(p) == old.resolve() / "tools":
            raise PermissionError(13, "in use", str(Path(p) / "x.dll"))
        real_rmtree(p, **k)

    monkeypatch.setattr(shutil, "rmtree", locked)
    opts = setup_app.parse_args([])
    assert opts.dir == d  # the rerun finds Keepfold where the first run put it
    said = []
    assert setup_install.install(d, opts, said.append, src=payload) == (0, "Moved.")
    assert any("x.dll is in use, so the old program stays" in s for s in said)
    assert (old / setup_names.OLD_MARKER).is_file() and OLD_KEY in upgrade.keys
    assert "Cortex" not in upgrade.run and "Keepfold" in upgrade.run

    monkeypatch.setattr(shutil, "rmtree", real_rmtree)
    setup_install.install(d, setup_app.parse_args([]), lambda s: None, src=payload)
    assert not old.exists() and upgrade.keys == {setup_names.UNINSTALL_KEY: d}


@pytest.mark.parametrize(
    "code, out, moved",
    [
        (0, 'copying\n{"ok": true, "message": "Moved your data."}\n', (0, "Moved your data.")),
        (2, '{"message": "Close Cortex first."}', (2, "Close Cortex first.")),
        (1, '{"message": "The vault is read-only."}', (1, "The vault is read-only.")),
        (1, "Traceback (most recent call last):\nImportError: no yaml\n", None),
    ],
)
def test_migrate_exit_codes(tmp_path, payload, calls, upgrade, code, out, moved):
    """0 moved, 2 blocked by an old Cortex (Retry), 1 failed (keepfold doctor): the install is
    done either way. No answer at all: the new install may not run, so the old one stays."""
    old = _cortex_install(tmp_path / "Cortex")
    upgrade.keys[OLD_KEY] = old
    upgrade.answer = (code, out)
    opts = setup_app.parse_args([])
    said = []
    got = setup_install.install(opts.dir, opts, said.append, src=payload)
    assert said[-1] == "Keepfold is installed."
    if moved:
        assert got == moved
        assert not (old / setup_names.OLD_MARKER).exists() and OLD_KEY not in upgrade.keys
    else:
        assert got == (1, "keepfold.exe stopped without an answer (ImportError: no yaml).")
        assert (old / setup_names.OLD_MARKER).is_file() and OLD_KEY in upgrade.keys
        assert any(s.startswith("warning: the old Cortex program") for s in said)


def test_moved_text_and_the_quiet_setup_say_what_to_do(tmp_path, monkeypatch):
    assert setup_cortex.moved_text(2, "Close Cortex first.") == "Close Cortex first."
    text = setup_cortex.moved_text(1, "The vault is read-only.")
    assert text.startswith("Keepfold is installed, but") and "keepfold doctor" in text
    _patch(monkeypatch, "LOG", tmp_path / "setup.log")
    for moved, words in (
        ((2, "Close Cortex first."), "Close Cortex first."),
        ((1, "x"), "keepfold doctor"),
        (None, ""),
    ):
        _patch(monkeypatch, "install", lambda d, o, say, m=moved: m)
        assert setup_app.main(["--quiet", "--dir", str(tmp_path / "K")]) == 0  # installed
        assert words in (tmp_path / "setup.log").read_text(encoding="utf-8")
    assert setup_app.LOG.name == "setup.log"  # the patched one; the real one:
    assert "cortex-setup.log" not in (ROOT / "installer" / "setup_names.py").read_text("utf-8")


def test_an_old_folder_is_removed_only_with_its_marker(
    tmp_path, payload, calls, upgrade, monkeypatch
):
    old = _old_default(tmp_path, monkeypatch)
    (old / "bin").mkdir(parents=True)
    (old / "bin" / "cortex.exe").write_bytes(b"x")
    (old / "thesis.docx").write_bytes(b"mine")
    opts = setup_app.parse_args([])
    assert setup_install.install(opts.dir, opts, lambda s: None, src=payload) is None
    assert sorted(p.name for p in old.iterdir()) == ["bin", "thesis.docx"]  # not an install
    assert "migrate" not in [c[0] for c in calls]
    # with the marker: what Cortex made goes, the student's own file and the folder stay
    _cortex_install(old)
    said = []
    setup_install.install(opts.dir, setup_app.parse_args([]), said.append, src=payload)
    assert sorted(p.name for p in old.iterdir()) == ["thesis.docx"]
    assert any("still holds files Cortex did not make" in s for s in said)


def test_a_test_copy_leaves_run_values_and_tasks_alone(
    tmp_path, payload, calls, upgrade, monkeypatch
):
    """FX5: with the home folder moved to a temp folder, the Run values and Task Scheduler
    are never changed, and the real user's Cortex install (its Apps & Features entry) is
    neither closed nor removed: a test copy does not see it."""
    _patch(monkeypatch, "test_copy", lambda: True)
    old = _cortex_install(tmp_path / "Cortex")
    files = sorted(p.name for p in old.iterdir())
    upgrade.keys[OLD_KEY] = old
    upgrade.run.update({"Cortex": "a", "Cortex browse receiver": 'r --vault "V"'})
    upgrade.task = '--vault "V"'
    assert setup_locations.old_install() is None and setup_processes.folders(old) == [old]
    said = []
    opts = setup_app.parse_args([])
    assert setup_install.install(opts.dir, opts, said.append, src=payload) is None  # no migrate
    assert sorted(p.name for p in old.iterdir()) == files and OLD_KEY in upgrade.keys
    assert upgrade.run == {"Cortex": "a", "Cortex browse receiver": 'r --vault "V"'}
    assert upgrade.task == '--vault "V"' and "task" not in [c[0] for c in calls]


def test_a_fresh_install_with_no_cortex_is_unchanged(tmp_path, payload, calls, upgrade):
    opts = setup_app.parse_args([])
    assert opts.dir == setup_locations.default_dir().resolve()
    said = []
    assert setup_install.install(opts.dir, opts, said.append, src=payload) is None
    assert [c[0] for c in calls] == ["run", "exe", "path", "lnk", "reg"]
    assert upgrade.run == {} and said[-1] == "Keepfold is installed."


# ---- the setup window's pure parts (installer/setup_progress.py) ------------------------------


# install()'s own lines around a first install's uv output, as the log has them
FIRST_INSTALL = r"""Installing Keepfold 0.6.0 into C:\X\Keepfold (downloads Python and packages)...
running: C:\X\Keepfold\uv.exe tool install --force --reinstall-package keepfold
Downloading cpython-3.14.0-windows-x86_64-none (download) (20.4MiB)
 Downloaded cpython-3.14.0-windows-x86_64-none (download)
Resolved 86 packages in 2.31s
Downloading numpy (12.3MiB)
Downloading onnxruntime (11.9MiB)
 Downloaded numpy
Downloading pillow (6.8MiB)
 Downloaded pillow
 Downloaded onnxruntime
Prepared 86 packages in 41.20s
Installed 86 packages in 5.37s
Bytecode compiled 9233 files in 14.02s
 + numpy==2.2.6
 + keepfold==0.6.0
Installed 3 executables: keepfold, keepfold-app, keepfold-receiver
app: C:\X\Keepfold\tools\keepfold\app\Keepfold.exe
added to your PATH: C:\X\Keepfold\bin (new terminals know keepfold)
shortcut: C:\X\Programs\Keepfold.lnk
added to Apps & Features (uninstall from there)
Keepfold is installed.""".splitlines()


def _run(state, lines):
    seen = [state]
    for line in lines:
        seen.append(sp.progress(seen[-1], line))
    return seen


def test_progress_follows_a_first_install_to_the_end():
    seen = _run(sp.start("install", "0.6.0"), FIRST_INSTALL)
    fractions = [s.fraction for s in seen]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    order = [k for k, _ in sp.steps("install")]
    assert [order.index(s.step) for s in seen] == sorted(order.index(s.step) for s in seen)
    assert seen[-1].step == "done" and seen[-1].status == "Keepfold is installed."
    statuses = [s.status for s in seen]
    assert "Downloading Python 3.14 and packages (first install only)…" in statuses
    assert "Installing 86 packages…" in statuses and "Making shortcuts…" in statuses
    # package downloads move the bar inside the install step
    assert seen[8].fraction > seen[5].fraction
    assert sp.progress(seen[5], "Some new uv line") == seen[5]  # an unknown line: no move


def test_progress_of_an_update_and_a_late_line():
    s = sp.start("update", "0.6.0")
    assert (s.step, s.fraction, s.status) == ("wait", 0.0, "Waiting for Keepfold to close…")
    lines = [
        "waiting for process 9 (the Keepfold app) to exit",
        "closing 2 programs that use Keepfold: x (process 1); y (process 2)",
        FIRST_INSTALL[0],
        "Resolved 80 packages in 3.57s",
        "Prepared 1 package in 324ms",
        "Uninstalled 1 package in 118ms",
        "Installed 1 package in 487ms",
        "Bytecode compiled 3490 files in 1.90s",
        "Installed 3 executables: keepfold, keepfold-app, keepfold-receiver",
        r"app: C:\X\Keepfold.exe",
        "Keepfold is updated. AI apps connected to Keepfold reconnect when you restart them.",
        "opened the Keepfold app",
    ]
    seen = _run(s, lines)
    assert [x.fraction for x in seen] == sorted(x.fraction for x in seen)
    assert [x.step for x in seen[1:4]] == ["wait", "close", "install"]
    assert seen[-2].status == "Keepfold is updated to 0.6.0. Opening it…"
    assert (seen[-1].step, seen[-1].fraction) == ("open", 1.0)
    assert seen[-1].status == (
        "Keepfold is updated to 0.6.0. Restart Claude and your other AI apps so they reconnect."
    )
    # a step never goes back: a late "waiting" line during the install changes nothing
    assert sp.progress(seen[5], "waiting for process 9 (the Keepfold app) to exit") == seen[5]
    # an install has no "close" row: closing programs there keeps its step, and says so
    s = sp.progress(sp.start("install"), "closing 1 program that use Keepfold: x")
    assert (s.step, s.fraction, s.status) == ("folder", 0, "Closing programs that use Keepfold…")


def test_step_lists_and_elapsed():
    assert sp.steps("update", "0.6.0") == [
        ("wait", "Waiting for Keepfold to close"),
        ("close", "Closing programs that use Keepfold"),
        ("install", "Installing Keepfold 0.6.0"),
        ("finish", "Finishing up"),
        ("open", "Opening Keepfold"),
    ]
    assert sp.steps("install", "0.6.0") == [
        ("folder", "Choose a folder"),
        ("install", "Installing Keepfold 0.6.0 (downloads Python and packages the first time)"),
        ("finish", "Finishing up"),
        ("done", "Done"),
    ]
    assert sp.steps("install")[1][1].startswith("Installing Keepfold (downloads")  # no wheel
    for mode in ("install", "update"):  # every row has its share of the bar, in order
        assert [k for k, _ in sp.steps(mode)] == list(sp.SPANS[mode])
    assert [sp.elapsed(t) for t in (0, 8.9, 60, 80)] == ["0 s", "8 s", "1 min 0 s", "1 min 20 s"]


def test_in_use_is_grouped_in_plain_words():
    d = r"C:\Users\x\AppData\Local\Programs\Keepfold"
    busy = [
        (11, d + r"\bin\keepfold.exe"),
        (12, d + r"\tools\keepfold\Scripts\python.exe"),  # keepfold.exe's child
        (13, d + r"\python\cpython-3.14\python.exe"),  # and its grandchild
        (21, d + r"\tools\keepfold\app\Keepfold.exe"),
        (31, d + r"\bin\keepfold-receiver.exe"),
        (41, d + r"\uv.exe"),
    ]
    parents = {11: 5, 12: 11, 13: 12, 21: 6, 31: 7, 41: 8}
    assert sp.group_in_use(busy, parents) == [
        "Claude's Keepfold connection (1)",
        "The Keepfold window (1)",
        "The browsing receiver (1)",
        "Other Keepfold programs (1)",
    ]
    two = [
        (11, d + r"\bin\keepfold.exe"),
        (12, d + r"\BIN\KEEPFOLD.EXE"),
        (13, d + r"\bin\keepfold-app.exe"),
    ]
    assert sp.group_in_use(two, {}) == [
        "Claude's Keepfold connection (2)",
        "The Keepfold window (1)",
    ]
    assert sp.group_in_use([], {}) == []
    loop = [(1, d + r"\bin\keepfold.exe"), (2, d + r"\tools\python.exe")]
    assert sp.group_in_use(loop, {1: 2, 2: 1}) == ["Other Keepfold programs (2)"]  # pid reuse


def test_the_window_icon_is_bundled_and_found(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build", ROOT / "installer" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    args = build.data(tmp_path / "payload")
    pairs = [args[i + 1] for i, a in enumerate(args) if a == "--add-data"]
    assert f"{ICO}{os.pathsep}." in pairs and build.ICON == ICO and ICO.is_file()
    assert args[args.index("--icon") + 1] == str(ICO)  # KeepfoldSetup.exe's own icon too
    assert "*data(payload)" in (ROOT / "installer" / "build.py").read_text()  # in the command
    assert setup_theme.icon_path() == ICO  # from source
    (tmp_path / "keepfold.ico").write_bytes(ICO.read_bytes())
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert setup_theme.icon_path() == tmp_path / "keepfold.ico"  # the one-file exe's copy


def test_the_install_window_asks_and_fails_inside_itself():
    """No system message box in the install and update window: the in-use question and
    errors are panels in it (uninstall keeps Windows' own questions)."""
    import inspect

    src = inspect.getsource(setup_window)  # the module: window() builds a SetupWindow
    assert "messagebox" not in src and "ask_close" not in src
    assert "group_in_use" in src and "Copy log" in src
    # an old Cortex install's programs are asked about and closed too; a blocked move: Retry
    assert "in_use_all(opts.dir)" in src and "*folders(opts.dir)" in src
    assert '("Retry", self.retry, True)' in src


def test_the_update_window_waits_for_the_app_itself(tmp_path, monkeypatch):
    seen = []
    _patch(monkeypatch, "LOG", tmp_path / "setup.log")
    _patch(monkeypatch, "wait_pid", lambda pid: seen.append(("wait", pid)))
    _patch(monkeypatch, "window", lambda o, say: seen.append(("window", o.update)) or 0)
    d = str(tmp_path / "Keepfold")
    assert setup_app.main(["--update", "--wait-pid", "9", "--dir", d]) == 0
    assert seen == [("window", True)]  # its first step, so the window is never blank
    _patch(monkeypatch, "in_use", lambda d, procs=None: [])
    seen.clear()
    assert setup_app.main(["--wait-pid", "9", "--dir", d]) == 0
    assert seen == [("wait", 9), ("window", False)]


class _Widget:
    def __init__(self, cls):
        self.cls, self.ran = cls, 0

    def winfo_class(self):
        return self.cls

    def invoke(self):
        self.ran += 1


def test_enter_runs_the_focused_button_else_the_lit_one():
    lit = []
    back = _Widget("TButton")
    setup_window.press_enter(back, lambda: lit.append(1))
    assert back.ran == 1 and lit == []  # Tab moved focus to Back: Enter means Back
    for focused in (_Widget("TEntry"), None):
        setup_window.press_enter(focused, lambda: lit.append(1))
    assert lit == [1, 1]
    setup_window.press_enter(None, None)  # no lit button: nothing happens


def test_uninstall_remove_app_data_keeps_backups_and_vault_unless_asked(
    tmp_path, calls, monkeypatch
):
    """G24: --remove-app-data deletes ~/.keepfold's folders, not backups/ or the vault."""
    h = tmp_path / "home"
    k = h / ".keepfold"
    for n in ("models", "backups", "vault"):
        (k / n).mkdir(parents=True)
        (k / n / "f").write_bytes(b"x")
    (k / "config.yaml").write_text(f"vault: {k / 'vault'}\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    d = tmp_path / "Keepfold"
    _install_tree(d)
    opts = setup_app.parse_args(
        ["--uninstall", "--keep-ai-apps", "--remove-app-data", "--dir", str(d)]
    )
    setup_uninstall.uninstall(d, opts, lambda s: None)
    assert sorted(p.name for p in k.iterdir()) == ["backups", "config.yaml", "vault"]


# ---- Keepfold's own idle brain daemons never block an uninstall or an update --------------------


# a venv python.exe launcher and its child, the real python
LAUNCHER, REAL = (10, r"X\venv\python.exe"), (11, r"X\base\python.exe")


def _brain_file(pid, name="b.json", text=None):
    brains = Path.home() / ".keepfold" / "brains"
    brains.mkdir(parents=True, exist_ok=True)
    (brains / name).write_text(text if text is not None else f'{{"v": 3, "pid": {pid}}}')


@pytest.fixture
def brainy(tmp_path, calls, monkeypatch):
    """An install folder where `busy` runs; a fake `terminate` empties it, or not (`survive`)."""
    d = tmp_path / "Keepfold"
    _install_tree(d)
    st = SimpleNamespace(busy=[LAUNCHER, REAL], ended=[], survive=False, d=d)
    _patch(monkeypatch, "in_use", lambda dd, procs=None: list(st.busy))
    _patch(monkeypatch, "parents", lambda: {11: 10, 12: 99})

    def kill(pids, *dirs):
        st.ended.append((pids, dirs))
        st.busy = st.busy if st.survive else [p for p in st.busy if p[0] not in pids]

    _patch(monkeypatch, "terminate", kill)
    st.opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    return st


def test_uninstall_ends_idle_brains_itself(brainy):
    _brain_file(11)
    assert setup_uninstall.uninstall(brainy.d, brainy.opts, lambda s: None) is False
    assert brainy.ended == [([10, 11], (brainy.d,))] and not (brainy.d / "bin").exists()


def test_a_brain_beside_another_program_refuses_and_kills_nothing(brainy):
    _brain_file(11)
    brainy.busy = [LAUNCHER, REAL, (50, r"X\base\keepfold.exe")]
    with pytest.raises(setup_names.SetupError, match="by 3 programs"):
        setup_uninstall.uninstall(brainy.d, brainy.opts, lambda s: None)
    assert brainy.ended == [] and (brainy.d / "bin").is_dir()


def test_the_spawner_of_a_brain_is_not_a_brain(brainy):
    """The AI app's proxy (same image as the brain it started) stays: it would just respawn one."""
    _brain_file(11)
    brainy.busy = [(12, REAL[1]), REAL]
    with pytest.raises(setup_names.SetupError, match="by 2 programs"):
        setup_uninstall.uninstall(brainy.d, brainy.opts, lambda s: None)
    assert brainy.ended == []


@pytest.mark.parametrize(
    "text", ["not json", "[1]", '{"pid": "x"}', '{"v": 3}', '{"pid": null}', ""]
)
def test_a_discovery_file_that_is_not_a_brain_is_ignored(brainy, text):
    _brain_file(0, text=text)
    _brain_file(77, "other.json")  # a pid that is not busy
    assert setup_processes.brain_pids() == {77}
    with pytest.raises(setup_names.SetupError, match="by 2 programs"):
        setup_uninstall.uninstall(brainy.d, brainy.opts, lambda s: None)
    assert brainy.ended == []


def test_no_brains_folder_is_fine(brainy):
    assert setup_processes.brain_pids() == set()


def test_a_brain_that_survives_refuses_as_before(brainy):
    _brain_file(11)
    brainy.survive = True
    with pytest.raises(setup_names.SetupError, match="by 2 programs"):
        setup_uninstall.uninstall(brainy.d, brainy.opts, lambda s: None)
    assert len(brainy.ended) == 1 and (brainy.d / "bin").is_dir()


def test_install_and_update_end_idle_brains_too(brainy, payload, calls, monkeypatch):
    _brain_file(11)
    _patch(monkeypatch, "in_use_all", lambda d: setup_processes.in_use(d))
    _patch(monkeypatch, "old_install", lambda: None)
    opts = setup_app.parse_args(["--quiet", "--update", "--dir", str(brainy.d)])
    setup_install.install(brainy.d, opts, lambda s: None, src=payload)
    assert brainy.ended == [([10, 11], (brainy.d,))]


def test_a_real_brain_process_is_ended_and_a_stranger_is_not(tmp_path, monkeypatch):
    """The real `terminate`, on copies of ping.exe standing in for a brain (its pid is in a
    discovery file) and a stranger: a stranger beside the brain stops everything."""
    import time

    d = tmp_path / "Keepfold"
    (d / "bin").mkdir(parents=True)
    ping = d / "bin" / "ping.exe"
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", ping)
    brain, other = (
        subprocess.Popen([str(ping), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL)
        for _ in range(2)
    )
    _patch(monkeypatch, "terminate", REAL_TERMINATE)
    try:
        time.sleep(0.5)
        _brain_file(brain.pid)
        busy = setup_processes.in_use(d)
        assert {pid for pid, _ in busy} >= {brain.pid, other.pid}
        assert setup_processes.end_brains(busy, lambda: setup_processes.in_use(d), d) == busy
        assert brain.poll() is None and other.poll() is None
        other.kill()
        other.wait()
        time.sleep(0.3)
        busy = setup_processes.in_use(d)
        assert [pid for pid, _ in busy] == [brain.pid]
        assert setup_processes.end_brains(busy, lambda: setup_processes.in_use(d), d) == []
        assert brain.poll() is not None
    finally:
        for p in (brain, other):
            p.kill()
            p.wait()


def test_the_window_palette_is_the_dark_tokens_and_its_text_reads():
    c = setup_theme.NIGHT
    got = (c["ground"], c["panel"], c["band"], c["rule"])
    assert got == ("#0C0C0B", "#1B1917", "#2A2723", "#3D3833")
    assert c["lit"] == c["ink"] and c["lit"].upper() != "#E2492B"

    def lum(h):
        v = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

    def ratio(a, b):
        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    for fg in ("ink", "ink2", "ink3", "ok", "refresh"):
        assert ratio(c[fg], c["panel"]) >= 4.5 and ratio(c[fg], c["ground"]) >= 4.5, fg
    assert ratio(c["lit"], setup_theme.PAPER_INK) >= 4.5  # the primary button's text
