"""keepfold_patch: change one page by an operation (append to a section, set a field,
check an item, revise, retire, reject, set topics). Mixin of `PatchTools`. Every write goes
through `keepfold.vault`, and what the AI app may write unconfirmed is decided here."""

from __future__ import annotations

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
        from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

        kind, nid = self._note_ref(id)
        text = chats.drop_private(text)  # L1: a <private> span is never written
        # dogfood r4 #3: target defaults to "" so a missing one gets these messages, not pydantic's
        if op in PATCH_TARGET and not target.strip():
            raise invalid(f"{op} needs target: {PATCH_TARGET[op]}.")
        # idea 11: `click` is the user's own answer in Keepfold's dialog, filled by the SDK, never
        # tool input: accept carries data (None when no dialog was shown), decline and cancel not
        said = getattr(click, "data", getattr(click, "action", None))
        if isinstance(said, _Yes):
            said = "yes" if said.yes else "no"
        if said not in (None, "yes"):
            return {
                "changed": False,
                "declined": True,
                "summary": f"the user said no in Keepfold's dialog ({said}); nothing written "
                f"to {kind} {nid}",
                "next": "The user declined this line themself. Do not save it another way "
                "and do not ask about it again in this chat.",
            }
        if (
            op == "append_to_section"
            and kind == "me"
            and text.strip()
            and "\n" not in text.strip()
            and nid in claims.PAGES
            and not text.lstrip().startswith(("- ", "#"))
        ):
            text = "- " + text.strip()  # a bare line would be no claim at all
        if kind == "me" and op in ("append_to_section", "revise"):  # G6: before any write path
            claims.check(f"{target}\n{text}" if op == "append_to_section" else text, nid)
            if nid == "core" and len(line := text.strip().removeprefix("- ")) > CORE_LINE:
                raise invalid(
                    f"A core line holds at most {CORE_LINE} characters; this one has "
                    f"{len(line)}. Nothing was written: shorten it."
                )
        sup = None if supersedes is None else self._supersedes(supersedes, kind, nid, op, text)
        # CONSENSUS item 3: every prime serves these as instructions, so outside text may not
        if (
            kind == "me"
            and self.session.exposed
            and not self.app_clicks
            and op in ("append_to_section", "revise", "retire")
            and nid in ("teaching-contract", "profile")
        ):  # B3: no me/ page takes set_field
            raise VaultError(
                "refused_exposed",
                "This chat has read outside text (a source, a raw "
                f"file or a past chat), so it cannot change me/{nid}.md.",
            )
        # R3-2: a relayed yes counts only from a clean chat whose logged user turns say the line;
        # the owner's clicks (the app, Keepfold's own dialog) are never downgraded
        if (
            user_confirmed
            and said != "yes"
            and not self.app_clicks
            and kind == "me"
            and nid in claims.PAGES
            and op in ("append_to_section", "revise")
            and (why := self._unsaid(dates.unpin(text)))
        ):  # a pinned day was not typed
            if op == "revise" and nid in CONFIRM_PAGES:  # its unconfirmed path: a new line waits
                cid = claims.resolve(self.vault, target, local_day(self._now()))
                section = next(
                    (
                        r["section"]
                        for r in claims.rows(self.vault)
                        if r["id"] == cid and r["page"] == nid
                    ),
                    None,
                )
                if section is None:
                    raise invalid(f"{target} is not a live claim on me/{nid}; read it first.")
                op, until, target = "append_to_section", None, section
                supersedes = supersedes or [cid]  # Approve then offers to replace the old line
            out = self.keepfold_patch(id, op, target, text, key, False, until, supersedes, ctx)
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
        if (
            op in ("append_to_section", "revise")
            and kind in PIN_KINDS
            and (today := _pin_day(self))
        ):  # L1, after R3-2's check of the typed words
            text = dates.pin(text, today)
        claim_page = kind == "me" and nid in claims.PAGES
        contract = kind == "me" and nid == "teaching-contract"
        if contract and not self.app_clicks:  # E2: only Approve in the Keepfold app applies a rule
            if op != "append_to_section":
                raise invalid(
                    "The teaching contract changes only by Approve in the Keepfold app: "
                    "propose a rule with op=append_to_section; it waits there."
                )
            user_confirmed = False  # a yes relayed by the model is not the user's click
        harvesting = self.sessions.harvesting
        if harvesting:
            self._harvest_patch(kind, nid, op, target, text, claim_page, user_confirmed)
        if until is not None and op not in ("revise", "retire"):
            raise invalid("until works only with revise and retire.")
        if op in ("revise", "retire", "reject"):
            if not claim_page:
                raise invalid(
                    f"{op} works only on the claim pages: me/" + ", me/".join(claims.PAGES) + "."
                )
            return self._held_command(
                self._claim_op(nid, op, target, text, user_confirmed, until, said == "yes"), text
            )
        if kind == "note":
            self._lesson_gate(nid, op, target, text, user_confirmed, said == "yes")
        changed, ask = True, ""
        day = local_day(self._now())
        if sup is None and self.app_clicks and claim_page and op == "append_to_section":
            sup = self._proposed_supersedes(nid, text)  # Approve: the proposal's own pair
        # plan 5b: a line that may update a live one; the write goes ahead and the agent asks.
        # RR-4: an explicit `supersedes` names the pair, so the guess is not needed
        update = (
            review.collision(self.vault, nid, text, day)
            if op == "append_to_section" and kind == "me" and text.strip() and not sup
            else None
        )
        # plan v9 item 8: a profiled client is shown no line of a page outside its scopes (a
        # sectioned page's line has no section here, so none); the pair is recorded all the same
        scopes = self._scopes()
        shown = (
            update
            if scopes is None
            or (
                update
                and update["page"] not in access.SECTIONED
                and access.scope_page(scopes, update["page"])
            )
            else None
        )
        # D3: a claim page takes an inferred line at once (tier agent, served (ask)); the
        # portrait, a teaching rule and me/core and me/setup (copied into every agent's rules
        # file) wait for Approve, and while harvesting, old chats are stale evidence: every
        # claim page waits for a yes
        if (
            op == "append_to_section"
            and kind == "me"
            and not user_confirmed
            and (
                (nid in CONFIRM_PAGES and (not claim_page or nid in STEER_PAGES))
                or (harvesting and claim_page)
            )
        ):
            text = " ".join(text.split()).removeprefix("- ")
            if (
                not target.strip()
                or "\n" in target
                or "\r" in target
                or target.lstrip().startswith("#")
                or len(target) > 200
            ):
                raise invalid("target must be a one-line section name.")  # as _ensure_section
            if claim_page and claims.is_not_me(nid, self._raw(f"me/{nid}.md"), text):
                return {
                    "changed": False,
                    "queued": False,
                    "summary": f"not proposed: me/{nid} lists it under ## Not me",
                    "next": "The user said this is not them; do not propose it again.",
                }
            if not claim_page and review.dismissed(self.log.iter_events(), nid, text):
                return {
                    "changed": False,
                    "queued": False,
                    "summary": f"not proposed: the user dismissed it for me/{nid} in the "
                    "Keepfold app",
                    "next": "The user dismissed this line; do not propose it again.",
                }
            if harvesting and self._about_me_budget() <= 0:
                return {
                    "changed": False,
                    "queued": False,
                    "summary": "not proposed: the harvest's about-me budget is used up",
                    "next": "Ask the user about the waiting lines now (a yes/no card), or "
                    "leave them for /keepfold reflect; go on without about-me lines.",
                }
            self._propose(f"- {target}: {text} (proposed {day}, me/{nid})", page=nid)  # Approve
            self.proposed.append(render.plain(f"{target}: {text}", 200))  # as unconfirmed()
            hint = self.sessions.note(
                "patched",
                change={
                    "tool": "propose",
                    "id": nid,
                    "kind": kind,
                    "op": op,
                    "target": target,
                    "hash": review.text_hash(text),
                    **({"supersedes": sup} if sup else {}),
                    "producer": "imports" if harvesting else "chats",
                },
            )  # RR-10
            if contract:
                return _update_of(
                    shown,
                    {
                        "changed": False,
                        "queued": True,
                        "summary": "proposed for me teaching-contract; waiting for your Approve in "
                        "the Keepfold app",
                        "next": "Tell the user the rule is waiting for their Approve in the "
                        "Keepfold "
                        "app (Needs you); it does not apply until then, and repeating the "
                        "patch does not apply it." + hint,
                    },
                )
            return _update_of(
                shown,
                {
                    "changed": False,
                    "queued": True,
                    **({"supersedes": [s["claim"] for s in sup]} if sup else {}),
                    "summary": f"proposed for {kind} {nid}; awaits the user's OK",
                    "next": "Saved as unconfirmed; it waits for the user's Approve in the Keepfold "
                    "app "
                    "(Needs you). Say so in one line; don't stop to ask." + hint,
                },
            )
        replaced: list[dict] = []
        if op == "append_to_section" and claim_page and not user_confirmed:
            if (
                not target.strip()
                or "\n" in target
                or "\r" in target
                or target.lstrip().startswith("#")
                or len(target) > 200
            ):
                raise invalid("target must be a one-line section name.")  # as _ensure_section
            if claims.is_not_me(nid, self._raw(f"me/{nid}.md"), text):
                return {
                    "changed": False,
                    "queued": False,
                    "summary": f"not saved: me/{nid} lists it under ## Not me",
                    "next": "The user said this is not them; do not save it again.",
                }
        if op == "append_to_section" and claim_page and "\n" not in text.strip():
            settled = self._settle_new(
                nid, target, text, day, user_confirmed, said == "yes", update, sup
            )
            if settled.get("lost"):
                return settled["lost"]
            replaced = settled["retire"]
            # R13a: the new line replaces these, so it says since when it holds
            since = min(
                (
                    s
                    for x in replaced
                    if (s := review.since_for(x["retire"], {"text": text}, day, True))
                ),
                default=None,
            )
            if since and not claims.since(text) and "(until" not in text:
                text = f"{text.rstrip()} (since {since})"
        if op == "append_to_section" and kind == "me" and nid in CONFIRM_PAGES:
            if user_confirmed or not claim_page:  # D3: an inferred claim line has no marker
                text = f"{text.rstrip()} (confirmed {day})"
            if nid == "portrait":
                self._portrait_section(target)
            elif nid == "voice":
                self._voice_section(target)
            elif claim_page or contract:  # a proposal may have named a section the page lacks
                self._ensure_section(nid, target)
        claim = None
        if op == "append_to_section" and claim_page:
            with self.vault.lock():  # ids must not clash with a line written meanwhile
                text, ids = claims.add_ids(nid, self._raw(f"me/{nid}.md"), text, day)
                self.vault.append_to_section(kind, nid, target, text)
                if user_confirmed:
                    self._unpropose(text)
            claim = (ids[0] if len(ids) == 1 else ids) or None
        elif op == "append_to_section":
            self.vault.append_to_section(kind, nid, target, text)
            if self.app_clicks and kind == "me" and nid in CONFIRM_PAGES:
                self._unpropose(text)  # Approve: the line no longer waits in the Review
        elif op == "set_topics":  # REVIEW-1005 §5.4: the one write path for a page's topics
            from keepfold import topics

            if kind not in topics.PAGE_KINDS:
                raise invalid("set_topics works only on resource and note pages.")
            hubs = [s.strip() for s in text.split(",") if s.strip()]
            changed = topics.place(self.vault, nid, hubs, kind)
            target = ", ".join(hubs) or "none"
        elif op == "set_field":
            value: Any = text
            if target == "current_day":
                if not text.strip().isdigit():
                    raise invalid("current_day must be a whole number.")
                value = int(text)
            elif kind == "application" and target in planner.RULE_FIELDS:
                value = planner.check_rules({target: text})[target]
                value = ", ".join(value) if isinstance(value, list) else value  # one string
            self.vault.set_field(kind, nid, target, value)
        else:
            # DONEW: an AI app's tick of a project's Done when item waits for the user's yes
            if (
                kind == "project"
                and target.lstrip("#").strip() == "Done when"
                and not self.app_clicks
            ):
                ask = " (ask)"
            changed = self.vault.check_item(kind, nid, target, text, ask)
        change = {"tool": "patch", "id": nid, "kind": kind, "op": op, "target": target}
        if kind == "me" and nid in review.GUARDED and op == "append_to_section":
            # R5a: what Keepfold wrote here, so review.outside_lines knows it from an outside edit
            change["lines"] = [
                review.line_hash(ln)
                for ln in (f"## {target.strip()}", *text.splitlines())
                if ln.strip()
            ]
        if claim:
            change.update(claim=claim, **self._tier(user_confirmed, said == "yes"))
            if update and isinstance(claim, str):  # the pair the app's Review shows
                change["update_of"] = {
                    "page": update["page"],
                    "claim": update["id"],
                    "rule": review.RULE,
                }
            if sup and isinstance(claim, str):  # RR-4: explicit pairs, shown alike
                change["supersedes"] = sup
            if (update or sup) and isinstance(claim, str):
                change.update(
                    self._rests(
                        nid,
                        [update["id"]] if update else [s["claim"] for s in sup],
                        text.removeprefix("- "),
                    )
                )
        elif kind == "note":  # G4, R5b: a playbook is withheld until a confirmed write
            change.update(self._tier(user_confirmed, said == "yes"))
        if self.app_clicks:
            change["confirm"] = "clicked"
        hint = self.sessions.note("patched", change=change if changed else None)
        gone = [
            x
            for x in replaced
            if isinstance(claim, str)
            and self._auto_retire(x["retire"], {"page": nid, "id": claim}, x["why"])
        ]
        out = {
            "changed": changed,
            **({"claim": claim} if claim else {}),
            **({"supersedes": [s["claim"] for s in sup]} if sup else {}),
            **({"replaced": [self._line_ref(x["retire"]) for x in gone]} if gone else {}),
            "summary": f"{op} {target!r} on {kind} {nid}",
            "next": (SUPERSEDES_NEXT if sup else "")
            + (
                "Keepfold retired the line(s) in `replaced` (they said nearly the same or this "
                "one replaces them; `keepfold undo` brings them back); say so in one line. "
                if gone
                else ""
            )
            + (ASK_TICK_NEXT if ask and changed else "")
            + self._next(MORE_NEXT)
            + hint,
        }
        return _update_of(None if gone else shown, self._held_command(out, f"{target}\n{text}"))
