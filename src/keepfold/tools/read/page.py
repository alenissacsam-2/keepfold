"""keepfold_read: one page, a raw source or a people page, and what every serving path
holds back from a me/ page. Mixin of `ReadTools`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from keepfold import (
    anchor,
    claims,
    origin,
    people,
    review,
    xray,
)
from keepfold.events import live
from keepfold.index import (
    READ_CAP_CHARS,
    TRUNCATED,
    _wrap,
)
from keepfold.tools.framing import (
    _hit_ids,
    _same_file,
    _wrap_fields,
    served_title,
)
from keepfold.tools.hints import CORE_ONLY_NEXT
from keepfold.tools.limits import (
    EXTERNAL_SOURCE,
    RAW_TEXT_SUFFIXES,
    READ_SIMILAR,
)
from keepfold.vault import VaultError, is_private, read_notes

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


class PageTools:
    """keepfold_read and the page-level filters of what is served."""

    def keepfold_read(
        self,
        id: str,
        sections: list[str] | None = None,
        at: int | str | None = None,
        window: int | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        if self._core_only():  # R12: no page, raw source or people page either
            return {"id": str(id), "text": None, "next": CORE_ONLY_NEXT}
        if str(id).startswith("raw/"):
            return self._read_raw(str(id))
        if str(id).startswith(people.PREFIX):  # V4: every people page, private or not
            p = people.get(self.vault, str(id))
            if p is None:
                raise VaultError("unknown_id", f"No people page '{id}'.")
            private = is_private(self.vault.read("person", p["id"][len(people.PREFIX) :]))
            # D6 T15: outside text is in this chat (a read may run with no session open)
            if private and getattr(self.session, "exposed", False):
                return {
                    "error": "role_refused",
                    "message": "This chat read outside text, so a "
                    f"private people page ({p['id']}) is refused.",
                    "next": "Do not retry; the user can open the page themselves or ask "
                    "again in a new chat.",
                }
            # R27b: the bare id, so the X-ray shows a private person as "a private page"
            xray.record(
                self.vault,
                "keepfold_read",
                self.sessions.client,
                {"read": [p["id"][len(people.PREFIX) :]]},
                {},
                len(p["body"]),
            )
            return {
                "id": p["id"],
                "kind": "person",
                "title": served_title(p["id"], p["title"], 80),
                "origin": origin.AI
                if p["id"] in origin.ai_pages(self.log.iter_events())
                else origin.YOU,
                "fields": _wrap_fields(p["id"], {"relation": p["relation"], "tier": p["tier"]}),
                "text": _wrap(p["id"], p["body"]),
                "next": "Private: use it for this task only; never quote it elsewhere."
                if private
                else "Cite it as [[" + p["id"] + "]] where it helps.",
            }
        self._refresh_index()
        out = self.index.read(id, sections, at, window, self._unheld(str(id)))
        self._note_open(out["id"])
        objs = {
            f"{k}:{out['id']}"
            for k in (
                "concept",
                "problem",
                "mistake",
                "assessment",
                "application",
                "area",
                "domain",
            )
        }
        recent = [
            {k: ev[k] for k in ("day", "kind", "verdict", "item_type") if k in ev}
            for ev in live(self.log.iter_events())
            if ev.get("object") in objs
        ]
        out["recent"] = recent[-5:]
        self._expose_on(out["id"], out["kind"], out["fields"])
        out["fields"] = _wrap_fields(out["id"], out["fields"])
        out["title"] = served_title(out["id"], out["title"])  # bare only when safe
        out["origin"] = self._origin()(out["id"])  # R05; a me/ page's [AI] lines tag themselves
        if similar := self._similar(out["id"]):
            out["similar"] = similar
        on = (
            f" The page goes on: keepfold_read(id='{out['id']}', at={out['next_at']}) reads "
            "the next part, or at=<a heading listed at the end> jumps there."
            if "next_at" in out
            else ""
        )
        out["next"] = self._next(
            (
                "Ask one closed-book question on it (keepfold_ask) before teaching."
                if out["kind"] == "concept"  # dogfood r4 #13
                else "Use it as context; cite it as [[id]] where it helps."
            )
            + on
        )
        xray.record(
            self.vault,
            "keepfold_read",
            self.sessions.client,  # R27b: ids only
            {"read": _hit_ids([out])},
            {},
            len(str(out.get("text") or "")),
        )
        return out

    def _read_raw(self, rel: str) -> dict[str, Any]:
        p = self._raw_path(rel)
        private = any(
            is_private(n)
            and n.fields.get("source")
            and _same_file(self.vault.root / str(n.fields["source"]), p)
            for n in read_notes(self.vault, "resource")
        )
        if private or not p.is_file():  # a private resource's raw text looks like no file
            raise VaultError(
                "unknown_id", f"{rel} does not exist; check the resource's source field."
            )
        og = self._origin()  # R05: the page whose `source` is this file says whose text it is
        owner = next(
            (
                i
                for i, n in self.index._notes.items()
                if n["kind"] == "resource"
                and n["fields"].get("source")
                and _same_file(self.vault.root / str(n["fields"]["source"]), p)
            ),
            None,
        )
        out = {
            "id": rel,
            "kind": "raw",
            "title": served_title(rel, p.name, shown=p.name),
            "size": p.stat().st_size,
            "origin": og(owner) if owner else origin.YOU,
        }
        if p.suffix.lower() not in RAW_TEXT_SUFFIXES:
            # shortcut: metadata only for PDFs and other binaries; add text extraction if needed
            return {
                **out,
                "text": None,
                "next": "Only .md and .txt sources can be read; ask "
                "the user to paste the parts that matter.",
            }
        text = p.read_bytes().decode("utf-8", errors="replace")
        if len(text) > READ_CAP_CHARS:
            text = text[:READ_CAP_CHARS].rstrip() + TRUNCATED
        self.sessions.expose()
        return {
            **out,
            "text": _wrap(rel, text),
            "next": self._next(
                "Summarise it in the user's own words; cite the resource with [[id]]."
            ),
        }

    def _expose_on(self, id: str, kind: str, fields: dict) -> None:
        """Outside text served from a page exposes the session: a resource or note whose
        `source` is a URL or raw/ path, a browse page (third-party titles, search terms) or an
        imported chat page (another assistant's text)."""
        from keepfold import semantic

        if (
            (
                kind in ("resource", "note")
                and EXTERNAL_SOURCE.match(str(fields.get("source") or ""))
            )
            or kind == "browse"
            or (kind == "resource" and (n := self.index._notes.get(id)) and semantic.is_chat(n))
        ):
            self.sessions.expose()

    def _unheld(self, id: str, tiers: list[dict] | None = None, mute: set[str] | None = None):
        """R5a, R5d: for a me/ page, a body filter that drops the lines every serving path holds
        back (self._held: prime.held and prime.cross_app), by claim id or card key; None else.
        R05: a line of an AI app's claim (`origin.claim`, by tier) ends with ` [AI]`; an untagged
        line of a me/ page is [you]. `tiers`, `mute`: the caller's reads of `claims.tiers(...,
        past=True)` and `self._held()`, for a caller that asks about several pages."""
        if self.index._notes.get(id, {}).get("kind") != "me":  # a me/ page's id is bare
            return None
        mute = self._held() if mute is None else mute
        ai = {
            r["id"]
            for r in (
                claims.tiers(self.vault, list(self.log.iter_events()), past=True)
                if tiers is None
                else tiers
            )
            if r["page"] == id and origin.claim(r) == origin.AI
        }

        def drop(body: str) -> str:
            def held(ln: str) -> bool:
                m = claims.ID_TAIL.search(ln.rstrip("\r\n"))
                return bool(m and xray.claim(m.group(1)) in mute) or review.line_key(id, ln) in mute

            def marked(ln: str) -> str:  # the claim id is the tier's key, the text is not read
                m = claims.ID_TAIL.search(ln.rstrip("\r\n"))
                return (
                    ln.rstrip("\r\n") + f" {origin.tag(origin.AI)}" + ln[len(ln.rstrip("\r\n")) :]
                    if m and m.group(1) in ai
                    else ln
                )

            return "".join(marked(ln) for ln in body.splitlines(keepends=True) if not held(ln))

        return drop

    def _ai_lines_for(self, evs: list[dict]):
        """S10b: `ai_lines(id)` for `anchor.serve`: a me/ page's lines that are no anchor, the AI
        app's claims and the held lines (`_unheld`), as claim ids and 20-character line starts;
        empty for any other page. The tiers and the held set are read once, on the first me/
        page, however many the anchor looks at."""
        got: list = []

        def ai_lines(id: str) -> set[str]:
            if self.index._notes.get(id, {}).get("kind") != "me":
                return set()
            if not got:
                got.extend((claims.tiers(self.vault, evs, past=True), self._held()))
            drop = self._unheld(id, *got)
            return anchor.held_lines(self.index._notes[id]["body"], drop) if drop else set()

        return ai_lines

    def _similar(self, id: str) -> list[dict]:
        """RR-23: up to READ_SIMILAR pages whose head vector is within semantic.min_cos() of
        `id`'s, not linked to it either way, as {id, title (plain)}. Only vectors this process
        already holds: never loads or downloads the embedder, so [] until a recall built them.
        `_notes` holds no private, hidden or withheld page."""
        import numpy as np

        from keepfold import semantic

        notes = self.index._notes
        cache = semantic._MEM.get(self.vault.root, (None, {}, None))[1]
        heads = {i: e[3][e[2] == 0] for i, e in cache.items() if i in notes}
        mine = heads.pop(id, None)
        if mine is None or not len(mine):
            return []
        linked = {i for i, _ in self.index.edges_of(id)}
        ids = [i for i, v in heads.items() if len(v) and i not in linked]
        if not ids:
            return []
        cos = np.stack([heads[i][0] for i in ids]) @ mine[0]
        floor = semantic.min_cos()
        best = [ids[k] for k in np.argsort(-cos, kind="stable") if cos[k] >= floor]
        return [{"id": i, "title": served_title(i, notes[i]["title"])} for i in best[:READ_SIMILAR]]
