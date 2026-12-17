"""Session lifecycle and the vault's git history: implicit sessions, modes, idle close, the end
pipeline and the commits.

Pure Python; the MCP server and the CLI drive it. Closing runs the end pipeline: `close`
event, tool props of touched concepts, then (unless the session is quiet) journal line, session
note, Today.md and log.md line, then the session's git commit. No close rebuilds a whole-vault
view: `keepfold dashboard` rewrites index.md, and the app's live home is the dashboard.
Every vault write goes through `keepfold.vault`; git is run only through `_run_git`, with no
hooks.

The code lives in the submodules; this package re-exports every name the old single module had, so
`session.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `session_model` (the session record, modes and limits), `git_run` (finding and running git),
`ownership` (which files a session wrote, and the lease file), `commits` (the vault's commits),
`notes` (the session note, journal line, Today.md and log.md line), `ending` (the end pipeline),
`manager` (`SessionManager`), `upkeep` (the hourly tidy) and `orphans` (closing sessions nobody
closed).
"""

import shutil  # noqa: F401  (tests read session.shutil, .subprocess, .time)
import subprocess  # noqa: F401
import time  # noqa: F401
from pathlib import Path  # noqa: F401  (tests read session.Path)

from keepfold import pkgforward
from keepfold._proc import NO_WINDOW  # noqa: F401
from keepfold.taint import MARKER as TAINT_MARKER  # noqa: F401

from . import (
    commits,
    ending,
    git_run,
    manager,
    notes,
    orphans,
    ownership,
    session_model,
    upkeep,
)

# Lowest layer first. A module reads its siblings by module name, at call time.
_SUBMODULES = (
    session_model,
    git_run,
    ownership,
    commits,
    notes,
    ending,
    manager,
    upkeep,
    orphans,
)
pkgforward.install(__name__, _SUBMODULES, live={"_clt_found": git_run})
