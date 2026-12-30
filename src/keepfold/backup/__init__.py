"""Vault backup copies: one zip of the whole vault, .git included, and the durable
browse stores in .keepfold/browse (sites.json, state.json, browse.legacy's *.migrated backups,
inbox-archive/, any not-yet-imported inbox-*.jsonl the capture extension left before 0.3.2,
filtered like the archive), which hold browsing the browsers have already forgotten. The SQLite
stores (DBS: the browsing store, two vector stores (minutes to embed again) and each other search
model's copy of them, the night ledger and the chat import's state) are copied by SQLite's own
backup, a consistent snapshot, never the live file and its WAL. .git and .gitignore are copied
under the vault lock, which commits take too, so a ref never precedes its objects. Left out: old
backups, the old extension's pairing token (a leftover file), the local chat history
(.keepfold/browse/chat), lock files, the rebuilt dashboard, the search caches (index.db with its
WAL and quarantined copies, the old index snapshot file, .keepfold/vectors/: restore rebuilds them
from the pages; .keepfold/folds/, the fold checkpoints: a refold makes them), stray *.tmp files and
damaged stores
moved aside (`quarantine.found`: no use restored, and the chat import's holds raw chat turns,
private ones too). A zip holds private
browsing: keep it as private as the vault.

Zips go to `folder(root)`: ~/.keepfold/backups/<vault_id>, or `backup.folder` in config.yaml
(never inside the vault, which may be synced and which forget sweeps), named
keepfold-<time>-<reason>.zip; the newest KEEP[reason] zips of each reason are kept.

Once `keepfold backup setup` has run (`backup.recovery` in config.yaml), every backup is a
sealed age v1 file, keepfold-<time>-<reason>.zip.age (keepfold.seal, keepfold.backupkeys): the
zip streams straight into the encrypted file, so no plain zip ever touches the disk. Portable by
default (the recovery key plus a passphrase stanza open it anywhere); `backup.shreddable: true`
makes it open only through the keyring, so `shred_before` makes old ones unreadable. A sealed
zip also holds `.keepfold-sealed/redaction-keys` (this device's forget keys, so a restore on a new
device can apply the forget ledger); restore reads that member and never unpacks it, and a plain
zip that holds one is refused. A backup never falls back to plaintext once set up: a missing key
file stops it. SQLite snapshots go to ~/.keepfold/tmp/backup-snap-*.db, never beside the zip.

`private=False` (`keepfold backup --no-private`) also leaves out what Claude and cloud apps may
never see: private pages and pages under a private subject (`ask.private_pages`, the access
gate's LOCAL audience), the raw sources of private resources, browse/private/, the browse
store in .keepfold/browse (its visits mix private browsing in), the words (question, answers,
summary, payload) of every event about a private subject (`planning.public_events`: the events
stay, the levels fold over them), the chat import's state
(.keepfold/chat-import.sqlite: the raw turns of private chats too), and .git, whose history
holds every private page.

A backup also carries, as one small file (`.keepfold-extra/keepfold-settings.yaml`, sealed with
the rest), an allow-listed subset of config.yaml (`SETTINGS_KEYS`; `settings()` drops by key name
anything that looks like a key, token, secret, password or address, and never packs the vault
path or `backup.recovery`), and, only with `with_chats=True` (`keepfold backup --with-chats`), the
local chat history under `.keepfold-extra/chats/`. Restore never applies either on its own: the
`ask` callback of `restore` decides (the CLI prompts); the library default applies nothing.

`restore` unpacks a zip into a new or empty folder only, after checking every member, and gives
the restored vault a new vault_id (`restored_from` in its stamp names the old one).

The code lives in the submodules; this package re-exports every name the old single module had, so
`backup.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `paths` (the backup folder, file names, age and due checks, the names inside a zip),
`settings_carry` (the settings a zip carries), `ledger` (the forget ledger around a backup and a
restore), `sealed_files` (the age-sealed backups, keys and shredding), `planning` (what one backup
takes), `writing` (the zip written, plain or sealed, and the old ones pruned), `checks` (what
restore checks before it unpacks), `opening` (a plain or sealed file opened as a zip), `restoring`
(the restore itself) and `verifying` (restore into a temp folder and compare).
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward

from . import (
    checks,
    ledger,
    opening,
    paths,
    planning,
    restoring,
    sealed_files,
    settings_carry,
    verifying,
    writing,
)

# Lowest layer first. A module reads its siblings by module name, at call time.
_SUBMODULES = (
    paths,
    settings_carry,
    ledger,
    sealed_files,
    planning,
    writing,
    checks,
    opening,
    restoring,
    verifying,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .checks import (  # noqa: F401
        MAX_KEYS,
        MAX_MEMBER,
        MAX_TOTAL,
        RATIO,
        RATIO_FROM,
        _check,
        _check_members,
        _check_room,
        _require_empty,
        _zip_stamp,
    )
    from .ledger import (  # noqa: F401
        _append_ledger_rows,
        _check_ledger_keys,
        _mirror,
        _new_ledger_events,
        _relay,
        _restamp,
        log,
    )
    from .opening import _identities, _LazyKeyring, _open_zip  # noqa: F401
    from .paths import (  # noqa: F401
        CHAT_DIR,
        CHAT_FILE,
        CHAT_STATE,
        CHATS_PREFIX,
        EXTRA_DIR,
        ID_RE,
        KEYS_MEMBER,
        SEALED_DIR,
        SETTINGS_MEMBER,
        SNAP_MAX_AGE,
        SNAP_PREFIX,
        ZIP_RE,
        _backup_cfg,
        _refuse,
        _vault_id,
        age_days,
        auto_keep,
        base,
        due,
        encrypted,
        folder,
        folder_size,
        last,
        restored_folder,
        same_drive,
        stale,
        sweep_snapshots,
        tmp_dir,
        unsaved,
        zips,
    )
    from .planning import (  # noqa: F401
        DBS,
        OWN_TEXT,
        VECTOR_DBS,
        _check_space,
        _dbs,
        _exclusions,
        _git_files,
        _Plan,
        _plan,
        _size,
        _walk,
        private_files,
        private_words,
        public_events,
        without_words,
    )
    from .restoring import _chat_members, _drop_git_code, _extract, _unpack, _unpack_name, restore  # noqa: F401
    from .sealed_files import (  # noqa: F401
        _authentic,
        _escrow_clash,
        _kid,
        _lock,
        _own_folder,
        _put_identity,
        _recipients,
        _ring,
        _sealing,
        _shred,
        _shreddable,
        _stanzas,
        _write_sealed,
        kinds,
        shred_before,
    )
    from .settings_carry import (  # noqa: F401
        _DROP,
        _SECRETISH,
        DENY,
        MAX_SETTINGS,
        SETTINGS_KEYS,
        _clean,
        _flat,
        _read_settings,
        _settings_text,
        apply_settings,
        settings,
        settings_diff,
    )
    from .verifying import (  # noqa: F401
        _compare_kept,
        _compare_restored,
        _kept,
        _unrestamp,
        newer_line,
        record_verified,
        stamp_for,
        verify,
    )
    from .writing import (  # noqa: F401
        KEEP,
        _add,
        _add_chats,
        _add_db_snapshot,
        _fill,
        _prune,
        _write_plain,
        backup,
        backup_for_device,
        sqlite_ro_uri,
    )

pkgforward.install(__name__, _SUBMODULES)
