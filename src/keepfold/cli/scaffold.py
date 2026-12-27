"""`keepfold init`, the code behind it, and the `sample` group.

`init_vault` makes the vault folders, starter pages, .gitignore, git repo and pre-push hook
(a vault never pushes). It is safe to rerun and never changes an existing note. It points
`~/.keepfold/config.yaml` at the vault only when that names none, or with `--default`.
"""

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n, taint
from keepfold.cli.common import (
    VaultOpt,
    cli_command,
    config_path,
    open_vault,
    upgrade_vault_format,
    write_config,
)
from keepfold.cli.root import app

if TYPE_CHECKING:
    from keepfold.vault import Vault


def _obsidian(vault: Vault, did: list, skipped: list) -> None:
    """Graph colours and Bases views. colorGroups are set only when graph.json has none or only
    old Keepfold defaults (order matters, so merging into the user's own groups would scramble
    them); every other graph setting is kept."""
    from keepfold import vault_format
    from keepfold.cli.vault_layout import COLOR_GROUPS, OLD_COLOR_GROUPS, bases, color_groups

    rooms = vault_format.layout(vault.root) == vault_format.ROOMS_LAYOUT
    graph = vault.root / ".obsidian" / "graph.json"
    data = json.loads(graph.read_text(encoding="utf-8")) if graph.exists() else {}
    have = [g.get("query") for g in data.get("colorGroups") or []]
    new = [{"query": q, "color": {"a": 1, "rgb": int(h, 16)}} for q, h in color_groups(rooms)]
    ours = {q for q, _ in OLD_COLOR_GROUPS} | ({q for q, _ in COLOR_GROUPS} if rooms else set())
    if have == [g["query"] for g in new]:
        skipped.append(".obsidian/graph.json colorGroups")
    elif set(have) <= ours:  # none, or only Keepfold's own (the old layout's too, once in rooms)
        data["colorGroups"] = new
        graph.parent.mkdir(exist_ok=True)
        vault.write_text(graph, json.dumps(data, indent=2) + "\n")
        did.append(".obsidian/graph.json colorGroups")
    else:
        skipped.append(".obsidian/graph.json colorGroups (custom colour groups)")
    for rel, text in bases(rooms).items():
        if (vault.root / rel).exists():
            skipped.append(rel)
        else:
            (vault.root / rel).parent.mkdir(parents=True, exist_ok=True)
            vault.write_text(vault.root / rel, text)
            did.append(rel)


@app.command()
@cli_command
def init(
    path: Path,
    default: Annotated[
        bool,
        typer.Option("--default", help="Make this the default vault even when one is already set."),
    ] = False,
    layout: Annotated[
        str,
        typer.Option(
            help="`rooms` (the default): a new vault with numbered room folders "
            "(1-me, 4-knowledge, ...); "
            "`legacy`: one folder per kind. An older Keepfold opens a rooms vault read-only."
        ),
    ] = "rooms",
) -> None:
    """Create or adopt a vault (idempotent; never touches notes).

    Points ~/.keepfold at it when no default vault is set yet, or with --default."""
    from keepfold.vault import Vault

    print_init_report(*init_vault(path.resolve(), default=default, layout=layout))
    upgrade_vault_format(Vault(path.resolve()))  # a new vault takes every format step
    typer.echo(i18n.t("Next: run `keepfold app`"))


def print_init_report(did: list[str], skipped: list[str], warned: list[str] = ()) -> None:
    for line in did:
        typer.echo(f"created  {line}")
    for line in skipped:
        typer.echo(f"skipped  {line} (exists)")
    for line in warned:
        typer.echo(f"warning  {line}")


INSTALL_MARKER = "keepfold-install.txt"  # installer/setup_install.py drops it in the install folder


def install_folder(p: Path) -> Path | None:
    """The KeepfoldSetup.exe install folder `p` is in (or is), else None."""
    p = Path(p).resolve()
    return next((d for d in (p, *p.parents) if (d / INSTALL_MARKER).is_file()), None)


@dataclass
class _InitLog:
    """What `init_vault` did, left alone and warned about: the three lists it returns."""

    did: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warned: list[str] = field(default_factory=list)

    def write_if_missing(self, vault: Vault, rel: str, text: str) -> None:
        """Write `rel` into the vault unless it exists; either way say which. A `me/<page>.md`
        is the page of the vault's layout (`1-me/` in the rooms one), named `rel` in the lists."""
        path = vault.path_for("me", rel[3:-3]) if rel.startswith("me/") else vault.root / rel
        if path.exists():
            self.skipped.append(rel)
        else:
            vault.write_text(path, text)
            self.did.append(rel)


def _check_root(root: Path) -> None:
    """Raise when `root` is a file, or inside the folder Keepfold is installed in."""
    from keepfold.vault import VaultError

    if root.exists() and not root.is_dir():
        raise VaultError("invalid_argument", f"{root} is a file; pick a folder.")
    if inst := install_folder(root):
        raise VaultError(
            "invalid_argument",
            f"{root} is inside the folder Keepfold is installed "
            f"in ({inst}); uninstalling Keepfold empties that folder. Pick another "
            "folder for your notes.",
        )


def _add_ignore_lines(vault: Vault, private_kept: bool, log: _InitLog) -> None:
    """Older vaults: append the .gitignore lines that are missing; the private line only while
    private browsing stays out of git (the default)."""
    from keepfold import vault_format
    from keepfold.cli.vault_layout import (
        CHAT_ARCHIVE_IGNORE,
        FORMAT_KEEP,
        PRIVATE_BROWSE_IGNORE,
        ROOM_CHAT_IGNORE,
        TMP_IGNORE,
        WORKSPACE_IGNORE,
    )

    rooms = vault_format.layout(vault.root) == vault_format.ROOMS_LAYOUT
    ignore = vault.root / ".gitignore"
    old = ignore.read_text(encoding="utf-8")
    for line in (
        FORMAT_KEEP,
        WORKSPACE_IGNORE,
        *(() if private_kept else (PRIVATE_BROWSE_IGNORE,)),
        CHAT_ARCHIVE_IGNORE,
        *((ROOM_CHAT_IGNORE,) if rooms else ()),
        TMP_IGNORE,
    ):
        if line not in old.splitlines():
            old += ("" if old.endswith("\n") or not old else "\n") + line + "\n"
            vault.write_text(ignore, old)
            log.did.append(".gitignore line")
    if private_kept:
        from keepfold.browse.forget import drop_private_ignore

        if drop_private_ignore(vault):
            log.did.append(".gitignore: browse/private/ kept in git (your choice)")


def _git_init(root: Path, log: _InitLog) -> None:
    """`git init` unless the folder has a repo; a missing git is a warning, not an error."""
    from keepfold import session as session_mod
    from keepfold.session import _git
    from keepfold.vault import VaultError

    if (root / ".git").exists():
        log.skipped.append("git init")
    elif session_mod.git_exe() is None:
        log.warned.append(
            "git not found: no vault history or push block yet; install git, then "
            "rerun `keepfold init` or `keepfold setup`"
        )
    else:
        r = _git(root, "init", "-q")
        if r.returncode:
            raise VaultError("invalid_argument", f"git init failed: {r.stderr.strip()}")
        log.did.append("git init")


def _git_defaults(root: Path, vault: Vault, log: _InitLog) -> None:
    """The pre-push block, a commit identity, fsync and a first commit of the starter pages."""
    from keepfold import session as session_mod
    from keepfold.cli.vault_layout import PRE_PUSH
    from keepfold.session import _git

    hook = root / ".git" / "hooks" / "pre-push"
    if hook.exists():
        log.skipped.append("pre-push hook")
    elif (root / ".git").is_dir():
        vault.write_text(hook, PRE_PUSH)
        os.chmod(hook, 0o755)
        log.did.append("pre-push hook")
    if not ((root / ".git").is_dir() and session_mod.git_exe()):
        return
    # without an identity every session commit fails silently and `keepfold undo` does nothing
    if not _git(root, "config", "user.email").stdout.strip():
        _git(root, "config", "user.name", "Keepfold")
        _git(root, "config", "user.email", "keepfold@localhost")
        log.did.append("git identity Keepfold <keepfold@localhost> (this vault only)")
    # git syncs its objects and refs, so a power cut cannot leave a broken history
    if not _git(root, "config", "core.fsync").stdout.strip():
        _git(root, "config", "core.fsync", "committed")
        log.did.append("git core.fsync committed")
    # the starter pages get a first version, so `keepfold undo` has one to go back to
    if vault.writes and session_mod._commit(vault, "keepfold: init", vault.wrote_since(0)):
        log.did.append("git commit keepfold: init")


def _start_layout(vault: Vault, layout: str, created: bool, log: _InitLog) -> bool:
    """Stamp a new vault `rooms-1` when asked; True when the vault is in the rooms layout (it
    was, or now is). An existing vault in the old layout keeps it, with a warning."""
    from keepfold import vault_format

    rooms = vault_format.layout(vault.root) == vault_format.ROOMS_LAYOUT
    if layout == "rooms" and not rooms:
        if created and not (vault.root / vault_format.STAMP).exists():
            vault_format.write_stamp(vault, created=True, layout=vault_format.ROOMS_LAYOUT)
            log.did.append(vault_format.STAMP)
            return True
        log.warned.append("this vault has notes in the old layout: `keepfold vault move-to-rooms`")
    return rooms


def _own_data_folder(root: Path, created: bool) -> None:
    """A stamped vault gets its folder for this computer's own data (keepfold.localstate_move):
    a new vault has no stores, so that is all it takes and they never sit in the vault folder. An
    adopted folder goes through the automatic trigger (which leaves a source checkout alone).
    Silent, and never a reason for `init` to fail: the next start tries again."""
    from keepfold import localstate_move

    try:
        (localstate_move.ensure if created else localstate_move.auto)(root)
    except Exception:  # noqa: BLE001  (the data stays in the vault folder, which is always safe)
        logging.getLogger(__name__).debug("local-state: not set up by init", exc_info=True)


def init_vault(
    root: Path, default: bool = False, *, layout: str = "rooms"
) -> tuple[list[str], list[str], list[str]]:
    """The work of `keepfold init`: (created, skipped, warnings). The ~/.keepfold pointer moves
    only when it names no vault yet or `default` is set (every chat's hook and server read it).
    `layout`: `rooms` makes a NEW vault in the room folders (format 2: an older Keepfold opens it
    read-only); a vault that has notes already keeps its layout (`keepfold vault move-to-rooms`
    moves)."""
    from keepfold import doctor as doctor_mod
    from keepfold import session as session_mod
    from keepfold import vault_format
    from keepfold.cli.vault_layout import (
        GITIGNORE,
        ME_PAGES,
        ROOM_SECTIONS,
        ROOMS_GITIGNORE,
        SECTIONS,
    )
    from keepfold.vault import Vault, VaultError

    if layout not in ("legacy", "rooms"):
        raise VaultError("invalid_argument", "The layout is `legacy` or `rooms`.")

    _check_root(root)
    created = not root.exists() or not any(root.iterdir())  # else an adopted folder: "pre-1.0"
    root.mkdir(parents=True, exist_ok=True)
    vault = Vault(root)
    log = _InitLog()
    rooms = _start_layout(vault, layout, created, log)
    # a new vault opens for its owner only; an existing one changes only through
    # `keepfold doctor --fix-permissions`
    if created and (why := doctor_mod.lock_down(root)):
        log.warned.append(why)
    for name in ROOM_SECTIONS if rooms else SECTIONS:
        (log.skipped if (root / name).is_dir() else log.did).append(f"{name}/")
        (root / name).mkdir(exist_ok=True)
    for rel, text in (
        (".keepfold/config.yaml", "schema: 1\n"),
        (".gitignore", ROOMS_GITIGNORE if rooms else GITIGNORE),
        (".gitattributes", "* text=auto eol=lf\n"),  # keep LF despite core.autocrlf
    ):
        log.write_if_missing(vault, rel, text)
    git_on, private_kept = session_mod.git_choice()
    _add_ignore_lines(vault, private_kept, log)
    _obsidian(vault, log.did, log.skipped)
    for rel, text in ME_PAGES.items():
        log.write_if_missing(vault, rel, text)
    if vault_format.AUTO_STAMP and vault_format.write_stamp(vault, created=created):
        log.did.append(vault_format.STAMP)
    _own_data_folder(root, created)
    if git_on:
        _git_init(root, log)
        _git_defaults(root, vault, log)
    else:  # the owner's choice; an existing .git is left as it is
        log.skipped.append("git (off in settings)")
    return point_config_at_vault(root, default, log.did, log.skipped, log.warned)


def point_config_at_vault(
    root: Path, default: bool, did: list[str], skipped: list[str], warned: list[str]
) -> tuple[list[str], list[str], list[str]]:
    """The last step of `init_vault`: point ~/.keepfold at the vault if it names none, or when
    `default` is set."""
    from keepfold.vault import in_temp_folder

    current = taint.config().get("vault")
    if not current:  # a first setup: What's new starts at this version, not at BEFORE_NEWS
        from keepfold.app import news

        news.start()
    if (
        default
        and current
        and Path(current).is_dir()
        and not in_temp_folder(current)
        and in_temp_folder(root)
    ):  # a probe or a stray click must not take the vault over
        warned.append(
            f"Kept your vault {current}: {root} is a temporary folder, which Windows "
            "can empty. Pick a folder outside Temp."
            if sys.platform == "win32"
            else f"Kept your vault {current}: {root} is a temporary folder, which the "
            "system can empty. Pick a folder in your home folder."
        )
    elif default or not current:
        did.append(f"pointer {write_config(vault=str(root))}")
    elif Path(current).resolve() == root:
        skipped.append(f"pointer {config_path()}")
    else:
        warned.append(
            f'kept the default vault {current}; run `keepfold init "{root}" '
            "--default` to make this one the default"
        )
    return did, skipped, warned


sample_app = typer.Typer(no_args_is_help=True, help="The sample vault (a made-up learner).")


@sample_app.command("remove")
@cli_command
def sample_remove(vault: VaultOpt = None) -> None:
    """Delete the `sample: true` pages and void the sample events (history stays)."""
    from keepfold import sample as sample_mod
    from keepfold.cli.vault_layout import ME_PAGES

    v = open_vault(vault)
    removed, n = sample_mod.remove(v)
    for rel in removed:
        typer.echo(f"removed  {rel}")
    for rel, text in ME_PAGES.items():  # put back the empty templates Sam's pages replaced
        if not (path := v.path_for("me", rel[3:-3])).exists():
            v.write_text(path, text)
            typer.echo(f"created  {rel}")
    typer.echo(f"voided   {n} sample events")
