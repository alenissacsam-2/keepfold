"""The user's own forgets in the app: POST /api/page/forget (Remove from Keepfold: a Just kept row,
the page reader's header) and the Needs you card for what an AI app proposed to forget
(keepfold.forget_ask): POST /api/review/forget-ask/approve and /dismiss. Only these remove."""

from __future__ import annotations

from keepfold.app.routes._common import NotFound
from keepfold.app.routes.host import AppHost


class ForgetRoutes(AppHost):
    def review_forget_ask_approve(self, body: dict) -> dict:
        """Approve on a card for what an AI app proposed to forget (keepfold.forget_ask): your
        click removes exactly the items the card lists; the answer carries the receipt lines."""
        from keepfold import forget_ask

        key = body.get("key")
        if key not in forget_ask.read(self._vault()):
            raise NotFound
        out = self._with_core(
            lambda core: forget_ask.release(core.vault, key, core), "Needs you in the Keepfold app"
        )
        return {**self.review(), "receipt_lines": forget_ask.lines(out)}

    def page_forget(self, body: dict) -> dict:
        """Remove from Keepfold (a Just kept row, the page reader's header): your click forgets
        the page everywhere Keepfold keeps it (keepfold.forget, as `keepfold forget`). The answer:
        {ok, removed (places cleaned), receipt_lines}."""
        from keepfold import forget, session
        from keepfold.vault import ID_RE, VaultError

        pid = body.get("id")
        if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
            raise ValueError("Say which page to remove.")
        v = self._vault()
        mark = v.writes
        try:
            receipt = forget.page(v, pid)
        except VaultError as e:
            raise ValueError(str(e)) from e
        session._commit(v, "keepfold: forget a page", v.wrote_since(mark))
        return {
            "ok": True,
            "removed": sum(n for n in receipt["removed"].values() if isinstance(n, int)),
            "receipt_lines": forget.lines(receipt),
        }

    def review_forget_ask_dismiss(self, body: dict) -> dict:
        """Dismiss on that card: the proposal is dropped and nothing is removed."""
        from keepfold import forget_ask

        if not forget_ask.cancel(self._vault(), str(body.get("key"))):
            raise NotFound
        return self._answered()
