"""Read-only checks behind the app's sections, and thin adapters to `keepfold.localllm` and the
browse code (both still growing: every call is guarded, so a missing function shows as "not
available yet"). Nothing here writes, and nothing from browsing leaves as text: only counts,
states, dates and the owner's own settings (`facts.safe` filters the browse answers).

The code lives in the submodules below. Callers and tests keep using `keepfold.app.status.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.app.status` reaches the code that reads it.
"""

from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .board import (  # noqa: F401
        ON_TIME,
        SEARCH_NAMES,
        TEMP_VAULT,
        archive_row,
        backup_row,
        disk_row,
        disk_warning,
        git_row,
        moved_row,
        night_gap_row,
        pass_rows,
        prompt_row,
        rows,
        safe_row,
        sync_rows,
    )
    from .browsing import browse, browse_settings, browse_state, history, last_import  # noqa: F401
    from .bug_report import _REDACT, redact, report  # noqa: F401
    from .cache import KEEP_S, Checking, _kept, _kept_lock, _refresh, forget, kept, peeking  # noqa: F401
    from .capture_health import (  # noqa: F401
        ARCHIVE_STALE_S,
        _count,
        _count_texts,
        _last_archive_ok,
        _learned_and_retired,
        _ledger_counts,
        _served_this_week,
        capture_row,
    )
    from .facts import (  # noqa: F401
        _DATE,
        config,
        embedding,
        imports,
        indexed,
        notes,
        pages_by_kind,
        safe,
        vault,
        when,
    )
    from .integration_rows import claude_code_row, history_row, keepfold_version, llm_row  # noqa: F401
    from .local_model import _lms_state, llm, llm_settings, lms_models, lms_path, ollama_models  # noqa: F401
    from .login import (  # noqa: F401
        LOGIN_ID,
        LOGIN_TASK,
        RUN_KEY,
        _no_test_copy,
        _systemd,
        login_command,
        login_commands,
        login_file,
        login_is_for,
        login_shown,
        login_task,
        login_text,
        receiver_exe,
        render_login,
        run_delete,
        run_get,
        run_set,
        test_copy,
    )
    from .row_parts import _go, make_row  # noqa: F401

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
