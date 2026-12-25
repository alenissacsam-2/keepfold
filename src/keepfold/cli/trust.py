"""The `trust` group: stop trusting an AI app, or trust it again (keepfold.trust)."""

from __future__ import annotations

from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

trust_app = typer.Typer(
    no_args_is_help=True,
    help="Stop trusting an AI app, or trust it again.\n\n"
    "An app you stop trusting keeps what it wrote, but Keepfold stops serving that to every app, "
    "refuses what the app tries to write, and leaves its grades out of your levels. "
    "`keepfold trust on` brings it all back.",
)
APP = Annotated[str, typer.Argument(help="The app's name as `keepfold trust list` shows it.")]


@trust_app.command("off")
@cli_command
def trust_off(app: APP, vault: VaultOpt = None) -> None:
    """Stop trusting an app (undo with `keepfold trust on`)."""
    from keepfold import trust

    trust.set_trusted(open_vault(vault), app, False)
    typer.echo(f"no longer trusting {app}: its notes are left out and its writes are refused")


@trust_app.command("on")
@cli_command
def trust_on(app: APP, vault: VaultOpt = None) -> None:
    """Trust an app again: everything it wrote is served and counted as before."""
    from keepfold import trust

    trust.set_trusted(open_vault(vault), app, True)
    typer.echo(f"trusting {app} again")


@trust_app.command("list")
@cli_command
def trust_list(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """List the apps Keepfold has seen and whether each is trusted."""
    from keepfold import trust, xray

    v = open_vault(vault)
    off = trust.load(v)
    seen = {str(r.get("client")) for r in xray.rows(v) if r.get("client")}
    rows = [{"app": a, "trusted": a not in off} for a in sorted(seen | off)]
    if json_out:
        echo_json(rows)
        return
    for r in rows:
        typer.echo(f"{r['app']}: {'trusted' if r['trusted'] else 'NOT trusted'}")
    if not rows:
        typer.echo(i18n.t("No AI app has called Keepfold yet."))
