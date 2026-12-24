"""The vault's git checks: no remote and a pre-push hook, private browse pages and the chat
archive kept out of git, the git identity and the newest commit."""

from __future__ import annotations

from pathlib import Path

from keepfold import vault_format
from keepfold.session import _git, git_choice, git_exe
from keepfold.vault import CHAT_ARCHIVE, PRIVATE_BROWSE_DIR, Vault

__all__ = (
    "_old_repo",
    "_remote_warn",
    "check_git",
    "check_private_browse_git",
    "check_chat_archive_git",
    "check_browse_legacy",
    "_history_warn",
    "check_git_identity",
    "_ago",
    "check_git_state",
)


def _old_repo(root: Path) -> bool:
    """git is off but the vault still has a repo git can read: its remotes and history still
    matter for privacy, so those read-only checks still run."""
    return (root / ".git").exists() and git_exe() is not None


def _remote_warn(name: str, remotes: list[str], off: bool) -> tuple[str, str, str, str]:
    return (
        "WARN",
        name,
        ("git is off in your settings, but the vault's repo still has " if off else "")
        + f"remotes: {', '.join(remotes)}",
        "Remove them with `git remote remove <name>`; a push would publish private "
        "people pages and voice samples. The vault stays local.",
    )


def _git_off_row(name: str, root: Path) -> tuple[str, str, str, str]:
    """The row while git is off in the settings: remotes of an old repo still matter."""
    if _old_repo(root) and (remotes := _git(root, "remote").stdout.split()):
        return _remote_warn(name, remotes, off=True)
    return (
        "PASS",
        name,
        "git is off in your settings (your choice): Keepfold keeps no "
        "history of the vault and `keepfold undo` is off",
        "",
    )


def _repo_problem(name: str, root: Path) -> tuple[str, str, str, str] | None:
    """The row for a missing git, repo or pre-push hook, else None."""
    if not (root / ".git").is_dir() and git_exe() is None:
        return (
            "WARN",
            name,
            "git is not installed, so the vault has no history and undo does nothing",
            "Install git: in the Keepfold app, Status → Git → Install Git "
            "(Windows; or run `winget install --id Git.Git -e --scope user`); else get it "
            "from git-scm.com. The app then starts the vault's history by itself; from a "
            "terminal, run `keepfold init <vault>` after the install.",
        )
    if not (root / ".git").is_dir():
        return "FAIL", name, "the vault has no git repo", "Run `keepfold init <vault>`."
    if not (root / ".git" / "hooks" / "pre-push").is_file():
        return "FAIL", name, "no pre-push hook", "Run `keepfold init <vault>` to add it."
    return None


def check_git(root: Path) -> tuple[str, str, str, str]:
    """PASS when the vault's git has no remote and a pre-push hook; else the problem found."""
    name = "Vault git: no remote, push blocked"
    root = Path(root).resolve()
    if not git_choice()[0]:
        return _git_off_row(name, root)
    if problem := _repo_problem(name, root):
        return problem
    remotes = _git(root, "remote").stdout.split()
    if remotes:
        return _remote_warn(name, remotes, off=False)
    return "PASS", name, "no remote; pre-push hook present", ""


def _no_private_check_row(name: str, root: Path) -> tuple[str, str, str, str] | None:
    """The row when there is nothing to look for in git (off, kept by choice, no repo)."""
    from keepfold.browse import forget

    git_on, kept = git_choice()
    if not git_on:
        if _old_repo(root) and (n := forget.private_in_history(root)):
            return _history_warn(name, n)
        return "PASS", name, "git is off in your settings (see Vault git)", ""
    if kept:
        return "PASS", name, "private browsing pages are kept in git by your choice", ""
    if not (root / ".git").exists():
        return "PASS", name, "no repo (see Vault git)", ""
    return None


def _private_tracking_row(name: str, root: Path) -> tuple[str, str, str, str] | None:
    """The row when private browse pages are tracked, or the folder is not ignored, else None."""
    if _git(root, "ls-files", "--", PRIVATE_BROWSE_DIR).stdout.strip():
        return (
            "WARN",
            name,
            "browse/private/ is still tracked by git",
            "Run `keepfold browse import` once (it untracks the folder), or run "
            "`git rm -r --cached browse/private` in the vault and commit.",
        )
    if not _git(root, "check-ignore", "-q", PRIVATE_BROWSE_DIR + "/x.md").returncode:
        return None
    if not (root / PRIVATE_BROWSE_DIR).exists():  # an older vault, nothing private yet
        return (
            "PASS",
            name,
            "no private pages yet; the .gitignore line is added before the first one",
            "",
        )
    return (
        "WARN",
        name,
        "browse/private/ is not in the vault's .gitignore",
        f"Run `keepfold init {root}` or `keepfold browse import`; either adds the line.",
    )


def check_private_browse_git(root: Path) -> tuple[str, str, str, str]:
    """Private browse pages must not be in the vault's git. Keepfold untracks them on the
    next browse import, but never rewrites history; this says how."""
    from keepfold.browse import forget

    name = "Private browsing out of git"
    root = Path(root)
    if row := _no_private_check_row(name, root):
        return row
    if row := _private_tracking_row(name, root):
        return row
    if n := forget.private_in_history(root):
        return _history_warn(name, n)
    return "PASS", name, "browse/private/ is ignored and in no commit", ""


def check_chat_archive_git(root: Path) -> tuple[str, str, str, str]:
    """Imported chat pages sit in archive/chats/, which the vault's .gitignore keeps out
    of git."""
    name = "Chat archive out of git"
    root = Path(root)
    if not (root / ".git").exists():
        return "PASS", name, "no repo (see Vault git)", ""
    rooms = vault_format.layout(root) == vault_format.ROOMS_LAYOUT
    chats = Vault.ROOM_CHATS if rooms else CHAT_ARCHIVE  # this layout's; the other is ignored too
    if _git(root, "check-ignore", "-q", chats + "/x.md").returncode:
        return (
            "WARN",
            name,
            f"{chats}/ is not in the vault's .gitignore",
            f"Run `keepfold init {root}` or `keepfold chats archive`; either adds the line.",
        )
    if tracked := _git(root, "ls-files", "--", CHAT_ARCHIVE, Vault.ROOM_CHATS).stdout.strip():
        where = Vault.ROOM_CHATS if Vault.ROOM_CHATS in tracked else CHAT_ARCHIVE
        return (
            "WARN",
            name,
            f"{where}/ is still tracked by git",
            f"Run `git rm -r --cached {where}` in the vault and commit.",
        )
    return "PASS", name, f"{chats}/ is ignored", ""


def check_browse_legacy(root: Path) -> tuple[str, str, str, str]:
    """The browse files from before the store (`browse.legacy`), not read in yet."""
    from keepfold.browse import legacy

    name = "Old browse files"
    left = legacy.pending(Vault(root))
    if not left:
        return "PASS", name, "none left to read in", ""
    return (
        "WARN",
        name,
        f"{len(left)} not read into the browsing store yet: "
        + ", ".join(Path(r).name for r in left),
        "Run `keepfold browse import` (or open the app): it reads them in and renames each "
        "to <name>.migrated.",
    )


def _history_warn(name: str, n: int) -> tuple[str, str, str, str]:
    return (
        "WARN",
        name,
        f"{n} commit{'s' * (n != 1)} in the vault's git history hold private browse pages",
        "They are no longer committed, but old commits keep them. To remove them, "
        "back up the vault, then in it run `git filter-repo --path browse/private "
        '--invert-paths` (or `git filter-branch --index-filter "git rm -r -q --cached '
        '--ignore-unmatch browse/private" -- --all`), then `git reflog expire '
        "--expire=now --all` and `git gc --prune=now`. Keepfold never rewrites history "
        "itself.",
    )


def check_git_identity(root: Path) -> tuple[str, str, str, str]:
    """With no git identity every session commit fails silently, so `keepfold undo` has
    nothing to revert."""
    name = "Vault git identity"
    if not git_choice()[0]:
        return "PASS", name, "git is off in your settings (see Vault git)", ""
    if not (Path(root) / ".git").is_dir():
        return "PASS", name, "no repo (see Vault git)", ""
    email = _git(Path(root), "config", "user.email").stdout.strip()
    if not email:
        return (
            "WARN",
            name,
            "git has no user.email here, so session commits fail and `keepfold undo` does nothing",
            f"Run `keepfold init {root}`; it sets Keepfold <keepfold@localhost> for this "
            "vault only.",
        )
    return "PASS", name, email, ""


def _ago(seconds: float) -> str:
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= n:
            k = int(seconds // n)
            return f"{k} {unit}{'s' * (k != 1)} ago"
    return "just now"


def check_git_state(root: Path) -> list[tuple[str, str, str, str]]:
    """The age of the vault's newest commit, and whether a git lock is left in its repo."""
    import time

    last, lock = "Last vault commit", "index.lock present"
    root = Path(root)
    if not git_choice()[0]:
        return [
            ("PASS", n, "git is off in your settings (see Vault git)", "") for n in (last, lock)
        ]
    if not (root / ".git").is_dir():
        return [("PASS", n, "no repo (see Vault git)", "") for n in (last, lock)]
    t = _git(root, "log", "-1", "--format=%ct").stdout.strip()
    rows = [("PASS", last, _ago(time.time() - int(t)) if t.isdigit() else "none yet", "")]
    try:
        age = time.time() - (root / ".git" / "index.lock").stat().st_mtime
    except OSError:
        return [*rows, ("PASS", lock, "no", "")]
    return [
        *rows,
        (
            "WARN",
            lock,
            f"yes, {_ago(age)}",
            "A git command may still be running. If none is, Keepfold removes a lock "
            "older than 10 minutes by itself, or delete .git/index.lock in the vault.",
        ),
    ]
