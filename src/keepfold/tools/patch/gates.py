"""The checks that run before a patch writes: whether a relayed yes is the user's, which
page a ref names, what `supersedes` may name, the lesson shape of a confirmed playbook and the
guards of a harvest. Mixin of `PatchTools`."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta

from keepfold import (
    chats,
    claims,
    lessons,
    prime,
    review,
)
from keepfold.catalog import KINDS as CATALOG_KINDS
from keepfold.events import local_day, parse_ts
from keepfold.index import link_targets
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import (
    CONFIRM_PAGES,
    HUB_GENERATED,
    SAID,
    SUPERSEDES_MAX,
)
from keepfold.tools.patch import inferred
from keepfold.vault import ID_RE, VaultError, invalid, logical

# a model's retires on one page in 24 hours (any session) stay under this share of its lines
CLEANUP_SHARE = 0.5
CLEANUP_WINDOW = timedelta(hours=24)
REWRITE_DROP = 0.5  # a model's revise may not drop this share of the old line's words
NO_LOG_PAGES = ("portrait", "core", "setup")  # a relayed yes needs a chat log to count here
# Hindi, Malayalam and romanised negators, added to review's English ones for the relay check
_NO_INDIC = frozenset(
    "नहीं नही मत न ഇല്ല അല്ല അരുത് വേണ്ട പാടില്ല nahi nahin mat illa alla venda aruthu".split()
)
_CLAUSE = re.compile(r"[.,;!?\n]+")


def _says_no(text: str) -> bool:
    return review.negated(text) or any(w in _NO_INDIC for w in review._words(text))


def _numbers(text: str) -> set[str]:
    """The digit runs of `text`, any script's digits read as 0-9."""
    words = " ".join(review._words(text))  # claims.norm has dropped the (until ...) stamps
    return {"".join(str(unicodedata.digit(c)) for c in run) for run in re.findall(r"\d+", words)}


def _said_in(line: str, want: frozenset, window: str) -> bool:
    """`window` (a user turn or one clause of it) says `line`: it holds SAID of the line's
    content words, every number of the line, and the line's polarity (a changed number or a
    flipped not/never is a different claim, however many words they share)."""
    return (
        len(want & review._bag(window)) >= SAID * len(want)
        and _numbers(line) <= _numbers(window)
        and _says_no(line) == _says_no(window)
    )


def _turn_says(line: str, turns: list[str]) -> bool:
    """Some logged user turn, or one clause of it, says `line` (`_said_in`)."""
    want = review._bag(line)
    return bool(want) and any(
        _said_in(line, want, w) for t in turns for w in (t, *_CLAUSE.split(t))
    )


class PatchGates(ToolHost):
    """The refusals of keepfold_patch."""

    def _user_words(self, call) -> bool:
        """The write is the user's own act: their click in Keepfold's dialog or the app, or a
        //tag they typed."""
        return call.clicked or self.app_clicks or self.tagged

    def _yes_evidenced(self, call) -> bool:
        """A relayed `user_confirmed` is the user's: their click or //tag, or a logged user turn
        of this chat that says the new line. A yes with none of these is a model's own word."""
        from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

        return self._user_words(call) or _turn_says(dates.unpin(call.text), self._user_turns())

    def _check_inferred(self, call) -> None:
        """A model's line for a me/ page is refused when it holds a credential's value, a
        passing state with no day or an impossible fact (a line the user said: only the first)."""
        if call.kind != "me" or call.op not in ("append_to_section", "revise"):
            return
        if self._user_words(call):
            return
        today = date.fromisoformat(local_day(self._now()))
        if why := inferred.rejection(call.text, today, said=call.user_confirmed):
            raise invalid(why)

    def _guard_rewrite(self, call) -> None:
        """A model may not wipe a line out through an unconfirmed revise (the new wording keeps
        under half of the old words) or a retire spree (half of a page's lines in one session);
        the user's click in the app can."""
        if call.op not in ("revise", "retire") or not call.claim_page or self._user_words(call):
            return
        day = local_day(self._now())
        cid = claims.resolve(self.vault, call.target, day)
        live = [
            r for r in claims.rows(self.vault) if r["page"] == call.nid and claims.is_live(r, day)
        ]
        old = next((r for r in live if r["id"] == cid), None)
        if call.op == "revise":
            if call.nid in CONFIRM_PAGES or (call.user_confirmed and self._yes_evidenced(call)):
                return  # the user's yes stands; _revised_line asks
            if old and inferred.dropped_share(old["text"], call.text) >= REWRITE_DROP:
                raise invalid(
                    "Nothing was written: the new wording drops half or more of the old line. "
                    "Ask the user; their click in the Keepfold app can replace a line."
                )
            return
        done = self._retired_here(call.nid)
        if done + 1 > max(1, (len(live) + done) * CLEANUP_SHARE):
            raise invalid(
                f"Nothing was retired: this chat already retired {done} of the lines on "
                f"me/{call.nid}.md and a model may clear at most half. The user can retire "
                "the rest in the Keepfold app."
            )

    def _retired_here(self, page: str) -> int:
        """How many lines of me/<page> a model's patches retired in the last 24 hours, in any
        session (a new session id is free to mint). The user's clicks do not count."""
        since = self._now() - CLEANUP_WINDOW
        return sum(
            1
            for e in self.log.iter_events()
            if e.get("kind") == "change"
            and isinstance(c := (e.get("payload") or {}).get("change"), dict)
            and (c.get("tool"), c.get("op"), c.get("id")) == ("patch", "retire", page)
            and c.get("confirm") != "clicked"
            and parse_ts(e["ts"]) >= since
        )

    def _unsaid(self, line: str) -> str | None:
        """Why a relayed yes on `line` is not the user's: this chat read outside text, or
        its live log (the prime prompt, chat_turn) holds user turns and none says the line (at
        least SAID of its content words, review._bag, and the same numbers and polarity). None: the
        yes stands (no log: as before)."""
        if self.live_session.exposed:
            return "this chat read outside text"
        turns = self._user_turns()
        if not turns or not review._bag(line) or _turn_says(line, turns):
            return None
        return "the user's messages in this chat do not say it"

    def _user_turns(self) -> list[str]:
        """This chat's logged user turns (its live log: prime prompts, chat_turn); [] when it
        keeps none here (Claude Code and other apps with their own transcripts)."""
        if not self._chat:
            return []
        try:
            rows = (
                (chats.export_root() / chats.LIVE / f"{self._chat[0]}.jsonl")
                .read_text("utf-8")
                .splitlines()
            )
        except OSError:
            return []
        turns = []
        for x in rows:
            try:
                r = json.loads(x)
                if r.get("type") == "user":
                    turns.append(str(r["message"]["content"]))
            except ValueError, KeyError, TypeError, AttributeError:
                continue
        return turns

    def _note_ref(self, ref: str) -> tuple[str, str]:
        """'me/profile', 'concepts/x' or a bare id or concept name -> (kind, id)."""
        if "/" in ref:
            folder, _, id = logical(ref.removesuffix(".md")).partition("/")
            kinds = {d: k for k, d in self.vault.KIND_DIRS.items()}
            if folder not in kinds:
                raise invalid(f"Unknown folder '{folder}'.")
            return kinds[folder], id
        found = [
            k
            for k in self.vault.KIND_DIRS
            if ID_RE.fullmatch(ref) and self.vault.path_for(k, ref).is_file()
        ]
        if len(found) > 1:
            raise invalid(f"'{ref}' exists as {', '.join(found)}; write it as <folder>/{ref}.")
        if found:
            return found[0], ref
        id = self.catalog.resolve(ref, CATALOG_KINDS)  # unknown -> did_you_mean
        return self.catalog.entries[id].kind, id

    def _seen_page(self, ref: str) -> bool:
        """Is the page `ref` names there, and (for an app limited to some spaces) in them?"""
        try:
            kind, nid = self._note_ref(ref)
        except VaultError:
            return False
        return nid not in self._space_held() and self.vault.path_for(kind, nid).is_file()

    @staticmethod
    def _no_page(ref: str) -> VaultError:
        """The one answer for a page that is missing or outside an app's spaces."""
        return VaultError("unknown_id", f"{ref} does not exist; check the id with find.")

    def _refuse_unseen(self, ref: str, kind: str | None = None) -> None:
        """An app limited to some spaces gets one answer for a page outside them and for a page
        that is not there (`_no_page`, naming only the ref it sent), so nothing tells the two
        apart and no text of the page is echoed. `kind`: `ref` is a bare id of that kind. Never
        raises for the owner's clicks or an app no rule names."""
        if not self._narrowed():
            return
        path = f"{self.vault.KIND_DIRS[kind]}/{ref}" if kind else ref
        if not self._seen_page(path):
            raise self._no_page(ref)

    def _supersedes(self, ids, kind: str, nid: str, op: str, text: str) -> list[dict]:
        """Keepfold_patch's `supersedes` -> [{page, claim}], each id one live line of a
        non-private claim page; refused unless one line is added to a claim page."""
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= SUPERSEDES_MAX
            or not all(isinstance(x, str) for x in ids)
        ):
            raise invalid(f"supersedes takes 1 to {SUPERSEDES_MAX} claim ids (^c-…).")
        if (
            op != "append_to_section"
            or kind != "me"
            or nid not in claims.PAGES
            or "\n" in text.strip()
        ):
            raise invalid(
                "supersedes works only when adding one line to me/"
                + ", me/".join(claims.PAGES)
                + "."
            )
        day, hidden = local_day(self._now()), review._private(self.vault)
        live = [
            r for r in claims.rows(self.vault) if claims.is_live(r, day) and r["page"] not in hidden
        ]
        out = []
        for cid in dict.fromkeys(x.strip().removeprefix("^") for x in ids):
            hit = [r for r in live if r["id"] == cid]
            if len(hit) != 1:
                raise invalid(
                    f"supersedes: {cid!r} is not a live claim id; read the me/* page "
                    "for the line's ^c-… id."
                )
            out.append({"page": hit[0]["page"], "claim": cid})
        return out

    def _lesson_gate(
        self, nid: str, op: str, target: str, text: str, *, confirmed: bool, clicked: bool
    ) -> None:
        """A write that confirms an agent's playbook needs a lesson shape (Cue, resolvable
        Evidence not resting on web text alone), checked on the body as this patch leaves it.
        Every confirm path (user_confirmed, the app's click, Review's Approve) comes through
        here. An owner's own page, and any unconfirmed write, stays free-form."""
        if not (self._tier(confirmed, clicked)["tier"] == "confirmed" or self.app_clicks):
            return
        n = self.vault.read("note", nid)
        tags = n.fields.get("tags")
        if prime.PLAYBOOK_TAG not in (tags if isinstance(tags, list) else [tags]):
            return
        evs = list(self.log.iter_events())
        if nid not in prime.unconfirmed_notes(self.vault, {nid}, evs):
            return
        body = lessons.with_appended(n.body, target, text) if op == "append_to_section" else n.body
        if problems := lessons.shape_problems(self.vault, body, evs):
            raise invalid(
                "This playbook is not a lesson yet: "
                + " ".join(problems)
                + " Fill ## Cue and ## Evidence first (unconfirmed patches), then "
                "confirm. Nothing was written."
            )

    def _harvest_patch(
        self,
        kind: str,
        nid: str,
        op: str,
        target: str,
        text: str,
        *,
        claim_page: bool,
        confirmed: bool,
    ) -> None:
        """The patch guards while a harvest has served chats:
        imported chat pages stay read-only, people pages are refused, each proposed about-me
        line cites a served [[chat-…]] (a yes on the card is the user's own word, so needs
        none), and a topic hub gets a missing section heading."""
        from keepfold import harvest, semantic, topics

        if kind == "person":  # a bare id; the gate refuses people/<id> before any session
            raise VaultError(
                "harvesting",
                "keepfold_patch on a people page is refused while harvesting imported chats.",
            )

        n = self.index._notes.get(nid) if kind in topics.PAGE_KINDS else None
        if n is not None and semantic.is_chat(n):
            raise invalid(
                "Imported chat pages are read-only while harvesting; link to the "
                "chat from a note or a hub line instead."
            )
        if op != "append_to_section":
            return
        if claim_page and not confirmed and not self._cites_served_chat(text):
            raise invalid(
                "Cite the chat: end each about-me line with (from [[chat-…]]), "
                "naming a chat this harvest served."
            )
        if n is not None and topics.is_hub(n):
            if target.strip().lstrip("#").strip() == harvest.OLD_KNOW:
                raise invalid(
                    "Harvest lines go under What I explored: the user's questions "
                    "show what they explored, not what they know."
                )
            self._ensure_section(nid, target, kind="note", before=HUB_GENERATED)

    def _cites_served_chat(self, text: str) -> bool:
        """Every line of `text` links a chat this harvest served."""
        return all(
            set(link_targets(ln)) & self.sessions.served for ln in text.splitlines() if ln.strip()
        )
