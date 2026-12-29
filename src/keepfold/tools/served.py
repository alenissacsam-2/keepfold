"""Decides what each answer serves: the cascade, claims, the about-me budget and resurfacing."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from keepfold import (
    access,
    cascade,
    chats,
    claims,
    foldcache,
    loops,
    origin,
    planner,
    prime,
    prime_specs,
    reconsolidate,
    review,
    xray,
)
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.prime import LEGEND, NOT_RECORDED, PERSONALITY_HEADINGS, WITHHELD
from keepfold.reflect import unconfirmed
from keepfold.tools.framing import served_title
from keepfold.tools.hints import OFFER
from keepfold.tools.host import EngineHost
from keepfold.tools.limits import (
    CHAT_IDLE,
    CONTEXT_CAPS,
    HARVEST_CAP,
    HARVEST_WAIT,
    SCOPE_HEADINGS,
)
from keepfold.vault import VaultError

# The cascade fold (`Keepfold._cascade_fold`) as a K memo. It reads the change and void events
# (`cascade.pages`, `claims.recorded_pairs`) and, through `_held`, what prime.held and
# prime.cross_app read; the index (its generation), the day, the client, the guard files and a model
# in memory join the key through the ctx `_cascade` builds.
CASCADE_SPEC = foldcache.Spec(
    "mcp.cascade",
    (
        "keepfold.tools.served",
        "keepfold.tools.engine",
        "keepfold.tools.limits",
        "keepfold.cascade",
        *prime_specs._MODULES,
    ),
    prime_specs._KINDS | {"open"},
    "day",
    True,
)

foldcache.memo(CASCADE_SPEC, lambda evs, ctx: ctx.server._cascade_fold(evs, ctx.view))


class Served(EngineHost):
    """What each answer serves: the cascade, claims, the about-me budget and resurfacing."""

    def _offer(self, ids: list[str]) -> str:
        """OFFER for the first of `ids` that is due or has a confident miss, else ""."""
        day = local_day(self._now())
        for cid in ids:
            st = self.index.states.get(cid)
            if planner.is_due(st, day) or getattr(st, "confident_miss", None):
                return OFFER.format(id=cid)
        return ""

    def _personality_prefs(
        self,
        scope: str,
        put,
        nag: bool = False,
        served=None,
        asks: bool = False,
        lines: list | None = None,
    ) -> None:
        """The Personality, Goals (scope all), Preferences and Setup (scope all, environment)
        blocks of keepfold_context (a Workflow section counts as coding); `nag`
        (only /keepfold home) says when the preferences are not recorded. `served`: a
        `_served_claims()` result to reuse; `asks`: an (ask) line was served already;
        `lines` gets each offered claim's (`^c-…`, line) for the X-ray. Muted claims are out."""
        heads = PERSONALITY_HEADINGS.get(scope, ())
        served = self._served_claims() if served is None else served
        want = None if scope == "all" else SCOPE_HEADINGS[scope]
        keeps = {
            "personality": (lambda h: h in heads) if heads else None,
            "goals": (lambda h: h == "now") if scope == "all" else None,
            "preferences": lambda h: want is None or access.PREFERENCE_SCOPE.get(h, h) == scope,
            "setup": (lambda h: True) if scope in ("all", "environment") else None,
        }
        if (allow := self._allow()) is not None:  # plan v9 item 8: the client's profile
            keeps = {p: k and (lambda h, k=k, p=p: k(h) and allow(p, h)) for p, k in keeps.items()}
        withheld = self._withheld()
        xr = (prime.claim_ids(self.vault), xray.settings(self.vault)["mute"] | self._held(), lines)
        got = {
            p: self._claim_sections(p, k, served, xr) if k and p not in withheld else ("", False)
            for p, k in keeps.items()
        }
        # server text, so outside the untrusted wrap; first, so caps never trim it
        if asks or any(lab for _, lab in got.values()):
            put("How to read the claims", LEGEND)
        if got["personality"][0]:
            put("Personality", got["personality"][0], "me/personality", CONTEXT_CAPS["personality"])
        if got["goals"][0]:
            put("Goals", got["goals"][0], "me/goals", CONTEXT_CAPS["goals"])
        if got["preferences"][0]:
            put("Preferences", got["preferences"][0], "me/preferences")
        elif n := len(withheld & {p for p, k in keeps.items() if k}):
            put("Preferences", WITHHELD.format(n=n))
        elif nag and scope != "projects":
            where = (
                f"the ## {want} section of " if want and prime.me(self.vault, "preferences") else ""
            )
            put("Preferences", f"{where}me/preferences.md: {NOT_RECORDED}")
        if got["setup"][0]:  # the hardware and software, for the environment scope
            put("Setup", got["setup"][0], "me/setup")

    def _held(self) -> set[str]:
        """The older lines of recorded pairs still waiting in Review, and every other
        line prime.held holds; another AI app's guesses (prime.cross_app). K memos over the
        log's View: a touch or a chat turn leaves them valid."""
        view, ctx = (
            self.log.view(),
            prime.fold_ctx(self.vault, local_day(self._now()), self.sessions.client),
        )
        return prime_specs.cached_held(view, ctx) | prime_specs.cached_cross_app(view, ctx)

    def _cascade(
        self, evs: list[dict] | None = None, query: str | None = None
    ) -> dict[str, tuple[str, str]]:
        """cascade.pages over the index (refreshed by the caller) and the log: {page id: (why,
        detail)} of the pages resting on a changed premise. One fold per change: a K memo
        of the kinds it reads, kept while the index generation, the day, the client and the
        pages it reads stay the same. `evs`: the caller's read of the log, no longer needed
        (the fold reads the View). `query`: the question being answered; with it a chat page is
        also flagged where a line of the user's own rests on a statement a later one changed
        (cascade.chat_pages), for a question about that line only. Without it no chat flag."""
        view = self.log.view()
        ctx = review.guard_ctx(
            prime.fold_ctx(
                self.vault, local_day(self._now()), self.sessions.client, self.index.gen, self._uid
            ),
            prime._app(self.sessions.client),
            review.warm_key(),
        )
        ctx.server, ctx.view = self, view
        found = foldcache.get(view, CASCADE_SPEC, ctx)
        # a why that names a page this client may not get (a test, for a client without the
        # learning scope) is left out: the plan is then served as current to that client
        scopes, notes = self._scopes(), self.index._notes
        out = {
            i: f
            for i, f in found.items()
            if all(
                access.scope_kind(scopes, notes.get(j, {}).get("kind", ""))
                for j in re.findall(r"\[\[([^\]]+)\]\]", f[0])
            )
        }
        # A page a night flag says may disagree with another page this client may get;
        # a cascade flag on the same page wins (one mark per row)
        for i, f in review.contra_asks(
            self.vault,
            view,
            self.index,
            local_day(self._now()),
            self.__dict__.setdefault("_contra_memo", {}),
            lambda j: access.scope_kind(scopes, notes.get(j, {}).get("kind", "")),
        ).items():
            out.setdefault(i, f)
        if query and (query := query.strip()):
            for i, fs in self._chat_flags().items():
                if i in out or i not in notes:
                    continue
                for f in fs:  # a why naming a page that is gone or outside the scopes is left out
                    whys = re.findall(r"\[\[([^\]]+)\]\]", f[0])
                    if cascade.meets(query, f[2]) and all(
                        j in notes and access.scope_kind(scopes, notes[j]["kind"]) for j in whys
                    ):
                        out[i] = f[:2]
                        break
        return out

    def _chat_flags(self) -> dict[str, list[tuple[str, str, str]]]:
        """cascade.chat_pages over the index, once per index generation and vault
        (cascade.ChatFlags: in the read for a small vault, in a background thread for a big one,
        serving the last result meanwhile). A pure fold over the pages: it reads no event."""
        cf = self.__dict__.get("_chat_flags_memo")  # not "_chat": that is the live chat log
        if cf is None or cf.index is not self.index:
            cf = self.__dict__["_chat_flags_memo"] = cascade.ChatFlags(self.index, self.vault.root)
            self.index._store.add_helper(cf)  # a release of the store ends its thread
        return cf.get()

    def _cascade_fold(self, evs: list[dict], view) -> dict[str, tuple[str, str]]:
        """cascade.pages for every client: _cascade keeps it and filters it by scope. `evs`: the
        events of CASCADE_SPEC's kinds."""
        rows, waits = claims.rows(self.vault), self._held()
        live = {(r["page"], r["id"]): r["text"] for r in rows if r["status"] == "live"}
        # shortcut: an old line counts as changed when held for any reason while its pair waits
        held = {
            old: live[new]
            for old, new, _, _ in claims.recorded_pairs(evs)[0].values()
            if xray.claim(old[1]) in waits and old in live and new in live
        }
        edges = self.index.edges_into_kinds(("assessment", "decision"))
        cites = self.index.edges_from_kind("decision")
        return cascade.pages(self.index._notes, edges, rows, evs, held, cites=cites)

    def _origin(self, evs: list[dict] | None = None):
        """`origin(id)`, a page's origin tag (keepfold.origin.page) from the index and the
        change events; the AI-written set is a K memo of the change and void events. A
        shown tag never changes a rank, weight or level. `evs`: no longer needed."""
        notes, ai = self.index._notes, origin.cached_ai_pages(self.log.view())
        return lambda i: origin.page(notes[i], i, ai) if i in notes else origin.YOU

    def _served_claims(self, events: list[dict] | None = None) -> dict:
        """keepfold.prime.served_claims over the log: a K memo over its View. `events`: no
        longer needed."""
        return prime_specs.cached_served_claims(
            self.log.view(),
            prime.fold_ctx(self.vault, local_day(self._now()), self.sessions.client),
        )

    def _claim_sections(
        self, page: str, keep, served: dict, xr: tuple = (None, frozenset(), None)
    ) -> tuple[str, bool]:
        """The non-empty `## ` sections of me/<page> whose lowercased heading passes `keep`,
        never `## Past` or `## Not me`, and whether any line got a label. List lines come
        after any other lines, labelled and ranked by `served` score (so a cap trims the
        weakest; ties newest first), with claim ids stripped. `xr`: (claim ids,
        muted ids, a list that gets each line's (`^c-…`, line)), see _personality_prefs."""
        ids, mute, lines = xr
        secs = prime.claim_items(self.vault, page, keep, served, local_day(self._now()), ids, mute)
        if lines is not None:
            lines += [(c, s) for *_, items in secs for _, s, _, c in items if c]
        return (
            "\n\n".join(
                "\n".join([head, *other, *(s for _, s, _, _ in items)])
                for head, other, items in secs
            ),
            any(lab for _, _, items in secs for _, _, lab, _ in items),
        )

    def _learned(self) -> set[str]:
        return {c for _, c in chats.saved_ids(self.log.iter_events(), "chat_learned")}

    def _about_me_budget(self) -> int:
        """About-me proposals a harvest may still make: HARVEST_CAP minus this session's that
        still wait, and never past HARVEST_WAIT waiting lines in all."""
        waiting = {r["text"] for r in unconfirmed(self.vault, local_day(self._now()))[0]}
        mine = sum(t in waiting for t in set(self.proposed))
        return max(0, min(HARVEST_CAP - mine, HARVEST_WAIT - len(waiting)))

    def _resurface_rows(self, limit: int, notes: list | None = None) -> list[dict]:
        rows = loops.resurface(self.vault, local_day(self._now()), limit, notes=notes)
        return [
            {
                **r,
                "title": served_title(r["id"], r["title"], 80),
                "summary": _wrap("resurface", r["summary"]) if r["summary"] else "",
            }
            for r in rows
        ]

    def _served(self, cid: str) -> set[str]:
        """The claim ids chat `cid` was served (this process only; the last 200 chats)."""
        if cid not in self._chat_served:
            for old in list(self._chat_served)[:-199]:
                del self._chat_served[old]
            self._chat_served[cid] = set()
        return self._chat_served[cid]

    def _chat_window(self) -> tuple[str, set[str]]:
        """(the name of this chat, the ids it was served): what the X-ray holds for this client
        from the row that opened the chat, else from the last CHAT_IDLE, and the claim ids
        `_served` keeps for it. The name is the live chat's id, else this session's. A line
        outside this set is outside the reconsolidation window (reconsolidate).
        shortcut: an app with no live chat id (Claude Code) shares the time window with another
        chat it ran in the last CHAT_IDLE; a stricter boundary if a line served to one chat is
        revised by another."""
        cid = self._chat[0] if self._chat else None
        since = (datetime.now(UTC) - timedelta(seconds=CHAT_IDLE)).strftime(xray.TS)
        rows = xray.rows(self.vault, since)
        served = reconsolidate.served_ids(rows, self.sessions.client, cid)
        return cid or self.live_session.id, served | self._chat_served.get(cid, set())

    def _matched(self) -> list[str]:
        """The concepts this session touched or logged: a new concept's area comes from them."""
        return sorted(
            c
            for c in {*self.live_session.touched, *self.touched}
            if getattr(self.catalog.entries.get(c), "kind", None) == "concept"
        )

    def _link_names(
        self,
        names: list,
        hide: set[str] | None = None,
        text: str = "",
        parent: str | None = None,
        weak: str = "",
    ) -> list[tuple[str, str | None, bool]]:
        """(name, concept id or None, created) per concept name: a known concept, else one made
        under the area this session's concepts share and linked to a hub (safety_net.Linker).
        None for a junk, secret or hidden name, and for any unknown name in review mode. A new
        concept goes under area `parent` when given. `weak`: what the names are only a mention
        in (a problem's concepts ...); an unknown name nothing can judge then waits as a Review
        card, and its id is None. The embedder is used only when already loaded; nothing is
        loaded or downloaded."""
        from keepfold import safety_net, semantic

        hide = self._hidden() if hide is None else hide
        matched, linker, out = self._matched(), None, []
        weak_why = f"{self.sessions.client or 'an AI app'} named it in {weak}" if weak else None
        for raw in names:
            name = " ".join(str(raw).split())
            try:
                cid, made = self.catalog.resolve(name, skip=hide), False
            except VaultError as e:
                if e.code != "unknown_concept":
                    raise
                clean = safety_net.clean_name(name)
                if clean is None or self.live_session.mode == "review":
                    out.append((name, None, False))
                    continue
                linker = linker or safety_net.Linker(
                    self.vault, self.catalog, self.index, hide, semantic._embedder
                )
                cid, made = linker.link(clean, matched, text, parent, weak=weak_why)
            if made and cid is not None:  # a created concept always has its id
                self._put_in_space("concept", cid)  # a concept a log made is in the app's space
                self.sessions.note(
                    "added",
                    cid,
                    change={
                        "tool": "add",
                        "id": cid,
                        "kind": "concept",
                        "op": "create",
                        "target": None,
                    },
                )
            if cid:
                matched.append(cid)
            out.append((name, cid, made))
        return out
