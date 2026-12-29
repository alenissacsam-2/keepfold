"""The commands that run a server: `keepfold mcp` (the MCP tools over stdio) and
`keepfold brain` (the one background process per vault that the hooks and the app ask).
Neither commits on its own: their sessions commit.
"""

from typing import Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command
from keepfold.cli.root import app


@app.command()
@cli_command
def mcp(
    ctx: typer.Context,
    *,
    vault: VaultOpt = None,
    role: Annotated[
        str, typer.Option(help="owner (default) or reader; fixed for this server's life.")
    ] = "owner",
    private: Annotated[
        bool,
        typer.Option(
            "--private",
            help="Also serve keepfold_browse_search over every browse page, private "
            "ones included. For local models only; needs browse.private_mcp: true.",
        ),
    ] = False,
    remote_protocol: Annotated[str | None, typer.Option(hidden=True)] = None,
    remote_label: Annotated[str | None, typer.Option(hidden=True)] = None,
    remote_excluded: Annotated[bool, typer.Option("--remote-excluded", hidden=True)] = False,
) -> None:
    """Serve the Keepfold MCP tools over stdio."""
    from keepfold import entry, mcp_server, remote_guard  # the mcp SDK is only needed here

    # `keepfold remote` starts this over ssh; the three hidden options are its folder label
    remote = entry.remote_args(remote_protocol, remote_label, remote_excluded, private)
    from keepfold import remote as joined_to

    # as entry._serve_mcp: a joined computer serves its server, never a local vault; an explicit
    # --vault (not KEEPFOLD_VAULT) and --private stay local, and --remote-* is a server in use
    source = ctx.get_parameter_source("vault")  # typer vendors click: compare by name
    explicit = getattr(source, "name", "") == "COMMANDLINE"
    if not (explicit or private or remote) and joined_to.joined():
        entry._relay_to_server()
    remote_guard.enforce(vault)  # over SSH: only from an encrypted disk
    mcp_server.main(vault, role, private, remote)  # the console script runs it without this CLI


@app.command()
@cli_command
def brain(vault: VaultOpt = None) -> None:
    """Run this vault's brain, the background process the hooks and app ask.

    It is the one process per vault that the hooks and the app ask. Another brain already holding
    the vault makes this exit at once, with no error. It stops after 20 minutes with no connection.
    Normally started for you; there is no need to run it by hand."""
    from keepfold import brain_host
    from keepfold.vault import vault_dir

    raise typer.Exit(brain_host.run(vault_dir(vault)))
