"""The Wrap-up page's two local views of the event log: GET /api/activity, the 12-week grid
(keepfold.activity: per-day counts and a level), GET /api/share-card, the numbers "Your year in
Keepfold" draws (whole numbers and the grid's levels only; no page, topic or person is named)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from keepfold.app.routes.host import AppHost
from keepfold.events import EventLog, local_day


class ActivityRoutes(AppHost):
    GET = {"/api/activity": "activity", "/api/share-card": "share_card"}

    def _events_today(self) -> tuple[list[dict], date]:
        events = list(EventLog(self._vault()).iter_events())
        return events, date.fromisoformat(local_day(datetime.now(UTC)))

    def activity(self) -> dict:
        from keepfold import activity

        return activity.activity(*self._events_today())

    def share_card(self) -> dict:
        from keepfold import activity
        from keepfold import home as home_mod

        events, today = self._events_today()
        solid = home_mod.blob(self._vault(), self._home(), private=False)["counts"].get("solid", 0)
        return activity.year_card(events, today, solid)
