"""TODO docstring for recovery."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import backup as backup_mod
from keepfold import session as session_mod
from keepfold.cli.backups import _backup_secret
from keepfold.cli.common import PassStdin, VaultOpt, _errors, _tomb_vault, _vault
from keepfold.cli.root import app
from keepfold.cli.study import replay, today
from keepfold.events import (
    EventLog,
)
from keepfold.session import _git
from keepfold.vault import (
    VaultError,
)

SESSION_ID_RE = re.compile(r"^s_[0-9A-HJKMNP-TV-Z]{26}$")


def _short(v) -> str:
    """A setting's value for the restore prompt: short, one line."""
    t = "(not set)" if v is None else json.dumps(v, ensure_ascii=False)
    return t if len(t) <= 60 else t[:57] + "..."


def _ask_yes(question: str) -> bool | None:
    """A yes/no at the terminal; None when nobody can answer (stdin closed)."""
    try:
        return typer.confirm(question, default=False)
    except typer.Abort:
        return None


@app.command()
@_errors
def restore(
    zip_path: Annotated[
        Path | None,
        typer.Argument(
            metavar="ZIP", help=("A backup: a zip, or an encrypted .zip.age. Not with --latest.")
        ),
    ] = None,
    dest: Annotated[
        Path | None,
        typer.Argument(
            help=("A new or empty folder; default <vault>-restored-<time> beside the vault.")
        ),
    ] = None,
    latest: Annotated[
        bool,
        typer.Option(
            "--latest",
            help=(
                "Use this vault's newest backup instead of a path; write "
                "`--latest update` or `--latest migrate` for the newest of "
                "that kind."
            ),
        ),
    ] = False,
    passphrase_stdin: PassStdin = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help=(
                "Ask nothing. Settings and chats still stay behind unless you also give "
                "--apply-settings or --apply-chats."
            ),
        ),
    ] = False,
    apply_settings: Annotated[
        bool,
        typer.Option(
            "--apply-settings",
            help=("Apply the settings the backup carries without asking (for scripts)."),
        ),
    ] = False,
    no_settings: Annotated[
        bool, typer.Option("--no-settings", help=("Do not offer or apply the backup's settings."))
    ] = False,
    apply_chats: Annotated[
        bool,
        typer.Option(
            "--apply-chats",
            help=(
                "Put back the Chat history the backup carries (made with --with-chats) without "
                "asking."
            ),
        ),
    ] = False,
    no_chats: Annotated[
        bool,
        typer.Option("--no-chats", help=("Do not offer or put back the backup's Chat history.")),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Unpack a backup into a new or empty folder, never over a vault; the restored vault
    gets its own vault id, and what you forgot in the vault it is restored beside stays
    forgotten. An encrypted backup opens with this computer's recovery key; on another computer
    it asks for the passphrase or the written recovery key. `--latest [update|migrate]` picks
    the newest backup of this vault, so rolling back after an update needs no path. A backup
    also carries a safe subset of your settings and, if made with `--with-chats`, your Chat
    history: restore shows what would change and asks before applying either."""
    if apply_settings and no_settings or apply_chats and no_chats:
        raise VaultError(
            "invalid_argument",
            "--apply-settings and --no-settings (or --apply-chats "
            "and --no-chats) say opposite things; give one.",
        )
    if latest:  # typer has no optional option value: the word after --latest lands in ZIP
        reason = str(zip_path) if str(zip_path) in ("update", "migrate") else None
        if zip_path is not None and reason is None:
            raise VaultError(
                "invalid_argument",
                "Give either a backup path or --latest, not "
                "both. With --latest the restore folder is chosen for you.",
            )
        found = backup_mod.zips(backup_mod.folder(_vault(vault).root), reason)
        if not found:
            raise VaultError(
                "invalid_argument",
                f"No {reason + ' ' if reason else ''}backup of "
                f"this vault was found in {backup_mod.folder(_vault(vault).root)}. "
                "Make one with `keepfold backup`, or give the path of a backup.",
            )
        zip_path = found[-1]
        when = datetime.fromtimestamp(zip_path.stat().st_mtime)
        typer.echo(f"Restoring from {zip_path.name} (made {when:%Y-%m-%d %H:%M}).")
    elif zip_path is None:
        raise VaultError("invalid_argument", "Give the backup to restore, or use --latest.")
    if dest is None:
        root = _vault(vault).root
        dest = root.parent / f"{root.name}-restored-{datetime.now():%Y%m%d-%H%M}"
    beside = _tomb_vault(vault)  # its forget ledger (R17b); none on a device with no vault yet
    warned: list[str] = []
    pw = rk = None
    if passphrase_stdin:
        pw, rk = _backup_secret(True)

    chosen: dict = {}

    def decide(what: str, flag: bool, question: str) -> bool:
        """The flag, else the question; --yes and a closed stdin both mean no, said once."""
        if flag:
            return True
        ok = None if yes else _ask_yes(question)
        if ok is None:
            typer.echo(
                f"The {what} stay behind; run again with --apply-{what} to put them back.", err=True
            )
        return bool(ok)

    def ask(found: dict) -> bool:
        chosen.clear()
        s = found["settings"]
        if s and not no_settings and (changes := backup_mod.settings_diff(s)):
            if not apply_settings:
                typer.echo("This backup carries settings that differ from this computer's:")
                for k, old, new in changes[:40]:
                    typer.echo(f"  {k}: {_short(old)} -> {_short(new)}")
                if len(changes) > 40:
                    typer.echo(f"  ... {len(changes)} in all")
            if decide("settings", apply_settings, "Apply these settings?"):
                chosen["settings"] = s
        if found["chats"] and not no_chats:
            return decide(
                "chats",
                apply_chats,
                f"This backup carries {found['chats']} saved "
                "Chat file(s), private data. Put them into the restored folder?",
            )
        return False

    def run() -> Path:
        return backup_mod.restore(
            zip_path,
            dest,
            ledger_from=beside.root if beside else None,
            warn=warned,
            passphrase=pw,
            recovery_key=rk,
            ask=ask,
        )

    try:
        out = run()
    except VaultError as e:
        if passphrase_stdin or e.code not in ("sealed_no_key", "sealed_wrong_key"):
            raise
        typer.echo(
            "This backup is encrypted. Type its passphrase, or your written recovery key.", err=True
        )
        pw, rk = _backup_secret(False)
        out = run()
    for line in warned:
        typer.echo(f"Warning: {line}", err=True)
    if chosen.get("settings"):
        backup_mod.apply_settings(chosen["settings"])
        typer.echo("Settings applied.")
    typer.echo(
        f"Restored to {out}. To use it, open the Keepfold app, Notes folder, Use this "
        f'folder; or run: keepfold init "{out}" --default'
    )


@app.command()
@_errors
def undo(session_id: str, vault: VaultOpt = None) -> None:
    """Revert a session's vault commit; where a later session changed the same lines, the later
    text is kept. Then restamp props and Today.md and commit."""
    if not SESSION_ID_RE.fullmatch(session_id):
        raise VaultError("invalid_argument", "The session id looks like s_<26-char ULID>.")
    v = _vault(vault)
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
    with v.lock():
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
        if found.returncode or not commit:
            typer.echo(f"No vault commit mentions {session_id}; nothing to undo.")
            return
        if subject.partition(": ")[2].startswith("undo "):
            typer.echo(f"{session_id} is already undone ({commit[:10]}).")
            return
        if busy := session_mod.git_busy(v.root):
            raise VaultError(
                "invalid_argument",
                f"The vault repo is mid-operation ({busy}); finish or abort it in git first.",
            )
        if dirty := [
            ln[3:] for ln in _git(v.root, "status", "--porcelain").stdout.splitlines() if ln.strip()
        ]:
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

        from keepfold import undo as undo_
        from keepfold.browse.forget import PRIVATE_IGNORE
        from keepfold.night import record

        # a Review card's filings (night.cards) in this session, newest first
        filed = [
            it
            for e in reversed(list(EventLog(v).iter_events(session=session_id)))
            if (e.get("payload") or {}).get("kind") == "filed"
            for it in undo_.items(e)
        ]

        # C3: a private browse page the commit holds (an older vault) is never reverted,
        # committed or deleted: git may overwrite an ignored file, so what is on disk now is
        # put back, and the index left as HEAD has it, after each step that may touch it.
        # With `git.private_browsing` on they are ordinary tracked pages and revert as such.
        private = (
            []
            if private_kept
            else [
                p
                for p in _git(
                    v.root, "diff-tree", "-r", "--name-only", "--no-commit-id", "--relative", commit
                ).stdout.splitlines()
                if p.startswith(PRIVATE_IGNORE)
            ]
        )
        saved = {p: (v.root / p).read_bytes() for p in private if (v.root / p).is_file()}

        def keep_private():
            for p in private:
                _git(v.root, "reset", "-q", "--", p)
                if p in saved:
                    (v.root / p).parent.mkdir(parents=True, exist_ok=True)
                    v._atomic_write(v.root / p, saved[p])
                elif (v.root / p).exists():
                    v.remove(v.root / p)

        def restore():  # the tree was clean and we hold the lock, so HEAD is the whole state
            _git(v.root, "revert", "--abort")
            _git(v.root, "reset", "-q", "--hard", "HEAD")
            keep_private()

        try:
            kept = []
            # R10: only a forget's redaction changes a session's own event file later, so the
            # session's undo still deletes it
            own = lambda p: "events" in Path(p).parts and Path(p).stem == session_id  # noqa: E731
            if _git(v.root, "revert", "--no-commit", commit).returncode:
                kept = [
                    p
                    for p in session_mod.unmerged_paths(v.root)  # a later commit overlapped
                    if not any(p.endswith(q) for q in private) and not own(p)
                ]
                restore()
                r = _git(v.root, "revert", "--no-commit", "-X", "ours", commit)
                if r.returncode and not session_mod.unmerged_paths(v.root):
                    raise VaultError("invalid_argument", f"git revert failed: {r.stderr.strip()}")
            keep_private()
            for p in session_mod.unmerged_paths(v.root):  # modify/delete: keep HEAD's side
                in_head = not own(p) and not _git(v.root, "cat-file", "-e", f"HEAD:{p}").returncode
                _git(v.root, *(("checkout", "HEAD", "--") if in_head else ("rm", "-qf", "--")), p)
            if left := session_mod.unmerged_paths(v.root):
                raise VaultError("invalid_argument", f"unresolved: {', '.join(left)}")
            for it in filed:  # git never holds archive/chats/: the fold's inverse puts it back
                if record.page_hash(v, it["page"]) == it["hash"]:
                    v._mutate(
                        record.page_path(v, it["page"]),
                        record.unfile_change(it["hubs"], it["prev"], it),
                    )
            replay(dry_run=False, vault=v)  # stamp props and Today.md as session close does
            today(vault=v)
            for args in (("add", "-A"), ("commit", "-q", "-m", f"keepfold: undo {session_id}")):
                r = _git(v.root, *args)
                if r.returncode:
                    raise VaultError(
                        "invalid_argument",
                        f"git {args[0]} failed: {r.stderr.strip() or r.stdout.strip()}",
                    )
        except BaseException:
            restore()
            raise
    for p in kept:
        typer.echo(f"kept later text: {p}")
    typer.echo(f"reverted {commit[:10]} ({session_id})")


@app.command()
@_errors
def history(
    page: Annotated[
        str, typer.Argument(metavar="PAGE", help="A page's id: its file name without .md.")
    ],
    show: Annotated[
        str | None,
        typer.Option(
            "--show",
            metavar="REV",
            help="Print the page as it was at this commit (a revision from the list).",
        ),
    ] = None,
    restore: Annotated[
        str | None,
        typer.Option(
            "--restore",
            metavar="REV",
            help="Put the page back as it was at this commit: "
            "written through Keepfold, then committed like an undo.",
        ),
    ] = None,
    limit: Annotated[
        int, typer.Option(min=1, max=500, help="How many commits to list, newest first.")
    ] = 20,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Show a page's history from the notes folder's git: each commit that changed it, newest
    first, with the day, the chat session it belongs to, the lines added and removed, and the
    page's path then. --show REV prints one old version; --restore REV puts it back.

    With git off it says "History is off" and why. Forgotten pages are never shown or restored."""
    from keepfold import page_history as ph

    if show and restore:
        raise VaultError("invalid_argument", "Use --show or --restore, not both.")
    v = _vault(vault)

    def emit(data: dict, text: str) -> None:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2) if as_json else text)

    try:
        if show:
            text = ph.show(v, page, show)
            emit({"on": True, "page": page, "rev": show, "text": text}, text.rstrip("\n"))
        elif restore:
            r = ph.restore(v, page, restore)
            emit(
                {"on": True, **r},
                f"restored {r['page']} to {r['from']}"
                + (f" (committed {r['commit']})" if r["commit"] else "")
                if r["changed"]
                else f"{r['page']} already is the version at {r['from']}",
            )
        else:
            h = ph.history(v, page, limit)
            if not h["on"]:
                raise ph.HistoryOff(h["why"])
            rows = [
                f"{c['rev']}  {c['day']}  +{c['added']} -{c['removed']}  {c['path']}"
                + (f"  {c['session']}" if c["session"] else "")
                for c in h["commits"]
            ]
            emit(h, "\n".join(rows) or "No commit has changed this page yet.")
    except ph.HistoryOff as e:  # not an error: there is nothing to show
        emit({"on": False, "why": str(e)}, f"History is off: {e}")
