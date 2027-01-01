"""installer/setup_*.py (KeepfoldSetup.exe) install, update and uninstall with uv, the registry
and shortcuts mocked, the `keepfold-app` launcher, and Keepfold.exe (installer/app_exe.py)."""

import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "win32":  # installer/app_exe.py needs Windows' ctypes (HRESULT) to import
    pytest.skip("KeepfoldSetup.exe (installer/) is Windows only", allow_module_level=True)

from _installer_helpers import (
    BIN,
    ICO,
    ROOT,
    _fake_links,
    _install_tree,
    _patch,
    app_exe,
    setup_app,
    setup_delete,
    setup_install,
    setup_names,
    setup_processes,
    setup_registry,
    setup_theme,
    setup_uninstall,
    windows,
)
from _installer_helpers import _no_real_system as _no_real_system
from _installer_helpers import calls as calls
from _installer_helpers import payload as payload

REAL_MAKE_SHORTCUTS = setup_registry.make_shortcuts
REAL_REGISTER = setup_registry.register
REAL_RUN = setup_processes.run


def test_merge_path_appends_once():
    assert setup_registry.merge_path("", BIN) == BIN
    assert setup_registry.merge_path(r"C:\a;C:\b", BIN) == rf"C:\a;C:\b;{BIN}"
    assert setup_registry.merge_path(r"C:\a;", BIN) == rf"C:\a;{BIN}"
    for present in (BIN, BIN.upper() + "\\", f'"{BIN}"'):
        current = rf"%USERPROFILE%\bin;{present}"
        assert setup_registry.merge_path(current, BIN) == current


def test_drop_path_keeps_the_rest():
    assert setup_registry.drop_path(rf"C:\a;{BIN}\;%X%\y;{BIN.lower()}", BIN) == r"C:\a;%X%\y"
    assert setup_registry.drop_path(BIN, BIN) == ""


def test_uv_env_keeps_everything_in_the_folder(tmp_path):
    env = setup_install.uv_env(tmp_path, {"PATH": "p", "UV_CACHE_DIR": "elsewhere"})
    assert env["PATH"] == "p"
    for var, sub in (
        ("UV_TOOL_DIR", "tools"),
        ("UV_TOOL_BIN_DIR", "bin"),
        ("UV_PYTHON_INSTALL_DIR", "python"),
        ("UV_CACHE_DIR", "cache"),
    ):
        assert env[var] == str(tmp_path / sub)
    assert env["UV_PYTHON_PREFERENCE"] == "only-managed"


def test_uv_env_fills_the_proxy_from_windows_settings_but_never_overrides(tmp_path, monkeypatch):
    """uv reads only HTTP(S)_PROXY; a school or work proxy set in Windows settings is copied
    there (getproxies reads the registry), and a proxy already in the environment wins."""
    system = {"http": "http://proxy.school:8080", "https": "http://proxy.school:8080"}
    monkeypatch.setattr(urllib.request, "getproxies", lambda: system)
    env = setup_install.uv_env(tmp_path, {"PATH": "p"})
    assert env["HTTPS_PROXY"] == env["HTTP_PROXY"] == "http://proxy.school:8080"
    for mine in ({"https_proxy": "http://mine:1"}, {"HTTP_PROXY": "http://mine:1"}):
        env = setup_install.uv_env(tmp_path, dict(mine))
        assert {k: v for k, v in env.items() if k.upper().endswith("_PROXY")} == mine
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    assert not any(k.endswith("_PROXY") for k in setup_install.uv_env(tmp_path, {"PATH": "p"}))


def test_a_failed_uv_run_names_its_error_before_the_internet_advice(
    tmp_path, payload, calls, monkeypatch
):
    """The last `error:` line uv printed leads, so a local problem (a path, a full disk) does
    not read as a network one; the advice still follows."""
    child = (
        "print('Resolved 3 packages'); print('error: File not found: `C:\\\\John`'); "
        "raise SystemExit(2)"
    )
    _patch(
        monkeypatch,
        "run",
        lambda args, env, say, cwd=None: REAL_RUN([sys.executable, "-c", child], env, say, cwd),
    )
    d = tmp_path / "Keepfold"
    with pytest.raises(setup_names.SetupError) as e:
        setup_install.install(
            d, setup_app.parse_args(["--dir", str(d)]), lambda s: None, src=payload
        )
    msg = str(e.value)
    assert msg.startswith("error: File not found: `C:\\John` ")
    assert "stopped with exit code 2." in msg and "internet connection" in msg
    with pytest.raises(setup_names.SetupError, match=r"^python\.exe stopped with exit code 3"):
        REAL_RUN([sys.executable, "-c", "raise SystemExit(3)"], {**os.environ}, lambda s: None)


def test_build_bundles_only_an_x64_uv(tmp_path):
    spec = importlib.util.spec_from_file_location("build", ROOT / "installer" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)

    def pe(machine: bytes) -> Path:
        b = bytearray(512)
        b[:2] = b"MZ"
        b[0x3C:0x40] = (0x80).to_bytes(4, "little")
        b[0x80:0x86] = b"PE\0\0" + machine
        f = tmp_path / f"uv-{machine.hex()}.exe"
        f.write_bytes(bytes(b))
        return f

    assert build.is_x64(pe(b"\x64\x86"))
    assert not build.is_x64(pe(b"\x64\xaa"))  # ARM64 (0xAA64)
    assert not build.is_x64(pe(b"\x4c\x01"))  # x86 (0x014C)
    (tmp_path / "junk.exe").write_bytes(b"not a program")
    assert not build.is_x64(tmp_path / "junk.exe")


def test_parse_args(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    a = setup_app.parse_args([])
    assert a.dir == (tmp_path / "Programs" / "Keepfold").resolve()
    assert not (a.quiet or a.uninstall or a.no_path or a.no_shortcuts or a.no_registry)
    a = setup_app.parse_args(
        [
            "--quiet",
            "--uninstall",
            "--dir",
            str(tmp_path / "c"),
            "--no-path",
            "--no-shortcuts",
            "--no-registry",
        ]
    )
    assert a.quiet and a.uninstall and a.no_path and a.no_shortcuts and a.no_registry
    assert a.dir == (tmp_path / "c").resolve()


def test_uninstall_values_point_at_the_copied_setup(tmp_path):
    v = setup_registry.uninstall_values(tmp_path, "0.1.0")
    assert v["DisplayVersion"] == "0.1.0" and v["InstallLocation"] == str(tmp_path)
    exe = tmp_path / "KeepfoldSetup.exe"
    assert v["UninstallString"] == f'"{exe}" --uninstall --dir "{tmp_path}"'
    assert v["DisplayIcon"] == str(tmp_path / "tools" / "keepfold" / "app" / "Keepfold.exe")
    assert setup_install.version_of(Path("keepfold-1.2.3-py3-none-any.whl")) == "1.2.3"


def test_install_runs_uv_inside_the_folder(tmp_path, payload, calls):
    d = tmp_path / "Keepfold"
    (d / "cache").mkdir(parents=True)
    (d / setup_names.MARKER).write_text("x")  # an earlier install: an upgrade
    (d / "keepfold-0.1.0-py3-none-any.whl").write_bytes(b"old")
    opts = setup_app.parse_args(["--dir", str(d)])
    setup_install.install(d, opts, lambda s: None, src=payload)
    (_, args, env, cwd), *rest = calls
    assert [str(a) for a in args] == [
        str(d / "uv.exe"),
        "tool",
        "install",
        "--force",
        "--reinstall-package",
        "keepfold",
        "--python",
        "cpython-3.14-windows-x86_64-none",
        str(d / "keepfold-0.2.0-py3-none-any.whl"),
    ]
    assert cwd == d
    assert env["UV_TOOL_BIN_DIR"] == str(d / "bin")
    assert rest == [
        ("exe", "0.2.0"),
        ("path", rf"C:\a;{d / 'bin'}"),
        ("lnk", False),
        ("reg", "0.2.0"),
    ]
    assert sorted(p.name for p in d.iterdir()) == [
        "keepfold-0.2.0-py3-none-any.whl",
        "keepfold-install.txt",
        "uv.exe",
    ]


def test_install_flags_skip_path_shortcuts_registry(tmp_path, payload, calls):
    d = tmp_path / "Keepfold"
    opts = setup_app.parse_args(["--dir", str(d), "--no-path", "--no-shortcuts", "--no-registry"])
    setup_install.install(d, opts, lambda s: None, src=payload)
    assert [c[0] for c in calls] == ["run", "exe"]


def test_install_refuses_a_folder_with_other_files(tmp_path, payload, calls):
    d = tmp_path / "Documents"
    d.mkdir()
    (d / "thesis.docx").write_bytes(b"mine")
    with pytest.raises(setup_names.SetupError, match="other files"):
        setup_install.install(d, setup_app.parse_args(["--dir", str(d)]), lambda s: None, payload)
    assert [p.name for p in d.iterdir()] == ["thesis.docx"] and calls == []


def test_uninstall_keeps_user_data(tmp_path, calls):
    home = Path.home()  # conftest's temp home
    (home / ".keepfold").mkdir()
    (home / ".keepfold" / "config.yaml").write_text("vault: v\n")
    vault = home / "LearnerVault"
    (vault / "notes").mkdir(parents=True)
    (vault / "notes" / "a.md").write_text("mine")
    d = tmp_path / "Keepfold"
    (d / "tools" / "keepfold" / "Lib").mkdir(parents=True)
    (d / "bin").mkdir()
    (d / "bin" / "keepfold.exe").write_bytes(b"x")
    (d / setup_names.MARKER).write_text("x")
    said = []
    later = setup_uninstall.uninstall(
        d, setup_app.parse_args(["--uninstall", "--dir", str(d)]), said.append
    )
    assert not d.exists() and later is False
    assert (home / ".keepfold" / "config.yaml").read_text() == "vault: v\n"
    assert (vault / "notes" / "a.md").read_text() == "mine"
    # the AI apps first (the installed keepfold.exe), then files, then the entries pointing at them
    assert [c[0] for c in calls] == ["run", "path", "login", "unreg"] and "kept" in said[-1]
    assert [str(a) for a in calls[0][1]] == [str(d / "bin" / "keepfold.exe"), "disconnect"]


def test_uninstall_deletes_only_what_setup_made(tmp_path, calls):
    """A3: a vault (or anything else) the student put in the install folder survives."""
    d = tmp_path / "Keepfold"
    _install_tree(d)
    (d / "notes").mkdir()
    (d / "notes" / "a.md").write_text("mine")
    (d / ".keepfold").mkdir()
    (d / "thesis.docx").write_bytes(b"mine")
    said = []
    opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    assert setup_uninstall.uninstall(d, opts, said.append) is False
    assert sorted(p.name for p in d.iterdir()) == [".keepfold", "notes", "thesis.docx"]
    assert (d / "notes" / "a.md").read_text() == "mine"
    assert any("Keepfold did not make" in s for s in said)
    assert [c[0] for c in calls] == ["path", "login", "unreg"]  # --keep-ai-apps: no disconnect


def test_uninstall_deletes_files_first_and_says_how_to_retry(tmp_path, calls, monkeypatch):
    """A7: a locked file stops it before the shortcuts, PATH and Apps & Features entry go."""
    d = tmp_path / "Keepfold"
    _install_tree(d)
    real = shutil.rmtree

    def locked(p, **k):
        if Path(p).name == "tools":
            raise PermissionError(13, "in use", str(p / "x.dll"))
        real(p, **k)

    monkeypatch.setattr(shutil, "rmtree", locked)
    opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    with pytest.raises(
        setup_names.SetupError, match=r"x\.dll.*uninstall again from Installed apps"
    ):
        setup_uninstall.uninstall(d, opts, lambda s: None)
    assert calls == [] and (d / setup_names.MARKER).is_file()


def test_uninstall_refuses_while_keepfold_runs(tmp_path, calls, monkeypatch):
    d = tmp_path / "Keepfold"
    _install_tree(d)
    _patch(monkeypatch, "in_use", lambda d, procs=None: [(7, str(d / "bin" / "x"))])
    opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    with pytest.raises(setup_names.SetupError, match="by 1 program"):
        setup_uninstall.uninstall(d, opts, lambda s: None)
    assert calls == [] and (d / "bin").is_dir()


def test_a_failed_disconnect_is_only_a_warning(tmp_path, calls, monkeypatch):
    d = tmp_path / "Keepfold"
    _install_tree(d)
    (d / "bin" / "keepfold.exe").write_bytes(b"x")

    def fail(args, env, say, cwd=None):
        raise setup_names.SetupError("keepfold.exe stopped with exit code 1.")

    _patch(monkeypatch, "run", fail)
    said = []
    setup_uninstall.uninstall(
        d, setup_app.parse_args(["--uninstall", "--dir", str(d)]), said.append
    )
    assert not d.exists() and any(s.startswith("warning: some AI apps") for s in said)


def test_uninstall_running_from_the_folder_leaves_the_exe_to_cmd(tmp_path, calls, monkeypatch):
    """A8: the running KeepfoldSetup.exe stays for remove_later, which deletes only it."""
    d = tmp_path / "Keepfold"
    _install_tree(d)
    monkeypatch.setattr(sys, "executable", str(d / "KeepfoldSetup.exe"))
    opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    assert setup_uninstall.uninstall(d, opts, lambda s: None) is True
    assert [p.name for p in d.iterdir()] == ["KeepfoldSetup.exe"]
    seen = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: seen.append(cmd))
    _patch(monkeypatch, "remove_later", _real_remove_later)
    setup_delete.remove_later(d)
    assert f'del /f /q "{d / "KeepfoldSetup.exe"}"' in seen[0] and f'rmdir "{d}"' in seen[0]
    assert "/s" not in seen[0].split("rmdir", 1)[1]  # never the folder's other files


_real_remove_later = setup_delete.remove_later


def test_check_dir(tmp_path):
    d = tmp_path / "c"
    setup_install.check_dir(d)  # missing: fine
    d.mkdir()
    (d / "KeepfoldSetup.exe").write_bytes(b"x")  # what an uninstall left behind: fine
    setup_install.check_dir(d)
    (d / ".keepfold").mkdir()  # a vault: never, marker or not
    (d / setup_names.MARKER).write_text("x")
    with pytest.raises(setup_names.SetupError, match="is a Keepfold vault"):
        setup_install.check_dir(d)


def test_install_pins_dependencies_and_survives_a_shortcut_failure(
    tmp_path, payload, calls, monkeypatch
):
    """A9: constraints.txt from uv.lock goes to `uv tool install -c`; A18: no shortcut is a
    warning, and Apps & Features still gets its entry."""
    (payload / "constraints.txt").write_text("numpy==2.0.0\n")

    def blocked(d, say, existing_only=False):
        raise OSError("a managed PC blocks the shortcut object")

    _patch(monkeypatch, "make_shortcuts", blocked)
    d = tmp_path / "Keepfold"
    said = []
    setup_install.install(d, setup_app.parse_args(["--dir", str(d)]), said.append, src=payload)
    args = [str(a) for a in calls[0][1]]
    # relative, run in d: uv 0.9.15 splits a -c path that has a space (uv#22290)
    assert args[args.index("-c") + 1] == "constraints.txt" and calls[0][3] == d
    assert args[args.index("--python") + 1] == "cpython-3.14-windows-x86_64-none"
    assert (d / "constraints.txt").read_text() == "numpy==2.0.0\n"
    assert any(s.startswith("warning: no Start menu shortcut") for s in said)
    assert [c[0] for c in calls] == ["run", "exe", "path", "reg"]
    assert said[-1] == "Keepfold is installed."
    env = calls[0][2]
    assert env["UV_NATIVE_TLS"] == "1" and env["UV_COMPILE_BYTECODE"] == "1"


def test_window_logo_follows_the_scale_and_a_missing_one_is_skipped(monkeypatch):
    """The window's mark is the PNG nearest to 48 logical px at the screen's scale; setup goes on
    (None) when the file is missing or Tk cannot read it."""
    for scale, height in ((1, 48), (1.5, 72), (2, 96), (3, 96)):
        assert setup_theme.logo_path(scale).name == f"keepfold-mark-{height}.png"
    loaded = []
    monkeypatch.setattr(setup_theme.tk, "PhotoImage", lambda file: loaded.append(file) or "img")
    assert setup_theme.load_logo(1) == "img" and loaded[0].endswith("keepfold-mark-48.png")
    monkeypatch.setattr(setup_theme, "logo_path", lambda scale: None)
    assert setup_theme.load_logo(1) is None

    def broken(file):
        raise setup_theme.tk.TclError("bad image")

    monkeypatch.undo()
    monkeypatch.setattr(setup_theme.tk, "PhotoImage", broken)
    assert setup_theme.load_logo(1) is None


def test_install_drops_old_pythons_and_retries_a_locked_one(tmp_path, payload, calls, monkeypatch):
    """P1: after uv moved Keepfold to 3.14, 0.7's cpython-3.12 goes; a locked file keeps it
    (one warning line, the install still succeeds) and the next update removes it."""
    d = tmp_path / "Keepfold"
    opts = setup_app.parse_args(["--dir", str(d)])
    setup_install.install(d, opts, lambda s: None, src=payload)
    py = d / "python"
    old = py / "cpython-3.12.12-windows-x86_64-none"
    (old / "Lib").mkdir(parents=True)
    (old / "python.exe").write_bytes(b"x")
    os.chmod(old / "python.exe", stat.S_IREAD)  # uv's Pythons ship read-only files
    keep = [py / "cpython-3.14.0-windows-x86_64-none", py / ".lock", d / "cpython-3.12-elsewhere"]
    keep[0].mkdir()
    keep[1].write_text("")
    keep[2].mkdir()
    links = []
    if sys.platform == "win32":  # uv's minor-version link: a junction, removed, never followed
        import _winapi

        _winapi.CreateJunction(str(old), str(py / "cpython-3.12-windows-x86_64-none"))
        _winapi.CreateJunction(str(keep[0]), str(py / "cpython-3.14-windows-x86_64-none"))
        links = [py / "cpython-3.12-windows-x86_64-none"]
        keep.append(py / "cpython-3.14-windows-x86_64-none")
    real = shutil.rmtree

    def locked(p, **k):  # an MCP server still runs on the old python.exe
        if Path(p) == old:
            raise PermissionError(32, "in use by another process", str(p))
        return real(p, **k)

    monkeypatch.setattr(shutil, "rmtree", locked)
    said = []
    setup_install.install(d, opts, said.append, src=payload)
    assert said[-1] == "Keepfold is installed." and (old / "python.exe").is_file()
    lines = [s for s in said if "old Python" in s]
    assert lines[:-1] == [f"removed the old Python {p.name}" for p in links]
    assert lines[-1].startswith(
        f"warning: the old Python {old.name} is in use, so it stays "
        "until the next update ([Errno 32] in use by another process"
    )
    monkeypatch.setattr(shutil, "rmtree", real)
    said.clear()
    setup_install.install(d, opts, said.append, src=payload)  # the next update retries
    assert said.count(f"removed the old Python {old.name}") == 1 and not old.exists()
    assert all(p.exists() for p in keep) and not any(os.path.lexists(p) for p in links)


def test_uninstall_refuses_a_folder_without_the_marker(tmp_path, calls):
    d = tmp_path / "NotKeepfold"
    d.mkdir()
    (d / "keep.txt").write_text("x")
    with pytest.raises(setup_names.SetupError, match="nothing was removed"):
        setup_uninstall.uninstall(d, setup_app.parse_args(["--dir", str(d)]), lambda s: None)
    assert (d / "keep.txt").exists() and calls == []


def test_quiet_main_reports_failure_by_exit_code(tmp_path, monkeypatch):
    _patch(monkeypatch, "LOG", tmp_path / "setup.log")
    assert setup_app.main(["--quiet", "--uninstall", "--dir", str(tmp_path / "none")]) == 1
    assert "nothing was removed" in (tmp_path / "setup.log").read_text()


def test_parse_args_update_and_wait_pid(tmp_path, monkeypatch):
    _patch(monkeypatch, "installed_dir", lambda: tmp_path / "reg")
    a = setup_app.parse_args(["--update", "--wait-pid", "4242"])
    assert a.update and a.wait_pid == 4242 and a.dir == (tmp_path / "reg").resolve()
    # the version in Apps & Features; the shortcuts still there are rewritten (make_shortcuts)
    assert a.no_path and not a.no_shortcuts and not a.no_registry
    a = setup_app.parse_args(["--update", "--dir", str(tmp_path / "x")])
    assert a.dir == (tmp_path / "x").resolve() and a.wait_pid is None
    assert setup_app.parse_args([]).wait_pid is None
    with pytest.raises(SystemExit):
        setup_app.parse_args(["--wait-pid", "app"])


def test_in_use_lists_only_programs_inside_the_folder(tmp_path):
    d = tmp_path / "Keepfold"
    procs = [
        (101, str(d / "bin" / "keepfold.exe")),
        (102, str(d / "TOOLS" / "keepfold" / "Scripts" / "python.exe").upper()),
        (103, str(tmp_path / "Keepfold2" / "bin" / "keepfold.exe")),  # a sibling, not inside
        (104, str(tmp_path / "Keepfold.exe")),
        (105, r"C:\Windows\explorer.exe"),
        (os.getpid(), str(d / "KeepfoldSetup.exe")),  # this setup and its one-file parent
        (os.getppid(), str(d / "KeepfoldSetup.exe")),
    ]
    got = setup_processes.in_use(d, procs)
    assert [pid for pid, _ in got] == ([101, 102] if os.name == "nt" else [101])
    assert setup_processes.in_use(d, []) == []
    assert setup_processes.in_use_text(got[:1]).startswith("Keepfold is in use by 1 program (")


def test_install_refuses_while_keepfold_runs_and_kills_nothing(
    tmp_path, payload, calls, monkeypatch
):
    d = tmp_path / "Keepfold"
    d.mkdir()
    (d / setup_names.MARKER).write_text("x")
    busy = [(7, str(d / "bin" / "keepfold.exe"))]
    _patch(monkeypatch, "in_use", lambda d, procs=None: busy)
    _patch(monkeypatch, "terminate", lambda pids: pytest.fail("killed without asking"))
    opts = setup_app.parse_args(["--quiet", "--update", "--dir", str(d)])
    with pytest.raises(setup_names.SetupError, match=r"by 1 program .*keepfold\.exe \(process 7\)"):
        setup_install.install(d, opts, lambda s: None, src=payload)
    assert calls == []


def test_update_needs_an_install_and_keeps_shortcuts_and_path(tmp_path, payload, calls):
    d = tmp_path / "Keepfold"
    opts = setup_app.parse_args(["--update", "--dir", str(d)])
    with pytest.raises(setup_names.SetupError, match="not installed"):
        setup_install.install(d, opts, lambda s: None, src=payload)
    d.mkdir()
    (d / setup_names.MARKER).write_text("x")
    said = []
    setup_install.install(d, opts, said.append, src=payload)
    # the shortcuts still there are rewritten for Keepfold.exe (older ones ran keepfold-app.exe)
    assert [c[0] for c in calls] == ["run", "exe", "lnk", "reg"] and calls[2] == ("lnk", True)
    assert said[-1] == (
        "Keepfold is updated. AI apps connected to Keepfold reconnect when you restart them."
    )


def test_quiet_update_waits_for_the_app_then_reopens_it(tmp_path, monkeypatch):
    seen = []
    _patch(monkeypatch, "LOG", tmp_path / "setup.log")
    _patch(monkeypatch, "wait_pid", lambda pid: seen.append(("wait", pid)))
    _patch(monkeypatch, "in_use", lambda d, procs=None: [])
    _patch(monkeypatch, "install", lambda d, o, say: seen.append(("install", o.update)))
    _patch(monkeypatch, "start_app", lambda d: seen.append(("open", d)))
    d = tmp_path / "Keepfold"
    assert setup_app.main(["--quiet", "--update", "--wait-pid", "9", "--dir", str(d)]) == 0
    assert seen == [("wait", 9), ("install", True), ("open", d.resolve())]


@pytest.mark.slow
def test_the_wheel_ships_the_receiver_and_no_extension(tmp_path):
    """A10: an installer install (the wheel) has the no-console receiver entry point; the
    capture extension is gone (0.3.2), so the wheel holds none of it."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not on PATH")
    subprocess.run(
        [uv, "build", "--wheel", "-o", str(tmp_path)], cwd=ROOT, check=True, capture_output=True
    )
    z = zipfile.ZipFile(next(tmp_path.glob("keepfold-*.whl")))
    names = set(z.namelist())
    assert not [n for n in names if "/extension/" in n]
    ep = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
    assert "keepfold-receiver = keepfold.app.launch:receiver" in z.read(ep).decode()


def test_launcher_logs_without_a_console(monkeypatch):
    from keepfold.app import desktop, launch, server

    seen = {}
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "argv", [str(Path("C:/inst/bin/keepfold-app.exe")), "--hidden"])
    monkeypatch.setenv("PATH", "orig")
    monkeypatch.setenv("KEEPFOLD_VAULT", "V")
    monkeypatch.setattr(server, "running_url", lambda: None)

    def fake_run(root, hidden, echo, smoke):
        seen.update(root=root, hidden=hidden)
        echo("Keepfold app: http://127.0.0.1:1/")

    monkeypatch.setattr(desktop, "run", fake_run)
    launch.main()
    log = sys.stdout
    log.close()
    assert seen == {"root": Path("V"), "hidden": True}
    assert re.match(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d Keepfold app:",
        (Path.home() / ".keepfold" / "logs" / "app.log").read_text(),
    )
    assert os.environ["PATH"].startswith(str(Path("C:/inst/bin").resolve()) + os.pathsep)


def test_launcher_puts_the_install_bin_on_path(tmp_path, monkeypatch):
    """Keepfold.exe runs from the tool venv's folder: PATH gets the install's bin
    (`keepfold.exe`)."""
    from keepfold import update
    from keepfold.app import desktop, launch, server

    d = tmp_path / "Keepfold"
    exe = app_exe.path(d)
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    (d / update.MARKER).write_text("x")
    monkeypatch.setattr(sys, "prefix", str(app_exe.venv(d)))
    monkeypatch.setattr(sys, "executable", str(exe).upper())  # Windows names: any case
    monkeypatch.setattr(sys, "argv", [str(ROOT / "src" / "keepfold" / "app" / "launch.py")])
    monkeypatch.setenv("PATH", "orig")
    monkeypatch.setattr(server, "running_url", lambda: None)
    monkeypatch.setattr(desktop, "run", lambda root, hidden, echo, smoke: None)
    launch.main()
    assert os.environ["PATH"] == str((d / "bin").resolve()) + os.pathsep + "orig"


def test_launcher_hands_over_to_keepfold_exe(tmp_path, monkeypatch):
    """An older shortcut or Start with Windows value runs bin\\keepfold-app.exe: it starts the
    venv's Keepfold.exe with the same arguments, so the window belongs to Keepfold.exe."""
    from keepfold.app import desktop, launch

    venv = tmp_path / "keepfold"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "app").mkdir()
    (venv / "app" / "Keepfold.exe").write_bytes(b"MZ")
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "executable", str(venv / "Scripts" / "pythonw.exe"))
    monkeypatch.setattr(sys, "argv", ["keepfold-app.exe", "--hidden"])
    started = []
    monkeypatch.setattr(launch.subprocess, "Popen", lambda args, **kw: started.append(args))
    monkeypatch.setattr(desktop, "run", lambda *a, **k: pytest.fail("ran in the wrong process"))
    launch.main()
    assert started == [
        [str(venv / "app" / "Keepfold.exe"), "-m", "keepfold.app.launch", "--hidden"]
    ]


# ---- Keepfold.exe (installer/app_exe.py) -------------------------------------------------------


def test_icon_resources_split_the_ico():
    images, group = app_exe.icon_resources(ICO.read_bytes())
    assert len(images) == 7 and all(img.startswith(b"\x89PNG") for img in images)
    assert group[:6] == b"\0\0\1\0\7\0" and len(group) == 6 + 14 * 7
    w, h, _, _, planes, bits, size, rid = app_exe.struct.unpack_from("<BBBBHHIH", group, 6)
    assert (w, h, planes, bits, size, rid) == (16, 16, 1, 32, len(images[0]), 1)
    with pytest.raises(OSError):
        app_exe.icon_resources(b"MZ not an icon")


def test_version_resource_names_keepfold():
    v = app_exe.version_resource("0.2.13")
    assert app_exe.struct.unpack_from("<HHH", v) == (len(v), 52, 0)  # VS_FIXEDFILEINFO
    assert app_exe.struct.unpack_from("<4I", v, 40) == (0xFEEF04BD, 0x00010000, 2, 13 << 16)
    text = v.decode("utf-16-le", errors="replace")
    for key, value in (
        ("FileDescription", "Keepfold"),
        ("ProductName", "Keepfold"),
        ("FileVersion", "0.2.13"),
        ("OriginalFilename", "Keepfold.exe"),
    ):
        assert f"{key}\0" in text and f"{value}\0" in text


def _fake_tool(d: Path) -> Path:
    """The uv tool venv of an install, made from this test's own base Python."""
    v = app_exe.venv(d)
    (v / "Scripts").mkdir(parents=True)
    (v / "Scripts" / "keepfold.exe").write_bytes(b"uv's console script")  # never overwritten
    (v / "pyvenv.cfg").write_text(f"home = {Path(sys.base_prefix)}\nversion_info = 3.14\n")
    assets = app_exe.ico(d).parent
    assets.mkdir(parents=True)
    shutil.copy2(ICO, assets / "keepfold.ico")
    return v


@windows
def test_make_copies_and_stamps_a_keepfold_exe_that_runs_in_the_venv(tmp_path):
    d = tmp_path / "Keepfold"
    v = _fake_tool(d)
    said = []
    exe = app_exe.make(d, "0.2.13", said.append)
    assert exe == v / "app" / "Keepfold.exe" and not any("warning" in s for s in said)
    assert (v / "Scripts" / "keepfold.exe").read_bytes() == b"uv's console script"
    assert (exe.parent / f"python{sys.version_info[0]}{sys.version_info[1]}.dll").is_file()
    assert app_exe.read_resource(exe, app_exe.RT_VERSION, 1) == app_exe.version_resource("0.2.13")
    assert (
        app_exe.read_resource(exe, app_exe.RT_GROUP_ICON, 1)
        == app_exe.icon_resources(ICO.read_bytes())[1]
    )
    assert b"longPathAware" in app_exe.read_resource(exe, app_exe.RT_MANIFEST, 1)
    assert app_exe.read_resource(exe, app_exe.RT_ICON, 8) is None  # pythonw's other icons gone
    out = subprocess.run(
        [str(exe), "-c", "import sys; print(sys.prefix)"],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    assert Path(out.stdout.strip()) == v  # the venv, from ..\pyvenv.cfg


@windows
def test_a_failed_stamp_keeps_a_working_exe(tmp_path):
    d = tmp_path / "Keepfold"
    _fake_tool(d)
    app_exe.ico(d).write_bytes(b"broken")
    said = []
    exe = app_exe.make(d, "0.2.13", said.append)
    assert exe.is_file() and any("keeps Python's icon" in s for s in said)


@windows
def test_shortcut_carries_the_app_id_and_icon(tmp_path):
    lnk, target = tmp_path / "Keepfold.lnk", tmp_path / "Keepfold.exe"
    target.write_bytes(b"MZ")
    app_exe.shortcut(lnk, target, "-m keepfold.app.launch", target)
    ps = (
        "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:L); "
        "$l.TargetPath; $l.Arguments; $l.IconLocation; "
        "(New-Object -ComObject Shell.Application).NameSpace($env:D).ParseName('Keepfold.lnk')"
        ".ExtendedProperty('System.AppUserModel.ID')"
    )
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "L": str(lnk), "D": str(tmp_path)},
    )
    assert out.stdout.splitlines() == [
        str(target),
        "-m keepfold.app.launch",
        f"{target},0",
        app_exe.APP_ID,
    ]
    assert app_exe.shortcut_target(lnk) == str(target)  # how an update finds its Keepfold.lnk
    with pytest.raises(OSError):
        app_exe.shortcut_target(tmp_path / "missing.lnk")


def test_an_update_renames_this_installs_keepfold_shortcuts(tmp_path, monkeypatch):
    menu, desk = _fake_links(monkeypatch, tmp_path)
    d = tmp_path / "Keepfold"
    exe = app_exe.path(d)
    for lnk in (menu, desk):  # 0.6.1's shortcuts, one to the older launcher
        lnk.with_name(setup_names.OLD_LNK).write_text(str(d / "bin" / "keepfold-app.exe"))
    said = []
    REAL_MAKE_SHORTCUTS(d, said.append, existing_only=True)
    for lnk in (menu, desk):
        assert sorted(p.name for p in lnk.parent.iterdir()) == ["Keepfold.lnk"]
        assert lnk.read_text() == str(exe)
    assert said == [f"shortcut: {menu}", f"shortcut: {desk}"]


def test_an_update_adds_no_shortcut_the_user_deleted(tmp_path, monkeypatch):
    menu, desk = _fake_links(monkeypatch, tmp_path)
    d = tmp_path / "Keepfold"
    menu.with_name(setup_names.OLD_LNK).write_text(str(app_exe.path(d)))
    other = desk.with_name(setup_names.OLD_LNK)  # another copy's (a sibling folder): not this one's
    other.write_text(str(tmp_path / "Keepfold2" / "bin" / "keepfold-app.exe"))
    REAL_MAKE_SHORTCUTS(d, lambda s: None, existing_only=True)
    assert sorted(p.name for p in menu.parent.iterdir()) == ["Keepfold.lnk"]
    assert sorted(p.name for p in desk.parent.iterdir()) == [setup_names.OLD_LNK]  # no Desktop one
    # a fresh install makes both, and still leaves another copy's old shortcut alone
    REAL_MAKE_SHORTCUTS(d, lambda s: None)
    assert sorted(p.name for p in desk.parent.iterdir()) == [setup_names.OLD_LNK, "Keepfold.lnk"]


def test_uninstall_removes_both_shortcut_names(tmp_path, calls, monkeypatch):
    menu, desk = _fake_links(monkeypatch, tmp_path)
    for lnk in (
        menu,
        desk,
        menu.with_name(setup_names.OLD_LNK),
        desk.with_name(setup_names.OLD_LNK),
    ):
        lnk.write_text("x")
    d = tmp_path / "Keepfold"
    _install_tree(d)
    opts = setup_app.parse_args(["--uninstall", "--keep-ai-apps", "--dir", str(d)])
    setup_uninstall.uninstall(d, opts, lambda s: None)
    assert list(menu.parent.iterdir()) == [] and list(desk.parent.iterdir()) == []


def test_apps_and_features_shows_keepfold_under_the_same_key(tmp_path, monkeypatch):
    seen = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def create(root, path):
        seen["key"] = (root, path)
        return Key()

    fake = SimpleNamespace(
        HKEY_CURRENT_USER="HKCU",
        REG_SZ=1,
        REG_DWORD=4,
        CreateKey=create,
        SetValueEx=lambda k, name, _, kind, value: seen.update({name: value}),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)  # never the real registry
    REAL_REGISTER(tmp_path, "0.6.2")
    assert seen["key"] == ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Keepfold")
    assert seen["DisplayName"] == "Keepfold" and seen["Publisher"] == "Keepfold"
    assert seen["DisplayVersion"] == "0.6.2"


def test_make_shortcuts_on_update_rewrites_only_those_still_there(tmp_path, monkeypatch):
    menu, desk = tmp_path / "Programs" / "Keepfold.lnk", tmp_path / "Desktop" / "Keepfold.lnk"
    menu.parent.mkdir()
    menu.write_bytes(b"old")
    _patch(monkeypatch, "shortcut_paths", lambda: [menu, desk])
    made = []
    monkeypatch.setattr(
        app_exe, "shortcut", lambda lnk, exe, args, icon: made.append((lnk, exe, args, icon))
    )
    d = tmp_path / "Keepfold"
    REAL_MAKE_SHORTCUTS(d, lambda s: None, existing_only=True)
    exe = app_exe.path(d)
    assert made == [(menu, exe, "-m keepfold.app.launch", exe)]
    REAL_MAKE_SHORTCUTS(d, lambda s: None)
    assert [m[0] for m in made] == [menu, menu, desk]
