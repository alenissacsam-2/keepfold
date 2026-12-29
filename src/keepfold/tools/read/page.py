"""keepfold_read: one page, a raw source or a people page, and what every serving path
holds back from a me/ page. Mixin of `ReadTools`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from keepfold import (
    anchor,
    claims,
    origin,
    people,
    review,
    unlock,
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
from keepfold.tools.hints import CORE_ONLY_NEXT, HELD_NEXT
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    EXTERNAL_SOURCE,
    RAW_TEXT_SUFFIXES,
    READ_SIMILAR,
)
from keepfold.vault import VaultError, is_private, read_notes

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


class PageTools(ToolHost):
    """keepfold_read and the page-level filters of what is served."""

    def keepfold_read(
        self,
        id: str,
        sections: list[str] | None = None,
        at: int | str | None = None,
        window: int | None = None,
        *,
        reveal: bool = False,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Read one page (or a part of it: `sections`, or a window around `at`), a raw source
        (`raw/...`) or a people page, with its fields, origin and what came of it recently. A
        problem's Solution is held until an attempt; `reveal` releases it and logs that."""
        if self._core_only():  # no page, raw source or people page either
            return {"id": str(id), "text": None, "next": CORE_ONLY_NEXT}
        if str(id).startswith("raw/"):
            return self._read_raw(str(id))
        if str(id).startswith(
            people.PREFIX
        ):  # a private one never gets here from an AI app (the gate)
            return self._read_person(str(id))
        self._refresh_index()
        held = self._answer_held(str(id))
        if held and reveal:
            self._log_revealed(str(id))
            held = False
        if held:
            self._refuse_held_sections(sections, at)
        out = self.index.read(
            id, sections, at, window, unlock.without_held if held else self._unheld(str(id))
        )
        if held:
            self._hold_problem(out)
        self._note_open(out["id"])
        out["recent"] = self._recent_events(out["id"])
        self._expose_on(out["id"], out["kind"], out["fields"])
        out["fields"] = _wrap_fields(out["id"], out["fields"])
        out["title"] = served_title(out["id"], out["title"])  # bare only when safe
        out["origin"] = self._origin()(out["id"])  # a me/ page's [AI] lines tag themselves
        if similar := self._similar(out["id"]):
            out["similar"] = similar
        out["next"] = (HELD_NEXT if held else "") + self._read_next(out)
        xray.record(
            self.vault,
            "keepfold_read",
            self.sessions.client,  # ids only
            {"read": _hit_ids([out])},
            {},
            len(str(out.get("text") or "")),
        )
        return out

    def _answer_held(self, id: str) -> bool:
        """Is the answer of problem page `id` (its Solution, rubric and past mistakes) held from
        this call? Only a problem page that has a Solution or Rubric, served to an AI app over
        MCP (the owner's own reads in the Keepfold app and the CLI are never held), and only
        until this session has attempted the problem or revealed it."""
        n = self.index._notes.get(id)
        if (
            n is None
            or n["kind"] != "problem"
            or not self.over_mcp
            or self.app_clicks
            or self.role != "owner"
            or not unlock.is_held(n["body"])
        ):
            return False
        if self.session is None:  # no session yet: no attempt either
            return True
        return not unlock.released(live(self.log.iter_events(self.session.id)), id)

    def _log_revealed(self, id: str) -> None:
        """Write the `revealed` event of a "just tell me" read; a read opens no session, so
        one is opened here as a write would (ambient)."""
        if self.session is None:
            self.session = self.sessions.start("ambient")
            self._reset()
        self._append("log", {"payload": {"kind": unlock.REVEALED, "page": id}})

    def _refuse_held_sections(self, sections: list[str] | None, at: int | str | None) -> None:
        """A read that asks for a held heading by name gets the reason, not "no such heading"."""
        names = [*(sections or []), *([at] if isinstance(at, str) and not at.isdigit() else [])]
        if any(unlock.is_held_heading(h) for h in names):
            raise VaultError("ask_first", HELD_NEXT.strip())

    def _unlock_hits(self, hits: list[dict]) -> list[dict]:
        """`hits` with the snippet of a held problem page left empty (a match inside its
        Solution would show it), and that of a me/ page left empty when it quotes a held line."""
        return [
            {**h, "snippet": ""}
            if h.get("kind") == "problem" and self._answer_held(h["id"]) or self._quotes_held(h)
            else h
            for h in hits
        ]

    def _quotes_held(self, h: dict) -> bool:
        """Does a me/ hit's snippet (cut mid-line, so by words) sit inside a line `_unheld`
        removes? Lines it only marks [AI] are not held."""
        if h.get("kind") != "me" or not h.get("snippet") or not (drop := self._unheld(h["id"])):
            return False
        body, tag = self.index._notes[h["id"]]["body"], f" {origin.tag(origin.AI)}"
        kept = {ln.removesuffix(tag) for ln in drop(body).splitlines()}
        shown = " ".join(re.sub("[\x01\x02…]", " ", h["snippet"]).lower().split())
        held = [
            " ".join(claims.bare(ln).lower().split()) for ln in body.splitlines() if ln not in kept
        ]
        # a snippet may also run over a line's end into the next, so its start counts too
        return bool(shown) and any(shown in ln or len(ln) >= 8 and ln[:20] in shown for ln in held)

    @staticmethod
    def _hold_problem(out: dict[str, Any]) -> None:
        """Take a held problem's past mistakes out of a read's answer (its text is cut already)."""
        out["fields"].pop("mistakes", None)
        out["neighbours"]["mistakes"] = []

    def _read_person(self, id: str) -> dict[str, Any]:
        """A people page: refused when private and this chat read outside text."""
        p = people.get(self.vault, id)
        if p is None or not self._may_read_person(id):  # one answer for gone and not in its space
            raise VaultError("unknown_id", f"No people page '{id}'.")
        private = is_private(self.vault.read("person", p["id"][len(people.PREFIX) :]))
        # outside text is in this chat (a read may run with no session open)
        if private and getattr(self.session, "exposed", False):
            return {
                "error": "role_refused",
                "message": "This chat read outside text, so a "
                f"private people page ({p['id']}) is refused.",
                "next": "Do not retry; the user can open the page themselves or ask "
                "again in a new chat.",
            }
        # the bare id, so the X-ray shows a private person as "a private page"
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

    def _recent_events(self, page_id: str) -> list[dict[str, Any]]:
        """The last five events about a learning object `page_id` names: day, kind, verdict."""
        objs = {
            f"{k}:{page_id}"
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
        return recent[-5:]

    def _read_next(self, out: dict[str, Any]) -> str:
        """`next` for a page read: ask a closed-book question on a concept (before teaching),
        else use it as context; a page cut short says how to read on."""
        on = (
            f" The page goes on: keepfold_read(id='{out['id']}', at={out['next_at']}) reads "
            "the next part, or at=<a heading listed at the end> jumps there."
            if "next_at" in out
            else ""
        )
        return self._next(
            (
                "Ask one closed-book question on it (keepfold_ask) before teaching."
                if out["kind"] == "concept"  # dogfood r4 #13
                else "Use it as context; cite it as [[id]] where it helps."
            )
            + on
        )

    def _read_raw(self, rel: str) -> dict[str, Any]:
        """A raw source (`raw/...`) a resource page names: its text if it is .md or .txt, else
        only its size. The text is outside text, so the session is exposed."""
        self._refresh_index()  # `_raw_owner` looks among the pages this client may see
        p = self._raw_path(rel)
        owner = self._raw_owner(p)
        # a page it may not see names no owner here: the file's own folder decides (its spaces)
        unseen = owner is None and not self._may_read_page(rel)
        private = unseen or any(
            is_private(n)
            and n.fields.get("source")
            and _same_file(self.vault.root / str(n.fields["source"]), p)
            for n in read_notes(self.vault)  # any kind may name a source (add's fields.source)
        )
        if private or not p.is_file():  # a private resource's raw text looks like no file
            raise VaultError(
                "unknown_id", f"{rel} does not exist; check the resource's source field."
            )
        og = self._origin()  # the page whose `source` is this file says whose text it is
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
        # UTF-8 takes at most 4 bytes a character, so this many bytes decode to more than the cap
        # whenever the file is longer; a huge raw file is never read whole
        with p.open("rb") as f:
            text = f.read(READ_CAP_CHARS * 4 + 4).decode("utf-8", errors="replace")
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

    def _raw_owner(self, path) -> str | None:
        """The id of the resource page whose `source` is the raw file `path`."""
        return next(
            (
                i
                for i, n in self.index._notes.items()
                if n["kind"] == "resource"
                and n["fields"].get("source")
                and _same_file(self.vault.root / str(n["fields"]["source"]), path)
            ),
            None,
        )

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
        """For a me/ page, a body filter that drops the lines every serving path holds
        back (self._held: prime.held and prime.cross_app), by claim id or card key; for a problem
        page, one that drops its held answer (unlock.py); None else.
        A line of an AI app's claim (`origin.claim`, by tier) ends with ` [AI]`; an untagged
        line of a me/ page is [you]. `tiers`, `mute`: the caller's reads of `claims.tiers(...,
        past=True)` and `self._held()`, for a caller that asks about several pages."""
        kind = self.index._notes.get(id, {}).get("kind")
        if kind == "problem":  # its answer, until an attempt
            return unlock.without_held if self._answer_held(id) else None
        if kind != "me":  # a me/ page's id is bare
            return None
        mute = self._held() if mute is None else mute
        if tiers is None:
            tiers = claims.tiers(self.vault, list(self.log.iter_events()), past=True)
        mine = [r for r in tiers if r["page"] == id]
        ai = {r["id"] for r in mine if origin.claim(r) == origin.AI}
        # a line with no ^id has a derived claim id (claims.make_id): a held one goes by its words
        held_words = {claims.norm(r["text"]) for r in mine if xray.claim(r["id"]) in mute}

        def drop(body: str) -> str:
            def held(ln: str) -> bool:
                if m := claims.ID_TAIL.search(ln.rstrip("\r\n")):
                    return xray.claim(m.group(1)) in mute or review.line_key(id, ln) in mute
                return review.line_key(id, ln) in mute or claims.norm(ln) in held_words

            def marked(
                ln: str,
            ) -> str:  # the claim id is the tier's key, the text is not read
                m = claims.ID_TAIL.search(ln.rstrip("\r\n"))
                return (
                    ln.rstrip("\r\n") + f" {origin.tag(origin.AI)}" + ln[len(ln.rstrip("\r\n")) :]
                    if m and m.group(1) in ai
                    else ln
                )

            return "".join(marked(ln) for ln in body.splitlines(keepends=True) if not held(ln))

        return drop

    def _ai_lines_for(self, evs: list[dict]):
        """`ai_lines(id)` for `anchor.serve`: a me/ page's lines that are no anchor, the AI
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
        """Up to READ_SIMILAR pages whose head vector is within semantic.min_cos() of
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
