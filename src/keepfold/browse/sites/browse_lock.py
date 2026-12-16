"""The browse-wide lock: an import, a deepen pass and a forget each load the stores and save
them, so one running across another would bring back what the other took out. `busy` takes it
(`Vault.job_lock`), `held` runs a function under it."""

from __future__ import annotations

import functools

from keepfold.vault import Vault

__all__ = ["BUSY", "LOCK", "WAIT_S", "busy", "held"]


# one browse-wide lock: an import, a deepen pass and a forget each load the stores and save
# them, so one running across another would bring back what the other took out
LOCK = ".keepfold/browse/lock"


BUSY = "Browsing is being processed; try again in a minute."


WAIT_S = 60.0  # an import or deepen pass waits this long for another to finish


def busy(vault: Vault, wait: float | None = None):
    """The browse-wide lock (`Vault.job_lock`); VaultError("busy", BUSY) after `wait`."""
    return vault.job_lock(LOCK, WAIT_S if wait is None else wait, BUSY)


def held(fn):
    """Run `fn(vault, ...)` under the browse-wide lock."""

    @functools.wraps(fn)
    def wrapper(vault: Vault, *a, **kw):
        with busy(vault):
            return fn(vault, *a, **kw)

    return wrapper
