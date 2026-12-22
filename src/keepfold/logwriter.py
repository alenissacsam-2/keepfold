"""One background writer per process for the read tools' private logs (`.keepfold/xray.jsonl`,
`.keepfold/recall-log.jsonl`), so keepfold_find, keepfold_recall, keepfold_read and keepfold_prime
answer before their rows land (each write reads and rewrites a capped file: ~50 ms on a full one).

`put_call` queues a call instead of a line: keepfold.retrieval's event appends, which fsync
(10-40 ms) and so must not delay an answer; the writer runs it, in order, under the vault lock.
`put` queues a finished JSON line; the writer thread takes every queued row, in order, and
writes each vault's rows under one vault lock (keepfold.vault: lock, temp file, os.replace).
A row stays queued until its file is written. A write that fails for a passing reason (a busy
or upgrading vault, an OSError such as a file another program holds) logs the error type only,
never row text, and is tried again, backing off. One the vault refuses for good (a vault format
too new or unreadable: no write can land) or whose vault folder is gone drops its rows with a
warning, as the tools did before this writer. The queue holds at most MAX rows; a caller then
waits up to PUT_WAIT_S for room, and only then is its row dropped, with a warning.
`flush` waits until a vault's queued rows are written: xray.rows and recall_log.rows call it
first, so a reader in this process sees a row written just before (while that vault's writes
are failing a reader goes on at once rather than stall a tool; other vaults' rows still land).
`at_exit` waits for every row: atexit, keepfold.mcp_server.serve's exit path, and the cold
prime hook before its os._exit, with EXIT_S cut to 1 s there so a busy vault never holds a
prompt long. `rewrite` changes or drops a
vault's queued rows (keepfold.forget sweeps them); the writer takes each row as it is under the
vault lock, so it never writes a row `rewrite` replaced. Stdlib and keepfold.vault only, so
the prime hook stays light.
"""

from __future__ import annotations

import atexit
import contextvars
import logging
import threading
from collections.abc import Callable

from keepfold.vault import Vault, VaultError

log = logging.getLogger(__name__)

MAX = 5000  # rows queued or kept for a retry
PUT_WAIT_S = 5.0
FLUSH_S = 2.0  # how long a reader waits for queued rows
EXIT_S = 10.0  # how long process exit waits for queued rows; the cold prime hook sets less
RETRY_S = (0.2, 5.0)  # the wait after a failed write: the first, and the longest
PASSING = ("vault_locked", "vault_upgrading", "busy")  # VaultError codes a retry can get past

Trim = Callable[[list[str]], list[str]]
Row = tuple[Vault, str, str | Callable[[], None], Trim, contextvars.Context]
CALLS = ""  # the `rel` of a queued call
_cv = threading.Condition()
_rows: list[Row] = []  # (vault, file under root, line, trim, the caller's context), in order
_thread: threading.Thread | None = None
_failing: set = set()  # roots of the vaults whose last write failed: their rows wait to retry


def put_call(vault: Vault, call: Callable[[], None]) -> None:
    """Queue `call` for the writer thread, which runs it under `vault`'s lock. It must catch its
    own errors: a call that raises is kept and tried again."""
    put(vault, CALLS, call, list)


def put(vault: Vault, rel: str, line: str | Callable[[], None], trim: Trim) -> None:
    """Queue `line` for `vault.root / rel`; `trim` caps the file's lines when it is written."""
    global _thread
    with _cv:
        if not _cv.wait_for(lambda: len(_rows) < MAX, PUT_WAIT_S):
            log.warning("a %s row was dropped: %d rows wait to be written", rel, len(_rows))
            return
        # the caller's context: on a business vault the read gate asks who writes (seams)
        _rows.append((vault, rel, line, trim, contextvars.copy_context()))
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, name="keepfold-logwriter", daemon=True)
            _thread.start()
            atexit.register(at_exit)
        _cv.notify_all()


def at_exit() -> None:
    """Wait up to EXIT_S for every queued row, retries included; say how many are left."""
    with _cv:
        if not _cv.wait_for(lambda: not _rows, EXIT_S):
            log.warning("%d log rows not written at exit", len(_rows))


def flush(vault: Vault | None = None, timeout: float | None = None) -> bool:
    """Wait until `vault`'s queued rows (all rows: None) are written, at most `timeout` (None:
    FLUSH_S, read at call time); False on timeout, while that vault's writes (any: None) are
    failing, or while this thread holds that vault's lock (the writer needs it)."""
    if vault is not None and getattr(vault._tlock, "_is_owned", lambda: False)():
        return False

    def written():
        return not any(vault is None or r[0].root == vault.root for r in _rows)

    def stuck():  # one vault's failing writes never cut another vault's reader short
        return bool(_failing) if vault is None else vault.root in _failing

    with _cv:
        _cv.wait_for(lambda: stuck() or written(), FLUSH_S if timeout is None else timeout)
        return written()


def rewrite(vault: Vault, fix: Callable[[str], str | None]) -> int:
    """Each of `vault`'s queued rows through `fix` (the new line, or None to drop the row); other
    vaults' rows stay. Under the vault lock: a write already started has landed in its file, and
    the next one writes the new lines. Rows changed or dropped."""
    n = 0
    with vault.lock(), _cv:
        out = []
        for r in _rows:
            new = fix(r[2]) if r[0].root == vault.root and isinstance(r[2], str) else r[2]
            n += new != r[2]
            if new is not None:
                out.append(r if new == r[2] else (r[0], r[1], new, r[3], r[4]))
        _rows[:] = out
        _cv.notify_all()
    return n


def _run() -> None:
    global _failing
    wait = RETRY_S[0]
    while True:
        with _cv:
            _cv.wait_for(lambda: _rows)
            batch = list(_rows)
        done, error, failed = _write(batch)
        with _cv:
            _rows[:] = [r for r in _rows if id(r) not in done]
            if error and not _failing:  # once per failing streak, the type only, never text
                log.warning("log rows not written yet (%s); kept for the next try", error)
            _failing = failed
            _cv.notify_all()
            if failed:  # back off, but a row for a vault that is not failing goes at once
                _cv.wait_for(lambda f=failed: any(r[0].root not in f for r in _rows), wait)
        wait = min(wait * 2, RETRY_S[1]) if failed else RETRY_S[0]


def _land_rows(vault: Vault, rel: str, rows: list[Row]) -> None:
    """Write `rows` (all of file `rel`) under the vault lock: the queued calls run, or the lines
    join the file, which its `trim` caps."""
    if rel == CALLS:
        for r in rows:
            r[2]()
        return
    path = vault.root / rel
    old = path.read_text("utf-8").splitlines() if path.is_file() else []
    vault.write_text(path, "\n".join(rows[-1][3]([*old, *(r[2] for r in rows)])) + "\n")


def _write(batch: list[Row]) -> tuple[set[int], str, set]:
    """Write `batch` (one vault lock per vault): the ids of the rows written or dropped, the
    type of a passing error that left rows for a retry ("" when none did), and the roots of the
    vaults it left rows of. A vault that failed last time goes last, so its lock wait (up to
    5 s) never holds up the others."""
    vaults: dict = {}
    for r in batch:
        vaults.setdefault(r[0].root, {}).setdefault(r[1], []).append(r)
    done: set[int] = set()
    error, failed = "", set()
    for files in sorted(
        vaults.values(), key=lambda f: next(iter(f.values()))[0][0].root in _failing
    ):
        vault = next(iter(files.values()))[0][0]
        if not vault.root.is_dir():  # a deleted vault (a test's temp folder): nothing to keep
            n = sum(map(len, files.values()))
            log.warning("%d log rows dropped: their vault folder is gone", n)
            done.update(id(r) for rows in files.values() for r in rows)
            continue

        def land(vault=vault, files=files):
            with vault.lock():  # the lock creates .keepfold/
                with _cv:  # a row `rewrite` replaced or dropped meanwhile is not written
                    live = {id(r) for r in _rows}
                for rel, rows in files.items():
                    if rows := [r for r in rows if id(r) in live]:
                        _land_rows(vault, rel, rows)
                        done.update(id(r) for r in rows)

        try:  # as the newest row's caller: a vault's rows come from callers who may write it
            [r for rows in files.values() for r in rows][-1][4].copy().run(land)
        except VaultError as e:
            if e.code in PASSING:
                error = f"VaultError {e.code}"
                failed.add(vault.root)
                continue
            left = [r for rows in files.values() for r in rows if id(r) not in done]
            log.warning("%d log rows dropped: the vault refuses the write (%s)", len(left), e.code)
            done.update(id(r) for r in left)
        except Exception as e:  # noqa: BLE001  (an OSError or the like: kept, tried again)
            error = type(e).__name__
            failed.add(vault.root)
    return done, error, failed
