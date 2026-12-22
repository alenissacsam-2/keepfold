"""The process entry: `keepfold` takes the cheapest path for what it was asked to do.

The hooks (`taint`, `prime-hook`, `skill-hook`) and `keepfold mcp` run without importing the CLI
(typer and each command's modules cost about half a second every time), so a prompt or a connect
stays fast.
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

from keepfold import taint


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
    if sys.argv[1:2] == ["taint"]:  # after every Read and Bash, so the no is decided first
        raw = taint.read_stdin()
        try:
            quiet = taint._exposing(raw) is None
        except Exception:  # noqa: BLE001  (garbage stdin: taint.run() would write nothing either)
            quiet = True
        if quiet:  # it reads no home and writes nothing, so the ~/.cortex move (migrate below)
            return  # waits for the next call that does more
    if sys.argv[1:2] == ["skill-hook"]:  # after every Skill and Agent call: no CLI import
        raw = taint.read_stdin()
    taint.cap_blas()
    from keepfold import migrate  # first: ~/.cortex moves before anything reads the home

    if (code := migrate.at_start(sys.argv)) is not None:
        raise SystemExit(code)
    # `--client codex|gemini` (keepfold.ai_apps writes it into those apps' hooks)
    client = sys.argv[3] if sys.argv[2:3] == ["--client"] and len(sys.argv) > 3 else None
    if raw is not None:  # taint's, or skill-hook's: nothing on stdout, exit 0
        if sys.argv[1:2] == ["skill-hook"]:
            from keepfold import skill_hook

            skill_hook.run(raw)
        else:
            taint.run(raw)
        return
    if sys.argv[1:2] == ["prime-hook"]:  # fires on every prompt: skip the CLI import too
        if taint.joined_team():  # the plugin's hook primes from the team, as `business hook`
            try:
                taint.utf8_stdio()  # as the CLI's callback does for `keepfold business hook`
                if taint.to_team(["hook", "--client", client or "claude-code"]) is None:
                    taint.read_stdin()  # no business package: nothing to prime from, and no split
            except Exception as e:  # noqa: BLE001  (a hook never fails the chat)
                from keepfold import crashlog  # a hook's stderr is unseen

                crashlog.record("prime_hook", e)
            return
        from keepfold import brain_client

        raw, pending = taint.read_stdin(), None
        start = time.monotonic()
        out = brain_client.prime(raw, client or "claude-code")  # the running app first
        cold = out is None  # no app to ask, or it refused before acting: the cold path
        if cold:
            from keepfold import logwriter, prime_hook

            logwriter.EXIT_S = 1.0  # its X-ray rows wait at most this at exit, after the answer
            out, pending = prime_hook.answer(
                raw,
                *([client] if client else []),
                budget=max(prime_hook.BUDGET - (time.monotonic() - start), 0.5),
            )
        if out:
            sys.stdout.write(out)
        if cold:
            sys.stdout.flush()  # the answer first: the ring row never delays it
            late = pending is not None and pending.is_alive()
            prime_hook.ring_add(
                prime_hook.root_for(),
                {
                    "c": "cold-late" if late else "cold",
                    "ms": round((time.monotonic() - start) * 1000),
                },
            )
        if pending is not None and pending.is_alive():
            sys.stdout.flush()  # a prime still running past its budget must not hold the exit
            logwriter.at_exit()  # os._exit skips atexit: the late X-ray row first
            os._exit(0)
        return
    if sys.argv[1:2] == ["mcp"] and (opts := _mcp_options(sys.argv[2:])) is not None:
        taint.utf8_stdio()  # as the CLI's callback does
        from keepfold import mcp_proxy  # the proxy imports neither the SDK

        if mcp_proxy.wanted(opts.get("private", False)):  # nor keepfold.vault; falls to mcp_server
            try:
                if code := mcp_proxy.main(**opts):
                    raise SystemExit(code)
            except KeyboardInterrupt:
                raise SystemExit(130) from None
            except Exception as e:  # the in-process fallback's VaultError, as below
                from keepfold.vault import VaultError

                if not isinstance(e, VaultError):
                    raise
                print(f"error ({e.code}): {e}", file=sys.stderr)
                raise SystemExit(1) from None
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
        return
    from keepfold.cli import app

    app()


def _mcp_options(args: list[str]) -> dict | None:
    """`keepfold mcp`'s options in the forms AI apps' entries use (`--vault PATH`, `--role R`,
    `--private`), so the server starts without importing the CLI (typer and every command's
    modules: about half a second of each connect). None runs the CLI: anything else (--help,
    `--x=y`, a repeat, a value typer would expand on Windows: ~ $ % * ? [) or shell completion."""
    if any(k.upper().startswith("_KEEPFOLD") for k in os.environ):  # typer's _KEEPFOLD_COMPLETE
        return None
    got, rest = {}, iter(args)
    for a in rest:
        if a == "--private" and "private" not in got:
            got["private"] = True
        elif (
            a in ("--vault", "--role")
            and a[2:] not in got
            and (v := next(rest, ""))
            and v[0] != "-"
            and not set(v) & set("~$%*?[")
        ):
            got[a[2:]] = v
        else:
            return None
    vault = got.get("vault") or os.environ.get("KEEPFOLD_VAULT")  # typer: an empty one is unset
    return {
        "vault": Path(vault) if vault else None,
        "role": got.get("role", "owner"),
        "private": got.get("private", False),
    }
