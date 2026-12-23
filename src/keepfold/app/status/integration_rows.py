"""Status board rows about other programs: the Claude Code copy on PATH, the local model
runner and the browsing-history import."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold.i18n import t

from . import browsing, cache, local_model
from .row_parts import _go

log = logging.getLogger(__name__)

__all__ = [
    "keepfold_version",
    "claude_code_row",
    "llm_row",
    "history_row",
]


def keepfold_version(exe: str) -> str | None:  # tests replace this: never a real exe
    """`<exe> --version`'s "keepfold X.Y.Z", else None (unknown)."""
    from keepfold._proc import NO_WINDOW

    try:
        r = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except OSError, subprocess.SubprocessError:
        return None
    m = re.search(r"\bkeepfold (\d[\w.+-]*)", r.stdout or "")
    return m.group(1) if m else None


def claude_code_row() -> dict | None:
    """Claude Code starts the first `keepfold` on PATH (its plugin's MCP entry and hooks): a warn
    row when that is another copy than the installed Keepfold, of another version; Fix puts the
    installed bin folder first on the user PATH, unless the other copy's folder is on the
    system PATH, which Windows reads first."""
    from keepfold import clients, update
    from keepfold.app import winpath

    if update.mode() == "app":  # a Windows PATH fix; the Mac app links ~/.local/bin instead
        return None
    exe, found = clients.installed_keepfold(), shutil.which("keepfold")
    if not exe or not found or Path(found).resolve() == exe.resolve():
        return None
    other = str(Path(found).resolve())
    have = cache.kept(("keepfold_version", other), lambda: keepfold_version(other), slow=True)
    app_v = update.current()
    if have == app_v:
        return None
    start = _path_copy_text(found, older=_is_older(have, app_v))
    folder = str(Path(found).parent)
    row = {
        "id": "claude-code",
        "label": t("Claude Code"),
        "state": "warn",
        "action": None,
        "value": _claude_code_value(have, app_v),
    }
    if winpath.in_system(folder):
        detail = start + " " + _system_path_text(folder)
        return {**row, "detail": detail}
    return {
        **row,
        "detail": start + " " + t("Fix puts the app's copy first; then restart Claude."),
        "fix": {"post": "/api/connect/path", "label": t("Fix")},
    }


def _is_older(have: str | None, app_v: str) -> bool:
    """Whether the copy Claude Code runs (version `have`) is older than the installed app."""
    from keepfold import update

    try:
        return bool(have) and update.newer(update.parse_version(app_v), update.parse_version(have))
    except update.UpdateError:  # a dev or odd version: say "different", not "older"
        return False


def _claude_code_value(have: str | None, app_v: str) -> str:
    """The row's value: which Keepfold version Claude Code runs, against the app's."""
    if have:
        return t("Claude Code runs Keepfold {have}, the app is {app}", have=have, app=app_v)
    return t("Claude Code runs an unknown Keepfold version, the app is {app}", app=app_v)


def _path_copy_text(found: str, *, older: bool) -> str:
    """Which keepfold on PATH Claude Code starts, and that it is an older or a different copy."""
    if older:
        return t(
            "Claude Code's hooks and tools start the first keepfold on your PATH ({found}), "
            "an older copy.",
            found=found,
        )
    return t(
        "Claude Code's hooks and tools start the first keepfold on your PATH ({found}), "
        "a different copy.",
        found=found,
    )


def _system_path_text(folder: str) -> str:
    """Why Keepfold cannot fix a copy whose folder is on the system PATH."""
    return t(
        "Its folder ({folder}) is on the system PATH, which comes first, so Keepfold "
        "cannot "
        "fix this. Remove that folder from the system PATH, or update that copy; then "
        "restart Claude.",
        folder=folder,
    )


def llm_row() -> dict:
    """The configured runner by name, "ok" only when that runner holds the chosen model
    (runner auto: whichever does)."""
    from keepfold import localllm

    m = local_model.llm(quick=True)
    want = str(m["model"] or "")
    loaded = [x for x in m["loaded"] if want and x.lower() == want.lower()]
    in_ollama = bool(want and localllm._local_name(m["ollama"] or [], want))
    name, ready, up = _runner_state(m, want, loaded, in_ollama)
    return {
        "id": "llm",
        "label": t("Local model"),
        "state": "off" if not m["enabled"] else "ok" if ready else "warn",
        "value": t(
            "{name}, {model}", name=name or t("none running"), model=want or t("no model chosen")
        ),
        "detail": _llm_detail(m, name, want, ready=ready, up=up, loaded=loaded),
        "action": _go("llm", t("Open")),
    }


def _runner_state(m: dict, want: str, loaded: list, in_ollama: bool) -> tuple[str, bool, bool]:
    """(name, holds the chosen model, runs) of the runner `m` picks."""
    if m["runner"] == "ollama":
        return "Ollama", in_ollama, m["ollama"] is not None
    if m["runner"] == "lmstudio":
        # LM Studio starts its server when needed: "running" is only "installed"
        return "LM Studio", _lms_holds(m, want, loaded), bool(m["lms"])
    name = _auto_runner_name(m, loaded, in_ollama)  # auto: the runner holding the model
    return name, bool(in_ollama or loaded), bool(name)


def _lms_holds(m: dict, want: str, loaded: list) -> bool:
    """Whether LM Studio holds the chosen model: loaded now, or listed by `lms ls`."""
    if not (m["lms"] and want):
        return False
    if loaded:
        return True
    models = cache.kept(("lms_models", m["lms"]), local_model.lms_models, slow=True)
    return any(want.lower() in (r["key"].lower(), r["name"].lower()) for r in models)


def _auto_runner_name(m: dict, loaded: list, in_ollama: bool) -> str:
    """The runner that holds the model, else whichever one is running, else none."""
    if in_ollama:
        return "Ollama"
    if loaded:
        return "LM Studio"
    if m["ollama"] is not None:
        return "Ollama"
    if m.get("server_port"):
        return "LM Studio"
    return ""


def _llm_detail(m: dict, name: str, want: str, *, ready: bool, up: bool, loaded: list) -> str:
    """The sentence that says why the local model is off, not ready, or ready."""
    if not m["enabled"]:
        return t("Off. Optional: a small AI that runs on this computer.")
    if ready:
        loads = t("Loaded now.") if loaded else t("Loads when needed.")
        return t("On: sorts your browsing on this computer.") + " " + loads
    if not want:
        return t("On, but no model is chosen. Open Local model to choose one.")
    if not name:
        return t("On, but neither Ollama nor LM Studio is running. Open Local model to start one.")
    if not up:
        return _not_running_text(name)
    return t(
        "On, but {name} does not have {model}. Open Local model to get it or choose another model.",
        name=name,
        model=want,
    )


def _not_running_text(name: str) -> str:
    """Why the chosen runner is not running, in the words for that runner."""
    if name == "Ollama":
        return t("On, but {name} is not running. Open Local model to start it.", name=name)
    return t("On, but LM Studio is not on this computer. Open Local model to set it up.")


def history_row(root: Path | None, b: dict, now: datetime | None = None) -> dict:
    """Is the automatic import keeping up? Warns when the last import is older than twice
    `browse.auto_import_hours` (browsers keep ~90 days, so missed days are lost). `at` is the
    import time the page shows in words where "{ago}" stands; `import` the sources imported
    before (the automatic import's); `login_hint` that only a running Keepfold imports."""
    row = {"id": "history", "label": t("Browsing history"), "action": _go("browse", t("Open"))}
    state = browsing.browse_state(root) if root is not None and b.get("available") else {}
    last = state.get("last_run")
    try:
        at = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except TypeError, ValueError:  # never imported (the automatic import waits for a first)
        return {
            **row,
            "state": "off",
            "value": t("never imported"),
            "detail": t(
                "Import your past history once under Browsing; after that Keepfold "
                "keeps it up to date."
            ),
        }
    hours = (b.get("settings") or {}).get("auto_import_hours") or 0
    row |= {"at": last, "value": t("last import {ago}")}
    if not hours:
        return {
            **row,
            "state": "off",
            "detail": t(
                "Automatic import is off: new visits come in only when you import "
                "them. Turn it on under Browsing."
            ),
        }
    login = b.get("login") or {}
    row["login_hint"] = bool(login.get("supported") and not login.get("exists"))
    if (now or datetime.now(UTC)) - at > timedelta(hours=2 * hours):
        return {
            **row,
            "state": "warn",
            "detail": t("Last import {ago}: newer visits are not in Keepfold yet."),
            "import": _auto_import_keys(root),
        }
    return {
        **row,
        "state": "ok",
        "detail": t("New visits come in every {hours} hours.", hours=f"{hours:g}"),
    }


def _auto_import_keys(root: Path) -> list[str]:
    """The sources the automatic import reads: never an unticked one."""
    from keepfold import browse_serve
    from keepfold.vault import Vault

    return [s.key for s in browse_serve.auto_sources(Vault(root))]
