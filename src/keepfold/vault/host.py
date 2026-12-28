"""What each Vault mixin may assume `self` is, for the type checker only.

`Vault` is five mixins plus the state and the path helpers in `handle.py`. `VaultHost` declares
what the mixins take from `Vault` itself (`root`, the lock fields, `KIND_DIRS`, `path_for`, ...),
and the other names type a mixin as the ones it calls: write -> txn -> lock and pending. A call
the other way (lock -> txn's `_recover`, txn -> write's `_remove`) is declared on `_VaultState`.
At run time every name here is `object`: bases and attributes do not change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import threading
    from pathlib import Path

    from .lockfile import LockMixin
    from .pending import PendingMixin
    from .txn import TxnMixin

    class _VaultState:
        """The members of `Vault` (handle.py) that its mixins use."""

        KIND_DIRS: dict[str, str]
        root: Path
        _tlock: threading.RLock
        _depth: int
        _jobs: set[tuple[str, int]]

        @classmethod
        def dirs(cls, kind: str) -> tuple[str, ...]: ...
        def path_for(self, kind: str, id: str) -> Path: ...
        def _contained(self, path: Path, *, listed: bool = False) -> Path: ...
        def _track(self, path: Path) -> None: ...
        def cache_folder(self) -> Path: ...
        def state_folder(self) -> Path | None: ...
        def _recover(self) -> None: ...  # TxnMixin, called by `lock`
        def _remove(self, path: Path) -> bool: ...  # WriteMixin, called by Txn's rollback

    class _LockAndPending(PendingMixin, LockMixin):
        """Txn uses both."""

    VaultHost = _VaultState
    TxnHost = _LockAndPending
    WriteHost = TxnMixin
else:
    VaultHost = TxnHost = WriteHost = object

__all__ = ["TxnHost", "VaultHost", "WriteHost"]
