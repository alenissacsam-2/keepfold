"""`keepfold ssh-gate`: the forced command that locks a client's ssh key to Keepfold (RM-10).

On the server, an `authorized_keys` line made by `keepfold remote join --print-authorized-key`
runs this instead of the shell. sshd leaves what the client asked for in SSH_ORIGINAL_COMMAND;
the gate splits it on whitespace (no shell reads it), checks every token with the client's own
allow-list (`transport.TOKEN_RE` and `FIXED_FLAGS`), and runs `keepfold` with exactly one of the
shapes a `keepfold remote` client sends, nothing else:

    [keepfold] mcp [--vault P] [--remote-protocol N] [--remote-label L | --remote-excluded]
    [keepfold] remote-hook prime|taint|skill|ping [--client C] [--remote-protocol N]
                 [--remote-label L]
    [keepfold] version --json
    [keepfold] status --json [--vault P]
    [keepfold] app --no-open [--exit-with-stdin] --port N [--vault P]

The leading `keepfold` may be a path ending in `/keepfold`. A refusal is one stderr line naming a
class, exit 126; the command is never echoed. An empty SSH_ORIGINAL_COMMAND (a login) is refused.
The server is Linux, so the allowed command replaces this process (`os.execv`); on Windows it runs
as a child, for tests only. Stdlib and the client's own constants only at import."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
from typing import NamedTuple

from keepfold import clients
from keepfold._proc import NO_WINDOW
from keepfold.remote import transport
from keepfold.remote.label import LABEL_RE
from keepfold.remote.serve import CLIENT_RE, KINDS

REFUSED = 126  # the shell's "found but not allowed to run"
PUBKEY_MAX = 16_384  # bytes read from a public key file
PUBKEY_RE = re.compile(
    r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)"
    r"|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)"
    r" [A-Za-z0-9+/]+={0,3}(?: [^\x00-\x1f\x7f]*)?"
)


class Refused(Exception):
    """A command the gate will not run; the message is a class name, never the command."""


class Shape(NamedTuple):
    """What follows a subcommand: a kind first (remote-hook), flags with no value, options with
    one value, and the ones that must be there."""

    kind: bool = False
    flags: tuple[str, ...] = ()
    opts: tuple[str, ...] = ()
    need: tuple[str, ...] = ()


SHAPES = {
    "mcp": Shape(
        flags=("--remote-excluded",), opts=("--vault", "--remote-protocol", "--remote-label")
    ),
    "remote-hook": Shape(kind=True, opts=("--client", "--remote-protocol", "--remote-label")),
    "version": Shape(flags=("--json",), need=("--json",)),
    "status": Shape(flags=("--json",), opts=("--vault",), need=("--json",)),
    "app": Shape(
        flags=("--no-open", "--exit-with-stdin"),
        opts=("--port", "--vault"),
        need=("--no-open", "--port"),
    ),
}


def _path(value: str) -> bool:
    return bool(clients.REMOTE_PATH.fullmatch(value)) and ".." not in value.split("/")


def _port(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{1,5}", value)) and int(value) in transport.TUNNEL_PORTS


VALID: dict[str, Callable[[str], bool]] = {
    "--vault": _path,
    "--port": _port,
    "--remote-protocol": lambda v: bool(re.fullmatch(r"[0-9]{1,3}", v)),
    "--remote-label": lambda v: bool(LABEL_RE.fullmatch(v)),
    "--client": lambda v: bool(CLIENT_RE.fullmatch(v)),
}


def _strip_program(tokens: list[str]) -> list[str]:
    """`tokens` without a leading `keepfold` or path ending in `/keepfold` (the client's
    keepfold_path); Refused for a path with `..` or a character REMOTE_PATH does not allow."""
    if tokens[0].rsplit("/", 1)[-1] != "keepfold":
        return tokens
    if not _path(tokens[0]):
        raise Refused("a path that is not allowed")
    if len(tokens) == 1:
        raise Refused("no command")
    return tokens[1:]


def _parse(shape: Shape, rest: list[str]) -> list[str]:
    """The words after the subcommand, each one the `shape` names, or Refused."""
    args: list[str] = []
    if shape.kind:  # remote-hook's first word
        if not rest or rest[0] not in KINDS:
            raise Refused("a hook kind that is not allowed")
        args.append(rest[0])
        rest = rest[1:]
    seen: set[str] = set()
    it = iter(rest)
    for tok in it:
        if tok in seen or tok not in (*shape.flags, *shape.opts):
            raise Refused("an argument that is not allowed")
        seen.add(tok)
        args.append(tok)
        if tok in shape.opts:
            value = next(it, "")
            if not value or value[0] == "-" or not VALID[tok](value):
                raise Refused("a value that is not allowed")
            args.append(value)
    if not set(shape.need) <= seen:
        raise Refused("a required argument is missing")
    return args


def check(tokens: list[str]) -> list[str]:
    """The keepfold argv (after the program name) for the client's `tokens`, or Refused."""
    if not tokens:
        raise Refused("no command (a login is not allowed)")
    try:
        transport._check_tokens(tokens)  # the client's own allow-list, one definition
    except ValueError:
        raise Refused("a character or option that is not allowed") from None
    head, *rest = _strip_program(tokens)
    if (shape := SHAPES.get(head)) is None:
        raise Refused("a command that is not allowed")
    return [head, *_parse(shape, rest)]


def main() -> int:
    """`keepfold ssh-gate`: run what SSH_ORIGINAL_COMMAND asks if it is allowed, else exit 126."""
    try:
        args = check(os.environ.get("SSH_ORIGINAL_COMMAND", "").split())
    except Refused as e:
        print(f"keepfold ssh-gate: refused: {e}", file=sys.stderr)
        return REFUSED
    cmd = [sys.executable, "-m", "keepfold", *args]
    if os.name == "nt":  # no exec on Windows; the server is Linux
        # explicit fds 0/1/2: with NO_WINDOW the child has no console, so it must get the ssh pipes
        done = subprocess.run(
            cmd, check=False, stdin=0, stdout=1, stderr=2, creationflags=NO_WINDOW
        )
        return done.returncode
    os.execv(sys.executable, cmd)  # the gate's process becomes keepfold: stdio and exit are its
    return 1  # not reached


def authorized_key_line(pubkey: str) -> str:
    """The one `authorized_keys` line that locks `pubkey` (the text of a .pub file) to this gate.
    ValueError for a private key, for anything but exactly one public-key line, or for a keepfold
    path that sshd's `command="..."` could not carry."""
    if "PRIVATE KEY" in pubkey.upper():
        raise ValueError("that file holds a private key; give the public key (.pub) instead")
    lines = [x for x in pubkey.strip().splitlines() if x.strip()]
    if len(lines) != 1 or not PUBKEY_RE.fullmatch(key := lines[0].strip()):
        raise ValueError("that file is not one ssh public key line (type, base64, comment)")
    exe = clients.mcp_command()
    if not _path(exe) or not exe.startswith("/"):
        raise ValueError("the path of this keepfold has a character authorized_keys cannot carry")
    options = f'restrict,port-forwarding,permitopen="127.0.0.1:*",command="{exe} ssh-gate"'
    return f"{options} {key}"
