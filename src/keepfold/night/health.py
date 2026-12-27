"""The health of the app's background steps, so a failing one shows
on Status instead of only in a log line.

`step(name, fn, app)` runs one step of a background loop (app/server.py's `start`) or the Chat
piggyback and records, per vault and pass: `last_ok`, `fails` in a row, `first_fail` and
`last_error`. The error is kept as its type name only: never its message, which can quote a
note, a path or a key. A step that returns a dict keeps its int counts as `counts` (its last
result) and `last_run`; one whose result says `waiting` (night.file's tick with no search model)
is neither ok nor a failure: `waiting` holds its reason (a `wait_*` count name) and `last_ok`
and `counts` stay as they were. Each record is also a `runs` row in the night ledger
(night.ledger, ints and tokens only), so a failing pass still shows after a restart; a healthy
step writes a row at most once an hour. `view(root)` serves them (GET /api/night, Status's rows)."""

from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path

from keepfold.events import local_day
from keepfold.secret_rules import log_exc

# every wrapped step: name (a ledger token) -> its Status label
PASSES = {
    "live_import": "Live import",
    "watched_folders": "Watched folders",
    "forget": "Forgetting",
    "rollups": "Rollup pages",
    "tidy": "About-me tidy",
    "safety_net": "Chat safety net",
    "fact_harvest": "Facts from chats",
    "chat_import": "Chat import",
    "rules_refresh": "Rules files",
    "updates": "Update check",
    "piggyback": "Facts after a Chat turn",
}
WARN_AT = 3  # failures in a row
BAD_S = 24 * 3600  # failing this long
SAVE_OK_S = 3600  # a healthy step's ledger row, at most this often per pass
META = ("fails", "first_fail", "last_ok")  # the health's own names in a runs row's counts
WAITING = "waiting"
_lock = threading.Lock()
_mem: dict[str, dict[str, dict]] = {}  # vault root ("" for none) -> pass -> its health
_saved: dict[tuple[str, str], float] = {}  # (root, pass) -> when its last ok row was written


def _key(root) -> str:
    return str(root) if root else ""


def _ledger(root: Path | None, create: bool):
    """The vault's night ledger, or None (no vault; `create` false and no ledger file yet)."""
    if root is None or not (root / ".keepfold").is_dir():
        return None
    from keepfold import localstate
    from keepfold.night import ledger

    if not create and not localstate.at(root, ledger.PATH).is_file():
        return None
    from keepfold.vault import Vault

    return ledger.Ledger(Vault(root))


def _passes(root: Path | None) -> dict[str, dict]:
    """This vault's health, restored once from the ledger's newest row per pass. Under _lock."""
    k = _key(root)
    if k in _mem:
        return _mem[k]
    got: dict[str, dict] = {}
    try:
        if (led := _ledger(root, False)) is not None:
            try:
                for r in led.runs():  # newest first
                    if r["pass"] in got:
                        continue
                    c, out = r["counts"], r["outcome"]
                    wait = next((k for k in c if k.startswith("wait_")), WAITING)
                    got[r["pass"]] = {
                        "last_ok": c.get("last_ok"),
                        "fails": c.get("fails", 0),
                        "first_fail": c.get("first_fail"),
                        "last_error": None if out in ("ok", WAITING) else out,
                        "waiting": wait if out == WAITING else None,
                        "counts": _result(c) or None,
                        "last_run": r["ended"],
                    }
            finally:
                led.close()
    except Exception:  # noqa: BLE001  (no history: health starts empty, as on a new vault)
        log_exc()
    _mem[k] = got
    return got


def _result(out) -> dict:
    """A step's result as a runs row may keep it: its int counts under token names, the health's
    own names and the waiting marks left out."""
    from keepfold.night.ledger import TOKEN

    if not isinstance(out, dict):
        return {}
    return {
        k: v
        for k, v in out.items()
        if isinstance(k, str)
        and TOKEN.fullmatch(k)
        and type(v) is int
        and k not in META
        and k != WAITING
        and not k.startswith("wait_")
    }


def _write(app, name: str, t0: float, p: dict, outcome: str) -> None:
    root = app.root
    if root is None or app.read_only():  # a vault that refuses writes keeps it in memory
        return
    from keepfold.events import local_day

    counts = {**(p.get("counts") or {}), **{n: int(p[n]) for n in META if p[n] is not None}}
    if outcome == WAITING and p.get("waiting", WAITING) != WAITING:
        counts[p["waiting"]] = 1
    try:
        if (led := _ledger(root, True)) is None:
            return
        try:
            led.run(name, local_day(datetime.now(UTC)), t0, time.time(), outcome, counts)
        finally:
            led.close()
    except Exception:  # noqa: BLE001  (the health stays in memory; the next step tries again)
        log_exc()


def step(name: str, fn, app, *, quiet=()):
    """`fn()`, its health recorded under `name` for `app`'s vault; an exception is re-raised
    (the caller's except keeps today's log line). One of the `quiet` types (being offline, for
    the update check) is re-raised unrecorded: it is not a failing pass."""
    t0 = time.time()
    try:
        out = fn()
    except quiet:
        raise
    except Exception as e:
        _record(name, app, t0, type(e).__name__)
        raise
    _record(name, app, t0, None, out)
    return out


def _record(name: str, app, t0: float, err: str | None, out=None) -> None:
    now, k = time.time(), _key(app.root)
    wait = isinstance(out, dict) and bool(out.get(WAITING))
    with _lock:
        p = _passes(app.root).setdefault(
            name, {"last_ok": None, "fails": 0, "first_fail": None, "last_error": None}
        )
        was, waited = p["fails"], p.get("waiting")
        p["last_run"] = now
        if err is not None:
            p.update(fails=was + 1, first_fail=p["first_fail"] or now, last_error=err, waiting=None)
        elif wait:  # not ok, not a failure: last_ok and the last result stay
            p["waiting"] = next((n for n in out if str(n).startswith("wait_")), WAITING)
        else:
            p.update(
                last_ok=now,
                fails=0,
                first_fail=None,
                last_error=None,
                waiting=None,
                counts=_result(out) or None,
            )
        outcome = err or (WAITING if wait else "ok")
        save = (
            err is not None
            or was
            or waited != p.get("waiting")
            or now - _saved.get((k, name), 0) >= SAVE_OK_S
        )
        if save and err is None:
            _saved[(k, name)] = now
        p = dict(p)
    if save:
        _write(app, name, t0, p, outcome)


def state(p: dict, now: float | None = None) -> str:
    """ok, warn (WARN_AT failures in a row) or bad (failing for BAD_S)."""
    if not p.get("fails"):
        return "ok"
    if p.get("first_fail") is not None and (now or time.time()) - p["first_fail"] >= BAD_S:
        return "bad"
    return "warn" if p["fails"] >= WARN_AT else "ok"


def view(root: Path | None) -> dict:
    """Every pass in PASSES (and any other recorded): its health and state; None before its
    first run."""
    with _lock:
        have = {n: dict(p) for n, p in _passes(root).items()}
    now = time.time()
    blank = {
        "last_ok": None,
        "fails": 0,
        "first_fail": None,
        "last_error": None,
        "waiting": None,
        "counts": None,
        "last_run": None,
    }
    return {
        "passes": [
            {
                "name": n,
                "label": PASSES.get(n, n),
                **blank,
                **(have.get(n) or {}),
                "state": state(have.get(n) or {}, now),
            }
            for n in dict.fromkeys([*PASSES, *have])
        ]
    }


GAP_DAYS = 3  # no night pass run for longer than this is a gap


def gap(root: Path | None, today: date | None = None) -> tuple[str | None, int] | None:
    """(the day of the newest night pass run, None when none ran yet; the unfiled chats) when the
    passes are on and have not run for more than GAP_DAYS days while the unfiled chats grew by
    cards.REGROW or more since that run; else None. The chats the last file run left are the
    baseline, so a vault whose backlog never moved is not a gap. shortcut: the baseline leaves out
    chats the owner set aside, so a vault with very many of them can warn early."""
    from keepfold import flags
    from keepfold.night import passes

    if root is None or not (root / ".keepfold").is_dir() or not flags.night():
        return None
    rows = []
    if (led := _ledger(root, False)) is not None:
        try:
            rows = [r for r in led.runs() if r["pass"] in passes._passes]
        finally:
            led.close()
    day = rows[0]["day"] if rows else None
    today = today or date.fromisoformat(local_day(datetime.now(UTC)))  # the day the ledger stamps
    if day and (today - date.fromisoformat(day)).days <= GAP_DAYS:
        return None
    from keepfold.night import cards  # heavy imports: only past the cheap checks

    last = next((r["counts"] for r in rows if r["pass"] == "file"), {})
    unfiled = _unfiled_chats(root)
    backlog = sum(last.get(k, 0) for k in ("left", "below", "coding"))
    return (day, unfiled) if unfiled - backlog >= cards.REGROW else None


def _unfiled_chats(root: Path) -> int:
    """The chats no topic holds: the file pass's rule (topics.chat_app)."""
    from keepfold import topics
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    idx = Index(Vault(root), Catalog.load(Vault(root)), save=False)  # a read: no index.db write
    return sum(
        topics.chat_app(idx._notes[p]["kind"], idx._notes[p]["body"]) is not None
        for p in topics.unfiled(idx, topics.tree(idx))
    )


def gap_text(found: tuple[str | None, int]) -> str:
    """The one line for a `gap` (doctor, `keepfold night status`)."""
    day, chats = found
    return f"Night passes have not run {f'since {day}' if day else 'yet'}; {chats} chats unfiled"
