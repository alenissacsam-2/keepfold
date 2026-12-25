"""The `bot` group: the Telegram bot that takes notes, lists what is due and asks the daily review
on your phone (keepfold.bot). Off until you run `setup` and `on`. The app polls Telegram while it
runs and the bot is on; the token goes to the credential store, never into your notes."""

from __future__ import annotations

from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, cli_command, echo_json

bot_app = typer.Typer(
    no_args_is_help=True,
    help="A Telegram bot for your phone: capture, what is due, the daily review.\n\n"
    "Off by default. Make a bot with @BotFather, run `keepfold bot setup`, `keepfold bot pair`, "
    "send the code to your bot as /pair <code>, then `keepfold bot on`.",
)


@bot_app.command("setup")
@cli_command
def bot_setup(
    token: Annotated[
        str,
        typer.Option(
            prompt="Bot token from @BotFather", hide_input=True, help="Asked, not echoed."
        ),
    ],
) -> None:
    """Keep the bot's token in your credential store (it is not shown again)."""
    from keepfold import credstore
    from keepfold.bot import state

    state.set_token(token)
    typer.echo(f"Token stored in {credstore.backend()}. Next: keepfold bot pair")


@bot_app.command("pair")
@cli_command
def bot_pair() -> None:
    """Show a 6-digit code to pair your phone.

    Send `/pair <code>` to your bot from your phone within 10 minutes; that chat becomes the
    only one the bot answers."""
    from keepfold.bot import state
    from keepfold.vault import VaultError

    if state.token() is None:
        raise VaultError("invalid_argument", "Run `keepfold bot setup` first.")
    typer.echo(f"Send this to your bot: /pair {state.new_code()}")


@bot_app.command("on")
@cli_command
def bot_on() -> None:
    """Switch the bot on: the running app starts asking Telegram for your messages."""
    from keepfold.bot import state
    from keepfold.vault import VaultError

    if state.token() is None:
        raise VaultError("invalid_argument", "Run `keepfold bot setup` first.")
    state.set_enabled(True)
    typer.echo(i18n.t("Phone bot on. It runs while the Keepfold app runs."))


@bot_app.command("off")
@cli_command
def bot_off() -> None:
    """Switch the bot off: no request goes to Telegram."""
    from keepfold.bot import state

    state.set_enabled(False)
    typer.echo(i18n.t("Phone bot off. Nothing goes to Telegram."))


@bot_app.command("forget")
@cli_command
def bot_forget() -> None:
    """Switch it off and remove the token and the paired chat."""
    from keepfold.bot import state

    state.forget()
    typer.echo(i18n.t("Phone bot removed: off, token deleted, chat unpaired."))


@bot_app.command("status")
@cli_command
def bot_status(json_out: JsonOpt = False) -> None:
    """Show whether the bot is on, has a token and is paired."""
    from keepfold.bot import state

    v = state.view()
    if json_out:
        echo_json(v)
        return
    last = v["last"] or {}
    typer.echo(
        f"{'on' if v['on'] else 'off'}; token {'stored' if v['token'] else 'missing'}; "
        f"{'paired' if v['paired'] else 'not paired'}; "
        f"{v['ignored']} messages from other chats ignored"
        + (
            f"; last poll {'ok' if last.get('ok') else 'failed (' + str(last.get('why')) + ')'}"
            if last
            else ""
        )
    )
