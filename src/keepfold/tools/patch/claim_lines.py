"""What a patch does with a claim line of a me/ page: the proposal that waits for the
user's Approve, settling a new line against the live ones, its authorship tier, the plans that rest
on it, and the section headings a write may need. Mixin of `PatchTools`."""

from __future__ import annotations

import re
from typing import Any

from keepfold import (
    access,
    cascade,
    claims,
    planner,
    review,
    voice,
)
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.tools.hints import HELD_NEXT, MORE_NEXT
from keepfold.tools.host import ToolHost
from keepfold.unconfirmed import UNCONFIRMED
from keepfold.vault import Pending, VaultError, invalid, is_private, scan_secrets


class ClaimLines(ToolHost):
    """Claim lines: proposals, settling, tiers and sections."""

    def _propose(self, text: str, heading: str = UNCONFIRMED, page: str | None = None) -> None:
        """Append one line under `heading` (default `## About me (unconfirmed)`) in inbox.md
        (created if missing)."""
        scan_secrets(text)
        claims.check(text, page)  # every waiting line is an about-me line or a teaching rule

        def add(page: str) -> str:  # reruns on the reread page if the owner edited it
            lines = page.rstrip("\n").split("\n")
            if heading not in lines:
                lines += ["", heading]
            at = lines.index(heading) + 1
            while at < len(lines) and not lines[at].startswith("#"):
                at += 1
            while lines[at - 1].strip() == "" and lines[at - 1] != heading:
                at -= 1  # keep the blank line before the next heading
            lines.insert(at, text)
            return "\n".join(lines) + "\n"

        self.vault.update_text(self.vault.root / "inbox.md", add, "# Inbox\n")

    def _pending(self, record, shas: dict[str, str] | None = None) -> Pending:
        """A claim write whose change event goes before its page (`Vault._mutate(pending=...)`):
        `record()` builds the change record when it is sent; `shas` is claim id ->
        `claims.line_sha` of its new line, which the edit may set later. Sending raises when the
        event cannot be appended, so nothing is written then."""

        def emit() -> None:
            pending.record = record()
            self.sessions.persist_first(pending.record, pending.event_id, pending.shas)

        pending = Pending(self.log.new_id(self._now()), emit, shas or {})
        return pending

    def _note_claim(self, pending: Pending | None, build, changed: bool = True) -> str:
        """Count a claim write in the session (`sessions.note`): with its `pending` event sent
        the record is that event's; else `build()` makes it."""
        sent = pending is not None and pending.sent is not None
        change = pending.record if sent else build()
        return self.sessions.note("patched", change=change if changed else None, written=sent)

    def _unpropose(self, text: str) -> None:
        """A confirmed line no longer waits under `## About me (unconfirmed)` in inbox.md."""
        with self.vault.lock():  # reentrant
            try:
                inbox, _ = claims.unpropose(self._raw("inbox.md"), text)
            except VaultError:
                return  # it was never proposed
            self.vault.write_text(self.vault.root / "inbox.md", inbox)

    def _settle_new(
        self,
        page: str,
        target: str,
        text: str,
        day: str,
        *,
        confirmed: bool,
        clicked: bool,
        update: dict | None,
        sup: list | None,
    ) -> dict:
        """At write time, `review.settle` over the live lines plus the line about to be
        written to me/<page> (with its `update_of` guess or `supersedes` as a recorded pair).
        {lost: the result to return, nothing written} when the new line is the one to retire
        (a near-copy of a line that stays, or a guess that clashes with the user's own line);
        else {retire: [{retire, why}] the live lines it replaces}. A private page: nothing."""
        if page in review._private(self.vault):
            return {"retire": []}
        events = list(self.log.iter_events())
        rows = review.live_rows(self.vault, events, day)
        new = {
            "page": page,
            "id": "c-new00",
            "section": target,
            "line_no": 1 << 30,
            "text": " ".join(text.split()).removeprefix("- "),
            "day": day,
            "tier": self._tier(confirmed, clicked)["tier"],
        }
        pairs = {
            **({"update_of": {"page": update["page"], "claim": update["id"]}} if update else {}),
            **({"supersedes": sup} if sup else {}),
        }
        if pairs:
            events.append(
                {
                    "kind": "change",
                    "id": "new",
                    "payload": {"change": {"id": page, "claim": new["id"], **pairs}},
                }
            )
        plan = review.settle(
            [*rows, new], events, review.known_texts(self.vault), self._tidy_done()
        )["retire"]
        lost = next((x for x in plan if x["retire"] is new), None)
        if lost is None:
            return {"retire": [x for x in plan if x["keep"] is new]}
        return {"lost": self._lost_result(lost)}

    def _lost_result(self, lost: dict) -> dict:
        """The result of a new claim line that `review.settle` retires in favour of the line
        `lost["keep"]`: nothing is written."""
        keep = self._line_ref(lost["keep"])
        # a guessed `update` pair agrees (an opposite one is settled as `opposite`): a near-copy
        if lost["why"] in ("opposite", "supersedes"):
            return {
                "changed": False,
                "clashes_with": keep,
                "summary": f"not saved: it clashes with the user's own line ^{keep['id']} on "
                f"{keep['page']}",
                "next": "Not saved: it clashes with a line the user gave. Ask them in one "
                "question whether that changed; on yes, keepfold_patch it again with "
                f"user_confirmed=true and supersedes=['{keep['id']}'].",
            }
        if (s := self.sessions.current) is not None:  # the kept line came back
            chat = self._chat[0] if self._chat else None
            review.reinforce(
                self.log,
                s.id,
                lost["keep"]["page"],
                lost["keep"]["id"],
                self.sessions.client,
                chat=chat,
            )
        return {
            "changed": False,
            "duplicate_of": keep,
            "summary": f"not saved: {keep['page']} already says this (^{keep['id']})",
            "next": "Already saved; go on." + self._next(MORE_NEXT),
        }

    def _proposed_supersedes(self, page: str, text: str) -> list[dict] | None:
        """The `supersedes` of the latest proposal of `text` for me/<page>, its lines
        still live; None when it named none. Approve writes the pair the proposal named."""
        h, sup = review.text_hash(text), None
        voided = {e.get("ref") for e in self.log.iter_events() if e.get("kind") == "void"}
        for e in self.log.iter_events():
            pl = e.get("payload") if e.get("kind") == "change" else None
            c = pl.get("change") if isinstance(pl, dict) else None
            if (
                isinstance(c, dict)
                and c.get("tool") == "propose"
                and c.get("id") == page
                and c.get("hash") == h
                and e.get("id") not in voided
            ):
                sup = c.get("supersedes") if isinstance(c.get("supersedes"), list) else None
        live = {
            (r["page"], r["id"])
            for r in claims.rows(self.vault)
            if claims.is_live(r, local_day(self._now()))
        }
        sup = [
            s for s in sup or () if isinstance(s, dict) and (s.get("page"), s.get("claim")) in live
        ]
        return sup or None

    def _rests(self, page: str, olds: list[str], new: str | None) -> dict[str, Any]:
        """The change's `rests` when lines `olds` (claim ids) of me/<page> change into `new`
        (None: retired): the active plans a loaded model puts on them (cascade.guess) under
        cascade.RULE; {} for another page or nothing guessed."""
        if page not in cascade.PAGES:
            return {}
        rows = claims.rows(self.vault)
        text = {r["id"]: claims.bare(r["text"]) for r in rows if r["page"] == page}
        tracks = {
            n.id: f"{n.fields.get('title') or n.id}: {n.fields.get('summary') or ''}"
            for n in self.vault.iter_notes("track")
            if not is_private(n) and not planner.ended(n)
        }
        on = {
            o: ids
            for o in olds
            if o in text
            and (ids := cascade.guess(text[o], claims.bare(new) if new else None, rows, tracks))
        }
        return {"rests": {"rule": cascade.RULE, "on": on}} if on else {}

    def _held_command(self, out: dict[str, Any], text: str) -> dict[str, Any]:
        """`out` with HELD_NEXT first in its `next` when the claim line it names is held
        for a command to run (review.unsafe_lines); text with no command costs nothing."""
        ids = out.get("claim")
        ids = set(ids) if isinstance(ids, list) else {ids} if ids else set()
        if (
            ids
            and claims.command(text)
            and ids
            & {
                x["id"]
                for x in review.unsafe_lines(self.vault, self.log.iter_events())
                if x.get("command")
            }
        ):
            out["next"] = HELD_NEXT + out["next"]
        return out

    def _line_ref(self, r: dict) -> dict:
        """A claim row as a result names it: {id, page, text} with the text wrapped, or no text
        for a page outside this client's scopes."""
        page, scopes = r["page"], self._scopes()  # `page` is the id keepfold_read takes
        ok = scopes is None or (page not in access.SECTIONED and access.scope_page(scopes, page))
        return {"id": r["id"], "page": page, **({"text": _wrap(page, r["text"])} if ok else {})}

    def _tier(self, confirmed: bool, clicked: bool = False) -> dict[str, str]:
        """The server-computed authorship tier of a claim this session writes; with a yes,
        idea 11's `confirm`: `clicked` in Keepfold's own dialog or the Keepfold app, else `relayed`
        by the model. An app click has no model in between, so no exposure either."""
        app = self.app_clicks
        out = {
            "tier": "exposed"
            if self.live_session.exposed and not app
            else "confirmed"
            if confirmed
            else "agent"
        }
        if confirmed:
            out["confirm"] = "clicked" if clicked or app else "tagged" if self.tagged else "relayed"
        return out

    def _portrait_section(self, month: str) -> None:
        """me/portrait.md gets its `## YYYY-MM` heading on first use (no other page does this)."""
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise invalid("A portrait section is named YYYY-MM, e.g. 2026-11.")

        def add(t: str) -> str:  # an owner's edit made meanwhile is reread, not lost
            return t if f"## {month}" in t.splitlines() else t.rstrip("\n") + f"\n\n## {month}\n"

        self.vault.update_text(self.vault.path_for("me", "portrait"), add, "# Portrait\n")

    def _voice_section(self, audience: str) -> None:
        """Me/voice.md gets its `## <audience>` heading on first use, before `## Past`."""
        if audience != "Everyone":
            voice.check_audience(audience)
        self._ensure_section("voice", audience, "# How I write\n")

    def _ensure_section(
        self,
        page: str,
        heading: str,
        new: str = "",
        kind: str = "me",
        before=("## Past", "## Not me"),
    ) -> None:
        """<kind>/<page> (me/ by default) gets its `## <heading>` on first use, before the
        first `before` heading, else at the end."""
        if not heading.strip() or "\n" in heading or heading.startswith("#"):
            raise invalid("target must be a one-line section name.")
        heading = heading.strip()

        def add(text: str) -> str:  # reruns on the reread page if the owner edited it
            nl = "\r\n" if "\r\n" in text else "\n"
            lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
            if f"## {heading}" in lines:
                return text
            at = next((i for i, ln in enumerate(lines) if ln in before), None)
            if at is None:
                lines += ["", f"## {heading}"]
            else:
                lines[at:at] = [f"## {heading}", ""]
            return nl.join(lines) + nl

        self.vault.update_text(self.vault.path_for(kind, page), add, new)
