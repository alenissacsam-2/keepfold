"""The concept catalog commands: `concept` (add, alias, merge, duplicates), `catalog sync`
and `index rebuild`.

`catalog.yaml` and the search index are derived from the notes; these commands keep them in
step. Notes are changed only through `keepfold.vault`.
"""

from __future__ import annotations

from typing import Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command, open_vault

concept_app = typer.Typer(no_args_is_help=True, help="Edit the concept catalog.")


catalog_app = typer.Typer(no_args_is_help=True, help="Keep catalog.yaml in step with the notes.")


index_app = typer.Typer(no_args_is_help=True, help="The search index file (.keepfold/index.db).")


@index_app.command("rebuild")
@cli_command
def index_rebuild(
    vault: VaultOpt = None,
    vectors: Annotated[
        bool,
        typer.Option(
            "--vectors",
            help="Also delete the float32 vector files (.keepfold/vectors/*.f32) and "
            "make them again from vectors.db (no model is needed).",
        ),
    ] = False,
) -> None:
    """Delete the search index and build it again from your pages.

    Deletes index.db, its -wal and -shm, quarantined copies and an old JSON snapshot. The index is a
    cache: your pages and events are never touched. A brain running for the vault is asked to let go
    of the file first."""
    from keepfold import index_admin, seams

    v = open_vault(vault, upgrade=False)
    seams.check(v.root, "write")
    got = index_admin.rebuild(v, vectors)
    typer.echo(f"search index built again: {got['pages']} pages")
    if vectors:
        typer.echo(f"vector files made again: {got['vectors']}")


@concept_app.command("add")
@cli_command
def concept_add(
    title: str,
    *,
    parent: Annotated[
        str | None,
        typer.Option(help="The parent id (a domain for an area, an area for a concept)."),
    ] = None,
    kind: Annotated[str, typer.Option(help="domain|area|concept")] = "concept",
    alias: Annotated[
        list[str] | None, typer.Option(help="Another name for it; repeat for more.")
    ] = None,
    requires: Annotated[
        list[str] | None, typer.Option(help="A concept id it builds on; repeat for more.")
    ] = None,
    force: Annotated[bool, typer.Option(help="Add it even when a similar concept exists.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Add a domain, area or concept to the catalog and create its note."""
    from keepfold.catalog import Catalog
    from keepfold.vault import VaultError

    v = open_vault(vault)
    try:
        cat = Catalog.load(v)
        id = cat.add(kind, title, parent, alias or [], requires or [], force)
    except VaultError as e:
        if e.code == "duplicate_suggested":
            raise VaultError(e.code, f"{e} (pass --force)") from None
        raise
    typer.echo(f"{'adopted' if cat.adopted else 'added'} {kind} {id}")


@concept_app.command("alias")
@cli_command
def concept_alias(id: str, alias: str, vault: VaultOpt = None) -> None:
    """Add an alias to a domain, area or concept."""
    from keepfold.catalog import Catalog

    Catalog.load(open_vault(vault)).alias(id, alias)
    typer.echo(f"aliased '{alias}' -> {id}")


@concept_app.command("merge")
@cli_command
def concept_merge(src: str, dst: str, vault: VaultOpt = None) -> None:
    """Fold concept SRC into DST and append a remap event."""
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog

    v = open_vault(vault)
    cat = Catalog.load(v)
    src, dst = cat.resolve(src), cat.resolve(dst)
    cat.merge(src, dst)
    EventLog(v).append(
        session="cli",
        kind="remap",
        source="external",
        fields={"object": f"concept:{dst}", "ref": f"concept:{src}"},
    )
    typer.echo(f"merged {src} into {dst}; remap logged")


def _log_change(v, id: str, op: str, **extra) -> None:
    """One `change` event for a repair command: what was done to concept `id`, source external."""
    from keepfold.events import EventLog

    change = {"tool": "concept", "id": id, "kind": "concept", "op": op, **extra}
    EventLog(v).append(
        session="cli",
        kind="change",
        source="external",
        fields={"payload": {"note": op, "concept": id, "change": change}},
    )


DryRun = Annotated[bool, typer.Option("--dry-run", help="Say what would change; change nothing.")]


@concept_app.command("move")
@cli_command
def concept_move(id: str, area: str, dry_run: DryRun = False, vault: VaultOpt = None) -> None:
    """Move concept ID under AREA (catalog, parent, domain); its levels stay."""
    from keepfold.catalog import Catalog

    v = open_vault(vault)
    cat = Catalog.load(v)
    id, area = cat.resolve(id), cat.resolve(area, ("area",))
    if dry_run:
        typer.echo(f"would move {id} from {cat.entries[id].parent} to {area}")
        return
    old = cat.move(id, area)
    _log_change(v, id, "move", target=area, **{"from": old})
    typer.echo(f"moved {id} from {old} to {area}; change logged")


@concept_app.command("retitle")
@cli_command
def concept_retitle(id: str, title: str, dry_run: DryRun = False, vault: VaultOpt = None) -> None:
    """Give a domain, area or concept a new title; the old one stays as an alias."""
    from keepfold.catalog import KINDS, Catalog

    v = open_vault(vault)
    cat = Catalog.load(v)
    id = cat.resolve(id, KINDS)
    if dry_run:
        typer.echo(f"would retitle {id}: '{cat.entries[id].title}' -> '{title}'")
        return
    old = cat.retitle(id, title)
    if cat.entries[id].kind == "concept":
        _log_change(v, id, "retitle", target=title, **{"from": old})
    typer.echo(f"retitled {id}: '{old}' -> '{title}'")


@concept_app.command("retire")
@cli_command
def concept_retire(id: str, dry_run: DryRun = False, vault: VaultOpt = None) -> None:
    """Retire concept ID: out of paths and the catalog; its page is kept."""
    from keepfold.catalog import Catalog

    v = open_vault(vault)
    cat = Catalog.load(v)
    id = cat.resolve(id)
    if dry_run:
        typer.echo(f"would retire {id} ({cat.entries[id].title})")
        return
    cat.retire(id)
    _log_change(v, id, "retire")
    typer.echo(f"retired {id}; its page is kept")


@concept_app.command("remap-inbox")
@cli_command
def concept_remap_inbox(
    slug: str, concept: str, dry_run: DryRun = False, vault: VaultOpt = None
) -> None:
    """Point the inbox name SLUG at CONCEPT (a remap event)."""
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog
    from keepfold.vault import VaultError

    v = open_vault(vault)
    dst = Catalog.load(v).resolve(concept)
    ref = f"inbox:{slug.removeprefix('inbox:')}"
    if not any(e.get("object") == ref for e in EventLog(v).iter_events()):
        raise VaultError("unknown_id", f"No event is filed under '{ref}'; check inbox.md.")
    if dry_run:
        typer.echo(f"would remap {ref} to {dst}")
        return
    EventLog(v).append(
        session="cli",
        kind="remap",
        source="external",
        fields={"object": f"concept:{dst}", "ref": ref},
    )
    typer.echo(f"remapped {ref} to {dst}")


@concept_app.command("duplicates")
@cli_command
def concept_duplicates(
    limit: Annotated[int, typer.Option(help="pairs to show")] = 20, vault: VaultOpt = None
) -> None:
    """List concept pairs that probably mean the same thing.

    With the evidence and the merge command for each. Read-only: it merges nothing."""
    from keepfold import duplicates, semantic

    v = open_vault(vault)
    typer.echo(duplicates.report(*duplicates.find(v, semantic.embedder_at(v.root), limit)))


def state_reason(st) -> str:
    """Short reason for a concept's new state, from the Solid criteria it misses."""
    from keepfold import levels

    if st is None:
        return "no events"
    if st.state == "solid":
        return "meets solid criteria" + (
            " (practiced: no checked answer yet)" if st.ai_only else ""
        )
    why = []
    if not st.depth_pass:
        why.append("no application/transfer pass")
    if (st.stability or 0) < levels.SOLID_STABILITY:
        # truncate, so 9.97 never prints as "10.0 < 10"
        why.append(
            f"stability {int((st.stability or 0) * 10) / 10:.1f} < {levels.SOLID_STABILITY:g}"
        )
    if st.pass_days < levels.SOLID_PASS_DAYS:
        why.append(f"{st.pass_days} pass day{'s' * (st.pass_days != 1)} < {levels.SOLID_PASS_DAYS}")
    if st.solid_after or st.ai_only:
        why.append(levels.gap_note(st))
    elif not st.gap_pass and st.pass_days:
        why.append(
            f"no pass {levels.SOLID_GAP_DAYS}+ days after the first pass "
            f"with {levels.SOLID_REST_DAYS}+ days off before it"
        )
    return "; ".join(why) or st.state


def sync_report_lines(report: dict[str, list[str]]) -> list[str]:
    return [f"{what} {item}" for what, items in report.items() for item in items]


@catalog_app.command("sync")
@cli_command
def catalog_sync_cmd(vault: VaultOpt = None) -> None:
    """Make catalog.yaml agree with domains/, areas/ and concepts/; never deletes."""
    from keepfold.catalog import sync as catalog_sync

    typer.echo("\n".join(sync_report_lines(catalog_sync(open_vault(vault)))) or "catalog in sync")
