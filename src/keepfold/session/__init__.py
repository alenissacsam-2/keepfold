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
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .commits import (  # noqa: F401
        SCAN_MAX_BYTES,
        _commit,
        _commit_paths,
        _commit_session,
        _find_commit,
        _rel,
        _snapshot_changes,
        _stat,
        _status_paths,
        _unchanged,
        _withhold_secrets,
        git_busy,
        secret_pattern,
        unmerged_paths,
    )
    from .ending import (  # noqa: F401
        _close_once,
        _concept_rows,
        _end,
        _end_result,
        _is_quiet,
        _private_ids,
        _set_props,
        _title,
        _without_private,
    )
    from .git_run import (  # noqa: F401
        GIT_TIMEOUT_S,
        _clt_found,
        _clt_ok,
        _git,
        _gitz,
        _registry_path,
        _run_git,
        extra_path,
        git_choice,
        git_exe,
        log,
        no_hooks,
    )
    from .manager import SessionManager  # noqa: F401
    from .notes import AUTO_JOURNAL, SESSION_LINE, _minutes, _record, _session_md, _state_word  # noqa: F401
    from .orphans import _open_pid, _Orphan, _orphans, _pid_alive, _rebuild, sweep  # noqa: F401
    from .ownership import _DAY_RE, LEASES, _owned, _write_leases, exposed_pages, lease, leases  # noqa: F401
    from .session_model import (  # noqa: F401
        _ALL,
        _READ_ONLY,
        ALLOWED,
        COUNT_KINDS,
        EVENT_BUDGET,
        IDLE_CLOSE,
        LEDGER_LOG_KINDS,
        LIVE_CLOSE,
        PATCH_BUDGET,
        READS,
        RESUME_AFTER,
        SUMMARY_MAX,
        WRITES,
        Session,
        _closed_in,
        _is_session_id,
        _no_session,
        _utc,
    )
    from .upkeep import (  # noqa: F401
        INDEX_LOCK_AGE_S,
        TMP_EVERY_S,
        _git_running,
        _process_names,
        _swept_tmp,
        clear_index_lock,
        housekeeping,
    )

pkgforward.install(__name__, _SUBMODULES, live={"_clt_found": git_run})
