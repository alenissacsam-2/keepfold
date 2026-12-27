"""What can leave this PC: `GET /api/egress` lists every `egress.REGISTRY` entry
with its switch, whether it reaches outside by itself now and its last run on this machine, plus
the number of connected AI apps (the count Status and Connect already know). Read-only."""

from __future__ import annotations

import json

from keepfold.app.routes.host import AppHost


class EgressRoutes(AppHost):
    GET = {"/api/egress": "egress_view"}

    def egress_view(self) -> dict:
        from keepfold import ai_apps, egress
        from keepfold.app import status

        apps = 0
        if status.vault(self.root)["ok"]:
            entry = self.entry()
            apps = sum(
                1
                for t in status.kept(
                    ("targets", json.dumps(entry, sort_keys=True)), lambda: ai_apps.describe(entry)
                )
                if t["connected"]
            )
        return {"rows": egress.rows(), "apps": apps}
