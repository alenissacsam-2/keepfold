"""`keepfold recall` and `keepfold ask`.

`recall` is the same search the AI apps get, printed; it never logs. `ask` answers from your
notes with the local model only. Private notes and browsing come only with `--private`, in a
real terminal, after the owner's check.
"""

from datetime import UTC, datetime
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, is_terminal, open_vault
from keepfold.cli.root import app, examples


def _hit_json(h: dict) -> dict:
    """The fields the text line prints, cleaned as it cleans them; a missing via or anchor_for
    is null."""
    from keepfold import render  # not at import: render pulls in the planner

    row = {k: h.get(k) for k in ("score", "match", "id", "title", "via", "anchor_for")}
    return {k: render.term(v) if isinstance(v, str) else v for k, v in row.items()}


def query_filter(idx, q):
    """The tools and filter behind a query's date range, sites or order; (None, None) when it
    names none of them."""
    if q.between is None and not q.sites and not q.sort:
        return None, None
    from keepfold.tools.read import ReadTools  # its filters need only an index

    tools = ReadTools.__new__(ReadTools)
    tools.index = idx
    return tools, tools._q_keep(q, None)


def search_hits(v, idx, q, *, limit: int, hops: int, ex, lexical: bool = False):
    """(hits, notice, filter) of the parsed query, as keepfold_recall ranks them: the topic
    ranked, kept to the range and services, in the asked order."""
    from keepfold import harvest, semantic
    from keepfold.events import EventLog

    tools, keep = query_filter(idx, q)
    hits, notice = semantic.search(
        idx,
        q.topic,
        semantic.MAX_LIMIT if tools else limit,
        hops,
        quiet=harvest.quiet(EventLog(v).iter_events()),
        explain=ex,
        near=tools is None,
        keep=keep,
        lexical=lexical,
    )
    if tools:  # index.find's top-ups carry no score
        hits = [
            {"score": 0.0, **h}
            for h in tools._q_hits(q, hits, keep, max(1, min(semantic.MAX_LIMIT, int(limit))))
        ]
    return hits, notice, keep


def recall_json(v, text: str, *, limit: int, hops: int = 1) -> list[dict]:
    """The hits `keepfold recall --json` prints for `text`, as data. `remote-hook recall` sends
    them to a joined computer, which gives the query on stdin, never in argv. No trace, no log."""
    from datetime import date

    from keepfold import anchor, harvest
    from keepfold import query as query_mod
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day
    from keepfold.index import Index

    idx = Index(v, Catalog.load(v))
    try:
        q = query_mod.parse(text, date.fromisoformat(local_day(datetime.now(UTC))))
        hits, _notice, keep = search_hits(v, idx, q, limit=limit, hops=hops, ex=None)
        evs = list(EventLog(v).iter_events()) if hits else []
        shown = anchor.serve(idx, v, hits, q.topic, evs=evs, keep=keep, quiet=harvest.quiet(evs))
    finally:
        idx.close()
    return [_hit_json(h) for h in shown]


def _print_misses(misses: list[dict]) -> None:
    """The pages that just missed the cut, and why."""
    typer.echo("missed:" if misses else "missed: none")
    for p in misses:
        typer.echo(f"{p['score']:.3f}  {p['id']}: {p['reason']}\n         " + _parts(p))


def _json_refusal(json_out: bool, explain: bool, show_misses: bool) -> None:
    """--json lists the hits only: the trace views stay text."""
    from keepfold.vault import VaultError

    if json_out and (explain or show_misses):
        raise VaultError(
            "invalid_argument", "--json lists the hits; use it without --explain or --show-misses."
        )


def _show_hits(
    hits: list[dict], shown: list[dict], rank: dict, parts: list[dict] | None, json_out: bool
) -> None:
    """The hits as one JSON list, or as the text lines (and "no hits" when there are none)."""
    if json_out:
        echo_json([_hit_json(h) for h in shown])
        return
    _print_shown(shown, rank, parts)
    if not hits:
        typer.echo(i18n.t("no hits"))


def _print_shown(shown: list[dict], rank: dict, parts: list[dict] | None) -> None:
    """One line per hit; with a trace (`parts`), each ranked hit's score parts below it."""
    from keepfold import render

    for h in shown:
        typer.echo(
            render.term(
                f"{h['score']:.3f}  {h['match']:<7}  {h['id']} — {h['title']}"
                + (f"  (via {h['via']})" if "via" in h else "")
                + (f"  (anchor for {h['anchor_for']})" if "anchor_for" in h else "")
            )
        )
        if parts is not None and h["id"] in rank:
            typer.echo("         " + _parts(parts[rank[h["id"]]]))


@app.command(
    "recall",
    epilog=examples(
        'keepfold recall "graph traversal"',
        'keepfold recall "dynamic programming" --limit 3',
    ),
)
@cli_command
def recall_cmd(
    query: str,
    *,
    limit: Annotated[int, typer.Option(help="Show at most this many hits.")] = 8,
    hops: Annotated[
        int, typer.Option(help="Also follow links up to this many steps from each hit (0-2).")
    ] = 1,
    vault: VaultOpt = None,
    explain: bool = typer.Option(
        False,
        help=(
            "A search trace: how the question was read (topic, date range, order, "
            "services, intent) and each hit's score parts "
            "(cosine, BM25, phonetic BM25, fused score, weight factors such as recency). "
            "Read-only."
        ),
    ),
    show_misses: bool = typer.Option(
        False, help="Also list the next 5 pages that missed the cut, and why."
    ),
    json_out: JsonOpt = False,
) -> None:
    """Find pages by meaning or keyword, plus the pages they link to.

    Never logs a recall. --json prints the hits as one JSON list instead."""
    from datetime import date

    from keepfold import anchor, harvest, semantic
    from keepfold import query as query_mod
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day
    from keepfold.index import Index

    _json_refusal(json_out, explain, show_misses)
    v = open_vault(vault)
    idx = Index(v, Catalog.load(v))
    ex = {} if explain or show_misses else None
    q = query_mod.parse(query, date.fromisoformat(local_day(datetime.now(UTC))))
    hits, notice, keep = search_hits(v, idx, q, limit=limit, hops=hops, ex=ex)
    if notice:
        typer.echo(notice, err=True)
    if explain:
        _trace_head(q, ex, keep is not None)
        for word in semantic.unmatched(idx, q.topic):
            typer.echo(f'  no match: "{word}" is in no page (a typo?)')
    parts, misses = (
        semantic.explained(idx, ex, hits, 5 if show_misses else 0) if ex is not None else ([], [])
    )
    # as keepfold_recall, the user's own statement goes directly above an outside hit (the
    # trace above is of the ranked hits; an anchor row has no score parts)
    rank = {h["id"]: k for k, h in enumerate(hits)}
    evs = list(EventLog(v).iter_events()) if hits else []
    shown = anchor.serve(idx, v, hits, q.topic, evs=evs, keep=keep, quiet=harvest.quiet(evs))
    _show_hits(hits, shown, rank, parts if explain else None, json_out)
    if show_misses:
        _print_misses(misses)


@app.command(
    "ask",
    epilog=examples('keepfold ask "What did I decide about my thesis topic?"'),
)
@cli_command
def ask_cmd(
    question: str,
    vault: VaultOpt = None,
    private: bool = typer.Option(
        False,
        "--private",
        help=(
            "Also read private notes and private browsing. The answer and its sources "
            "print here, so never use it where an AI app reads this terminal."
        ),
    ),
) -> None:
    """Answer a question from your notes with a local model.

    Reads your notes, saved AI chats and browsing, and answers with the local model only (Ollama or
    LM Studio); never a cloud model. Prints the cited sources. Private notes and private browsing
    only with --private: a terminal an AI app runs must never print them."""
    from keepfold import access, ask, render

    if private and not access.may_see(
        "terminal", access.Audience.LOCAL, "note", private_flag=True, tty=is_terminal()
    ):
        typer.echo(
            i18n.t(
                "Refused: private answers print only in a real terminal, never in one an AI "
                "app reads (stdin and stdout must both be a terminal). Run `keepfold ask "
                "--private` yourself in a terminal window, or ask without --private."
            ),
            err=True,
        )
        raise typer.Exit(1)
    if private:  # reading private notes needs the Hello pass (this process: one prompt)
        from keepfold.app import hello

        ok, why = hello.verify()
        if not ok:
            typer.echo(f"Refused: {why}", err=True)
            raise typer.Exit(1)
    try:
        out = ask.ask(open_vault(vault), question, private=private)
    except ValueError as e:  # localllm refuses a cloud model or a non-loopback url in config
        typer.echo(
            f"{e}. Fix localllm in ~/.keepfold/config.yaml: it must name a model on this computer.",
            err=True,
        )
        raise typer.Exit(1) from None
    if "error" in out:
        typer.echo(out["message"], err=True)
        raise typer.Exit(1)
    typer.echo(render.term(out["answer"]))
    for s in out["sources"]:
        typer.echo(render.term(f"[{s['n']}] {s['path']}"))
    typer.echo(f"answered by {out['model']}")


def _trace_head(q, ex: dict, kept: bool) -> None:
    """`recall --explain`'s first lines: keepfold.query's reading of the question `q` (what
    keepfold_recall, `ask` and Chat search), what was ranked (`kept`: filtered to its range
    and services) and the arms' weights."""
    from keepfold import render, semantic

    rng = (
        f"{q.lo} to {q.hi}" + (" (future: no page filter)" if q.future else "") if q.lo else "none"
    )
    sort = {"old": "oldest first", "new": "newest first"}.get(q.sort, "none")
    typer.echo(
        render.term(
            f'read as: topic "{q.topic}"; range {rng}; order {sort}; services '
            f"{', '.join(q.sites) or 'none'}; intent {q.intent}"
            + ("; no words of its own" if q.bare else "")
        )
    )
    if line := q.explain():
        typer.echo(f"  {line}")
    (w_cos, w_kw), w_ph = ex["w"], ex["w_ph"]
    typer.echo(
        render.term(
            f'ranked: the topic "{q.topic}"'
            + (", kept to the range and services" if kept else "")
            + (f", {sort}" if q.sort else "")
            + " (as keepfold_recall)"
        )
    )
    off = (
        " (no model)"
        if semantic.cosine_counts(q.topic)
        else " (an English model; the question is not in Latin script)"
    )
    typer.echo(
        f"arms: cosine x{w_cos:g}"
        + ("" if w_cos else off)
        + f", BM25 x{w_kw:g}, phonetic BM25 x{w_ph:.2g}"
    )


def _parts(p: dict) -> str:
    """One line of `semantic.explained` parts for `recall --explain`."""
    from keepfold import duplicates  # imported chat text is untrusted: no control chars, links

    out = [f"cos {p['cos']:.3f}" if p["cos"] is not None else "cos -", f"kw {p['kw']:.3f}"]
    if p["cover"] is not None:
        out.append(f"cover {p['cover']:.2f}")
    out.append(f"ph {p['ph']:.3f}")
    if p["ph_cover"] is not None:
        out.append(f"ph-cover {p['ph_cover']:.2f}")
    out.append(f"fused {p['fused']:.3f}")
    if p["weight"] != 1.0:
        out.append(
            f"weight {p['weight']:.3g} ("
            + " ".join(f"{k} {v:g}" for k, v in p["factors"].items())
            + ")"
        )
    if p["chunk"]:
        out.append(f'chunk@{p["at"]} "{duplicates.safe(p["chunk"], 80)}"')
    return "  ".join(out)
