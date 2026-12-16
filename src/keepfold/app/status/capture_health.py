"""The Status board's "Capture health" row: counts of what Keepfold read, learned and
served, each a fold over its own source."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold.i18n import t, tn

log = logging.getLogger(__name__)

__all__ = [
    "_count",
    "capture_row",
]


def _count(what: str, fn):
    """One capture-health count; None when its source is missing or broken (never the board)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        log.warning("capture health: %s unreadable", what)
        return None


def capture_row(root: Path) -> dict | None:
    """PLAN 2.0 i: counts only, each a fold over its own source (nothing stored, no text): chats
    read and the backlog (the night ledger's extract pass), lines learned and retired (change
    events), lines served this week (X-ray rows), the last chat archive pass when over an hour
    ago (night.health) and the prompt hook ring's warm, cold and lost outcomes. An unreadable
    source leaves its part out; None while there is nothing to count."""
    from keepfold import prime_hook, xray
    from keepfold.events import EventLog
    from keepfold.night import extract, health, ledger
    from keepfold.review import _guess, _payload, _voided
    from keepfold.vault import Vault

    vault, state = Vault(root), "ok"

    def ledger_counts():
        if not (root / ledger.PATH).is_file():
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

    def learned_retired():
        events = list(EventLog(vault).iter_events())
        gone = _voided(events)
        cs = [
            c
            for e in events
            if e.get("kind") == "change"
            and e.get("id") not in gone
            and isinstance(c := _payload(e).get("change"), dict)
        ]
        return sum(_guess(c) for c in cs), sum(c.get("op") == "retire" for c in cs)

    def served():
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

    def archived():
        return next(p["last_ok"] for p in health.view(root)["passes"] if p["name"] == "chat_import")

    led, lr = _count("ledger", ledger_counts), _count("events", learned_retired)
    sv = _count("x-ray", served)
    counts = (led and led[0], lr and lr[0], sv, lr and lr[1], led and led[1])
    nums = [
        text
        for n, text in zip(
            counts,
            (
                tn(counts[0] or 0, "{n} chat read", "{n} chats read"),
                tn(counts[1] or 0, "{n} line learned", "{n} lines learned"),
                tn(counts[2] or 0, "{n} line served this week", "{n} lines served this week"),
                tn(counts[3] or 0, "{n} line retired", "{n} lines retired"),
                tn(counts[4] or 0, "{n} chat waiting", "{n} chats waiting"),
            ),
            strict=True,
        )
        if n is not None
    ]
    parts = list(nums)
    if ring := _count("hook ring", lambda: [r["c"] for r in prime_hook.ring(root)]):
        parts.append(
            t(
                "prompt hook {warm} warm, {cold} cold, {lost} lost",
                warm=ring.count("warm"),
                cold=ring.count("cold"),
                lost=ring.count("lost"),
            )
        )
    if (last := _count("archiver", archived)) and time.time() - last > 3600:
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
