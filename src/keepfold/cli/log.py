"""The `log` group: record evidence about what you learned.

Every record is an event with `source` external, appended through `keepfold.events`. The
event id, time, day and source are stamped by the server, never taken from the command line.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command, open_vault

if TYPE_CHECKING:
    from keepfold.vault import Vault

log_app = typer.Typer(no_args_is_help=True, help="Record evidence (source external).")


VERDICTS = {"pass": "correct", "partial": "partial", "fail": "wrong"}


def _problem(v: Vault, id: str) -> str:
    v.read("problem", id)  # raises unknown_id with a hint
    return id


@log_app.command("result")
@cli_command
def log_result(
    concept: str,
    outcome: Annotated[str, typer.Argument(help="pass|partial|fail")],
    *,
    hints: Annotated[int, typer.Option(help="Hints you needed.")] = 0,
    confidence: Annotated[
        int | None, typer.Option(help="How sure you were before checking, 1-4.")
    ] = None,
    problem: Annotated[
        str | None, typer.Option(help="The problem id it was about, if any.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Log a graded result on a concept."""
    from keepfold.catalog import Catalog, resolve_or_inbox
    from keepfold.events import EventLog
    from keepfold.vault import VaultError

    if outcome not in VERDICTS:
        raise VaultError("invalid_argument", "The outcome must be pass, partial or fail.")
    v = open_vault(vault)
    obj = resolve_or_inbox(v, Catalog.load(v), concept, "keepfold log result")
    fields = {"object": obj, "verdict": VERDICTS[outcome], "hints": hints}
    if confidence is not None:
        fields["confidence"] = confidence
    if problem:
        fields["problem"] = f"problem:{_problem(v, problem)}"
    EventLog(v).append(session="cli", kind="grade", source="external", fields=fields)
    typer.echo(
        f"logged {outcome} on {obj}" + (" (added to inbox.md)" if obj.startswith("inbox:") else "")
    )


@log_app.command("solved")
@cli_command
def log_solved(
    problem: str,
    hints: Annotated[int, typer.Option(help="Hints you needed.")] = 0,
    vault: VaultOpt = None,
) -> None:
    """Log a solved problem (a correct verdict on its primary concept)."""
    from keepfold.events import EventLog, local_day

    v = open_vault(vault)
    _problem(v, problem)
    EventLog(v).append(
        session="cli",
        kind="log",
        source="external",
        fields={
            "object": f"problem:{problem}",
            "payload": {
                "kind": "problem_status",
                "problem": problem,
                "status": "solved",
                "hints": hints,
            },
        },
    )
    v.set_field("problem", problem, "status", "solved")  # the planner reads the note
    v.set_field("problem", problem, "solved_on", local_day(datetime.now(UTC)))
    typer.echo(f"logged solved on problem:{problem}")


@log_app.command("assessment")
@cli_command
def log_assessment_cmd(
    id: str,
    *,
    outcome: Annotated[str, typer.Option(help="pending|taken|pass|fail|unknown")],
    score: Annotated[str | None, typer.Option(help="Your score as written, e.g. 7/10.")] = None,
    company: Annotated[str | None, typer.Option(help="Who set the test.")] = None,
    kind: Annotated[
        str | None, typer.Option(help="The kind of test, e.g. oa, interview, exam.")
    ] = None,
    date: Annotated[str | None, typer.Option(help="The test's date (YYYY-MM-DD).")] = None,
    weak: Annotated[str | None, typer.Option(help="a,b,c")] = None,
    vault: VaultOpt = None,
) -> None:
    """Log an assessment result; creates the assessment note if it is missing."""
    from keepfold.events import EventLog, log_assessment

    v = open_vault(vault)
    felt_weak = [w.strip() for w in (weak or "").split(",") if w.strip()]
    log_assessment(
        EventLog(v),
        session="cli",
        source="external",
        assessment=id,
        outcome=outcome,
        score=score,
        company=company,
        kind=kind,
        date=date,
        felt_weak=felt_weak,
    )
    typer.echo(f"logged {outcome} on assessment:{id}")


@log_app.command("taught")
@cli_command
def log_taught(concept: str, vault: VaultOpt = None) -> None:
    """Mark a concept as taught, not yet checked."""
    from keepfold.catalog import Catalog, resolve_or_inbox
    from keepfold.events import EventLog

    v = open_vault(vault)
    obj = resolve_or_inbox(v, Catalog.load(v), concept, "keepfold log taught")
    EventLog(v).append(session="cli", kind="taught", source="external", fields={"object": obj})
    typer.echo(
        f"logged taught on {obj}" + (" (added to inbox.md)" if obj.startswith("inbox:") else "")
    )
