"""What each IndexStore mixin may assume `self` is, for the type checker only.

`IndexStore` is eleven mixins side by side, and they call each other. Where the calls run in
one direction, a mixin is typed as the ones it calls (writes, prepare and mentions on
connection; folds, reads, maintenance and hidden on writes; scanner and sync on those). A few
calls still run the other way (connection to writes' `_tx`, scanner to sync's `sync`); those
are not declared. At run time every name here is `object`: bases and attributes do not change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .connection import _ConnectionMixin
    from .folds import _FoldsMixin
    from .hidden import _HiddenMixin
    from .maintenance import _MaintenanceMixin
    from .parallel import _ParallelMixin
    from .prepare import _PrepareMixin
    from .reads import _ReadsMixin
    from .scanner import _ScannerMixin
    from .writes import _WritesMixin

    class _WritesAndPrepare(_WritesMixin, _PrepareMixin):
        """Hidden uses both."""

    class _FoldsReadsMaintenance(_FoldsMixin, _ReadsMixin, _MaintenanceMixin):
        """Scanner uses all three."""

    class _HiddenParallelScanner(_HiddenMixin, _ParallelMixin, _ScannerMixin):
        """Sync uses all three."""

    ConnectionHost = _ConnectionMixin
    WritesHost = _WritesMixin
    PrepareHost = _PrepareMixin
    HiddenHost = _WritesAndPrepare
    ScannerHost = _FoldsReadsMaintenance
    SyncHost = _HiddenParallelScanner
else:
    ConnectionHost = WritesHost = PrepareHost = HiddenHost = ScannerHost = SyncHost = object

__all__ = [
    "ConnectionHost",
    "HiddenHost",
    "PrepareHost",
    "ScannerHost",
    "SyncHost",
    "WritesHost",
]
