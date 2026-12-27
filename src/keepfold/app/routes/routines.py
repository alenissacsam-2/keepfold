"""Settings > Routines: the owner's timed rules (keepfold.routines) as three JSON routes.

GET /api/routines lists each rule with its last and next run; POST /api/routines/set switches one
on or off; POST /api/routines/test runs one rule's action once now. Only the owner sets a rule
(no MCP tool does), so these sit behind the app key like every other route."""

from __future__ import annotations

from datetime import datetime, timedelta

from keepfold.app.routes._common import _bool
from keepfold.app.routes.host import AppHost


def _next_run(rule: dict, now: datetime) -> str | None:
    """When a rule next fires, for the triggers that name a time (None for `quiet` and `before`,
    which wait for something that has not happened yet)."""
    from keepfold import routines

    if rule.get("error") or not rule["on"]:
        return None
    kind, parts = routines.parse_trigger(rule["trigger"])
    if kind in ("daily", "weekly"):
        slot = routines._clock(kind, parts, now)
        return (slot + timedelta(days=1 if kind == "daily" else 7)).isoformat()
    if kind == "every":
        step = int(parts[0]) * (3600 if parts[1].lower() == "h" else 60)
        return datetime.fromtimestamp((int(now.timestamp()) // step + 1) * step).isoformat()
    return None


class RoutinesRoutes(AppHost):
    GET = {"/api/routines": "routines_view"}
    POST = {"/api/routines/set": "routines_set", "/api/routines/test": "routines_test"}

    def routines_view(self) -> dict:
        from keepfold import routines

        v, now = self._vault(), datetime.now()
        st = routines.state(v)
        return {
            "routines": [
                {
                    **{k: r[k] for k in ("id", "trigger", "action", "on")},
                    "error": r.get("error"),
                    "ran": st.get(r["id"], {}).get("ran"),
                    "ok": st.get(r["id"], {}).get("ok", True),
                    "next": _next_run(r, now),
                }
                for r in routines.load(v)
            ]
        }

    def _routine(self, body: dict) -> tuple[list[dict], dict]:
        from keepfold import routines

        rules = routines.load(self._vault())
        rule = next((r for r in rules if r["id"] == body.get("id")), None)
        if rule is None:
            raise ValueError("id must be the id of one of the routines")
        return rules, rule

    def routines_set(self, body: dict) -> dict:
        """{"id": rule id, "on": true or false}: switch the rule and save the list."""
        from keepfold import routines

        rules, rule = self._routine(body)
        rule["on"] = _bool(body, "on")
        routines.save(self._vault(), rules)
        return self.routines_view()

    def routines_test(self, body: dict) -> dict:
        """{"id": rule id}: run its action now, whatever its trigger says. Nothing about the
        rule's slots or last run changes; a failure answers its safe cause, never its message."""
        from keepfold import routines
        from keepfold.secret_rules import log_where

        _, rule = self._routine(body)
        if rule.get("error"):
            raise ValueError(rule["error"])
        try:
            counts = routines.run_action(self, rule)
        except Exception as e:  # noqa: BLE001  (the type only: a message could quote a page)
            return {"ok": False, "error": log_where(e)}
        return {"ok": True, "counts": counts or {}}
