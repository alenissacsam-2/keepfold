"""`keepfold remote`: this computer's AI apps use a Keepfold vault that lives on a server you reach
over ssh. This package is the client's core: `config` (remote.json), `label` (the folder label the
server sees instead of a path) and `transport` (the only place ssh argv is built). Stdlib only at
import, because the AI apps' hooks load it on every prompt.

Rules it keeps: remote.json never falls back to a local vault (that would split the memory in
two), and the label can only add exposure or refusal on the server, never remove it."""

from __future__ import annotations

import os
from pathlib import Path

from keepfold import kfhome

REMOTE_PROTOCOL = 1  # what `keepfold version --json` reports as `remote_protocol`
CLIENT_PROTOCOLS = frozenset({REMOTE_PROTOCOL})  # server protocols this client can talk to
SERVER_PROTOCOLS = frozenset({REMOTE_PROTOCOL})  # client protocols this server accepts
HOOK_CAP_S = 3.0  # wall clock for one hook forward: a slow server must not stall a prompt
# the server's share of it for `remote-hook prime`: the rest is ssh's handshake and start-up
REMOTE_PRIME_BUDGET_S = 1.5
# fills the refusing reader's "{excluded}" slot for an excluded folder on the client: it is true
# and carries no path; it reads "the folder open in the AI app (on its own computer) is excluded"
REMOTE_EXCLUDED = "open in the AI app (on its own computer)"


def remote_json_path() -> Path:
    """~/.keepfold/remote.json, beside team.json (outside the vault, which the server holds)."""
    return kfhome.home() / "remote.json"


def joined() -> bool:
    """This computer joined a server (one stat: the hooks ask this first)."""
    return remote_json_path().is_file()


def state_dir(*, create: bool = False) -> Path:
    """~/.keepfold/remote/: the client's taint stamps, nudge marks and ssh control sockets.
    `create` makes it, owner-only on POSIX (ssh refuses a control socket in a shared folder)."""
    path = remote_json_path().parent / "remote"
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            path.chmod(0o700)  # mkdir's mode does not apply to an existing folder
    return path
