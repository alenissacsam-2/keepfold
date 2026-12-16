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


def describe(base: dict | None) -> list[dict]:
    """The rows of the Connect section: detection, state and what a change would touch.
    `private_offer`: the row may offer the --private opt-in (LM Studio, private_mcp on);
    `private`: its entry has --private now; `paste`: where packs.USE_TEXT goes in that app
    (Copy instructions), "" when Keepfold brings it in itself; `stale`: connected, but Apply
    would change its MCP entry (it points at another vault folder): rules and hooks rows,
    which the app refreshes anyway, do not count; `undo`: the files "Undo the last change" would
    restore ({file, backup, when}), [] when no backup exists or a file changed since it."""
    out, offer = [], private_mcp()
    for t in targets():
        lms = isinstance(t, LMStudio)
        row = {
            "id": t.id,
            "label": t.label,
            "detected": False,
            "connected": False,
            "files": [],
            "snippet": "",
            "note": getattr(t, "note", ""),
            "private_offer": lms and offer,
            "private": False,
            "paste": "",
            "stale": False,
            "undo": [],
        }
        try:
            rules = [t.rule_path()] if isinstance(t, Rules) else []
            rules += (
                [t.hook_path()] if isinstance(t, Hooks) and t.hook_path() not in t.paths() else []
            )
            row.update(
                detected=t.detect(),
                connected=t.connected(),
                files=[str(p) for p in [*t.paths(), *rules]],
                private=lms and t.private(),
                paste=getattr(t, "paste", ""),
            )
            found = undo_files(t)  # none when Undo would be refused (a file changed since)
            row["undo"] = (
                []
                if _undo_blocked(found)
                else [
                    {
                        "file": str(f),
                        "backup": b.name,
                        "when": datetime.strptime(s, _STAMP).strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    for f, b, s in found
                ]
            )
            if base is not None:
                row["snippet"] = t.snippet(base)
                # Apply would change its entry (it names another vault, say): Connect says so
                if row["connected"]:
                    b = _base(t, "private" if row["private"] else True, base)
                    row["stale"] = any(
                        r["change"] not in ("none", "error") and not r["detail"]
                        for r in t.plan(True, b)
                    )
                # Claude Code's plugin route shows the commands Keepfold runs, not an entry
                row["commands"] = isinstance(t, ClaudeCode) and t._plugin_route()
        except Exception as e:  # noqa: BLE001  (one broken config never hides the others)
            row["error"] = str(e)[:300]
        out.append(row)
    return out


def plan_all(want: dict, base: dict | None) -> list[dict]:
    """What Apply would do: add to every ticked target, remove from unticked ones holding
    Keepfold. `want` maps ids to true/false, or LM Studio to "private" (the --private opt-in,
    refused unless browse.private_mcp is on). Rows: {id, label, op, file, change, detail}."""
    rows = []
    for t in targets():
        if t.id not in want:
            continue
        try:
            on, add = t.connected(), bool(want[t.id])
            if add and not t.detect():
                continue
            if add and base is None:
                rows.append(
                    {
                        "id": t.id,
                        "label": t.label,
                        "op": "add",
                        "file": "",
                        "change": "error",
                        "detail": "Set up a notes folder first.",
                    }
                )
                continue
            if want[t.id] == "private" and (not isinstance(t, LMStudio) or not private_mcp()):
                rows.append(
                    {
                        "id": t.id,
                        "label": t.label,
                        "op": "add",
                        "file": "",
                        "change": "error",
                        "detail": "Private search is for LM Studio only, "
                        "after you turn on Local AI access under Browsing.",
                    }
                )
                continue
            if add or on:
                for r in t.plan(add, _base(t, want[t.id], base)):
                    rows.append(
                        {"id": t.id, "label": t.label, "op": "add" if add else "remove", **r}
                    )
        except Exception as e:  # noqa: BLE001
            rows.append(
                {
                    "id": t.id,
                    "label": t.label,
                    "op": "?",
                    "file": "",
                    "change": "error",
                    "detail": str(e)[:300],
                }
            )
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
        except Exception as e:  # noqa: BLE001
            done.append(
                {
                    "id": t.id,
                    "label": t.label,
                    "file": "",
                    "change": "error",
                    "detail": str(e)[:300],
                }
            )
    return done
