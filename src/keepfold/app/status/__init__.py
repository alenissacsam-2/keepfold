"""Read-only checks behind the app's sections, and thin adapters to `keepfold.localllm` and the
browse code (both still growing: every call is guarded, so a missing function shows as "not
available yet"). Nothing here writes, and nothing from browsing leaves as text: only counts,
states, dates and the owner's own settings (`facts.safe` filters the browse answers).

The code lives in the submodules below. Callers and tests keep using `keepfold.app.status.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.app.status` reaches the code that reads it.
"""

from keepfold import pkgforward

from . import (
    board,
    browsing,
    bug_report,
    cache,
    capture_health,
    facts,
    integration_rows,
    local_model,
    login,
    row_parts,
)

pkgforward.install(
    __name__,
    (
        board,
        browsing,
        bug_report,
        cache,
        capture_health,
        facts,
        integration_rows,
        local_model,
        login,
        row_parts,
    ),
)
