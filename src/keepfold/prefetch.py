"""The brain's prefetch and its result cache.

The AI app's first MCP call after a hook prime is known in advance. `prime_hook.NEXT` tells it to
call `keepfold_prime(prompt=<the message>, related_only=true)`, and `prime_hook.NUDGE` (the hook
missed its budget) to call `keepfold_prime(prompt=<the message>)`; the brain just answered the
hook, so it has that prompt. After the hook's answer is sent, `schedule` runs the selection that
call would run (`Keepfold._prime_select`, the expensive part of `keepfold_prime`) on a thread of
its own, and the MCP call then finds it in `CACHE`. Nothing else is predictable: `keepfold_context`
and `keepfold_recall` take a topic or query the model words itself, so they are neither prefetched
nor cached.

What is cached is the selection's pure result `(parts, xr, hits, visits seen)`, never the tool's
output: everything `keepfold_prime` does around it (the chat log, tags, the X-ray row, the next
line, the session's exposure) runs on every call, hit or miss, and a page served as outside text
exposes the session on a hit as on a miss (`Keepfold._prime_picked`). A result that holds a handoff
note or the morning letter is never stored: serving the first takes the note and the second is
served once a day (the X-ray row of the call that served it says so), which a hit must not repeat.

Valid means nothing the selection reads has changed. `key` holds every input of the caller's
context and `marker` every store it reads; both are listed below with their reason. Only brain
cores have a cache (`build_server` with a `call_lock`): the CLI, the app and in-process servers
read as before."""

from __future__ import annotations

import copy
import json
import os
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from keepfold import cachedir, localstate

WRITES = ".keepfold/writes"  # 8 random bytes `Vault._track` replaces at every page write

MAX_ENTRIES = 64
TTL_S = 600.0
LOCK_WAIT_S = 0.5  # a prefetch gives up rather than queue behind a tool call longer than this
BUILD_WAIT_S = 5.0  # ... or behind its own core's index build
SETTLE_S = 0.05  # the hook's answer is on the wire first; the prefetch starts after
CORES_MAX = 2  # prefetch cores kept (each has its own Index)


class Cache:
    """A small LRU with a TTL. An entry is served only with the `marker` it was stored under.
    Values are copied in and out, so a caller cannot change what the next one gets."""

    def __init__(
        self,
        max_entries: int = MAX_ENTRIES,
        ttl: float = TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max, self.ttl, self.clock = max_entries, ttl, clock
        self._d: OrderedDict[tuple, tuple[tuple, float, object]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple, marker: tuple):
        with self._lock:
            hit = self._d.get(key)
            if hit is None:
                return None
            if hit[0] != marker or self.clock() >= hit[1]:
                del self._d[key]
                return None
            self._d.move_to_end(key)
            value = hit[2]
        return copy.deepcopy(value)

    def put(self, key: tuple, marker: tuple, value) -> None:
        value = copy.deepcopy(value)
        with self._lock:
            self._d[key] = (marker, self.clock() + self.ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.max:
                self._d.popitem(last=False)

    def clear(self, root: Path | str | None = None) -> None:
        """Drop every entry (of the vault `root`; key[1] is its path)."""
        with self._lock:
            for k in [k for k in self._d if root is None or k[1] == str(root)]:
                del self._d[k]

    def __len__(self) -> int:
        return len(self._d)


CACHE = Cache()


def clear(root: Path | str | None = None) -> None:
    """A forget (keepfold.forget) calls this, synchronously, before its sweep and after it."""
    CACHE.clear(root)
    with _CORES_LOCK:
        for k in [k for k in _CORES if root is None or k[0] == str(root)]:
            del _CORES[k]


def key(core, name: str, args: tuple) -> tuple:
    """Everything about the caller that can change the result, then the tool and its arguments.
    A reason for each: the vault; the role, `excluded` and `private` (what the server may see);
    the client name, over MCP or not, and app clicks (the profile's scopes, the handoff's
    audience, intentions' app cue, the cross-app lines); `home_reads`; the preamble's env
    (ENV_ALLOW names a connection brings: `brain_mcp.getenv`) and every KEEPFOLD_* variable of
    the brain (flags read at call time); business mode (the read seams); the local day
    (date-keyed blocks); the pages this session touched (the topic hub is left out when this
    session logged it)."""
    from keepfold import brain_mcp, seams
    from keepfold.events import local_day

    pre = brain_mcp.CONTEXT.get()
    env = tuple(sorted(pre.env.items())) if pre is not None else ()
    flags = tuple(sorted((k, v) for k, v in os.environ.items() if k.startswith("KEEPFOLD_")))
    return (
        name,
        str(core.vault.root),
        core.role,
        core.excluded,
        core.private,
        core.sessions.client,
        core.over_mcp,
        core.app_clicks,
        core.home_reads,
        env,
        flags,
        seams.business_mode(core.vault.root),
        local_day(core._now()),
        tuple(sorted(core.touched)),
        args,
    )


def _stat(path: Path) -> tuple:
    try:
        st = os.stat(path)
    except OSError:
        return ()
    return st.st_ino, st.st_size, st.st_mtime_ns


def _written(root: Path) -> bytes:
    """`Vault._bump`'s token: it changes at every page or event write of any process (the CLI,
    the app, another server), whether or not the store has seen it yet."""
    try:
        with open(cachedir.at(root, WRITES), "rb") as f:
            return f.read(8)
    except OSError:
        return b""


def _vectors(root: Path) -> tuple:
    """The vector stores' files under .keepfold (`vectors*.db`, their -wal, the maps' folder), by
    name with (mtime, size): a save by any process changes one. Stats the listing, so it never
    opens a store or reads the config, as `semantic.stamp` does."""
    try:
        with os.scandir(cachedir.at(root, ".keepfold/vectors.db").parent) as it:
            return tuple(
                sorted(
                    (e.name, st.st_mtime_ns, st.st_size)
                    for e in it
                    if e.name.startswith("vectors")
                    for st in (e.stat(),)
                )
            )
    except OSError:
        return ()


def marker(core) -> tuple:
    """What the selection reads, as of now; an entry is valid while it is equal. Call it after
    `core._refresh_index()` (which takes in this process's own writes and a due scan).
    - the write token (`Vault._bump`): a page or an event written through keepfold.vault by any
      process, the moment it is written;
    - the index: its store's id and generation, which moves for a page any process added,
      changed or dropped once the store has it (a writer's exit syncs it, `Index.gen` polls it);
    - the event log: its View's token and chained digest (an append, a rewrite, a forget's
      ledger), read from the event files, so another process's events show;
    - the files the folds read that are neither: `prime.stats` (me/ pages, X-ray settings, the
      guard baseline), the profiles, the catalog, the browse store and its WAL (the Visits
      block), ~/.keepfold/config.yaml (flags, privacy), the models folder (a download changes
      the preset `semantic.active` picks) and the vector stores' files (a filling store changes
      what a search finds).
    - the toolkit snapshot (`.keepfold/toolkit.json`), which the toolkit block reads.
    - the handoff folder (a note left since is served, not kept from).
    shortcut: a hit does not scan the page files, which at 10k pages cost 0.1 to 1 s a call
    (`RESCAN_S`); a page an outside editor (Obsidian, a sync) changed since the entry was made
    shows at the next call that scans, as on a big vault. Upgrade: a watcher for the vault.
    The prefetch and a miss scan as they always did."""
    from keepfold import catalog, prime, profiles, semantic, taint
    from keepfold.browse import store
    from keepfold.toolkit import store as toolkit

    idx, v = core.index, core.vault
    idx.gen  # noqa: B018  (polls the store for other processes' commits)
    s, view = idx._store, core.log.view()
    return (
        id(s),
        s.gen,
        _written(v.root),
        view.token,
        view.digest(),
        prime.stats(v),
        _stat(v.root / profiles.PATH),
        _stat(v.root / catalog.CATALOG),
        _stat(v.root / toolkit.PATH),  # the skills and MCP servers the toolkit block lists
        _stat(v.root / prime.HANDOFF_DIR),
        _stat(localstate.at(v.root, store.PATH)),
        _stat(localstate.at(v.root, f"{store.PATH}-wal")),
        _stat(taint._config_path()),
        _stat(semantic.models_dir()),
        _vectors(v.root),
    )


# -- the prefetch -----------------------------------------------------------------------------

_BUSY = threading.Lock()  # one prefetch at a time; one that finds it taken is dropped
_CORES: dict[tuple[str, str], object] = {}  # (vault, client) -> a core that only computes
_CORES_LOCK = threading.Lock()  # the prefetch thread builds one, a forget (any thread) drops them


def plan(req: dict, got: dict) -> tuple[str, str, bool] | None:
    """(the MCP client's name, the prompt, related_only) of the call the hook's answer `got` to
    its request `req` tells the AI to make; None when it tells it none (no answer, an excluded
    folder, a later prompt, //off, a prompt the app wrote)."""
    from keepfold import prime_hook, tags

    if not (
        isinstance(got, dict)
        and got.get("ok") is True
        and isinstance(got.get("out"), str)
        and got["out"]
    ):
        return None
    ctx = json.loads(got["out"])["hookSpecificOutput"]["additionalContext"]
    prompt = json.loads(req["raw"]).get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or tags.off(prompt):
        return None
    if prime_hook.NEXT in ctx or prime_hook.NEXT_FIVE in ctx:
        related = True
    elif prime_hook.NUDGE in ctx:
        related = False
    else:
        return None
    return prime_hook.CLIENTS[req["client"]][0], prompt, related


def schedule(root: Path, req: dict, got: dict) -> None:
    """After the hook's answer is sent: start the prefetch of the call it asked for. Never
    raises and never waits."""
    try:
        if "keepfold.mcp_server" not in sys.modules:  # no MCP client yet: nothing to import for
            return
        picked = plan(req, got)
        if picked is None or not _BUSY.acquire(blocking=False):
            return
        try:
            threading.Thread(
                target=_run, args=(Path(root), *picked), daemon=True, name="keepfold-prefetch"
            ).start()
        except BaseException:
            _BUSY.release()
            raise
    except Exception as e:  # noqa: BLE001  (the hook's answer is already sent)
        _warn(e)


def _warn(e: BaseException) -> None:
    import logging

    logging.getLogger("keepfold.brain").warning("prefetch skipped (%s)", type(e).__name__)


def _core(root: Path, client: str):
    """A core built as a brain connection's is for an owner client named `client`: it only
    computes, so it has no session, writes no log and answers no one. Its cache is `CACHE`."""
    from keepfold import brain_mcp
    from keepfold.tools.keepfold import Keepfold
    from keepfold.vault import Vault

    k = (str(root), client)
    with _CORES_LOCK:
        core = _CORES.get(k)
    if core is None:
        core = Keepfold(Vault(root), "owner", build=None)
        core.over_mcp, core.sessions.client, core.cache = True, client, CACHE
        core._lock = brain_mcp.CALL_LOCK
        with _CORES_LOCK:
            if len(_CORES) >= CORES_MAX:
                _CORES.clear()
            _CORES[k] = core
    return core


def _run(root: Path, client: str, prompt: str, related_only: bool) -> None:
    from keepfold import brain_mcp
    from keepfold.catalog import Catalog
    from keepfold.prime import PRIME_PROMPT

    try:
        time.sleep(SETTLE_S)
        core = _core(root, client)
        core.start_index()
        if not core._ready.wait(BUILD_WAIT_S):  # built outside the lock, like a connection's
            return
        if not brain_mcp.CALL_LOCK.acquire(timeout=LOCK_WAIT_S):  # one call at a time
            return
        try:
            core.catalog = Catalog.load(core.vault)  # as Keepfold._call does
            for _ in range(2):  # a first pass can move the vector store: the second settles it
                core._prime_picked(prompt[:PRIME_PROMPT], related_only, take=False)
                if core._prime_stored:
                    break
        finally:
            brain_mcp.CALL_LOCK.release()
    except Exception as e:  # noqa: BLE001  (a prefetch is a hint: never an error)
        _warn(e)
    finally:
        _BUSY.release()
