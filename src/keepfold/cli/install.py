"""Taking Keepfold out and the commands the installers call: `uninstall`, `capture`, `selftest`
and the hidden `_parse-child`.

`uninstall_steps` is shared with the app's Uninstall button. The vault is never deleted, and
`~/.keepfold` only with `--remove-app-data` after a confirm.
"""

import contextlib
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli import common
from keepfold.cli.connect import disconnect
from keepfold.cli.root import app


def _stop_autostart(say) -> bool:
    """Turn off the Keepfold app's start at login; True when that failed."""
    from keepfold import update
    from keepfold.app import desktop

    if update.mode() == "app" and sys.platform == "darwin":  # SMAppService, not a file
        try:
            desktop.set_autostart(False)
            say("The Keepfold app no longer starts at login.")
        except ValueError as e:
            say(str(e))
            return True
    elif (f := desktop.autostart_file()) is not None:
        if f.exists():
            f.unlink()
            say(f"removed {f}")
    elif sys.platform == "win32":
        desktop.set_autostart(False)
        say("The Keepfold app no longer starts with Windows.")
    return False


def _systemctl_user(*args: str):
    from keepfold._proc import NO_WINDOW

    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        timeout=30,
        creationflags=NO_WINDOW,
        stdin=subprocess.DEVNULL,
    )


def _remove_ollama_unit(say) -> bool:
    """Stop and delete the Linux Ollama service Setup wrote (Ollama itself stays); True when
    its unit file could not be deleted."""
    from keepfold.app import wizard

    unit = wizard._ollama_unit()
    if not unit.exists():
        return False
    try:
        if _systemctl_user("disable", "--now", unit.name).returncode != 0:
            say("systemctl could not stop the Ollama service; removing its unit file anyway.")
    except OSError, subprocess.SubprocessError:
        say("systemctl is not available; removing the Ollama service's unit file anyway.")
    try:
        unit.unlink()
        say(f"removed {unit}")
    except OSError as e:
        say(f"could not remove {unit}: {e}")
        return True
    # best effort: the reload only makes systemd forget the removed unit
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        _systemctl_user("daemon-reload")
    return False


def uninstall_steps(say) -> bool:
    """`keepfold uninstall`'s steps, shared with the app's Uninstall Keepfold… (server
    app_uninstall): disconnect every AI app, turn off both login entries, delete the
    ~/.local/bin link. The rest still runs after a failed step; True when one failed."""
    import types

    from keepfold.app import actions

    failed = False
    try:
        disconnect()
    except typer.Exit:  # an AI app's file could not be changed: the rest still runs
        failed = True
    actions.login(types.SimpleNamespace(say=say), None, False)  # the page's switch, off
    failed |= _stop_autostart(say)
    link = Path.home() / ".local" / "bin" / "keepfold"
    if link.is_symlink():  # a real file there is not ours to delete
        link.unlink()
        say(f"removed {link}")
    failed |= _remove_ollama_unit(say)
    say("Ollama and its models stay; remove them from your apps list if you no longer want them.")
    return failed


def _confirm_data_removal(home: Path, vault, *, yes: bool, yes_backups: bool) -> tuple[bool, bool]:
    """List Keepfold's data folders and ask whether to delete them and, separately, the
    backups. Returns (delete the folders, delete backups/ too)."""
    from keepfold import appdata

    rows = appdata.folders(home, vault)
    typer.echo(i18n.t("Keepfold's data folders:"))
    for p, n, is_vault in rows:
        typer.echo(
            f"  {p.name:<12} {appdata.human(n):>9}"
            + ("  (your vault: kept)" if is_vault else "  (kept)" if p.name in appdata.KEPT else "")
        )
    if not rows:
        typer.echo("  none")
    data_ok = bool(rows) and (yes or common.ask("Delete these folders (never your vault)?"))
    b = next((n for p, n, v in rows if p.name == appdata.BACKUPS and not v), None)
    backups_ok = (
        data_ok
        and b is not None
        and (
            yes_backups
            or common.ask(
                f"backups/ holds {appdata.human(b)} of your backup zips. Delete them too? "
                "(--yes does not answer this)",
                flag="--yes-backups",
                default=False,
            )
        )
    )
    return data_ok, backups_ok


def _removal_hint() -> str:
    """How to remove the program itself, for the way this copy was installed."""
    from keepfold import update

    mode = update.mode()
    if mode == "app" and sys.platform == "darwin":
        return "Move Keepfold to the Trash from Applications."
    if mode == "app":
        return "Remove the app: sudo apt remove keepfold"
    if mode == "installer":
        return "Use Settings > Apps > Keepfold."
    return "Remove the program: uv tool uninstall keepfold"


@app.command()
def uninstall(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask first.")] = False,
    remove_app_data: Annotated[
        bool,
        typer.Option(
            "--remove-app-data",
            help="Also delete Keepfold's own folders in ~/.keepfold "
            "(models, logs, chat copies...), after a confirm. Never your vault.",
        ),
    ] = False,
    yes_backups: Annotated[
        bool,
        typer.Option(
            "--yes-backups",
            help="With --remove-app-data: also delete backups/ without the second question.",
        ),
    ] = False,
) -> None:
    """Take Keepfold out of your AI apps and stop it starting at login.

    Your vault and ~/.keepfold are kept unless --remove-app-data; the last line says how to remove
    the program."""
    from keepfold import appdata

    link = Path.home() / ".local" / "bin" / "keepfold"
    home = Path.home() / ".keepfold"
    vault = appdata.config_vault(home)
    data_ok = backups_ok = False
    if remove_app_data:
        data_ok, backups_ok = _confirm_data_removal(home, vault, yes=yes, yes_backups=yes_backups)
    if not yes:
        typer.echo(
            "This will:\n  1. Remove Keepfold from every AI app it is connected to "
            "(backups beside each file).\n  2. Stop the browsing receiver starting at "
            "login.\n  3. Stop the Keepfold app starting at login.\n  4. Delete the "
            f"{link} link, if it is one.\nYour vault and ~/.keepfold are kept."
        )
        if not common.ask("Go ahead?"):
            typer.echo(i18n.t("Nothing changed."))
            return
    failed = uninstall_steps(typer.echo)
    if data_ok:
        failed |= appdata.remove(home, vault, typer.echo, backups=backups_ok)
    typer.echo(_removal_hint())
    typer.echo(
        "Your vault is kept; delete it yourself if you want it gone."
        if data_ok
        else "Your vault and ~/.keepfold are kept; delete them yourself if you want them gone."
    )
    if failed:
        raise typer.Exit(1)


CAPTURE_WAIT_S = 60  # a cold start of the app: its server, then its windows


@app.command(hidden=True)  # what GNOME's quick capture shortcut runs
def capture() -> None:
    """Show the Keepfold app's quick capture box, starting the app first when none runs."""
    from keepfold import app_bundle
    from keepfold.app import server

    if url := server.running_url():
        if server.show_capture(url):
            return
        typer.echo(
            i18n.t(
                "Quick capture comes with the Keepfold app's window; this Keepfold runs in "
                "the browser."
            ),
            err=True,
        )
        raise typer.Exit(1)
    app_bundle.start_app()
    end = time.monotonic() + CAPTURE_WAIT_S
    while time.monotonic() < end:  # the box exists once the app's windows do
        time.sleep(0.5)
        if (url := server.running_url()) and server.show_capture(url):
            return
    typer.echo(i18n.t("The Keepfold app did not start in time."), err=True)
    raise typer.Exit(1)


@app.command(hidden=True)  # the frozen apps' smoke test (release-apps.yml)
def selftest() -> None:
    """Import every Keepfold module and read every package data file; exit 1 on the first
    failure. Catches what a PyInstaller build missed."""
    from keepfold import selftest as st

    try:
        typer.echo(st.run())
    except st.Failed as e:
        typer.echo(f"selftest failed: {e}", err=True)
        raise typer.Exit(1) from None


@app.command("_parse-child", hidden=True)  # the frozen apps' PDF/.docx parse child
def parse_child() -> None:
    """Parse documents from stdin in a child process; see more_sources._child_argv."""
    from keepfold import more_sources

    more_sources._parse_child()
