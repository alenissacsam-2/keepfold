"""The commands that remove or limit what Keepfold keeps: `forget`, `correct`,
`verify-forgotten`, `retire-key`, `kill`, `access`, and the `vault` and `exclude` groups.

A forget redacts every copy in the vault and records a ledger that other devices apply.
`verify-forgotten` reads the string from a hidden prompt or stdin, never from the command
line. Excluded folders keep the commands that print note text out of an AI agent's reach.
"""

import json
import os
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from keepfold import i18n, taint
from keepfold.cli import common
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.root import app, examples


@app.command(
    epilog=examples("keepfold forget people/alex-kim", "keepfold forget me/profile^c-ab12c --yes")
)
@cli_command
def forget(
    id: str,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List what would change; change nothing.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Forget a page, or one line of a me/ page, everywhere Keepfold keeps it.

    The page can be people/<slug>, a page id or a chat page; a line is me/<page>^c-xxxxx. Removes
    the page or line, the event log's text (redacted; ids and grades stay), Keepfold's own pages and
    caches, the chats it keeps, the search snapshot and vectors. Prints a receipt, with what
    Keepfold cannot remove."""
    from keepfold import forget as forget_

    v = open_vault(vault)
    if dry_run:  # a page only; the same walk as the forget, nothing written
        for line in forget_.receipt.dry_lines(forget_.dry_run(v, id)):
            typer.echo(line)
        return
    if not yes:
        common.ask(
            f"Forget {forget_.check(v, id)} everywhere Keepfold keeps it? This cannot be undone.",
            abort=True,
        )
    for line in forget_.lines(forget_.forget(v, id)):
        typer.echo(line)


def _printable(text: str) -> str:
    """Note text is data: no control or escape characters reach the terminal."""
    return "".join(c if c.isprintable() else " " for c in text)


def _print_hits(hits) -> None:
    """The places a wrong claim lives, grouped by kind."""
    from keepfold import correct as correct_

    kinds = {k: [h for h in hits if h["kind"] == k] for k in correct_.ORDER}
    for kind, rows in kinds.items():
        if rows:
            typer.echo(f"{kind} ({len(rows)})")
        for h in rows:
            typer.echo(
                f"  {h['page']}{' (private)' if h['private'] else ''}: {_printable(h['line'])}"
            )
            typer.echo(
                f"    new: {_printable(h['new'])}" if h["new"] else f"    stale, ask: {h['why']}"
            )


def _print_correction_summary(
    hits, *, sent: int | None, ready: int, has_new_text: bool, limit: int
) -> None:
    """What the run did or would do with the proposals; `sent` is None without --propose."""
    by_hand = sum(1 for h in hits if h["new"] and not h["review"])
    typer.echo("")
    if sent is not None:
        typer.echo(
            f"{sent} proposals sent to Review (you Approve each there; no page "
            f"changed)." + (f" {ready - sent} were already waiting." if sent < ready else "")
        )
    else:
        typer.echo(
            f"{ready} proposals ready; run with --propose to send them to Review."
            + ("" if has_new_text else ' Add --to "<new text>" to get new lines.')
        )
    if by_hand:
        typer.echo(
            f"{by_hand} more have a new line to type in by hand: Review holds about-me lines only."
        )
    if hits.left_out:
        typer.echo(f"{hits.left_out} left out (limit {limit}); narrow the text or raise --limit.")


CorrectWrong = Annotated[
    str, typer.Argument(help='The wrong claim, as it reads in your pages: "Lives in Pune".')
]

CorrectTo = Annotated[
    str | None,
    typer.Option(
        "--to",
        help='What it should say: "Lives in '
        'Mumbai". Without it every place is listed as '
        "stale, with no new line.",
    ),
]

CorrectPropose = Annotated[
    bool,
    typer.Option(
        "--propose",
        help="Send the fixes Review can hold to "
        "Review (needs --to). Without it nothing is "
        "written.",
    ),
]

CorrectAsJson = Annotated[bool, typer.Option("--json", help="Print the list as one JSON object.")]


@app.command()
@cli_command
def correct(
    wrong: CorrectWrong,
    *,
    to: CorrectTo = None,
    propose: CorrectPropose = False,
    as_json: CorrectAsJson = False,
    limit: Annotated[int, typer.Option("--limit", min=1, help="Most places to list.")] = 50,
    vault: VaultOpt = None,
) -> None:
    """Find every place one wrong claim lives, and the line each could get instead.

    Looks in pages, about-me lines, goals, lessons and plans, and lists the pages that cite one of
    them. Read-only unless --propose: that sends each about-me fix to Review, where you Approve it.
    Other pages are listed with the new line, never changed."""
    from keepfold import correct as correct_

    if propose and not to:
        raise typer.BadParameter("--propose needs --to.")
    v = open_vault(vault)
    hits = correct_.find(v, wrong, to, limit)
    ready = sum(1 for h in hits if h["review"])
    sent = correct_.propose(v, hits) if propose else None
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "wrong": wrong,
                    "to": to,
                    "hits": hits,
                    "left_out": hits.left_out,
                    "ready": ready,
                    **({"proposed": sent} if propose else {}),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif not hits:
        typer.echo(f'Nothing found for "{wrong}".')
    else:
        _print_hits(hits)
        _print_correction_summary(hits, sent=sent, ready=ready, has_new_text=bool(to), limit=limit)


VerifyForgottenStdin = Annotated[
    bool,
    typer.Option(
        "--stdin",
        help="Read the string from standard input "
        "(one trailing newline dropped) instead of a hidden "
        "prompt.",
    ),
]

VerifyForgottenAsJson = Annotated[
    bool, typer.Option("--json", help="Print the report as one JSON object.")
]


def _refuse_input(why: str) -> NoReturn:
    """verify-forgotten's bad-input exit: the sentence on stderr, exit code 3."""
    typer.echo(f"error: {why}", err=True)
    raise typer.Exit(3)


def _read_search_string(stdin: bool) -> str:
    """The string to look for, from standard input or a hidden prompt; never an argument."""
    try:
        if stdin:
            text = sys.stdin.buffer.read().decode("utf-8")
            return text.removesuffix("\n").removesuffix("\r")
        return common.prompt(
            "String to look for (hidden)", flag="--stdin", soft=True, hide_input=True
        )
    except typer.Abort, UnicodeDecodeError, EOFError:
        _refuse_input("no string given, or it is not UTF-8 text.")


@app.command("verify-forgotten")
@cli_command
def verify_forgotten_cmd(
    args: Annotated[list[str] | None, typer.Argument(hidden=True)] = None,
    stdin: VerifyForgottenStdin = False,
    as_json: VerifyForgottenAsJson = False,
    vault: VaultOpt = None,
) -> None:
    """Check that no copy of a forgotten string is left, after `keepfold forget`.

    Looks in the vault folder and in ~/.keepfold. Read-only and offline. The string is typed at a
    hidden prompt, or piped with --stdin; it is never taken from the command line (shell history and
    the process list would keep it) and never printed, only its length. At least 4 characters. It
    looks for UTF-8, UTF-16 and JSON-escaped copies, in NFC and NFD spelling, ASCII in any case,
    also inside .zip and .gz files and in the full-text index terms. The report names each file,
    form, count and byte offset (never the text around it) and always lists what is not scanned (git
    history, backups, sync history, other apps' copies, swap, freed disk space). Exit 0: no copy
    found and everything was read. Exit 1: a copy was found. Exit 2: none found, but something could
    not be read (in use, encrypted, damaged). Exit 3: bad input (the string was given on the command
    line, or is shorter than 4 characters)."""
    from keepfold import verify_forgotten
    from keepfold.vault import vault_dir

    if args:
        _refuse_input(
            "Keepfold never takes the string from the command line (shell history and the "
            "process list would keep it). Run it with no argument and type the string at the "
            "hidden prompt, or pipe it in with --stdin."
        )
    root = vault_dir(vault)  # a Vault is not opened: nothing may be created in the folder
    text = _read_search_string(stdin)
    if len(text) < verify_forgotten.MIN_LEN:
        _refuse_input(
            f"the string must be at least {verify_forgotten.MIN_LEN} characters "
            f"(it has {len(text)})."
        )
    try:
        rep = verify_forgotten.verify(root, text)
    except Exception as e:  # not re-raised: a traceback would show the string in its locals
        typer.echo(f"error: the scan failed ({type(e).__name__}); nothing was changed.", err=True)
        raise typer.Exit(2) from None
    typer.echo(
        json.dumps(rep, ensure_ascii=False, indent=2)
        if as_json
        else "\n".join(verify_forgotten.lines(rep))
    )
    if rep["exit"]:
        raise typer.Exit(rep["exit"])


@app.command("retire-key")
@cli_command
def retire_key(
    key_id: Annotated[
        str,
        typer.Argument(
            metavar="KEY_ID", help="A key id from the message that refused an import or a restore."
        ),
    ],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Give up on a forget key that is gone for good.

    For a lost device, or a reinstall that broke the key's lock. Imports are then no longer refused
    for it. Phrases forgotten under that key can come back through an import."""
    from keepfold import tombstone

    v = open_vault(vault)
    if not yes:
        common.ask(
            f"Retire key {key_id}? Phrases you forgot under it can come back through "
            "an import. This cannot be undone.",
            abort=True,
        )
    for kid in tombstone.retire(v, [key_id]):
        typer.echo(f"Retired key {kid}. Imports here are no longer refused for it.")


@app.command()
@cli_command
def kill(
    off: Annotated[bool, typer.Option("--off", help="Turn the switch off.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Kill switch: stop act-as-me and every reader server."""
    from keepfold import share

    share.set_kill(open_vault(vault), not off)
    typer.echo(
        "kill switch off"
        if off
        else "kill switch on: act-as-me and the reader role "
        "are refused (`keepfold kill --off` to undo)"
    )


vault_app = typer.Typer(no_args_is_help=True, help="A vault as a whole (a team vault's release).")


@vault_app.command("release")
@cli_command
def vault_release(path: Path) -> None:
    """Turn a Keepfold Business team vault back into a plain vault.

    Needs no business package or key. You type the path again to confirm."""
    from keepfold import seams
    from keepfold.vault import VaultError

    root = path.expanduser().resolve()
    if not (root / seams.MARKER).is_file():
        raise VaultError("invalid_argument", f"{root} is not a team vault; nothing to release.")
    typer.echo(
        f"Team permissions will stop applying to {root}: anyone who can open the "
        "folder can read all of it, and Keepfold opens it as a plain vault."
    )
    typed = common.prompt("Type the path again to confirm", flag=None)
    if os.path.normcase(Path(typed.strip().strip('"')).expanduser().resolve()) != os.path.normcase(
        root
    ):
        typer.echo(i18n.t("The paths differ; nothing was changed."), err=True)
        raise typer.Exit(1)
    seams.release(root)
    typer.echo(f"Released {root}: permissions no longer apply to this folder.")


exclude_app = typer.Typer(
    no_args_is_help=True,
    help="Folders Claude Code sessions keep Keepfold out of.\n\n"
    "There they get no priming and no Keepfold tools (a client's repo, cloned code).",
)


@exclude_app.command("add")
@cli_command
def exclude_add(path: Path) -> None:
    """Exclude a folder and everything under it."""
    p = str(path.expanduser().resolve())
    taint.check_config("adding an excluded folder")  # else excluded() says every one already is
    if f := taint.excluded(p):
        typer.echo(f"already excluded (by {f})")
        return
    taint.write_config(lambda cfg: {"exclude": [*taint.exclude_list(cfg), p]})
    typer.echo(f"excluded {p} (new Claude Code sessions there: no priming, no Keepfold tools)")


@exclude_app.command("remove")
@cli_command
def exclude_remove(path: Path) -> None:
    """Stop excluding a folder (as listed by `keepfold exclude list`)."""
    from keepfold.vault import VaultError

    p = path.expanduser().resolve()

    def merge(cfg: dict) -> dict:  # under the config lock
        folders = taint.exclude_list(cfg)
        keep = [f for f in folders if Path(f).expanduser().resolve() != p]
        if len(keep) == len(folders):
            raise VaultError(
                "invalid_argument", f"{p} is not in the exclude list; see `keepfold exclude list`."
            )
        return {"exclude": keep}

    taint.write_config(merge)
    typer.echo(f"no longer excluded: {p}")


@exclude_app.command("list")
@cli_command
def exclude_list(json_out: JsonOpt = False) -> None:
    """Print the excluded folders, one per line (or one JSON array)."""
    taint.check_config("`keepfold exclude list`")  # an empty list would read as "none excluded"
    folders = taint.exclude_list()
    if json_out:
        echo_json(folders)
        return
    for f in folders:
        typer.echo(f)


guard_app = typer.Typer(
    no_args_is_help=True,
    help="Keep a coding agent's file tools out of private vault files.\n\n"
    "With the guard on, the Claude Code plugin denies Read, Grep and Bash on private pages, "
    "browse/private and .keepfold. Your own shell and editor are not affected.",
)


@guard_app.command("on")
@cli_command
def guard_on() -> None:
    """Turn the file guard on (restart Claude Code)."""
    taint.check_config("`keepfold guard on`")
    from keepfold import file_guard

    taint.write_config(lambda cfg: {"guard": {**(cfg.get("guard") or {}), "file_reads": True}})
    file_guard.set_marker(True)
    typer.echo(
        i18n.t("file guard on (needs the Claude Code plugin's hooks; see `keepfold doctor`)")
    )
    if not shutil.which("bash"):  # the hook runs under bash; without it Claude Code skips the guard
        typer.echo(
            i18n.t(
                "warning: bash was not found on PATH (on Windows, install Git for Windows): "
                "the plugin's guard hook cannot run without it"
            ),
            err=True,
        )


@guard_app.command("off")
@cli_command
def guard_off() -> None:
    """Turn the file guard off."""
    taint.check_config("`keepfold guard off`")
    from keepfold import file_guard

    taint.write_config(lambda cfg: {"guard": {**(cfg.get("guard") or {}), "file_reads": False}})
    file_guard.set_marker(False)
    typer.echo(i18n.t("file guard off"))


@guard_app.command("status")
@cli_command
def guard_status(json_out: JsonOpt = False) -> None:
    """Say whether the file guard is on."""
    from keepfold import file_guard

    on = file_guard.enabled(taint.config())
    if json_out:
        echo_json({"file_reads": on})
    else:
        typer.echo("file guard " + ("on" if on else "off"))


@app.command("access")
@cli_command
def access_cmd(
    days: Annotated[int, typer.Option(help="How many days back to list.")] = 30,
    vault: VaultOpt = None,
) -> None:
    """List act-as-me reads from the access log, oldest first.

    Also an old vault's drafts."""
    from keepfold import render, share
    from keepfold.events import EventLog, parse_ts

    since = (datetime.now() - timedelta(days=days)).date().isoformat()
    rows = share.access_rows(EventLog(open_vault(vault)).iter_events(), since)
    for r in rows:
        ts = parse_ts(r["ts"])
        typer.echo(
            f"{r['day']}  {ts.astimezone():%H:%M}  {r['client'] or '-'}  {r['access']}  "
            f"{r['audience'] or '-'}  {render.plain(r['task'] or '', 80)}"
        )
    if not rows:
        typer.echo(f"no access in the last {days} days")


@vault_app.command("move-to-rooms")
@cli_command
def vault_move_to_rooms(
    apply: Annotated[
        bool, typer.Option("--apply", help="Do the move; without it, only say what would change.")
    ] = False,
    undo: Annotated[
        bool, typer.Option("--undo", help="Move a vault in the rooms layout back to kind folders.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Move the vault's folders into numbered rooms (1-me, 4-knowledge/concepts, ...).

    A dry run unless --apply: it lists the folders, counts and settings and changes nothing. With
    --apply it makes a backup first, renames the folders, then flips the layout last; page ids and
    links stay the same and a stopped run resumes when you run it again. Close Obsidian first.
    An older Keepfold opens a rooms vault read-only. --undo moves everything back."""
    from keepfold import layout

    v = open_vault(vault)
    out = layout.run(v, apply=apply, undo=undo)
    if out.get("dry_run"):
        for r in out["renames"]:
            typer.echo(f"  {r['from']}/ -> {r['to']}/  ({r['pages']} pages)")
        for what in (*out["bases"], *out["settings"]):
            typer.echo(f"  changes {what}")
        typer.echo(
            f"{out['pages']} pages in {len(out['renames'])} folders; "
            f"{out['pages_with_path_links']} pages with a path link to rewrite; "
            f"{len(out['in_both_folders'])} files in both an "
            f"old and a new folder; {out['vault_bytes'] // 2**20} MB, "
            f"{out['free_bytes'] // 2**20} MB free for the backup."
        )
        typer.echo(i18n.t("Dry run: nothing changed. Run it again with --apply to move."))
        return
    typer.echo(f"Backup first: {out['backup']}")
    if out["kept"]:
        typer.echo(f"Left in place ({len(out['kept'])}, another file of that name is there):")
        for rel in out["kept"][:10]:
            typer.echo(f"  {rel}")
    typer.echo("Moved back to kind folders." if undo else f"Moved to rooms. Undo: {out['undo']}")
