"""The vault format migrations: ordered steps that bring a vault to this code's format,
each idempotent, additive (no page or event is rewritten or deleted) and restartable, with the
run's journal in the stamp's `applied` list (`vault_format.STAMP`).

`ensure(vault)` backs the vault up first (reason `migrate`), then, under the vault lock and
marked `migrating` in the stamp (other threads and processes see `upgrading`), runs each step
not in `applied`, adding its id to the stamp after each, so a killed run resumes at the first
missing one. A step that raises, or whose done() is still false after it ran, stops the run: the
marker keeps the backup's name and the failure by class name only, never its message. Last
come the `format` event and the stamp without its marker, then the commit `keepfold: format 1`.

Triggers: the owner's MCP server (`mcp_server._stamp`, a thread after the first message), the
CLI in the foreground (`cli._vault`, `keepfold init`) and `keepfold migrate`; never the hooks.
The automatic ones do nothing in a source checkout (`keepfold.migrate.source_checkout`).
`KEEPFOLD_MIGRATE_CRASH_AFTER=k` ends the process (exit 86) right after step k (its place in
STEPS, from 1) is journaled, or with 0 right after the backup, for the crash matrix."""

from __future__ import annotations

import copy
import logging
import os
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from keepfold import vault_format
from keepfold.vault import Vault, VaultError, _born

log = logging.getLogger(__name__)
Say = Callable[[str], None]
CRASH_ENV = "KEEPFOLD_MIGRATE_CRASH_AFTER"
STALE_TMP_S = 3600  # Vault.sweep_tmp's default age
DASHBOARD = ".keepfold/dashboard.html"  # dashboard.retire_old's file
BASELINE_STEP = "0006-baselines"


@dataclass(frozen=True)
class Step:
    id: str  # NNNN-slug: never renumbered, reused or removed in 1.x
    title: str  # one line shown while it runs
    done: Callable[[Vault], bool]  # nothing left to do; cheap, writes nothing
    run: Callable[[Vault, Say], None]  # idempotent; writes only through this Vault


class NotDone(Exception):
    """A step ran and its done() is still false (a browse file it could not read in, a git
    config that would not take): the run stops there and the next one tries again."""


# ---- 0001: the .gitignore lines `keepfold init` writes --------------------------------------


def _ignore_lines(v: Vault) -> tuple[bool, list[str]]:
    """(browse/private kept in git, the lines this vault's .gitignore needs)."""
    from keepfold.cli import (
        CHAT_ARCHIVE_IGNORE,
        FORMAT_KEEP,
        PRIVATE_BROWSE_IGNORE,
        TMP_IGNORE,
        WORKSPACE_IGNORE,
    )
    from keepfold.session import git_choice
    from keepfold.vault_scaffold import ROOM_CHAT_IGNORE

    kept = git_choice()[1]
    rooms = vault_format.layout(v.root) == vault_format.ROOMS_LAYOUT
    return kept, [
        FORMAT_KEEP,
        WORKSPACE_IGNORE,
        *(() if kept else (PRIVATE_BROWSE_IGNORE,)),
        CHAT_ARCHIVE_IGNORE,
        *((ROOM_CHAT_IGNORE,) if rooms else ()),
        TMP_IGNORE,
    ]


def _gitignore_done(v: Vault) -> bool:
    p = v.root / ".gitignore"
    have = set(p.read_bytes().decode("utf-8").splitlines()) if p.is_file() else set()
    return set(_ignore_lines(v)[1]) <= have


def _gitignore(v: Vault, say: Say) -> None:
    from keepfold.cli import GITIGNORE

    kept, lines = _ignore_lines(v)

    def add(text: str) -> str:
        for line in lines:  # appended, as init does: after `.keepfold/*`, so `!` lines win
            if line not in text.splitlines():
                text += ("" if text.endswith("\n") or not text else "\n") + line + "\n"
        return text

    p = v.root / ".gitignore"
    if p.is_file():
        v.update_text(p, add)
    else:
        v.write_text(p, add(GITIGNORE))
    if kept:  # the owner keeps private browsing in git: init's choice, kept
        from keepfold.browse.forget import drop_private_ignore

        drop_private_ignore(v)


# ---- 0002: a crash's leftover temp files ----------------------------------------------------


def _no_stale_tmp(v: Vault) -> bool:
    """No temp file older than an hour where Vault.sweep_tmp looks."""
    return v.tmp_left(STALE_TMP_S) == 0


# ---- 0003, 0005: the one-offs the app ran at start ------------------------------------------


def _legacy_done(v: Vault) -> bool:
    if not (v.root / ".keepfold" / "browse").is_dir():
        return True  # no browsing ever: skip loading the store's numpy
    from keepfold.browse import legacy

    return not legacy.pending(v)


def _legacy(v: Vault, say: Say) -> None:
    from keepfold.browse import legacy

    legacy.migrate(v)


def _dashboard(v: Vault, say: Say) -> None:
    from keepfold import dashboard

    dashboard.retire_old(v)


# ---- 0006: the guard's baseline, taken once here instead of lazily --------------------------


def _logged_baseline(v: Vault) -> dict | None:
    from keepfold import review
    from keepfold.events import EventLog

    return review.logged_baseline(EventLog(v).iter_events("cli"))


def _baselines_done(v: Vault) -> bool:
    from keepfold import review

    return (v.root / review.GUARD_FILE).is_file() and _logged_baseline(v) is not None


def _baselines(v: Vault, say: Say) -> None:
    """The guard file (review.record_baseline: the guarded lines present now, unless an older
    Keepfold took it already) and its copy in the log, a `change` event the guard falls back
    on when the file is gone."""
    from keepfold import review
    from keepfold.events import EventLog

    review.record_baseline(v)
    if _logged_baseline(v) is None and (lines := review._baseline(v)) is not None:
        EventLog(v).append(
            session="cli",
            kind="change",
            source="tutor",
            fields={"payload": {"note": "guard_baseline", "lines": lines}},
        )


# ---- 0007: git syncs its objects and refs ---------------------------------------------------


def _fsync_done(v: Vault) -> bool:
    from keepfold import session

    if not session.git_choice()[0] or not (v.root / ".git").is_dir() or not session.git_exe():
        return True  # git off, no repo or no git: nothing to set
    return bool(session._git(v.root, "config", "core.fsync").stdout.strip())  # any value: theirs


def _fsync(v: Vault, say: Say) -> None:
    from keepfold import session

    session._git(v.root, "config", "core.fsync", "committed")


# 0004 (the cache folder) is cut; its id stays unused
STEPS: tuple[Step, ...] = (
    Step("0001-gitignore", "Adding Keepfold's lines to .gitignore", _gitignore_done, _gitignore),
    Step(
        "0002-sweep-tmp",
        "Removing temp files a crash left",
        _no_stale_tmp,
        lambda v, say: v.sweep_tmp(STALE_TMP_S),
    ),
    Step("0003-browse-legacy", "Reading old browsing files into the store", _legacy_done, _legacy),
    Step(
        "0005-retire-dashboard",
        "Moving the old dashboard to .keepfold/backups",
        lambda v: not (v.root / DASHBOARD).is_file(),
        _dashboard,
    ),
    Step(
        BASELINE_STEP, "Recording the guarded lines on your me/ pages", _baselines_done, _baselines
    ),
    Step("0007-git-fsync", "Making git sync its files to disk", _fsync_done, _fsync),
)


def plan(vault) -> list[Step]:
    """The steps the stamp has not applied yet, in order. `vault`: a Vault or its root folder
    (so `keepfold migrate --dry-run` builds no Vault, which could move a Cortex folder).
    Reads the stamp only; a too-new or unreadable vault plans nothing."""
    pending = set(vault_format.state(getattr(vault, "root", vault)).pending)
    return [s for s in STEPS if s.id in pending]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _crash(k: int) -> None:
    if os.environ.get(CRASH_ENV) == str(k):
        sys.stderr.write(f"CRASHPOINT {CRASH_ENV}={k}\n")
        sys.stderr.flush()
        os._exit(86)


def _backup(vault: Vault, st: vault_format.State) -> str:
    """The zip made before this upgrade: the one a stopped run made (its marker names it and it
    is still there), else a new one. backup.backup stamps an unstamped vault first."""
    from keepfold import backup

    m = st.stamp.get("migrating")
    name = m.get("backup") if isinstance(m, dict) else None
    if (
        isinstance(name, str)
        and Path(name).name == name
        and (backup.folder(vault.root) / name).is_file()
    ):
        return name
    return backup.backup(vault.root, reason="migrate").name


def _stopped(
    vault: Vault, stamp: dict, zip_name: str | None, step: str, e: BaseException, say: Say
) -> None:
    stamp["migrating"] = {
        "backup": zip_name,
        "failed": {"step": step, "error": type(e).__name__, "at": _now()},
    }  # never str(e): it can quote a page
    vault_format.save(vault, stamp)
    log.warning("vault format upgrade stopped at %s: %s", step, type(e).__name__)
    say(
        f"The upgrade stopped at {step} ({type(e).__name__}). Nothing was lost"
        + (f"; a backup was made first ({zip_name})." if zip_name else ".")
        + " Keepfold tries again the next time it opens these notes."
    )


def _run(vault: Vault, zip_name: str | None, failed: BaseException | None, say: Say) -> None:
    """ensure's work under the lock: the marker, each step journaled, the event, the stamp."""
    from keepfold import session

    mark = vault.writes
    if not (vault.root / vault_format.STAMP).exists():
        vault_format.write_stamp(vault)  # the backup failed before it stamped
    st = vault_format.state(vault.root)
    if st.status != "current" or not st.pending and "migrating" not in st.stamp:
        return None  # unreadable since, or another process finished it meanwhile
    stamp = copy.deepcopy(st.stamp)  # never the cached State's own dict
    if not isinstance(stamp.get("applied"), list):
        stamp["applied"] = []
    if failed is not None:
        return _stopped(vault, stamp, None, "backup", failed, say)
    _mark_migrating(vault, stamp, zip_name)
    by = vault_format._version()
    if not _run_steps(vault, stamp, zip_name, by, say):
        return None
    _journal_format(vault, stamp, by)
    stamp.pop("migrating", None)
    stamp["last_migrated_by"], stamp["last_migrated_at"] = by, _now()
    vault_format.save(vault, stamp)  # last: the vault is `current` from here
    session._commit(vault, f"keepfold: format {stamp.get('format')}", vault.wrote_since(mark))
    say("The upgrade is done.")
    return None


def _mark_migrating(vault: Vault, stamp: dict, zip_name: str | None) -> None:
    """The marker a run leaves while it works (pid, host, birth, backup), then crash point 0."""
    pid = os.getpid()
    stamp["migrating"] = {
        "pid": pid,
        "host": socket.gethostname(),
        "born": _born(pid),
        "started": _now(),
        "backup": zip_name,
    }
    vault_format.save(vault, stamp)
    _crash(0)


def _run_steps(vault: Vault, stamp: dict, zip_name: str | None, by: str, say: Say) -> bool:
    """Run each step the stamp has not journaled, journaling it after; False if one stopped."""
    for k, step in enumerate(STEPS, 1):
        if step.id in vault_format.applied_ids(stamp):
            continue
        try:
            if not step.done(vault):
                say(f"  {step.title}")
                step.run(vault, say)
                if not step.done(vault):
                    raise NotDone(step.id)
        except Exception as e:  # noqa: BLE001  (recorded by class; the vault stays as it was)
            _stopped(vault, stamp, zip_name, step.id, e, say)
            return False
        stamp["applied"].append({"id": step.id, "by": by, "at": _now()})
        vault_format.save(vault, stamp)  # the journal: a killed run resumes after this step
        _crash(k)
    return True


def _journal_format(vault: Vault, stamp: dict, by: str) -> None:
    """The `format` event naming the steps this run applied; not written twice after a crash."""
    from keepfold.events import EventLog

    events = EventLog(vault)
    last = next(
        (
            e["payload"]
            for e in reversed(list(events.iter_events("cli")))
            if e.get("kind") == "change"
            and isinstance(e.get("payload"), dict)
            and e["payload"].get("note") == "format"
        ),
        None,
    )
    if last is None or last.get("applied") != stamp["applied"]:  # not twice after a crash
        events.append(
            session="cli",
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "note": "format",
                    "format": stamp.get("format"),
                    "vault_id": stamp.get("vault_id"),
                    "applied": stamp["applied"],
                    "by": by,
                }
            },
        )


def ensure(vault: Vault, *, say: Say = log.info, wait: float = 5.0) -> vault_format.State:
    """Bring `vault` to this code's format (module docstring) and return its state after.
    Touches nothing when it is current, too new, unreadable or another run holds it; a busy
    lock (past `wait` seconds) returns `upgrading`. Never raises for a step's failure."""
    st = vault_format.state(vault.root)
    if st.status in ("too_new", "unreadable", "upgrading", "safe") or (
        st.status == "current" and not st.pending and "migrating" not in st.stamp
    ):
        return st
    say(
        f"Upgrading the notes in {vault.root} to vault format "
        f"{st.vault_format or vault_format.LEGACY_FORMAT}, once "
        "after an update; a backup comes first."
    )
    zip_name, failed = None, None
    try:  # before the lock: backup.backup takes the lock with a Vault of its own
        zip_name = _backup(vault, st)
    except Exception as e:  # noqa: BLE001  (no space, a backup.folder inside the vault, ...)
        failed = e
    try:
        with vault.lock(timeout=wait), vault_format.migrating(vault):
            _run(vault, zip_name, failed, say)
    except VaultError as e:
        if e.code in ("vault_locked", "vault_upgrading"):
            return vault_format.State(
                "upgrading", st.vault_format, vault_format.UPGRADING, st.stamp, st.pending
            )
        log.warning("vault format upgrade stopped: %s (%s)", type(e).__name__, e.code)
    except Exception as e:  # noqa: BLE001  (a stamp write that failed; the next open retries)
        log.warning("vault format upgrade stopped: %s", type(e).__name__)
    return vault_format.state(vault.root)
