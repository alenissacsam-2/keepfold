"""The `topics` group: the topic tree of hubs, filing a page under a hub, rebuilds and splits.

Splits and attaches are proposals written to a file first; applying one needs its hash.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Annotated

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

topics_app = typer.Typer(no_args_is_help=True, help="The topic tree: hubs, filing, rebuilds.")


def _topics(vault: Path | None, embed: bool = False):
    """(vault, index, embedder or None) for the topics commands; `embed` requires the model."""
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import VaultError

    v = open_vault(vault)
    model = semantic.embedder_at(v.root) if embed else None
    if embed and model is None:
        raise VaultError("invalid_argument", semantic.NOT_SET_UP)
    return v, Index(v, Catalog.load(v)), model


DryRun = Annotated[bool, typer.Option("--dry-run", help="Report what would change; write nothing.")]


@topics_app.command("status")
@cli_command
def topics_status(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Counts: hubs per depth, hubs over the split size, unfiled pages."""
    from keepfold import topics

    _, idx, _ = _topics(vault)
    s = topics.status(idx, topics.tree(idx))
    if json_out:
        echo_json({**s, "split_n": topics.SPLIT_N})
        return
    typer.echo(
        f"hubs: {s['hubs']} ("
        + ", ".join(f"depth {d}: {n}" for d, n in s["by_depth"].items())
        + ")"
    )
    typer.echo(f"hubs over {topics.SPLIT_N} direct pages: {s['over_split']}")
    typer.echo(f"pages (resources and notes): {s['pages']}; unfiled: {s['unfiled']}")


TopicsAttachMargin = Annotated[
    float | None,
    typer.Option(
        help="How far the best hub must beat the next one (default: the search "
        "model's, 0.02 for the fast one)."
    ),
]

TopicsAttachFloor = Annotated[
    float | None,
    typer.Option(
        help="The lowest similarity that still files a page (default: the "
        "search model's, 0.80 for the fast one)."
    ),
]

TopicsAttachLimit = Annotated[
    int | None, typer.Option(help="Try a seeded sample of N unfiled pages.")
]


@topics_app.command("attach")
@cli_command
def topics_attach(
    dry_run: DryRun = False,
    margin: TopicsAttachMargin = None,
    floor: TopicsAttachFloor = None,
    limit: TopicsAttachLimit = None,
    vault: VaultOpt = None,
) -> None:
    """File unfiled resources and notes under their nearest topic hub.

    Backs off to the parent when the top hubs are close; the rest stay unfiled. Each filing is
    logged like the night's, so the app's Undo takes it back and the night never refiles a page you
    unfile."""
    from keepfold import render, topics
    from keepfold.night import file as night_file
    from keepfold.night import record

    v, idx, embed = _topics(vault, embed=True)
    floor_m, margin_m = topics.filing(embed)  # None defaults: topics imports numpy
    margin = margin_m if margin is None else margin
    floor = floor_m if floor is None else floor
    n, results = topics.attach_unfiled(idx, embed, margin, floor, limit)
    tree = topics.tree(idx)
    done = [(p, a) for p, a in results if a.hub]
    by = Counter(min(tree.depth(a.hub), 3) for _, a in done)
    typer.echo(
        f"attached {len(done)} of {n} (area {by[1]}, subtopic {by[2]}, leaf {by[3]}); "
        f"left unfiled {n - len(done)}"
    )
    for p, a in done[: max(10, limit or 0)]:
        typer.echo(
            f"  {p} -> {a.hub} ({a.score:.3f}): {render.term(idx._notes[p]['title'])} -> "
            f"{render.term(tree.title[a.hub])}"
        )
    if not dry_run:  # `filed` events, as the night pass writes
        record.file(
            v,
            night_file.PASS,
            [(p, [a.hub]) for p, a in done],
            how="hand",
            by={"source": "self", "session": "cli"},
        )
    typer.echo("dry run: nothing written" if dry_run else "written")


@topics_app.command("build")
@cli_command
def topics_build(dry_run: DryRun = False, vault: VaultOpt = None) -> None:
    """Rebuild the generated hub sections in place.

    Regenerates the Part of line, Sub-topics, Conversations and Areas, and the month pages' Links;
    hand-written text is never rewritten."""
    from keepfold import topics

    v, idx, _ = _topics(vault)
    c = topics.build(v, idx, dry_run)
    typer.echo(
        f"{'would change' if dry_run else 'changed'}: hubs {c['hubs']}, month pages "
        f"{c['months']}; unchanged {c['unchanged']}"
        + (f"; skipped {c['unsafe']} (hand-written text would change)" if c["unsafe"] else "")
    )


def _list_split_candidates(vault: Path | None) -> None:
    from keepfold import topics

    _, idx, _ = _topics(vault)
    rows = topics.split_candidates(idx, topics.tree(idx))
    typer.echo(f"split candidates (over {topics.SPLIT_N} direct pages): {len(rows)}")
    for h, n in rows:
        typer.echo(f"  {h} ({n} pages)")


def _write_split_proposal(v, hub: str, prop: dict) -> None:
    """Write the proposal file and print its clusters."""
    from keepfold import topics

    topics.write_proposal(v, prop)
    typer.echo(
        f"{hub}: k={prop['k']} silhouette {prop['silhouette']:.3f} hash "
        f"{prop['hash']}" + (f" ({prop['note']})" if prop.get("note") else "")
    )
    for k, c in enumerate(prop["clusters"], 1):
        typer.echo(f"  cluster {k} ({len(c['members'])} pages): {', '.join(c['terms'])}")
        for s in c["sample_titles"]:
            typer.echo(f"    - {s}")
    typer.echo(f"  stay on the parent: {len(prop['stay'])}")
    typer.echo(f"written {topics.proposal_path(v, hub)}")


def _apply_split(v, idx, embed, hub: str, prop: dict) -> None:
    """Create the proposal's children, named from their title terms and marked provisional."""
    from keepfold import render, topics

    res = topics.apply_split(
        v, idx, embed, hub, prop["hash"], topics.auto_children(prop), provisional=True
    )
    for c in res["children"]:
        typer.echo(f"  {c['id']} ({c['n']} pages): {render.term(c['title'])}")
    typer.echo(
        f"created {len(res['children'])} provisional sub-topics; {res['stayed']} pages "
        "stay on the parent"
    )


@topics_app.command("split")
@cli_command
def topics_split(
    hub: Annotated[str | None, typer.Argument(help="The hub to split.")] = None,
    propose: Annotated[
        bool, typer.Option("--propose", help="Write and print the proposal.")
    ] = False,
    apply: Annotated[
        bool, typer.Option("--apply", help="Apply the proposal (needs --auto-names).")
    ] = False,
    auto_names: Annotated[
        bool,
        typer.Option(
            "--auto-names",
            help="Name the children from their title terms and mark "
            "them names: provisional (no chat needed).",
        ),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Propose splits for big hubs.

    With no HUB, lists the candidates; --propose writes and prints one; --apply --auto-names applies
    it offline."""
    from keepfold import topics
    from keepfold.vault import VaultError

    if hub is None:
        _list_split_candidates(vault)
        return
    if propose == apply:
        raise VaultError("invalid_argument", "Pass --propose or --apply --auto-names.")
    if apply and not auto_names:
        raise VaultError(
            "invalid_argument",
            "--apply needs --auto-names; to name the children "
            "yourself, use keepfold_reflect (pack, then action=split) in a chat.",
        )
    v, idx, embed = _topics(vault, embed=True)
    t = topics.tree(idx)
    prop = topics.propose_split(idx, t, topics.head_stack(idx, embed), hub)
    if prop is None:
        raise VaultError(
            "invalid_argument",
            f"No split proposal for '{hub}': not a hub, too "
            f"deep, under {3 * topics.MIN_CHILD} pages, or no clear clusters.",
        )
    if propose:
        _write_split_proposal(v, hub, prop)
    else:
        _apply_split(v, idx, embed, hub, prop)


TopicsEvalMargins = Annotated[str, typer.Option(help="Comma-separated margins to try.")]

TopicsEvalFloor = Annotated[float | None, typer.Option(help="The similarity floor (default 0.80).")]

TopicsEvalSplits = Annotated[
    bool,
    typer.Option("--splits", help="Score the hand-made splits against automatic ones instead."),
]


@topics_app.command("eval")
@cli_command
def topics_eval(
    margins: TopicsEvalMargins = "0.01,0.02,0.03",
    floor: TopicsEvalFloor = None,
    splits: TopicsEvalSplits = False,
    vault: VaultOpt = None,
) -> None:
    """Leave-one-out test on the pages that have hubs.

    Reports the attached share, precision (the page's hub or an ancestor) and exact share per
    margin. --splits: silhouette, browse cost, cohesion and ARI of the hand-made splits against
    automatic ones. Read-only."""
    from keepfold import topics
    from keepfold.vault import VaultError

    floor = topics.FLOOR if floor is None else floor
    try:
        ms = [float(m) for m in margins.split(",") if m.strip()]
    except ValueError:
        raise VaultError("invalid_argument", "margins must be numbers like 0.01,0.02.") from None
    _, idx, embed = _topics(vault, embed=True)
    if splits:
        r = topics.evaluate_splits(idx, topics.tree(idx), topics.head_stack(idx, embed))
        typer.echo(f"split hubs: {r['hubs']}; compared with an automatic split: {r['compared']}")
        typer.echo(
            f"manual silhouette: p25 {r['manual_sil_p25']:.3f} (SIL_MIN candidate), "
            f"median {r['manual_sil_median']:.3f}; SIL_MIN now {topics.SIL_MIN}"
        )
        typer.echo(
            f"browse reduction (median): manual {r['manual_browse']:.3f}, automatic "
            f"{r['auto_browse']:.3f}, ratio {r['browse_ratio']:.2f} (gate >= 0.80)"
        )
        typer.echo(
            f"cohesion (median): manual {r['manual_cohesion']:.3f}, automatic "
            f"{r['auto_cohesion']:.3f}; ARI median {r['ari']:.3f}"
        )
        return
    rows = topics.evaluate(idx, topics.tree(idx), topics.head_stack(idx, embed), ms, floor)
    typer.echo(f"pages with hubs: {rows[0]['pages'] if rows else 0}; floor {floor}")
    typer.echo(f"{'margin':>7} {'attached':>9} {'precision':>10} {'exact':>6}  depth 1/2/3+")
    for r in rows:
        d: Counter = Counter()
        for k, x in r["depth"].items():
            d[min(k, 3)] += x
        typer.echo(
            f"{r['margin']:>7.3f} {r['attached']:>9.3f} {r['precision']:>10.3f} "
            f"{r['exact']:>6.3f}  {d[1]}/{d[2]}/{d[3]}"
        )
