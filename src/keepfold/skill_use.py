"""The `skill_use` log kind: which skills, tools and agents an AI app used on one task, by name
only (never message text or arguments). `skill_use_payload` is the one check, shared by
`keepfold_log` and the importers; plumbing names (the apps' own housekeeping, Keepfold's tools)
carry no habit, so they are dropped, and a call left with nothing is refused."""

from __future__ import annotations

import re

from keepfold.events import LESSON_VERDICTS, SERVER_FIELDS, _check_text, playbook_id
from keepfold.vault import invalid

KEYS = ("task", "used", "playbook", "verdict")
TASK_MAX, USED_MAX = 100, 12
NAME_RE = re.compile(r"(skill|mcp|agent|slash):[A-Za-z0-9_.:/-]{1,60}")
# the name after its prefix: an MCP server or tool of the harness's own (ccd_*, savvy-progress,
# visualize, scheduled-tasks) or of Keepfold (keepfold, and cortex before 0.6.2)
_PLUMBING = re.compile(
    r"(?:mcp__)?(?:plugin[:_]+)?(?:ccd_\w*|savvy-progress|visualize|scheduled-tasks|keepfold|cortex)"
    r"(?:[:_/.]|$)"
)
_PLUMBING_SLASH = frozenset({"model", "compact"})


def is_plumbing(name: str) -> bool:
    """True for a name that says nothing about how the owner works (`slash:model`, an `mcp:` tool
    of Keepfold or of the app's own housekeeping)."""
    prefix, _, rest = name.lower().partition(":")
    return rest in _PLUMBING_SLASH if prefix == "slash" else bool(_PLUMBING.match(rest))


def _task(task) -> str:
    """The one-line task, stripped; "" when none was given."""
    if task is None:
        return ""
    _check_text("task", task, TASK_MAX)
    task = task.strip()
    if "\n" in task or "\r" in task:
        raise invalid("task must be one line.")
    return task


def _names(used) -> list[str]:
    """`used` checked name by name, plumbing dropped and repeats merged, order kept."""
    if not isinstance(used, list) or not 1 <= len(used) <= USED_MAX:
        raise invalid(f"skill_use needs payload.used: 1 to {USED_MAX} names.")
    for name in used:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise invalid(
                "skill_use names look like skill:impeccable, mcp:figma, agent:Explore or "
                f"slash:review (letters, digits and _.:/- up to 60); '{str(name)[:40]}' does not."
            )
    kept = list(dict.fromkeys(n for n in used if not is_plumbing(n)))
    if not kept:
        raise invalid("skill_use had only plumbing names (Keepfold's own tools, app housekeeping).")
    return kept


def skill_use_payload(vault, p, hidden=frozenset()) -> dict:
    """The checked payload of a `skill_use` log event: `task` (one line, at most 100 characters,
    optional), `used` (1 to 12 names like `skill:impeccable`, plumbing dropped, repeats merged),
    `playbook` (a playbook page id, as `lesson_outcome` checks it) and `verdict` (a lesson
    verdict), both optional. Every other key, each server-stamped name included, is refused."""
    if not isinstance(p, dict):
        raise invalid("payload must be an object.")
    if extra := [k for k in p if k not in KEYS]:
        name = str(extra[0])[:40]
        raise invalid(
            f"skill_use takes only {', '.join(KEYS)}; '{name}' is not allowed."
            + (" The server fills it." if name in SERVER_FIELDS else "")
        )
    task, used = _task(p.get("task")), _names(p.get("used"))
    verdict = p.get("verdict")
    if verdict is not None and verdict not in LESSON_VERDICTS:
        raise invalid(f"skill_use payload.verdict is one of {', '.join(LESSON_VERDICTS)}.")
    pid = playbook_id(vault, p.get("playbook"), hidden, "skill_use")
    return {
        "kind": "skill_use",
        **({"task": task} if task else {}),
        "used": used,
        **({"playbook": pid} if pid else {}),
        **({"verdict": verdict} if verdict else {}),
    }
