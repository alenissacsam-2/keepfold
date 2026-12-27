"""`Keepfold`: the 15 tool implementations composed into the one facade every caller uses."""

from __future__ import annotations

from keepfold.index import Index
from keepfold.prime import PRIME_PROMPT
from keepfold.tools.add import AddTools
from keepfold.tools.engine import Engine
from keepfold.tools.log import LogTools
from keepfold.tools.patch import PatchTools
from keepfold.tools.prime import PrimeTools
from keepfold.tools.read import ReadTools
from keepfold.tools.served import Served
from keepfold.tools.study import StudyTools
from keepfold.tools.tidy import TidyTools
from keepfold.tools.write import WriteTools
from keepfold.vault import Vault


def dry_prime(
    vault: Vault, client: str, prompt: str, every: bool = False, index: Index | None = None
) -> dict:
    """The app's X-ray dry run: what a new chat's keepfold_prime would serve the owner's MCP
    client named `client` ("" or "unknown": one that sends no name) for `prompt`, by the same
    selection (Keepfold._prime_select) under that client's profile, as {served, trimmed} ids by
    block and the context's `chars`. Nothing is written: no X-ray row, event, chat log, tag,
    session, index snapshot or vector cache, and the prompt is kept nowhere. `every`: with
    every scope, as the owner's own view (the X-ray's compare). `index`: a read-only
    (save=False) Index to reuse across runs (the app's one for its dry runs and compares); its
    withhold becomes this client's, and the selection's refresh moves the pages that changes,
    from the rows it holds, as a privacy change does."""
    c = Keepfold(vault, build=False)
    c.over_mcp = not every  # the client's profile applies, as over MCP
    c.sessions.client = None if client in ("", "unknown") else client
    if index is None:
        c._index = Index(vault, c.catalog, withhold=c._index_withheld, save=False)
    else:  # _prime_select's refresh applies the new withhold, under this run's catalog
        index.withhold, index.catalog, c._index = c._index_withheld, c.catalog, index
    c._ready.set()
    parts, xr, _ = c._prime_select(prompt[:PRIME_PROMPT], save=False)
    return {**xr, "chars": len("\n\n".join(parts))}


class Keepfold(
    StudyTools,
    ReadTools,
    PrimeTools,
    LogTools,
    PatchTools,
    TidyTools,
    AddTools,
    WriteTools,
    Served,  # after the mixins and before Engine: they are typed as Served, which is typed as Engine
    Engine,
):
    """The tool implementations; `build_server` registers each `keepfold_*` method as a tool."""
