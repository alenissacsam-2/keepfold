"""The Status board: `rows` builds one row per check ({id, label, state, value, detail,
action}) from the facts, adapters and row builders of this package. Read-only."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from keepfold.i18n import t, tn

from . import (
    browsing,
    cache,
    capture_health,
    facts,
    integration_rows,
)
from .row_parts import _go

log = logging.getLogger(__name__)

__all__ = [
    "TEMP_VAULT",
    "backup_row",
    "safe_row",
    "rows",
    "ON_TIME",
    "prompt_row",
    "sync_rows",
    "pass_rows",
    "moved_row",
    "archive_row",
    "git_row",
]


TEMP_VAULT = (
    "This notes folder is in a temporary folder. Windows can empty it at any time. "
    "Use Change folder to pick your real notes folder."
)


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
    v, out = facts.vault(root), []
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
    e = facts.embedding(root if v["ok"] else None)
    building = (
        " " + t("{name} is building its index.", name=t(facts.SEARCH_NAMES[e["pending"]]))
        if e["pending"]
        else ""
    )
    out.append(
        {
            "id": "embed",
            "label": t("Search model"),
            "state": "ok" if e["downloaded"] else "off",
            "value": t("downloaded, {name} in use", name=t(facts.SEARCH_NAMES[e["active"]]))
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
    from keepfold import ai_apps, clients

    # with a vault, the same describe(entry) (and cache key) as the server's /api/status uses,
    # so `stale` (an entry naming another vault folder) costs nothing extra there
    entry = clients.server_entry(clients.mcp_command(), root) if v["ok"] else None
    ts = cache.kept(
        ("targets", json.dumps(entry, sort_keys=True) if entry else None),
        lambda: ai_apps.describe(entry),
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
    if stale := ai_apps.ClaudeDesktop().other_copy():  # uncached: Apply fixes it at once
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
    if row := integration_rows.claude_code_row():
        out.append(row)
    out.append(integration_rows.llm_row())
    b = browsing.browse(root if v["ok"] else None)
    out.append(integration_rows.history_row(root if v["ok"] else None, b))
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
    if v["ok"] and (row := capture_health.capture_row(root)):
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


def sync_rows(root: Path) -> list[dict]:
    """D15 §3.3: a "Sync" row when the vault folder sits in a sync service or holds online-only
    placeholders (Windows), an "Unreadable files" row when pages or event files cannot be read;
    counts only, never a file name. Kept for KEEP_S: the unreadable count reads every file."""
    from keepfold import sync_copies as sc

    def probe():
        return sc.sync_service(root), sc.offline(root), sc.unreadable(root)

    try:
        svc, off, bad = cache.kept(("sync", str(root)), probe)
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
