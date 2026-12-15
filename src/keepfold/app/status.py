"""Read-only checks behind the app's sections, and thin adapters to `keepfold.localllm` and the
browse code (both still growing: every call is guarded, so a missing function shows as "not
available yet"). Nothing here writes, and nothing from browsing leaves as text: only counts,
states, dates and the owner's own settings (`safe` filters the browse answers)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold.i18n import t, tn
from keepfold.vault import VaultError, in_temp_folder

TEMP_VAULT = (
    "This notes folder is in a temporary folder. Windows can empty it at any time. "
    "Use Change folder to pick your real notes folder."
)

log = logging.getLogger(__name__)
LOGIN_TASK = "Keepfold browse receiver"
LOGIN_ID = "keepfold-browse-receiver"  # LaunchAgent label, unit and .desktop name
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?")


def config() -> dict:
    from keepfold import taint

    return taint.config()


def safe(d) -> dict:
    """Only numbers, booleans and date strings: what a browse answer may show the page."""
    if not isinstance(d, dict):
        return {}
    return {
        str(k): v
        for k, v in d.items()
        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and _DATE.fullmatch(v))
    }


# The Status board's slow probes (HTTP to Ollama and LM Studio, `lms`: seconds together on
# Windows, where a refused loopback connect waits) are kept for KEEP_S: the first
# read waits, later ones answer at once and refresh a stale answer in the background. `forget`
# drops them all (any action, and Check again), so the next read waits for fresh answers.
KEEP_S = 30.0
_kept: dict = {}  # key -> [monotonic time, answer, refreshing]
_kept_lock = threading.Lock()


def kept(key, fn):
    """`fn()`'s answer kept under `key` (see KEEP_S)."""
    with _kept_lock:
        hit = _kept.get(key)
        if hit is not None:
            if time.monotonic() - hit[0] > KEEP_S and not hit[2]:
                hit[2] = True
                threading.Thread(target=_refresh, args=(key, fn, hit), daemon=True).start()
            return hit[1]
    v = fn()
    with _kept_lock:
        _kept[key] = [time.monotonic(), v, False]
    return v


def _refresh(key, fn, hit: list) -> None:
    try:
        v = fn()
    except Exception:  # noqa: BLE001  (the probes catch their own; a bug keeps the old answer)
        log.exception("status probe refresh failed")
        hit[2] = False
        return
    with _kept_lock:
        if _kept.get(key) is hit:  # not forgotten meanwhile
            _kept[key] = [time.monotonic(), v, False]


def forget() -> None:
    with _kept_lock:
        _kept.clear()


def when(p: Path) -> str | None:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return None


# ---- vault ----------------------------------------------------------------------------------


def notes(root: Path) -> int:
    """Markdown pages in the vault, outside dot folders and browse/ (counted, never read)."""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        top = Path(dirpath) == root
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and not (top and d == "browse")]
        n += sum(f.endswith(".md") for f in filenames)
    return n


def vault(root: Path | None) -> dict:
    if root is None:
        return {"path": None, "ok": False}
    from keepfold import backup, doctor, taint
    from keepfold.vault import VaultError

    ok = (root / ".keepfold").is_dir()
    try:  # D7 §6: the zips live outside the vault, in ~/.keepfold/backups/<vault id>
        where = backup.folder(root) if ok else None
    except VaultError:  # backup.folder is inside the vault: no backup can be made there
        where = None
    zips = backup.zips(where) if where else []
    return {
        "path": str(root),
        "ok": ok,
        "exists": root.is_dir(),
        "temp": in_temp_folder(root),
        "notes": notes(root) if ok else 0,
        "last_index": indexed(root),
        "backups": len(zips),
        "last_backup": when(zips[-1]) if zips else None,
        "backup_folder": str(where) if where else None,
        # G13: the doctor's restore-test row, [PASS|WARN, text], for the Backups row
        "restore_test": (lambda r: [r[0], r[2]])(doctor.restore_test(taint.config().get("backup"))),
    }


def indexed(root: Path) -> str | None:
    """When the notes were last indexed: the vector cache "Index my notes" writes. The one
    answer Setup, Status and Dashboard and vault all show."""
    from keepfold import semantic

    # the store search uses (SEARCH4c); a save lands in its -wal first
    p = root / semantic.store_rel(semantic.CACHE, semantic.active_model(root))
    return max(
        filter(None, (when(p), when(Path(f"{p}-wal")) if p.is_file() else None)), default=None
    )


# the search model presets (semantic.PRESETS) as the app names them (SEARCH4d)
SEARCH_NAMES = {"fast": "Fast", "meaning": "Best for meaning"}


def embedding(root: Path | None = None) -> dict:
    """`active`: the preset search uses; `pending`: the chosen one when it is downloaded but its
    index not built yet (semantic.active waits for it)."""
    from keepfold import doctor, semantic

    d = semantic.models_dir()
    now, chosen = semantic.active(root), semantic.chosen()
    out = {
        "downloaded": doctor.search_model_ready(root=root),
        "dir": str(d),
        "active": now,
        "pending": chosen if chosen != now and semantic.downloaded(chosen) else None,
    }
    if root is not None:
        out["indexed"] = indexed(root)
    return out


# ---- local model (adapter to keepfold.localllm) -----------------------------------------------


def _llm_cfg() -> dict:
    c = config().get("localllm")
    return c if isinstance(c, dict) else {}


def ollama_models() -> list[str] | None:
    """Ollama's local model names (cloud ones left out), or None when it does not answer."""
    try:
        from keepfold import localllm

        data = localllm._request("http://127.0.0.1:11434/api/tags", None, 0.5)
        names = [r.get("name") for r in data.get("models", []) if isinstance(r, dict)]
        return [n for n in names if isinstance(n, str) and not localllm._cloud(n)]
    except OSError, ValueError:  # not running (refused, timeout) or not JSON
        return None
    except Exception:  # noqa: BLE001  (a bug: logged, still "not available")
        log.exception("Ollama check failed")
        return None


def lms_path() -> str | None:
    try:
        from keepfold import localllm

        exe = localllm._lms_exe(_llm_cfg())
        return str(exe) if exe else None
    except OSError:
        return None
    except Exception:  # noqa: BLE001
        log.exception("lms lookup failed")
        return None


def _lms_state() -> dict:
    """LM Studio's server port, loaded models and localllm's error, read-only."""
    out = {"server_port": None, "loaded": [], "available": True, "error": None}
    try:
        from keepfold import localllm

        got = localllm.status(lms=True)  # read-only; "error": a cloud model or non-local url
        st, out["error"] = got["lmstudio"], got["error"]
        if st:
            out["server_port"] = st.get("port")
            out["loaded"] = [
                str(r.get("identifier") or r.get("modelKey")) for r in st.get("loaded") or []
            ]
    except ImportError:
        out["available"] = False
    except OSError, ValueError:  # lms missing a command, a slow LM Studio
        pass
    except Exception:  # noqa: BLE001
        log.exception("LM Studio state check failed")
    return out


def llm(quick: bool = False) -> dict:
    """The local model's settings and both runners' state; `quick`: the probes as `kept`."""
    c = _llm_cfg()
    key = json.dumps(c, sort_keys=True, default=str)  # a settings change asks again

    def probe(name, fn):
        return kept((name, key), fn) if quick else fn()

    return {
        "enabled": c.get("enabled") is True,
        "runner": c.get("runner") or "auto",
        "model": c.get("model") or None,
        "background_model": c.get("background_model") or None,
        "lms": probe("lms", lms_path),
        "ollama": probe("ollama", ollama_models),
        **probe("lms_state", _lms_state),
    }


def lms_models() -> list[dict]:
    """`lms ls`: the LLMs on this machine (never ones on another device)."""
    try:
        from keepfold import localllm

        exe = localllm._lms_exe(_llm_cfg())
        rows = localllm._rows(localllm._lms(exe, "ls", "--json")) if exe else []
    except OSError:
        return []
    except Exception:  # noqa: BLE001
        log.exception("lms ls failed")
        return []
    return [
        {
            "key": str(r.get("modelKey")),
            "name": str(r.get("displayName") or r.get("modelKey")),
            "size": r.get("sizeBytes") if isinstance(r.get("sizeBytes"), int) else None,
            "params": str(r.get("paramsString") or ""),
        }
        for r in rows
        if r.get("modelKey") and r.get("type", "llm") == "llm" and not r.get("deviceIdentifier")
    ]


# ---- browsing (adapter to keepfold.browse and keepfold.browse_serve): counts and states only ----


def browse_settings() -> dict:
    try:
        from keepfold.browse import lists, load_settings
        from keepfold.browse_serve import auto_import_hours

        s = load_settings()
    except ImportError, OSError, ValueError:  # no browse code, an unreadable config
        return {"available": False}
    except Exception:  # noqa: BLE001
        log.exception("browse settings failed")
        return {"available": False}
    from keepfold.browse.privacy import audience

    return {
        "available": True,
        "visible_to_claude": s.visible_to_claude,
        "adult": s.adult,
        "sensitive": s.sensitive,
        "deny": list(s.deny),
        "allow": list(s.allow),
        "private": list(s.private),
        "categories": list(lists.CATEGORIES),
        "hidden_from_claude": list(s.hidden_from_claude),
        "skip_categories": list(s.skip_categories),
        "private_mcp": s.private_mcp,
        "auto_import_hours": auto_import_hours(),
        # per category as stored; with visible_to_claude off every kept one is local anyway
        "audience": {c: audience(c, replace(s, visible_to_claude=True)) for c in lists.CATEGORIES},
    }


def cloud(root: Path | None) -> dict:
    """The cloud-model settings (never the key: only whether its variable is set) and the last
    runs from <vault>/.keepfold/cloud-log.jsonl, counts only."""
    from keepfold import cloudllm

    c = config().get("cloudllm")
    c = c if isinstance(c, dict) else {}
    b = config().get("browse")
    env = c.get("api_key_env") if isinstance(c.get("api_key_env"), str) else None
    runs = []
    try:
        lines = (
            (root / cloudllm.LOG).read_text(encoding="utf-8").splitlines()[-10:]
            if root is not None
            else []
        )
    except OSError:
        lines = []
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            runs.append(
                {
                    **safe({k: r.get(k) for k in ("ts", "items", "chars", "skipped")}),
                    **{k: str(r.get(k, ""))[:100] for k in ("provider", "model")},
                }
            )
    return {
        "cloud_processing": isinstance(b, dict) and b.get("cloud_processing") is True,
        "provider": c.get("provider"),
        "model": c.get("model"),
        "base_url": c.get("base_url"),
        "api_key_env": env,
        "key_set": bool(env and os.environ.get(env, "").strip()),
        "presets": list(cloudllm.PRESETS),
        "runs": runs,
    }


def history(root: Path | None, scanned: dict) -> dict:
    """The browser profiles on this computer (found by file, never read here), with the counts
    of the last scan: the "Import my past history" step."""
    try:
        from keepfold.browse import build, load_settings, sources

        found = sources.discover()
        skip = load_settings().skip_profiles
    except ImportError, OSError:
        return {"available": False, "sources": [], "imported": None}
    except Exception:  # noqa: BLE001
        log.exception("browser profile scan failed")
        return {"available": False, "sources": [], "imported": None}
    imported = None
    if root is not None:
        try:
            from keepfold.vault import Vault

            imported = safe({"t": build.load_state(Vault(root)).get("last_run")}).get("t")
        except OSError, ValueError, VaultError:  # no vault or no state yet
            pass
        except Exception:  # noqa: BLE001
            log.exception("browse state read failed")
    return {
        "available": True,
        "imported": imported,
        "scanned": bool(scanned),
        "sources": [
            {
                "key": s.key,
                "browser": s.browser,
                "profile": s.profile,
                "skip": s.key in skip,
                **safe(scanned.get(s.key, {})),
            }
            for s in found
        ],
    }


def imports(root: Path | None = None) -> dict:
    """Per guided-import source: what is imported so far, and when. Chats: conversations in
    their folder (its time); notes: the resource pages the notes import names; calendar: the
    event lines on its month pages (the newest page's time); docs, repos and highlights:
    their pages."""
    from keepfold import chats

    out = {}
    for source, (folder, _) in chats.EXPORT_DIRS.items():
        d = chats.export_root() / folder
        n = sum(1 for _ in d.glob("*.jsonl")) if d.is_dir() else 0
        out[source] = {"count": n, "when": when(d) if n else None}
    if root is not None:
        from keepfold import importers

        res = root / "resources"
        notes = [p for k in importers.LABELS for p in res.glob(f"{k}-*.md")]
        cal = list(res.glob("calendar-*.md"))
        events = 0
        for p in cal:
            with contextlib.suppress(OSError):
                events += sum(x.startswith("- ") for x in p.read_text("utf-8").splitlines())
        more = {
            k: [p for g in globs for p in res.glob(g)]
            for k, globs in (
                ("docs", ("docs-*.md",)),
                ("repos", ("repo-*.md",)),
                ("highlights", ("highlights-*.md", "pocket-*.md")),
                ("mail", ("mail-*.md",)),
                ("selfchat", ("selfchat-*.md",)),
                ("location", ("location-*.md",)),
                ("photos", ("photos-*.md",)),
                ("spotify", ("listening-*.md",)),
                ("voice-memos", ("voice-*.md",)),
            )
        }
        for source, pages, n in (
            ("notes", notes, len(notes)),
            ("calendar", cal, events),
            *((k, ps, len(ps)) for k, ps in more.items()),
        ):
            out[source] = {"count": n, "when": max(when(p) or "" for p in pages) if n else None}
    return out


def login_task() -> dict:
    """The entry that starts the receiver at login: a value under HKCU's Run key on Windows,
    else the file `login_file()` names."""
    if (f := login_file()) is not None:
        return {"supported": True, "exists": f.is_file()}
    return {"supported": True, "exists": run_get() is not None}


# Windows: HKCU ...\Run starts the no-console `keepfold-receiver` at login. It replaced a Task
# Scheduler entry (LOGIN_TASK) that opened a console and stopped on battery; `actions.login`
# and the uninstaller delete that old task. The desktop app's Start with Windows is another value
# under the same key (desktop.AUTOSTART).
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def test_copy() -> bool:
    """Whether this Keepfold runs with a home folder that is not the signed-in user's profile (a
    test, screenshot or demo copy with USERPROFILE moved to a temp folder): such a copy never
    changes the Windows settings the real install owns (the Run values, Task Scheduler)."""
    if sys.platform != "win32":
        return False
    try:  # set by Windows at sign-in, whatever this process's environment says
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as k:
            real = winreg.QueryValueEx(k, "USERPROFILE")[0]
    except ImportError, OSError:
        return False
    return os.path.normcase(os.path.realpath(real)) != os.path.normcase(
        os.path.realpath(Path.home())
    )


def _no_test_copy() -> None:
    if test_copy():
        raise OSError(
            "this copy of Keepfold runs with a test home folder, so it leaves Windows' "
            "start-up settings alone"
        )


def run_get(name: str = LOGIN_TASK) -> str | None:  # tests replace run_get/set/delete (conftest)
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def run_set(value: str, name: str = LOGIN_TASK) -> None:
    _no_test_copy()
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def run_delete(name: str = LOGIN_TASK) -> None:
    _no_test_copy()
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass


def receiver_exe() -> str:
    """`keepfold-receiver.exe` (no console) beside `keepfold.exe`; the console `keepfold` when it is
    missing (shortcut: a dev venv without the gui script; reinstall the tool to get it)."""
    from keepfold import clients

    keepfold = Path(clients.keepfold_command())
    gui = keepfold.with_name("keepfold-receiver" + keepfold.suffix)
    return str(gui) if gui.is_file() else str(keepfold)


def login_is_for(root: Path) -> bool:
    """Whether the entry that starts the receiver at login is the one this Keepfold made for
    `root` (the same receiver and vault): only then may a vault move re-point it. Another
    install's entry, or one a test copy of Keepfold did not make, is left alone."""
    if (f := login_file()) is not None:
        try:
            return f.read_text(encoding="utf-8") == login_text(root)
        except OSError:
            return False
    return run_get() == login_command(root)


def login_command(root: Path) -> str:
    """The Run value: the receiver for `root`, as `keepfold browse serve --vault <root>` runs."""
    exe = receiver_exe()
    serve = "" if Path(exe).stem == "keepfold-receiver" else " browse serve"
    return f'"{exe}"{serve} --vault "{root}"'


def _systemd() -> bool:  # tests replace this; sd_booted()'s own test
    return Path("/run/systemd/system").is_dir()


def login_file() -> Path | None:
    """Start at login outside Windows (None there): a macOS LaunchAgent, a systemd user unit,
    or an XDG autostart entry when there is no systemd. Untested on a real Mac."""
    if sys.platform == "win32":
        return None
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"{LOGIN_ID}.plist"
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (
        xdg / "systemd" / "user" / f"{LOGIN_ID}.service"
        if _systemd()
        else xdg / "autostart" / f"{LOGIN_ID}.desktop"
    )


def login_text(root: Path) -> str:
    """`login_file()`'s content: it runs `keepfold browse serve --vault <root>` at login."""
    from keepfold import clients

    args = [clients.keepfold_command(), "browse", "serve", "--vault", str(root)]
    if any(re.search(r"[\x00-\x1f\x7f]", a) for a in args):  # a newline would add a directive
        raise ValueError(
            "Start at login is not offered for a notes folder path holding a line "
            "break or another control character; move the notes folder to a "
            "plainer location."
        )
    kind = login_file().suffix
    return render_login(kind, LOGIN_ID if kind == ".plist" else LOGIN_TASK, args)


def render_login(kind: str, label: str, args: list[str]) -> str:
    """A login entry that runs `args`: a LaunchAgent (kind `.plist`, `label` its Label), a
    systemd user unit (`.service`) or an XDG autostart entry (`.desktop`), `label` their name.
    The desktop app's Start at login (desktop.set_autostart) writes these too."""
    if any(re.search(r"[\x00-\x1f\x7f]", a) for a in args):  # a newline would add a directive
        raise ValueError(
            "Start at login is not offered for a path holding a line break or "
            "another control character; move it to a plainer folder."
        )
    if kind == ".plist":  # plistlib escapes &, < and > as XML
        return plistlib.dumps({"Label": label, "ProgramArguments": args, "RunAtLoad": True}).decode(
            "utf-8"
        )
    if kind == ".service":  # systemd quoting: \ and " escaped, % and $ doubled (expansions)
        cmd = " ".join(
            '"'
            + a.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
            + '"'
            for a in args
        )
        return (
            f"[Unit]\nDescription={label}\n\n[Service]\nExecStart={cmd}\n\n"
            "[Install]\nWantedBy=default.target\n"
        )
    # Desktop Entry spec: \ " ` $ escaped inside quotes, then every \ doubled, % doubled
    cmd = " ".join(
        '"' + re.sub(r'([\\"`$])', r"\\\1", a).replace("\\", "\\\\").replace("%", "%%") + '"'
        for a in args
    )
    return f"[Desktop Entry]\nType=Application\nName={label}\nExec={cmd}\nNoDisplay=true\n"


def login_commands(on: bool) -> list[list[str]]:
    """What runs after `login_file()` is written (on) or before it is deleted (off)."""
    f = login_file()
    if f.suffix == ".plist":
        return [["launchctl", "load" if on else "unload", "-w", str(f)]]
    if f.suffix == ".service":
        return ([["systemctl", "--user", "daemon-reload"]] if on else []) + [
            ["systemctl", "--user", "enable" if on else "disable", f.name]
        ]
    return []


def login_shown(root: Path) -> str:
    """The exact command, or the file and its commands, the page shows before the click."""
    if (f := login_file()) is None:
        return f'Adds "{LOGIN_TASK}" under HKCU\\{RUN_KEY}:\n{login_command(root)}'
    try:
        text = login_text(root)
    except ValueError as e:
        return str(e)
    return "\n".join(
        [
            f"Writes {f}:",
            text.rstrip(),
            *("Then runs: " + shlex.join(c) for c in login_commands(True)),
        ]
    )


def browse(root: Path | None) -> dict:
    """The Browsing section: settings, the last import and Start at login (the receiver that
    imports in the background)."""
    out = {"settings": browse_settings(), "last_processed": None, "login": login_task()}
    try:
        from keepfold import browse_serve  # noqa: F401
    except ImportError:
        out["available"] = False
        return out
    except Exception:  # noqa: BLE001
        log.exception("browse receiver import failed")
        out["available"] = False
        return out
    out["available"] = True
    if root is None:
        return out
    try:
        from keepfold.browse import build
        from keepfold.vault import Vault

        out["last_processed"] = safe({"t": build.load_state(Vault(root)).get("last_run")}).get("t")
    except OSError, ValueError, VaultError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("browse state read failed")
    if out["login"].get("supported"):
        out["login"]["command"] = login_shown(root)
    return out


# ---- the Status board ---------------------------------------------------------------------


def _go(section: str, label: str) -> dict:
    return {"go": section, "label": label}


def backup_row(root: Path, now: float | None = None) -> dict | None:
    """G12: a nudge (same text as the doctor's) when no backup is newer than 14 days."""
    from keepfold import backup

    age = backup.age_days(root, now)
    if age is not None and age < 14:
        return None
    # the doctor keeps backup.stale()'s English; the row words the same lines through t()
    what = t("never backed up") if age is None else t("last backup {n} days ago", n=age)
    fix = (
        t("Run `keepfold backup`.")
        if backup.encrypted()
        else t("Run `keepfold backup setup` first, then `keepfold backup`.")
    )
    return {
        "id": "backup",
        "label": t("Backup"),
        "state": "warn",
        "value": what,
        "detail": fix,
        "action": None,
    }


def safe_row() -> dict | None:
    """G08: the one row `keepfold app --safe` adds."""
    from keepfold import vault_format

    return (
        {
            "id": "safe",
            "label": t("Safe mode"),
            "state": "warn",
            "value": t("Safe mode is on"),
            "detail": vault_format.SAFE_TEXT,
            "action": None,
        }
        if vault_format.SAFE
        else None
    )


def rows(root: Path | None) -> list[dict]:
    """One row per check: {id, label, state: ok|warn|off, value, detail, action}."""
    v, out = vault(root), []
    if row := safe_row():
        out.append(row)
    if not v["path"]:
        out.append(
            {
                "id": "vault",
                "label": t("Notes folder"),
                "state": "off",
                "value": t("not set"),
                "detail": t("Keepfold keeps your notes in a folder you choose."),
                "action": _go("setup", t("Set up")),
            }
        )
    else:
        hot = v["ok"] and v["temp"]
        out.append(
            {
                "id": "vault",
                "label": t("Notes folder"),
                "state": "ok" if v["ok"] and not hot else "warn",
                "value": v["path"],
                "count": v["notes"],
                "detail": (
                    t(TEMP_VAULT)
                    if hot
                    else t("Last indexed {when}.", when=v["last_index"] or t("not yet"))
                    if v["ok"]
                    else t("This folder is not a Keepfold notes folder yet.")
                ),
                "action": _go("vault", t("Change folder"))
                if hot
                else None
                if v["ok"]
                else _go("setup", t("Set up")),
            }
        )
    if v["ok"] and (row := archive_row(root)):
        out.append(row)
    if v["ok"] and (row := backup_row(root)):
        out.append(row)
    out.append(git_row())
    e = embedding(root if v["ok"] else None)
    building = (
        " " + t("{name} is building its index.", name=t(SEARCH_NAMES[e["pending"]]))
        if e["pending"]
        else ""
    )
    out.append(
        {
            "id": "embed",
            "label": t("Search model"),
            "state": "ok" if e["downloaded"] else "off",
            "value": t("downloaded, {name} in use", name=t(SEARCH_NAMES[e["active"]]))
            if e["downloaded"]
            else t("not downloaded"),
            "detail": (
                t("Finds notes by meaning, not just matching words.")
                if e["downloaded"]
                else t("Without it, search matches words only.")
            )
            + building,
            "action": None if e["downloaded"] else _go("setup", t("Download")),
        }
    )
    from keepfold import clients
    from keepfold.app import targets

    # with a vault, the same describe(entry) (and cache key) as the server's /api/status uses,
    # so `stale` (an entry naming another vault folder) costs nothing extra there
    entry = clients.server_entry(clients.mcp_command(), root) if v["ok"] else None
    ts = kept(
        ("targets", json.dumps(entry, sort_keys=True) if entry else None),
        lambda: targets.describe(entry),
    )
    on = [x["label"] for x in ts if x["connected"]]
    out.append(
        {
            "id": "apps",
            "label": t("AI apps"),
            "state": "ok" if on else "off",
            "value": ", ".join(on) or t("none connected"),
            "detail": t("They read and record through Keepfold.")
            if on
            else t("Without one, nothing reads or records anything."),
            "action": _go("connect", t("Open") if on else t("Connect")),
        }
    )
    if any(x["connected"] and x.get("stale") for x in ts):
        out[-1].update(
            state="warn",
            detail=t(
                "An AI app still uses your old notes folder. Open Connect AI apps and click Apply."
            ),
            action=_go("connect", t("Open")),
        )
    if stale := targets.ClaudeDesktop().other_copy():  # uncached: Apply fixes it at once
        out[-1].update(
            state="warn",
            value=t("Claude Desktop runs a different copy of Keepfold"),
            detail=t(
                "{files} starts another keepfold than the "
                "installed app, so its updates do not reach Claude Desktop. "
                "Apply under Connect points it at the installed one (backup "
                "beside the file); then quit Claude Desktop from the tray and "
                "open it again.",
                files="; ".join(map(str, stale)),
            ),
            action=_go("connect", t("Fix")),
        )
    if row := claude_code_row():
        out.append(row)
    out.append(llm_row())
    b = browse(root if v["ok"] else None)
    out.append(history_row(root if v["ok"] else None, b))
    if (m := moved_row(root))["value"] != "nothing to move":  # only for people who had Cortex
        out.append(m)
    from keepfold.app import desktop

    if desktop.load_state().get("notify_denied") is True:  # a Mac said no at its first ask
        out.append(
            {
                "id": "notify",
                "label": t("Notifications"),
                "state": "warn",
                "value": t("off in System Settings"),
                "action": None,
                "detail": t(
                    "Keepfold's reminders and update notices don't pop up. Turn them "
                    "on in System Settings, Notifications, Keepfold."
                ),
            }
        )
    if v["ok"] and (row := prompt_row(root)):
        out.append(row)
    if v["ok"] and (row := capture_row(root)):
        out.append(row)
    if v["ok"]:
        out += sync_rows(root)
    return out + pass_rows(root if v["ok"] else None)


ON_TIME = 0.8  # the share of prompt hook outcomes on time below which the row warns


def prompt_row(root: Path) -> dict | None:
    """D12 B2: the prompt hook's last outcomes (app.brain.outcomes: the app's ring, else the
    vault's file) as how many were on time and the p95; none while app.warm_hook is off or
    nothing has run. A refused one (another vault) is not counted."""
    from keepfold import flags
    from keepfold.app import brain

    if not flags.warm_hook():
        return None
    rows = [r for r in brain.outcomes(root) if r["c"] != "vault"]
    if not rows:
        return None
    on = sum(r["c"] in ("warm", "cold") for r in rows)
    ms = sorted(r["ms"] for r in rows)
    p95 = ms[max(0, -(-len(ms) * 95 // 100) - 1)]  # nearest rank
    ok = on >= ON_TIME * len(rows)
    return {
        "id": "prompt",
        "label": t("Prompt context"),
        "state": "ok" if ok else "warn",
        "value": t(
            "{on} of the last {total} on time (p95 {p95} s)",
            on=on,
            total=len(rows),
            p95=f"{p95 / 1000:.2f}",
        ),
        "detail": None if ok else t("Some AI apps got your context late; Keepfold keeps trying."),
        "action": None,
    }


def _count(what: str, fn):
    """One capture-health count; None when its source is missing or broken (never the board)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        log.warning("capture health: %s unreadable", what)
        return None


def capture_row(root: Path) -> dict | None:
    """PLAN 2.0 i: counts only, each a fold over its own source (nothing stored, no text): chats
    read and the backlog (the night ledger's extract pass), lines learned and retired (change
    events), lines served this week (X-ray rows), the last chat archive pass when over an hour
    ago (night.health) and the prompt hook ring's warm, cold and lost outcomes. An unreadable
    source leaves its part out; None while there is nothing to count."""
    from keepfold import prime_hook, xray
    from keepfold.events import EventLog
    from keepfold.night import extract, health, ledger
    from keepfold.review import _guess, _payload, _voided
    from keepfold.vault import Vault

    vault, state = Vault(root), "ok"

    def ledger_counts():
        if not (root / ledger.PATH).is_file():
            return 0, 0
        led = ledger.Ledger(vault)
        try:
            rows = led.items(extract.PASS)
        finally:
            led.close()
        done = {r["item"] for r in rows if r["state"] == "done"}
        settled = done | {r["item"] for r in rows if r["state"] in ("skip", "owner")}
        chats = [p.stem for p in vault.note_paths("resource") if p.stem.startswith("chat-")]
        return len(done), sum(ledger.key(c) not in settled for c in chats)

    def learned_retired():
        events = list(EventLog(vault).iter_events())
        gone = _voided(events)
        cs = [
            c
            for e in events
            if e.get("kind") == "change"
            and e.get("id") not in gone
            and isinstance(c := _payload(e).get("change"), dict)
        ]
        return sum(_guess(c) for c in cs), sum(c.get("op") == "retire" for c in cs)

    def served():
        week = (datetime.now(UTC) - timedelta(days=7)).strftime(xray.TS)
        return len(
            {
                i
                for r in xray.rows(vault)
                if str(r.get("ts")) >= week and isinstance(r.get("served"), dict)
                for ids in r["served"].values()
                if isinstance(ids, list)
                for i in ids
                if isinstance(i, str) and xray._CLAIM.fullmatch(i)
            }
        )

    def archived():
        return next(p["last_ok"] for p in health.view(root)["passes"] if p["name"] == "chat_import")

    led, lr = _count("ledger", ledger_counts), _count("events", learned_retired)
    sv = _count("x-ray", served)
    counts = (led and led[0], lr and lr[0], sv, lr and lr[1], led and led[1])
    nums = [
        text
        for n, text in zip(
            counts,
            (
                tn(counts[0] or 0, "{n} chat read", "{n} chats read"),
                tn(counts[1] or 0, "{n} line learned", "{n} lines learned"),
                tn(counts[2] or 0, "{n} line served this week", "{n} lines served this week"),
                tn(counts[3] or 0, "{n} line retired", "{n} lines retired"),
                tn(counts[4] or 0, "{n} chat waiting", "{n} chats waiting"),
            ),
            strict=True,
        )
        if n is not None
    ]
    parts = list(nums)
    if ring := _count("hook ring", lambda: [r["c"] for r in prime_hook.ring(root)]):
        parts.append(
            t(
                "prompt hook {warm} warm, {cold} cold, {lost} lost",
                warm=ring.count("warm"),
                cold=ring.count("cold"),
                lost=ring.count("lost"),
            )
        )
    if (last := _count("archiver", archived)) and time.time() - last > 3600:
        parts.append(t("last chat archive {h} h ago", h=f"{(time.time() - last) // 3600:.0f}"))
        state = "warn"
    if not (ring or any(n for n in counts if n is not None)):
        return None
    return {
        "id": "capture",
        "label": t("Capture health"),
        "state": state,
        "action": None,
        "value": "; ".join(parts),
        "detail": t("What Keepfold read, learned and served; counts only."),
    }


def sync_rows(root: Path) -> list[dict]:
    """D15 §3.3: a "Sync" row when the vault folder sits in a sync service or holds online-only
    placeholders (Windows), an "Unreadable files" row when pages or event files cannot be read;
    counts only, never a file name. Kept for KEEP_S: the unreadable count reads every file."""
    from keepfold import sync_copies as sc

    def probe():
        return sc.sync_service(root), sc.offline(root), sc.unreadable(root)

    try:
        svc, off, bad = kept(("sync", str(root)), probe)
    except Exception:  # noqa: BLE001  (a Status row must never cost the board)
        log.exception("sync check failed")
        return []
    out = []
    if svc or off:
        where = svc or t("cloud sync")
        value = (
            t(
                "{where}, {files}",
                where=where,
                files=tn(off, "{n} online-only file", "{n} online-only files"),
            )
            if off
            else where
        )
        out.append(
            {
                "id": "sync",
                "label": t("Sync"),
                "state": "warn",
                "action": _go("vault", t("Change folder")),
                "value": value,
                "detail": (
                    t(
                        "Right-click your notes folder in File Explorer and choose Always keep "
                        "on this device: Keepfold reads a page or event only once the sync app "
                        "has downloaded it."
                    )
                    + " "
                    if off
                    else ""
                )
                + (
                    t(
                        "Your notes folder is in {svc}. Keepfold works best outside synced "
                        "folders.",
                        svc=svc,
                    )
                    if svc
                    else ""
                ),
            }
        )
    if bad:
        out.append(
            {
                "id": "unreadable",
                "label": t("Unreadable files"),
                "state": "warn",
                "action": None,
                "count": bad,
                "value": str(bad),
                "detail": t(
                    "Pages or event files Keepfold could not read (broken "
                    "encoding or a read error)."
                ),
            }
        )
    return out


def pass_rows(root: Path | None) -> list[dict]:
    """PLAN 5.7: a row per failing background step (night.health): its error's type name from
    the first failure, warn at 3 in a row, bad after a day; nothing while every step is fine."""
    from keepfold.night import health

    try:
        ps = health.view(root)["passes"]
    except Exception:  # noqa: BLE001  (a Status row must never cost the board)
        log.exception("pass health read failed")
        return []
    out = []
    for p in ps:
        if not p["fails"]:
            continue
        n, since = p["fails"], ""
        if n > 1 and p["first_fail"] is not None:
            d = datetime.fromtimestamp(p["first_fail"])
            since = t("{day} {month} {time}", day=d.day, month=f"{d:%b}", time=f"{d:%H:%M}")
        value = (
            t("failed {n} times since {since} ({error})", n=n, since=since, error=p["last_error"])
            if since
            else t("failed {n} times ({error})", n=n, error=p["last_error"])
            if n > 1
            else t("failed ({error})", error=p["last_error"])
        )
        out.append(
            {
                "id": f"pass-{p['name']}",
                "label": p["label"],
                "state": p["state"],
                "value": value,
                "detail": t(
                    "Failing for more than a day. Keepfold keeps trying; if it goes "
                    "on, report it with Copy details."
                )
                if p["state"] == "bad"
                else t("Keepfold tries again on its next pass."),
                "action": None,
                **({"word": t("Retrying")} if p["state"] == "ok" else {}),
            }
        )
    return out


def moved_row(root: Path | None) -> dict:
    """R3: the move from Cortex (keepfold.migrate.status): done, nothing to move, not moved yet
    (an old Cortex holds files) or both folders exist (which one is used)."""
    from keepfold import migrate

    state, value, detail = migrate.status(root)
    return {
        "id": "moved",
        "label": t("Moved from Cortex"),
        "state": state,
        "value": value,
        "detail": detail
        or (
            t("Your Cortex settings and notes folder now use the Keepfold names.")
            if value == "done"
            else t("No Cortex folders here.")
        ),
        "action": None,
    }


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
    have = kept(("keepfold_version", other), lambda: keepfold_version(other))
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


def archive_row(root: Path) -> dict | None:
    """R3-10: after the automatic chat archive move, one line: what moved and how to undo it
    (chat_archive.last_move, from the marker the move writes); None before or after an undo."""
    from keepfold import chat_archive
    from keepfold.vault import Vault

    m = chat_archive.last_move(Vault(root))
    if m is None:
        return None
    n = m["count"]
    return {
        "id": "archive",
        "label": t("Chat archive"),
        "state": "ok",
        "action": None,
        "value": tn(
            n,
            "{n} chat page moved to {folder} on {day}",
            "{n} chat pages moved to {folder} on {day}",
            folder=m["folder"],
            day=m["day"],
        ),
        "detail": t(
            "Out of git, still searchable. To undo: run `{undo}` in a terminal.", undo=m["undo"]
        ),
    }


def git_row() -> dict:
    """Git keeps the vault's history (undo). Missing: the same Install Git as Setup's."""
    from keepfold import session
    from keepfold.app import wizard

    row = {"id": "git", "label": t("Git"), "action": None}
    if not session.git_choice()[0]:
        return {
            **row,
            "state": "off",
            "value": t("off in settings"),
            "detail": t(
                "Your choice: Keepfold keeps no history of your notes folder, so undo is off."
            ),
            "action": _go("vault", t("Open")),
        }
    if session.git_exe():
        return {
            **row,
            "state": "ok",
            "value": t("installed"),
            "detail": t("Keeps your notes folder's history, so undo works."),
        }
    plan = wizard.git_plan()
    return {
        **row,
        "state": "off",
        "value": t("not installed"),
        "detail": t(
            "Without git, Keepfold keeps no history of your notes folder, so undo "
            "does nothing. Free."
        ),
        "install": {
            "label": t(
                "Install Git ({size}, via {source})", size=t(plan["size"]), source=plan["source"]
            ),
            "license": plan["license"],
        }
        if plan["run"]
        else None,
        "page": None if plan["run"] else plan["page"],
    }


def llm_row() -> dict:
    """The configured runner by name, "ok" only when that runner holds the chosen model
    (runner auto: whichever does)."""
    from keepfold import localllm

    m = llm(quick=True)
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
                    for r in kept(("lms_models", m["lms"]), lms_models)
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


# ---- "Something not working?": the text a user pastes into a bug report ---------------------

_REDACT = (
    (re.compile(r"(?i)\b[a-z]:[\\/][^\s'\"<>|]*"), "<path>"),  # a drive path
    (re.compile(r"(?<![\w.])/(?:Users|home|root|var|tmp|opt|etc)/[^\s'\"<>|]*"), "<path>"),
    (
        re.compile(
            r"(?i)([?&](?:token|key|api_?key|access_token|auth|secret|password)=)"
            r"[^\s&'\"]*"
        ),
        r"\1<redacted>",
    ),
    (re.compile(r"\b(?:sk|pk|ghp|gho|ghs|xox[bap])[-_][A-Za-z0-9_-]{8,}"), "<key>"),
)


def redact(text, root: Path | str | None = None) -> str:
    """`text` with the vault path, the home folder and any other path as `<path>`, the user name
    as `<user>`, a URL's token= value and an API key removed."""
    import getpass

    s = str(text)
    for p in sorted({str(x) for x in (root, Path.home()) if x}, key=len, reverse=True):
        s = s.replace(p, "<path>").replace(p.replace("\\", "/"), "<path>")
    for rx, sub in _REDACT:
        s = rx.sub(sub, s)
    names = {Path.home().name}
    with contextlib.suppress(Exception):
        names.add(getpass.getuser())
    for n in names:
        if n:
            s = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])", "<user>", s)
    return s


def report(root: Path | None) -> str:
    """The plain-text block for a bug report: versions, each Status row's name and state, which
    optional parts are on. No value, path, note or model name; every line passes `redact`.
    (Status shows no last-error line, so none is included.)"""
    import platform

    from keepfold import doctor, update

    rs = rows(root)
    by = {r["id"]: r for r in rs}
    state = {"ok": "Ready", "off": "Off"}
    llm, embed, hist = by.get("llm", {}), by.get("embed", {}), by.get("history", {})
    runner = (llm.get("value") or "").split(",")[0].strip()
    lines = [
        f"Keepfold {update.current()} ({'KeepfoldSetup.exe' if doctor.installer() else 'uv'})",
        f"{platform.system()} {platform.release()} (build {platform.version()}), "
        f"Python {platform.python_version()}",
        "",
        "Status:",
    ]
    lines += [
        f"- {r['label']}: {r.get('word') or state.get(r['state'], 'Needs attention')}" for r in rs
    ]
    lines += [
        "",
        "Optional parts:",
        f"- Search model: {'on' if embed.get('state') == 'ok' else 'off'}",
        f"- Local model: {(runner or 'on') if llm.get('state', 'off') != 'off' else 'off'}",
        f"- Browsing import: {'yes' if hist.get('state', 'off') != 'off' else 'no'}",
    ]
    return redact("\n".join(lines), root)
