"""The business filter the core's read gate asks for every store of a marked vault: registered as
the `keepfold.business`/`filter` entry point, so `seams.filter()` loads it.

`allows(root, mode, caller)` decides from the Caller's View alone, with no I/O: a vault root is
allowed only if it is the caller's personal space, or `spaces/<sid>` beside it with `sid` in the
View's `read` (or `write`, to write). Anything else denies: no caller, an object that is not a
Caller, an unknown root (the team root, server/, another user's space), an unknown mode.

`SYSTEM` is the maintenance caller (space creation, snapshot jobs, exports after their role
check, the cascade). It passes every check, so it may only be used where the allowlist in
ee/keepfold_business/tests/test_threats_isolation.py::test_t11_system_caller_allowlist
permits; that test scans every module."""

from __future__ import annotations

from pathlib import Path

from keepfold import seams
from keepfold_business.policy import Caller

__all__ = ["SYSTEM", "Caller", "Filter"]


class _System:
    """The type of `SYSTEM`; it has no state and no other instance."""

    def __repr__(self) -> str:
        return "SYSTEM"


SYSTEM = _System()


def _spaces(v, mode: str) -> tuple[frozenset[str], frozenset[Path]]:
    """The space ids the View may use for `mode` and their roots (`spaces/<sid>` beside the
    View's `users/`), made once per View: the core asks per page row, and a Path built per ask
    was a quarter of a find. A View never changes (frozen; a new grant is a new View), so the
    answer is kept on it, outside its fields."""
    cache = v.__dict__.setdefault("_gate", {})
    if (got := cache.get(mode)) is None:
        names = v.read if mode == "read" else v.write
        base = v.personal.parent.parent / "spaces"
        got = cache[mode] = (names, frozenset(base / sid for sid in names))
    return got


class Filter:
    """The read gate's filter: which vault roots a caller may open."""

    api = seams.API

    def allows(self, root: Path, mode: str, caller: object | None) -> bool:
        """May `caller` open the vault at `root` for `mode` ("read" or "write")?"""
        if caller is SYSTEM:
            return True
        if not isinstance(caller, Caller) or mode not in ("read", "write"):
            return False
        v = caller.view
        if not isinstance(root, Path):
            root = Path(root)  # the core passes the resolved vault root, as View.personal is
        if root == v.personal:
            return True
        names, roots = _spaces(v, mode)
        return root.name in names and root in roots  # `root` is `spaces/<sid>` for a sid it has
