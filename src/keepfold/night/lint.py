"""The night's lint pass. It runs keepfold.lint and the decay ordering over the vault and
leaves ledger rows the morning letter counts; each night replaces the last night's rows. A row
is a hash of kind and page id plus the kind as `why`, so the ledger holds no page text and no
private page (lint never reports one). It writes no event and no page."""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime

from keepfold import lint, localstate
from keepfold.events import local_day
from keepfold.night import ledger
from keepfold.vault import Vault, read_notes

PASS = "lint"
LABEL = "Tidy check"
REVISIT = 5  # pages a night marks "worth a look again" (lint.worth_a_look)


def rows(vault: Vault) -> list[dict]:
    """The pass's ledger rows ({item, why}); [] before it has run."""
    if not localstate.at(vault.root, ledger.PATH).is_file():
        return []
    led = ledger.Ledger(vault)
    try:
        return led.items(PASS)
    finally:
        led.close()


def run(app, until: float) -> Counter:
    """Findings per kind (and `revisit`) written this tick."""
    vault = Vault(app.root)
    notes = list(read_notes(vault))  # one walk of the pages for both
    findings, _ = lint.lint_report(vault, notes=notes)
    revisit = [
        {"kind": "revisit", "id": i}
        for i, _ in lint.worth_a_look(
            vault, local_day(datetime.now(UTC)), limit=REVISIT, notes=notes
        )
    ]
    led = ledger.Ledger(vault)
    try:
        new = {ledger.key(f"{f['kind']}:{f['id']}"): f["kind"] for f in findings + revisit}
        if new == {r["item"]: r["why"] for r in led.items(PASS)}:
            return Counter(f["kind"] for f in findings + revisit)  # same rows: write nothing
        with led.db:  # not Ledger.forget: it would hash the stored keys again
            led.db.execute("DELETE FROM items WHERE pass = ?", (PASS,))
        for f in findings + revisit:
            led.put(PASS, f"{f['kind']}:{f['id']}", "todo", why=f["kind"], at=time.time())
    finally:
        led.close()
    return Counter(f["kind"] for f in findings + revisit)
