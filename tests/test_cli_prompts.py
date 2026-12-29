"""A question never hangs a script (exit 2 with the option that answers it), each class of
VaultError exits with its own code, and every `--yes` has `-y`."""

import pytest
import typer
import typer.main
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.cli.common import EXIT_CODES, ask, cli_command, prompt
from keepfold.vault import VaultError


@pytest.fixture(autouse=True)
def _cli_prompts_have_a_terminal():
    """Overrides conftest's: here stdin is no terminal, as over `ssh host keepfold ...`."""


def _mini(fn) -> typer.Typer:
    mini = typer.Typer()
    mini.command()(fn)
    return mini


def test_ask_without_a_terminal_exits_2_and_names_the_flag():
    @cli_command
    def go() -> None:
        ask("Go ahead?")
        typer.echo("ran")

    r = CliRunner().invoke(_mini(go), [], input="y\n")  # an answer on a pipe is not read
    assert r.exit_code == 2
    assert "this needs an answer; pass --yes" in r.output
    assert "ran" not in r.output
    assert "Aborted" not in r.output


def test_prompt_without_a_terminal_names_its_own_flag_or_asks_for_a_terminal():
    @cli_command
    def go(which: str = "flag") -> None:
        if which == "flag":
            prompt("Code?", flag="--code")
        else:
            prompt("Code?", flag=None)

    r = CliRunner().invoke(_mini(go), [])
    assert (r.exit_code, "pass --code" in r.output) == (2, True)
    r = CliRunner().invoke(_mini(go), ["--which", "none"])
    assert (r.exit_code, "run it in a terminal" in r.output) == (2, True)


def test_a_caller_that_handles_a_closed_stdin_gets_the_abort():
    @cli_command
    def go() -> None:
        try:
            ask("Sure?", soft=True)
        except typer.Abort:
            typer.echo("closed")

    r = CliRunner().invoke(_mini(go), [])
    assert (r.exit_code, "closed" in r.output) == (0, True)


def test_a_real_command_does_not_wait_for_an_answer(root):
    r = CliRunner().invoke(app, ["devices", "revoke", "k-x", "--vault", str(root)], input="y\n")
    assert r.exit_code == 2
    assert "pass --yes" in r.output


@pytest.mark.parametrize(
    ("code", "exit_code"),
    [
        ("invalid_argument", 2),
        ("not_set_up", 3),
        ("vault_locked", 75),
        ("busy", 75),
        ("vault_upgrading", 75),
        ("unknown_id", 1),  # every other code stays 1
        ("disk_full", 1),
    ],
)
def test_each_error_class_has_its_exit_code(code, exit_code):
    @cli_command
    def go() -> None:
        raise VaultError(code, "boom")

    r = CliRunner().invoke(_mini(go), [])
    assert r.exit_code == exit_code
    assert f"error ({code}): boom" in r.output


def test_the_table_is_what_the_guide_documents():
    assert EXIT_CODES == {
        "invalid_argument": 2,
        "not_set_up": 3,
        "vault_locked": 75,
        "busy": 75,
        "vault_upgrading": 75,
    }


def _commands(cmd, path=()):
    yield path, cmd
    for name, sub in getattr(cmd, "commands", {}).items():
        yield from _commands(sub, (*path, name))


def test_every_yes_option_has_the_short_form_y():
    missing = []
    for path, cmd in _commands(typer.main.get_command(app)):
        for p in getattr(cmd, "params", []):
            if "--yes" in getattr(p, "opts", []) and "-y" not in p.opts:
                missing.append(" ".join(path))
    assert not missing


def test_deck_import_takes_apply_and_still_the_old_yes(tmp_path):
    cmd = dict(_commands(typer.main.get_command(app)))[("study", "deck-import")]
    opts = {o: p for p in cmd.params for o in getattr(p, "opts", [])}
    assert "--apply" in opts and not opts["--apply"].hidden
    assert opts["--yes"].hidden and "-y" in opts["--yes"].opts
