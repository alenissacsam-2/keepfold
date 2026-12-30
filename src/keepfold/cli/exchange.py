"""Moving data between Keepfold and other tools: the `export` group (context, notes, open) and
`sync resolve`.

An export can leave private pages out or, with `--include-private`, take them only in a real
terminal after the owner's check. It can also write one encrypted file. Both commands print
note text, so they refuse inside an excluded folder.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import (
    PassStdin,
    VaultOpt,
    cli_command,
    is_terminal,
    open_vault,
    refuse_if_excluded,
)
from keepfold.cli.connect import print_mcp_config_snippet
from keepfold.cli.root import app

sync_app = typer.Typer(no_args_is_help=True, help="Sync between your own devices.")


@sync_app.command("resolve")
@cli_command
def sync_resolve_cmd(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would be settled; change nothing.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Settle sync conflict copies that need no choice.

    That means identical ones, and ones that only add lines. Changed lines are left for you."""
    from keepfold import sync_resolve

    r = sync_resolve.resolve(open_vault(vault), dry_run)
    if as_json:
        return typer.echo(json.dumps(r, indent=2))
    n = r["counts"]
    if not (r["applied"] or r["left"] or any(n.values())):
        return typer.echo(i18n.t("no sync conflict copies"))
    verb = "would settle" if r["dry_run"] else "settled"
    for a in r["applied"]:
        typer.echo(f"{verb} {a['copy']} -> {a['original']} ({a['action']})")
    for x in r["left"]:
        typer.echo(f"left {x['copy']} -> {x['original']}: {x['why']}")
    priv = f", private {n['private']}" if n.get("private") else ""
    typer.echo(
        f"same {n['same']}, merge {n['merge']}, conflict {n['conflict']}, skip {n['skip']}{priv}"
    )
    if r["commit"]:
        typer.echo(f"commit {r['commit'][:10]}")
    return None


export_app = typer.Typer(no_args_is_help=True, help="Snapshots for other assistants.")


@export_app.command("context")
@cli_command
def export_context_cmd(
    out: Annotated[
        Path | None,
        typer.Argument(
            help="File to write (outside the vault and the Keepfold repo); else stdout."
        ),
    ] = None,
    mcp_config: Annotated[
        bool,
        typer.Option(  # now setup --print-mcp-config
            "--mcp-config", hidden=True
        ),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Your profile and goals as Markdown to paste into other assistants.

    Your profile, preferences, contract rules and current goals as plain Markdown: confirmed lines
    only, at most 6,000 characters, a dated snapshot."""
    from keepfold import export_context as ec
    from keepfold.events import EventLog

    refuse_if_excluded("export")
    if mcp_config:
        return print_mcp_config_snippet(vault)
    v = open_vault(vault)
    target = ec.check_target(out, v) if out else None
    text, skipped = ec.build(v, list(EventLog(v).iter_events()), datetime.now(UTC))
    if target:
        target.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {target} ({len(text)} characters)", err=True)
    else:
        typer.echo(text, nl=False)
    if skipped:
        typer.echo(
            f"{skipped} lines are not confirmed, so they were left out; confirm them in "
            "/keepfold reflect to export them.",
            err=True,
        )
    return None


@export_app.command("proof")
@cli_command
def export_proof_cmd(
    out: Annotated[
        Path | None,
        typer.Option(help="File to write (outside the vault); default keepfold-proof.<format>."),
    ] = None,
    fmt: Annotated[str, typer.Option("--format", help="md or html.")] = "md",
    vault: VaultOpt = None,
) -> None:
    """A document of what you have really learned, to review before you share it.

    Per topic: its level, the checked passes behind it, the last checked date and your imported
    practice. A topic with no checked pass is never Solid. Private topics stay out."""
    from importlib.metadata import version

    from keepfold import devicekeys, proof_export, proof_sign
    from keepfold import export_context as ec
    from keepfold.events import local_day
    from keepfold.vault import VaultError

    refuse_if_excluded("export")
    if fmt not in ("md", "html"):
        raise VaultError("invalid_argument", "--format must be md or html.")
    v = open_vault(vault)
    target = ec.check_target(out or Path.cwd() / f"keepfold-proof.{fmt}", v)
    now = datetime.now(UTC)
    rows, bare = proof_export.build_rows(v, now)
    make = proof_export.markdown if fmt == "md" else proof_export.page
    key = devicekeys.own_sign_key()  # the device key that signs log checkpoints
    kid = devicekeys.my_kid()
    body = make(rows, bare, local_day(now), proof_export.signed_note(kid))
    target.write_bytes(proof_sign.sign(body, key, version("keepfold"), now))
    typer.echo(f"wrote {target} ({len(rows)} topics), signed with key {kid}")
    typer.echo(proof_export.REVIEW_NOTE)


@app.command("verify-proof")
@cli_command
def verify_proof_cmd(
    file: Annotated[Path, typer.Argument(help="A proof file from `keepfold export proof`.")],
    kid: Annotated[
        str | None, typer.Option(help="The key id the student gave you; any other key fails.")
    ] = None,
) -> None:
    """Check offline that a proof file is unedited, and say who signed it and when.

    Valid means these bytes came unchanged from a Keepfold install holding that key. It does not
    show the learning is real or who the person is: anyone can run Keepfold, so compare the key
    id with the one the student gave you (--kid). Exit 0 valid, 1 invalid or changed, 2
    unreadable."""
    from keepfold import proof_sign

    try:
        data = file.read_bytes()
    except OSError as e:
        typer.echo(f"cannot read {file}: {e.strerror or type(e).__name__}", err=True)
        raise typer.Exit(2) from None
    r = proof_sign.verify(data, kid)
    typer.echo(("valid: " if r.valid else "INVALID: ") + r.why)
    if r.kid:
        typer.echo(f"signed by key {r.kid} with Keepfold {r.version} at {r.created}")
    if r.valid:
        typer.echo("This shows the file is unedited. It does not show the learning is real.")
    else:
        raise typer.Exit(1)


def _check_export_target(v, dest: Path, *, encrypt: bool, passphrase_stdin: bool) -> None:
    """Refuse a bad destination or flag mix before any prompt."""
    from keepfold import export_notes
    from keepfold.vault import VaultError

    if passphrase_stdin and not encrypt:
        raise VaultError("invalid_argument", "--passphrase-stdin goes with --encrypt.")
    if encrypt:
        export_notes.check_sealed_dest(dest, v)
    else:
        export_notes.check_dest(dest, v)


def _require_private_export_allowed() -> None:
    """--include-private needs a real terminal and the Hello check; exit 1 otherwise."""
    if not is_terminal():
        typer.echo(
            i18n.t(
                "Refused: --include-private runs only in a real terminal, never in one "
                "an AI app reads. Run it yourself in a terminal window, or leave it "
                "out."
            ),
            err=True,
        )
        raise typer.Exit(1)
    from keepfold.app import hello

    ok, why = hello.verify()
    if not ok:
        typer.echo(f"Refused: {why or 'not verified'}", err=True)
        raise typer.Exit(1)


def _export_encrypted(
    v, dest: Path, *, passphrase_stdin: bool, include_private: bool, plain_links: bool, fmt: str
) -> None:
    from keepfold import backupkeys, export_notes
    from keepfold.events import EventLog

    if not passphrase_stdin:
        typer.echo(
            i18n.t(
                "Choose a passphrase for this export (at least 14 characters). Keepfold "
                "cannot open it without it, and nobody can recover it."
            ),
            err=True,
        )
    pw = backupkeys.prompt_passphrase(confirm=True, stdin=passphrase_stdin)
    got = export_notes.export_sealed(
        v,
        dest,
        list(EventLog(v).iter_events()),
        datetime.now(UTC),
        pw,
        include_private=include_private,
        plain_links=plain_links,
        fmt=fmt,
    )
    typer.echo(
        f"wrote {got['dest']} (encrypted, {fmt}); open it with `keepfold export "
        "open FILE FOLDER` or `age -d FILE`"
    )
    if not include_private:
        typer.echo(f"left out as private: {got['private']} pages and files")


def _print_folder_export(got: dict, include_private: bool) -> None:
    typer.echo(
        f"wrote {got['dest']}: {got['pages']} pages, {got['concepts']} concepts in "
        f"levels.csv, {got['claims']} lines in claims.jsonl ({got['asks']} marked "
        f"(ask)), {got['event_files']} event files"
    )
    if not include_private:
        typer.echo(
            f"left out as private: {got['private']} pages and files, "
            f"{got['events_left_out']} events"
        )
    if got["unreadable"]:
        typer.echo(f"could not be read, left out: {got['unreadable']} files", err=True)
    if got["text_left_out"]:
        typer.echo(
            "left out, a forgotten phrase could not be taken out of them safely: "
            + ", ".join(got["left_out_files"]),
            err=True,
        )
    if got["copies"]:
        typer.echo(
            f"sync conflict copies left out: {got['copies']} (`keepfold doctor` names them)",
            err=True,
        )


ExportNotesDest = Annotated[
    Path,
    typer.Argument(
        help="A new or empty folder outside the vault and the Keepfold "
        "repo; with --encrypt, the name of the new DEST.zip.age file."
    ),
]

ExportNotesPlainLinks = Annotated[
    bool,
    typer.Option(
        "--plain-links",
        help="Write wiki links as relative Markdown links, for tools other than Obsidian.",
    ),
]

ExportNotesIncludePrivate = Annotated[
    bool,
    typer.Option(
        "--include-private",
        help="Also export private pages: only in a real "
        "terminal, after Windows Hello (or your Mac's or Linux's own "
        "check).",
    ),
]

ExportNotesFmt = Annotated[
    str,
    typer.Option(
        "--format",
        help="folder (pages, levels.csv, claims.jsonl, events), "
        "okf (Markdown pages with a type, plus index.md), mem (a Portable "
        "Memory 1.2 bundle: manifest, pages, forget list, CHECKSUMS) or memrec "
        "(memrec.jsonl: claims, pages, playbooks and chats as memory "
        "records another tool can import).",
    ),
]

ExportNotesEncrypt = Annotated[
    bool,
    typer.Option(
        "--encrypt",
        help="Write one passphrase-encrypted DEST.zip.age file "
        "(opens with `keepfold export open`, or `age -d`) instead of a "
        "folder; no plain copy is left anywhere.",
    ),
]


@export_app.command("notes")
@cli_command
def export_notes_cmd(
    dest: ExportNotesDest,
    *,
    plain_links: ExportNotesPlainLinks = False,
    include_private: ExportNotesIncludePrivate = False,
    fmt: ExportNotesFmt = "folder",
    encrypt: ExportNotesEncrypt = False,
    passphrase_stdin: PassStdin = False,
    vault: VaultOpt = None,
) -> None:
    """Your pages and logs in a folder other tools can read.

    Your pages, levels.csv, claims.jsonl and the event log. Private pages stay out; a line an AI app
    guessed is marked (ask)."""
    from keepfold import export_notes
    from keepfold.events import EventLog

    refuse_if_excluded("export")
    v = open_vault(vault)
    _check_export_target(v, dest, encrypt=encrypt, passphrase_stdin=passphrase_stdin)
    if include_private:
        _require_private_export_allowed()
    if encrypt:
        _export_encrypted(
            v,
            dest,
            passphrase_stdin=passphrase_stdin,
            include_private=include_private,
            plain_links=plain_links,
            fmt=fmt,
        )
        return
    got = export_notes.export(
        v,
        dest,
        list(EventLog(v).iter_events()),
        datetime.now(UTC),
        include_private=include_private,
        plain_links=plain_links,
        fmt=fmt,
    )
    if fmt == "folder":
        _print_folder_export(got, include_private)
        return
    typer.echo(
        f"wrote {got['dest']} ({fmt}): "
        + (f"{got['records']} records" if fmt == "memrec" else f"{got['pages']} pages")
    )
    if not include_private:
        typer.echo(f"left out as private: {got['private']} pages and files")


@export_app.command("open")
@cli_command
def export_open_cmd(
    file: Annotated[
        Path, typer.Argument(metavar="FILE", help="An encrypted export, DEST.zip.age.")
    ],
    dest: Annotated[Path, typer.Argument(help="A new or empty folder to unpack it into.")],
    passphrase_stdin: PassStdin = False,
) -> None:
    """Decrypt and unpack an encrypted export into a new or empty folder.

    Opens an export made with `export notes --encrypt`. The whole file is checked first; nothing is
    written if it was damaged, changed or the passphrase is wrong."""
    from keepfold import backupkeys, export_notes

    pw = backupkeys.prompt_passphrase(confirm=False, stdin=passphrase_stdin)
    out = export_notes.open_sealed(file, dest, pw)
    typer.echo(f"Unpacked to {out}")


@export_app.command("skill")
@cli_command
def export_skill_cmd(
    playbook: Annotated[str, typer.Argument(help="The id of one of your playbooks.")],
    dest: ExportNotesDest,
    vault: VaultOpt = None,
) -> None:
    """One playbook as a SKILL.md folder other AI apps can run.

    Writes DEST/<name>/SKILL.md (agentskills.io). Private playbooks, and an AI app's playbooks
    you have not confirmed, are refused."""
    from keepfold import skillfile

    out = skillfile.export(open_vault(vault), playbook, dest)
    typer.echo(f"wrote {out}")
    if warn := skillfile.warning(out):
        typer.echo(warn, err=True)
