"""Getting an earlier state back: `restore` (a backup into a new folder), `undo` (revert one
session's commit) and `history` (one page's git history, show and restore).

`undo` keeps a later session's text where the two overlap and never touches the private
browse pages. `restore` never writes over a vault.
"""

import functools
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n
from keepfold.cli import common
from keepfold.cli.backups import run_with_secret, stdin_secret
from keepfold.cli.common import PassStdin, VaultOpt, cli_command, open_vault, open_vault_if_set
from keepfold.cli.root import app
from keepfold.cli.study import replay, today

if TYPE_CHECKING:
    from keepfold.vault import Vault

SESSION_ID_RE = re.compile(r"^s_[0-9A-HJKMNP-TV-Z]{26}$")


def _short(v) -> str:
    """A setting's value for the restore prompt: short, one line."""
    t = "(not set)" if v is None else json.dumps(v, ensure_ascii=False)
    return t if len(t) <= 60 else t[:57] + "..."


def _ask_yes(question: str) -> bool | None:
    """A yes/no at the terminal; None when nobody can answer (stdin closed)."""
    try:
        return common.ask(question, soft=True, default=False)
    except typer.Abort:
        return None


@dataclass
class _RestoreAnswers:
    """What `restore` may put back besides the files: the flags decide each question, else the
    terminal does."""

    yes: bool
    apply_settings: bool
    no_settings: bool
    apply_chats: bool
    no_chats: bool
    settings: dict | None = None  # the settings the user agreed to apply

    def check_flags(self) -> None:
        """Raise when a flag and its opposite are both given."""
        from keepfold.vault import VaultError

        if self.apply_settings and self.no_settings or self.apply_chats and self.no_chats:
            raise VaultError(
                "invalid_argument",
                "--apply-settings and --no-settings (or --apply-chats "
                "and --no-chats) say opposite things; give one.",
            )

    def decide(self, what: str, flag: bool, question: str) -> bool:
        """The flag, else the question; --yes and a closed stdin both mean no, said once."""
        if flag:
            return True
        ok = None if self.yes else _ask_yes(question)
        if ok is None:
            typer.echo(
                f"The {what} stay behind; run again with --apply-{what} to put them back.", err=True
            )
        return bool(ok)

    def ask(self, found: dict) -> bool:
        """backup.restore's callback: record the settings to apply, return whether to restore
        the chat history."""
        self.settings = None
        if found["settings"] and not self.no_settings:
            self._ask_settings(found["settings"])
        if found["chats"] and not self.no_chats:
            return self.decide(
                "chats",
                self.apply_chats,
                f"This backup carries {found['chats']} saved "
                "Chat file(s), private data. Put them into the restored folder?",
            )
        return False

    def _ask_settings(self, settings: dict) -> None:
        from keepfold import backup as backup_mod

        changes = backup_mod.settings_diff(settings)
        if not changes:
            return
        if not self.apply_settings:
            typer.echo(i18n.t("This backup carries settings that differ from this computer's:"))
            for k, old, new in changes[:40]:
                typer.echo(f"  {k}: {_short(old)} -> {_short(new)}")
            if len(changes) > 40:
                typer.echo(f"  ... {len(changes)} in all")
        if self.decide("settings", self.apply_settings, "Apply these settings?"):
            self.settings = settings


def _default_restore_dest(vault: Path | None) -> Path:
    """A new folder beside the vault, named for the time."""
    root = open_vault(vault).root
    return root.parent / f"{root.name}-restored-{datetime.now():%Y%m%d-%H%M}"


def _restore_source(zip_path: Path | None, latest: bool, vault: Path | None) -> Path:
    """The backup to restore: the path given, or with --latest this vault's newest one."""
    from keepfold import backup as backup_mod
    from keepfold.vault import VaultError

    if not latest:
        if zip_path is None:
            raise VaultError("invalid_argument", "Give the backup to restore, or use --latest.")
        return zip_path
    # typer has no optional option value: the word after --latest lands in ZIP
    reason = str(zip_path) if str(zip_path) in ("update", "migrate") else None
    if zip_path is not None and reason is None:
        raise VaultError(
            "invalid_argument",
            "Give either a backup path or --latest, not "
            "both. With --latest the restore folder is chosen for you.",
        )
    folder = backup_mod.folder(open_vault(vault).root)
    found = backup_mod.zips(folder, reason)
    if not found:
        raise VaultError(
            "invalid_argument",
            f"No {reason + ' ' if reason else ''}backup of "
            f"this vault was found in {folder}. "
            "Make one with `keepfold backup`, or give the path of a backup.",
        )
    when = datetime.fromtimestamp(found[-1].stat().st_mtime)
    typer.echo(f"Restoring from {found[-1].name} (made {when:%Y-%m-%d %H:%M}).")
    return found[-1]


RestoreZipPath = Annotated[
    Path | None,
    typer.Argument(
        metavar="ZIP", help=("A backup: a zip, or an encrypted .zip.age. Not with --latest.")
    ),
]

RestoreDest = Annotated[
    Path | None,
    typer.Argument(
        help=("A new or empty folder; default <vault>-restored-<time> beside the vault.")
    ),
]

RestoreLatest = Annotated[
    bool,
    typer.Option(
        "--latest",
        help=(
            "Use this vault's newest backup instead of a path; write "
            "`--latest update` or `--latest migrate` for the newest of "
            "that kind."
        ),
    ),
]

RestoreYes = Annotated[
    bool,
    typer.Option(
        "--yes",
        "-y",
        help=(
            "Ask nothing. Settings and chats still stay behind unless you also give "
            "--apply-settings or --apply-chats."
        ),
    ),
]

RestoreApplySettings = Annotated[
    bool,
    typer.Option(
        "--apply-settings",
        help=("Apply the settings the backup carries without asking (for scripts)."),
    ),
]

RestoreNoSettings = Annotated[
    bool, typer.Option("--no-settings", help=("Do not offer or apply the backup's settings."))
]

RestoreApplyChats = Annotated[
    bool,
    typer.Option(
        "--apply-chats",
        help=(
            "Put back the Chat history the backup carries (made with --with-chats) without asking."
        ),
    ),
]

RestoreNoChats = Annotated[
    bool,
    typer.Option("--no-chats", help=("Do not offer or put back the backup's Chat history.")),
]


@app.command()
@cli_command
def restore(
    zip_path: RestoreZipPath = None,
    dest: RestoreDest = None,
    *,
    latest: RestoreLatest = False,
    passphrase_stdin: PassStdin = False,
    yes: RestoreYes = False,
    apply_settings: RestoreApplySettings = False,
    no_settings: RestoreNoSettings = False,
    apply_chats: RestoreApplyChats = False,
    no_chats: RestoreNoChats = False,
    vault: VaultOpt = None,
) -> None:
    """Unpack a backup into a new or empty folder, never over a vault.

    The restored vault gets its own vault id, and what you forgot in the vault it is restored beside
    stays forgotten. An encrypted backup opens with this computer's recovery key; on another
    computer it asks for the passphrase or the written recovery key. `--latest [update|migrate]`
    picks the newest backup of this vault, so rolling back after an update needs no path. A backup
    also carries a safe subset of your settings and, if made with `--with-chats`, your Chat history:
    restore shows what would change and asks before applying either."""
    from keepfold import backup as backup_mod

    answers = _RestoreAnswers(yes, apply_settings, no_settings, apply_chats, no_chats)
    answers.check_flags()
    zip_path = _restore_source(zip_path, latest, vault)
    dest = dest or _default_restore_dest(vault)
    beside = open_vault_if_set(vault)  # its forget ledger; none on a device with no vault yet
    warned: list[str] = []
    out = run_with_secret(
        lambda pw, rk: backup_mod.restore(
            zip_path,
            dest,
            ledger_from=beside.root if beside else None,
            warn=warned,
            passphrase=pw,
            recovery_key=rk,
            ask=answers.ask,
        ),
        stdin_secret(passphrase_stdin),
        may_ask=not passphrase_stdin,
    )
    for line in warned:
        typer.echo(f"Warning: {line}", err=True)
    if answers.settings:
        backup_mod.apply_settings(answers.settings)
        typer.echo(i18n.t("Settings applied."))
    typer.echo(
        f"Restored to {out}. To use it, open the Keepfold app, Notes folder, Use this "
        f'folder; or run: keepfold init "{out}" --default'
    )


def _require_git_history() -> bool:
    """Undo works from the vault's git history: raise when git is off. Returns whether browse
    pages kept private (ignored by git) stay out of the history."""
    from keepfold import session as session_mod
    from keepfold.vault import VaultError

    git_on, private_kept = session_mod.git_choice()
    if not git_on:
        raise VaultError(
            "invalid_argument",
            "Undo needs the vault's git history, and git is "
            "off in your settings, so no session was saved to go back to. Turn on "
            '"Keep the vault\'s history in git" under Vault in the app (or set '
            "`git: {enabled: true}` in ~/.keepfold/config.yaml); sessions closed "
            "after that can be undone.",
        )
    return private_kept


def _find_session_commit(v: Vault, session_id: str) -> tuple[str, str]:
    """(commit hash, subject) of the session's vault commit; ("", "") when none mentions it."""
    from keepfold.session import _git

    # anchored: `keepfold: other changes before session <id>` is not that session's commit;
    # `cortex:` is how 0.6.1 and older (Cortex) named the same commits
    found = _git(
        v.root,
        "log",
        "-E",
        f"--grep=^(keepfold|cortex): (session|undo) {session_id}",
        "--format=%H %s",
        "-n",
        "1",
    )
    commit, _, subject = found.stdout.strip().partition(" ")
    return ("", "") if found.returncode or not commit else (commit, subject)


def _refuse_unclean_repo(v: Vault) -> None:
    """Raise when the vault's git repo is mid-operation or has uncommitted changes."""
    from keepfold import session as session_mod
    from keepfold.session import _git
    from keepfold.vault import VaultError

    if busy := session_mod.git_busy(v.root):
        raise VaultError(
            "invalid_argument",
            f"The vault repo is mid-operation ({busy}); finish or abort it in git first.",
        )
    dirty = [
        ln[3:] for ln in _git(v.root, "status", "--porcelain").stdout.splitlines() if ln.strip()
    ]
    if not dirty:
        return
    from keepfold import duplicates  # a path is vault data: no control chars or links

    names = ", ".join(duplicates.safe(p, 80) for p in dirty[:5])
    raise VaultError(
        "invalid_argument",
        f"The vault has uncommitted changes ({names}"
        f"{f' and {len(dirty) - 5} more' if len(dirty) > 5 else ''}); "
        "close the open session or commit them first. If a session close "
        "keeps leaving a file out, it looks like it holds a key: remove "
        "the key and close again.",
    )


def _filed_cards(v: Vault, session_id: str) -> list[dict]:
    """A Review card's filings in this session, newest first."""
    from keepfold import undo as undo_
    from keepfold.events import EventLog

    return [
        it
        for e in reversed(list(EventLog(v).iter_events(session=session_id)))
        if (e.get("payload") or {}).get("kind") == "filed"
        for it in undo_.items(e)
    ]


def _unfile_cards(v: Vault, filed: list[dict]) -> None:
    """git never holds archive/chats/: the fold's inverse puts the filings back."""
    from keepfold.night import record

    for it in filed:
        if record.page_hash(v, it["page"]) == it["hash"]:
            v._mutate(
                record.page_path(v, it["page"]),
                record.unfile_change(it["hubs"], it["prev"], it),
            )


class _Reverter:
    """`git revert --no-commit` of a session's commit, with the vault's private browse pages
    left as they are on disk."""

    def __init__(
        self, v: Vault, commit: str, session_id: str, private_kept: bool, keep_events: bool = False
    ) -> None:
        from keepfold.browse.forget import PRIVATE_IGNORE
        from keepfold.session import _git

        self.v, self.commit, self.session_id = v, commit, session_id
        # A private browse page the commit holds (an older vault) is never reverted, committed
        # or deleted: git may overwrite an ignored file, so what is on disk now is put back,
        # and the index left as HEAD has it, after each step that may touch it. With
        # `git.private_browsing` on they are ordinary tracked pages and revert as such. The
        # event files are held the same way when another device has copies (`keep_events`).
        changed = _git(
            v.root, "diff-tree", "-r", "--name-only", "--no-commit-id", "--relative", commit
        ).stdout.splitlines()
        self.events = [p for p in changed if p.startswith("events/") and p.endswith(".jsonl")]
        self.private = [
            p
            for p in changed
            if (not private_kept and p.startswith(PRIVATE_IGNORE))
            or (keep_events and p.startswith("events/"))
        ]
        self.saved = {p: (v.root / p).read_bytes() for p in self.private if (v.root / p).is_file()}

    def keep_private(self) -> None:
        """Put the private pages back as they were and take them out of the index."""
        from keepfold.session import _git

        for p in self.private:
            _git(self.v.root, "reset", "-q", "--", p)
            if p in self.saved:
                (self.v.root / p).parent.mkdir(parents=True, exist_ok=True)
                self.v._atomic_write(self.v.root / p, self.saved[p])
            elif (self.v.root / p).exists():
                self.v.remove(self.v.root / p)

    def abort(self) -> None:
        """Back to HEAD: the tree was clean and we hold the lock, so HEAD is the whole state."""
        from keepfold.session import _git

        _git(self.v.root, "revert", "--abort")
        _git(self.v.root, "reset", "-q", "--hard", "HEAD")
        self.keep_private()

    def _is_own(self, path: str) -> bool:
        """Only a forget's redaction changes a session's own event file later, so the session's
        undo still deletes it."""
        return "events" in Path(path).parts and Path(path).stem == self.session_id

    def revert(self) -> list[str]:
        """Revert the commit in the working tree; a later session's overlapping text wins, and
        those paths come back as the list of what was kept."""
        from keepfold import session as session_mod
        from keepfold.session import _git
        from keepfold.vault import VaultError

        root = self.v.root
        kept: list[str] = []
        if _git(root, "revert", "--no-commit", self.commit).returncode:
            kept = [
                p
                for p in session_mod.unmerged_paths(root)  # a later commit overlapped
                if not any(p.endswith(q) for q in self.private) and not self._is_own(p)
            ]
            self.abort()
            r = _git(root, "revert", "--no-commit", "-X", "ours", self.commit)
            if r.returncode and not session_mod.unmerged_paths(root):
                raise VaultError("invalid_argument", f"git revert failed: {r.stderr.strip()}")
        self.keep_private()
        self._settle_unmerged()
        return kept

    def _settle_unmerged(self) -> None:
        """modify/delete conflicts: keep HEAD's side."""
        from keepfold import session as session_mod
        from keepfold.session import _git
        from keepfold.vault import VaultError

        root = self.v.root
        for p in session_mod.unmerged_paths(root):
            in_head = (
                not self._is_own(p) and not _git(root, "cat-file", "-e", f"HEAD:{p}").returncode
            )
            _git(root, *(("checkout", "HEAD", "--") if in_head else ("rm", "-qf", "--")), p)
        if left := session_mod.unmerged_paths(root):
            raise VaultError("invalid_argument", f"unresolved: {', '.join(left)}")


def _peers_exist(v: Vault) -> bool:
    """Whether another live device may hold copies of this vault's events (sync with a peer)."""
    from keepfold import devicekeys
    from keepfold.vault import VaultError

    try:
        return sum(d["revoked_at"] is None for d in devicekeys.devices(v)) > 1
    except VaultError:  # a damaged list: do not delete what a peer may hold
        return True


def _void_session_events(v: Vault, session_id: str) -> int:
    """Append a void for each live event of the session, so the undone events stay in the log
    (a peer's copy would bring them back on the next sync) and no longer count."""
    from keepfold.events import EventLog, live, void_event

    log = EventLog(v)
    mine = [e for e in live(log.iter_events()) if e["session"] == session_id]
    for e in mine:
        void_event(log, session="cli", event_id=e["id"], reason="undo", source="self")
    return len(mine)


def _commit_undo(v: Vault, session_id: str) -> None:
    from keepfold.session import _git
    from keepfold.vault import VaultError

    for args in (("add", "-A"), ("commit", "-q", "-m", f"keepfold: undo {session_id}")):
        r = _git(v.root, *args)
        if r.returncode:
            raise VaultError(
                "invalid_argument",
                f"git {args[0]} failed: {r.stderr.strip() or r.stdout.strip()}",
            )


@app.command()
@cli_command
def undo(session_id: str, vault: VaultOpt = None) -> None:
    """Revert a session's vault commit.

    Where a later session changed the same lines, the later text is kept. Then restamps props and
    Today.md and commits. With another synced device, the session's events are not deleted but
    voided, so they cannot come back when the devices sync."""
    from keepfold import logchain
    from keepfold.vault import VaultError

    if not SESSION_ID_RE.fullmatch(session_id):
        raise VaultError("invalid_argument", "The session id looks like s_<26-char ULID>.")
    v = open_vault(vault)
    private_kept = _require_git_history()
    with v.lock():
        commit, subject = _find_session_commit(v, session_id)
        if not commit:
            typer.echo(f"No vault commit mentions {session_id}; nothing to undo.")
            return
        if subject.partition(": ")[2].startswith("undo "):
            typer.echo(f"{session_id} is already undone ({commit[:10]}).")
            return
        _refuse_unclean_repo(v)
        filed = _filed_cards(v, session_id)
        peers = _peers_exist(v)  # then the events stay in the files and are voided instead
        reverter = _Reverter(v, commit, session_id, private_kept, keep_events=peers)
        try:
            kept = reverter.revert()
            if peers:
                _void_session_events(v, session_id)
            _unfile_cards(v, filed)
            # trimmed or deleted event files: the log checkpoints say so, not "tampered"
            logchain.rewritten(v, [v.root / p for p in reverter.events], "undo")
            replay(dry_run=False, vault=v)  # stamp props and Today.md as session close does
            today(vault=v)
            _commit_undo(v, session_id)
        except BaseException:
            reverter.abort()
            raise
    for p in kept:
        typer.echo(f"kept later text: {p}")
    typer.echo(f"reverted {commit[:10]} ({session_id})")


def _emit_history(as_json: bool, data: dict, text: str) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2) if as_json else text)


def _history_rows(commits: list[dict]) -> list[str]:
    return [
        f"{c['rev']}  {c['day']}  +{c['added']} -{c['removed']}  {c['path']}"
        + (f"  {c['session']}" if c["session"] else "")
        for c in commits
    ]


HistoryPage = Annotated[
    str, typer.Argument(metavar="PAGE", help="A page's id: its file name without .md.")
]

HistoryShow = Annotated[
    str | None,
    typer.Option(
        "--show",
        metavar="REV",
        help="Print the page as it was at this commit (a revision from the list).",
    ),
]

HistoryRestore = Annotated[
    str | None,
    typer.Option(
        "--restore",
        metavar="REV",
        help="Put the page back as it was at this commit: "
        "written through Keepfold, then committed like an undo.",
    ),
]

HistoryLimit = Annotated[
    int, typer.Option(min=1, max=500, help="How many commits to list, newest first.")
]


@app.command()
@cli_command
def history(
    page: HistoryPage,
    *,
    show: HistoryShow = None,
    restore: HistoryRestore = None,
    limit: HistoryLimit = 20,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Show a page's history from the notes folder's git.

    Lists each commit that changed it, newest first, with the day, the chat session it belongs to,
    the lines added and removed, and the page's path then. --show REV prints one old version;
    --restore REV puts it back.

    With git off it says "History is off" and why. Forgotten pages are never shown or restored."""
    from keepfold import page_history as ph
    from keepfold.vault import VaultError

    if show and restore:
        raise VaultError("invalid_argument", "Use --show or --restore, not both.")
    v = open_vault(vault)
    emit = functools.partial(_emit_history, as_json)
    try:
        if show:
            text = ph.show(v, page, show)
            emit({"on": True, "page": page, "rev": show, "text": text}, text.rstrip("\n"))
        elif restore:
            r = ph.restore(v, page, restore)
            emit({"on": True, **r}, _restored_line(r))
        else:
            h = ph.history(v, page, limit)
            if not h["on"]:
                raise ph.HistoryOff(h["why"])
            emit(
                h, "\n".join(_history_rows(h["commits"])) or "No commit has changed this page yet."
            )
    except ph.HistoryOff as e:  # not an error: there is nothing to show
        emit({"on": False, "why": str(e)}, f"History is off: {e}")


def _restored_line(r: dict) -> str:
    if not r["changed"]:
        return f"{r['page']} already is the version at {r['from']}"
    return f"restored {r['page']} to {r['from']}" + (
        f" (committed {r['commit']})" if r["commit"] else ""
    )
