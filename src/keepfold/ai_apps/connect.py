"""What the Connect page shows and does: the rows (`describe`), the plan for a set of ticked
apps (`plan_all`) and the apply that follows (`apply_all`)."""

from __future__ import annotations

from datetime import datetime

from .claude_code import ClaudeCode
from .other_apps import LMStudio, _base, private_mcp
from .registry import targets
from .rules import Hooks, Rules
from .undo import _STAMP, _undo_blocked, undo_files

__all__ = (
    "describe",
    "plan_all",
    "apply_all",
)


def _empty_row(t, offer: bool) -> dict:
    """The Connect row of app `t` before anything is read from disk."""
    return {
        "id": t.id,
        "label": t.label,
        "detected": False,
        "connected": False,
        "files": [],
        "snippet": "",
        "note": getattr(t, "note", ""),
        "private_offer": isinstance(t, LMStudio) and offer,
        "private": False,
        "paste": "",
        "stale": False,
        "undo": [],
    }


def _shown_files(t) -> list[str]:
    """The files a change to app `t` would touch: its config, its rules file and its hooks file."""
    files = [*t.paths()]
    if isinstance(t, Rules):
        files.append(t.rule_path())
    if isinstance(t, Hooks) and t.hook_path() not in t.paths():
        files.append(t.hook_path())
    return [str(p) for p in files]


def _undo_rows(t) -> list[dict]:
    """What "Undo the last change" would restore; none when it would be refused (a file
    changed since its backup)."""
    found = undo_files(t)
    if _undo_blocked(found):
        return []
    return [
        {
            "file": str(f),
            "backup": b.name,
            "when": datetime.strptime(s, _STAMP).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for f, b, s in found
    ]


def _is_stale(t, row: dict, base: dict) -> bool:
    """Apply would change `t`'s MCP entry (it names another vault, say): Connect says so."""
    entry = _base(t, "private" if row["private"] else True, base)
    return any(
        r["change"] not in ("none", "error") and not r["detail"] for r in t.plan(True, entry)
    )


def _describe_target(t, base: dict | None, offer: bool) -> dict:
    """One Connect row; an app whose config cannot be read gets an `error` and no more."""
    row = _empty_row(t, offer)
    try:
        row.update(
            detected=t.detect(),
            connected=t.connected(),
            files=_shown_files(t),
            private=isinstance(t, LMStudio) and t.private(),
            paste=getattr(t, "paste", ""),
        )
        row["undo"] = _undo_rows(t)
        if base is not None:
            row["snippet"] = t.snippet(base)
            if row["connected"]:
                row["stale"] = _is_stale(t, row, base)
            # Claude Code's plugin route shows the commands Keepfold runs, not an entry
            row["commands"] = isinstance(t, ClaudeCode) and t._plugin_route()
    except Exception as e:  # noqa: BLE001  (one broken config never hides the others)
        row["error"] = str(e)[:300]
    return row


def describe(base: dict | None) -> list[dict]:
    """The rows of the Connect section: detection, state and what a change would touch.
    `private_offer`: the row may offer the --private opt-in (LM Studio, private_mcp on);
    `private`: its entry has --private now; `paste`: where packs.USE_TEXT goes in that app
    (Copy instructions), "" when Keepfold brings it in itself; `stale`: connected, but Apply
    would change its MCP entry (it points at another vault folder): rules and hooks rows,
    which the app refreshes anyway, do not count; `undo`: the files "Undo the last change" would
    restore ({file, backup, when}), [] when no backup exists or a file changed since it."""
    offer = private_mcp()
    return [_describe_target(t, base, offer) for t in targets()]


def _error_row(t, detail: str, op: str | None = None) -> dict:
    """A plan or apply row that says what went wrong for app `t` instead of a change."""
    row = {"id": t.id, "label": t.label}
    if op is not None:
        row["op"] = op
    return {**row, "file": "", "change": "error", "detail": detail}


def _plan_target(t, want: dict, base: dict | None) -> list[dict]:
    """The plan rows of one ticked or unticked app (none when nothing would change)."""
    on, add = t.connected(), bool(want[t.id])
    if add and not t.detect():
        return []
    if add and base is None:
        return [_error_row(t, "Set up a notes folder first.", op="add")]
    if want[t.id] == "private" and (not isinstance(t, LMStudio) or not private_mcp()):
        return [
            _error_row(
                t,
                "Private search is for LM Studio only, "
                "after you turn on Local AI access under Browsing.",
                op="add",
            )
        ]
    if not (add or on):
        return []
    op = "add" if add else "remove"
    return [
        {"id": t.id, "label": t.label, "op": op, **r}
        for r in t.plan(add, _base(t, want[t.id], base))
    ]


def plan_all(want: dict, base: dict | None) -> list[dict]:
    """What Apply would do: add to every ticked target, remove from unticked ones holding
    Keepfold. `want` maps ids to true/false, or LM Studio to "private" (the --private opt-in,
    refused unless browse.private_mcp is on). Rows: {id, label, op, file, change, detail}."""
    rows = []
    for t in targets():
        if t.id not in want:
            continue
        try:
            rows += _plan_target(t, want, base)
        except Exception as e:  # noqa: BLE001  (one broken app never hides the others)
            rows.append(_error_row(t, str(e)[:300], op="?"))
    return rows


def apply_all(want: dict, base: dict | None, say=lambda s: None) -> list[dict]:
    """Do what `plan_all` shows, target by target; a failing target never stops the others."""
    done = []
    ids = {r["id"] for r in plan_all(want, base) if r["change"] != "error"}
    for t in targets():
        if t.id not in ids:
            continue
        add = bool(want[t.id])
        say(f"{'adding Keepfold to' if add else 'removing Keepfold from'} {t.label}")
        try:
            rows = t.apply(_base(t, want[t.id], base)) if add else t.remove()
            done += [{"id": t.id, "label": t.label, **r} for r in rows if r["change"] != "none"]
        except Exception as e:  # noqa: BLE001  (one broken app never stops the others)
            done.append(_error_row(t, str(e)[:300]))
    return done
