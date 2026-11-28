"""The night shift's routes: GET /api/night, the health of the background steps (night.health:
names, counts, times and error type names only)."""

from __future__ import annotations


class NightRoutes:
    GET = {"/api/night": "night"}

    def night(self) -> dict:
        from keepfold.night import health
        return health.view(self.root)
