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
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .claude_code import CHECKOUT, REPO, ClaudeCode, marketplace  # noqa: F401
    from .codex_hermes import (  # noqa: F401
        _TABLE,
        Codex,
        CodexToml,
        Hermes,
        HermesYaml,
        _server_table,
        _TextFileTarget,
        _toml_value,
        _yaml,
        codex_text,
        hermes_home,
        hermes_text,
    )
    from .connect import apply_all, describe, plan_all  # noqa: F401
    from .files import (  # noqa: F401
        _BLOCK,
        END,
        NAME,
        START,
        _env,
        _has,
        _path_key,
        _read,
        _row,
        _run,
        _servers,
        _which,
        backup,
        block_text,
        edit_json,
        json_text,
        load_json,
        write,
    )
    from .json_targets import (  # noqa: F401
        PASTE_CODE,
        PASTE_COPILOT,
        PASTE_CURSOR,
        PASTE_DESKTOP,
        ClaudeDesktop,
        Gemini,
        JsonTarget,
        RuleJson,
        Windsurf,
        _devin_dir,
    )
    from .old_names import (  # noqa: F401
        _OLD_BLOCK,
        _OLD_CMD,
        _OLD_WORD,
        OLD_END,
        OLD_HOOK,
        OLD_KEY,
        OLD_MARKET,
        OLD_PLUGIN,
        OLD_RULES,
        OLD_START,
        _guarded,
        _mcp_files,
        _mig_block,
        _mig_codex,
        _mig_hooks,
        _mig_json,
        _mig_old_rule,
        _mig_plugin,
        _migrate_app,
        _mrow,
        _old_args,
        _old_base,
        _old_ours,
        _swap_old_block,
        migrate_old_entries,
    )
    from .other_apps import (  # noqa: F401
        CLINE_ID,
        PRIVATE,
        ROO_ID,
        ZED_NOTE,
        Antigravity,
        CommentedJson,
        LMStudio,
        OpenClaw,
        OpenCode,
        Zed,
        _base,
        _vscode_user,
        _zed_dir,
        private_mcp,
    )
    from .registry import (  # noqa: F401
        CURSOR_HEAD,
        CURSOR_RULE,
        SKILL_HOLDERS,
        VSCODE_HEAD,
        VSCODE_RULE,
        by_id,
        refresh_rules,
        skill_clients,
        targets,
    )
    from .rules import (  # noqa: F401
        _OURS,
        Hooks,
        Override,
        Rules,
        _hook_re,
        _ours,
        _prime,
        _vault_of,
        hook_change,
        hook_command,
        rule_block,
    )
    from .undo import (  # noqa: F401
        _STAMP,
        _app_files,
        _backups,
        _changed_since,
        _newest_backup,
        _undo_blocked,
        first_backup_since,
        undo_files,
        undo_last,
    )

pkgforward.install(__name__, _MODULES)
