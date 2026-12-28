"""The claim operations behind keepfold_patch's revise, retire and reject, and the
Keepfold app's own Review clicks (dismiss, remove, approve a decision, keep both, resume). Mixin of
`PatchTools`; an app click is the user's own act, so the model never reaches those."""

from __future__ import annotations

from typing import Any

from keepfold import (
    claims,
    loops,
    reconsolidate,
    review,
)
from keepfold.events import local_day
from keepfold.tools.hints import MORE_NEXT
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import CONFIRM_PAGES
from keepfold.vault import Pending, invalid, scan_secrets


def _check_until(until: str | None, day: str) -> None:
    """`until` (None: none) is a YYYY-MM-DD that is not after today (`day`)."""
    if until is not None and not (
        isinstance(until, str) and len(until) == 10 and loops.parse_day(until) and until <= day
    ):
        raise invalid("until must be YYYY-MM-DD, not after today.")


class ReviewClicks(ToolHost):
    """Claim operations and the app's Review clicks."""

    def _claim_op(
        self,
        nid: str,
        op: str,
        target: str,
        text: str,
        confirmed: bool,
        *,
        until: str | None = None,
        clicked: bool = False,
        window: dict | None = None,
    ) -> dict[str, Any]:
        """Revise or retire a live claim (`target` its id), or reject a proposed line
        (`target` its text) into `## Not me`. `until` dates the `## Past` line. `window` ({chat,
        faded}): the revise reconsolidates a line this chat was served, so its change event is
        `op: reconsolidate` and names them."""
        if not target.strip():
            raise invalid(
                f"{op} needs target: "
                + ("the proposed line's text." if op == "reject" else "the claim id (^c-…).")
            )
        day = local_day(self._now())
        _check_until(until, day)
        line = self._revised_line(nid, op, text, confirmed, day)
        claim, kept, pend = None, None, None

        def record(claim, line, kept) -> dict[str, Any]:
            return self._claim_change(
                nid,
                op,
                target,
                confirmed=confirmed,
                clicked=clicked,
                window=window,
                claim=claim,
                line=line,
                kept=kept,
            )

        with self.vault.lock():
            if op == "reject":
                self._reject_line(nid, target, day)
            else:
                claim, line, kept, pend = self._move_to_past(
                    nid, op, target, day, until=until, line=line, record=record
                )
        hint = self._note_claim(pend, lambda: record(claim, line, kept))
        return {
            "changed": True,
            **({"claim": claim} if claim else {}),
            "summary": f"{op} {target!r} on me {nid}",
            "next": self._next(MORE_NEXT) + hint,
        }

    def _claim_change(
        self,
        nid: str,
        op: str,
        target: str,
        *,
        confirmed: bool,
        clicked: bool,
        window: dict | None,
        claim: str | None,
        line: str | None,
        kept: tuple[dict, str | None] | None,
    ) -> dict[str, Any]:
        """The session's record of a revise, retire or reject (`_claim_op`): the claim line
        written or retired, its tier, what it rests on, and a conflict card's kept line."""
        change = {"tool": "patch", "id": nid, "kind": "me", "op": op, "target": target}
        if window:
            change.update(op=reconsolidate.OP, **window)
        if kept:
            change.update(self._stamp_since(*kept))
        if line is not None and nid in review.GUARDED:  # the revised line Keepfold wrote
            change["lines"] = [review.line_hash(f"- {claims._ANY_ID.sub('', line)}")]
        if claim:
            change.update(claim=claim, **self._tier(confirmed, clicked))
        if op in ("revise", "retire"):
            change.update(self._rests(nid, [target.strip().lstrip("^")], line))
        if self.app_clicks:
            change["confirm"] = "clicked"
        return change

    def _revised_line(self, nid: str, op: str, text: str, confirmed: bool, day: str) -> str | None:
        """The new wording of a revise (None for the other operations): one line, no secret,
        and on a page that holds confirmed lines only with the user's yes."""
        if op != "revise":
            return None
        line = " ".join(text.split()).removeprefix("- ")
        if not line:
            raise invalid("revise needs text: the new wording.")
        if nid in CONFIRM_PAGES:
            if not confirmed:
                raise invalid(f"revise on me/{nid} needs user_confirmed=true; ask the user first.")
            line += f" (confirmed {day})"
        scan_secrets(line)
        return line

    def _reject_line(self, nid: str, target: str, day: str) -> None:
        """A proposed line leaves inbox.md and goes under `## Not me` of me/<nid>."""
        inbox, said = claims.unpropose(self._raw("inbox.md"), target)
        self.vault._mutate(
            self.vault.path_for("me", nid), lambda t: claims.add_not_me(t, said, day)
        )
        self.vault.write_text(self.vault.root / "inbox.md", inbox)

    def _move_to_past(
        self,
        nid: str,
        op: str,
        target: str,
        day: str,
        *,
        until: str | None,
        line: str | None,
        record=None,
    ) -> tuple[str, str | None, tuple[dict, str | None] | None, Pending | None]:
        """Move the live claim `target` of me/<nid> to `## Past`, with the revised `line` in its
        place (None: a retire). (its claim id, the line it left, the conflict card's line that
        stays, and for a revise the `Pending` whose event `record(claim, line, kept)` made went
        out before the page: the new line must not read as the user's after a crash)."""
        kept = None
        if op == "retire" and self.sessions.stamp.get("card") == "conflict":
            kept = self._kept_by_click(nid, target, day)  # before it goes
        moved: dict[str, Any] = {}
        pending = None
        if op == "revise" and record is not None:
            pending = self._pending(lambda: record(moved["id"], moved["line"], kept))

        def edit(t: str) -> str:
            moved["line"] = self._with_since(t, nid, target, line=line, day=day, until=until)
            new, moved["id"] = claims.move_to_past(
                t, nid, target, day, moved["line"], until, link=kept[0]["id"] if kept else None
            )
            if pending is not None and moved["line"] is not None:  # a revise always has its line
                pending.shas = {moved["id"]: claims.line_sha(moved["line"])}
            return new

        self.vault._mutate(self.vault.path_for("me", nid), edit, pending=pending)
        return moved["id"], moved["line"], kept, pending

    @staticmethod
    def _with_since(
        text: str, nid: str, target: str, *, line: str | None, day: str, until: str | None
    ) -> str | None:
        """`line`, a revise's new wording, with ` (since DAY)` when it replaces the live claim
        `target` of page `text`: the day what it replaces began, or the day it closed (`until`)."""
        if line is None:  # a retire: nothing replaces the claim
            return None
        old = next(
            (
                r
                for r in claims.parse(nid, text)
                if r["id"] == target.strip().lstrip("^") and r["status"] == "live"
            ),
            None,
        )
        if (
            old
            and not claims.since(line)
            and "(until" not in line
            and (s := review.since_for(old, {"text": line}, day, True))
        ):
            return f"{line} (since {until if until and s == day else s})"
        return line

    def _kept_by_click(self, page: str, target: str, day: str) -> tuple[dict, str | None] | None:
        """Keep first or second on a conflict card (the Review click's `card` stamp)
        retires the other line: (the card's line that stays, the since it gets:
        review.since_for, a guessed update's right line being the newer), or None when the
        retired line is on no shown card or on several."""
        events = list(self.log.iter_events())
        cid = target.strip().lstrip("^")
        hits = [
            (c, c["right"] if (c["left"]["page"], c["left"]["id"]) == (page, cid) else c["left"])
            for c in review.conflicts(
                review.live_rows(self.vault, events, day), events, review.known_texts(self.vault)
            )
            if (page, cid)
            in ((c["left"]["page"], c["left"]["id"]), (c["right"]["page"], c["right"]["id"]))
        ]
        if len(hits) != 1:
            return None
        c, keep = hits[0]
        old = c["left"] if keep is c["right"] else c["right"]
        newer = (keep is c["right"]) if c["why"] == "maybe_update" else None
        return keep, review.since_for(old, keep, day, newer)

    def _dismiss(self, page: str, section: str, text: str, waiting: bool = True) -> dict[str, Any]:
        """Plan 5a, the app's Dismiss on a page with no `## Not me` (the contract, the
        portrait): the waiting line leaves inbox.md and a `dismiss` change (its text's hash,
        never the text) keeps it from being proposed again (`review.dismissed`). Not `waiting`
        (a repeated correction, page `corrections`): only the change."""
        if not self.app_clicks:
            raise invalid("Dismiss is the Keepfold app's own action.")
        if waiting:
            with self.vault.lock():
                inbox, _ = claims.unpropose(self._raw("inbox.md"), f"{section}: {text}")
                self.vault.write_text(self.vault.root / "inbox.md", inbox)
        self.sessions.note(
            "patched",
            change={
                "tool": "dismiss",
                "id": page,
                "kind": "me",
                "op": "dismiss",
                "target": section,
                "hash": review.text_hash(text),
                "confirm": "clicked",
            },
        )
        return {"changed": True, "summary": f"dismissed a proposed line for me {page}"}

    def _remove_outside(self, page: str, key: str) -> dict[str, Any]:
        """The app's Remove on a line changed outside Keepfold that is no claim line (a
        contract line, a heading or other line on me/core or me/setup; a claim line is retired
        instead): the first line of me/<page> with card key `key` is deleted and a `remove`
        change recorded, so `keepfold undo` puts it back."""
        if not self.app_clicks:
            raise invalid("Remove is the Keepfold app's own action.")
        if page not in review.GUARDED:
            raise invalid(f"me/{page} is not a guarded page.")
        gone = []

        def drop(text: str) -> str:
            lines = text.splitlines(keepends=True)
            at = next(
                (
                    i
                    for i, ln in enumerate(lines)
                    if ln.strip() and review.line_key(page, ln) == key
                ),
                None,
            )
            gone[:] = [] if at is None else [at]
            return text if at is None else "".join(lines[:at] + lines[at + 1 :])

        self.vault.update_text(self.vault.path_for("me", page), drop)
        if not gone:
            raise invalid("That line is no longer on the page.")
        self.sessions.note(
            "patched",
            change={
                "tool": "remove",
                "id": page,
                "kind": "me",
                "op": "remove",
                "target": key,
                "confirm": "clicked",
            },
        )
        return {
            "changed": True,
            "summary": f"removed a line changed outside Keepfold from me {page}",
        }

    def _decide(self, title: str, fields: dict, hash: str) -> dict[str, Any]:
        """The app's Approve on a decision found in a commit subject: a decision page (as
        keepfold_add writes it) and a `decide` change holding the proposal's key, so the Review
        does not offer it again (more_sources.decision_proposals)."""
        if not self.app_clicks:
            raise invalid("Approve is the Keepfold app's own action.")
        out = self.keepfold_add("decision", title, fields=fields, force=True)
        self.sessions.note(
            "patched",
            change={
                "tool": "decide",
                "id": "decisions",
                "kind": "decision",
                "op": "decide",
                "target": out["id"],
                "hash": hash,
                "confirm": "clicked",
            },
        )
        return out

    def _keep_both(self, page: str, pair: str) -> dict[str, Any]:
        """Plan 5b, the app's Keep both on a conflict pair (`review.pair_key`): a `keep_both`
        change, so the Review stops showing the pair; neither line changes."""
        if not self.app_clicks:
            raise invalid("Keep both is the Keepfold app's own action.")
        self.sessions.note(
            "patched",
            change={
                "tool": "keep_both",
                "id": page,
                "kind": "me",
                "op": "keep_both",
                "pair": pair,
                "confirm": "clicked",
            },
        )
        return {"changed": True, "summary": "kept both lines"}

    def _resume(self, producer: str) -> dict[str, Any]:
        """The app's Resume on a paused Review producer (review.ledger): a `resume`
        change, after which its cards are offered again and its count starts over."""
        if not self.app_clicks:
            raise invalid("Resume is the Keepfold app's own action.")
        self.sessions.note(
            "patched",
            change={
                "tool": "resume",
                "id": "review",
                "kind": "review",
                "op": "resume",
                "producer": producer,
                "confirm": "clicked",
            },
        )
        return {"changed": True, "summary": f"resumed {producer} in Needs you"}
