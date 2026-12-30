"""keepfold_patch: change one page by an operation (append to a section, set a field,
check an item, revise, retire, reject, set topics). Mixin of `PatchTools`. Every write goes
through `keepfold.vault`, and what the AI app may write unconfirmed is decided here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, Literal

from keepfold import (
    access,
    chats,
    claims,
    forget_ask,
    loops,
    notme,
    planner,
    render,
    review,
)
from keepfold.events import local_day
from keepfold.tools.client import MCP_CALL
from keepfold.tools.confirm import _ask_click, _Yes
from keepfold.tools.framing import _pin_day, _update_of
from keepfold.tools.hints import HELD_NEXT, MORE_NEXT, SUPERSEDES_NEXT
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    APP_CARD_PAGES,
    CONFIRM_PAGES,
    PATCH_TARGET,
    PIN_KINDS,
    STEER_PAGES,
)
from keepfold.tools.patch.gates import NO_LOG_PAGES
from keepfold.tools.patch.reconsolidation import HELD_BESIDE
from keepfold.vault import Pending, VaultError, invalid

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context, ElicitationResult, Resolve

# what the AI app is told after it ticks a project's Done when item
ASK_TICK_NEXT = (
    "The tick reads (ask): the user agrees by removing it. Save what shows it is "
    "done with append_to_section. "
)

USER_TIERS = (*claims.ACT_TIERS, "legacy")  # whose lines a model may not retire
CORE_LINE = 300  # the longest me/core line, so a click dialog can show it whole


# the next-step line when Keepfold retired the lines a new one replaces
REPLACED_NEXT = (
    "Keepfold retired the line(s) in `replaced` (they said nearly the same or this "
    "one replaces them; `keepfold undo` brings them back); say so in one line. "
)


@dataclass
class _Patch:
    """One keepfold_patch call as it passes the steps that check, queue or write it. A step
    changes the fields it owns; the ones from `sup` on are filled by the steps."""

    id: str
    kind: str
    nid: str
    op: str
    target: str
    text: str
    key: str | None
    user_confirmed: bool
    until: str | None
    supersedes: list[str] | None
    ctx: Any
    said: str | None  # the user's answer in Keepfold's own dialog: "yes", another word, or None
    sup: list[dict] | None = None  # `supersedes` checked into {page, claim} pairs
    claim_page: bool = False
    contract: bool = False  # a teaching-contract line
    harvesting: bool = False
    day: str = ""
    update: dict | None = None  # the live line this one may update (review.collision), or the
    # line a held revise was saved beside
    shown: dict | None = None  # `update` as this client may see it
    changed: bool = True
    ask: str = ""
    replaced: list[dict] = field(default_factory=list)  # the live lines the new one retires
    claim: str | list[str] | None = None  # the claim id(s) written
    window: dict | None = None  # {chat, faded} when a revise reconsolidates a line this chat saw
    held: str = ""  # why a line was saved beside the old one: "outside", "stable", "unsaid"
    pending: Pending | None = None  # a claim line's event, sent before its page (vault.pending)

    @property
    def clicked(self) -> bool:
        """The user said yes in Keepfold's own dialog."""
        return self.said == "yes"


def _cited_next(ids: list[str]) -> str:
    """The line that names the decisions citing a page that was just changed."""
    n = len(ids)
    names = ", ".join(f"[[{i}]]" for i in ids)
    return f"{n} decision{'s' * (n != 1)} cite{'s' * (n == 1)} this page: {names}; review them? "


def _click_answer(click: Any) -> str | None:
    """What the user answered in Keepfold's dialog. `click` is filled by the SDK, never tool
    input: accept carries data (None when no dialog was shown), decline and cancel do not."""
    said = getattr(click, "data", getattr(click, "action", None))
    if isinstance(said, _Yes):
        return "yes" if said.yes else "no"
    return said


def _check_section_name(target: str) -> None:
    """`target` is a one-line section name (as _ensure_section checks it)."""
    if (
        not target.strip()
        or "\n" in target
        or "\r" in target
        or target.lstrip().startswith("#")
        or len(target) > 200
    ):
        raise invalid("target must be a one-line section name.")


def _relayed_result(out: dict[str, Any], why: str) -> dict[str, Any]:
    """`out`, the result of a patch rerun unconfirmed because the user's yes was only relayed
    (`why` it did not count), with the `next` line that says so."""
    if out.get("queued"):
        out["next"] = (
            f"Saved as unconfirmed ({why}): it waits for the user's Approve "
            "in the Keepfold app; say so in one line and go on."
        )
    elif out.get("next", "").startswith(HELD_NEXT):  # no app sees it yet
        out["next"] = HELD_NEXT + "say so in one line and go on."
    elif out.get("changed"):  # a claim line, written now, served (ask)
        out["next"] = (
            f"Saved now but unconfirmed ({why}): AI apps see it marked (ask) "
            "until the user confirms it; say so in one line and go on."
        )
    return out


def _queued_result(call: _Patch, hint: str) -> dict[str, Any]:
    """The result of a line that now waits for the user's Approve in the Keepfold app."""
    if call.contract:
        return {
            "changed": False,
            "queued": True,
            "summary": "proposed for me teaching-contract; waiting for your Approve in "
            "the Keepfold app",
            "next": "Tell the user the rule is waiting for their Approve in the "
            "Keepfold "
            "app (Needs you); it does not apply until then, and repeating the "
            "patch does not apply it." + hint,
        }
    return {
        "changed": False,
        "queued": True,
        **({"supersedes": [s["claim"] for s in call.sup]} if call.sup else {}),
        "summary": f"proposed for {call.kind} {call.nid}; awaits the user's OK",
        "next": "Saved as unconfirmed; it waits for the user's Approve in the Keepfold "
        "app "
        "(Needs you). Say so in one line; don't stop to ask." + hint,
    }


class PatchTool(ToolHost):
    """keepfold_patch."""

    def keepfold_patch(
        self,
        id: str = "",
        op: Literal[
            "append_to_section",
            "set_field",
            "check_item",
            "revise",
            "retire",
            "reject",
            "set_topics",
            "forget",
        ] = "append_to_section",
        target: str = "",
        text: str = "",
        key: str | None = None,
        user_confirmed: bool = False,
        until: str | None = None,
        supersedes: list[str] | None = None,
        ctx: Context | None = None,
        # ty: ignore[invalid-parameter-default] -- `Resolve` fills `click` per call; None is a placeholder
        click: Annotated[ElicitationResult[_Yes], Resolve(_ask_click)] = None,
        ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Change one page by an operation. The call passes each step of `_steps` in order: a
        step may refuse it, queue it as a line that waits for the user's Approve, or finish it
        (a decline, a revise or retire); a call that gets through is written and described."""
        if op == "forget":  # the "all" profile's way to propose one, as keepfold_write(op=forget)
            return forget_ask.propose(self, ids or ([id] if id else None), text)
        if not id:
            raise invalid(f"{op} needs id.")
        self._refuse_unseen(id)  # a page outside the app's spaces reads as a missing one
        try:
            kind, nid = self._note_ref(id)
        except VaultError as e:
            if e.code != "unknown_concept":
                raise
            # a patch takes a page id: not the area-creation hint a concept name gets
            raise VaultError(
                "unknown_id",
                f"'{id[:80]}' is not a page id; find one with keepfold_find.",
                e.did_you_mean,
            ) from None
        call = _Patch(
            id=id,
            kind=kind,
            nid=nid,
            op=op,
            target=target,
            text=chats.drop_private(text),  # a <private> span is never written
            key=key,
            user_confirmed=user_confirmed,
            until=until,
            supersedes=supersedes,
            ctx=ctx,
            said=_click_answer(click),  # idea 11
        )
        for step in self._steps():
            if (finished := step(call)) is not None:
                return finished
        self._write(call)
        return self._patch_result(call)

    def _steps(self) -> tuple[Callable[[_Patch], dict[str, Any] | None], ...]:
        """The checks and the queue, in the order a call meets them. Each takes the call, may
        change it or raise, and returns a finished result to stop there, or None to go on."""
        return (
            self._check_target,
            self._declined,
            self._bullet_line,
            self._check_me_text,
            self._check_inferred,
            self._resolve_supersedes,
            self._refuse_exposed,
            self._relay_unsaid,
            self._pin_text,
            self._guard_contract,
            self._guard_harvest,
            self._reconsolidate,
            self._hold_supersedes,
            self._hold_retire,
            self._guard_rewrite,
            self._claim_operation,
            self._gate_lesson,
            self._find_collision,
            self._queue_proposal,
            self._guard_not_me,
            self._settle_line,
            self._mark_confirmed,
            self._make_now_heading,
        )

    # -- the checks ---------------------------------------------------------------------------

    def _check_target(self, call: _Patch) -> None:
        """A missing `target` gets this message, not the schema's (it defaults to "")."""
        if call.op in PATCH_TARGET and not call.target.strip():
            raise invalid(f"{call.op} needs target: {PATCH_TARGET[call.op]}.")

    def _declined(self, call: _Patch) -> dict[str, Any] | None:
        """The user answered no in Keepfold's dialog: nothing is written, and the AI app must not
        try another way."""
        if call.said in (None, "yes"):
            return None
        return {
            "changed": False,
            "declined": True,
            "summary": f"the user said no in Keepfold's dialog ({call.said}); nothing written "
            f"to {call.kind} {call.nid}",
            "next": "The user declined this line themself. Do not save it another way "
            "and do not ask about it again in this chat.",
        }

    def _bullet_line(self, call: _Patch) -> None:
        """One bare line for a claim page gets its `- `: a bare line would be no claim at all."""
        if (
            call.op == "append_to_section"
            and call.kind == "me"
            and call.text.strip()
            and "\n" not in call.text.strip()
            and call.nid in claims.PAGES
            and not call.text.lstrip().startswith(("- ", "#"))
        ):
            call.text = "- " + call.text.strip()

    def _check_me_text(self, call: _Patch) -> None:
        """Before any write path, a line for a me/ page is an about-me line or a teaching
        rule, and a core line is short enough for a click dialog to show whole."""
        if call.kind != "me" or call.op not in ("append_to_section", "revise"):
            return
        claims.check(
            f"{call.target}\n{call.text}" if call.op == "append_to_section" else call.text, call.nid
        )
        if call.nid == "core" and len(line := call.text.strip().removeprefix("- ")) > CORE_LINE:
            raise invalid(
                f"A core line holds at most {CORE_LINE} characters; this one has "
                f"{len(line)}. Nothing was written: shorten it."
            )

    def _resolve_supersedes(self, call: _Patch) -> None:
        """Check `supersedes` into the {page, claim} pairs the new line replaces."""
        if call.supersedes is not None:
            call.sup = self._supersedes(call.supersedes, call.kind, call.nid, call.op, call.text)

    def _refuse_exposed(self, call: _Patch) -> None:
        """Every prime serves these pages as instructions, so a chat that read
        outside text may not change them (no me/ page takes set_field)."""
        if (
            call.kind == "me"
            and self.live_session.exposed
            and not self.app_clicks
            and call.op in ("append_to_section", "revise", "retire")
            and call.nid in ("teaching-contract", "profile")
        ):
            raise VaultError(
                "refused_exposed",
                "This chat holds pasted or fetched outside text (a source, raw_text, a raw "
                f"file or a past chat), so it cannot change me/{call.nid}.md, even with "
                "user_confirmed: a pasted page must not rewrite the user's profile. The user "
                "can make the change in the Keepfold app, or in a new chat"
                + (" (or type it as a `//fact:` line)" if call.nid == "profile" else "")
                + ".",
            )

    def _relay_unsaid(self, call: _Patch) -> dict[str, Any] | None:
        """A relayed yes counts only from a clean chat whose logged user turns say the
        line; the owner's clicks (the app, Keepfold's own dialog) are never downgraded. A yes
        that does not count runs the patch again unconfirmed, and its result says so. The logged
        turns are read as written: a hook-written turn is the user's, but a model's own
        `chat_turn` (Claude Desktop has no hook) counts too, so a log can rescue a yes. What
        evidences a yes for the rewrite guards (`_yes_evidenced`): the user's click or //tag, or
        a logged turn that says the line; a bare relayed yes is a model's. A relayed revise of a
        line on a confirmed page always waits for Approve."""
        from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

        if not (
            call.user_confirmed
            and not call.clicked
            and not self.app_clicks
            and call.kind == "me"
            and (call.nid in claims.PAGES or call.nid in NO_LOG_PAGES)
            and call.op in ("append_to_section", "revise")
        ):
            return None
        why = self._unsaid(dates.unpin(call.text)) if call.nid in claims.PAGES else None
        if not why and call.nid in NO_LOG_PAGES and not self.tagged and not self._user_turns():
            why = "no chat log shows the user said it"  # a portrait, core or setup line
        if (
            call.op == "revise" and call.nid in CONFIRM_PAGES
        ):  # its unconfirmed path: a new line waits
            why = why or "only the user's own click replaces a line they wrote"
        if not why:
            return None
        if call.op == "revise" and call.nid in CONFIRM_PAGES:
            self._revise_as_proposal(call)
        out = self.keepfold_patch(
            call.id,
            call.op,
            target=call.target,
            text=call.text,
            key=call.key,
            user_confirmed=False,
            until=call.until,
            supersedes=call.supersedes,
            ctx=call.ctx,
        )
        return _relayed_result(out, why)

    def _revise_as_proposal(self, call: _Patch) -> None:
        """A revise of a confirmed page becomes a new line in the old one's section that waits
        for Approve, which then offers to replace the old line."""
        cid = claims.resolve(self.vault, call.target, local_day(self._now()))
        section = next(
            (
                r["section"]
                for r in claims.rows(self.vault)
                if r["id"] == cid and r["page"] == call.nid
            ),
            None,
        )
        if section is None:
            raise invalid(f"{call.target} is not a live claim on me/{call.nid}; read it first.")
        call.op, call.until, call.target = "append_to_section", None, section
        call.supersedes = call.supersedes or [cid]

    def _pin_text(self, call: _Patch) -> None:
        """Relative days in the line are pinned to today's date, once `_relay_unsaid` has
        checked the typed words."""
        from keepfold import dates

        if (
            call.op in ("append_to_section", "revise")
            and call.kind in PIN_KINDS
            and (today := _pin_day(self))
        ):
            call.text = dates.pin(call.text, today)

    def _guard_contract(self, call: _Patch) -> None:
        """Work out which kind of page this is; only Approve in the Keepfold app applies a
        teaching rule, and a yes relayed by the model is not the user's click."""
        call.claim_page = call.kind == "me" and call.nid in claims.PAGES
        call.contract = call.kind == "me" and call.nid == "teaching-contract"
        if call.contract and not self.app_clicks:
            if call.op != "append_to_section":
                raise invalid(
                    "The teaching contract changes only by Approve in the Keepfold app: "
                    "propose a rule with op=append_to_section; it waits there."
                )
            call.user_confirmed = False

    def _guard_harvest(self, call: _Patch) -> None:
        """While a harvest has served chats its guards apply; `until` suits revise or retire."""
        call.harvesting = self.sessions.harvesting
        if call.harvesting:
            self._harvest_patch(
                call.kind,
                call.nid,
                call.op,
                call.target,
                call.text,
                claim_page=call.claim_page,
                confirmed=call.user_confirmed,
            )
        if call.until is not None and call.op not in ("revise", "retire"):
            raise invalid("until works only with revise and retire.")

    def _user_line(self, nid: str, target: str) -> dict | None:
        """The live claim `target` of me/<nid> when the user wrote or confirmed it (tier typed,
        legacy or confirmed); None for a guess, a line not there or a bad ref."""
        day = local_day(self._now())
        try:
            cid = claims.resolve(self.vault, target, day)
        except VaultError:
            return None
        return next(
            (
                r
                for r in claims.tiers(self.vault, self.log.iter_events(), today=day)
                if r["id"] == cid and r["page"] == nid and r["tier"] in USER_TIERS
            ),
            None,
        )

    def _hold_retire(self, call: _Patch) -> dict[str, Any] | None:
        """A model's retire of a line the user wrote or confirmed (tier typed, legacy or
        confirmed) waits for the user: their click in Keepfold's dialog (`call.clicked`) or the
        Retire on a Review card (`retire_ask`). A guess (agent, exposed) the model may retire.
        The app's clicks and the //forget tag are the user's own and pass."""
        if not (
            call.op == "retire"
            and call.claim_page
            and not (call.clicked or self.app_clicks or self.tagged)
        ):
            return None
        if (row := self._user_line(call.nid, call.target)) is None:
            return None
        self._append(
            "log",
            {"payload": {"kind": "retire_ask", "page": call.nid, "claim": row["id"]}},
            key=f"retire_ask:{call.nid}:{row['id']}",
        )
        return {
            "changed": False,
            "queued": True,
            "summary": f"retire of {row['id']} on {call.nid} waits for the user's Retire click",
            "next": "Nothing was retired: the user wrote or confirmed this line, so it waits "
            "in the Keepfold app (Needs you) for their Retire. Say so in one line and go on.",
        }

    def _claim_operation(self, call: _Patch) -> dict[str, Any] | None:
        """Revise, retire and reject work on a live claim of a claim page, and finish here."""
        if call.op not in ("revise", "retire", "reject"):
            return None
        if not call.claim_page:
            raise invalid(
                f"{call.op} works only on the claim pages: me/" + ", me/".join(claims.PAGES) + "."
            )
        return self._held_command(
            self._claim_op(
                call.nid,
                call.op,
                call.target,
                call.text,
                call.user_confirmed,
                until=call.until,
                clicked=call.clicked,
                window=call.window,
            ),
            call.text,
        )

    def _gate_lesson(self, call: _Patch) -> None:
        """A write to an agent's playbook note passes the lesson gate."""
        if call.kind == "note":
            self._lesson_gate(
                call.nid,
                call.op,
                call.target,
                call.text,
                confirmed=call.user_confirmed,
                clicked=call.clicked,
            )

    def _find_collision(self, call: _Patch) -> None:
        """A line that may update a live one (the write goes ahead and the agent asks);
        An explicit `supersedes` names the pair, so the guess is not needed."""
        call.day = local_day(self._now())
        if (
            call.sup is None
            and self.app_clicks
            and call.claim_page
            and call.op == "append_to_section"
        ):
            call.sup = self._proposed_supersedes(
                call.nid, call.text
            )  # Approve: the proposal's own pair
        update = call.update or (
            review.collision(self.vault, call.nid, call.text, call.day)
            if call.op == "append_to_section"
            and call.kind == "me"
            and call.text.strip()
            and not call.sup
            else None
        )
        call.update = update
        # a profiled client is shown no line of a page outside its scopes (a
        # sectioned page's line has no section here, so none); the pair is recorded all the same
        scopes = self._scopes()
        call.shown = (
            update
            if scopes is None
            or (
                update
                and update["page"] not in access.SECTIONED
                and access.scope_page(scopes, update["page"])
            )
            else None
        )

    # -- a line that waits for the user's Approve -----------------------------------------------

    def _queue_proposal(self, call: _Patch) -> dict[str, Any] | None:
        """Write the line as a proposal in inbox.md when its page waits for Approve (or refuse
        it when it should not be proposed); None when the line is written at once."""
        if not self._waits_for_approve(call):
            return None
        call.text = " ".join(call.text.split()).removeprefix("- ")
        _check_section_name(call.target)
        if (
            call.nid in APP_CARD_PAGES
            and f"## {call.target.strip()}" not in self._raw(f"me/{call.nid}.md").splitlines()
        ):  # Approve would fail on it: refuse now, as a write does
            raise invalid(f"me/{call.nid}.md has no '## {call.target.strip()}' section.")
        if refused := self._proposal_refusal(call):
            return refused
        self._propose(
            f"- {call.target}: {call.text} (proposed {call.day}, me/{call.nid})", page=call.nid
        )  # Approve
        self.proposed.append(render.plain(f"{call.target}: {call.text}", 200))  # as unconfirmed()
        hint = self.sessions.note(
            "patched",
            change={
                "tool": "propose",
                "id": call.nid,
                "kind": call.kind,
                "op": call.op,
                "target": call.target,
                "hash": review.text_hash(call.text),
                **({"supersedes": call.sup} if call.sup else {}),
                "producer": "imports" if call.harvesting else "chats",
            },
        )
        return _update_of(call.shown, _queued_result(call, hint))

    def _waits_for_approve(self, call: _Patch) -> bool:
        """A claim page takes an inferred line at once (tier agent, served (ask)); the
        portrait, a teaching rule and me/core and me/setup (copied into every agent's rules
        file) wait for Approve, as does an AI app's MCP line for me/profile. While harvesting,
        old chats are stale evidence: every claim page waits for a yes."""
        return (
            call.op == "append_to_section"
            and call.kind == "me"
            and not call.user_confirmed
            and (
                (call.nid in CONFIRM_PAGES and (not call.claim_page or call.nid in STEER_PAGES))
                or (call.nid in APP_CARD_PAGES and MCP_CALL.get())
                or (call.harvesting and call.claim_page)
            )
        )

    def _proposal_refusal(self, call: _Patch) -> dict[str, Any] | None:
        """Why a line is not proposed: the user said it is not them, dismissed it, or the
        harvest has used its about-me budget."""
        if call.claim_page and notme.is_not_me(call.nid, self._raw(f"me/{call.nid}.md"), call.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not proposed: me/{call.nid} lists it under ## Not me",
                "next": "The user said this is not them; do not propose it again.",
            }
        if not call.claim_page and review.dismissed(self.log.iter_events(), call.nid, call.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not proposed: the user dismissed it for me/{call.nid} in the "
                "Keepfold app",
                "next": "The user dismissed this line; do not propose it again.",
            }
        if call.harvesting and self._about_me_budget() <= 0:
            return {
                "changed": False,
                "queued": False,
                "summary": "not proposed: the harvest's about-me budget is used up",
                "next": "Ask the user about the waiting lines now (a yes/no card), or "
                "leave them for /keepfold reflect; go on without about-me lines.",
            }
        return None

    def _guard_not_me(self, call: _Patch) -> dict[str, Any] | None:
        """An inferred line for a claim page is not saved when the page lists it under ## Not me."""
        if not (call.op == "append_to_section" and call.claim_page and not call.user_confirmed):
            return None
        _check_section_name(call.target)
        if notme.is_not_me(call.nid, self._raw(f"me/{call.nid}.md"), call.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not saved: me/{call.nid} lists it under ## Not me",
                "next": "The user said this is not them; do not save it again.",
            }
        return None

    # -- the write ----------------------------------------------------------------------------

    def _settle_line(self, call: _Patch) -> dict[str, Any] | None:
        """Settle a new claim line against the live ones. A line that loses is not
        written (its result is returned); one that replaces others says since when it holds."""
        if not (
            call.op == "append_to_section" and call.claim_page and "\n" not in call.text.strip()
        ):
            return None
        settled = self._settle_new(
            call.nid,
            call.target,
            call.text,
            call.day,
            confirmed=call.user_confirmed,
            clicked=call.clicked,
            update=call.update,
            sup=call.sup,
        )
        if settled.get("lost"):
            return settled["lost"]
        call.replaced = settled["retire"]
        # the new line replaces these, so it says since when it holds
        since = min(
            (
                s
                for x in call.replaced
                if (s := review.since_for(x["retire"], {"text": call.text}, call.day, True))
            ),
            default=None,
        )
        if since and not claims.since(call.text) and "(until" not in call.text:
            call.text = f"{call.text.rstrip()} (since {since})"
        return None

    def _mark_confirmed(self, call: _Patch) -> None:
        """A line for a page that waits for Approve says when it was confirmed, and its section
        heading is made when the page lacks it."""
        if not (call.op == "append_to_section" and call.kind == "me" and call.nid in CONFIRM_PAGES):
            return
        if call.user_confirmed or not call.claim_page:  # an inferred claim line has no marker
            call.text = f"{call.text.rstrip()} (confirmed {call.day})"
        if call.nid == "portrait":
            self._portrait_section(call.target)
        elif call.nid == "voice":
            self._voice_section(call.target)
        elif call.claim_page or call.contract:  # a proposal may have named a section the page lacks
            self._ensure_section(call.nid, call.target)

    def _make_now_heading(self, call: _Patch) -> None:
        """me/goals gets its `## Now` heading from a line the user confirmed (a model's guess
        for a missing section is still refused: the write fails on the section)."""
        if (
            call.op == "append_to_section"
            and (call.kind, call.nid, call.target.strip()) == ("me", "goals", "Now")
            and call.user_confirmed
        ):
            self._ensure_section("goals", "Now")

    def _write(self, call: _Patch) -> None:
        """Make the change through keepfold.vault."""
        if call.op == "append_to_section":
            (self._write_claim_line if call.claim_page else self._write_line)(call)
        elif call.op == "set_topics":  # the one write path for a page's topics
            self._write_topics(call)
        elif call.op == "set_field":
            self._write_field(call)
        else:
            self._write_check(call)

    def _write_claim_line(self, call: _Patch) -> None:
        """Append a claim line with fresh ids; a confirmed one no longer waits in inbox.md. Its
        change event goes first (keepfold.vault.pending): a crash must not leave a line that
        reads as the user's own."""
        with self.vault.lock():  # ids must not clash with a line written meanwhile
            call.text, ids = claims.add_ids(
                call.nid, self._raw(f"me/{call.nid}.md"), call.text, call.day
            )
            call.claim = (ids[0] if len(ids) == 1 else ids) or None
            if call.claim:
                shas = {
                    m.group(1): claims.line_sha(ln)
                    for ln in call.text.splitlines()
                    if ln.startswith("- ") and (m := claims.ID_TAIL.search(ln))
                }
                call.pending = self._pending(lambda: self._change_record(call), shas)
            self.vault.append_to_section(
                call.kind, call.nid, call.target, call.text, pending=call.pending
            )
            if call.user_confirmed:
                self._unpropose(call.text)

    def _write_line(self, call: _Patch) -> None:
        """Append a line to a section of a page that has no claim ids."""
        self.vault.append_to_section(call.kind, call.nid, call.target, call.text)
        if self.app_clicks and call.kind == "me" and call.nid in CONFIRM_PAGES:
            self._unpropose(call.text)  # Approve: the line no longer waits in the Review

    def _write_topics(self, call: _Patch) -> None:
        """Place a page under the topic hubs `text` lists."""
        from keepfold import topics

        if call.kind not in topics.TOPIC_KINDS:
            raise invalid("set_topics works only on resource, note, track and concept pages.")
        hubs = [s.strip() for s in call.text.split(",") if s.strip()]
        call.changed = topics.place(self.vault, call.nid, hubs, call.kind)
        call.target = ", ".join(hubs) or "none"

    def _write_field(self, call: _Patch) -> None:
        """Set a frontmatter field: current_day is a whole number, an application's rule field
        and a track's subject are checked."""
        value: Any = call.text
        if call.target == "current_day":
            if not call.text.strip().isdigit():
                raise invalid("current_day must be a whole number.")
            value = int(call.text)
        elif call.kind == "application" and call.target in planner.RULE_FIELDS:
            value = planner.check_rules({call.target: call.text})[call.target]
            value = ", ".join(value) if isinstance(value, list) else value  # one string
        elif call.kind == "track" and call.target == "subject":
            value = self.catalog.resolve(
                call.text.strip(), ("domain", "area", "concept"), skip=self._hidden()
            )  # the id: a prose subject made the Study view match unrelated domains
        elif call.kind == "track" and call.target in planner.COURSE_FIELDS:
            stored = self.vault.read("track", call.nid).fields
            value = planner.check_course({call.target: call.text}, stored)[call.target]
        elif call.kind == "assessment" and call.target == "course":
            value = planner.course_link(self.vault, call.text)
        self.vault.set_field(call.kind, call.nid, call.target, value)

    def _write_check(self, call: _Patch) -> None:
        """Tick a checklist item. DONEW: an AI app's tick of a project's Done when item waits
        for the user's yes."""
        if (
            call.kind == "project"
            and call.target.lstrip("#").strip() == "Done when"
            and not self.app_clicks
        ):
            call.ask = " (ask)"
        call.changed = self.vault.check_item(call.kind, call.nid, call.target, call.text, call.ask)

    # -- the result ---------------------------------------------------------------------------

    def _patch_result(self, call: _Patch) -> dict[str, Any]:
        """Record the change in the session and describe it to the AI app."""
        hint = self._note_claim(call.pending, lambda: self._change_record(call), call.changed)
        gone = [
            x
            for x in call.replaced
            if isinstance(call.claim, str)
            and self._auto_retire(x["retire"], {"page": call.nid, "id": call.claim}, x["why"])
        ]
        cited = self._cited_by(call) if call.changed else []
        out = {
            "changed": call.changed,
            **({"cited_by": cited} if cited else {}),
            **({"claim": call.claim} if call.claim else {}),
            **({"supersedes": [s["claim"] for s in call.sup]} if call.sup else {}),
            **({"replaced": [self._line_ref(x["retire"]) for x in gone]} if gone else {}),
            **({"held": call.held} if call.held else {}),
            "summary": f"{call.op} {call.target!r} on "
            + (call.nid if call.kind == "me" else f"{call.kind} {call.nid}"),
            "next": HELD_BESIDE.get(call.held, "")
            + (SUPERSEDES_NEXT if call.sup else "")
            + (REPLACED_NEXT if gone else "")
            + (ASK_TICK_NEXT if call.ask and call.changed else "")
            + (_cited_next(cited) if cited else "")
            + self._next(MORE_NEXT)
            + hint,
        }
        return _update_of(
            None if gone else call.shown, self._held_command(out, f"{call.target}\n{call.text}")
        )

    def _cited_by(self, call: _Patch) -> list[str]:
        """The accepted decisions this client may see that link to the page just changed
        (estoppel-lite: ids only; a decision that rested on the old wording may need review)."""
        if call.kind == "me":  # a claim page is not a page a decision cites
            return []
        hide = self._hidden()
        return [d for d in loops.citing_decisions(self.vault, call.nid) if d not in hide]

    def _change_record(self, call: _Patch) -> dict[str, Any]:
        """The session's record of the write, which `keepfold undo` and the Review read."""
        change = {
            "tool": "patch",
            "id": call.nid,
            "kind": call.kind,
            "op": call.op,
            "target": call.target,
        }
        if call.kind == "me" and call.nid in review.GUARDED and call.op == "append_to_section":
            # what Keepfold wrote here, so review.outside_lines knows it from an outside edit
            change["lines"] = [
                review.line_hash(ln)
                for ln in (f"## {call.target.strip()}", *call.text.splitlines())
                if ln.strip()
            ]
        if call.claim:
            self._add_claim_fields(change, call)
        elif call.kind == "note":  # a playbook is withheld until a confirmed write
            change.update(self._tier(call.user_confirmed, call.clicked))
        if self.app_clicks:
            change["confirm"] = "clicked"
        return change

    def _add_claim_fields(self, change: dict[str, Any], call: _Patch) -> None:
        """The claim id, its tier, the line it may update or replace and the plans resting on
        it, for the record of a claim line written."""
        change.update(claim=call.claim, **self._tier(call.user_confirmed, call.clicked))
        if not isinstance(call.claim, str):
            return
        if call.update:  # the pair the app's Review shows
            change["update_of"] = {
                "page": call.update["page"],
                "claim": call.update["id"],
                "rule": review.RULE,
            }
        if call.sup:  # explicit pairs, shown alike
            change["supersedes"] = call.sup
        if call.update or call.sup:
            olds = [call.update["id"]] if call.update else [s["claim"] for s in call.sup or ()]
            change.update(self._rests(call.nid, olds, call.text.removeprefix("- ")))
