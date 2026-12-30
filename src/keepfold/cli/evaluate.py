"""The measuring commands: the `eval` group (recall, learning, harvest-facts, agent, loop, all)
and `chat eval`.

They run on made-up or logged data and never write to the vault. `keepfold eval` alone runs
`all`.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold.cli.common import VaultOpt, cli_command, open_vault

eval_app = typer.Typer(help="Measure ranking on logged usage; bare `keepfold eval` runs `all`.")


chat_app = typer.Typer(help="Keepfold's Chat, from the command line.")


ChatEvalOut = Annotated[
    Path | None,
    typer.Option("--out", help="Also write the full report (answers, served passages) as JSON."),
]

ChatEvalKeep = Annotated[
    Path | None,
    typer.Option("--keep", help="Build the made-up vault in this new folder and leave it there."),
]

ChatEvalNoModel = Annotated[
    bool,
    typer.Option("--no-model", help="Run only the questions Keepfold answers with no model."),
]

ChatEvalServed = Annotated[
    bool, typer.Option("--served", help="List the passages each answer was given.")
]

ChatEvalRuns = Annotated[
    int,
    typer.Option(
        "--runs",
        min=1,
        help="Ask each model question this many times; a question passes "
        "pass^N only if every run passed.",
    ),
]

ChatEvalRetrieval = Annotated[
    bool,
    typer.Option(
        "--retrieval",
        help="Search only: the search model serves each question, a stub "
        "stands in for the chat model.",
    ),
]

ChatEvalReplay = Annotated[
    Path | None,
    typer.Option(
        "--replay",
        help="Re-score a report saved with --out with today's scorer, with no model and no vault.",
    ),
]


@chat_app.command("eval")
def chat_eval_cmd(
    *,
    out: ChatEvalOut = None,
    keep: ChatEvalKeep = None,
    no_model: ChatEvalNoModel = False,
    served: ChatEvalServed = False,
    runs: ChatEvalRuns = 1,
    retrieval: ChatEvalRetrieval = False,
    replay: ChatEvalReplay = None,
) -> None:
    """Run Chat's offline test: 60 questions on a made-up vault.

    The vault is made up in a temp folder and the answers are scored in code. Questions that need a
    model run only when a 2B local model is already loaded; nothing is loaded or downloaded, and
    your vault, settings and browsing are not used."""
    from keepfold import chat_eval, render

    if keep is not None and keep.exists():
        typer.echo(f"error: {keep} already exists; --keep needs a new folder.", err=True)
        raise typer.Exit(1)
    try:
        r = (
            chat_eval.replay(json.loads(replay.read_text(encoding="utf-8")))
            if replay
            else chat_eval.run(
                use_model=not no_model,
                keep=keep,
                runs=runs,
                retrieval=retrieval,
                progress=lambda d, n, qid: typer.echo(f"{d}/{n} {qid}", err=True),
            )
        )
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    typer.echo(render.term(chat_eval.summary(r, served)))
    if out is not None:
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        typer.echo(f"Report written to {out}")


@eval_app.callback(invoke_without_command=True)
def eval_main(ctx: typer.Context, k: int = 8, vault: VaultOpt = None) -> None:
    """Measure ranking on logged usage; bare `keepfold eval` runs `all`."""
    if ctx.invoked_subcommand is None:
        eval_all(k, vault)
    elif (
        getattr(ctx.get_parameter_source("vault"), "name", "") == "COMMANDLINE"
        or getattr(ctx.get_parameter_source("k"), "name", "") == "COMMANDLINE"
    ):  # typer vendors click: compare by name; an env vault is no dropped option
        raise typer.BadParameter(
            "put --k and --vault after the subcommand, e.g. `keepfold eval recall --vault X`."
        )


@eval_app.command("recall")
@cli_command
def eval_recall(
    k: Annotated[int, typer.Option(help="Score the top k hits.")] = 8, vault: VaultOpt = None
) -> None:
    """Replay logged recall queries through each ranking variant.

    Relevant means pages opened after the query. Reports recall@k and MRR, then the pages read soon
    after a prime that it had not served (from the X-ray log)."""
    from keepfold import recall_log, semantic, xray
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    v = open_vault(vault)
    pairs = recall_log.eval_set(recall_log.rows(v))
    embed = semantic.embedder_at(v.root)
    typer.echo(
        f"queries: {len(pairs)}"
        + (
            f" (too few to trust; need about {recall_log.MIN_TRUST})"
            if len(pairs) < recall_log.MIN_TRUST
            else ""
        )
    )
    if not embed:
        typer.echo(semantic.NOT_SET_UP + " (variants run keyword-only)", err=True)
    typer.echo(f"{'variant':<12} {'recall@' + str(k):>9} {'MRR':>6}")
    for name, m in recall_log.evaluate(Index(v, Catalog.load(v)), pairs, embed, k).items():
        typer.echo(f"{name:<12} {m[0]:>9.3f} {m[1]:>6.3f}")
    s = xray.slice_misses(xray.rows(v))
    typer.echo(
        f"prime slices: {s['primes']}; pages read within {xray.MISS_MINUTES} min after one: "
        f"{s['reads']}, {s['missed']} not in what it served"
        + (f" ({s['missed'] / s['reads']:.0%})" if s["reads"] else "")
    )


@eval_app.command("learning")
@cli_command
def eval_learning(
    since: Annotated[
        str | None, typer.Option(help="Only items graded on or after this local day (YYYY-MM-DD).")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Check how well logged forecasts matched graded results (read-only).

    How well the logged predicted_p forecast graded items (pass = correct at hints <= 1): Brier
    score, skill, log loss and reliability bins, split by mode, grader, source, item type and
    confidence."""
    from keepfold import learning_eval, levels
    from keepfold.events import EventLog
    from keepfold.vault import VaultError

    if since is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        raise VaultError("invalid_argument", "--since must be a day like 2026-11-01.")
    v = open_vault(vault)
    r = learning_eval.report(EventLog(v).iter_events(), levels.problem_concepts(v), since)
    typer.echo(json.dumps(r, indent=1) if json_out else learning_eval.text(r))


@eval_app.command("harvest-facts")
@cli_command
def eval_harvest_facts(
    file: Annotated[
        Path | None,
        typer.Option(
            "--file",
            help="A labelled eval file (default: the repo's tests/fixtures/harvest_eval.json).",
        ),
    ] = None,
) -> None:
    """Test the no-model fact finder on labelled chat turns.

    Reports precision, recall, hypothetical false positives and polarity flips against their
    targets. Reads no vault and writes nothing."""
    from keepfold import fact_harvest as fh
    from keepfold.vault import VaultError

    p = file or Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "harvest_eval.json"
    try:
        items = json.loads(p.read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise VaultError("invalid_argument", f"Cannot read the eval file {p}: {e}") from None
    r = fh.evaluate(items)
    t = fh.TARGETS
    typer.echo(f"turns: {r['turns']}  facts extracted: {r['extracted']}  right: {r['right']}")
    typer.echo(f"precision: {r['precision']:.1%} (target >= {t['precision']:.0%})")
    typer.echo(f"recall: {r['recall']:.1%} ({r['found']} of {r['expected']} expected facts)")
    typer.echo(
        f"hypothetical false positives: {r['hypothetical_fp']:.1%} ({r['unreal_hit']} of "
        f"{r['unreal']} hypothetical or roleplay turns; target <= "
        f"{t['hypothetical_fp']:.0%})"
    )
    typer.echo(
        f"reactions saved as facts: {r['reaction_fp']:.1%} ({r['reaction_hit']} of "
        f"{r['reaction']} reactions to the chat's own output; target <= "
        f"{t['reaction_fp']:.0%})"
    )
    typer.echo(f"polarity flips: {r['flips']} (target {t['flips']})")
    typer.echo(f"promotion facts not held for the Review: {r['held_missed']}")
    typer.echo("targets: met" if fh.meets(r) else "targets: NOT met")


@eval_app.command("agent")
@cli_command
def eval_agent(
    model: Annotated[
        bool,
        typer.Option(
            "--model",
            help="Also ask the local model you already loaded (Layer B, "
            "three replies per case); never loads one.",
        ),
    ] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Check each AI app gets the right lines about you and none it must not.

    Builds ten made-up vaults and checks what each app is served (no model); --model also checks a
    loaded local model's replies. Reads no vault of yours."""
    from keepfold import agent_eval

    r = agent_eval.run(model=model)
    typer.echo(json.dumps(r, indent=1) if json_out else agent_eval.summary(r))
    if r["a_fail"]:
        raise typer.Exit(1)


@eval_app.command("loop")
@cli_command
def eval_loop(
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Check that what you tell your AI apps comes back to you.

    Pushes made-up chats (26 things a student says) through Keepfold's no-model paths in a temporary
    home and a temporary notes folder, then counts what was kept, what the next chat is served and
    what retires unseen. Reads no vault of yours, never touches ~/.keepfold, loads no model. Run it
    from a repo checkout (it reads tests/fixtures/loop/)."""
    from keepfold import loop_eval

    try:
        r = loop_eval.run()
    except loop_eval.LoopRefused as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(r, indent=1) if json_out else loop_eval.summary(r))


@eval_app.command("all")
@cli_command
def eval_all(
    k: Annotated[int, typer.Option(help="Score the top k recall hits.")] = 8, vault: VaultOpt = None
) -> None:
    """Run the recall and learning evals together in one report.

    Appends its numbers (never queries or text) to .keepfold/eval-history.jsonl and prints deltas
    against an earlier run from another commit on the same day and index. Run it before and after a
    tuning change."""
    from keepfold import eval_history, learning_eval, levels, recall_log, semantic
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day
    from keepfold.index import Index

    v = open_vault(vault)
    idx = Index(v, Catalog.load(v))
    pairs = recall_log.eval_set(recall_log.rows(v))
    embed = semantic.embedder_at(v.root)
    if pairs and not embed:
        typer.echo(semantic.NOT_SET_UP + " (recall variants run keyword-only)", err=True)
    recall = recall_log.evaluate(idx, pairs, embed, k) if pairs else {}
    learning = learning_eval.report(EventLog(v).iter_events(), levels.problem_concepts(v))
    run = eval_history.rows(
        recall,
        len(pairs),
        k,
        learning,
        date=local_day(datetime.now(UTC)),
        sha=eval_history.git_sha(),
        index=eval_history.fingerprint(idx, embed is not None),
    )
    typer.echo(eval_history.text(run, eval_history.before(eval_history.read(v), run)))
    if run:
        eval_history.append(v, run)
