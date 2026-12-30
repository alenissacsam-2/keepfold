"""Keepfold started inside an SSH session (a VPS or any server reached over SSH) runs only from
an encrypted disk: a lost, stolen or retired server must not hand over the notes.

`enforce` runs once at the start of `keepfold mcp` and `keepfold app`, never per call and never
for hooks; `allowed` is the same decision without the exit. It asks `fde.status` (the doctor's
probe; unknown counts as off) for the vault's disk and, when it is another volume, for the disk of
~/.keepfold (logs, local state, brain keys), and refuses with one stderr line naming each path that
failed, and exit code 1; stdout stays clean for the MCP protocol. The override is the config
key `remote.allow_unencrypted_disk: true`, which logs the risk on every start instead.
Local use (no SSH_CONNECTION or SSH_CLIENT) is never checked.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import kfhome

if TYPE_CHECKING:  # fde loads only inside an SSH session
    from keepfold.fde import Status

SSH_VARS = ("SSH_CONNECTION", "SSH_CLIENT")  # set by sshd for the session's processes
OVERRIDE = "allow_unencrypted_disk"  # under `remote:` in ~/.keepfold/config.yaml


def over_ssh(env: Mapping[str, str] | None = None) -> bool:
    """Whether `env` (default: this process's) marks an SSH session."""
    env = os.environ if env is None else env
    return any(env.get(name) for name in SSH_VARS)


def _vault_to_check(vault: Path | None) -> Path | None:
    """`vault`, else config.yaml's; None when there is none to check (the start then fails on its
    own, with its own message) or this computer serves a joined team through the bridge."""
    from keepfold import taint
    from keepfold.vault import VaultError, vault_dir

    if vault is None and taint.joined_team():
        return None
    try:
        return vault_dir(vault)
    except VaultError:
        return None


def _same_volume(a: Path, b: Path) -> bool:
    """Whether the nearest existing folders of `a` and `b` share a volume (False: cannot tell)."""
    from keepfold import fde

    try:
        return os.stat(fde._existing(a)).st_dev == os.stat(fde._existing(b)).st_dev
    except OSError:
        return False


def _volumes(vault: Path) -> list[Path]:
    """The folders whose disks must be encrypted: the vault, and ~/.keepfold (logs, local state,
    the brain's keys) when it sits on another volume. Same volume: one probe, not two."""
    state = kfhome.home()
    return [vault] if _same_volume(vault, state) else [vault, state]


def allowed(
    vault: Path | None,
    *,
    env: Mapping[str, str] | None = None,
    cfg: dict | None = None,
    probe: Callable[[Path], Status] | None = None,
) -> tuple[bool, str]:
    """(may start, one stderr line). `(True, "")`: not an SSH session, or every disk is encrypted.
    `(True, warning)`: a disk is not known to be encrypted, and `remote.allow_unencrypted_disk`
    is on.
    `(False, refusal)`: not known to be encrypted, no override; the line names each path that
    failed. Never exits or prints (`enforce` does). `env`, `cfg` and `probe` are for tests."""
    if not over_ssh(env) or (root := _vault_to_check(vault)) is None:
        return True, ""
    from keepfold import fde, taint

    ask = probe or fde.status
    bad = [(p, s.state) for p in _volumes(root) if not (s := ask(p)).on]
    if not bad:
        return True, ""
    where = " and ".join(f"{p} ({state})" for p, state in bad)
    cfg = taint.config() if cfg is None else cfg
    remote = cfg.get("remote")
    risk = "a lost, stolen or retired server hands over your notes"
    if isinstance(remote, dict) and remote.get(OVERRIDE) is True:
        return True, (
            f"keepfold: warning: remote.{OVERRIDE} is on and the disk holding {where} is not "
            f"known to be encrypted; {risk}."
        )
    return False, (
        f"keepfold: refusing to start over SSH: the disk holding {where} is not known to be "
        f"encrypted; {risk}. {fde.how_to()} To run anyway, set remote.{OVERRIDE}: true in "
        "~/.keepfold/config.yaml."
    )


def enforce(
    vault: Path | None,
    *,
    env: Mapping[str, str] | None = None,
    cfg: dict | None = None,
    probe: Callable[[Path], Status] | None = None,
) -> None:
    """Print `allowed`'s line on stderr (never stdout) and exit 1 when it refuses."""
    ok, line = allowed(vault, env=env, cfg=cfg, probe=probe)
    if line:
        print(line, file=sys.stderr)
    if not ok:
        raise SystemExit(1)
