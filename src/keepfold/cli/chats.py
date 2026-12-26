"""Saved AI chats: the `chats` group, `import-chats`, `safety-net`, `fact-harvest` and the
`harvest` group.

Imported chats are read-only history. The harvest turns them into pages and about-me lines,
and every run is one session that `keepfold undo` can take back.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import (
    VaultOpt,
    apply_synced_forgets,
    cli_command,
    open_vault,
    open_vault_if_set,
)
from keepfold.cli.evaluate import eval_app
from keepfold.cli.root import app

chats_app = typer.Typer(invoke_without_command=True)


@chats_app.callback()
@cli_command
def chats_cmd(
    ctx: typer.Context,
    since: Annotated[
        str | None, typer.Option(help="Only chats updated on or after this date (YYYY-MM-DD).")
    ] = None,
    limit: Annotated[int, typer.Option(help="Show at most this many.")] = 20,
    vault: VaultOpt = None,
) -> None:
    r"""List past chats, newest first.

    Claude Code chats, and Claude Chat ones once imported; \[saved] marks ones already saved.
    `keepfold chats archive` moves chat pages out of git."""
    # Rich markup in --help from eating [saved]
    from keepfold import chats, render
    from keepfold.events import EventLog

    if ctx.invoked_subcommand:
        return
    v = open_vault(vault)
    saved = {c for _, c in chats.saved_ids(EventLog(v).iter_events())}
    for c in chats.list_chats(saved, since, limit):
        mark = " [saved]" if c["saved"] else ""
        typer.echo(
            render.term(
                f"{c['updated'][:16]}  {c['id']}  {c['turns']} turns{mark}  {c['first_user_line']}"
            )
        )


@chats_app.command("archive")
@cli_command
def chats_archive_cmd(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List the pages that would move; change nothing.")
    ] = False,
    undo: Annotated[
        bool,
        typer.Option(
            "--undo", help="Instead: move them back to resources/ and keep new chat pages there."
        ),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Move imported AI chat pages out of git into archive/chats/.

    They move from resources/ into archive/chats/, which git ignores: they stay searchable, links
    keep working, and they leave the vault's git (old commits keep them). New chat pages go there
    too. --undo moves them back."""
    from keepfold import chat_archive

    v = open_vault(vault)
    main = v.home("resource")
    where, to = (v.chat_home(), main) if undo else (main, v.chat_home())
    r = chat_archive.move(v, undo=undo, dry_run=dry_run)
    n = len(r["ids"])
    for i in r["ids"] if dry_run else ():
        typer.echo(f"  {i}")
    typer.echo(
        f"{'Would move' if dry_run else 'Moved'} {n} chat page{'s' * (n != 1)} from "
        f"{where}/ to {to}/" + (" (dry run: nothing changed)." if dry_run else ".")
    )
    if r["kept"]:
        typer.echo(
            f"Left {len(r['kept'])} where they are (another page of that id is in "
            f"{to}/, or the file is open): {', '.join(r['kept'][:10])}"
        )
    if r["git"]:
        typer.echo(r["git"])
    elif not dry_run and not (v.root / ".git").exists():
        typer.echo(i18n.t("The vault is not a git repo: no git step."))
    if not dry_run:
        typer.echo(
            "New chat pages go to resources/ until you run `keepfold chats archive` again."
            if undo
            else "New chat pages go to archive/chats/; `--undo` reverses this."
        )


ImportChatsExport = Annotated[
    Path | None,
    typer.Argument(
        help="The export: a claude.ai or ChatGPT .zip, a Google Takeout .zip of Gemini Apps "
        "activity (JSON or HTML), or Perplexity thread .md files (one, a folder or a .zip)."
    ),
]

ImportChatsSource = Annotated[
    str | None,
    typer.Option(
        help="Force the service when detection fails: claude, chatgpt, gemini or perplexity."
    ),
]

ImportChatsAuto = Annotated[
    bool,
    typer.Option(
        "--auto",
        help="Instead: write a chat page for each AI-app chat (Claude Code, Codex, Gemini CLI, "
        "Copilot CLI, VS Code Copilot Chat, Cursor) and imported conversation not saved yet or "
        "changed since (what the app does every 5 minutes); no model.",
    ),
]

ImportChatsDry = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="With --auto: read the chats and print what would be saved; write nothing.",
    ),
]


ImportChatsAll = Annotated[
    bool,
    typer.Option(
        "--all",
        help="With --auto: keep the exported chats older than 12 months and the ones with a "
        "single question too (the default leaves them out).",
    ),
]


ImportChatsEnable = Annotated[
    str | None,
    typer.Option(
        "--enable-source",
        help="Turn on a chat source that is off until you do: vscode (GitHub Copilot Chat in "
        "VS Code) or cursor. Saved in ~/.keepfold/config.yaml; the app then saves those chats "
        "too. Add --auto to save them now.",
    ),
]

ImportChatsDisable = Annotated[
    str | None,
    typer.Option("--disable-source", help="Turn a source (vscode or cursor) off again."),
]


def _set_sources(enable: str | None, disable: str | None) -> None:
    """Turn the opt-in chat sources `--enable-source` and `--disable-source` name on or off."""
    from keepfold import chat_import, taint
    from keepfold.vault import VaultError

    names = set(chat_import.OPT_IN.values())
    for name, on in ((enable, True), (disable, False)):
        if name is None:
            continue
        if name not in names:
            raise VaultError("invalid_argument", f"A source is {' or '.join(sorted(names))}.")
        taint.check_config("changing a chat source")
        chat_import.set_opt_in([name], on)
        typer.echo(
            f"{name} chats are {'on' if on else 'off'}: "
            + (
                "the app saves them as chat pages from now on."
                if on
                else "nothing of them is read."
            )
        )


def _import_auto(vault, *, everything: bool, dry_run: bool) -> None:
    """`import-chats --auto`: one pass of the automatic chat import, printed."""
    from keepfold import chat_import

    v = open_vault(vault)
    if not dry_run:
        apply_synced_forgets(v)
    hint = chat_import.estimate(v)
    if hint["older"] and not everything:
        typer.echo(
            f"{hint['waiting']} chats to save; {hint['older']} exported chats older than "
            f"{chat_import.CAP_DAYS // 30} months are left out (--all keeps them)."
        )
    counts = chat_import.run(
        v,
        everything=everything,
        dry_run=dry_run,
        progress=lambda k, n, s: (
            typer.echo(chat_import.eta(k, n, s)) if k == n or k % 25 == 0 else None
        ),
    )
    wrote = counts.get("saved", 0) + counts.get("updated", 0)
    said = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(counts.items()))
    verb = "would be written (dry run: nothing written)" if dry_run else "written"
    typer.echo(
        f"{wrote} chat page{'s' * (wrote != 1)} {verb}"
        + (f" ({said})." if counts else "; no new or changed chats.")
    )


@app.command("import-chats")
@cli_command
def import_chats_cmd(
    export: ImportChatsExport = None,
    source: ImportChatsSource = None,
    auto: ImportChatsAuto = False,
    *,
    everything: ImportChatsAll = False,
    dry_run: ImportChatsDry = False,
    enable_source: ImportChatsEnable = None,
    disable_source: ImportChatsDisable = None,
    vault: VaultOpt = None,
) -> None:
    """Import chats from a claude.ai, ChatGPT, Gemini or Perplexity export.

    So /keepfold can learn from them like Claude Code chats. The service is detected from the file.
    Secrets are redacted; re-importing a newer export updates them. With --auto, save past chats as
    chat pages instead: your own turns only (a coding session as a short summary)."""
    from keepfold import chats, importers
    from keepfold.vault import VaultError

    if dry_run and not auto:
        raise VaultError("invalid_argument", "--dry-run goes with --auto.")
    if enable_source or disable_source:
        if dry_run:
            raise VaultError("invalid_argument", "--dry-run changes no setting.")
        _set_sources(enable_source, disable_source)
        if not auto:
            return
    if auto:
        _import_auto(vault, everything=everything, dry_run=dry_run)
        return
    if export is None:
        raise VaultError("invalid_argument", "Give the export to import, or --auto.")
    tv = open_vault_if_set(vault)
    apply_synced_forgets(tv)
    got = chats.import_export(export, source, vault=tv)
    source, n = got
    typer.echo(
        f"Imported {n} {chats.GUIDES[source]['name']} conversation{'s' * (n != 1)} "
        f"into {chats.export_root()}. Run /keepfold to learn from them."
    )
    typer.echo(importers.report_line(chats.GUIDES[source]["name"], got.report()))


@app.command("safety-net")
@cli_command
def safety_net_cmd(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print what would be recorded; write nothing.")
    ] = False,
    undo: Annotated[
        bool,
        typer.Option(
            "--undo",
            help="Instead: void every event the safety net recorded (with --chat, "
            "only that chat's).",
        ),
    ] = False,
    chat: Annotated[
        str | None, typer.Option(help="With --undo: the chat page id whose events to void.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Record what the chat model forgot to log from your recent chats.

    Records topic touches for concepts and topics named in your recent chat pages and, with a local
    model already loaded, the concepts a chat explained, as taught. Private chats and hidden
    subjects are skipped; what a chat model logged is not repeated. The app runs it after each chat
    import."""
    from keepfold import safety_net, semantic

    v = open_vault(vault)
    if undo:
        n = safety_net.undo(v, chat)
        typer.echo(f"voided {n} safety-net event{'s' * (n != 1)}")
        return
    with semantic.serving(v.root):  # its embedder: this vault's search model
        runner, embed = safety_net.cli_tools()
    out = safety_net.run(v, runner, embed, dry_run=dry_run)
    if runner is None:
        typer.echo(
            i18n.t(
                "No local model is loaded: only topic touches (load the small model to "
                "also record taught concepts)."
            )
        )
    said = ", ".join(
        f"{n} {k.replace('_', ' ')}" for k, n in sorted(out.items()) if isinstance(n, int)
    )
    dry = " [dry run: nothing written]" if dry_run else ""
    typer.echo(
        (out.get("line") or "Safety net: nothing new to record")
        + (f" ({said})" if said else "")
        + dry
    )


@app.command("fact-harvest")
@cli_command
def fact_harvest_cmd(vault: VaultOpt = None) -> None:
    """Save facts you stated about yourself in recent chats as about-me guesses.

    Where you live, work or study, what you work on, tools, goals and preferences, found by a local
    model that is already loaded. Your own words only; private chats and hidden subjects are
    skipped. The app runs it after each chat import; `keepfold undo <session>` takes a pass back."""
    from keepfold import fact_harvest

    v = open_vault(vault)
    runner = fact_harvest.cli_runner()
    if runner is None:
        typer.echo(i18n.t("No local model is loaded: load the small model, then run this again."))
        return
    out = fact_harvest.run(v, runner)
    said = ", ".join(
        f"{n} {k.replace('_', ' ')}" for k, n in sorted(out.items()) if isinstance(n, int)
    )
    typer.echo(
        f"Fact harvest: {said or 'nothing new'}"
        + (f" (undo: keepfold undo {out['session']})" if out.get("session") else "")
    )


def _share(x) -> str:
    return "-" if x is None else f"{x:.2f}"


harvest_app = typer.Typer(no_args_is_help=True, help="The imported-chat harvest.")


HarvestStatusSince = Annotated[
    str | None, typer.Option(help="Only harvests on or after this local day (YYYY-MM-DD).")
]


def _print_harvest(r: dict) -> None:
    """The harvest status as text: the guards first, then each run with its undo command."""
    from keepfold import duplicates

    p, y, k = r["placement"], r["yes_rate"], r["keep"]
    typer.echo(f"chats: {r['chats']}, harvested {r['harvested']}")
    if p:
        typer.echo(
            f"placement coverage: {p['coverage']:.2f} ({p['harvested']} of {p['chats']} "
            f"chats in {p['hubs']} hubs; target 0.40)"
        )
    typer.echo(
        f"bridged hubs: {r['bridged_hubs']} of {r['hubs']}"
        + (f"; placement hubs {p['bridged']} of {p['hubs']} (target 30)" if p else "")
    )
    typer.echo(f"yes-rate: {_share(y['rate'])} ({y['yes']} yes, {y['no']} no; guard 0.50 over 20+)")
    typer.echo(f"waiting about-me lines: {r['waiting']} (guard 12 or fewer)")
    typer.echo(
        f"7-day keep share: {_share(k['share'])} ({k['kept']} of {k['pages']} pages; guard 0.85)"
    )
    for app_, e in r["empty"].items():  # app names and page ids are page/event text: escape
        typer.echo(
            f"empty rate {duplicates.safe(app_, 40)}: {e['rate']:.2f} ({e['empty']} of "
            f"{e['chats']} chats)"
        )
    for run in r["runs"]:
        pages = ", ".join(duplicates.safe(p, 80) for p in run["pages"])
        typer.echo(
            f"run {run['day']} {run['session']}: {run['bundles']} bundles, "
            f"{run['chats']} chats, pages: {pages or 'none'}"
        )
        typer.echo(f"  undo: {run['undo']}")


@harvest_app.command("status")
@eval_app.command("harvest", hidden=True)  # now `harvest status`
@cli_command
def harvest_status(
    since: HarvestStatusSince = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Show how the chat harvest is going (read-only).

    Placement coverage, bridged hubs, the yes-rate, the waiting backlog, the 7-day keep share, the
    empty rate per app, and each run's pages with its `keepfold undo` command."""
    from keepfold import harvest, semantic, topics
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day
    from keepfold.index import Index
    from keepfold.vault import VaultError

    if since is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        raise VaultError("invalid_argument", "--since must be a day like 2026-11-01.")
    v = open_vault(vault)
    idx = Index(v, Catalog.load(v))
    embed = semantic.embedder_at(v.root)
    r = harvest.status(
        idx,
        topics.tree(idx),
        topics.head_stack(idx, embed) if embed else None,
        EventLog(v).iter_events(),
        local_day(datetime.now(UTC)),
        since,
    )
    if json_out:
        typer.echo(json.dumps(r, indent=1))
        return
    if not embed:
        typer.echo(semantic.NOT_SET_UP + " (no placement coverage)", err=True)
    _print_harvest(r)
