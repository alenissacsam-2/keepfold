"""The hook for the night passes (no scheduler). A pass registers with `register(name, fn,
label)`; `run_new(app)` runs each registered pass once at the end of the app's chat-import step
and when a session closes (night.tick), through `health.step`, only while `app.night` is on, the
vault takes writes and no Job runs. Two ticks never overlap: one that finds another running
returns at once. A pass is called as `fn(app, until)` and must return by `until` (a
`time.monotonic()` deadline, CAP_S away): its cap per tick."""

from __future__ import annotations

import threading
import time

from keepfold.night import health

CAP_S = 30.0
_passes: dict = {}  # name -> fn(app, until)
TICK = threading.Lock()  # held while a tick runs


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
    if not TICK.acquire(blocking=False):
        return
    try:
        for name, fn in list(_passes.items()):
            if app.stop.is_set() or app.jobs.running():
                return
            try:
                health.step(name, lambda f=fn: f(app, time.monotonic() + CAP_S), app)
            except Exception as e:  # noqa: BLE001  (the next tick tries again)
                app.echo(f"keepfold app: the night pass {name} failed ({type(e).__name__})")
    finally:
        TICK.release()


def _extract(app, until):
    from keepfold.night import extract  # heavy imports: only when a tick runs

    return extract.tick(app, until)


register("extract", _extract, "Read chats")


def _lint(app, until):
    from keepfold.night import lint

    return lint.run(app, until)


register("lint", _lint, "Tidy check")


def _file(app, until):
    from keepfold.night import file  # heavy imports: only when a tick runs

    return file.run(app, until)


register("file", _file, "File into topics")


def _edges(app, until):
    from keepfold import edge_history

    return edge_history.run(app, until)


register("edges", _edges, "Link history")  # the typed edges' history as events


def _brain(app, until):
    from keepfold import brainmap  # heavy imports: only when a tick runs

    return brainmap.refresh(app.root, until)


register("brain", _brain, "Brain map")  # the brain's nearest-page table, kept current


def _ann(app, until):
    from keepfold import ann_usearch

    return ann_usearch.night(app, until)


register("ann", _ann, "Fast search index")  # rebuild a stale usearch index (add-on only)


def _nli(app, until):
    from keepfold import nli_model
    from keepfold.night import nli  # heavy imports: only when a tick runs

    model = nli_model.lazy()  # None unless `keepfold model download nli` finished
    try:
        return nli.run(app, until, model=model)
    finally:
        if model is not None:
            model.close()  # the session lives for this tick only


register("nli", _nli, "Disagreement check")  # flags statements that disagree (lead copy)


def _index(app, until):
    """Rewrite index.md only when a page changed since its last write: the newest page mtime
    against index.md's (a directory scan, no page parse). Skipped on a read-only vault."""
    import os
    from datetime import UTC, datetime

    from keepfold.dashboard.files import write_index
    from keepfold.vault import Vault

    if app.read_only():
        return {}
    vault = Vault(app.root)
    # browse pages stay out of index.md, so their writes must not trigger a rewrite
    folders = [vault.root / d for k in vault.KIND_DIRS if k != "browse" for d in vault.dirs(k)]
    newest = 0.0
    for folder in folders:
        if folder.is_dir():
            with os.scandir(folder) as it:
                newest = max([newest, *(e.stat().st_mtime for e in it if e.name.endswith(".md"))])
    idx = vault.root / "index.md"
    if idx.is_file() and idx.stat().st_mtime >= newest:
        return {}
    write_index(vault, now=datetime.now(UTC))
    return {"index": 1}


register("index", _index, "Index map")  # index.md kept current after a page changes
