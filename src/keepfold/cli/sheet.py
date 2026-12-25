"""The `sheet` group: problem lists as tracks. Reads the file you give it and fetches nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.root import examples

sheet_app = typer.Typer(no_args_is_help=True, help="Problem sheets: a list of problems as a track.")


@sheet_app.command(
    "import",
    epilog=examples(
        "keepfold sheet import striver.csv --track striver-sde",
        "keepfold sheet import list.md --track dsa-list --path placement --title 'DSA list'",
    ),
)
@cli_command
def sheet_import(
    file: Annotated[
        Path, typer.Argument(help="CSV (title,url[,topic][,difficulty]), Markdown or links.")
    ],
    *,
    track: Annotated[str, typer.Option(help="The track's page id; made when missing.")],
    path: Annotated[str, typer.Option(help="The learning path of a new track.")] = "placement",
    title: Annotated[str | None, typer.Option(help="The title of a new track.")] = None,
    json_out: JsonOpt = False,
    vault: VaultOpt = None,
) -> None:
    """Add a problem list to a track: a page and a step per new problem."""
    from keepfold import sheets
    from keepfold.vault import VaultError

    try:
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise VaultError("invalid_argument", f"Cannot read {file}: {e}") from None
    result = sheets.import_sheet(open_vault(vault), text, track, path=path, title=title)
    if json_out:
        echo_json(result.as_dict())
        return
    made = f", {result.problems_created} new problem pages" if result.problems_created else ""
    typer.echo(f"{track}: {result.added} added, {result.already} already there{made}")
    for line in result.skipped:
        typer.echo(f"skipped {line}", err=True)


@sheet_app.command(
    "pyq",
    epilog=examples(
        "keepfold sheet pyq physics-2023.md --concept mechanics",
        "keepfold sheet pyq papers.csv --yes",
        "keepfold sheet pyq paper.txt --concept optics --year 2022 --subject Physics --yes",
    ),
)
@cli_command
def sheet_pyq(
    file: Annotated[
        Path,
        typer.Argument(help="A past paper: a CSV (question[,year,subject,marks]) or a list."),
    ],
    *,
    concept: Annotated[
        str | None, typer.Option(help="The concept for a question whose subject names none.")
    ] = None,
    year: Annotated[str, typer.Option(help="The year of questions that give none.")] = "",
    subject: Annotated[str, typer.Option(help="The subject of questions that give none.")] = "",
    yes: Annotated[bool, typer.Option("--yes", help="Write them; without it, a dry run.")] = False,
    json_out: JsonOpt = False,
    vault: VaultOpt = None,
) -> None:
    """Add a past paper's questions to Review, tagged with year, subject, marks.

    Each becomes a question on a concept (the one its subject names, else --concept) that
    Review asks when the concept is due. Without --yes it only shows what it would add."""
    from keepfold import pyq
    from keepfold.vault import VaultError

    try:
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise VaultError("invalid_argument", f"Cannot read {file}: {e}") from None
    v = open_vault(vault)
    found, skipped = pyq.plan(v, pyq.parse(text), concept=concept, year=year, subject=subject)
    added = already = 0
    if yes:
        added, already, refused = pyq.apply(v, found)
        skipped += refused
    if json_out:
        echo_json({"found": len(found), "added": added, "already": already, "skipped": skipped})
        return
    for cid, q in found:
        typer.echo(f"{cid}: {q.asked()}")
    for line in skipped:
        typer.echo(f"skipped {line}", err=True)
    if yes:
        typer.echo(f"{added} added, {already} already there")
    else:
        typer.echo(f"{len(found)} questions (dry run: nothing written; add --yes)")
