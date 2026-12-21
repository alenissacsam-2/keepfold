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
