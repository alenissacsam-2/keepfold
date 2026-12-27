"""Memory receipts: GET /api/receipts?since=<ts>, the receipts of the writes
since then (keepfold.receipts: shown text, event ids and vault paths only), by default those of
the current Keepfold day; POST /api/receipts/undo {"events": [id, ...]}, one receipt's Undo
(keepfold.undo.undo_receipt), which counts what it undid and what it kept."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from keepfold.app.routes.host import AppHost
from keepfold.events import DAY_ROLLOVER, EventLog, parse_ts

EVENT_ID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
MAX_EVENTS = 1000  # one receipt's events: a minute of one client's writes

_ASKS: dict = {}  # the last first_asks, kept by (vault, ring size and time, since)
_LAST: dict = {}  # the last fold, kept by (vault, event files, since minute)


class ReceiptsRoutes(AppHost):
    GET = {"/api/receipts": "receipts", "/api/receipts/asks": "receipts_asks"}
    POST = {"/api/receipts/undo": "receipts_undo"}

    def receipts(self, query: dict | None = None) -> dict:
        from keepfold import receipts

        raw = ((query or {}).get("since") or [None])[0]
        now = datetime.now(UTC)
        if raw is None:  # the Keepfold day's start (04:00 local)
            local = datetime.now() - DAY_ROLLOVER  # wall clock: 04:00 is read in that day's offset
            day_start = local.replace(hour=0, minute=0, second=0, microsecond=0) + DAY_ROLLOVER
            since = day_start.astimezone(UTC)
        else:
            try:
                since = parse_ts(raw)
            except ValueError:
                raise ValueError("since looks like 2026-12-03T10:00:00Z") from None
        since = max(since, now - timedelta(days=7))  # the feed reads a week at most
        v = self._vault()
        since = since.replace(second=0, microsecond=0)  # the poll's window moves by the minute
        key = (v.root, EventLog(v).signature(), since)
        if _LAST.get("key") != key:  # the 15 s poll reads the same log again and again
            _LAST.update(key=key, out=receipts.fold(v, since))
        return {
            "receipts": _LAST["out"],
            "undo_for": receipts.UNDO_FOR,
            "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def receipts_asks(self, query: dict | None = None) -> dict:
        """AI apps whose first prime came since `since` (keepfold.receipts.first_asks); the page
        polls it every 2 s, so the ring's size and time key what it reads."""
        from keepfold import receipts, xray

        raw = ((query or {}).get("since") or [None])[0]
        if raw is None:  # no window named: nothing came since
            return {"asks": []}
        if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", raw):
            raise ValueError("since looks like 2026-12-03T10:00:00Z")
        v = self._vault()
        try:
            st = (v.root / xray.RING).stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {"asks": []}
        key = (v.root, sig, raw)
        if _ASKS.get("key") != key:
            _ASKS.update(key=key, out=receipts.first_asks(v, raw))
        return {"asks": _ASKS["out"]}

    def receipts_undo(self, body: dict) -> dict:
        from keepfold import receipts, undo

        ids = body.get("events")
        if (
            not isinstance(ids, list)
            or not ids
            or len(ids) > MAX_EVENTS
            or not all(isinstance(i, str) and EVENT_ID.fullmatch(i) for i in ids)
        ):
            raise ValueError("events must be a receipt's event ids")
        v = self._vault()
        found = receipts.find(v, ids)
        if not found:
            raise ValueError("No saved write has these ids.")
        n = undo.undo_receipt(v, found)
        return {"ok": True, "undone": n["undone"], "kept": n["kept"]}
