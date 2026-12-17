"""What the installer tests (test_installer*.py) share: the installer modules loaded from
installer/, `_patch` (patch a name in every setup module that holds it), the fake system every
test runs on, and the install payload and call recorder. Nothing here is collected as a test."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "installer"))  # setup_app imports app_exe from beside it
import app_exe  # noqa: E402
import setup_acl  # noqa: E402
import setup_cortex  # noqa: E402
import setup_delete  # noqa: E402
import setup_dialogs  # noqa: E402
import setup_install  # noqa: E402
import setup_locations  # noqa: E402
import setup_names  # noqa: E402
import setup_processes  # noqa: E402
import setup_progress as sp  # noqa: E402, F401
import setup_registry  # noqa: E402
import setup_theme  # noqa: E402
import setup_uninstall  # noqa: E402
import setup_window  # noqa: E402

_spec = importlib.util.spec_from_file_location("setup_app", ROOT / "installer" / "setup_app.py")
setup_app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(setup_app)

# every installer module a test may patch (grows as setup_app splits)
SETUP_MODULES = (
    setup_app,
    setup_names,
    setup_locations,
    setup_registry,
    setup_processes,
    setup_acl,
    setup_delete,
    setup_cortex,
    setup_uninstall,
    setup_install,
    setup_theme,
    setup_dialogs,
    setup_window,
)


def _patch(monkeypatch, name, value):
    """Patch `name` in every setup module that holds it, so each reader sees the fake."""
    holders = [m for m in SETUP_MODULES if hasattr(m, name)]
    assert holders, f"no setup module holds {name}"
    for m in holders:
        monkeypatch.setattr(m, name, value)


BIN = r"C:\Users\x\AppData\Local\Programs\Keepfold\bin"


@pytest.fixture(autouse=True)
def _no_real_system(monkeypatch):
    """Nothing here may touch this computer's registry, PATH, shortcuts, scheduled tasks or
    processes; a test that needs one of them fakes it (the `calls` fixture records them)."""

    def refuse(*a, **k):
        pytest.fail("a test touched the real system")

    for name in (
        "set_user_path",
        "register",
        "unregister",
        "make_shortcuts",
        "drop_login",
        "terminate",
        "remove_later",
        "start_app",
        "run_get",
        "run_set",
        "run_delete",
        "old_task",
        "drop_task",
        "_capture",
    ):
        _patch(monkeypatch, name, refuse)
    # never the real Apps & Features entries (this PC may hold a real Cortex install)
    _patch(monkeypatch, "_location", lambda key: None)
    _patch(monkeypatch, "test_copy", lambda: True)  # FX5: a test is a test copy


@pytest.fixture
def payload(tmp_path):
    p = tmp_path / "payload"
    p.mkdir()
    (p / "uv.exe").write_bytes(b"uv")
    (p / "keepfold-0.2.0-py3-none-any.whl").write_bytes(b"whl")
    return p


@pytest.fixture
def calls(monkeypatch):
    seen = []
    _patch(
        monkeypatch, "run", lambda args, env, say, cwd=None: seen.append(("run", args, env, cwd))
    )
    _patch(monkeypatch, "get_user_path", lambda: r"C:\a")
    _patch(monkeypatch, "set_user_path", lambda v: seen.append(("path", v)))
    _patch(
        monkeypatch,
        "make_shortcuts",
        lambda d, say, existing_only=False: seen.append(("lnk", existing_only)),
    )
    monkeypatch.setattr(app_exe, "make", lambda d, version, say: seen.append(("exe", version)))
    _patch(monkeypatch, "register", lambda d, v: seen.append(("reg", v)))
    _patch(monkeypatch, "unregister", lambda: seen.append(("unreg",)))
    _patch(monkeypatch, "drop_login", lambda: seen.append(("login",)))
    _patch(monkeypatch, "shortcut_paths", list)
    _patch(monkeypatch, "in_use", lambda d, procs=None: [])
    return seen


def _install_tree(d: Path) -> None:
    for sub in ("bin", "tools/keepfold/Lib", "python/cpython-3.14", "cache"):
        (d / sub).mkdir(parents=True)
    for name in (
        "uv.exe",
        "constraints.txt",
        "KeepfoldSetup.exe",
        "keepfold-0.2.0-py3-none-any.whl",
        setup_names.MARKER,
    ):
        (d / name).write_bytes(b"x")


ICO = ROOT / "src" / "keepfold" / "assets" / "keepfold.ico"
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows executables")


def _fake_links(monkeypatch, tmp_path):
    """Start menu and Desktop Keepfold.lnk paths; a fake .lnk holds its target as text."""
    menu, desk = tmp_path / "Programs" / "Keepfold.lnk", tmp_path / "Desktop" / "Keepfold.lnk"
    menu.parent.mkdir()
    desk.parent.mkdir()
    _patch(monkeypatch, "shortcut_paths", lambda: [menu, desk])
    monkeypatch.setattr(app_exe, "shortcut", lambda lnk, exe, args, icon: lnk.write_text(str(exe)))
    monkeypatch.setattr(app_exe, "shortcut_target", lambda lnk: lnk.read_text())
    return menu, desk


@pytest.fixture
def upgrade(calls, monkeypatch):
    """A Cortex install's Windows, faked: Apps & Features entries (`keys`), the HKCU Run key
    (`run`), the old Task Scheduler entry's arguments (`task`) and `keepfold migrate --json`'s
    (exit code, stdout) (`answer`); `calls` records register, unregister, migrate and task."""
    w = SimpleNamespace(keys={}, run={}, task=None, answer=(0, '{"message": "Moved."}\n'))
    _patch(monkeypatch, "_location", lambda key: w.keys.get(key))
    _patch(
        monkeypatch,
        "register",
        lambda d, v: (calls.append(("reg", v)), w.keys.__setitem__(setup_names.UNINSTALL_KEY, d)),
    )
    _patch(
        monkeypatch,
        "unregister",
        lambda key=setup_names.UNINSTALL_KEY: (calls.append(("unreg", key)), w.keys.pop(key, None)),
    )
    _patch(monkeypatch, "test_copy", lambda: False)
    _patch(monkeypatch, "run_get", lambda name: w.run.get(name))
    _patch(monkeypatch, "run_set", lambda name, value: w.run.__setitem__(name, value))
    _patch(monkeypatch, "run_delete", lambda name: w.run.pop(name, None))
    _patch(monkeypatch, "old_task", lambda: w.task)
    _patch(
        monkeypatch,
        "drop_task",
        lambda name: (calls.append(("task", name)), setattr(w, "task", None)),
    )

    def capture(args, timeout):
        calls.append(("migrate", [str(a) for a in args]))
        return w.answer

    _patch(monkeypatch, "_capture", capture)
    return w
