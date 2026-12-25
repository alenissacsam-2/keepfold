"""The `verify` group: `verify log` checks the event log against its checkpoints.

The checkpoints and the rules are in `keepfold.logchain`; this module only prints the report and
sets the exit code (0: nothing was changed behind Keepfold's back, 1: something was).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.root import examples

if TYPE_CHECKING:
    from keepfold.logchain import Report

verify_app = typer.Typer(
    no_args_is_help=True, help="Check that Keepfold's own history was not edited."
)

CheckpointOpt = Annotated[
    bool,
    typer.Option(
        "--checkpoint",
        help="After the check, record a checkpoint for the lines added since the last one.",
    ),
]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _report_lines(rep: Report) -> list[str]:
    """What to print: each file with a problem, a note or lines not yet covered, then a summary."""
    out = []
    for f in rep.files:
        for p in f.problems:
            who = f" (event {p.event_id})" if p.event_id else ""
            out.append(f"{f.file}: {p.kind.replace('_', ' ').upper()}: {p.text}{who}")
        out += [f"{f.file}: note: {n}" for n in f.notes]
        if f.new and not f.problems:
            out.append(f"{f.file}: OK, {_plural(f.new, 'new line')} not yet covered")
    bad, covered = rep.bad_files, sum(1 for f in rep.files if f.covered)
    out.append(
        f"{_plural(len(rep.files), 'event file')}: {covered} covered by checkpoints, "
        f"{len(rep.files) - len(bad)} without a problem, {len(bad)} with one."
    )
    if rep.damaged_rows:
        out.append(
            f"{_plural(rep.damaged_rows, 'line')} of the checkpoint file cannot be read, "
            "so the history it vouched for is no longer vouched for."
        )
    if not rep.signing:
        out.append(
            "No device key on this computer, so new checkpoints are unsigned: they catch "
            "accidental changes, not someone who edits them too. `keepfold devices pair` "
            "enrols this computer."
        )
    return out


@verify_app.command(
    "log", epilog=examples("keepfold verify log", "keepfold verify log --checkpoint --json")
)
@cli_command
def verify_log_cmd(
    as_json: JsonOpt = False, checkpoint: CheckpointOpt = False, vault: VaultOpt = None
) -> None:
    """Check that no event in your history was edited or removed.

    Compares every event file with the checkpoints made earlier (by --checkpoint, the night pass
    and the end of an AI app's session). A changed line is named by its number and event id; a
    removed line, a checkpoint that was not signed by the device it names, or a checkpoint from a
    device this vault does not list are said in plain words. Lines added since the last checkpoint
    are fine, and are covered by the next one. A rewrite by `forget` or `undo` shows as a note.
    Read-only without --checkpoint. Exit 0: nothing was changed behind Keepfold's back. Exit 1:
    something was."""
    from keepfold import logchain

    v = open_vault(vault, upgrade=False)
    rep = logchain.verify(v)
    made = logchain.checkpoint(v) if checkpoint else None
    if as_json:
        echo_json({**rep.to_json(), **({} if made is None else {"checkpoints_written": made})})
    else:
        typer.echo("\n".join(_report_lines(rep)))
        if made is not None:
            typer.echo(f"Checkpoints written: {made}.")
    if not rep.ok:
        raise typer.Exit(1)
