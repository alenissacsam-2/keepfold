"""`keepfold skill-hook`: the plugin's PostToolUse hook for Claude Code's `Skill` and `Agent` tools.

In: one JSON payload on stdin. Out: nothing, ever, and exit 0: any error is logged (crashlog)
and swallowed, so a hook never costs the chat. It appends one `skill_use` event (keepfold.skill_use,
the check `keepfold_log` applies) holding only `skill:<name>` or `agent:<type>`: never the tool's
input text or arguments. The event is stamped by `EventLog.append` like any other (id, ts, day,
source tutor, grader.client claude-code).

It does nothing for a chat that typed `//off` (prime_hook.OFF), a client's excluded folder or a
missing vault. `task` stays empty: the prime hook's per-chat state (STATE, SERVED) holds session
ids and served page ids, never prompt text, and this hook does not start storing it. Instead
`playbook` is the first page the chat's prime served that is a playbook (events.playbook_id's
check: a note tagged playbook, not private), so the event has a task kind; none served, none set.
"""

from __future__ import annotations

import json

from keepfold import prime_hook
from keepfold.taint import excluded, session_dirs

CLIENT = "claude-code"
# the seconds to wait for the vault lock; busy past it, the event is skipped (the hook's
# timeout in plugin/hooks/hooks.json is far longer)
LOCK_WAIT = 1.0
SERVED_TRIES = 12  # served ids read per event, to look for a playbook
AGENT_DEFAULT = "general-purpose"  # what Claude Code runs when an Agent call names no type


def _name(tool, tool_input) -> str | None:
    """`skill:<name>` or `agent:<type>` for a Skill or Agent call, else None; only that one
    field of the input is read."""
    if not isinstance(tool_input, dict):
        return None
    if tool == "Skill":
        skill = tool_input.get("skill")
        return f"skill:{skill}" if isinstance(skill, str) and skill else None
    if tool == "Agent":
        kind = tool_input.get("subagent_type")
        return f"agent:{kind if isinstance(kind, str) and kind else AGENT_DEFAULT}"
    return None


def _playbook(vault, sid: str) -> str | None:
    """The first id in the chat's SERVED entry that is a playbook, else None; at most
    SERVED_TRIES ids are read, and a missing sidecar or page counts as no playbook."""
    from keepfold.events import ID_RE, playbook_id
    from keepfold.vault import VaultError

    try:
        ids = prime_hook._sessions(vault.root).get(sid, {}).get("ids", [])
    except OSError, ValueError:
        return None
    for i in [i for i in ids if isinstance(i, str) and ID_RE.fullmatch(i)][:SERVED_TRIES]:
        try:
            return playbook_id(vault, i, frozenset(), "skill_use")
        except VaultError:
            continue
    return None


def _append(root, sid: str, name: str) -> None:
    """The checked `skill_use` event for `name`, one fsynced append under the vault lock."""
    from keepfold.events import EventLog
    from keepfold.skill_use import skill_use_payload
    from keepfold.vault import Vault

    vault = Vault(root)
    # plumbing or a bad name raises
    payload = skill_use_payload(
        vault, {"used": [name], **({"playbook": pb} if (pb := _playbook(vault, sid)) else {})}
    )
    with vault.lock(LOCK_WAIT):
        EventLog(vault).append(
            session="cli",
            kind="log",
            source="tutor",
            fields={"payload": payload},
            grader={"client": CLIENT, "model": None},
        )


def _log(sid: str, name: str) -> bool:
    """Append the `skill_use` event for chat `sid` and `name`; False (nothing written) when there
    is no vault or the chat typed `//off`. A bad name raises."""
    root = prime_hook.root_for()
    if root is None or not root.is_dir() or (root / prime_hook.OFF / sid).is_file():
        return False
    _append(root, sid, name)
    return True


def run(raw: str) -> None:
    """Handle one hook payload; prints nothing and never raises."""
    try:
        hook = json.loads(raw)
        name = _name(hook.get("tool_name"), hook.get("tool_input"))
        sid, cwd = hook.get("session_id"), hook.get("cwd")
        if name is None or not (isinstance(sid, str) and prime_hook.SID_RE.fullmatch(sid)):
            return
        if excluded(*session_dirs(cwd if isinstance(cwd, str) else None)):
            return
        _log(sid, name)
    except Exception as e:  # noqa: BLE001  (garbage stdin, a busy vault, plumbing: never the chat's)
        from keepfold import crashlog

        crashlog.record("skill_hook", e)


def run_remote(sid: str, name: str) -> bool:
    """`keepfold remote-hook skill`: the event for a remote client's chat, True if appended. The
    client decided its folder is not excluded (a server cannot judge it) and sent only `name`,
    which must be `skill:<x>` or `agent:<x>` and pass skill_use's checks. Never raises."""
    try:
        if not (prime_hook.SID_RE.fullmatch(sid) and name.startswith(("skill:", "agent:"))):
            return False
        return _log(sid, name)
    except Exception as e:  # noqa: BLE001  (a bad name, a busy vault, plumbing)
        from keepfold import crashlog

        crashlog.record("skill_hook", e)
        return False
