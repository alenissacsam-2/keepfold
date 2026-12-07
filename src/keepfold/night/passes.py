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
    if not _passes or not flags.night() or app.root is None \
            or not (app.root / ".keepfold").is_dir() or app.read_only():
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


LINT = "lint"
REVISIT = 5  # pages a night marks "worth a look again" (lint.worth_a_look)


def lint_rows(vault) -> list[dict]:
    """The lint pass's ledger rows ({item, why: the finding's kind}); [] before it has run.
    An item is a hash of kind and page id and `why` a kind: the rows hold no page text."""
    from keepfold.night import ledger
    if not (vault.root / ledger.PATH).is_file():
        return []
    led = ledger.Ledger(vault)
    try:
        return led.items(LINT)
    finally:
        led.close()


def _lint(app, until):
    """Lint at night; the findings (and the pages worth a look again, by decay) go to the
    ledger as rows the morning letter counts. Each night replaces the last night's rows."""
    from collections import Counter
    from datetime import UTC, datetime

    from keepfold import lint
    from keepfold.events import local_day
    from keepfold.night import ledger
    from keepfold.vault import Vault

    vault = Vault(app.root)
    findings, _ = lint.lint_report(vault)  # private pages are never in it
    revisit = [{"kind": "revisit", "id": i} for i, _ in
               lint.worth_a_look(vault, local_day(datetime.now(UTC)), limit=REVISIT)]
    led = ledger.Ledger(vault)
    try:
        with led.db:  # not Ledger.forget: it would hash the stored keys again
            led.db.execute("DELETE FROM items WHERE pass = ?", (LINT,))
        for f in findings + revisit:
            led.put(LINT, f"{f['kind']}:{f['id']}", "todo", why=f["kind"], at=time.time())
    finally:
        led.close()
    return Counter(f["kind"] for f in findings + revisit)


register(LINT, _lint, "Tidy check")


def _file(app, until):
    from keepfold.night import file  # heavy imports: only when a tick runs
    return file.run(app, until)


register("file", _file, "File into topics")  # N5; D8 §10's row name
