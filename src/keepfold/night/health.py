"""PLAN 5.7 / D8 §9 (cut by D30): the health of the app's background steps, so a failing one shows
on Status instead of only in a log line.

`step(name, fn, app)` runs one step of a background loop (app/server.py's `start`) or the Chat
piggyback and records, per vault and pass: `last_ok`, `fails` in a row, `first_fail` and
`last_error`. The error is kept as its type name only: never its message, which can quote a
note, a path or a key. Each record is also a `runs` row in the night ledger (night.ledger, ints
and tokens only), so a failing pass still shows after a restart; a healthy step writes a row
at most once an hour. `view(root)` serves them (GET /api/night, Status's rows)."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from keepfold.secret_rules import log_exc

# every wrapped step: name (a ledger token) -> its Status label
PASSES = {"live_import": "Live import", "watched_folders": "Watched folders",
          "forget": "Forgetting", "rollups": "Rollup pages", "tidy": "About-me tidy",
          "safety_net": "Chat safety net", "fact_harvest": "Facts from chats",
          "chat_import": "Chat import", "rules_refresh": "Rules files",
          "updates": "Update check", "piggyback": "Facts after a Chat turn"}
WARN_AT = 3  # failures in a row
BAD_S = 24 * 3600  # failing this long
SAVE_OK_S = 3600  # a healthy step's ledger row, at most this often per pass
_lock = threading.Lock()
_mem: dict[str, dict[str, dict]] = {}  # vault root ("" for none) -> pass -> its health
_saved: dict[tuple[str, str], float] = {}  # (root, pass) -> when its last ok row was written


def _key(root) -> str:
    return str(root) if root else ""


def _ledger(root: Path | None, create: bool):
    """The vault's night ledger, or None (no vault; `create` false and no ledger file yet)."""
    if root is None or not (root / ".keepfold").is_dir():
        return None
    from keepfold.night import ledger
    if not create and not (root / ledger.PATH).is_file():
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
                    c = r["counts"]
                    got[r["pass"]] = {"last_ok": c.get("last_ok"), "fails": c.get("fails", 0),
                                      "first_fail": c.get("first_fail"),
                                      "last_error": None if r["outcome"] == "ok"
                                      else r["outcome"]}
            finally:
                led.close()
    except Exception:  # noqa: BLE001  (no history: health starts empty, as on a new vault)
        log_exc()
    _mem[k] = got
    return got


def _write(app, name: str, t0: float, p: dict) -> None:
    root = app.root
    if root is None or app.read_only():  # a vault that refuses writes keeps it in memory
        return
    from keepfold.events import local_day
    counts = {n: int(p[n]) for n in ("fails", "first_fail", "last_ok") if p[n] is not None}
    try:
        if (led := _ledger(root, True)) is None:
            return
        try:
            led.run(name, local_day(datetime.now(UTC)), t0, time.time(),
                    p["last_error"] or "ok", counts)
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
    _record(name, app, t0, None)
    return out


def _record(name: str, app, t0: float, err: str | None) -> None:
    now, k = time.time(), _key(app.root)
    with _lock:
        p = _passes(app.root).setdefault(name, {"last_ok": None, "fails": 0,
                                                 "first_fail": None, "last_error": None})
        was = p["fails"]
        if err is None:
            p.update(last_ok=now, fails=0, first_fail=None, last_error=None)
        else:
            p.update(fails=was + 1, first_fail=p["first_fail"] or now, last_error=err)
        save = err is not None or was or now - _saved.get((k, name), 0) >= SAVE_OK_S
        if save and err is None:
            _saved[(k, name)] = now
        p = dict(p)
    if save:
        _write(app, name, t0, p)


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
    return {"passes": [{"name": n, "label": PASSES.get(n, n), **(have.get(n) or {
        "last_ok": None, "fails": 0, "first_fail": None, "last_error": None}),
        "state": state(have.get(n) or {}, now)} for n in dict.fromkeys([*PASSES, *have])]}
