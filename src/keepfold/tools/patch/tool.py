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
    planner,
    render,
    review,
)
from keepfold.events import local_day
from keepfold.tools.confirm import _ask_click, _Yes
from keepfold.tools.framing import _pin_day, _update_of
from keepfold.tools.hints import HELD_NEXT, MORE_NEXT, SUPERSEDES_NEXT
from keepfold.tools.limits import (
    CONFIRM_PAGES,
    PATCH_TARGET,
    PIN_KINDS,
    STEER_PAGES,
)
from keepfold.vault import VaultError, invalid

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context, ElicitationResult, Resolve

# DONEW: after an AI app ticks a project's Done when item
ASK_TICK_NEXT = (
    "The tick reads (ask): the user agrees by removing it. Save what shows it is "
    "done with append_to_section. "
)

CORE_LINE = 300  # SEC8 (D6 fix 8): the longest me/core line, so a click dialog can show it whole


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
    update: dict | None = None  # the live line this one may update (review.collision)
    shown: dict | None = None  # `update` as this client may see it
    changed: bool = True
    ask: str = ""
    replaced: list[dict] = field(default_factory=list)  # the live lines the new one retires
    claim: str | list[str] | None = None  # the claim id(s) written

    @property
    def clicked(self) -> bool:
        """The user said yes in Keepfold's own dialog."""
        return self.said == "yes"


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
    elif out.get("next", "").startswith(HELD_NEXT):  # G5b-6: no app sees it yet
        out["next"] = HELD_NEXT + "say so in one line and go on."
    elif out.get("changed"):  # D3: a claim line, written now, served (ask)
        out["next"] = (
            f"Saved now but unconfirmed ({why}): AI apps see it marked (ask) "
            "until the user confirms it; say so in one line and go on."
        )
    return out


def _queued_result(pa: _Patch, hint: str) -> dict[str, Any]:
    """The result of a line that now waits for the user's Approve in the Keepfold app."""
    if pa.contract:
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
        **({"supersedes": [s["claim"] for s in pa.sup]} if pa.sup else {}),
        "summary": f"proposed for {pa.kind} {pa.nid}; awaits the user's OK",
        "next": "Saved as unconfirmed; it waits for the user's Approve in the Keepfold "
        "app "
        "(Needs you). Say so in one line; don't stop to ask." + hint,
    }


class PatchTool:
    """keepfold_patch."""

    def keepfold_patch(
        self,
        id: str,
        op: Literal[
            "append_to_section",
            "set_field",
            "check_item",
            "revise",
            "retire",
            "reject",
            "set_topics",
        ],
        target: str = "",
        text: str = "",
        key: str | None = None,
        user_confirmed: bool = False,
        until: str | None = None,
        supersedes: list[str] | None = None,
        ctx: Context | None = None,
        click: Annotated[ElicitationResult[_Yes], Resolve(_ask_click)] = None,
    ) -> dict[str, Any]:
        """Change one page by an operation. The call passes each step of `_steps` in order: a
        step may refuse it, queue it as a line that waits for the user's Approve, or finish it
        (a decline, a revise or retire); a call that gets through is written and described."""
        kind, nid = self._note_ref(id)
        pa = _Patch(
            id=id,
            kind=kind,
            nid=nid,
            op=op,
            target=target,
            text=chats.drop_private(text),  # L1: a <private> span is never written
            key=key,
            user_confirmed=user_confirmed,
            until=until,
            supersedes=supersedes,
            ctx=ctx,
            said=_click_answer(click),  # idea 11
        )
        for step in self._steps():
            if (finished := step(pa)) is not None:
                return finished
        self._write(pa)
        return self._patch_result(pa)

    def _steps(self) -> tuple[Callable[[_Patch], dict[str, Any] | None], ...]:
        """The checks and the queue, in the order a call meets them. Each takes the call, may
        change it or raise, and returns a finished result to stop there, or None to go on."""
        return (
            self._check_target,
            self._declined,
            self._bullet_line,
            self._check_me_text,
            self._resolve_supersedes,
            self._refuse_exposed,
            self._relay_unsaid,
            self._pin_text,
            self._guard_contract,
            self._guard_harvest,
            self._claim_operation,
            self._gate_lesson,
            self._find_collision,
            self._queue_proposal,
            self._guard_not_me,
            self._settle_line,
            self._mark_confirmed,
        )

    # -- the checks ---------------------------------------------------------------------------

    def _check_target(self, pa: _Patch) -> None:
        """A missing `target` gets this message, not the schema's (it defaults to "")."""
        if pa.op in PATCH_TARGET and not pa.target.strip():
            raise invalid(f"{pa.op} needs target: {PATCH_TARGET[pa.op]}.")

    def _declined(self, pa: _Patch) -> dict[str, Any] | None:
        """The user answered no in Keepfold's dialog: nothing is written, and the AI app must not
        try another way."""
        if pa.said in (None, "yes"):
            return None
        return {
            "changed": False,
            "declined": True,
            "summary": f"the user said no in Keepfold's dialog ({pa.said}); nothing written "
            f"to {pa.kind} {pa.nid}",
            "next": "The user declined this line themself. Do not save it another way "
            "and do not ask about it again in this chat.",
        }

    def _bullet_line(self, pa: _Patch) -> None:
        """One bare line for a claim page gets its `- `: a bare line would be no claim at all."""
        if (
            pa.op == "append_to_section"
            and pa.kind == "me"
            and pa.text.strip()
            and "\n" not in pa.text.strip()
            and pa.nid in claims.PAGES
            and not pa.text.lstrip().startswith(("- ", "#"))
        ):
            pa.text = "- " + pa.text.strip()

    def _check_me_text(self, pa: _Patch) -> None:
        """G6: before any write path, a line for a me/ page is an about-me line or a teaching
        rule, and a core line is short enough for a click dialog to show whole."""
        if pa.kind != "me" or pa.op not in ("append_to_section", "revise"):
            return
        claims.check(f"{pa.target}\n{pa.text}" if pa.op == "append_to_section" else pa.text, pa.nid)
        if pa.nid == "core" and len(line := pa.text.strip().removeprefix("- ")) > CORE_LINE:
            raise invalid(
                f"A core line holds at most {CORE_LINE} characters; this one has "
                f"{len(line)}. Nothing was written: shorten it."
            )

    def _resolve_supersedes(self, pa: _Patch) -> None:
        """Check `supersedes` into the {page, claim} pairs the new line replaces."""
        if pa.supersedes is not None:
            pa.sup = self._supersedes(pa.supersedes, pa.kind, pa.nid, pa.op, pa.text)

    def _refuse_exposed(self, pa: _Patch) -> None:
        """CONSENSUS item 3: every prime serves these pages as instructions, so a chat that read
        outside text may not change them (B3: no me/ page takes set_field)."""
        if (
            pa.kind == "me"
            and self.session.exposed
            and not self.app_clicks
            and pa.op in ("append_to_section", "revise", "retire")
            and pa.nid in ("teaching-contract", "profile")
        ):
            raise VaultError(
                "refused_exposed",
                "This chat has read outside text (a source, a raw "
                f"file or a past chat), so it cannot change me/{pa.nid}.md.",
            )

    def _relay_unsaid(self, pa: _Patch) -> dict[str, Any] | None:
        """R3-2: a relayed yes counts only from a clean chat whose logged user turns say the
        line; the owner's clicks (the app, Keepfold's own dialog) are never downgraded. A yes
        that does not count runs the patch again unconfirmed, and its result says so."""
        from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

        if not (
            pa.user_confirmed
            and not pa.clicked
            and not self.app_clicks
            and pa.kind == "me"
            and pa.nid in claims.PAGES
            and pa.op in ("append_to_section", "revise")
            and (why := self._unsaid(dates.unpin(pa.text)))
        ):  # a pinned day was not typed
            return None
        if pa.op == "revise" and pa.nid in CONFIRM_PAGES:  # its unconfirmed path: a new line waits
            self._revise_as_proposal(pa)
        out = self.keepfold_patch(
            pa.id,
            pa.op,
            target=pa.target,
            text=pa.text,
            key=pa.key,
            user_confirmed=False,
            until=pa.until,
            supersedes=pa.supersedes,
            ctx=pa.ctx,
        )
        return _relayed_result(out, why)

    def _revise_as_proposal(self, pa: _Patch) -> None:
        """A revise of a confirmed page becomes a new line in the old one's section that waits
        for Approve, which then offers to replace the old line."""
        cid = claims.resolve(self.vault, pa.target, local_day(self._now()))
        section = next(
            (
                r["section"]
                for r in claims.rows(self.vault)
                if r["id"] == cid and r["page"] == pa.nid
            ),
            None,
        )
        if section is None:
            raise invalid(f"{pa.target} is not a live claim on me/{pa.nid}; read it first.")
        pa.op, pa.until, pa.target = "append_to_section", None, section
        pa.supersedes = pa.supersedes or [cid]

    def _pin_text(self, pa: _Patch) -> None:
        """L1, after R3-2's check of the typed words: relative days in the line are pinned to
        today's date."""
        from keepfold import dates

        if (
            pa.op in ("append_to_section", "revise")
            and pa.kind in PIN_KINDS
            and (today := _pin_day(self))
        ):
            pa.text = dates.pin(pa.text, today)

    def _guard_contract(self, pa: _Patch) -> None:
        """Work out which kind of page this is; only Approve in the Keepfold app applies a
        teaching rule (E2), and a yes relayed by the model is not the user's click."""
        pa.claim_page = pa.kind == "me" and pa.nid in claims.PAGES
        pa.contract = pa.kind == "me" and pa.nid == "teaching-contract"
        if pa.contract and not self.app_clicks:
            if pa.op != "append_to_section":
                raise invalid(
                    "The teaching contract changes only by Approve in the Keepfold app: "
                    "propose a rule with op=append_to_section; it waits there."
                )
            pa.user_confirmed = False

    def _guard_harvest(self, pa: _Patch) -> None:
        """While a harvest has served chats its guards apply; `until` suits revise or retire."""
        pa.harvesting = self.sessions.harvesting
        if pa.harvesting:
            self._harvest_patch(
                pa.kind,
                pa.nid,
                pa.op,
                pa.target,
                pa.text,
                claim_page=pa.claim_page,
                confirmed=pa.user_confirmed,
            )
        if pa.until is not None and pa.op not in ("revise", "retire"):
            raise invalid("until works only with revise and retire.")

    def _claim_operation(self, pa: _Patch) -> dict[str, Any] | None:
        """Revise, retire and reject work on a live claim of a claim page, and finish here."""
        if pa.op not in ("revise", "retire", "reject"):
            return None
        if not pa.claim_page:
            raise invalid(
                f"{pa.op} works only on the claim pages: me/" + ", me/".join(claims.PAGES) + "."
            )
        return self._held_command(
            self._claim_op(
                pa.nid,
                pa.op,
                pa.target,
                pa.text,
                pa.user_confirmed,
                until=pa.until,
                clicked=pa.clicked,
            ),
            pa.text,
        )

    def _gate_lesson(self, pa: _Patch) -> None:
        """A write to an agent's playbook note passes the lesson gate."""
        if pa.kind == "note":
            self._lesson_gate(
                pa.nid, pa.op, pa.target, pa.text, confirmed=pa.user_confirmed, clicked=pa.clicked
            )

    def _find_collision(self, pa: _Patch) -> None:
        """Plan 5b: a line that may update a live one (the write goes ahead and the agent asks);
        RR-4: an explicit `supersedes` names the pair, so the guess is not needed."""
        pa.day = local_day(self._now())
        if pa.sup is None and self.app_clicks and pa.claim_page and pa.op == "append_to_section":
            pa.sup = self._proposed_supersedes(pa.nid, pa.text)  # Approve: the proposal's own pair
        update = (
            review.collision(self.vault, pa.nid, pa.text, pa.day)
            if pa.op == "append_to_section" and pa.kind == "me" and pa.text.strip() and not pa.sup
            else None
        )
        pa.update = update
        # plan v9 item 8: a profiled client is shown no line of a page outside its scopes (a
        # sectioned page's line has no section here, so none); the pair is recorded all the same
        scopes = self._scopes()
        pa.shown = (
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

    def _queue_proposal(self, pa: _Patch) -> dict[str, Any] | None:
        """Write the line as a proposal in inbox.md when its page waits for Approve (or refuse
        it when it should not be proposed); None when the line is written at once."""
        if not self._waits_for_approve(pa):
            return None
        pa.text = " ".join(pa.text.split()).removeprefix("- ")
        _check_section_name(pa.target)
        if refused := self._proposal_refusal(pa):
            return refused
        self._propose(
            f"- {pa.target}: {pa.text} (proposed {pa.day}, me/{pa.nid})", page=pa.nid
        )  # Approve
        self.proposed.append(render.plain(f"{pa.target}: {pa.text}", 200))  # as unconfirmed()
        hint = self.sessions.note(  # RR-10
            "patched",
            change={
                "tool": "propose",
                "id": pa.nid,
                "kind": pa.kind,
                "op": pa.op,
                "target": pa.target,
                "hash": review.text_hash(pa.text),
                **({"supersedes": pa.sup} if pa.sup else {}),
                "producer": "imports" if pa.harvesting else "chats",
            },
        )
        return _update_of(pa.shown, _queued_result(pa, hint))

    def _waits_for_approve(self, pa: _Patch) -> bool:
        """D3: a claim page takes an inferred line at once (tier agent, served (ask)); the
        portrait, a teaching rule and me/core and me/setup (copied into every agent's rules
        file) wait for Approve, and while harvesting, old chats are stale evidence: every claim
        page waits for a yes."""
        return (
            pa.op == "append_to_section"
            and pa.kind == "me"
            and not pa.user_confirmed
            and (
                (pa.nid in CONFIRM_PAGES and (not pa.claim_page or pa.nid in STEER_PAGES))
                or (pa.harvesting and pa.claim_page)
            )
        )

    def _proposal_refusal(self, pa: _Patch) -> dict[str, Any] | None:
        """Why a line is not proposed: the user said it is not them, dismissed it, or the
        harvest has used its about-me budget."""
        if pa.claim_page and claims.is_not_me(pa.nid, self._raw(f"me/{pa.nid}.md"), pa.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not proposed: me/{pa.nid} lists it under ## Not me",
                "next": "The user said this is not them; do not propose it again.",
            }
        if not pa.claim_page and review.dismissed(self.log.iter_events(), pa.nid, pa.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not proposed: the user dismissed it for me/{pa.nid} in the "
                "Keepfold app",
                "next": "The user dismissed this line; do not propose it again.",
            }
        if pa.harvesting and self._about_me_budget() <= 0:
            return {
                "changed": False,
                "queued": False,
                "summary": "not proposed: the harvest's about-me budget is used up",
                "next": "Ask the user about the waiting lines now (a yes/no card), or "
                "leave them for /keepfold reflect; go on without about-me lines.",
            }
        return None

    def _guard_not_me(self, pa: _Patch) -> dict[str, Any] | None:
        """An inferred line for a claim page is not saved when the page lists it under ## Not me."""
        if not (pa.op == "append_to_section" and pa.claim_page and not pa.user_confirmed):
            return None
        _check_section_name(pa.target)
        if claims.is_not_me(pa.nid, self._raw(f"me/{pa.nid}.md"), pa.text):
            return {
                "changed": False,
                "queued": False,
                "summary": f"not saved: me/{pa.nid} lists it under ## Not me",
                "next": "The user said this is not them; do not save it again.",
            }
        return None

    # -- the write ----------------------------------------------------------------------------

    def _settle_line(self, pa: _Patch) -> dict[str, Any] | None:
        """D1/D2/D3: settle a new claim line against the live ones. A line that loses is not
        written (its result is returned); one that replaces others says since when it holds."""
        if not (pa.op == "append_to_section" and pa.claim_page and "\n" not in pa.text.strip()):
            return None
        settled = self._settle_new(
            pa.nid,
            pa.target,
            pa.text,
            pa.day,
            confirmed=pa.user_confirmed,
            clicked=pa.clicked,
            update=pa.update,
            sup=pa.sup,
        )
        if settled.get("lost"):
            return settled["lost"]
        pa.replaced = settled["retire"]
        # R13a: the new line replaces these, so it says since when it holds
        since = min(
            (
                s
                for x in pa.replaced
                if (s := review.since_for(x["retire"], {"text": pa.text}, pa.day, True))
            ),
            default=None,
        )
        if since and not claims.since(pa.text) and "(until" not in pa.text:
            pa.text = f"{pa.text.rstrip()} (since {since})"
        return None

    def _mark_confirmed(self, pa: _Patch) -> None:
        """A line for a page that waits for Approve says when it was confirmed, and its section
        heading is made when the page lacks it."""
        if not (pa.op == "append_to_section" and pa.kind == "me" and pa.nid in CONFIRM_PAGES):
            return
        if pa.user_confirmed or not pa.claim_page:  # D3: an inferred claim line has no marker
            pa.text = f"{pa.text.rstrip()} (confirmed {pa.day})"
        if pa.nid == "portrait":
            self._portrait_section(pa.target)
        elif pa.nid == "voice":
            self._voice_section(pa.target)
        elif pa.claim_page or pa.contract:  # a proposal may have named a section the page lacks
            self._ensure_section(pa.nid, pa.target)

    def _write(self, pa: _Patch) -> None:
        """Make the change through keepfold.vault."""
        if pa.op == "append_to_section":
            (self._write_claim_line if pa.claim_page else self._write_line)(pa)
        elif pa.op == "set_topics":  # the one write path for a page's topics
            self._write_topics(pa)
        elif pa.op == "set_field":
            self._write_field(pa)
        else:
            self._write_check(pa)

    def _write_claim_line(self, pa: _Patch) -> None:
        """Append a claim line with fresh ids; a confirmed one no longer waits in inbox.md."""
        with self.vault.lock():  # ids must not clash with a line written meanwhile
            pa.text, ids = claims.add_ids(pa.nid, self._raw(f"me/{pa.nid}.md"), pa.text, pa.day)
            self.vault.append_to_section(pa.kind, pa.nid, pa.target, pa.text)
            if pa.user_confirmed:
                self._unpropose(pa.text)
        pa.claim = (ids[0] if len(ids) == 1 else ids) or None

    def _write_line(self, pa: _Patch) -> None:
        """Append a line to a section of a page that has no claim ids."""
        self.vault.append_to_section(pa.kind, pa.nid, pa.target, pa.text)
        if self.app_clicks and pa.kind == "me" and pa.nid in CONFIRM_PAGES:
            self._unpropose(pa.text)  # Approve: the line no longer waits in the Review

    def _write_topics(self, pa: _Patch) -> None:
        """Place a resource or note page under the topic hubs `text` lists."""
        from keepfold import topics

        if pa.kind not in topics.PAGE_KINDS:
            raise invalid("set_topics works only on resource and note pages.")
        hubs = [s.strip() for s in pa.text.split(",") if s.strip()]
        pa.changed = topics.place(self.vault, pa.nid, hubs, pa.kind)
        pa.target = ", ".join(hubs) or "none"

    def _write_field(self, pa: _Patch) -> None:
        """Set a frontmatter field: current_day is a whole number, an application's rule field
        is checked."""
        value: Any = pa.text
        if pa.target == "current_day":
            if not pa.text.strip().isdigit():
                raise invalid("current_day must be a whole number.")
            value = int(pa.text)
        elif pa.kind == "application" and pa.target in planner.RULE_FIELDS:
            value = planner.check_rules({pa.target: pa.text})[pa.target]
            value = ", ".join(value) if isinstance(value, list) else value  # one string
        self.vault.set_field(pa.kind, pa.nid, pa.target, value)

    def _write_check(self, pa: _Patch) -> None:
        """Tick a checklist item. DONEW: an AI app's tick of a project's Done when item waits
        for the user's yes."""
        if (
            pa.kind == "project"
            and pa.target.lstrip("#").strip() == "Done when"
            and not self.app_clicks
        ):
            pa.ask = " (ask)"
        pa.changed = self.vault.check_item(pa.kind, pa.nid, pa.target, pa.text, pa.ask)

    # -- the result ---------------------------------------------------------------------------

    def _patch_result(self, pa: _Patch) -> dict[str, Any]:
        """Record the change in the session and describe it to the AI app."""
        change = self._change_record(pa)
        hint = self.sessions.note("patched", change=change if pa.changed else None)
        gone = [
            x
            for x in pa.replaced
            if isinstance(pa.claim, str)
            and self._auto_retire(x["retire"], {"page": pa.nid, "id": pa.claim}, x["why"])
        ]
        out = {
            "changed": pa.changed,
            **({"claim": pa.claim} if pa.claim else {}),
            **({"supersedes": [s["claim"] for s in pa.sup]} if pa.sup else {}),
            **({"replaced": [self._line_ref(x["retire"]) for x in gone]} if gone else {}),
            "summary": f"{pa.op} {pa.target!r} on {pa.kind} {pa.nid}",
            "next": (SUPERSEDES_NEXT if pa.sup else "")
            + (REPLACED_NEXT if gone else "")
            + (ASK_TICK_NEXT if pa.ask and pa.changed else "")
            + self._next(MORE_NEXT)
            + hint,
        }
        return _update_of(
            None if gone else pa.shown, self._held_command(out, f"{pa.target}\n{pa.text}")
        )

    def _change_record(self, pa: _Patch) -> dict[str, Any]:
        """The session's record of the write, which `keepfold undo` and the Review read."""
        change = {"tool": "patch", "id": pa.nid, "kind": pa.kind, "op": pa.op, "target": pa.target}
        if pa.kind == "me" and pa.nid in review.GUARDED and pa.op == "append_to_section":
            # R5a: what Keepfold wrote here, so review.outside_lines knows it from an outside edit
            change["lines"] = [
                review.line_hash(ln)
                for ln in (f"## {pa.target.strip()}", *pa.text.splitlines())
                if ln.strip()
            ]
        if pa.claim:
            self._add_claim_fields(change, pa)
        elif pa.kind == "note":  # G4, R5b: a playbook is withheld until a confirmed write
            change.update(self._tier(pa.user_confirmed, pa.clicked))
        if self.app_clicks:
            change["confirm"] = "clicked"
        return change

    def _add_claim_fields(self, change: dict[str, Any], pa: _Patch) -> None:
        """The claim id, its tier, the line it may update or replace and the plans resting on
        it, for the record of a claim line written."""
        change.update(claim=pa.claim, **self._tier(pa.user_confirmed, pa.clicked))
        if not isinstance(pa.claim, str):
            return
        if pa.update:  # the pair the app's Review shows
            change["update_of"] = {
                "page": pa.update["page"],
                "claim": pa.update["id"],
                "rule": review.RULE,
            }
        if pa.sup:  # RR-4: explicit pairs, shown alike
            change["supersedes"] = pa.sup
        if pa.update or pa.sup:
            olds = [pa.update["id"]] if pa.update else [s["claim"] for s in pa.sup]
            change.update(self._rests(pa.nid, olds, pa.text.removeprefix("- ")))
