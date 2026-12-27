"""Agent X-ray: what prime and context served each AI app, and its dry runs.

Pure moves out of `App` (server.py): the methods keep their bodies; `App` inherits this
mixin and its get/post tables still bind `self.<name>`."""

from __future__ import annotations

import time
from contextlib import contextmanager

from keepfold.app.routes._common import DRY_IDLE_S
from keepfold.app.routes.host import AppHost

RECALL_MAX = 500  # characters of a tested question
RECALL_LIMIT = 8


def _why(h: dict, p: dict) -> str:
    """One plain sentence on why a hit ranked: the way it matched, then what moved its weight."""
    how = {
        "similar": "Close in meaning to your question",
        "keyword": "Shares words with your question",
        "linked": f"Linked from {h.get('via', 'a page above')}",
        "near": "The nearest page left, under the usual bar",
    }.get(h.get("match"), "Matched")
    moved = [k for k, f in (p.get("factors") or {}).items() if abs(f - 1) > 0.005]
    return how + (f"; weight changed by {', '.join(moved)}" if moved else "") + "."


class XrayRoutes(AppHost):
    POST = {"/api/xray/recall": "xray_recall"}

    # ---- Agent X-ray (v9 item 6): what prime and context served each AI app ----
    def xray(self) -> dict:
        from keepfold import xray

        return xray.view(self._vault())

    def _xray_set(self, which: str, body: dict) -> dict:
        """Pin or Mute (`on`, default true) one id, or a private one by its view `token`. The
        app's click is the only way in: no MCP tool sets these (keepfold.xray)."""
        from keepfold import xray

        v, on = self._vault(), body.get("on", True)
        id = (
            xray.resolve_token(v, body["token"])
            if isinstance(body.get("token"), str)
            else body.get("id")
        )
        if not isinstance(on, bool) or id is None:
            raise ValueError("Pin or mute takes one page or claim id.")
        with self.reviewing:
            xray.set_flag(v, which, id, on)
        return self.xray()

    def xray_pin(self, body: dict) -> dict:
        return self._xray_set("pin", body)

    def xray_mute(self, body: dict) -> dict:
        return self._xray_set("mute", body)

    def xray_dryrun(self, body: dict) -> dict:
        """What keepfold_prime would serve one AI app for a prompt (tools.keepfold.dry_prime), shown
        as an X-ray call: titles only. Nothing is written or logged, the prompt included."""
        from keepfold import xray
        from keepfold.tools.keepfold import dry_prime

        client, prompt = body.get("client"), body.get("prompt")
        if not isinstance(client, str) or len(client) > 100:
            raise ValueError("client must be an AI app's name, at most 100 characters.")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
            raise ValueError("Type a prompt of at most 2,000 characters.")
        with self._dry_index() as (v, index):
            got = dry_prime(v, client, prompt, index=index)
        return xray.present(v, got["served"], got["trimmed"], got["chars"], got.get("why"))

    @contextmanager
    def _dry_index(self):
        """(the vault, X-ray's one read-only Index for it), held by this request alone: built
        by the first dry run or compare, kept for the next (dry_prime sets each run's withhold
        and refreshes it by stat), replaced for another vault and let go by `drop_dry`. A run
        that fails drops it, so a half-done refresh is never reused."""
        from keepfold.catalog import Catalog
        from keepfold.index import Index

        v = self._vault()
        with self.dry:
            if self.dry_index is None or self.dry_index[0] != v.root:
                self._close_dry()
                self.dry_index = (v.root, Index(v, Catalog.load(v), save=False))
            try:
                yield v, self.dry_index[1]
            except BaseException:
                self._close_dry()
                raise
            finally:
                self.dry_used = time.monotonic()

    def _close_dry(self) -> None:  # under self.dry
        if self.dry_index is not None:
            self.dry_index[1].db.close()
            self.dry_index = None

    def drop_dry(self, now: float | None = None) -> bool:
        """Let X-ray's shared index go once unused for DRY_IDLE_S or once another vault is open
        (`start`'s watch checks); never while a request holds it. True when it went."""
        if not self.dry.acquire(blocking=False):  # in use: not idle
            return False
        try:
            now = time.monotonic() if now is None else now
            if self.dry_index is None or (
                now - self.dry_used < DRY_IDLE_S and self.dry_index[0] == self.root
            ):
                return False
            self._close_dry()
            return True
        finally:
            self.dry.release()

    @staticmethod
    def _xray_client(body: dict, key: str = "client") -> str:
        c = body.get(key)
        if not isinstance(c, str) or len(c) > 100:
            raise ValueError("client must be an AI app's name, at most 100 characters.")
        return c

    def xray_trace(self, body: dict) -> dict:
        """Which of what Keepfold gave one AI app lately a pasted reply echoes
        (xray.trace, local words only). The reply is never written or logged: not here, not in
        an X-ray row or event, and an error answers with its type or our own message only."""
        from keepfold import xray

        client, text = self._xray_client(body), body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > xray.TRACE_MAX:
            raise ValueError(f"Paste a reply of at most {xray.TRACE_MAX:,} characters.")
        return xray.trace(self._vault(), client, text)

    def xray_compare(self, body: dict) -> dict:
        """Two AI apps' dry runs for one prompt and what each one's profile withholds
        (xray.compare). Nothing is written or logged, the prompt included."""
        from keepfold import xray

        a, b, prompt = (
            self._xray_client(body, "a"),
            self._xray_client(body, "b"),
            body.get("prompt"),
        )
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
            raise ValueError("Type a prompt of at most 2,000 characters.")
        if (a or "unknown") == (b or "unknown"):
            raise ValueError("Pick two different apps.")
        with self._dry_index() as (v, index):
            return xray.compare(v, prompt, a, b, index=index)

    def xray_recall(self, body: dict) -> dict:
        """Test recall: what keepfold_recall would rank for one question under one AI app's
        profile (the same withhold as the dry run: private pages and what the app's rule leaves
        out never appear), with each hit's score and why. Read-only: no eval row, no recall
        log, no event, no vector cache write, and the question is kept nowhere."""
        from keepfold import semantic, xray
        from keepfold.tools.keepfold import Keepfold

        client, q = self._xray_client(body), body.get("query")
        if not isinstance(q, str) or not q.strip() or len(q) > RECALL_MAX:
            raise ValueError(f"Type a question of at most {RECALL_MAX} characters.")
        t0 = time.perf_counter()
        with self._dry_index() as (v, index):
            c = Keepfold(v, build=False)
            c.over_mcp = True  # the client's profile applies, as over MCP
            c.sessions.client = None if client in ("", "unknown") else client
            index.withhold, index.catalog, c._index = c._index_withheld, c.catalog, index
            c._ready.set()
            c._refresh_index()
            ex: dict = {}
            hits, notice = semantic.search(
                index, q.strip(), RECALL_LIMIT, 1, quiet=c._quiet(), explain=ex, save=False
            )
            parts, _ = semantic.explained(index, ex, hits)
            item = xray._items(v, index)[0]
            out = []
            for h, p in zip(hits, parts, strict=False):
                it = item(h["id"])
                out.append(
                    {
                        "id": it.get("id"),
                        "kind": h.get("kind"),
                        "title": it["title"],
                        "score": round(float(h["score"]), 3),
                        "match": h.get("match"),
                        "why": _why(h, p),
                    }
                )
        return {
            "hits": out,
            "ms": round((time.perf_counter() - t0) * 1000),
            "keyword_only": bool(notice),
        }

    def xray_ack(self, body: dict) -> dict:
        """Got it on an app's broad-read warning; like Pin and Mute, only this click sets
        it (xray.ack)."""
        from keepfold import xray

        client, end = self._xray_client(body), body.get("end")
        if not isinstance(end, str) or len(end) > 40:
            raise ValueError("end must be the warning's time.")
        v = self._vault()
        with self.reviewing:
            xray.ack(v, client, end)
        return self.xray()
