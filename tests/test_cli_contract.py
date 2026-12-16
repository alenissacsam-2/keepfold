"""What every `keepfold` command must keep: grouped help, plain help text, a cheap import.

These walk the whole command tree, so a new command that breaks a rule fails here. The
`business` group comes from a plugin with its own help and is left out.
"""

from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys
import time

import pytest
import typer
import typer.main
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.cli.root import PANELS

runner = CliRunner()


def _walk(command=None, path=()):
    """(path, click command) for every visible command and group under the root."""
    command = command or typer.main.get_command(app)
    ctx = typer._click.core.Context(command)
    yield path, command
    for name in command.list_commands(ctx) if hasattr(command, "list_commands") else ():
        sub = command.get_command(ctx, name)
        if sub is None or sub.hidden or (not path and name == "business"):
            continue
        yield from _walk(sub, (*path, name))


ALL = list(_walk())
LEAVES_AND_GROUPS = [(path, cmd) for path, cmd in ALL if path]


def _id(item) -> str:
    return " ".join(item[0]) or "keepfold"


def test_every_visible_top_level_command_is_in_a_panel():
    root = typer.main.get_command(app)
    ctx = typer._click.core.Context(root)
    for name in root.list_commands(ctx):
        command = root.get_command(ctx, name)
        if not command.hidden and name != "business":
            assert command.rich_help_panel in PANELS, name


def test_the_panels_list_each_command_once():
    names = [n for panel in PANELS.values() for n in panel]
    assert len(names) == len(set(names))


def test_help_prints_the_panels_in_order():
    out = runner.invoke(app, ["--help"]).output
    at = [out.index(f" {panel} ") for panel in PANELS]
    assert at == sorted(at)


@pytest.mark.parametrize("item", ALL, ids=_id)
def test_help_renders_for_every_command(item):
    path, _ = item
    result = runner.invoke(app, [*path, "--help"])
    assert result.exit_code == 0 and "Usage:" in result.output


def _help_lines(command) -> list[str]:
    return (command.help or "").strip().splitlines()


@pytest.mark.parametrize("item", ALL, ids=_id)
def test_a_summary_line_of_at_most_80_characters_leads_the_help(item):
    lines = _help_lines(item[1])
    assert lines, "no help text"
    assert len(lines[0]) <= 80, lines[0]
    assert len(lines) == 1 or not lines[1].strip(), "the summary is its own paragraph"


# a design-note id (R52, task B7, Tier 0, D6 fix 4) or a module path leaked into help text
LEAK = re.compile(
    r"\b(?:R\d{1,3}[a-z]?|[A-Z]\d{1,2}[a-z]?|Tier \d|task [A-Z]\d+|fix \d)\b"
    r"|\bkeepfold\.[a-z_]+\b|\b[a-z_]+\.py\b|\b_[a-z]+[a-z_]*\(|\bSPEC\b|§"
)


@pytest.mark.parametrize("item", ALL, ids=_id)
def test_help_has_no_task_codes_or_module_names(item):
    path, _ = item
    out = runner.invoke(app, [*path, "--help"], env={"COLUMNS": "200"}).output
    assert not LEAK.findall(out), LEAK.findall(out)


def test_import_leaves_the_heavy_modules_out():
    code = (
        "import sys, keepfold.cli\n"
        "heavy = ('numpy', 'keepfold.index', 'keepfold.index_store', 'keepfold.dashboard',\n"
        "         'keepfold.brainmap', 'keepfold.planner', 'keepfold.levels', 'keepfold.update',\n"
        "         'multiprocessing', 'importlib.metadata')\n"
        "print(','.join(m for m in heavy if m in sys.modules))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


TEN_MOST_USED = [
    ("app",),
    ("setup",),
    ("today",),
    ("ask",),
    ("recall",),
    ("import",),
    ("clip",),
    ("forget",),
    ("backup", "setup"),
    ("doctor",),
]


@pytest.mark.parametrize("path", TEN_MOST_USED, ids=" ".join)
def test_the_ten_most_used_commands_show_examples(path):
    out = runner.invoke(app, [*path, "--help"], env={"COLUMNS": "200"}).output
    assert "Examples:" in out and f"keepfold {' '.join(path)}" in out


def test_today_names_the_longest_session_the_planner_takes():
    from keepfold import planner

    out = runner.invoke(app, ["today", "--help"], env={"COLUMNS": "200"}).output
    assert f"to {planner.MINUTES_MAX} minutes" in out


def _press_ctrl_c(monkeypatch, capsys, argv):
    from keepfold import entry

    monkeypatch.setattr(sys, "argv", ["keepfold", *argv])
    with pytest.raises(SystemExit) as stop:
        entry.main()
    err = capsys.readouterr().err
    assert stop.value.code == 130 and "Traceback" not in err
    return err


def test_ctrl_c_inside_a_command_says_stopped_and_exits_130(monkeypatch, capsys):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("keepfold.cli.study.refuse_if_excluded", interrupted)
    assert _press_ctrl_c(monkeypatch, capsys, ["brief"]).strip() == "Stopped."


def test_ctrl_c_before_the_commands_run_says_stopped_and_exits_130(monkeypatch, capsys):
    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr("keepfold.cli.app", interrupted)
    assert _press_ctrl_c(monkeypatch, capsys, ["brief"]).strip() == "Stopped."


# the status and list commands that print one JSON document (`--json`) instead of text
JSON_COMMANDS = [
    ("watch", "list"),
    ("night", "status"),
    ("model", "status"),
    ("llm", "status"),
    ("browse", "status"),
    ("harvest", "status"),
    ("topics", "status"),
    ("lessons", "list"),
    ("claims",),
    ("exclude", "list"),
]


@pytest.fixture
def mini_vault(tmp_path):
    import shutil
    from pathlib import Path

    root = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", root)
    return root


@pytest.mark.parametrize("path", JSON_COMMANDS, ids=" ".join)
def test_json_prints_one_document_and_nothing_else_on_stdout(path, mini_vault, monkeypatch):
    from keepfold import localllm

    # `llm status` must not look for a runner on this machine
    monkeypatch.setattr(
        localllm, "status", lambda *a, **k: {"lmstudio": None, "runner": None, "error": None}
    )
    args = [*path, "--json"] + (
        [] if path[0] in ("llm", "exclude") else ["--vault", str(mini_vault)]
    )
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert isinstance(json.loads(result.stdout), dict | list)


def test_claims_json_has_the_columns_of_the_text(mini_vault):
    text = runner.invoke(app, ["claims", "--vault", str(mini_vault)]).stdout.splitlines()
    rows = json.loads(runner.invoke(app, ["claims", "--json", "--vault", str(mini_vault)]).stdout)
    assert len(rows) == len(text) and rows
    assert all({"id", "tier", "page", "section", "text", "sample"} <= set(r) for r in rows)
    assert all(f"^{r['id']} " in line for r, line in zip(rows, text, strict=True))


def test_claims_json_refuses_the_other_views(mini_vault):
    result = runner.invoke(app, ["claims", "--json", "--summary", "--vault", str(mini_vault)])
    assert result.exit_code == 1 and "--json" in result.output


def test_setup_exits_1_when_a_check_fails(monkeypatch, tmp_path):
    from keepfold.cli import connect

    def failing_doctor(vault=None):
        raise typer.Exit(1)

    monkeypatch.setattr(connect, "doctor", failing_doctor)
    with pytest.raises(typer.Exit) as stop:
        connect._verify_and_finish(tmp_path, yes=True)
    assert stop.value.exit_code == 1


class _Runner:
    def __init__(self, answer):
        self.answer = answer

    def describe(self):
        return "fake runner"

    def classify(self, text, labels):
        return self.answer


@pytest.mark.parametrize("answer, code", [(("programming", 0.9), 0), (None, 1)])
def test_llm_test_exits_1_when_the_runner_gives_no_valid_answer(monkeypatch, answer, code):
    monkeypatch.setattr("keepfold.cli.llm._local_llm", lambda *a, **k: _Runner(answer))
    assert runner.invoke(app, ["llm", "test"]).exit_code == code


def test_a_closed_stdout_ends_the_process_quietly():
    """`keepfold --help | head`: no traceback and no ignored-exception line, exit 0 or 1."""
    code = "import sys; sys.argv = ['keepfold', '--help']; from keepfold.entry import main; main()"
    proc = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    proc.stdout.close()  # the reader is gone before the first byte is written
    err = proc.stderr.read().decode(errors="replace")
    assert proc.wait(timeout=60) in (0, 1)
    assert "Traceback" not in err and "Exception ignored" not in err and "OSError" not in err


def test_an_unrelated_einval_keeps_its_traceback():
    import errno

    from keepfold.entry import stop_on_ctrl_c

    def bug():
        raise OSError(errno.EINVAL, "Invalid argument")

    with pytest.raises(OSError, match="Invalid argument"):
        stop_on_ctrl_c(bug)()


@pytest.mark.parametrize("flag, code", [("--ann", 1), (None, 0)])
def test_model_download_without_a_vault_says_so_on_stderr(monkeypatch, tmp_path, flag, code):
    """`--ann` asked for an index that was not built (1); the model itself downloaded (0)."""
    from keepfold.cli import model
    from keepfold.vault import VaultError

    def no_vault(*a, **k):
        raise VaultError("no_vault", "no vault here")

    monkeypatch.setattr(model, "_download_setup", lambda: None)
    monkeypatch.setattr(model, "_fetch_search_model", lambda *a: None)
    monkeypatch.setattr(model, "open_vault", no_vault)
    monkeypatch.setattr("keepfold.ann_usearch.install", lambda say: None)
    monkeypatch.setenv("KEEPFOLD_HOME", str(tmp_path))
    result = runner.invoke(app, ["model", "download", *([flag] if flag else [])])
    assert result.exit_code == code, result.output
    assert "no vault indexed" in result.stderr and "no vault indexed" not in result.stdout


# It was 3.4 s. The aim is 1.2 s, but on the maintainer's PC typer and rich alone import in 0.7 s,
# building the 145 commands takes 0.2 s and finding the business plugin 0.2 s, so this holds 1.5 s.
HELP_BUDGET_S = 1.5


@pytest.mark.perf
def test_help_prints_within_its_budget():
    """The first thing a new user types: the median of five runs, through the console entry."""
    code = "import sys; sys.argv = ['keepfold', '--help']; from keepfold.entry import main; main()"
    times = []
    for _ in range(5):
        start = time.perf_counter()
        subprocess.run([sys.executable, "-c", code], capture_output=True, check=True)
        times.append(time.perf_counter() - start)
    assert statistics.median(times) <= HELP_BUDGET_S, times


def test_the_backup_group_shows_its_docstring():
    out = runner.invoke(app, ["backup", "--help"], env={"COLUMNS": "200"}).output
    assert "Subcommands: setup" in out and "age or rage" in out
