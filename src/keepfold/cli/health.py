"""`keepfold doctor` and `keepfold migrate`.

The doctor lists every check as PASS, WARN or FAIL with a fix, and exits 1 on any FAIL.
`doctor_results` is also what the app's Status page reads. `migrate` moves what the earlier
Cortex name left behind and brings each vault to this version's format, after a backup.
"""

import json
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n, taint
from keepfold.cli.common import JsonOpt, VaultOpt, echo_json, open_vault
from keepfold.cli.root import app, examples


def _machine_checks() -> list[tuple]:
    """The checks that need no vault: Python, search model, PATH, local model, AI apps."""
    from keepfold import doctor as doctor_mod

    return [
        doctor_mod.check_python(),
        doctor_mod.check_duplicate_servers(),
        doctor_mod.check_hidden_errors(),
        doctor_mod.check_exclude(),
        doctor_mod.check_file_guard(),
        doctor_mod.check_home_acl(),
        doctor_mod.check_secret_files(),
        doctor_mod.check_key_store(),
        doctor_mod.check_search_model(),
        doctor_mod.check_on_path(),
        doctor_mod.check_local_model(),
        doctor_mod.check_gpu(),
        *doctor_mod.check_server(),
        doctor_mod.check_ai_apps(),
        *doctor_mod.check_plugin_hooks(),
        *doctor_mod.check_skills(),
        doctor_mod.check_skill_use(),
    ]


def _add_vault_checks(results: list[tuple], root: Path, deep: bool) -> None:
    """Add the vault's checks to `results` as they run, so a VaultError part-way keeps the
    ones already done."""
    from keepfold import doctor as doctor_mod

    results += doctor_mod.check_business(root)  # first: a team vault denies the rest
    results += doctor_mod.check_backups(root)
    results += [
        doctor_mod.check_onedrive(root),
        doctor_mod.check_vault_acl(root),
        doctor_mod.check_clock(root),
        doctor_mod.check_git(root),
        doctor_mod.check_git_identity(root),
        *doctor_mod.check_git_state(root),
        doctor_mod.check_id_clashes(root),
        doctor_mod.check_sync_copies(root),
        *doctor_mod.check_sync(root),
        *doctor_mod.check_damaged_stores(root),
        *doctor_mod.check_index_store(root, deep),
        doctor_mod.check_folds(root),
        doctor_mod.check_contract_size(root),
        doctor_mod.check_claims(root),
        doctor_mod.check_night_gap(root),
        doctor_mod.check_kill(root),
        doctor_mod.check_me_pages(root),
        doctor_mod.check_page_files(root),
        doctor_mod.check_disk_space(root),
        doctor_mod.check_layout(root),
        doctor_mod.check_leftover_tmp(root),
        doctor_mod.check_private_browse_git(root),
        doctor_mod.check_chat_archive_git(root),
        doctor_mod.check_browse_legacy(root),
        *doctor_mod.check_clients(root),
        doctor_mod.check_mcp_tools(root),
        doctor_mod.check_forget_by_chat(root),
        *doctor_mod.check_import_shapes(root),
    ]


def doctor_results(vault: Path | None, deep: bool = False) -> list[tuple]:
    """Every doctor check as (status, name, detail, fix); `keepfold doctor` prints them and
    `keepfold.app.diagnostics` reads the failing ones."""
    from keepfold import doctor as doctor_mod
    from keepfold.vault import VaultError

    results = _machine_checks()
    try:
        _add_vault_checks(results, open_vault(vault, upgrade=False).root, deep)
    except VaultError as e:
        results.append(
            (
                "FAIL",
                "Vault",
                str(e),
                f"Open Keepfold from {p} and set up a vault under Setup."
                if (p := doctor_mod.app_place())
                else "Run `keepfold app` (or `keepfold setup` in a terminal) to set "
                "Keepfold up, or pass --vault.",
            )
        )
    # the vault's folder even when opening it failed (a move from Cortex it waits for)
    results += doctor_mod.check_moved(Path(vault) if vault else taint._vault_root())
    return results


def _fix_permissions(vault: Path | None) -> None:
    """`doctor --fix-permissions`: lock the vault folder to its owner; exit 1 when that fails."""
    from keepfold import doctor as doctor_mod

    root = open_vault(vault, upgrade=False).root
    if why := doctor_mod.lock_down(root):
        typer.echo(f"WARN  {why}")
        raise typer.Exit(1)
    typer.echo(f"PASS  {doctor_mod.check_vault_acl(root)[2]}")


def _print_report(vault: Path | None, no_logs: bool) -> None:
    """`doctor --report`: the details to paste into a bug report, with or without log tails."""
    from keepfold.app import diagnostics
    from keepfold.vault import VaultError

    try:
        root = open_vault(vault, upgrade=False).root
    except VaultError:
        root = None
    typer.echo(diagnostics.bundle(root, logs=not no_logs))


def _export_report(vault: Path | None, to: Path) -> None:
    """`doctor --export FILE`: the redacted bundle (no vault path, URL, proxy host or token) as
    a file to attach to a bug report; the logs are in it, masked."""
    from keepfold.app import diagnostics
    from keepfold.vault import VaultError

    try:
        root = open_vault(vault, upgrade=False).root
    except VaultError:
        root = None
    to.write_bytes(diagnostics.bundle(root).encode("utf-8"))
    typer.echo(f"Wrote {to}")


def _run_red_team() -> None:
    """`doctor --security`: the offline red team; exit 1 when an attack got through."""
    from keepfold import redteam

    probes = redteam.run()
    for p in probes:
        typer.echo(p.line())
    bad = sum(not p.ok for p in probes)
    typer.echo(
        f"\n{len(probes) - bad} of {len(probes)} attacks stopped"
        + (f"; {bad} got through." if bad else ".")
    )
    if bad:
        raise typer.Exit(1)


def _print_checks(vault: Path | None, deep: bool) -> None:
    """Every check's line, then where Keepfold connects; exit 1 on any FAIL."""
    from keepfold import doctor as doctor_mod

    results = doctor_results(vault, deep)
    for status, name, detail, fix in results:
        typer.echo(f"{status:<4}  {i18n.same(name)}: {i18n.same(detail)}")
        if fix:
            typer.echo("      " + i18n.t("fix: {fix}", fix=i18n.same(fix)))
    typer.echo("\n" + "\n".join(doctor_mod.connects()))
    if any(r[0] == "FAIL" for r in results):
        raise typer.Exit(1)


def _print_checks_json(vault: Path | None, deep: bool) -> None:
    """The same checks as one JSON list of {status, name, detail, fix} (fix null when there is
    none), in the English text; exit 1 on any FAIL, as the text list does."""
    results = doctor_results(vault, deep)
    echo_json([{"status": s, "name": n, "detail": d, "fix": f or None} for s, n, d, f in results])
    if any(r[0] == "FAIL" for r in results):
        raise typer.Exit(1)


DoctorPrivacy = Annotated[
    bool, typer.Option("--privacy", help="Print only where Keepfold connects.")
]

DoctorSecurity = Annotated[
    bool,
    typer.Option(
        "--security",
        help="Fire known memory attacks at a throwaway made-up vault "
        "(never your notes) and say PASS or FAIL for each.",
    ),
]

DoctorReport = Annotated[
    bool,
    typer.Option(
        "--report",
        help="Print the details to paste into a bug report: versions, each "
        "check's state and reason, counts, free disk space, and masked log tails. No "
        "paths, names or notes.",
    ),
]

DoctorExport = Annotated[
    Path | None,
    typer.Option(
        "--export",
        help="Write the --report text, redacted (no vault path, URL, proxy host or token), to "
        "this file.",
    ),
]

DoctorNoLogs = Annotated[
    bool, typer.Option("--no-logs", help="With --report, leave out the log tails.")
]

DoctorFixPermissions = Annotated[
    bool,
    typer.Option(
        "--fix-permissions",
        help="Let only you (on Windows also SYSTEM and Administrators) open the vault folder.",
    ),
]

DoctorDeep = Annotated[
    bool,
    typer.Option(
        "--deep",
        help="Also check the search index file from end to end (SQLite and "
        "full-text integrity): slow on a big vault.",
    ),
]


@app.command(
    epilog=examples("keepfold doctor", "keepfold doctor --privacy", "keepfold doctor --report")
)
def doctor(
    vault: VaultOpt = None,
    *,
    privacy: DoctorPrivacy = False,
    security: DoctorSecurity = False,
    report: DoctorReport = False,
    no_logs: DoctorNoLogs = False,
    export: DoctorExport = None,
    fix_permissions: DoctorFixPermissions = False,
    deep: DoctorDeep = False,
    json_out: JsonOpt = False,
) -> None:
    """Check that Keepfold works here and list where it connects.

    Checks Python and FTS5, the search model, PATH, the local model, OneDrive and the vault's git,
    then lists where Keepfold connects. Exits 1 on any FAIL. --security runs the offline red team
    instead. --report prints the details for a bug report (--no-logs drops the log tails).
    --fix-permissions sets owner-only permissions on the vault folder; it is the only way an
    existing vault's permissions change. --json prints the check list as JSON instead."""
    from keepfold import doctor as doctor_mod

    if json_out and (privacy or security or report or export or fix_permissions):
        typer.echo("--json prints the check list; use it without the other options.", err=True)
        raise typer.Exit(1)
    if fix_permissions:
        _fix_permissions(vault)
    elif export:
        _export_report(vault, export)
    elif report:
        _print_report(vault, no_logs)
    elif privacy:
        typer.echo("\n".join(doctor_mod.connects()))
    elif security:
        _run_red_team()
    elif json_out:
        _print_checks_json(vault, deep)
    else:
        _print_checks(vault, deep)


MOVED = {
    "nothing": "nothing to move",
    "done": "done",
    "both": "both folders exist",
    "blocked": "blocked",
    "error": "failed",
}


def _print_migration_plan(vaults: list[Path] | None, as_json: bool) -> None:
    """`migrate --dry-run`: the format steps each vault still needs."""
    from keepfold import migrate as migrate_mod
    from keepfold import migrations, vault_format

    roots = vaults or ([r] if (r := taint._vault_root()) else [])
    rows = [
        {
            "path": str(Path(p).resolve()),
            "state": vault_format.state(p).status,
            "steps": [s.id for s in migrations.plan(p)],
            "cortex": (Path(p) / migrate_mod.OLD).is_dir(),
        }
        for p in roots
        if Path(p).is_dir()
    ]
    if as_json:
        typer.echo(json.dumps({"vaults": rows}))
        return
    for row in rows:
        typer.echo(
            f"Vault {row['path']}: format {row['state']}; "
            + (f"would run {', '.join(row['steps'])}" if row["steps"] else "nothing to run")
            + (" (after moving its .cortex/ folder)" if row["cortex"] else "")
        )


def _upgrade_formats(r: dict, say) -> None:
    """Bring each vault that moved cleanly to this version's format; a vault whose upgrade stops
    gets its error recorded, and the next open retries it."""
    from keepfold import migrations
    from keepfold.vault import Vault

    for x in r["vaults"]:
        if x["state"] in ("blocked", "error") or not Path(x["path"]).is_dir():
            continue
        try:
            st = migrations.ensure(Vault(Path(x["path"])), say=say)
            x["format"] = {"state": st.status, "detail": st.detail, "pending": list(st.pending)}
        except Exception as e:  # noqa: BLE001  (the installer reads the JSON: never a crash)
            x["format"] = {"state": "error", "detail": type(e).__name__, "pending": []}


def _print_migration_part(name: str, part: dict) -> None:
    """One line group for the settings folder or one vault."""
    n = f", {part['notes']} pages updated" if part.get("notes") else ""
    typer.echo(f"{name}: {MOVED.get(part['state'], part['state'])}{n}")
    if part.get("message"):
        typer.echo(f"  {part['message']}")
    if part.get("skipped"):
        typer.echo(
            f"  {part['skipped']} pages kept their old keys: their front matter could not be read."
        )
    if f := part.get("format"):
        typer.echo(
            "  "
            + (
                "Vault format up to date."
                if f["state"] == "current" and not f["pending"]
                else f["detail"]
            )
        )


def _print_migration(r: dict) -> None:
    for name, part in (
        ("Settings", r["home"]),
        *((f"Vault {x['path']}", x) for x in r["vaults"]),
        *((f"This computer's data for {x['path']}", x) for x in r.get("local_state", [])),
    ):
        _print_migration_part(name, part)
    for row in (r["apps"] or {}).get("rows", []):
        if row["action"] != "nothing":
            typer.echo(
                f"AI app {row['app']}: {row['action']}"
                + (f"\n  {row['note']}" if row.get("note") else "")
            )


@app.command()
def migrate(
    vaults: Annotated[
        list[Path] | None,
        typer.Option("--vault", help="A vault to move (repeatable); else the configured one."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option(
            "--json", help="One JSON object (state, exit, home, vaults, apps) for the installer."
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="List the vault format steps each vault still needs; change nothing."
        ),
    ] = False,
) -> None:
    """Move what Cortex (0.6.1 and older) left over to Keepfold.

    Moves ~/.cortex to ~/.keepfold, a vault's .cortex/ to .keepfold/ with its ignore lines and note
    keys, and the AI-app connections; then brings each vault to this Keepfold's format (a backup
    first), also in a source checkout. Exit 0: done or nothing to do. Exit 2: blocked (an old Cortex
    still runs). Exit 1: an error in the Cortex part. A format upgrade that stops is reported per
    vault and retried at the next open."""
    from keepfold import migrate as migrate_mod

    if dry_run:
        _print_migration_plan(vaults, as_json)
        raise typer.Exit(0)
    r = migrate_mod.everything(vaults or None)
    _upgrade_formats(r, say=(lambda line: typer.echo(line, err=True)) if as_json else typer.echo)
    if as_json:
        typer.echo(json.dumps(r, default=str))  # the installer reads it: never a crash
    else:
        _print_migration(r)
    raise typer.Exit(r["exit"])


@app.command("version", epilog=examples("keepfold version", "keepfold version --json"))
def version_cmd(
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="One JSON object: version, remote_protocol, python, edition, install_mode.",
        ),
    ] = False,
) -> None:
    """Print the version, Python, edition and install mode (`--json` for scripts)."""
    import platform

    from keepfold import flags, update
    from keepfold.remote import REMOTE_PROTOCOL

    info = {
        "version": update.current(),
        "remote_protocol": REMOTE_PROTOCOL,
        "python": platform.python_version(),
        "edition": flags.edition(),
        "install_mode": update.mode(),
    }
    if as_json:
        echo_json(info)
    else:
        for key, value in info.items():
            typer.echo(f"{key}: {value}")
