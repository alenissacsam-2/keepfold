"""The new-vault templates now live in `keepfold.vault_scaffold` (the core reads them too, and the
core never imports `keepfold.cli`); this module keeps the old import path for the CLI."""

from keepfold.vault_scaffold import *  # noqa: F403
