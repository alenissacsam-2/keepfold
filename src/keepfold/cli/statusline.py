"""The `statusline` command: the one line Claude Code shows under its prompt ("Keepfold: primed,
2 saved, 3 due"), and `--setup`, which offers to put it in `~/.claude/settings.json` when the
owner has no status line there yet."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command, open_vault
from keepfold.cli.root import app, examples

COMMAND = "keepfold statusline"
PRIMED_HOURS = 12  # a prime row this recent: this chat was primed
# shortcut: a day's events minus these bookkeeping kinds stand for "saved"; count them by
# kind if a bookkeeping event kind appears that this misses
NOT_SAVED = ("session", "log:chat_turn", "log:touch", "log:skill_use")


def line(vault) -> str:
    """ "Keepfold: primed, 2 saved, 3 due": each part only while it is true or above zero."""
    from keepfold import study_review, xray
    from keepfold.events import EventLog, kind_key, local_day

    now = datetime.now(UTC)
    since = (now - timedelta(hours=PRIMED_HOURS)).strftime(xray.TS)
    primed = any(r.get("tool") in ("keepfold_prime", "prime-hook") for r in xray.rows(vault, since))
    day = local_day(now)
    saved = sum(
        1
        for e in EventLog(vault).iter_events()
        if e.get("day") == day and not kind_key(e).startswith(NOT_SAVED)
    )
    due = study_review.queue(vault, now)["due"]
    parts = ["primed"] * primed + [f"{n} {w}" for n, w in ((saved, "saved"), (due, "due")) if n]
    return "Keepfold: " + (", ".join(parts) or "ready")


def setup(settings: Path, yes: bool) -> str:
    """Add the status line to `settings` when it holds none; the message says what was, or
    with `yes` False would be, done. A status line already there is never touched, and a file
    that is not plain JSON is left as it is (files.load_json raises)."""
    from keepfold.ai_apps import files

    data = files.load_json(settings)
    if "statusLine" in data:
        return f"{settings} already has a status line; left alone."
    data["statusLine"] = {"type": "command", "command": COMMAND}
    if not yes:
        return f"Would add to {settings}:\n" + files.json_text({"statusLine": data["statusLine"]})
    bak = files.write(settings, files.json_text(data))
    return f"Added the status line to {settings}" + (f" (backup: {bak.name})." if bak else ".")


@app.command(
    "statusline",
    epilog=examples("keepfold statusline", "keepfold statusline --setup --yes"),
)
@cli_command
def statusline_cmd(
    do_setup: Annotated[
        bool, typer.Option("--setup", help="Show the settings change that adds this line.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="With --setup: make the change.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Print the Claude Code status line: primed, saved today, due now."""
    if do_setup:
        typer.echo(setup(Path.home() / ".claude" / "settings.json", yes))
        return
    typer.echo(line(open_vault(vault, upgrade=False)))
