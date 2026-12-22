"""Review away from the screen: `cram` (a one-page sheet for a dated test or a topic) and the
`pocket` group (a file of due cards to answer on a phone, and its import).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command, open_vault
from keepfold.cli.root import app

pocket_app = typer.Typer(no_args_is_help=True, help="Review on your phone: a file of due cards.")


@pocket_app.command("export")
@cli_command
def pocket_export(
    limit: Annotated[int, typer.Option(help="Most cards to write.")] = 20,
    out: Annotated[
        Path | None, typer.Option(help="Write here instead of the vault's Pocket review.md.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Write the cards due now to one Markdown file you can answer on a phone."""
    from keepfold import pocket as pocket_mod

    path, n = pocket_mod.export(open_vault(vault), out, limit)
    typer.echo(f"{n} cards written to {path.name}")


@pocket_app.command("import")
@cli_command
def pocket_import(
    path: Annotated[
        Path | None,
        typer.Argument(help="The filled-in file (default: the vault's Pocket review.md)."),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Log the grades you filled in as review answers."""
    from keepfold import pocket as pocket_mod

    typer.echo(pocket_mod.summary(pocket_mod.import_(open_vault(vault), path)))


@app.command("cram")
@cli_command
def cram_cmd(
    test: Annotated[
        str | None,
        typer.Argument(help="The test's page id (default: the nearest pending test from today)."),
    ] = None,
    topic: Annotated[
        str | None,
        typer.Option(help="Cram a concept, area or domain by name, with no dated test."),
    ] = None,
    out: Annotated[
        Path | None, typer.Option(help="Write the sheet to this file instead of printing it.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Print a one-page cram sheet for a dated test, or for a topic with --topic.

    Lists its concepts, weakest first. Changes nothing."""
    from keepfold import cram as cram_mod

    v = open_vault(vault)
    s = cram_mod.sheet(v, test, topic=topic)
    text = cram_mod.render_json(s) if as_json else cram_mod.render_md(s)
    if out is None:
        typer.echo(text, nl=False)
        return
    cram_mod.write(v, out, text)
    typer.echo(f"{len(s['concepts'])} concepts written to {out.name}")
