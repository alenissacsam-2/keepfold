"""The night shift's routes: GET /api/night, the health of the background steps (night.health:
names, counts, times and error type names only); GET /api/night/letter, the morning letter
(night.letter: counts and public hub titles); POST /api/night/undo, Undo as a fold
(keepfold.undo); GET /api/page/from?id=, the same fold by page (ids, days and states only)."""

from __future__ import annotations

from keepfold.app.routes.host import AppHost
from keepfold.vault import ID_RE


class NightRoutes(AppHost):
    GET = {
        "/api/night": "night",
        "/api/page/from": "page_from",
        "/api/night/letter": "night_letter",
    }
    POST = {"/api/night/undo": "night_undo"}

    def night(self) -> dict:
        from keepfold.night import health

        return health.view(self.root)

    def night_letter(self) -> dict:
        """The morning letter, folded now (night.letter): counts and public hub titles."""
        from keepfold.night import letter

        return letter.build(self._vault())

    def night_undo(self, body: dict) -> dict:
        """{} undoes last night; {"event": id} one event; {"event": id, "page": id} one item
        of a filing or a linking. Counts undone and kept (changed since) items."""
        from keepfold import undo

        ev, page = body.get("event"), body.get("page")
        if (
            ev is not None
            and not isinstance(ev, str)
            or page is not None
            and (not isinstance(page, str) or not ID_RE.fullmatch(page) or ev is None)
        ):
            raise ValueError("event and page must be ids")
        v = self._vault()
        n = undo.undo_night(v) if ev is None else undo.undo_event(v, ev, page)
        return {"ok": True, "undone": n["undone"], "kept": n["kept"]}

    def page_from(self, query: dict | None = None) -> dict:
        from keepfold import undo

        pid = ((query or {}).get("id") or [None])[0]
        if pid is None or not ID_RE.fullmatch(pid):
            return {"id": None, "rows": []}
        return {"id": pid, "rows": undo.from_page(self._vault(), pid)}
