"""Checks of this computer and its setup: Python and FTS5, cloud-synced folders, clock skew,
disk encryption, a business vault's package, the search model, the PATH entry, the local
model and the GPU."""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from keepfold.vault import VaultError

__all__ = (
    "connects",
    "check_python",
    "check_onedrive",
    "_newest_event",
    "check_clock",
    "is_business",
    "check_fde",
    "check_business",
    "MODEL_READY",
    "search_model_ready",
    "installer",
    "app_place",
    "app_hint",
    "check_search_model",
    "check_on_path",
    "check_local_model",
    "check_gpu",
    "LOW_DISK",
    "check_disk_space",
)


def connects() -> list[str]:
    """The "Where Keepfold connects" section: a heading, then one line per destination off this
    PC (keepfold.egress)."""
    from keepfold import egress

    return ["Where Keepfold connects:", *(f"  {s}" for s in egress.summary())]


def check_python() -> tuple[str, str, str, str]:
    """FAIL unless this is Python 3.14 or newer and its sqlite has FTS5 (the search index)."""
    name = "Python and FTS5"
    ver = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 14):  # noqa: UP036 (the check is the point)
        return "FAIL", name, f"Python {ver}", "Run keepfold through `uv run` (Python 3.14+)."
    try:
        sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.Error as e:
        return "FAIL", name, f"sqlite3 has no FTS5: {e}", "Use the uv-managed Python 3.14."
    return "PASS", name, f"Python {ver}, sqlite {sqlite3.sqlite_version} with FTS5", ""


def check_onedrive(root: Path) -> tuple[str, str, str, str]:
    """WARN when the vault sits in a synced folder (sync_copies.sync_service: OneDrive,
    Dropbox, Google Drive, iCloud, Syncthing and others) or holds online-only placeholders:
    sync breaks the lock, silently copies private pages off the machine, and a page or event
    not downloaded cannot be read. Placeholders are checked on Windows only; elsewhere the
    detail says "not checked"."""
    from keepfold import sync_copies

    name = "Vault outside cloud sync"
    root = Path(root).resolve()
    synced = sync_copies.sync_service(root)
    off = sync_copies.offline(root)
    if off:
        return (
            "WARN",
            name,
            f"{root}: online-only pages or event files: {off}",
            "Right-click the vault folder in File Explorer and choose Always keep on this "
            "device: Keepfold reads a page or event only once the sync app has downloaded "
            "it" + (f". Better, move the vault out of {synced}." if synced else "."),
        )
    if synced:
        return (
            "WARN",
            name,
            f"{root} is inside {synced}",
            f"Move the vault out of {synced}; sync can break the lock and atomic writes, "
            "and silently copies private pages and voice samples to the cloud. For a "
            "phone and laptop, see the recipe in docs/GUIDE.md.",
        )
    return (
        "PASS",
        name,
        str(root) if off is not None else f"{root} (online-only files: not checked on this system)",
        "",
    )


def _newest_event(root: Path) -> dict | None:
    """The event with the newest `ts`, read from the tail of each log file in the newest month
    folder (a future-dated event sits in a future month folder). shortcut: 64 KB tails, so a
    newest line longer than that is skipped; fine for a warning."""
    months = sorted(p for y in (Path(root) / "events").glob("*") for p in y.glob("*") if p.is_dir())
    best = None
    for f in months[-1].glob("*.jsonl") if months else ():
        with f.open("rb") as fh:
            size = f.stat().st_size
            fh.seek(max(0, size - 65536))
            lines = fh.read().splitlines()
        for line in lines[1:] if size > 65536 else lines:  # the first of a tail may be cut
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(e, dict)
                and isinstance(e.get("ts"), str)
                and (best is None or e["ts"] > best["ts"])
            ):
                best = e
    return best


def check_clock(root: Path, now=None) -> tuple[str, str, str, str]:
    """The newest event's stamp against this clock: WARN over 5 minutes ahead, FAIL over an hour
    (the limit `eventclock.FUTURE_LIMIT`; a log dated further ahead is ignored for new stamps, and
    the log is append-only, so such an event is cancelled with `keepfold void`)."""
    from datetime import UTC, datetime, timedelta

    from keepfold import eventclock

    name, now = "Clock skew", now or datetime.now(UTC)
    e = _newest_event(root)
    if e is None:
        return "PASS", name, "no events yet", ""
    try:
        ts = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return "PASS", name, "newest event has no readable time", ""
    fix = (
        'Fix the computer\'s clock, then run `keepfold void <id> --reason "clock was wrong"` '
        "for each future event."
    )
    if ts > now + eventclock.FUTURE_LIMIT:
        return "FAIL", name, f"event {e.get('id')} is dated {e['ts']}, in the future", fix
    if ts > now + timedelta(minutes=5):
        return "WARN", name, f"event {e.get('id')} is dated {e['ts']}, ahead of this clock", fix
    return "PASS", name, "the newest event is not in the future", ""


# ---- full-disk encryption, and a business vault with no business package -----------


def is_business(root: Path) -> bool:
    """Is `root` a Keepfold Business vault (a team space)? shortcut: reads the marker directly
    until seams.py (C1) lands; then call seams.business_mode."""
    return (Path(root) / ".keepfold" / "business.json").is_file()


def check_fde(
    path: Path,
    what: str,
    *,
    strict: bool = False,
    runner=None,
    system: str | None = None,
    status=None,
) -> tuple[str, str, str, str]:
    """Is the disk under `path` encrypted (BitLocker, FileVault, LUKS/dm-crypt, ZFS)? PASS when on;
    otherwise WARN (FAIL when `strict`: a business vault, which the team server refuses to run
    from). Unknown (a probe that cannot tell) counts as off. `what` names the folder."""
    from keepfold import fde

    name = f"Disk encryption ({what})"
    s = status or fde.status(path, **({"runner": runner} if runner else {}), system=system)
    if s.on:
        return "PASS", name, f"{s.method}: {s.detail}", ""
    return (
        "FAIL" if strict else "WARN",
        name,
        f"{s.state}: {s.detail}. Anyone holding a lost or retired disk could read it",
        fde.how_to(system),
    )


def check_business(
    root: Path, *, runner=None, system: str | None = None
) -> list[tuple[str, str, str, str]]:
    """The rows for `keepfold doctor`: disk encryption for the vault and for the backup folder
    (when one can be named), and, for a business vault, whether the business package that
    enforces its permissions is installed."""
    from importlib.metadata import entry_points

    from keepfold import backup

    root = Path(root).resolve()
    strict = is_business(root)
    if not strict:  # a personal vault: one row, none when the probe cannot tell (no noise)
        from keepfold import fde

        s = fde.status(root, **({"runner": runner} if runner else {}), system=system)
        return [] if s.state == "unknown" else [check_fde(root, "vault", status=s, system=system)]
    rows = [check_fde(root, "vault", strict=strict, runner=runner, system=system)]
    # backup.folder is inside the vault: the backup rows say so
    with contextlib.suppress(VaultError):
        rows.append(
            check_fde(backup.folder(root), "backups", strict=strict, runner=runner, system=system)
        )
    if strict:
        name = "Keepfold Teams package"
        found = entry_points(group="keepfold.business", name="filter")
        loads = False
        for ep in found:
            try:
                ep.load()
                loads = True
            except Exception:  # any failure to load means no enforcement
                pass
        rows.append(
            ("PASS", name, "keepfold-business is installed", "")
            if loads
            else (
                "FAIL",
                name,
                f"{root} is a Keepfold Teams vault with no Keepfold Teams package: "
                "nothing in it can be read",
                "Install keepfold-business, or release the vault with "
                "`keepfold vault release <path>`",
            )
        )
    return rows


MODEL_READY = ".complete"  # `keepfold model download` writes it into models_dir() when it is done


def search_model_ready(preset: str | None = None, root: Path | None = None) -> bool:
    """The search model of `preset` (None: the one search uses for the vault at `root`, the
    config's when None, `semantic.active`) is whole: its download finished
    (`semantic.downloaded`). The fast preset's older downloads have no marker; they count when
    no file of it is left half-written (Hugging Face's `*.incomplete`)."""
    from keepfold import semantic

    return semantic.downloaded(preset or semantic.active(root))


def installer() -> bool:
    """Keepfold runs from a KeepfoldSetup.exe install (no terminal commands for its user)."""
    from keepfold import update  # update imports cli, which imports this module

    return update.mode() == "installer"


def app_place() -> str | None:
    """Where this user opens the app from, worded as server.reopen() words it: the Start menu
    for an installer install, Applications or the app menu for the Mac or Linux app; None for
    a terminal install."""
    from keepfold import update

    m = update.mode()
    if m == "installer":
        return "the Start menu"
    if m == "app":
        return "Applications or Launchpad" if sys.platform == "darwin" else "the app menu"
    return None


def app_hint() -> str:
    """How this user opens the app: from where app_place() says, else the command."""
    return f"open Keepfold from {p}" if (p := app_place()) else "run `keepfold app`"


def check_search_model() -> tuple[str, str, str, str]:
    """WARN while the search model is not downloaded (recall then uses keywords only)."""
    from keepfold import semantic

    d = semantic.models_dir()
    if semantic.changed(semantic.chosen()):
        return "WARN", "Search model", semantic.CHANGED, "Run `keepfold model download`."
    if search_model_ready():
        return "PASS", "Search model", str(d), ""
    return (
        "WARN",
        "Search model",
        "not downloaded: recall uses keywords only and a history "
        "import files every page under Other",
        "In the Keepfold app (Start menu), Setup → Search model → Use this model."
        if installer()
        else f"Open Keepfold from {p}, then Setup → Search model → Use this model."
        if (p := app_place())
        else "Run `keepfold model download` (about 65 MB, once) or use `keepfold app` → Setup.",
    )


def check_on_path() -> tuple[str, str, str, str]:
    """The Claude Code plugin's server and hooks run `keepfold` by name; hooks fail silently."""
    if found := shutil.which("keepfold"):
        return "PASS", "`keepfold` on PATH", found, ""
    return (
        "WARN",
        "`keepfold` on PATH",
        "not found: the Claude Code plugin's server and hooks cannot start it",
        "Sign out of Windows and in again (setup added Keepfold to your PATH), or run "
        "KeepfoldSetup.exe again."
        if installer()
        else "Run `uv tool update-shell`, then open a new terminal.",
    )


def check_local_model() -> tuple[str, str, str, str]:
    """The local model: off, or whether a runner answers with the configured model."""
    from keepfold import localllm
    from keepfold.taint import config

    name = "Local model"
    conf = config()
    if not localllm.enabled(conf):
        return "PASS", name, "off", ""
    got = localllm.status(conf)  # read-only, like `keepfold llm status`
    if got["error"]:  # a non-loopback url or a cloud model
        return "WARN", name, got["error"], "Fix `localllm` in ~/.keepfold/config.yaml."
    if (runner := got["runner"]) is None:
        return (
            "WARN",
            name,
            "on, but not running: no local runner answers with the configured model",
            "Run `keepfold llm start` (or `keepfold app` → Setup → Start).",
        )
    return "PASS", name, runner.describe(), ""


def check_gpu() -> tuple[str, str, str, str]:
    """The NVIDIA GPU and the optional GPU pack, a state; WARN only when the pack is
    installed but cannot run (driver below 580, no nvidia-smi, or the last run fell back)."""
    from keepfold.gpu import detect

    got, name = detect.state(), "GPU"
    if got["name"] is None:
        text = detect.NONE
    else:
        short = got["name"].removeprefix("NVIDIA GeForce ").removeprefix("NVIDIA ")
        text = (
            f"{short}, driver {got['driver']}, {round(got['vram_mb'] / 1024)} GB "
            f"({round(got['free_mb'] / 1024)} GB free)"
        )
    if got["pack"] is None:
        if got["name"] is None:
            return "PASS", name, "none found (not needed; Keepfold runs on the CPU)", ""
        if not got["usable"]:  # the pack refuses this driver, so name no command it refuses
            return (
                "PASS",
                name,
                f"{text}; Keepfold embeds on the CPU (the optional GPU "
                f"speed-up needs driver {detect.MIN_DRIVER} or newer)",
                "",
            )
        return (
            "PASS",
            name,
            f"{text}; Keepfold embeds on the CPU; `keepfold model download "
            "--gpu` adds the optional GPU speed-up",
            "",
        )
    if not got["usable"]:
        return (
            "WARN",
            name,
            f"{text}; GPU pack installed, but {got['why']}, so Keepfold embeds on the CPU",
            "Update the NVIDIA driver to 580 or newer.",
        )
    if why := detect.last_failure():
        return (
            "WARN",
            name,
            f"{text}; GPU pack installed, but the last run fell back to the CPU ({why})",
            "Run `keepfold doctor --report` to share it.",
        )
    return "PASS", name, text + "; GPU pack installed", ""


LOW_DISK = 1_000_000_000  # bytes: under this a write may fail half-way


def check_disk_space(root: Path) -> tuple[str, str, str, str]:
    """WARN when the drive holding the vault has under 1 GB free."""
    name = "Free disk space"
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return "WARN", name, "could not read the free space of the notes drive", ""
    text = f"{free / 1e9:.1f} GB free on the notes drive"
    if free < LOW_DISK:
        return "WARN", name, text, "Free up space: a full disk stops Keepfold saving notes."
    return "PASS", name, text, ""
