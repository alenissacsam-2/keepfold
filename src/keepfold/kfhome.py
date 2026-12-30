"""The one place that says where Keepfold keeps its own files: `~/.keepfold`, or the folder in
KEEPFOLD_HOME when that is set (a sandbox, a second profile, a test). Every path under it goes
through `home()`; nothing builds `Path.home() / ".keepfold"` itself. Stdlib only: the hooks and
the brain proxy import it at start-up. A child process inherits the variable with the rest of
the environment, so a spawned brain, MCP server or app lands in the same folder."""

from __future__ import annotations

import os
from pathlib import Path

ENV = "KEEPFOLD_HOME"


def overridden() -> bool:
    """KEEPFOLD_HOME is set (a blank value counts as unset)."""
    return bool(os.environ.get(ENV, "").strip())


def home() -> Path:
    """The Keepfold home folder (not created)."""
    if overridden():
        return Path(os.path.abspath(os.path.expanduser(os.environ[ENV].strip())))
    return Path.home() / ".keepfold"
