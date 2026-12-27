"""The git setup a vault gets when it is made or restored: the pre-push block (a vault never
pushes), a commit identity, core.fsync and a first commit of the starter pages.

`keepfold init` and `restore` both call `git_defaults`; it lives in the core so restore need not
import `keepfold.cli` (the import contract forbids that).
"""

import os
from pathlib import Path

from keepfold import session as session_mod
from keepfold.session import _git
from keepfold.vault import Vault
from keepfold.vault_scaffold import PRE_PUSH


def git_defaults(root: Path, vault: Vault, did: list[str], skipped: list[str]) -> None:
    """Set up the git defaults of the vault at `root`; `did` and `skipped` get the lines shown."""
    hook = root / ".git" / "hooks" / "pre-push"
    if hook.exists():
        skipped.append("pre-push hook")
    elif (root / ".git").is_dir():
        vault.write_text(hook, PRE_PUSH)
        os.chmod(hook, 0o755)
        did.append("pre-push hook")
    if not ((root / ".git").is_dir() and session_mod.git_exe()):
        return
    # without an identity every session commit fails silently and `keepfold undo` does nothing
    if not _git(root, "config", "user.email").stdout.strip():
        _git(root, "config", "user.name", "Keepfold")
        _git(root, "config", "user.email", "keepfold@localhost")
        did.append("git identity Keepfold <keepfold@localhost> (this vault only)")
    # git syncs its objects and refs, so a power cut cannot leave a broken history
    if not _git(root, "config", "core.fsync").stdout.strip():
        _git(root, "config", "core.fsync", "committed")
        did.append("git core.fsync committed")
    # the starter pages get a first version, so `keepfold undo` has one to go back to
    if vault.writes and session_mod._commit(vault, "keepfold: init", vault.wrote_since(0)):
        did.append("git commit keepfold: init")
