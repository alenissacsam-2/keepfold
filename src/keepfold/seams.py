"""The read gate for Keepfold Business vaults (MIT; TEAM-SERVER-DESIGN §7.2 part 1).

A vault holding MARKER belongs to a team. Every store a read path ends in (Vault, EventLog,
Catalog, Index, semantic), the entries of backup and forget, and the readers that serve text
cached under .keepfold/ (chat.load, xray.rows, recall_log.rows, delta._books) ask `check` or
`allowed` each time they are used, not when they are opened. An unmarked vault costs one
dictionary lookup.
A marked vault asks the filter the business package registers through the entry point
GROUP/"filter"; with no filter, a filter that fails to load, a filter of another API, or one
that raises, everything is denied. The core never imports the business package.

`release` is the owner's way back to a plain vault (§7.4), with no package or key needed."""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from importlib.metadata import entry_points
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

API = 1  # the business package refuses to load against another
GROUP = "keepfold.business"
MARKER = ".keepfold/business.json"
RESTAT_S = 5.0  # how long a vault's marked or unmarked state is trusted before a new stat
DENIED = (
    "This vault belongs to a Keepfold Business team and is not open to this caller. "
    "Open it through the team server, or run `keepfold vault release <path>` to make it "
    "a plain vault again."
)

_MARKED: dict[Path, tuple[float, bool]] = {}  # vault root -> (monotonic restat time, marked)
_CALLER: ContextVar[object | None] = ContextVar("keepfold_caller", default=None)


class Filter(Protocol):
    api: int

    def allows(self, root: Path, mode: str, caller: object | None) -> bool: ...


def business_mode(root: Path) -> bool:
    """Whether `root` holds MARKER, from a per-root cache restatted every RESTAT_S. A stat that
    fails for any reason but a missing file counts as marked (fail closed)."""
    hit = _MARKED.get(root)
    now = time.monotonic()
    if hit is None or now >= hit[0]:
        try:
            os.stat(Path(root) / MARKER)
            marked = True
        except FileNotFoundError, NotADirectoryError:
            marked = False
        except OSError, ValueError:
            marked = True
        hit = _MARKED[root] = (now + RESTAT_S, marked)
    return hit[1]


def allowed(root: Path, mode: str) -> bool:
    """`mode` ("read" or "write") on the vault at `root` for the current caller: always True
    unmarked; marked, only what the registered filter allows. Searches return [] on False."""
    if not business_mode(root):
        return True
    f = filter()
    if f is None:
        return False
    try:
        return f.allows(root, mode, _CALLER.get()) is True
    except Exception as e:  # noqa: BLE001  (a broken filter denies; its type only, no text)
        log.warning("the business filter failed: %s", type(e).__name__)
        return False


def check(root: Path, mode: str) -> None:
    """`allowed`, raising VaultError("not_allowed") when denied."""
    if not allowed(root, mode):
        from keepfold.vault import VaultError  # lazy: keepfold.vault imports this module

        raise VaultError("not_allowed", DENIED)


@contextmanager
def acting_as(caller: object) -> Iterator[None]:
    """Run the block as `caller`, which the filter gets; the core never looks inside it."""
    token = _CALLER.set(caller)
    try:
        yield
    finally:
        _CALLER.reset(token)


def caller() -> object | None:
    return _CALLER.get()


@functools.cache
def filter() -> Filter | None:  # noqa: A001  (the design's name)
    """The business package's filter, loaded once, on the first marked vault: None (deny) with
    no package, more than one, a load error or another API version."""
    eps = entry_points(group=GROUP, name="filter")
    if len(eps) != 1:
        if eps:
            log.warning("%d business filters are registered; denying business vaults", len(eps))
        return None
    try:
        f = next(iter(eps)).load()()
    except Exception as e:  # noqa: BLE001  (any failure denies)
        log.warning("the business filter did not load: %s", type(e).__name__)
        return None
    if getattr(f, "api", None) != API:
        log.warning(
            "the business filter's API is %r, not %d; denying business vaults",
            getattr(f, "api", None),
            API,
        )
        return None
    return f


def plugins(group: str) -> list[tuple[str, object]]:
    """(name, loaded object) of each entry point in `group` (keepfold.cli: the business CLI);
    one that fails to load is left out with a warning."""
    out = []
    for ep in entry_points(group=group):
        try:
            out.append((ep.name, ep.load()))
        except Exception as e:  # noqa: BLE001
            log.warning("plugin %s did not load: %s", ep.name, type(e).__name__)
    return out


def mark(root: Path, data: dict) -> None:
    """Write MARKER (the business package does, when it creates a vault); every store of the
    vault is gated from now on, in this process at once."""
    from keepfold.vault import Vault

    v = Vault(root)
    v.write_text(v.root / MARKER, json.dumps(data, ensure_ascii=False))
    _MARKED[v.root] = (time.monotonic() + RESTAT_S, True)


def release(root: Path) -> bool:
    """Remove MARKER: the vault becomes a plain one that the core opens normally (other processes
    see it within RESTAT_S). False when it had none. No filter is asked: whoever can reach the
    folder could delete the file anyway."""
    from keepfold.vault import Vault

    v = Vault(root)
    gone = v._remove(v.root / MARKER)
    _MARKED.pop(v.root, None)
    return gone
