"""What a revise of a claim line does by where the line stands: a line this chat was served is
open to it (reconsolidation, `keepfold.reconsolidate`), and a line the user gave that has held
for a while is not replaced by an AI app's guess however the chat reads. Mixin of `PatchTools`;
`PatchTool._reconsolidate` is the step that calls it."""

from __future__ import annotations

from typing import Any

from keepfold import claims, reconsolidate, review
from keepfold.events import local_day
from keepfold.review import facts
from keepfold.tools.limits import CONFIRM_PAGES

# the `next` of a revise that Keepfold saved beside the line instead, by why
HELD_BESIDE = {
    "outside": (
        "Not revised in place: this chat was not served that line, so Keepfold saved yours "
        "beside it as a guess (shown (ask)) and the user settles the pair in the Keepfold app. "
        "Say so in one line. "
    ),
    "stable": (
        "That line has held unchanged for a while, so Keepfold kept it and saved yours beside "
        "it as a guess (shown (ask)); the user settles the pair in the Keepfold app. If the "
        "user says it changed, patch revise again with user_confirmed=true. "
    ),
}


class Reconsolidation:
    """The reconsolidation window and the volatility rule of a revise."""

    def _reconsolidate(self, call: Any) -> None:
        """A revise of a live claim line the chat was served, about that line, opens as
        `call.window` (`{chat, faded}`). The user's own words (a yes, a click) revise any line,
        and a page that waits for a yes takes no guess. An AI app's guess revises in place only
        inside the window, and not a line of the user's that has held for a while: any other
        becomes a new line beside the old one, a guess that waits in the Review."""
        if call.op != "revise" or not call.claim_page:
            return
        day = local_day(self._now())
        events = list(self.log.iter_events())
        old = next(
            (
                r
                for r in claims.tiers(self.vault, events, today=day)
                if r["page"] == call.nid and r["id"] == call.target.strip().lstrip("^")
            ),
            None,
        )
        if old is None:  # not a live claim: the revise says so
            return
        name, served = self._chat_window()
        opened = reconsolidate.covers(served, call.nid, old["id"]) and reconsolidate.touches(
            old["text"], call.text
        )
        if why := self._hold_reason(call, old, opened, events, day):
            self._beside(call, old, why)
        elif opened:
            call.window = {"chat": name, "faded": self._faded_by(old["text"], call.text)}

    def _hold_reason(self, call: Any, old: dict, opened: bool, events: list, day: str) -> str:
        """Why an AI app's revise of `old` is saved beside it: "outside" (the window is not open)
        or "stable" (a line of the user's that has held unchanged for a while); "" for the
        user's own words (a yes with no click, //tag or logged turn behind it is the model's) and
        for a page that waits for a yes (its revise refuses a guess itself)."""
        if call.clicked or self.app_clicks or call.nid in CONFIRM_PAGES:
            return ""
        if call.user_confirmed and self._yes_evidenced(call):
            return ""
        if not opened:
            return "outside"
        return "stable" if review.owned(old) and claims.stable(old, events, day) else ""

    def _faded_by(self, old: str, new: str) -> list[str]:
        """The decisions that said the wording `old` and not `new`: a revise fades them."""
        self._refresh_index()
        return reconsolidate.fade_targets(self.index._notes, claims.bare(old), claims.bare(new))

    def _beside(self, call: Any, old: dict, why: str) -> None:
        """The revise becomes a line added under the old one's section, with the old line as the
        one it may update (`call.update`: the Review's pair): the old line stays live and served."""
        line = " ".join(call.text.split()).removeprefix("- ")
        call.op, call.target, call.until = "append_to_section", old["section"], None
        call.text, call.held = f"- {line}", why
        call.update = {
            "page": old["page"],
            "id": old["id"],
            "text": old["text"],
            "apart": facts.apart(old["text"], line),
        }
