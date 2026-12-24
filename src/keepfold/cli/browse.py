"""The `keepfold browse` group: scan, import, deepen, status, forget, serve and selftest.

Browsing history is read from the browsers on this machine and turned into day pages; nothing
leaves the machine. Private pages stay out of the index and out of git. The build itself is
`keepfold.browse`; this module is its command line.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer

from keepfold import taint
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

browse_app = typer.Typer(
    no_args_is_help=True,
    help="Your browser history as Keepfold pages, read and filtered on this machine only.",
)


BrowserOpt = Annotated[str | None, typer.Option(help="chrome, edge, brave, comet or firefox.")]


ProfileOpt = Annotated[
    str | None, typer.Option(help="A profile folder name, such as Default or 'Profile 1'.")
]


def browse_sources(browser: str | None, profile: str | None) -> list:
    from keepfold.browse import sources
    from keepfold.vault import VaultError

    if browser is not None and browser.lower() not in sources.BROWSERS:
        raise VaultError(
            "invalid_argument", f"--browser must be one of {', '.join(sources.BROWSERS)}."
        )
    from dataclasses import replace

    from keepfold.browse.privacy import load_settings

    # an explicit --browser wins; otherwise `browse.browsers` in config (default: every one).
    # A named --profile is read even when unticked (`browse.skip_profiles`), but only when the
    # name is that one profile: "Default" never also reads another browser's unticked Default
    s = load_settings()
    if browser:
        return sources.pick(sources.discover(), browser, profile)
    got = sources.pick(sources.chosen(s), None, profile)
    if profile and not got:
        named = sources.pick(sources.chosen(replace(s, skip_profiles=())), None, profile)
        got = named if len(named) == 1 else []
    return got


NEXT_SCAN = (
    "next: `keepfold browse selftest` to see the import work on made-up data, then "
    "`keepfold browse import --dry-run`, then `keepfold browse import`"
)


NO_BROWSERS = (
    "no browser history found (looked for Chrome, Edge, Brave and Comet under "
    "%LOCALAPPDATA% and Firefox under %APPDATA%; on macOS and Linux for Chrome, "
    "Edge, Brave and Firefox in their usual folders, and on Linux also for Chromium "
    "and the snap and Flatpak folders)"
)


NO_MODEL = (
    "embedding model not downloaded: every page goes to the private page under "
    '"Other" sections, none under your topic hubs. To fix: keepfold model download'
)


@browse_app.command("selftest")
def browse_selftest() -> None:
    """Run the whole browse import on made-up history in a temp folder.

    Uses made-up Chrome, Comet and Firefox histories and a throwaway vault: never your vault or your
    browsers. Prints PASS or FAIL per check; exits 1 on any failure."""
    from keepfold.browse import selftest

    if not selftest.run(typer.echo):
        raise typer.Exit(1)


@browse_app.command("scan")
@cli_command
def browse_scan(browser: BrowserOpt = None, profile: ProfileOpt = None) -> None:
    """Dry run: count visits per browser and profile, and write nothing.

    Shows the visit and search counts, the date range, and how many visits the privacy filter would
    drop, keep private or keep. Counts only; never a title or URL."""
    from keepfold.browse import load_settings, sources

    srcs = browse_sources(browser, profile)
    s = load_settings()
    typer.echo(
        f"settings: not saved {', '.join(s.skip_categories) or 'none'}; hidden from "
        f"Claude {', '.join(s.hidden_from_claude) or 'none'}; {len(s.deny)} denied, "
        f"{len(s.allow)} allowed, {len(s.private)} private domains"
    )
    typer.echo(f"Comet found: {'yes' if any(x.browser == 'comet' for x in srcs) else 'no'}")
    if not srcs:
        typer.echo(NO_BROWSERS)
        return
    rows = sources.scan(srcs, s)
    for r in rows:
        if "error" in r:
            typer.echo(f"{r['source']}: not read: {r['why']}")
            continue
        typer.echo(
            f"{r['source']}: {r['visits']} visits, {r['searches']} searches, "
            f"{r['first'] or '-'} to {r['last'] or '-'}; would drop {r['dropped']}, "
            f"keep private {r['private']}, keep {r['kept']} ({r['maybe']} unsure)"
        )
    if any(r.get("maybe") for r in rows):
        typer.echo("unsure: a sensitive word only; kept private like the rest")
    days = [d for r in rows for d in (r.get("first"), r.get("last")) if d]
    typer.echo(f"date range: {min(days)} to {max(days)}" if days else "date range: no visits")
    typer.echo(NEXT_SCAN)


TAKEOUT_DAYS = 365  # a Takeout's rows older than this are left out unless --all


def _read_takeout(takeout: Path, everything: bool = True):
    """The activity rows of a Google Takeout export, and how many it read and skipped. Rows
    older than TAKEOUT_DAYS are left out (counted in the line) when not `everything`."""
    from datetime import UTC, datetime, timedelta

    from keepfold.browse import takeout as takeout_mod

    google = takeout_mod.records(takeout)
    old = 0
    if not everything:
        cut = datetime.now(UTC) - timedelta(days=TAKEOUT_DAYS)
        kept = takeout_mod.Rows(v for v in google if v.start >= cut)
        kept.skipped, old, google = google.skipped, len(google) - len(kept), kept
    typer.echo(
        f"takeout: {len(google)} activity rows read"
        + (
            f"; {google.skipped} row{'s' * (google.skipped != 1)} skipped (unreadable date)"
            if google.skipped
            else ""
        )
        + (f"; {old} older than 12 months left out (--all keeps them)" if old else "")
    )
    return google


def _loaded_local_llm():
    """(runner, time budget) of the local model when it is already loaded: an import never loads
    one. (None, None) when it is off, refused or not loaded."""
    from keepfold import localllm

    if not localllm.enabled():
        return None, None
    try:
        runner = localllm.find_loaded()
    except ValueError as e:  # a non-loopback localllm.url is refused
        typer.echo(f"local LLM not used: {e}", err=True)
        return None, None
    if runner is None:
        return None, None
    cfg = taint.config().get("localllm")
    secs = cfg.get("budget_s", 300) if isinstance(cfg, dict) else 300
    return runner, localllm.Budget(secs if isinstance(secs, (int, float)) else 300)


def _say_source_progress(key: str, n: int, new: int, err) -> None:
    from keepfold.browse import sources

    typer.echo(
        f"{key}: not read: {sources.why(err)}; the other sources go on"
        if err
        else f"{key}: {n} visits read, {new} new"
    )


def _build_days(v, srcs, embed, runner, budget, *, since, dry_run: bool, google) -> dict:
    """Run the browse build; Ctrl+C leaves whole pages and exits 130."""
    from keepfold.browse import build, load_settings

    try:
        return build.run(
            v,
            srcs,
            load_settings(),
            embed=embed,
            runner=runner,
            budget=budget,
            since=since,
            dry_run=dry_run,
            progress=_say_source_progress,
            say=typer.echo,
            takeout=google,
        )
    except KeyboardInterrupt:
        typer.echo(
            "stopped: every page on disk is whole and what was read is saved; run the "
            "import again to finish",
            err=True,
        )
        raise typer.Exit(130) from None


def _print_written(r: dict, took: float, runner) -> None:
    """The counts after a real import."""
    typer.echo(
        f"days written: {r.get('private_written', 0)} private pages, "
        f"{r.get('public_written', 0)} public; unchanged "
        f"{r.get('public_same', 0) + r.get('private_same', 0)}, removed "
        f"{r.get('public_removed', 0) + r.get('private_removed', 0)}"
    )
    if refused := r.get("public_failed", 0) + r.get("private_failed", 0):
        typer.echo(f"pages the vault refused: {refused} (skipped)")
    typer.echo(
        f"interest lines {r.get('signals', 0)}; local model used: "
        f"{'yes' if runner is not None else 'no'}; time taken {took:.1f} s"
    )
    if r.get("sources_failed"):
        typer.echo(
            f"{r['sources_failed']} source(s) not read: they keep their place, and the "
            "next import rebuilds these days with them"
        )
    typer.echo(
        "visible to Claude: yes — public day pages, index and interest lines written"
        if r.get("visible_to_claude")
        else "visible to Claude: no — only private pages written (browse.visible_to_claude)"
    )


def _print_import(r: dict, took: float, runner, *, dry_run: bool, google) -> bool:
    """Say what the build did; True when it wrote pages."""
    if google is not None:
        typer.echo(
            f"takeout: {r.get('takeout', 0)} rows used from days your browsers do not "
            "hold; the rest the browsers already have"
        )
    if "days_from" not in r:
        typer.echo(
            "nothing new since the last import" + (" (dry run: nothing written)" if dry_run else "")
        )
        return False
    typer.echo(
        f"visits from {r['days_from']}: kept {r.get('kept', 0)}, private "
        f"{r.get('private', 0)}, dropped by the privacy filter {r.get('dropped', 0)}"
    )
    if dry_run:
        typer.echo(
            f"dry run, nothing written: would write {r.get('private_would', 0)} private "
            f"and {r.get('public_would', 0)} public day pages, and remove up to "
            f"{r.get('empty_would', 0)} emptied ones ({took:.1f} s)"
        )
        return False
    _print_written(r, took, runner)
    return True


BrowseImportSince = Annotated[
    str | None,
    typer.Option(
        help="Rebuild the days from the Monday of this local day (YYYY-MM-DD) "
        "on, not just the days with new visits."
    ),
]

BrowseImportDryRun = Annotated[
    bool, typer.Option("--dry-run", help="Do everything except writing; print counts only.")
]

BrowseImportAll = Annotated[
    bool,
    typer.Option(
        "--all",
        help="With --takeout: keep the rows older than 12 months too (the default skips them).",
    ),
]

BrowseImportTakeout = Annotated[
    Path | None,
    typer.Option(
        "--takeout",
        help="Also read a Google Takeout My Activity export (.zip "
        "or folder): Search, YouTube and Chrome, through the same privacy "
        "filter; rows on days your browsers already hold are skipped.",
    ),
]


@browse_app.command("import")
@cli_command
def browse_import(
    *,
    since: BrowseImportSince = None,
    browser: BrowserOpt = None,
    profile: ProfileOpt = None,
    dry_run: BrowseImportDryRun = False,
    takeout: BrowseImportTakeout = None,
    everything: BrowseImportAll = False,
    vault: VaultOpt = None,
) -> None:
    """Write or update the browse day pages and the lines drawn from them.

    Writes the day pages, the index, interest journal lines and "New interest?" inbox lines.
    Idempotent: each day page is rebuilt from all of that day's visits (from the chosen browsers
    only, with --browser or --profile). Prints counts only. The public pages and journal lines need
    `browse.visible_to_claude: true`; by default only the private pages are written. Ctrl+C is safe:
    pages stay whole and the next run redoes the same days."""
    from keepfold import semantic
    from keepfold.vault import VaultError

    if since is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        raise VaultError("invalid_argument", "--since must be a day like 2026-11-01.")
    t0 = time.perf_counter()
    v = open_vault(vault)
    google = _read_takeout(takeout, everything) if takeout is not None else None
    srcs = browse_sources(browser, profile)
    if not srcs:
        typer.echo(NO_BROWSERS + "; only visits the old capture extension saved, if any, are read")
    embed = semantic.embedder_at(v.root)
    if embed is None:
        typer.echo(NO_MODEL)
    runner, budget = _loaded_local_llm()
    r = _build_days(v, srcs, embed, runner, budget, since=since, dry_run=dry_run, google=google)
    took = time.perf_counter() - t0
    if _print_import(r, took, runner, dry_run=dry_run, google=google):
        from keepfold.browse import sites

        sites.update_vectors(v, typer.echo)


@browse_app.command("deepen")
@cli_command
def browse_deepen(
    budget_s: Annotated[
        float | None,
        typer.Option(
            "--budget-s",
            help="Seconds the local model may spend (default: "
            "localllm.budget_s in config, else 300).",
        ),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Let the local model read your most visited sites, most visited first.

    A long pass over your site pages: it gives sites the built-in table does not know a category, a
    one-line description, related sites and topic hubs. Resumable: answers are cached as they come,
    so the next run goes on where this one stopped. Needs `localllm: {enabled: true}`. Prints counts
    only."""
    from keepfold import browse_serve

    v = open_vault(vault)
    try:
        r = browse_serve.run_deepen(v, say=typer.echo, budget_s=budget_s)
    except KeyboardInterrupt:
        typer.echo("stopped: the answers so far are saved; run deepen again to go on", err=True)
        raise typer.Exit(130) from None
    if r is None:
        typer.echo(
            "no local model: add `localllm: {enabled: true}` to ~/.keepfold/config.yaml "
            "and start one (see `keepfold llm status`)"
        )


@browse_app.command("status")
@cli_command
def browse_status(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Show the browse mode, the last import and the last read.

    Also the cursor per browser and profile, and the local LLM it used."""
    from keepfold.browse import build, load_settings

    v, visible = open_vault(vault), load_settings().visible_to_claude
    if json_out:
        state = build.load_state(v)
        echo_json(
            {
                "visible_to_claude": visible,
                "last_run": state.get("last_run"),
                "llm": state.get("llm"),
                "embeddings": bool(state.get("embedder")),
                "pending": state.get("pending"),
                "sources": state.get("sources") or {},
                "inbox_files": len(state.get("inbox") or {}),
            }
        )
        return
    for line in build.status(v, visible=visible):
        typer.echo(line)


@browse_app.command("forget")
@cli_command
def browse_forget(
    site: Annotated[
        str | None,
        typer.Option("--site", help="A domain, such as example.com (its subdomains too)."),
    ] = None,
    category: Annotated[
        str | None, typer.Option("--category", help="A category, such as health or shopping.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Remove everything stored about one site or one category.

    Removes the private day page lines, the site counts and pages, the old capture extension's saved
    visits, the local model's site notes and the search vectors. Prints counts only. Your browsers
    still hold recent visits: add the site to deny_domains (or skip the category) so the next import
    leaves them out. Old versions in the vault's git history stay (see `keepfold doctor`)."""
    from keepfold.browse import forget, sites
    from keepfold.vault import VaultError

    if (site is None) == (category is None):
        raise VaultError("invalid_argument", "give exactly one of --site or --category.")
    if category is not None:
        category = category.strip().lower()
        if category not in sites.LABELS:
            raise VaultError(
                "invalid_argument", f"--category must be one of {', '.join(sites.LABELS)}."
            )
        rule, what = forget.Rule(cats=frozenset({category})), f"category {category}"
    else:
        host = (site or "").strip().lower().removeprefix("https://").removeprefix("http://")
        host = host.split("/", 1)[0].removeprefix("www.").rstrip(".")
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
            raise VaultError("invalid_argument", "--site must be a domain like example.com.")
        rule, what = forget.Rule(hosts=(host,)), host
    from keepfold import forget as forget_

    v = open_vault(vault)
    r = forget_.browse(v, rule, what)
    c = Counter(r["removed"])
    typer.echo(
        f"forgot {what}: {c['day_lines']} lines on {c['day_pages']} private day pages, "
        f"{c['site_keys']} site counts and {c['site_rows']} titles or searches, "
        f"{c['sites_removed']} site pages, {c['inbox_records']} saved extension visits, "
        f"{c['cache_sites'] + c['cache_descriptions']} local-model notes, "
        f"{c['vectors']} search vectors, {c['compacted']} databases compacted"
    )
    for line in forget_.lines(r)[1:]:
        typer.echo(line)


@browse_app.command("serve")
@cli_command
def browse_serve_cmd(
    port: Annotated[
        int | None,
        typer.Option(hidden=True, help="Ignored: the receiver opens no port since 0.3.2."),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Import new browser history in the background until Ctrl+C.

    Runs every browse.auto_import_hours (as Start at login runs it). Opens no network port."""
    from keepfold import browse_serve

    v = open_vault(vault)
    typer.echo(
        "Keepfold browse receiver: imports new browser history in the background; Ctrl+C stops it."
    )
    with contextlib.suppress(KeyboardInterrupt):
        browse_serve.serve(v)
