"""The Status board: `rows` builds one row per check ({id, label, state, value, detail,
action}) from the facts, adapters and row builders of this package. Read-only."""

from __future__ import annotations

import contextlib
import json
import logging
from datetime import datetime
from pathlib import Path

from keepfold import fde
from keepfold.i18n import t, tn

from . import (
    browsing,
    cache,
    capture_health,
    facts,
    integration_rows,
)
from .row_parts import _go, make_row

log = logging.getLogger(__name__)

__all__ = [
    "TEMP_VAULT",
    "backup_row",
    "disk_row",
    "disk_warning",
    "safe_row",
    "rows",
    "ON_TIME",
    "prompt_row",
    "sync_rows",
    "pass_rows",
    "night_gap_row",
    "moved_row",
    "archive_row",
    "git_row",
    "SEARCH_NAMES",
]


# the search model presets (semantic.PRESETS) as the app names them; t() translates them
SEARCH_NAMES = {"fast": "Fast", "meaning": "Best for meaning"}

TEMP_VAULT = (
    "This notes folder is in a temporary folder. Windows can empty it at any time. "
    "Use Change folder to pick your real notes folder."
)


def backup_row(root: Path, now: float | None = None) -> dict | None:
    """A nudge (same text as the doctor's) when no backup is newer than 14 days."""
    from keepfold import backup

    age = backup.age_days(root, now)
    if age is not None and age < 14:
        return None
    # the doctor keeps backup.stale()'s English; the row words the same lines through t()
    what = t("never backed up") if age is None else t("last backup {n} days ago", n=age)
    fix = (
        t("Run keepfold backup.")
        if backup.encrypted()
        else t("Run keepfold backup setup first, then keepfold backup.")
    )
    # the Vault page has the Back up button; the command stays as the help line
    return make_row(
        "backup",
        t("Backup"),
        "warn",
        what,
        fix,
        action=_go("vault", t("Open Backups"), "backups-row"),
    )


def disk_row(root: Path | None, state: fde.Status | None = None) -> dict:
    """Disk encryption of the notes folder's disk: the doctor's probe (`fde.status`, asked once
    per ten minutes and kept: it runs an OS command). `state` is for tests. Unknown counts as off.
    Raises `cache.Checking` while a first read may not wait for the probe."""
    s = state or cache.kept(("fde", str(root)), lambda: fde.cached(root or Path.home()), slow=True)
    label = t("Disk encryption")
    if s.on:
        return make_row("disk", label, "ok", t("on"), s.method)
    value = t("off") if s.state == "off" else t("not known")
    return make_row("disk", label, "warn", value, fde.warning())


def disk_warning(root: Path | None) -> dict | None:
    """The disk row when the disk is not known to be encrypted, else None: Setup's warning."""
    with contextlib.suppress(cache.Checking):
        if (row := disk_row(root))["state"] != "ok":
            return row
    return None


def safe_row() -> dict | None:
    """The one row `keepfold app --safe` adds."""
    from keepfold import vault_format

    if not vault_format.SAFE:
        return None
    return make_row("safe", t("Safe mode"), "warn", t("Safe mode is on"), vault_format.SAFE_TEXT)


def rows(root: Path | None) -> list[dict]:
    """One row per check: {id, label, state: ok|warn|off, value, detail, action}."""
    v, out = facts.vault(root), []
    if row := safe_row():
        out.append(row)
    out.append(_vault_row(v))
    scope = root if v["ok"] else None  # the checks that read the vault run only on a real one
    if v["ok"]:
        out += [r for r in (archive_row(root), backup_row(root)) if r]
    with contextlib.suppress(cache.Checking):  # no row until its probe has an answer
        out.append(disk_row(scope))
    out.append(git_row())
    out.append(_search_model_row(facts.embedding(scope)))
    out.append(_apps_row(root, v["ok"]))
    with contextlib.suppress(cache.Checking):  # no row until its probe has an answer
        if row := integration_rows.claude_code_row():
            out.append(row)
    out.append(_llm_row_or_checking())
    out.append(integration_rows.history_row(scope, browsing.browse(scope)))
    if (m := moved_row(root))["value"] != "nothing to move":  # only for people who had Cortex
        out.append(m)
    if row := _notify_row():
        out.append(row)
    if v["ok"]:
        out += [r for r in (prompt_row(root), capture_health.capture_row(root)) if r]
        with contextlib.suppress(cache.Checking):
            out += sync_rows(root)
    gap = night_gap_row(scope)
    return out + pass_rows(scope) + ([gap] if gap else [])


def _llm_row_or_checking() -> dict:
    """The Local model row, or "Checking" while its probes (LM Studio's `lms`, Ollama) have no
    kept answer and this read may not wait for them (`cache.peeking`)."""
    try:
        return integration_rows.llm_row()
    except cache.Checking:
        return make_row("llm", t("Local model"), "off", "", "", action=None) | {
            "word": t("Checking")
        }


def _vault_row(v: dict) -> dict:
    """The notes folder: not set, not a Keepfold folder, in a temporary folder, or fine."""
    if not v["path"]:
        return make_row(
            "vault",
            t("Notes folder"),
            "off",
            t("not set"),
            t("Keepfold keeps your notes in a folder you choose."),
            action=_go("setup", t("Set up")),
        )
    hot = v["ok"] and v["temp"]  # in a temporary folder: Windows can empty it at any time
    return {
        "id": "vault",
        "label": t("Notes folder"),
        "state": "ok" if v["ok"] and not hot else "warn",
        "value": v["path"],
        "count": v["notes"],
        "detail": _vault_detail(v, hot),
        "action": _vault_action(v, hot),
    }


def _vault_detail(v: dict, hot: bool) -> str:
    """The line under the notes folder: temporary-folder warning, last index, or not set up."""
    if hot:
        return t(TEMP_VAULT)
    if v["ok"]:
        return " ".join(
            [t("Last indexed {when}.", when=v["last_index"] or t("not yet")), *_coverage_lines(v)]
        )
    return t("This folder is not a Keepfold notes folder yet.")


def _coverage_lines(v: dict) -> list[str]:
    """What search holds: "12,400 of 12,431 notes indexed, 31 failed.", and when some failed, the
    line that answers "why isn't search finding my notes". Nothing before the first index."""
    c = v.get("coverage")
    if not c:
        return []
    n = {"indexed": f"{c['indexed']:,}", "notes": f"{c['notes']:,}", "failed": f"{c['failed']:,}"}
    if not c["failed"]:
        return [t("{indexed} of {notes} notes indexed.", **n)]
    return [
        t("{indexed} of {notes} notes indexed, {failed} failed.", **n),
        t(
            "Not finding a note in search? A note that failed cannot be found. Check that its "
            "file opens as Markdown, then press Index my notes."
        ),
    ]


def _vault_action(v: dict, hot: bool) -> dict | None:
    """The notes folder row's button: change it when temporary, set up when not a notes folder."""
    if hot:
        return _go("vault", t("Change folder"))
    if v["ok"]:
        return None
    return _go("setup", t("Set up"))


def _search_model_row(e: dict) -> dict:
    """The search model: downloaded (and which preset), or not; `e` is `facts.embedding`."""
    if not e["downloaded"]:
        return make_row(
            "embed",
            t("Search model"),
            "off",
            t("not downloaded"),
            t("Without it, search matches words only.") + _building_note(e),
            action=_go("setup", t("Download")),
        )
    return make_row(
        "embed",
        t("Search model"),
        "ok",
        t("downloaded, {name} in use", name=t(SEARCH_NAMES[e["active"]])),
        t("Finds notes by meaning, not just matching words.") + _building_note(e),
    )


def _building_note(e: dict) -> str:
    """The sentence about a chosen preset whose index is still being built, or nothing."""
    if not e["pending"]:
        return ""
    return " " + t("{name} is building its index.", name=t(SEARCH_NAMES[e["pending"]]))


def _apps_row(root: Path | None, has_vault: bool) -> dict:
    """The AI apps wired to Keepfold, warning about an old notes folder or another copy."""
    from keepfold import ai_apps, clients

    # with a vault, the same describe(entry) (and cache key) as the server's /api/status uses,
    # so `stale` (an entry naming another vault folder) costs nothing extra there
    entry = clients.server_entry(clients.mcp_command(), root) if has_vault else None
    targets = cache.kept(
        ("targets", json.dumps(entry, sort_keys=True) if entry else None),
        lambda: ai_apps.describe(entry),
    )
    on = [x["label"] for x in targets if x["connected"]]
    out = make_row(
        "apps",
        t("AI apps"),
        "ok" if on else "off",
        ", ".join(on) or t("none connected"),
        t("They read and record through Keepfold.")
        if on
        else t("Without one, nothing reads or records anything."),
        action=_go("connect", t("Open") if on else t("Connect")),
    )
    if any(x["connected"] and x.get("stale") for x in targets):
        out.update(
            state="warn",
            detail=t(
                "An AI app still uses your old notes folder. Open Connect AI apps and click Apply."
            ),
            action=_go("connect", t("Open")),
        )
    if other := ai_apps.ClaudeDesktop().other_copy():  # uncached: Apply fixes it at once
        out.update(
            state="warn",
            value=t("Claude Desktop runs a different copy of Keepfold"),
            detail=t(
                "{files} starts another keepfold than the "
                "installed app, so its updates do not reach Claude Desktop. "
                "Apply under Connect points it at the installed one (backup "
                "beside the file); then quit Claude Desktop from the tray and "
                "open it again.",
                files="; ".join(map(str, other)),
            ),
            action=_go("connect", t("Fix")),
        )
    return out


def _notify_row() -> dict | None:
    """A Mac said no at its first ask: tell the owner where to turn notifications on."""
    from keepfold.app import desktop

    if desktop.load_state().get("notify_denied") is not True:
        return None
    return {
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


ON_TIME = 0.8  # the share of prompt hook outcomes on time below which the row warns


def prompt_row(root: Path) -> dict | None:
    """The prompt hook's last outcomes (app.brain.outcomes: the app's ring, else the vault's
    file) as how many were on time and the p95; none while app.warm_hook is off or nothing has
    run. A refused one (another vault) is not counted."""
    from keepfold import flags
    from keepfold.app import brain

    if not flags.warm_hook():
        return None
    outcomes = [r for r in brain.outcomes(root) if r["c"] != "vault"]
    if not outcomes:
        return None
    on = sum(r["c"] in ("warm", "cold") for r in outcomes)
    ms = sorted(r["ms"] for r in outcomes)
    p95 = ms[max(0, -(-len(ms) * 95 // 100) - 1)]  # nearest rank
    ok = on >= ON_TIME * len(outcomes)
    return make_row(
        "prompt",
        t("Prompt context"),
        "ok" if ok else "warn",
        t(
            "{on} of the last {total} on time (p95 {p95} s)",
            on=on,
            total=len(outcomes),
            p95=f"{p95 / 1000:.2f}",
        ),
        None if ok else t("Some AI apps got your context late; Keepfold keeps trying."),
    )


def sync_rows(root: Path) -> list[dict]:
    """A "Sync" row when the vault folder sits in a sync service or holds online-only
    placeholders (Windows), an "Unreadable files" row when pages or event files cannot be read;
    counts only, never a file name. Kept for KEEP_S: the unreadable count reads every file."""
    from keepfold import sync_copies as sc

    def probe():
        return sc.sync_service(root), sc.offline(root), sc.unreadable(root)

    try:
        svc, off, bad = cache.kept(("sync", str(root)), probe, slow=True)
    except cache.Checking:
        raise
    except Exception:  # noqa: BLE001  (a Status row must never cost the board)
        log.exception("sync check failed")
        return []
    out = []
    if svc or off:
        out.append(_sync_row(svc, off))
    if bad:
        out.append(_unreadable_row(bad))
    return out


def _sync_row(svc, off: int) -> dict:
    """`svc`: the sync service the folder sits in (or None); `off`: its online-only files."""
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
    return {
        "id": "sync",
        "label": t("Sync"),
        "state": "warn",
        "action": _go("vault", t("Change folder")),
        "value": value,
        "detail": _sync_detail(svc, off),
    }


def _sync_detail(svc, off: int) -> str:
    """What to do about a sync service and online-only files, as one text."""
    keep_here = (
        t(
            "Right-click your notes folder in File Explorer and choose Always keep "
            "on this device: Keepfold reads a page or event only once the sync app "
            "has downloaded it."
        )
        + " "
        if off
        else ""
    )
    in_service = (
        t("Your notes folder is in {svc}. Keepfold works best outside synced folders.", svc=svc)
        + " "
        + t(
            "Sync can break Keepfold's lock and safe writes, leave a second copy of a page two "
            "computers changed, and copy private pages to the cloud."
        )
        if svc
        else ""
    )
    return keep_here + in_service


def _unreadable_row(bad: int) -> dict:
    """The "Unreadable files" row: `bad` pages or event files that could not be read."""
    return {
        "id": "unreadable",
        "label": t("Unreadable files"),
        "state": "warn",
        "action": None,
        "count": bad,
        "value": str(bad),
        "detail": t(
            "Pages or event files Keepfold could not read (broken encoding or a read error)."
        ),
    }


def pass_rows(root: Path | None) -> list[dict]:
    """A row per failing background step (night.health): its error's type name from the first
    failure, warn at 3 in a row, bad after a day; nothing while every step is fine."""
    from keepfold.night import health

    try:
        passes = health.view(root)["passes"]
    except Exception:  # noqa: BLE001  (a Status row must never cost the board)
        log.exception("pass health read failed")
        return []
    return [_pass_row(p) for p in passes if p["fails"]]


def night_gap_row(root: Path | None) -> dict | None:
    """One warn row while the night passes are on but have not run for over 3 days and unfiled
    chats piled up (night.health.gap); None otherwise."""
    from keepfold.night import health

    try:
        found = health.gap(root)
    except Exception:  # noqa: BLE001  (a Status row must never cost the board)
        log.exception("night gap read failed")
        return None
    if found is None:
        return None
    day, chats = found
    value = (
        t("Night passes have not run since {day}; {n} chats unfiled", day=day, n=chats)
        if day
        else t("Night passes have not run yet; {n} chats unfiled", n=chats)
    )
    return make_row(
        "night-gap",
        t("Night shift"),
        "warn",
        value,
        t("Keepfold files your chats into topics while it is open; open it and they catch up."),
    )


def _pass_row(p: dict) -> dict:
    """The row of one failing background step `p` (a night.health pass)."""
    bad = p["state"] == "bad"
    return {
        "id": f"pass-{p['name']}",
        "label": p["label"],
        "state": p["state"],
        "value": _failed_value(p),
        "detail": t(
            "Failing for more than a day. Keepfold keeps trying; if it goes "
            "on, report it with Copy details."
        )
        if bad
        else t("Keepfold tries again on its next pass."),
        "action": None,
        **({"word": t("Retrying")} if p["state"] == "ok" else {}),
    }


def _failed_value(p: dict) -> str:
    """How often a step failed and, past one failure, since when."""
    n, error = p["fails"], p["last_error"]
    if n > 1 and p["first_fail"] is not None:
        d = datetime.fromtimestamp(p["first_fail"])
        since = t("{day} {month} {time}", day=d.day, month=f"{d:%b}", time=f"{d:%H:%M}")
        return t("failed {n} times since {since} ({error})", n=n, since=since, error=error)
    if n > 1:
        return t("failed {n} times ({error})", n=n, error=error)
    return t("failed ({error})", error=error)


def moved_row(root: Path | None) -> dict:
    """The move from Cortex (keepfold.migrate.status): done, nothing to move, not moved yet
    (an old Cortex holds files) or both folders exist (which one is used)."""
    from keepfold import migrate

    state, value, detail = migrate.status(root)
    return make_row(
        "moved",
        t("Moved from Cortex"),
        state,
        value,
        detail
        or (
            t("Your Cortex settings and notes folder now use the Keepfold names.")
            if value == "done"
            else t("No Cortex folders here.")
        ),
    )


def archive_row(root: Path) -> dict | None:
    """After the automatic chat archive move, one line: what moved and how to undo it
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
