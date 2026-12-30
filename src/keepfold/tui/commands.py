"""The slash commands: the table the popup lists, fuzzy matching, and running one typed line.

A command either moves to a page, prints (it runs as a child `keepfold` and its output becomes
the Home transcript entry), needs the real terminal (the shell gives it back: `Suspend`), or is
the shell's own (`/add`, `/app`, `/help`, `/clear`, `/quit`). A line without a slash is a
`/recall`. User text reaches a child only as one argv item after `--`, never through a shell.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from keepfold.tui import jobs, study, transcript
from keepfold.tui.canvas import DIM
from keepfold.tui.messages import say
from keepfold.tui.transcript import Entry


class Command(NamedTuple):
    name: str
    desc: str
    arg: str | None  # what it needs typed after the name, or None


class Suspend(NamedTuple):
    """A command that needs the real terminal: the loop folds out, runs it, and folds back."""

    argv: list[str]
    name: str


Handler = Callable[..., str | None]
QUIT = "quit"
FLAG_PREFIX = "-"


def _page(name: str) -> Handler:
    def go(shell, arg: str, now: float, line: str) -> str | None:
        shell.goto(name, now)
        return None

    return go


def _study(shell, arg: str, now: float, line: str) -> str | None:
    shell.goto("today", now)
    study.begin(shell)
    return None


def _search(shell, arg: str, now: float, line: str) -> str | None:
    shell.goto("search", now)
    shell.set_text(arg, now - 1)
    return None


def _help(shell, arg: str, now: float, line: str) -> str | None:
    shell.overlay = "keys"
    return None


def _clear(shell, arg: str, now: float, line: str) -> str | None:
    shell.log.clear()
    shell.goto("home", now)
    return None


def _quit(shell, arg: str, now: float, line: str) -> str | None:
    return QUIT


def _ask(shell, line: str, key: str, hint: str, now: float) -> None:
    entry = shell.begin(line, now)
    entry.lines = [transcript.warn_line(say(key), hint)]


def _child(shell, entry: Entry, argv: list[str]) -> None:
    """Run `keepfold <argv>` off the draw loop; the entry fills in when it ends."""
    entry.busy = say("cmd.busy.run")
    columns = shell.columns()

    def done(result: Any) -> None:
        entry.busy = ""
        entry.lines = _result_lines(result)

    shell.spawner.spawn(lambda: jobs.run_child(argv, columns), done)


def _result_lines(result: jobs.Result | Exception) -> list[transcript.Line]:
    """The transcript lines for a finished child run (or the error that stopped it)."""
    if isinstance(result, Exception):
        return [transcript.warn_line(say("cmd.no_start", problem=type(result).__name__))]
    code, output, problem = result
    lines = transcript.plain_lines(output) or [transcript.dim(say("cmd.no_output"))]
    if problem == "timeout":
        lines.append(transcript.warn_line(say("cmd.timeout", seconds=jobs.CHILD_TIMEOUT_S)))
    elif problem:
        lines.append(transcript.warn_line(say("cmd.no_start", problem=problem.partition(": ")[2])))
    elif code:
        lines.append(transcript.warn_line(say("cmd.exit", code=code)))
    return lines


def _text_command(argv: list[str], ask_key: str, hint: str) -> Handler:
    """A command that prints `keepfold <argv> -- <typed words>` and needs some words."""

    def run(shell, arg: str, now: float, line: str) -> str | None:
        if not arg:
            _ask(shell, line, ask_key, hint, now)
            return None
        _child(shell, shell.begin(line, now), [*argv, "--", arg])
        return None

    return run


def _plain_command(argv: list[str]) -> Handler:
    def run(shell, arg: str, now: float, line: str) -> str | None:
        _child(shell, shell.begin(line, now), argv)
        return None

    return run


def _doctor(shell, arg: str, now: float, line: str) -> str | None:
    if arg not in ("", "--fix"):
        shell.begin(line, now).lines = [transcript.warn_line(say("cmd.doctor.args"))]
    elif arg:
        shell.actions.append(Suspend(["doctor", "--fix"], "/doctor --fix"))  # it asks questions
    else:
        _child(shell, shell.begin(line, now), ["doctor"])
    return None


def _setup(shell, arg: str, now: float, line: str) -> str | None:
    shell.actions.append(Suspend(["setup"], "/setup"))
    return None


def _hub(shell, arg: str, now: float, line: str) -> str | None:
    word, _, host = arg.partition(" ")
    host = host.strip()  # before the flag check: "/hub join  --yes" must not slip past it
    if word == "test":
        _child(shell, shell.begin(line, now), ["remote", "test"])
    elif word == "join" and host and not host.startswith(FLAG_PREFIX):
        shell.actions.append(Suspend(["remote", "join", host], "/hub join"))
    else:
        shell.goto("hub", now)
    return None


def _app(shell, arg: str, now: float, line: str) -> str | None:
    started = jobs.detach(["app"])
    shell.toast_at("\u2197 " + say("app.opening") if started else say("app.failed"), now)
    return None


def _add(shell, arg: str, now: float, line: str) -> str | None:
    if not arg:
        _ask(shell, line, "cmd.ask.add", "/add <text>", now)
        return None
    entry = shell.begin(line, now)
    if shell.joined:
        entry.lines = [transcript.warn_line(say("add.hub"))]
    elif shell.runner is None:
        entry.lines = [transcript.warn_line(say("add.novault"), "/setup")]
    else:
        shell.save_thought(entry, arg, now, shell.runner)
    return None


# (name, description id, what it needs typed, handler)
_TABLE: list[tuple[str, str, str | None, Handler]] = [
    ("/home", "cmd.home", None, _page("home")),
    ("/today", "cmd.today", None, _page("today")),
    ("/study", "cmd.study", None, _study),
    ("/search", "cmd.search", "arg.words", _search),
    ("/brain", "cmd.brain", None, _page("brain")),
    ("/hub", "cmd.hub", None, _hub),
    ("/settings", "cmd.settings", None, _page("settings")),
    (
        "/recall",
        "cmd.recall",
        "arg.words",
        _text_command(["recall"], "cmd.ask.recall", "/recall <words>"),
    ),
    ("/add", "cmd.add", "arg.text", _add),
    ("/status", "cmd.status", None, _plain_command(["status"])),
    ("/doctor", "cmd.doctor", None, _doctor),
    ("/setup", "cmd.setup", None, _setup),
    ("/app", "cmd.app", None, _app),
    ("/clear", "cmd.clear", None, _clear),
    ("/help", "cmd.help", None, _help),
    ("/quit", "cmd.quit", None, _quit),
]
CMDS = [Command(name, say(desc), say(arg) if arg else None) for name, desc, arg, _h in _TABLE]
NAMES = {cmd.name for cmd in CMDS}
HANDLERS = {name: handler for name, _d, _a, handler in _TABLE}


def fuzzy(query: str, text: str) -> tuple[int, list[int]] | None:
    """Subsequence match: (score, positions) or None. A lower score is a tighter, earlier match."""
    haystack, positions, start = text.lower(), [], 0
    for ch in query.lower():
        found = haystack.find(ch, start)
        if found < 0:
            return None
        positions.append(found)
        start = found + 1
    gaps = sum(positions[i] - positions[i - 1] - 1 for i in range(1, len(positions)))
    return (gaps + 2 * positions[0] if positions else 0), positions


def match_cmds(text: str) -> list[tuple[Command, list[int]]]:
    """Commands for what is typed after the slash, best first: [(command, hit positions)]."""
    if not text.startswith("/") or " " in text:
        return []
    found = []
    for order, cmd in enumerate(CMDS):
        got = fuzzy(text[1:], cmd.name[1:])
        if got:
            found.append((got[0], order, cmd, [p + 1 for p in got[1]]))
    found.sort(key=lambda item: (item[0], item[1]))
    return [(cmd, positions) for _score, _order, cmd, positions in found]


def run(shell, line: str, now: float) -> str | None:
    """Run one submitted line; returns 'quit' to leave."""
    name, _, arg = line.partition(" ")
    arg = arg.strip()
    if not line.startswith("/"):
        name, arg = "/recall", line
    handler = HANDLERS.get(name)
    if handler is None:
        entry = shell.begin(line, now)
        entry.lines = [
            transcript.warn_line(say("cmd.unknown", name=name), say("cmd.unknown.hint"), DIM)
        ]
        return None
    return handler(shell, arg, now, line)
