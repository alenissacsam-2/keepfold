"""TODO docstring for health."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from keepfold import doctor as doctor_mod
from keepfold import (
    taint,
    vault_format,
)
from keepfold.cli.common import VaultOpt, _vault
from keepfold.cli.root import app
from keepfold.vault import (
    Vault,
    VaultError,
)


def _doctor_results(vault: Path | None, deep: bool = False) -> list[tuple]:
    """Every doctor check as (status, name, detail, fix); `keepfold doctor` prints them and
    `keepfold.app.diagnostics` reads the failing ones."""
    results = [
        doctor_mod.check_python(),
        doctor_mod.check_duplicate_servers(),
        doctor_mod.check_hidden_errors(),
        doctor_mod.check_exclude(),
        doctor_mod.check_home_acl(),
        doctor_mod.check_key_store(),
        doctor_mod.check_search_model(),
        doctor_mod.check_on_path(),
        doctor_mod.check_local_model(),
        doctor_mod.check_gpu(),
        doctor_mod.check_ai_apps(),
        *doctor_mod.check_skills(),
    ]
    try:
        root = _vault(vault, upgrade=False).root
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
            *doctor_mod.check_damaged_stores(root),
            *doctor_mod.check_index_store(root, deep),
            doctor_mod.check_folds(root),
            doctor_mod.check_contract_size(root),
            doctor_mod.check_claims(root),
            doctor_mod.check_kill(root),
            doctor_mod.check_me_pages(root),
            doctor_mod.check_private_browse_git(root),
            doctor_mod.check_chat_archive_git(root),
            doctor_mod.check_browse_legacy(root),
            *doctor_mod.check_clients(root),
            *doctor_mod.check_import_shapes(root),
        ]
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


@app.command()
def doctor(
    vault: VaultOpt = None,
    privacy: Annotated[
        bool, typer.Option("--privacy", help="Print only where Keepfold connects.")
    ] = False,
    security: Annotated[
        bool,
        typer.Option(
            "--security",
            help="Fire known memory attacks at a throwaway made-up vault "
            "(never your notes) and say PASS or FAIL for each.",
        ),
    ] = False,
    report: Annotated[
        bool,
        typer.Option(
            "--report",
            help="Print the details to paste into a bug report: versions, each "
            "check's state and reason, counts, free disk space, and masked log tails. No "
            "paths, names or notes.",
        ),
    ] = False,
    no_logs: Annotated[
        bool, typer.Option("--no-logs", help="With --report, leave out the log tails.")
    ] = False,
    fix_permissions: Annotated[
        bool,
        typer.Option(
            "--fix-permissions",
            help="Let only you (on Windows also SYSTEM and Administrators) open the vault folder.",
        ),
    ] = False,
    deep: Annotated[
        bool,
        typer.Option(
            "--deep",
            help="Also check the search index file from end to end (SQLite and "
            "full-text integrity): slow on a big vault.",
        ),
    ] = False,
) -> None:
    """Check Python/FTS5, the search model, PATH, the local model, OneDrive and the vault git,
    then list where Keepfold connects; exit 1 on any FAIL. --security: the offline red team
    (keepfold.redteam) instead. --report: the details for a bug report (--no-logs drops the
    log tails). --fix-permissions:
    owner-only permissions for the vault folder (D6 fix 4), the only way an existing vault's
    permissions change."""
    if fix_permissions:
        root = _vault(vault, upgrade=False).root
        if why := doctor_mod.lock_down(root):
            typer.echo(f"WARN  {why}")
            raise typer.Exit(1)
        typer.echo(f"PASS  {doctor_mod.check_vault_acl(root)[2]}")
        return
    if report:
        from keepfold.app import diagnostics

        try:
            root = _vault(vault, upgrade=False).root
        except VaultError:
            root = None
        typer.echo(diagnostics.bundle(root, logs=not no_logs))
        return
    if privacy:
        typer.echo("\n".join(doctor_mod.connects()))
        return
    if security:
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
        return
    results = _doctor_results(vault, deep)
    for status, name, detail, fix in results:
        typer.echo(f"{status:<4}  {name}: {detail}")
        if fix:
            typer.echo(f"      fix: {fix}")
    typer.echo("\n" + "\n".join(doctor_mod.connects()))
    if any(r[0] == "FAIL" for r in results):
        raise typer.Exit(1)


MOVED = {
    "nothing": "nothing to move",
    "done": "done",
    "both": "both folders exist",
    "blocked": "blocked",
    "error": "failed",
}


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
    """Move what Cortex (0.6.1 and older) left: ~/.cortex to ~/.keepfold, a vault's .cortex/ to
    .keepfold/ with its ignore lines and note keys, and the AI-app connections; then bring each
    vault to this Keepfold's format (a backup first; keepfold.migrations), also in a source
    checkout. Exit 0 done or nothing to do, 2 blocked (an old Cortex still runs), 1 error: the
    Cortex part's; a format upgrade that stops is reported per vault and retried at next open."""
    from keepfold import migrate as migrate_mod
    from keepfold import migrations

    if dry_run:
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
        for row in [] if as_json else rows:
            typer.echo(
                f"Vault {row['path']}: format {row['state']}; "
                + (f"would run {', '.join(row['steps'])}" if row["steps"] else "nothing to run")
                + (" (after moving its .cortex/ folder)" if row["cortex"] else "")
            )
        raise typer.Exit(0)
    r = migrate_mod.everything(vaults or None)
    say = (lambda line: typer.echo(line, err=True)) if as_json else typer.echo
    for x in r["vaults"]:
        if x["state"] in ("blocked", "error") or not Path(x["path"]).is_dir():
            continue
        try:
            st = migrations.ensure(Vault(Path(x["path"])), say=say)
            x["format"] = {"state": st.status, "detail": st.detail, "pending": list(st.pending)}
        except Exception as e:  # noqa: BLE001  (the installer reads the JSON: never a crash)
            x["format"] = {"state": "error", "detail": type(e).__name__, "pending": []}
    if as_json:
        typer.echo(json.dumps(r, default=str))  # the installer reads it: never a crash
    else:
        for name, part in (
            ("Settings", r["home"]),
            *((f"Vault {x['path']}", x) for x in r["vaults"]),
        ):
            n = f", {part['notes']} pages updated" if part.get("notes") else ""
            typer.echo(f"{name}: {MOVED.get(part['state'], part['state'])}{n}")
            if part.get("message"):
                typer.echo(f"  {part['message']}")
            if part.get("skipped"):
                typer.echo(
                    f"  {part['skipped']} pages kept their old keys: their front matter "
                    "could not be read."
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
        for row in (r["apps"] or {}).get("rows", []):
            if row["action"] != "nothing":
                typer.echo(
                    f"AI app {row['app']}: {row['action']}"
                    + (f"\n  {row['note']}" if row.get("note") else "")
                )
    raise typer.Exit(r["exit"])
