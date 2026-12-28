"""The hook for the night passes (no scheduler). A pass registers with `register(name, fn,
label)`; `run_new(app)` runs each registered pass once at the end of the app's chat-import step
and when a session closes (night.tick), through `health.step`, only while `app.night` is on, the
vault takes writes and no Job runs. Two ticks never overlap: one that finds another running
returns at once. A pass is called as `fn(app, until)` and must return by `until` (a
`time.monotonic()` deadline, CAP_S away): its cap per tick."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from keepfold.night import commitments, health
from keepfold.secret_rules import log_where
from keepfold.vault import Vault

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
    """The registered passes, once each; a failure is recorded and logged by its type and place
    (`log_where`: no message, which can quote a note) and the next pass still runs."""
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
                app.echo(f"keepfold app: the night pass {name} failed: {log_where(e)}")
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


def _logchain(app, until):
    from keepfold import logchain

    return {"checkpoints": logchain.checkpoint(Vault(app.root))}


register("logchain", _logchain, "History seal")  # checkpoints that make an edited log show

INDEX_RESERVE_S = 5.0  # the time a write_index needs; a tick with less left skips it
INDEX_STATE = ".keepfold/index-state.json"  # the page count the last write saw (tool-owned)


def _scan(vault: Vault) -> tuple[int, float, float]:
    """(page count, newest page mtime, newest event-log mtime): stats only, no page parse.
    Browse pages stay out of index.md, so their writes do not count."""
    pages, newest = 0, 0.0
    for kind in vault.KIND_DIRS:
        if kind == "browse":
            continue
        for d in vault.dirs(kind):
            folder = vault.root / d
            for e in _entries(folder, ".md"):
                pages += 1
                newest = max(newest, e.stat().st_mtime)
    events = max([0.0, *(e.stat().st_mtime for e in _entries(vault.root / "events", ".jsonl"))])
    return pages, newest, events


def _entries(folder: Path, suffix: str) -> list[os.DirEntry]:
    """The files of `folder` ending in `suffix`; none when the folder is missing."""
    if not folder.is_dir():
        return []
    with os.scandir(folder) as it:
        return [e for e in it if e.name.endswith(suffix)]


def _state_pages(path: Path) -> int | None:
    """The page count the last write saw; None when there is no state yet or it is unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data.get("pages") if isinstance(data, dict) else None


def _index(app, until):
    """Rewrite index.md when its text would change: a page was added, edited or deleted, or an
    event was appended (levels and glyphs come from events). Skipped on a read-only vault and
    when the tick has less than INDEX_RESERVE_S left."""
    from keepfold.dashboard.files import write_index

    if app.read_only() or time.monotonic() + INDEX_RESERVE_S > until:
        return {}
    vault = Vault(app.root)
    pages, newest, events = _scan(vault)
    idx = vault.root / "index.md"
    if idx.is_file():
        stamp = idx.stat().st_mtime
        if newest <= stamp and events <= stamp and _state_pages(vault.root / INDEX_STATE) == pages:
            return {}
    write_index(vault, now=datetime.now(UTC))
    vault.write_text(vault.root / INDEX_STATE, json.dumps({"pages": pages}))  # after index.md
    return {"index": 1}


register("index", _index, "Index map")  # index.md kept current after a page or event changes


def _toolkit(app, until):
    import os
    from datetime import UTC, datetime
    from pathlib import Path

    from keepfold import semantic
    from keepfold.events import local_day
    from keepfold.toolkit import store
    from keepfold.vault import Vault

    out = store.maintain(
        Vault(app.root),
        Path.home(),
        dict(os.environ),
        local_day(datetime.now(UTC)),
        semantic.loaded_embedder(),  # a model already in memory; never a load
    )
    return {k: len(v) if isinstance(v, list) else int(v) for k, v in (out or {}).items()}


register("toolkit", _toolkit, "Skills and tools")


register("commitments", lambda app, until: commitments.tick(app, until), "Deadlines and promises")


def _tidyups(app, until):
    from keepfold.night import consolidate, hubs, plans  # heavy imports: only when a tick runs

    vault, out = Vault(app.root), Counter()
    for step in (hubs.run, plans.run, consolidate.run):
        out.update(step(vault, until=until, guard=app.reviewing))
    return out


register("tidyups", _tidyups, "Tidy-up cards")  # pages under topics, notes that say one thing
