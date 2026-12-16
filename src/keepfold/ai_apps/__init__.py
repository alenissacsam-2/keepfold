"""The AI apps Keepfold can add itself to (the Connect page of the app, and `keepfold setup`).

Each connector has `detect()` (the app is on this computer), `connected()` (its config holds a
`keepfold` entry), `plan(add, entry)` (the files that would change), `apply(entry)` and `remove()`.
Every write backs the file up first (`<name>.keepfold-YYYYmmdd-HHMMSS.bak` beside it), changes
only the `keepfold` entry, and leaves a file it cannot parse untouched with a clear message.
`entry` is `clients.server_entry(...)`: {"command": ..., "args": ["mcp", "--vault", ...]}.
Cursor, VS Code (Copilot) and Codex also get a marked Keepfold block (the pinned core and the
keepfold_prime line) in a rules file (`Rules`); `refresh_rules` keeps it current. Gemini CLI and
Codex CLI also get Keepfold's prompt and after-tool hooks (`Hooks`).

The code lives in the submodules; this package re-exports every name the old single module had,
so `ai_apps.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `files` (write helpers), `rules` (rules-file block and hooks), `json_targets`,
`codex_hermes`, `claude_code`, `other_apps` (the connectors), `registry` (the app list),
`connect` (rows, plan, apply), `undo`, and `old_names` (the Cortex migration).
"""

import os  # noqa: F401
import subprocess  # noqa: F401
import sys  # noqa: F401
from datetime import datetime  # noqa: F401  (tests read ai_apps.datetime, .os, .sys, .subprocess)

from keepfold import pkgforward

from . import (
    claude_code,
    codex_hermes,
    connect,
    files,
    json_targets,
    old_names,
    other_apps,
    registry,
    rules,
    undo,
)

# Dependency order: each module imports only the ones before it.
_MODULES = (
    files,
    rules,
    json_targets,
    codex_hermes,
    claude_code,
    other_apps,
    registry,
    undo,
    connect,
    old_names,
)
pkgforward.install(__name__, _MODULES)
