"""Environment checks for `keepfold doctor`: each returns (status, name, detail, fix).

The checks live in the submodules, one per concern: `acl` (who can open the vault folder),
`system` (Python, sync folders, clock, disk encryption, search model, GPU), `server` (linger and
the ssh PATH on a Linux server), `backups`,
`git_checks`, `vault_checks` (what the vault holds), `index_checks` (the search index and fold
checkpoints), `apps` (the AI apps and Claude clients) and `skills` (stale skill copies).
This package re-exports every name the old single module had, so `doctor.X` keeps working for
callers and for tests that patch it (see `keepfold.pkgforward`).
"""

import os  # noqa: F401  (tests patch doctor.os.getuid)
from typing import TYPE_CHECKING

from keepfold import pkgforward

from . import acl, apps, backups, git_checks, index_checks, server, skills, system, vault_checks

# Dependency order: each module imports only the ones before it.
_MODULES = (acl, system, server, backups, git_checks, vault_checks, index_checks, apps, skills)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .acl import (  # noqa: F401
        _ACE,
        _ADMINS,
        _SYSTEM,
        ACL_FIX,
        ACL_NAME,
        _acl_plan,
        _as_me,
        _my_sid,
        _others,
        _owner_only,
        _sddl,
        _system32,
        _volume,
        check_home_acl,
        check_secret_files,
        check_vault_acl,
        lock_down,
    )
    from .apps import (  # noqa: F401
        _base,
        _has_keepfold,
        _is_keepfold_server,
        _read_json,
        _when,
        check_ai_apps,
        check_clients,
        check_duplicate_servers,
        check_forget_by_chat,
        check_hidden_errors,
        check_mcp_tools,
        check_moved,
        check_old_connections,
        check_plugin_hooks,
        last_calls,
        plugin_enabled,
    )
    from .backups import _age_rows, _encryption_rows, check_backups, restore_test  # noqa: F401
    from .git_checks import (  # noqa: F401
        _ago,
        _history_warn,
        _old_repo,
        _remote_warn,
        check_browse_legacy,
        check_chat_archive_git,
        check_git,
        check_git_identity,
        check_git_state,
        check_private_browse_git,
    )
    from .index_checks import (  # noqa: F401
        STORE_FIX,
        _ann_status,
        _vector_leftovers,
        check_folds,
        check_index_store,
    )
    from .server import check_server  # noqa: F401
    from .skills import (  # noqa: F401
        CHAT_SKILL,
        CODE_SKILL,
        SKILL_ASSET,
        SKILL_STALE,
        _skill_hash,
        check_skill_use,
        check_skills,
        skill_copies,
        stale_skills,
    )
    from .system import (  # noqa: F401
        LOW_DISK,
        MODEL_READY,
        _newest_event,
        app_hint,
        app_place,
        check_business,
        check_clock,
        check_disk_space,
        check_fde,
        check_gpu,
        check_local_model,
        check_on_path,
        check_onedrive,
        check_python,
        check_search_model,
        connects,
        installer,
        is_business,
        search_model_ready,
    )
    from .vault_checks import (  # noqa: F401
        _IMPORT_HEAD,
        OTHER_SOURCE,
        SYNC_COPY_FIX,
        _quartiles,
        check_claims,
        check_contract_size,
        check_damaged_stores,
        check_exclude,
        check_file_guard,
        check_id_clashes,
        check_import_shapes,
        check_key_store,
        check_kill,
        check_layout,
        check_leftover_tmp,
        check_me_pages,
        check_night_gap,
        check_page_files,
        check_sync,
        check_sync_copies,
    )

pkgforward.install(__name__, _MODULES)
