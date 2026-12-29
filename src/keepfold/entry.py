"""The process entry: `keepfold` takes the cheapest path for what it was asked to do.

The hooks (`taint`, `prime-hook`, `skill-hook`, `file-guard`), `keepfold mcp` and
`keepfold --version` run without importing the CLI (typer and each command's modules cost about
half a second every time), so a prompt or a connect stays fast.
The helpers they use live in `keepfold.taint` and are called as `taint.X`, so a test can patch
them there.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import sys
import time
from pathlib import Path

from keepfold import file_guard, remote_guard, taint


def stopped() -> None:
    """Ctrl+C: say so on stderr and exit 130, the code a shell reports for it, with no traceback."""
    print("Stopped.", file=sys.stderr)
    raise SystemExit(130)


def _stdout_gone() -> bool:
    """True when stdout's reader has gone: its buffered text cannot be flushed any more."""
    try:
        sys.stdout.flush()
    except OSError, ValueError:
        return True
    return False


def reader_gone() -> None:
    """`keepfold ... | head`: exit 1 with no traceback. Stdout points at the null device first
    (the recipe of the Python docs), so the interpreter's final flush does not raise again."""
    # no stdout to point away: nothing is left to flush either
    with contextlib.suppress(OSError, ValueError):
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    raise SystemExit(1)


def stop_on_ctrl_c(run):
    """The Ctrl+C and broken-pipe handler of the `keepfold` process, for what runs outside a
    command (start-up, the hooks). Inside a command the root group calls `stopped` too, because
    typer would exit 130 without a word; a command with clean-up of its own catches the interrupt
    first. Windows reports a closed pipe as OSError EINVAL, so that counts as a closed pipe only
    when stdout cannot be flushed: any other EINVAL is a bug and keeps its traceback."""

    @functools.wraps(run)
    def guarded() -> None:
        try:
            run()
        except KeyboardInterrupt:
            stopped()
        except BrokenPipeError:
            reader_gone()
        except OSError as e:
            if e.errno != errno.EINVAL or not _stdout_gone():
                raise
            reader_gone()

    return guarded


@stop_on_ctrl_c
def main() -> None:
    """The `keepfold` console script."""
    raw = None
    if sys.argv[1:2] in (["file-guard"], ["ssh-gate"]):  # no CLI import, no migrate
        _first_command()
        return
    if sys.argv[1:2] == ["taint"]:  # after every Read and Bash, so the no is decided first
        raw = taint.read_stdin()
        if _taint_is_quiet(raw):  # it reads no home and writes nothing, so the ~/.cortex move
            return  # (migrate below) waits for the next call that does more
    if sys.argv[1:2] == ["skill-hook"]:  # after every Skill and Agent call: no CLI import
        raw = taint.read_stdin()
    taint.cap_blas()
    from keepfold import migrate  # first: ~/.cortex moves before anything reads the home

    if (code := migrate.at_start(sys.argv)) is not None:
        raise SystemExit(code)
    # `--client codex|gemini` (keepfold.ai_apps writes it into those apps' hooks)
    client = _client_arg()
    if raw is not None:  # taint's, or skill-hook's: nothing on stdout, exit 0
        _run_exposure_hook(raw)
    elif sys.argv[1:2] in (["prime-hook"], ["remote-hook"]):  # no CLI import for either
        _prompt_hook(client)
    elif sys.argv[1:2] == ["mcp"] and (opts := _mcp_options(sys.argv[2:])) is not None:
        _announce()
        _serve_mcp(opts)
    elif sys.argv[1:] in (["--version"], ["remote", "mcp"]):  # two commands with no CLI build
        _bare_command()
    else:
        _announce()
        _cli_or_shell()


def _cli_or_shell() -> None:
    """Bare `keepfold` opens the shell when keepfold.tui.gate wants it; any other command, or
    the gate's no, runs the CLI (which prints the help for a bare call)."""
    if not sys.argv[1:] and _shell_wanted():
        from keepfold.tui import app as tui_app

        raise SystemExit(tui_app.main())
    from keepfold.cli import app

    app()


def _first_command() -> None:
    """`file-guard` (before every file tool call) and `ssh-gate` (what a locked ssh key runs on
    the server, keepfold.remote.gate: it execs the allowed command or exits 126)."""
    if sys.argv[1] == "file-guard":
        sys.stdout.write(file_guard.run(taint.read_stdin()))
        return
    from keepfold.remote import gate

    raise SystemExit(gate.main())


def _prompt_hook(client: str | None) -> None:
    """`prime-hook` (fires on every prompt) or `remote-hook` (a remote client's hook, over ssh)."""
    if sys.argv[1] == "prime-hook":
        _prime_hook(client)
    else:
        _remote_hook()


def _bare_command() -> None:
    """`keepfold --version` (the same line as cli/root.py's) and `keepfold remote mcp` (the AI
    apps' entry on a joined computer: the relay to its server)."""
    if sys.argv[1] == "remote":
        _relay_to_server()
        return
    from importlib.metadata import version

    print(f"keepfold {version('keepfold')}")


def _shell_wanted() -> bool:
    """Whether bare `keepfold` opens the shell (keepfold.tui.gate: the fallbacks are there)."""
    from keepfold.tui import gate

    return gate.wanted(os.environ)


def _client_arg() -> str | None:
    """The value of a `--client X` that directly follows the command, else None."""
    return sys.argv[3] if sys.argv[2:3] == ["--client"] and len(sys.argv) > 3 else None


def _announce() -> None:
    """Tell a mover of this computer's state that this process reads its pointer (not the
    hooks: they end in seconds)."""
    from keepfold import localstate_move

    localstate_move.announce(background=True)


def _taint_is_quiet(raw: str) -> bool:
    """Whether the taint hook has nothing to do for `raw`; garbage stdin counts as quiet, as
    taint.run() would write nothing either."""
    try:
        return taint._exposing(raw) is None
    except Exception:  # noqa: BLE001
        return True


def _run_exposure_hook(raw: str) -> None:
    """The taint or skill-hook run: it reads `raw`, writes nothing and exits 0. On a computer
    that joined a server the payload goes there (keepfold.remote.hooks), never to a local vault."""
    from keepfold import remote

    skill = sys.argv[1:2] == ["skill-hook"]
    if remote.joined():
        from keepfold.remote import hooks

        (hooks.forward_skill if skill else hooks.forward_taint)(raw)
    elif skill:
        from keepfold import skill_hook

        skill_hook.run(raw)
    else:
        taint.run(raw)


def _prime_hook(client: str | None) -> None:
    """`keepfold prime-hook`: the running app answers first, else the cold path in this process.
    On a team-joined computer the plugin's hook primes from the team instead."""
    if taint.joined_team():  # as `business hook`
        _prime_from_team(client)
        return
    from keepfold import remote

    if remote.joined():  # the server primes; this computer's vault is never read or written
        from keepfold.remote import hooks

        hooks.forward_prime(taint.read_stdin(), client)
        return
    from keepfold import brain_client

    raw = taint.read_stdin()
    start = time.monotonic()
    out = brain_client.prime(raw, client or "claude-code")  # the running app first
    if out is None:  # no app to ask, or it refused before acting: the cold path
        _prime_cold(raw, client, start)
    elif out:
        sys.stdout.write(out)


def _remote_hook() -> None:
    """`keepfold remote-hook KIND` (hidden): what a `keepfold remote` client's hooks run here
    over ssh. Its answer is on stdout, its refusal one line on stderr, its code the exit."""
    from keepfold.remote import serve

    taint.utf8_stdio()
    if code := serve.main(sys.argv[2:], sys.stdin.buffer):
        raise SystemExit(code)


def _prime_from_team(client: str | None) -> None:
    """Prime from the team through the business package; a hook never fails the chat."""
    try:
        taint.utf8_stdio()  # as the CLI's callback does for `keepfold business hook`
        if taint.to_team(["hook", "--client", client or "claude-code"]) is None:
            taint.read_stdin()  # no business package: nothing to prime from, and no split
    except Exception as e:  # noqa: BLE001
        from keepfold import crashlog  # a hook's stderr is unseen

        crashlog.record("prime_hook", e)


def _prime_cold(
    raw: str,
    client: str | None,
    start: float,
    *,
    names: list[str] | None = None,
    budget: float | None = None,
) -> None:
    """The prime hook with no app to ask: answer in this process within the budget (`budget`
    seconds from `start`, else prime_hook.BUDGET), then log the ring row. A prime still running
    past its budget must not hold the exit. `names`: see prime_hook.answer."""
    from keepfold import logwriter, prime_hook

    logwriter.EXIT_S = 1.0  # its X-ray rows wait at most this at exit, after the answer
    out, pending = prime_hook.answer(
        raw,
        *([client] if client else []),
        budget=max((budget or prime_hook.BUDGET) - (time.monotonic() - start), 0.5),
        names=names,
    )
    if out:
        sys.stdout.write(out)
    sys.stdout.flush()  # the answer first: the ring row never delays it
    late = pending is not None and pending.is_alive()
    prime_hook.ring_add(
        prime_hook.root_for(),
        {"c": "cold-late" if late else "cold", "ms": round((time.monotonic() - start) * 1000)},
    )
    if pending is not None and pending.is_alive():
        sys.stdout.flush()
        logwriter.at_exit()  # os._exit skips atexit: the late X-ray row first
        os._exit(0)


def _relay_to_server() -> None:
    """`keepfold remote mcp`: relay this process's stdio to the joined server's `keepfold mcp`
    (keepfold.remote.relay; the exit code is its own)."""
    taint.utf8_stdio()
    from keepfold.remote import relay

    raise SystemExit(relay.main(sys.stdin.buffer, sys.stdout.buffer))


def _joined_to_server(opts: dict) -> bool:
    """Whether this `keepfold mcp` serves the joined server instead of a local vault: the plugin's
    fixed `keepfold mcp` (no --vault on argv) on a computer with remote.json. KEEPFOLD_VAULT does
    not count (a project's env must not split the memory), an explicit --vault serves that vault,
    the browse-search flag stays local by rule, and a call with --remote-* is a server being used
    by another computer's relay, which must serve here, never hand over again."""
    if "--vault" in sys.argv[2:] or opts.get("private") or "remote" in opts:
        return False
    from keepfold import remote

    return remote.joined()


def _serve_mcp(opts: dict) -> None:
    """`keepfold mcp` with options `_mcp_options` understood: through the brain's proxy when it
    is wanted, else the server in this process. On a computer that joined a server, the server."""
    if _joined_to_server(opts):
        _relay_to_server()
    taint.utf8_stdio()  # as the CLI's callback does
    remote_guard.enforce(opts.get("vault"))  # over SSH: only from an encrypted disk; once, here
    from keepfold import mcp_proxy  # the proxy imports neither the SDK

    if mcp_proxy.wanted(opts.get("private", False)):  # nor keepfold.vault; falls to mcp_server
        _mcp_through_proxy(mcp_proxy, opts)
        return
    from keepfold import mcp_server
    from keepfold.vault import VaultError

    try:
        mcp_server.main(**opts)
    except VaultError as e:  # as cli._errors prints it
        print(f"error ({e.code}): {e}", file=sys.stderr)
        raise SystemExit(1) from None
    except KeyboardInterrupt:  # as typer exits on Ctrl+C
        raise SystemExit(130) from None


def _mcp_through_proxy(mcp_proxy, opts: dict) -> None:
    """Run the brain's proxy; its in-process fallback's VaultError prints as the CLI prints it."""
    try:
        if code := mcp_proxy.main(**opts):
            raise SystemExit(code)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as e:
        from keepfold.vault import VaultError

        if not isinstance(e, VaultError):
            raise
        print(f"error ({e.code}): {e}", file=sys.stderr)
        raise SystemExit(1) from None


def _mcp_options(args: list[str]) -> dict | None:
    """`keepfold mcp`'s options in the forms AI apps' entries use (`--vault PATH`, `--role R`,
    `--private`), so the server starts without importing the CLI (typer and every command's
    modules: about half a second of each connect). None runs the CLI: anything else (--help,
    `--x=y`, a repeat, a value typer would expand on Windows: ~ $ % * ? [) or shell completion.
    `--remote-protocol N`, `--remote-label L` and `--remote-excluded` (what `keepfold remote`
    sends: the client's folder label, see keepfold.remote) add a "remote" entry; a bad one
    ends the process here with its exit code (2 bad, 3 unsupported protocol), never silently."""
    if any(k.upper().startswith("_KEEPFOLD") for k in os.environ):  # typer's _KEEPFOLD_COMPLETE
        return None
    got, rest = {}, iter(args)
    for a in rest:
        if a in ("--private", "--remote-excluded") and a[2:] not in got:
            got[a[2:]] = True
        elif (
            a in ("--vault", "--role", "--remote-protocol", "--remote-label")
            and a[2:] not in got
            and (v := next(rest, ""))
            and v[0] != "-"
            and not set(v) & set("~$%*?[")
        ):
            got[a[2:]] = v
        else:
            return None
    vault = got.get("vault") or os.environ.get("KEEPFOLD_VAULT")  # typer: an empty one is unset
    remote = remote_args(
        got.get("remote-protocol"),
        got.get("remote-label"),
        got.get("remote-excluded", False),
        got.get("private", False),
    )
    return {
        "vault": Path(vault) if vault else None,
        "role": got.get("role", "owner"),
        "private": got.get("private", False),
        **({} if remote is None else {"remote": remote}),  # absent: the options as before
    }


def remote_args(protocol: str | None, label: str | None, excluded: bool, private: bool):
    """The RemoteArgs the `--remote-*` options of `keepfold mcp` give, or None when there are
    none. A refusal prints its one line on stderr and exits (the typer command uses this too)."""
    if protocol is None and label is None and not excluded:
        return None
    from keepfold.remote.label import RemoteArgs, RemoteArgsError

    try:
        remote = RemoteArgs.parse(protocol, label, excluded)
        if private:  # the local-model search over browsing stays on this computer, by rule
            raise RemoteArgsError("keepfold: --remote-* cannot be used with --private", 2)
    except RemoteArgsError as e:
        print(e, file=sys.stderr)
        raise SystemExit(e.code) from None
    return remote
