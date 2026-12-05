"""The business filter the core's read gate asks for every store of a marked vault (design §3,
§7.2): registered as the `keepfold.business`/`filter` entry point, so `seams.filter()` loads it.

`allows(root, mode, caller)` decides from the Caller's View alone, with no I/O: a vault root is
allowed only if it is the caller's personal space, or `spaces/<sid>` beside it with `sid` in the
View's `read` (or `write`, to write). Anything else denies: no caller, an object that is not a
Caller, an unknown root (the team root, server/, another user's space), an unknown mode.

`SYSTEM` is the maintenance caller (space creation, snapshot jobs, exports after their role
check, the cascade). It passes every check, so it may only be used where the allowlist in
kbt/test_threats.py::test_t11_system_caller_allowlist permits; that test scans every module."""

from __future__ import annotations

from pathlib import Path

from keepfold import seams
from keepfold_business.policy import Caller

__all__ = ["SYSTEM", "Caller", "Filter"]


class _System:
    def __repr__(self) -> str:
        return "SYSTEM"


SYSTEM = _System()


class Filter:
    api = seams.API

    def allows(self, root: Path, mode: str, caller: object | None) -> bool:
        if caller is SYSTEM:
            return True
        if not isinstance(caller, Caller) or mode not in ("read", "write"):
            return False
        v = caller.view
        root = Path(root)  # the core passes the resolved vault root, as View.personal is
        if root == v.personal:
            return True
        return (root.parent == v.personal.parent.parent / "spaces"
                and root.name in (v.read if mode == "read" else v.write))
