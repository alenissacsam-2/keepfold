"""The light part of keepfold_prime: the pinned Core, Profile, claim legend, Preferences and the
teaching-contract core, built from a Vault and the event log alone. It never imports the `mcp`
SDK, numpy or `keepfold.semantic` and never builds the Index, so the `keepfold prime-hook` process
stays fast on a large vault; the MCP server adds the Related block on top
(tools.keepfold.Keepfold.keepfold_prime). Preferences rank by meaning only with an embedder that
process already loaded.

The code lives in the submodules below. Callers and tests keep using `keepfold.prime.X`: reading
X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.prime` reaches the code that reads the name.
"""

from keepfold import pkgforward
from keepfold.index import _wrap  # noqa: F401  tests read prime._wrap

from . import (
    assemble,
    attempt,
    budget,
    capture,
    claimlines,
    donewhen,
    handoff,
    matching,
    memo,
    morning_letter,
    pages,
    playbook_block,
    preferences,
    profile,
    standing,
    teaching,
)

_MODULES = (
    matching,
    pages,
    budget,
    donewhen,
    claimlines,
    profile,
    teaching,
    playbook_block,
    attempt,
    standing,
    preferences,
    memo,
    morning_letter,
    handoff,
    capture,
    assemble,
)
pkgforward.install(__name__, _MODULES)
