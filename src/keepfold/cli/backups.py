"""`keepfold backup` and its group: setup, import-key, check, verify, rekey and shred.

A backup is a zip of the whole vault, encrypted once `backup setup` has made a recovery key.
The keys and the zip format live in `keepfold.backupkeys` and `keepfold.backup`; this module
only reads the passphrase (hidden prompt or stdin) and prints the result. A passphrase or
recovery key is never taken from an argument, so a shell cannot keep it.
"""

import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n, taint
from keepfold.cli.common import (
    NoPrivate,
    PassStdin,
    VaultOpt,
    WithChats,
    cli_command,
    open_vault,
    open_vault_if_set,
)
from keepfold.cli.root import examples

# No `help=` here: Typer shows it instead of the callback's docstring, which then never appears.
backup_app = typer.Typer(invoke_without_command=True)


@cli_command
def backup(
    to: Annotated[
        Path | None,
        typer.Option(
            help="Folder for the zip, outside the vault; default ~/.keepfold/backups/<vault "
            "id>, or backup.folder in config.yaml."
        ),
    ] = None,
    no_private: NoPrivate = False,
    with_chats: WithChats = False,
    vault: VaultOpt = None,
) -> None:
    from keepfold import backup as backup_mod

    v = open_vault(vault)
    dest = backup_mod.backup(v.root, to, private=not no_private, with_chats=with_chats)
    typer.echo(f"{dest} ({dest.stat().st_size:,} bytes)")
    if to is not None and backup_mod.same_drive(dest, v.root):
        typer.echo(
            i18n.t("WARN: the backup is on the same drive as the vault; copy it elsewhere."),
            err=True,
        )


@backup_app.callback()
@cli_command
def backup_cmd(
    ctx: typer.Context,
    to: Annotated[
        Path | None,
        typer.Option(
            help="Folder for the backup, outside the vault; default ~/.keepfold/backups/"
            "<vault id>, or backup.folder in config.yaml."
        ),
    ] = None,
    no_private: NoPrivate = False,
    with_chats: WithChats = False,
    vault: VaultOpt = None,
) -> None:
    """Zip the whole vault. After `keepfold backup setup`, every backup is encrypted.

    The zip (with .git) goes to ~/.keepfold/backups/<vault id> or
    --to DIR: a plain zip, or, once `keepfold backup setup` has run,
    an encrypted keepfold-<time>-<reason>.zip.age that age or rage
    can open too. It carries a safe subset of your settings (no keys,
    tokens or addresses; none with --no-private).

    Subcommands: setup, import-key, check, verify, rekey, shred."""
    if ctx.invoked_subcommand is None:
        backup(to, no_private, with_chats, vault)


def backup_secret(stdin: bool) -> tuple[str | None, str | None]:
    """(passphrase, written recovery key) from a no-echo prompt or one stdin line: a line that is
    a recovery key (AGE-SECRET-KEY-1...) is taken as one."""
    from keepfold import backupkeys

    line = backupkeys.prompt_passphrase(confirm=False, stdin=stdin)
    return (None, line) if line.startswith("AGE-SECRET-KEY-1") else (line, None)


@backup_app.command("setup", epilog=examples("keepfold backup setup", "keepfold backup check"))
@cli_command
def backup_setup(passphrase_stdin: PassStdin = False, vault: VaultOpt = None) -> None:
    """Make your backup recovery key and encrypt every backup from now on.

    The automatic backups too (no prompt at backup time). Asks for a passphrase twice and prints the
    recovery key once."""
    from keepfold import backup as backup_mod
    from keepfold import backupkeys

    typer.echo(
        i18n.t(
            "Choose a passphrase for your backups (at least 14 characters). If you lose it, "
            "lose this computer and have not written down the recovery key, nobody, "
            "Keepfold included, can open your backups."
        ),
        err=True,
    )
    pw = backupkeys.prompt_passphrase(confirm=True, stdin=passphrase_stdin)
    root = open_vault_if_set(vault)
    _pub, secret = backupkeys.setup(pw, folder=backup_mod.base(root.root if root else None))
    typer.echo(i18n.t("Backups are now encrypted. Your recovery key, shown this once:"))
    typer.echo(secret)
    typer.echo(
        "Write it down and keep it away from this computer. With it, or with your "
        "passphrase, a backup opens on any computer (`keepfold restore FILE`, or "
        "`age -d -i recovery-identity.age FILE`). If you lose the passphrase and the key "
        "and this computer, nobody can open your backups."
    )


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def parse_recovery_key(line: str):
    """The recovery key in `line` (the AGE-SECRET-KEY-1... text `backup setup` showed once), or a
    VaultError that never repeats what was typed."""
    from keepfold.seal import X25519Identity
    from keepfold.vault import VaultError

    line = line.strip()
    try:
        if not line.upper().startswith("AGE-SECRET-KEY-1"):
            raise VaultError("invalid_argument", "")
        return X25519Identity.parse(line)
    except VaultError:
        raise VaultError(
            "invalid_argument",
            "That is not a valid recovery key. It is the line "
            "that starts AGE-SECRET-KEY-1 which `keepfold backup setup` showed once; "
            "check every character and try again.",
        ) from None


def _read_recovery_key_line(source: str | None) -> str:
    """The key line from standard input (`-`, or a pipe) or the hidden prompt, never from an
    argument: a shell keeps its arguments in its history."""
    import getpass

    from keepfold.vault import VaultError

    if source not in (None, "-"):
        raise VaultError(
            "invalid_argument",
            "Never type the recovery key as an argument: your "
            "shell would keep it. Run `keepfold backup import-key` with nothing "
            "after it and type the key at the hidden prompt, or pipe it in with `-`.",
        )
    if source == "-" or not _stdin_is_tty():
        return sys.stdin.readline()
    return getpass.getpass("Recovery key (AGE-SECRET-KEY-1...): ")


def _prove_key_opens(check: Path, ident) -> None:
    """Raise unless `ident` opens the encrypted backup `check`."""
    from keepfold import seal
    from keepfold.vault import VaultError

    try:
        with open(check, "rb") as f:
            head = f.read(len(seal.INTRO))
    except OSError as e:
        raise VaultError("invalid_argument", f"{check} cannot be read: {e.strerror}.") from None
    if head != seal.INTRO:
        raise VaultError(
            "invalid_argument",
            f"{check.name} is not encrypted, so it cannot "
            "prove the key. Give an encrypted backup (.zip.age).",
        )
    with seal.SealedReader(check, [ident]):  # the header MAC: only this key opens it
        pass


def _store_recovery_key(ident) -> bool:
    """Keep the key in the credential store and its public half in the config; True when this
    computer already had the key."""
    from keepfold import backupkeys, credstore
    from keepfold.vault import VaultError

    secret, pub = ident.secret_string(), str(ident.recipient())
    stored = credstore.get(backupkeys.CRED_NAME)
    if stored is not None and stored != secret.encode("ascii"):
        raise VaultError(
            "backup_key_exists",
            "A different recovery key is already on this "
            "computer. Keepfold never replaces it: backups sealed to it could no "
            "longer be opened.",
        )
    if stored is None:
        credstore.put(backupkeys.CRED_NAME, secret.encode("ascii"))
    taint.write_config(lambda cfg: {"backup": {**(cfg.get("backup") or {}), "recovery": pub}})
    return stored is not None


def _restore_identity_file(check: Path | None, vault: Path | None) -> str:
    """Put back recovery-identity.age from the header of the backup given with --check. When
    there is none to copy it from, the sentence that says what to do instead (else "")."""
    from keepfold import atomic, backupkeys
    from keepfold import backup as backup_mod

    root = open_vault_if_set(vault)
    where = backup_mod.base(root.root if root else None)
    if (where / backupkeys.IDENTITY_FILE).exists():
        return ""
    sealed = None
    if check is not None:  # a portable backup carries the passphrase-sealed copy in its header
        sealed = next(
            (
                st.body[32:]
                for st in backup_mod._stanzas(check)
                if st.type == backupkeys.IDENTITY and len(st.body) > 32
            ),
            None,
        )
    if not sealed:
        return (
            f" Backups here also need recovery-identity.age: copy it from your old backup "
            f"folder into {where}, or give --check with one of your old backups."
        )
    where.mkdir(parents=True, exist_ok=True)
    atomic.replace(where / backupkeys.IDENTITY_FILE, sealed)
    return ""


@backup_app.command("import-key")
@cli_command
def backup_import_key(
    source: Annotated[
        str | None,
        typer.Argument(
            metavar="[-]",
            help="Give - to read the key from standard input. Never type the key "
            "here: a shell keeps it in its history.",
        ),
    ] = None,
    check: Annotated[
        Path | None,
        typer.Option(
            "--check",
            metavar="ZIP",
            help="An encrypted backup (.zip.age): prove the key opens it before it is stored.",
        ),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Store your written recovery key on a new computer.

    Backups made here are then encrypted and this computer opens the old ones. Type the key at the
    hidden prompt, or pipe it in (`-`)."""
    ident = parse_recovery_key(_read_recovery_key_line(source))
    if check is not None:
        _prove_key_opens(check, ident)
    already = _store_recovery_key(ident)
    note = _restore_identity_file(check, vault)
    typer.echo(
        (
            "This computer already had that recovery key. "
            if already
            else "Recovery key stored on this computer. "
        )
        + "Backups made here are encrypted from now on."
        + note
    )


@backup_app.command("check")
@cli_command
def backup_check(passphrase_stdin: PassStdin = False, vault: VaultOpt = None) -> None:
    """Prove your passphrase still opens your recovery key (no restore needed)."""
    from datetime import date

    from keepfold import backup as backup_mod
    from keepfold import backupkeys
    from keepfold.vault import VaultError

    pw = backupkeys.prompt_passphrase(confirm=False, stdin=passphrase_stdin)
    root = open_vault_if_set(vault)
    if not backupkeys.check(pw, folder=backup_mod.base(root.root if root else None)):
        raise VaultError("sealed_wrong_key", "That passphrase does not open your recovery key.")
    today = date.today().isoformat()
    taint.write_config(lambda cfg: {"backup": {**(cfg.get("backup") or {}), "checked": today}})
    typer.echo(i18n.t("The passphrase opens your recovery key."))


def stdin_secret(passphrase_stdin: bool) -> tuple[str | None, str | None]:
    """The passphrase or recovery key read from standard input, or none when it is not asked."""
    return backup_secret(True) if passphrase_stdin else (None, None)


def run_with_secret(action, secret: tuple[str | None, str | None], *, may_ask: bool):
    """Run `action(passphrase, recovery_key)`. A sealed backup that the given secret does not
    open gets one more try with a secret typed at the prompt, unless `may_ask` is False."""
    from keepfold.vault import VaultError

    try:
        return action(*secret)
    except VaultError as e:
        if not may_ask or e.code not in ("sealed_no_key", "sealed_wrong_key"):
            raise
        typer.echo(
            i18n.t("This backup is encrypted. Type its passphrase, or your written recovery key."),
            err=True,
        )
        return action(*backup_secret(False))


def _verify_newest(root: Path, latest: str | None, passphrase_stdin: bool) -> tuple[Path, dict]:
    """Restore the newest backup (of the kind `latest`) into a temp folder and compare it with
    the vault; exit 2 when there is no backup or it cannot be opened."""
    from keepfold import backup as backup_mod
    from keepfold.vault import VaultError

    found = backup_mod.zips(backup_mod.folder(root), latest)
    if not found:
        typer.echo(
            f"No {latest + ' ' if latest else ''}backup of this vault to test. "
            "Make one with `keepfold backup`.",
            err=True,
        )
        raise typer.Exit(2)
    secret = stdin_secret(passphrase_stdin)
    try:
        res = run_with_secret(
            lambda pw, rk: backup_mod.verify(root, found[-1], passphrase=pw, recovery_key=rk),
            secret,
            may_ask=not passphrase_stdin,
        )
    except VaultError as e:
        typer.echo(f"error ({e.code}): the backup {found[-1].name} cannot be tested: {e}", err=True)
        raise typer.Exit(2) from None
    return found[-1], res


def _print_verify(res: dict, root: Path) -> bool:
    """Say what the comparison found; True when the backup matches the vault."""
    from keepfold import backup as backup_mod

    day = datetime.fromtimestamp(res["when"]).strftime("%Y-%m-%d %H:%M")
    bad = [f"{k}: {r}" for k in ("missing", "changed") for r in res[k]]
    backup_mod.record_verified(not bad, root)
    if line := backup_mod.newer_line(res):
        typer.echo(line)
    if res["extra"]:  # a file is in the zip only because it was in the vault when it was made
        typer.echo(
            f"{len(res['extra'])} file(s) deleted from the vault since the backup "
            "(expected): " + ", ".join(res["extra"][:5]) + (" ..." if len(res["extra"]) > 5 else "")
        )
    if not bad:
        typer.echo(f"Backup of {day} restores: {res['pages']} pages, {res['events']} events match.")
        return True
    typer.echo(
        f"Backup of {day} does NOT match the vault ({len(bad)} difference{'s' * (len(bad) != 1)}):"
    )
    for line in bad[:20]:
        typer.echo(f"  {line}")
    if len(bad) > 20:
        typer.echo(f"  and {len(bad) - 20} more")
    return False


@backup_app.command("verify")
@cli_command
def backup_verify(
    latest: Annotated[
        str | None,
        typer.Option(
            "--latest",
            metavar="REASON",
            help="Test the newest backup of this kind "
            "(update, migrate, manual) instead of the newest of all.",
        ),
    ] = None,
    passphrase_stdin: PassStdin = False,
    vault: VaultOpt = None,
) -> None:
    """Restore the newest backup to a temp folder and compare it with the vault.

    Compares pages, events and a hash of each file. Exit 0 when it matches, 1 when it differs, 2
    when there is no backup or it cannot be opened. Edits made after the backup are reported apart,
    not as failures."""
    root = open_vault(vault).root
    _, res = _verify_newest(root, latest, passphrase_stdin)
    if not _print_verify(res, root):
        raise typer.Exit(1)


@backup_app.command("rekey")
@cli_command
def backup_rekey(passphrase_stdin: PassStdin = False, vault: VaultOpt = None) -> None:
    """Change the backup passphrase on every portable backup of this vault.

    Rewrites each portable backup's header to the new passphrase (the data is copied unchanged). For
    when the old passphrase leaked. Copies of an old backup made earlier, on a stick or in a cloud
    folder, still open with the old one."""
    from keepfold import atomic, backupkeys
    from keepfold import backup as backup_mod
    from keepfold.seal import X25519Recipient
    from keepfold.vault import VaultError

    v = open_vault(vault)
    if not taint.config().get("backup", {}).get("recovery"):
        raise VaultError(
            "invalid_argument", "Backups are not encrypted yet: run `keepfold backup setup` first."
        )
    typer.echo(i18n.t("Current passphrase:"), err=True)
    old = backupkeys.prompt_passphrase(confirm=False, stdin=passphrase_stdin)
    typer.echo(i18n.t("New passphrase:"), err=True)
    new = backupkeys.prompt_passphrase(confirm=True, stdin=passphrase_stdin)
    where = backup_mod.base(v.root)
    backupkeys.change_passphrase(old, new, folder=where)
    sealed = (where / backupkeys.IDENTITY_FILE).read_bytes()
    rec = X25519Recipient.parse(taint.config()["backup"]["recovery"])
    ids = backupkeys.identities(old)  # this device's key, else the old passphrase
    mine = backup_mod.folder(v.root)
    done, failed = 0, []
    for zp in backup_mod.zips(mine):
        if zp.name.endswith(".age") and backup_mod._kid(zp) is None:
            try:
                backupkeys.rekey_header(zp, ids, rec, sealed)
                done += 1
            except VaultError:
                failed.append(zp.name)
    if mine.is_dir() and (mine / backupkeys.IDENTITY_FILE).exists():
        atomic.replace(mine / backupkeys.IDENTITY_FILE, sealed)
    typer.echo(f"New passphrase set. Rewrote {done} portable backup{'s' * (done != 1)}.")
    if failed:
        typer.echo(f"Could not rewrite: {', '.join(failed)}", err=True)
        raise typer.Exit(1)


@backup_app.command("shred")
@cli_command
def backup_shred(
    before: Annotated[
        str,
        typer.Option(
            "--before", help="Shred every shreddable backup made before this date (YYYY-MM-DD)."
        ),
    ],
    vault: VaultOpt = None,
) -> None:
    """Make old backups unreadable by shredding their keys.

    Shreds the keys of shreddable backups (`backup.shreddable: true` in config.yaml) made before a
    date. The files stay; Keepfold and anyone holding them can no longer open them. Not erasure: a
    copy of keyring.age made before, or a portable backup, still opens."""
    from datetime import date

    from keepfold import backup as backup_mod
    from keepfold.vault import VaultError

    try:
        day = date.fromisoformat(before)
    except ValueError:
        raise VaultError("invalid_argument", "--before takes a date, YYYY-MM-DD.") from None
    got = backup_mod.shred_before(open_vault(vault).root, day)
    n = len(got["shredded"])
    typer.echo(
        f"Shredded {n} backup key{'s' * (n != 1)} ({len(got['files'])} backup file"
        f"{'s' * (len(got['files']) != 1)} made before {day} can no longer be opened)."
    )
    if got["skipped"]:
        typer.echo(
            f"Warning: skipped {', '.join(got['skipped'])}: the key named in the file does "
            "not open it (damaged, forged, or another computer's), so nothing was shredded "
            "for it.",
            err=True,
        )
    if got["portable"]:
        typer.echo(
            f"{len(got['portable'])} encrypted backup(s) carry their own key and cannot "
            f"be shredded; delete the file: {', '.join(got['portable'])}"
        )
    if got["plain"]:
        typer.echo(
            f"{len(got['plain'])} plain zip(s) are not encrypted; delete them: "
            f"{', '.join(got['plain'])}"
        )
