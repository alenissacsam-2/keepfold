"""The hook for the night passes still to come (D8 cut by D30: no scheduler). A pass registers
with `register(name, fn, label)`; `run_new(app)` runs each registered pass once at the end of the
app's chat-import step, through `health.step`, only while `app.night` is on, the vault takes
writes and no Job runs. A pass is called as `fn(app, until)` and must return by `until` (a
`time.monotonic()` deadline, CAP_S away): its cap per tick."""

from __future__ import annotations

import time

from keepfold.night import health

CAP_S = 30.0
_passes: dict = {}  # name -> fn(app, until)


def register(name: str, fn, label: str) -> None:
    """`name`: a ledger token (night.ledger.TOKEN); `label`: its Status row's name."""
    from keepfold.night.ledger import TOKEN

    if not TOKEN.fullmatch(name) or name in health.PASSES:
        raise ValueError(f"pass name {name!r} is taken or not a token")
    _passes[name] = fn
    health.PASSES[name] = label


def run_new(app) -> None:
    """The registered passes, once each; a failure is recorded and logged by type name and the
    next pass still runs."""
    from keepfold import flags

    if (
        not _passes
        or not flags.night()
        or app.root is None
        or not (app.root / ".keepfold").is_dir()
        or app.read_only()
    ):
        return
    for name, fn in list(_passes.items()):
        if app.stop.is_set() or app.jobs.running():
            return
        try:
            health.step(name, lambda f=fn: f(app, time.monotonic() + CAP_S), app)
        except Exception as e:  # noqa: BLE001  (the next tick tries again)
            app.echo(f"keepfold app: the night pass {name} failed ({type(e).__name__})")


def _extract(app, until):
    from keepfold.night import extract  # heavy imports: only when a tick runs

    return extract.tick(app, until)


register("extract", _extract, "Read chats")  # D8 §10's row name


def _lint(app, until):
    from keepfold.night import lint

    return lint.run(app, until)


register("lint", _lint, "Tidy check")  # R16


def _file(app, until):
    from keepfold.night import file  # heavy imports: only when a tick runs

    return file.run(app, until)


register("file", _file, "File into topics")  # N5; D8 §10's row name


def _edges(app, until):
    from keepfold import edge_history

    return edge_history.run(app, until)


register("edges", _edges, "Link history")  # R60 G4: the typed edges' history as events


def _brain(app, until):
    from keepfold import brainmap  # heavy imports: only when a tick runs

    return brainmap.refresh(app.root, until)


register("brain", _brain, "Brain map")  # R58 T6: the brain's nearest-page table, kept current


def _ann(app, until):
    from keepfold import ann_usearch

    return ann_usearch.night(app, until)


register("ann", _ann, "Fast search index")  # R58 T4u: rebuild a stale usearch index (add-on only)


def _nli(app, until):
    from keepfold import nli_model
    from keepfold.night import nli  # heavy imports: only when a tick runs

    model = nli_model.lazy()  # None unless `keepfold model download nli` finished
    try:
        return nli.run(app, until, model=model)
    finally:
        if model is not None:
            model.close()  # the session lives for this tick only


register("nli", _nli, "Disagreement check")  # R61: flags statements that disagree (lead copy)
