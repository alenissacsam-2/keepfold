"""Environment checks for `keepfold doctor`: each returns (status, name, detail, fix).

The checks live in the submodules, one per concern: `acl` (who can open the vault folder),
`system` (Python, sync folders, clock, disk encryption, search model, GPU), `backups`,
`git_checks`, `vault_checks` (what the vault holds), `index_checks` (the search index and fold
checkpoints), `apps` (the AI apps and Claude clients) and `skills` (stale skill copies).
This package re-exports every name the old single module had, so `doctor.X` keeps working for
callers and for tests that patch it (see `keepfold.pkgforward`).
"""

import os  # noqa: F401  (tests patch doctor.os.getuid)

from keepfold import pkgforward

from . import acl, apps, backups, git_checks, index_checks, skills, system, vault_checks

# Dependency order: each module imports only the ones before it.
_MODULES = (acl, system, backups, git_checks, vault_checks, index_checks, apps, skills)
pkgforward.install(__name__, _MODULES)
