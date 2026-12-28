"""Vault parsing and safe writes: lock, atomic replace, ID and path checks, secret scan.

This is the only package that touches vault files (CLAUDE.md). The code lives in the
submodules below. Callers and tests keep using `keepfold.vault.X`: reading X gives the owner
module's value, and setting or deleting X changes the owner module (`keepfold.pkgforward`), so a
patch on `keepfold.vault` reaches the code that reads the name.
"""

import logging
from typing import TYPE_CHECKING

from keepfold import pkgforward, vault_format  # noqa: F401
from keepfold.secret_rules import SECRET_RES  # noqa: F401  tests read vault.SECRET_RES

from . import (
    errors,
    frontmatter,
    handle,
    lockfile,
    note,
    paths,
    pending,
    reading,
    schema,
    secret_scan,
    txn,
    writing,
)

log = logging.getLogger(__name__)

_MODULES = (
    errors,
    schema,
    note,
    secret_scan,
    frontmatter,
    paths,
    reading,
    pending,
    txn,
    lockfile,
    writing,
    handle,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .errors import (  # noqa: F401
        MAX_EVENT_BYTES,
        MAX_PAGE_BYTES,
        VaultError,
        check_page_size,
        disk_full,
        invalid,
    )
    from .frontmatter import (  # noqa: F401
        _FLAT,
        _LOADER,
        OWN_PARSE_ERRORS,
        _dump_fm,
        _flat_fm,
        _load,
        _load_fm,
        _newline,
        _section,
        _split,
        _to_yaml,
        _yaml,
        parse_error,
    )
    from .handle import _CHANGES, Vault, _bump, logical, on_track, page_file, page_key, read_notes  # noqa: F401
    from .lockfile import (  # noqa: F401
        _BORN_TOL_S,
        _FIXED_START,
        _HELD,
        _SEQ,
        LOCK_STALE_S,
        LockMixin,
        _born,
        _etime_s,
        _holder_text,
        _pid_alive,
        _pid_started,
    )
    from .note import TRUTHY, Note, is_private, truthy  # noqa: F401
    from .paths import in_temp_folder, inside, plainly_inside, relative_in, sqlite_ro_uri, vault_dir  # noqa: F401
    from .pending import MARKER, Pending, PendingMixin  # noqa: F401
    from .reading import (  # noqa: F401
        _PARSED,
        _PARSED_MAX,
        _SEEDS_HELD,
        _TIMESTAMP_RE,
        ReadMixin,
        _remember,
        _store_lookup,
        _touch,
        warm,
    )
    from .schema import (  # noqa: F401
        CHAT_ARCHIVE,
        CHECKED_RE,
        CUED_KINDS,
        ENUMS,
        HEADING_RE,
        ID_RE,
        PRIVATE_BROWSE_DIR,
        ROOM_CHATS,
        SET_FIELD_WHITELIST,
        TOOL_PROPS,
        UNCHECKED_RE,
        check_day,
        check_minute,
        parse_minute,
    )
    from .secret_scan import scan_secrets, secret_pattern  # noqa: F401
    from .txn import TXN_DIR, TxnMixin, set_aside  # noqa: F401
    from .writing import WriteMixin  # noqa: F401

pkgforward.install(__name__, _MODULES)
