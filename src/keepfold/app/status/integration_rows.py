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
from keepfold.vault import VaultError

from . import cache, local_model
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
    have = cache.kept(("keepfold_version", other), lambda: keepfold_version(other))
    app_v = update.current()
    if have == app_v:
        return None
    try:
        older = bool(have) and update.newer(update.parse_version(app_v), update.parse_version(have))
    except update.UpdateError:  # a dev or odd version: say "different", not "older"
        older = False
    row = {
        "id": "claude-code",
        "label": t("Claude Code"),
        "state": "warn",
        "action": None,
        "value": (
            t("Claude Code runs Keepfold {have}, the app is {app}", have=have, app=app_v)
            if have
            else t("Claude Code runs an unknown Keepfold version, the app is {app}", app=app_v)
        ),
    }
    start = (
        t(
            "Claude Code's hooks and tools start the first keepfold on your PATH ({found}), "
            "an older copy.",
            found=found,
        )
        if older
        else t(
            "Claude Code's hooks and tools start the first keepfold on your PATH ({found}), "
            "a different copy.",
            found=found,
        )
    )
    folder = str(Path(found).parent)
    if winpath.in_system(folder):
        return {
            **row,
            "detail": start
            + " "
            + t(
                "Its folder ({folder}) is on the system PATH, which comes first, so Keepfold "
                "cannot "
                "fix this. Remove that folder from the system PATH, or update that copy; then "
                "restart Claude.",
                folder=folder,
            ),
        }
    return {
        **row,
        "detail": start + " " + t("Fix puts the app's copy first; then restart Claude."),
        "fix": {"post": "/api/connect/path", "label": t("Fix")},
    }


def llm_row() -> dict:
    """The configured runner by name, "ok" only when that runner holds the chosen model
    (runner auto: whichever does)."""
    from keepfold import localllm

    m = local_model.llm(quick=True)
    want = str(m["model"] or "")
    loaded = [x for x in m["loaded"] if want and x.lower() == want.lower()]
    in_ollama = bool(want and localllm._local_name(m["ollama"] or [], want))
    if m["runner"] == "ollama":
        name, ready, up = "Ollama", in_ollama, m["ollama"] is not None
    elif m["runner"] == "lmstudio":
        name, up = "LM Studio", bool(m["lms"])  # LM Studio starts its server when needed
        ready = bool(
            m["lms"]
            and want
            and (
                loaded
                or any(
                    want.lower() in (r["key"].lower(), r["name"].lower())
                    for r in cache.cache.kept(("lms_models", m["lms"]), local_model.lms_models)
                )
            )
        )
    else:  # auto: the runner holding the model, else whichever one is running
        ready = bool(in_ollama or loaded)
        name = (
            "Ollama"
            if in_ollama
            else "LM Studio"
            if loaded
            else "Ollama"
            if m["ollama"] is not None
            else "LM Studio"
            if m.get("server_port")
            else ""
        )
        up = bool(name)
    if not m["enabled"]:
        detail = t("Off. Optional: a small AI that runs on this computer.")
    elif ready:
        detail = (
            t("On: sorts your browsing on this computer.")
            + " "
            + (t("Loaded now.") if loaded else t("Loads when needed."))
        )
    elif not want:
        detail = t("On, but no model is chosen. Open Local model to choose one.")
    elif not name:
        detail = t(
            "On, but neither Ollama nor LM Studio is running. Open Local model to start one."
        )
    elif not up:
        detail = (
            t("On, but {name} is not running. Open Local model to start it.", name=name)
            if name == "Ollama"
            else t("On, but LM Studio is not on this computer. Open Local model to set it up.")
        )
    else:
        detail = t(
            "On, but {name} does not have {model}. Open Local model to get it or choose "
            "another model.",
            name=name,
            model=want,
        )
    return {
        "id": "llm",
        "label": t("Local model"),
        "state": "off" if not m["enabled"] else "ok" if ready else "warn",
        "value": t(
            "{name}, {model}", name=name or t("none running"), model=want or t("no model chosen")
        ),
        "detail": detail,
        "action": _go("llm", t("Open")),
    }


def history_row(root: Path | None, b: dict, now: datetime | None = None) -> dict:
    """Is the automatic import keeping up? Warns when the last import is older than twice
    `browse.auto_import_hours` (browsers keep ~90 days, so missed days are lost). `at` is the
    import time the page shows in words where "{ago}" stands; `import` the sources imported
    before (the automatic import's); `login_hint` that only a running Keepfold imports."""
    row = {"id": "history", "label": t("Browsing history"), "action": _go("browse", t("Open"))}
    state: dict = {}
    if root is not None and b.get("available"):
        try:
            from keepfold.browse import build
            from keepfold.vault import Vault

            state = build.load_state(Vault(root))
        except OSError, ValueError, VaultError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("browse state read failed")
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
        from keepfold import browse_serve  # the automatic import's sources: never an unticked one
        from keepfold.vault import Vault

        return {
            **row,
            "state": "warn",
            "detail": t("Last import {ago}: newer visits are not in Keepfold yet."),
            "import": [s.key for s in browse_serve.auto_sources(Vault(root))],
        }
    return {
        **row,
        "state": "ok",
        "detail": t("New visits come in every {hours} hours.", hours=f"{hours:g}"),
    }
