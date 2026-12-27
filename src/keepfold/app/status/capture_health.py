"""The Status board's "Capture health" row: counts of what Keepfold read, learned and
served, each a fold over its own source (nothing stored, no text)."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold.i18n import t, tn

log = logging.getLogger(__name__)

__all__ = [
    "ARCHIVE_STALE_S",
    "_count",
    "_count_texts",
    "_ledger_counts",
    "_learned_and_retired",
    "_served_this_week",
    "_last_archive_ok",
    "capture_row",
]

ARCHIVE_STALE_S = 3600  # the chat archive pass is "late" after an hour without a success


def _count(what: str, fn):
    """One capture-health count; None when its source is missing or broken (never the board)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        log.warning("capture health: %s unreadable", what)
        return None


def capture_row(root: Path) -> dict | None:
    """Counts only: chats read and the backlog (the night ledger's extract pass), lines learned
    and retired (change events), lines served this week (X-ray rows), the last chat archive pass
    when over an hour ago (night.health) and the prompt hook ring's warm, cold and lost
    outcomes. An unreadable source leaves its part out; None while there is nothing to count."""
    from keepfold import prime_hook
    from keepfold.vault import Vault

    vault = Vault(root)
    ledger = _count("ledger", lambda: _ledger_counts(root, vault))
    learned = _count("events", lambda: _learned_and_retired(vault))
    served = _count("x-ray", lambda: _served_this_week(vault))
    # chats read, lines learned, lines served, lines retired, chats waiting
    counts = (
        ledger and ledger[0],
        learned and learned[0],
        served,
        learned and learned[1],
        ledger and ledger[1],
    )
    parts = _count_texts(counts)
    ring = _count("hook ring", lambda: [r["c"] for r in prime_hook.ring(root)])
    if ring:
        parts.append(
            t(
                "prompt hook {warm} warm, {cold} cold, {lost} lost",
                warm=ring.count("warm"),
                cold=ring.count("cold"),
                lost=ring.count("lost"),
            )
        )
    state = "ok"
    last = _count("archiver", lambda: _last_archive_ok(root))
    if last and time.time() - last > ARCHIVE_STALE_S:
        parts.append(t("last chat archive {h} h ago", h=f"{(time.time() - last) // 3600:.0f}"))
        state = "warn"
    if not (ring or any(n for n in counts if n is not None)):
        return None
    return {
        "id": "capture",
        "label": t("Capture health"),
        "state": state,
        "action": None,
        "value": "; ".join(parts),
        "detail": t("What Keepfold read, learned and served; counts only."),
    }


def _count_texts(counts: tuple) -> list[str]:
    """The words for each count that could be read (None: its source was unreadable)."""
    words = (
        tn(counts[0] or 0, "{n} chat read", "{n} chats read"),
        tn(counts[1] or 0, "{n} line learned", "{n} lines learned"),
        tn(counts[2] or 0, "{n} line served this week", "{n} lines served this week"),
        tn(counts[3] or 0, "{n} line retired", "{n} lines retired"),
        tn(counts[4] or 0, "{n} chat waiting", "{n} chats waiting"),
    )
    return [text for n, text in zip(counts, words, strict=True) if n is not None]


def _ledger_counts(root: Path, vault) -> tuple[int, int]:
    """(chats read, chats still waiting) from the night ledger's extract pass."""
    from keepfold import localstate
    from keepfold.night import extract, ledger

    if not localstate.at(root, ledger.PATH).is_file():
        return 0, 0
    led = ledger.Ledger(vault)
    try:
        rows = led.items(extract.PASS)
    finally:
        led.close()
    done = {r["item"] for r in rows if r["state"] == "done"}
    settled = done | {r["item"] for r in rows if r["state"] in ("skip", "owner")}
    chats = [p.stem for p in vault.note_paths("resource") if p.stem.startswith("chat-")]
    return len(done), sum(ledger.key(c) not in settled for c in chats)


def _learned_and_retired(vault) -> tuple[int, int]:
    """(lines learned, lines retired) from the change events that were not voided."""
    from keepfold.events import EventLog
    from keepfold.review import _guess, _payload, _voided

    events = list(EventLog(vault).iter_events())
    gone = _voided(events)
    changes = [
        c
        for e in events
        if e.get("kind") == "change"
        and e.get("id") not in gone
        and isinstance(c := _payload(e).get("change"), dict)
    ]
    return sum(_guess(c) for c in changes), sum(c.get("op") == "retire" for c in changes)


def _served_this_week(vault) -> int:
    """Distinct claim lines the X-ray shows as served in the last 7 days."""
    from keepfold import xray

    week = (datetime.now(UTC) - timedelta(days=7)).strftime(xray.TS)
    return len(
        {
            i
            for r in xray.rows(vault)
            if str(r.get("ts")) >= week and isinstance(r.get("served"), dict)
            for ids in r["served"].values()
            if isinstance(ids, list)
            for i in ids
            if isinstance(i, str) and xray._CLAIM.fullmatch(i)
        }
    )


def _last_archive_ok(root: Path):
    """When the chat archive pass last succeeded (night.health)."""
    from keepfold.night import health

    return next(p["last_ok"] for p in health.view(root)["passes"] if p["name"] == "chat_import")
