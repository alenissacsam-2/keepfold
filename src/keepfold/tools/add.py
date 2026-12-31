"""keepfold_add: a new page (concept, problem, note, resource, decision, ...) and its links.

A mixin of `keepfold.tools.keepfold.Keepfold`. The tool takes a kind, a title and a few fields
from the model, checks them all at once, writes the page through `keepfold.vault` and answers
with the new id, its path and a `next` line that says what the caller does with it.
The server stamps `exposed` itself; no tool input can set it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

from keepfold import access, claims, loops, people, planner, prime, render
from keepfold.catalog import KINDS as CATALOG_KINDS
from keepfold.catalog import existing_id, inbox_add, page_slug
from keepfold.events import check_assessment_result, local_day
from keepfold.index import _edge_targets, _target, _wrap
from keepfold.lint_facts import series_parts
from keepfold.prime import PLAYBOOK_TAG
from keepfold.tools.framing import _pin_day, _same_company, _unprivate
from keepfold.tools.hints import MORE_NEXT
from keepfold.tools.limits import (
    ADD_FIELDS,
    ASSESSMENT_KINDS,
    DECISION_BODY,
    LINK_FIELDS,
    PIN_KINDS,
    WIKI_DEFAULTS,
)
from keepfold.tools.track_syllabus import SyllabusTools
from keepfold.vault import (
    ENUMS,
    VaultError,
    check_minute,
    check_page_size,
    invalid,
    is_private,
    scan_secrets,
)
from keepfold.vault.schema import CUED_KINDS

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

AddKind = Literal[
    "domain",
    "area",
    "concept",
    "problem",
    "assessment",
    "application",
    "mistake",
    "resource",
    "note",
    "project",
    "decision",
    "loop",
    "person",
    "track",
    "handoff",
]
# Chat models send areas with every kind; refusing cost a failed call each time
AREAS_LEFT = "Saved without the areas: only a concept takes areas. "
NO_DATE = (
    "No date yet: ask the user for it, then keepfold_patch set_field date (YYYY-MM-DD); "
    "a date only in the text is never seen. "
)
# a loop with no trigger or cues comes up only by words from its title
CUE_ASK = (
    "When should I bring this up? (a date, a topic or an app) Ask the user; until then it "
    "comes up by the words of its title. "
)
# Wrong-kind hints: the page is still written, so "prepare stories for interviews" can stay a
# loop. Where a model reads an exam or a sprint as a loop, project or note, the answer says so.
EXAM_HINT = (
    "If this is an exam, test, OA or interview itself, add it as an assessment with "
    "fields.date and set this {kind}'s status dropped (a project: archived). "
)
PLAN_HINT = (
    "A study plan or sprint is a track (kind=track), not a {kind}: if so, add it as one "
    "and set this one's status dropped (a project: archived). "
)
# A track's path groups plans (a name such as placement); the hint says where it went
TRACK_PATH_HINT = "No path yet: set fields.path (a short name) to group this plan with others. "
SYLLABUS_NEXT = (
    "Filed {n} lesson{s} in order; each is a concept and a step of [[{track}]]. Teach the first "
    "now: keepfold_log taught {{concept, summary, track: '{track}'}}, then keepfold_ask. "
)
# fields.kind spellings seen in a vault, folded to the four an assessment takes
ASSESSMENT_KIND_FOLD = {"online assessment": "oa", "aptitude": "oa", "exam": "test"}

PLAYBOOK_FILL = (
    "Fill ## Cue, ## Steps and ## Evidence with keepfold_patch "
    "append_to_section (Evidence: [[page]] links or event ids, plus a "
    "one-line contrast), then ask the user to confirm it. "
)
PERMANENT_FILL = (
    "Append each link with a short reason under ## Links (keepfold_patch append_to_section). "
)
PROFILE_ASK = (
    "Ask the user, then save each as a me/profile line such as 'CGPA: 8.2', "
    "'Branch: CSE' or 'Backlogs: 0' (keepfold_patch, user_confirmed=true). "
)


def eligible_next(vault, fields: dict, today: str) -> str:
    """The `next` text for an application with eligibility rules (planner.eligibility against
    me/profile); "" without rules."""
    e = planner.eligibility(planner.check_rules(fields), planner.student(vault, today))
    if e is None:
        return ""
    why = render.esc(e["why"], 200)
    if e["verdict"] == "eligible":
        return "Eligible: the profile meets every rule. "
    if e["verdict"] == "not eligible":
        return f"Not eligible: {why}. Tell the user. "
    return f"Eligibility unknown: {why}. " + PROFILE_ASK


def kind_hint(kind: str, title: str) -> str:
    """The `next` text for a loop, project or note whose title reads as an exam or a plan."""
    exam = kind in ("loop", "project", "note") and loops.exam_title(title)
    plan = kind in ("loop", "project") and loops.PLAN_TITLE.search(title)
    return (EXAM_HINT.format(kind=kind) if exam else "") + (
        PLAN_HINT.format(kind=kind) if plan else ""
    )


def _track_path_hint(kind: str, fields: dict) -> str:
    """The `next` text for a track: the path it was filed under, or how to set one."""
    if kind != "track":
        return ""
    if path := fields.get("path"):
        return f"Filed under path {path}; set_field path changes it. "
    return TRACK_PATH_HINT


def _names_in(value: Any) -> list:
    """A field that holds one name or a list of names, as a list (anything else: none)."""
    return [value] if isinstance(value, str) else value if isinstance(value, list) else []


def _fold_assessment_kind(kind: str, fields: dict) -> str:
    """Fold an assessment's `fields.kind` to one of the four it takes, in place. Returns the
    `next` text for a kind that is none of them (the page is still written), else ""."""
    if kind != "assessment" or not isinstance(raw := fields.get("kind"), str):
        return ""
    folded = raw.strip().lower()
    folded = fields["kind"] = ASSESSMENT_KIND_FOLD.get(folded, folded)
    if folded in ASSESSMENT_KINDS:
        return ""
    return f"fields.kind {folded!r} is not oa, mock, interview or test. "


def _check_raw_text(kind: str, raw_text: str) -> None:
    """Refuse raw_text on any kind but a resource, and a raw copy over the page-size cap."""
    if kind != "resource":
        raise invalid("raw_text is only for kind resource.")
    check_page_size(raw_text)  # the raw/ copy is a page too


def _note_problems(kind: str, fields: dict) -> list[str]:
    """Every reason `fields` does not fit a new `kind` (unknown names, values outside an enum),
    so a client fixes its call in one retry instead of one per field."""
    extra = set(fields) - ADD_FIELDS[kind]
    problems = []
    if extra:
        problems.append(
            f"Fields not allowed on a {kind}: {', '.join(sorted(extra))}; allowed: "
            f"{', '.join(sorted(ADD_FIELDS[kind]))}."
        )
    if kind == "track" and not isinstance(fields.get("path", ""), str):
        problems.append("path must be a short string, such as placement.")
    problems += [
        f"{name} must be one of {', '.join(sorted(allowed))}."
        for name, value in fields.items()
        if (allowed := ENUMS.get((kind, name)))
        and (not isinstance(value, str) or value not in allowed)
    ]
    return problems


def _note_body(kind: str, title: str, fields: dict) -> str:
    """The starting text of a new page: its headings, empty for the caller to fill by patch."""
    if kind == "decision":
        return f"# {title}{DECISION_BODY}"
    if kind == "track":  # a study plan or sprint: `- [ ] ` steps
        return f"# {title}\n\n## Steps\n"
    if kind == "note" and fields.get("note_type") == "permanent":
        return f"# {title}\n\n## Notes\n\n## Links\n"
    if kind == "note" and PLAYBOOK_TAG in (fields.get("tags") or ()):
        return (
            f"# {title}\n\n## Cue\n\n## Steps\n\n## Pitfalls\n\n## Done when\n\n"
            "## Evidence\n\n## Confidence\n"
        )
    return f"# {title}\n\n## Notes\n"


def _note_fill_hints(kind: str, fields: dict) -> str:
    """The `next` text that tells the caller which headings of a new note to fill."""
    if kind != "note":
        return ""
    permanent = PERMANENT_FILL if fields.get("note_type") == "permanent" else ""
    playbook = PLAYBOOK_FILL if PLAYBOOK_TAG in (fields.get("tags") or ()) else ""
    return permanent + playbook


def _cue_line(name: str, limit: int, value: Any) -> str:
    """A loop's `trigger` or `blocker` as one checked line; a refusal names the field."""
    line = " ".join(value.split()) if isinstance(value, str) else ""
    if not line or len(line) > limit:
        raise invalid(
            f"{name} must be one line of 1 to {limit} characters"
            + (
                ": a date like 2026-12-10, a topic phrase or an app name."
                if name == "trigger"
                else ": a [[page id]] or free text."
            )
        )
    if why := claims.unsafe(line):
        raise invalid(f"{name} cannot hold {why}.")
    return line


def _cue_words(value: Any) -> list[str]:
    """`fields.cues` (a list of words, or one string) as 1 to CUE_MAX lower-case one-line cues of
    up to CUE_WORDS words, each with a content word; a refusal says what to give."""
    items = value if isinstance(value, list) else [value]
    cues = (
        list(dict.fromkeys(loops.stored_cues(items)))
        if all(isinstance(i, str) for i in items)
        else []
    )
    if (
        not 0 < len(cues) <= loops.CUE_MAX
        or any(len(c) > loops.CUE_CHARS or len(c.split()) > loops.CUE_WORDS for c in cues)
        or not all(map(prime.matching.stems, cues))
    ):
        raise invalid(
            f"cues must be 1 to {loops.CUE_MAX} words or short phrases (up to {loops.CUE_WORDS} "
            f"words, {loops.CUE_CHARS} characters), each a topic that should bring this up."
        )
    if why := claims.unsafe(" ".join(cues)):
        raise invalid(f"cues cannot hold {why}.")
    return cues


def _checked_cues(fields: dict) -> dict:
    """`fields` with a given `cues` checked and cleaned (`_cue_words`)."""
    return fields if fields.get("cues") is None else {**fields, "cues": _cue_words(fields["cues"])}


def _derived_cues(kind: str, title: str, fields: dict) -> dict:
    """`fields` with the keyword fallback as `cues`, for a loop or decision that names no cue or
    trigger and whose title holds enough words; written once, so the page shows why it fires."""
    named = fields.get("cues") or fields.get("trigger")
    if kind in CUED_KINDS and not named and (cues := loops.cue_terms(title)):
        return {**fields, "cues": cues}
    return fields


def _check_options(fields: dict) -> None:
    """A decision's `options` (2 to 6 short strings) and its `chosen` one."""
    opts, chosen = fields.get("options"), fields.get("chosen")
    if opts is not None and not (
        isinstance(opts, list)
        and 2 <= len(opts) <= 6
        and all(isinstance(o, str) and 0 < len(o.strip()) <= 80 for o in opts)
    ):
        raise invalid("options must be a list of 2 to 6 strings of 80 characters or fewer.")
    if chosen is not None and (opts is None or chosen not in opts):
        raise invalid("chosen must be one of options (and needs options).")


def _review_day(decided_on: str) -> str:
    """The day a decision made on `decided_on` is followed up, REVIEW_DAYS later."""
    day = loops.parse_day(decided_on)
    if day is None:  # the caller checked the date, so it parses
        raise invalid("date must be a date like 2026-11-30.")
    return (day + timedelta(days=loops.REVIEW_DAYS)).isoformat()


def _check_series(fields: dict) -> None:
    """A note's or resource's `series` reads `<name>, N of M` (lecture 3 of 12), 1 <= N <= M."""
    if "series" in fields and series_parts(fields["series"]) is None:
        raise invalid('series must read like "Operating systems, 3 of 12".')


def _link_forms(fields: dict) -> None:
    """Write every link field, and `project`, as `[[id]]` links, in place."""
    for name in (n for n in LINK_FIELDS if n in fields):  # WIKI_DEFAULTS set each kind's own
        v = fields.get(name)
        items = v if isinstance(v, list) else [v] if v else []
        fields[name] = [s if s.startswith("[[") else f"[[{s}]]" for s in map(str, items)]
    if fields.get("project"):
        t = _edge_targets(fields["project"])
        fields["project"] = f"[[{t[0]}]]" if t else str(fields["project"])


class AddTools(SyllabusTools):
    """keepfold_add and the pages it writes."""

    def keepfold_add(
        self,
        kind: AddKind,
        title: str,
        *,
        parent: str | None = None,
        areas: list[str] | None = None,
        fields: dict[str, Any] | None = None,
        raw_text: str | None = None,
        force: bool = False,
        syllabus: list[dict[str, Any]] | None = None,
        key: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        # a <private> span is never written; relative dates get their day
        title, raw_text = _unprivate(title), _unprivate(raw_text)
        fields = {k: _unprivate(v) for k, v in (fields or {}).items()}
        if kind == "handoff":
            return self._add_handoff(title, parent, raw_text, fields)
        title = self._pin_dates(kind, title, fields)
        left = AREAS_LEFT if areas and kind != "concept" else ""
        if raw_text is not None:
            _check_raw_text(kind, raw_text)
        if kind == "note" and fields.get("note_type") == "fleeting":
            return self._add_fleeting(title, left)
        if kind == "person":
            return self._add_person(title, fields, left)
        if syllabus is not None:
            return self._add_syllabus_track(kind, title, fields, syllabus, force=force, left=left)
        if kind in CATALOG_KINDS:
            nid = self._add_catalog(kind, title, parent, fields, force=force, areas=areas)
        else:  # a page added after the chat read outside text says so (`exposed`)
            left += _fold_assessment_kind(kind, fields)
            nid = self._add_note(
                kind,
                title,
                parent,
                fields,
                force,
                raw_text=raw_text,
                exposed=self.live_session.exposed,
            )
        return self._added(kind, nid, title, fields, left)

    def _pin_dates(self, kind: str, title: str, fields: dict) -> str:
        """The title with its relative dates pinned to a day (`fields.summary` too, in place)."""
        if kind not in PIN_KINDS or not (today := _pin_day(self)):
            return title
        from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

        if isinstance(fields.get("summary"), str):
            fields["summary"] = dates.pin(fields["summary"], today)
        return dates.pin(title, today)

    def _add_syllabus_track(
        self, kind: str, title: str, fields: dict, syllabus: Any, *, force: bool, left: str
    ) -> dict[str, Any]:
        """A track with its units and lessons (`syllabus`), or the lessons added to the open
        track of that title."""
        if kind != "track":
            raise invalid("syllabus is only for kind track.")
        if self.live_session.mode == "review":
            raise VaultError(
                "read_only_mode",
                "Review mode cannot add a track; note it and add it in a learn session.",
            )
        nid, lessons, appended = self._add_track_syllabus(title, fields, syllabus, force)
        if appended:
            hint = self.sessions.note(
                "patched",
                change={
                    "tool": "patch",
                    "id": nid,
                    "kind": "track",
                    "op": "append_to_section",
                    "target": "syllabus",
                },
            )
            path = self.vault.path_for("track", nid).relative_to(self.vault.root).as_posix()
            out = {"id": nid, "path": path, "next": self._next(MORE_NEXT) + hint}
        else:
            out = self._added("track", nid, title, fields, left)
        out["syllabus"] = {"lessons": lessons, "appended": appended}
        out["next"] = (
            SYLLABUS_NEXT.format(n=lessons, s="s" * (lessons != 1), track=nid) + out["next"]
        )
        return out

    def _add_fleeting(self, title: str, left: str) -> dict[str, Any]:
        """A fleeting note is one inbox.md line, not a file."""
        nid = inbox_add(self.vault, title, "fleeting")
        hint = self.sessions.note(
            "added",
            change={
                "tool": "add",
                "id": nid,
                "kind": "note",
                "op": "create",
                "target": None,
                "note_type": "fleeting",
            },
        )
        return {"id": nid, "path": "inbox.md", "next": left + self._next(MORE_NEXT) + hint}

    def _add_person(self, title: str, fields: dict, left: str) -> dict[str, Any]:
        """A person page: private unless fields.private is false; id people/<slug>."""
        pid = people.add(self.vault, title, fields)
        hint = self.sessions.note(
            "added",
            change={"tool": "add", "id": pid, "kind": "person", "op": "create", "target": None},
        )
        return {
            "id": pid,
            "path": f"{pid}.md",
            "next": left + "Fill '## Who they are to me' and '## How I write to them' "
            f"with keepfold_patch(id='{pid}') from what the user tells you." + hint,
        }

    def _add_catalog(
        self, kind: str, title: str, parent: str | None, fields: dict, *, force: bool, areas
    ) -> str:
        """A domain, area or concept, through the catalog (only a concept takes areas)."""
        if self.live_session.mode == "review":
            raise VaultError(
                "read_only_mode",
                f"Review mode cannot add a {kind}; note it and add it in a learn session.",
            )
        if set(fields) - {"aliases", "requires"}:
            raise invalid(f"A {kind} takes only aliases and requires in fields.")
        return self.catalog.add(
            kind,
            title,
            parent,
            fields.get("aliases") or [],
            fields.get("requires") or [],
            force,
            (areas if kind == "concept" else None) or [],
            skip=self._space_held(),
        )

    def _added(self, kind: str, nid: str, title: str, fields: dict, left: str) -> dict[str, Any]:
        """The answer for a page just written: id, path, `next` and any topic filing."""
        adopted = kind in CATALOG_KINDS and self.catalog.adopted
        change = {
            "tool": "add",
            "id": nid,
            "kind": kind,
            "op": "adopt" if adopted else "create",
            "target": None,
            **({"note_type": fields.get("note_type")} if kind == "note" else {}),
        }
        hint = self.sessions.note("added", nid if kind == "concept" else None, change=change)
        path = self.vault.path_for(kind, nid).relative_to(self.vault.root).as_posix()
        left += (
            kind_hint(kind, title)
            + _track_path_hint(kind, fields)
            + self._track_subject_hint(kind, fields)
            + (NO_DATE if kind == "assessment" and not fields.get("date") else "")
            + (
                CUE_ASK
                if kind == "loop" and not (fields.get("trigger") or fields.get("cues"))
                else ""
            )
        )
        if kind == "application" and access.scope_page(self._scopes(), "profile"):
            left += eligible_next(self.vault, fields, local_day(self._now()))
        out = {"id": nid, "path": path, "next": left + self._next(MORE_NEXT) + hint}
        if kind in ("resource", "note"):
            auto = self._auto_topic(kind, nid, fields)
            out["next"] = auto.pop("next", "") + out["next"]
            out.update(auto)
        out["next"] = _note_fill_hints(kind, fields) + out["next"]
        if adopted:
            out["adopted"] = True  # the hand-made note was registered in the catalog as is
        return out

    def _track_subject_hint(self, kind: str, fields: dict) -> str:
        """The `next` text for a track whose `subject` names nothing in the catalog: the Study
        view lists a track's concepts by that name, so a sentence there matches the wrong ones."""
        if kind != "track":
            return ""
        hide = self._hidden()
        bad = []
        for name in _names_in(fields.get("subject")):
            try:
                self.catalog.resolve(str(name).strip(), ("domain", "area", "concept"), skip=hide)
            except VaultError:
                bad.append(str(name))
        if not bad:
            return ""
        return (
            f"subject {', '.join(repr(b) for b in bad)} names no domain, area or concept, so "
            "the Study view cannot list this plan's concepts: add the domain with "
            "keepfold_add kind domain, then keepfold_patch(op='set_field', target='subject', "
            "text='<domain id>'). "
        )

    def _add_handoff(self, text: str, parent, raw_text, fields: dict) -> dict[str, Any]:
        """HANDOFF: a short note for the user's next AI app (title is its text; fields.scope,
        default all, limits it to apps whose profile has that scope; fields.to names the one app
        that gets it). Not a page: one file
        under .keepfold/handoff/ (prime.handoff_save), served once, gone after 7 days. The
        sender is the session's client, stamped here; the text is never logged."""
        if parent or raw_text is not None or set(fields) - {"scope", "to"}:
            raise invalid("A handoff takes only title (its text), fields.scope and fields.to.")
        # fail closed: another app would read the note, so outside text or private browsing
        # must not be able to write one
        if self.live_session.exposed:
            raise VaultError(
                "refused_exposed",
                "This chat has read outside text (a source, a "
                "raw file or a past chat), so it cannot leave a handoff note; ask "
                "the user to leave the note themselves or to start a clean chat.",
            )
        if self.private:
            raise VaultError(
                "refused",
                "This server is for local models only and reads private "
                "browsing, so it cannot leave a note for other AI apps; ask the "
                "user to leave the note themselves.",
            )
        hid = prime.handoff_save(
            self.vault,
            text,
            fields.get("scope", "all"),
            self.sessions.client,
            self._now(),
            to=fields.get("to"),
        )
        hint = self.sessions.note("added")
        return {
            "id": hid,
            "next": "Saved. The user's next AI app gets it once, in its first "
            f"prime, within {prime.HANDOFF_DAYS} days; this app does not. " + hint,
        }

    def _auto_topic(self, kind: str, nid: str, fields: dict) -> dict:
        """File a new public resource or note under its nearest topic hub
        when confident, else suggest the top 3. Nothing without the embedder, when
        fields.related already names a hub, or for a hub; it never fails the add."""
        from keepfold import semantic, topics

        tags = fields.get("tags")
        embed = semantic.embedder_at(self.vault.root)  # never downloads
        if embed is None or (isinstance(tags, list) and "topic" in tags):
            return {}
        try:
            self.index.refresh()
            tree = topics.tree(self.index)
            n = self.index._notes.get(nid)  # absent when private, or under a private area
            if n is None or topics.page_hubs({"fields": fields}, tree.parent):
                return {}
            a = topics.attach_text(self.index, embed, semantic._text(n))
            if a.hub:
                topics.place(self.vault, nid, [a.hub], kind)
        except Exception as e:  # the page is written; a broken model or hub must not undo that
            logging.getLogger(__name__).warning("topic attach skipped: %s", e)
            return {}
        if a.hub:
            self.sessions.note(
                "patched",
                change={
                    "tool": "patch",
                    "id": nid,
                    "kind": kind,
                    "op": "set_topics",
                    "target": a.hub,
                },
            )
            return {
                "topic": {"id": a.hub, "title": _wrap(a.hub, tree.title[a.hub])},
                "next": f"Filed under [[{a.hub}]]; if that is wrong, fix it with "
                "keepfold_patch op=set_topics. ",
            }
        if not a.top:
            return {}
        return {
            "topic_suggestions": [
                {"id": h, "title": _wrap(h, tree.title[h]), "score": round(s, 3)} for h, s in a.top
            ],
            "next": "No topic was a clear fit. If one of topic_suggestions clearly fits, "
            f"file it with keepfold_patch(id='{nid}', op='set_topics', target='', "
            "text='<hub id>'); else leave the page unfiled. ",
        }

    def _add_note(
        self,
        kind: str,
        title: str,
        parent: str | None,
        fields: dict,
        force: bool,
        *,
        raw_text: str | None = None,
        exposed: bool = False,
    ) -> str:
        """Write a new page of `kind` and return its id; every check runs before any write."""
        fields = self._checked_fields(kind, fields, raw_text)
        if kind == "note":  # an AI app's note starts a seedling; only the user moves it on
            fields = {"maturity": "seedling", **fields}
        if not page_slug(title):
            raise invalid("The title needs at least one letter or digit.")
        domain = self._mistake_domain(parent, fields) if kind == "mistake" and parent else ""

        def exists(s: str) -> bool:
            return self.vault.path_for(
                kind, self._with_domain(domain, s)[:81].rstrip("-.")
            ).is_file()

        base = self._with_domain(domain, existing_id(title, exists))[:81].rstrip("-.")
        self._refuse_duplicates(kind, title, base, force)
        nid = self._free_id(kind, base, raw_text)
        if kind == "assessment":  # after the duplicate check: these may create concepts
            fields = self._assessment_links(title, fields)
        elif kind == "application":
            fields = self._application_links(title, fields)
        body = _note_body(kind, title, fields)
        if kind in WIKI_DEFAULTS:
            fields = {"kind": kind, **fields}
        fields = _derived_cues(kind, title, fields)
        if exposed:  # server-stamped: never in ADD_FIELDS, so never from tool input
            fields = {**fields, "exposed": True}
        self._store_note(kind, nid, {"title": title, **fields}, body, raw_text)
        return nid

    def _checked_fields(self, kind: str, fields: dict, raw_text: str | None) -> dict:
        """`fields` checked against the kind and filled with its defaults and link forms."""
        if problems := _note_problems(kind, fields):
            raise invalid(" ".join(problems))
        if kind == "note" and "scope" in fields and fields["scope"] not in access.SCOPES:
            raise invalid(f"scope must be one of {', '.join(access.SCOPES)}.")
        if kind == "assessment":
            check_assessment_result(fields.get("score"), fields.get("date"))
        if kind == "application":
            fields = planner.check_rules(fields)
        if kind == "track":
            fields = planner.check_course(fields)
        if kind == "assessment" and fields.get("course") is not None:
            fields = {**fields, "course": planner.course_link(self.vault, fields["course"])}
        if kind in WIKI_DEFAULTS:
            fields = self._wiki_fields(kind, fields, raw_text)
        if kind == "problem" and fields.get("concepts") is not None:  # unknown -> did_you_mean
            v = fields["concepts"]
            fields = {
                **fields,
                "concepts": [
                    f"[[{self._concept(_target(n) or str(n))}]]"
                    for n in (v if isinstance(v, list) else [v])
                ],
            }
        return fields

    def _mistake_domain(self, parent: str, fields: dict) -> str:
        """The domain a mistake's slug sits under; it links its concept (in place)."""
        cid = self._concept(parent)
        fields.setdefault("concepts", [f"[[{cid}]]"])
        return self.catalog.entries[cid].domain

    @staticmethod
    def _with_domain(domain: str, slug: str) -> str:
        return f"{domain}.{slug}" if domain else slug

    def _refuse_duplicates(self, kind: str, title: str, base: str, force: bool) -> None:
        """Refuse a title that looks like an existing page, naming it, unless `force`."""
        self.index.refresh()
        dups = self.index.title_matches(title, kind, 3)
        if (
            self.vault.path_for(kind, base).is_file()
            and base not in dups
            and base not in self._space_held()
        ):
            dups.insert(0, base)
        if kind in ("assessment", "track"):  # a finished page is not a duplicate of the next round
            dups = [d for d in dups if self._open_page(kind, d)]
        if dups and not force:
            e = VaultError(
                "duplicate_suggested",
                f"'{title}' looks like {', '.join(dups)}; use the existing one or pass force=true.",
            )
            e.did_you_mean = dups
            raise e

    def _free_id(self, kind: str, base: str, raw_text: str | None) -> str:
        """`base`, or `base-2`, `base-3`... the first id no page (nor raw file) uses yet."""
        raw = self.vault.root / "raw"
        nid, n = base, 2
        while self.vault.path_for(kind, nid).is_file() or (
            raw_text is not None and (raw / f"{nid}.md").exists()
        ):
            nid = f"{base[:78].rstrip('-.')}-{n}"
            n += 1
        return nid

    def _store_note(
        self, kind: str, nid: str, fields: dict, body: str, raw_text: str | None
    ) -> None:
        """Create the page, and its raw/ copy under one lock when there is raw text."""
        if raw_text is None:
            self.vault.create_note(kind, nid, fields, body)
            return
        raw = self.vault.root / "raw" / f"{nid}.md"
        with self.vault.transaction():  # raw/ files are written once and never overwritten
            if raw.exists():
                raise invalid(f"raw/{nid}.md already exists; retry the add.")
            self.vault.create_note(kind, nid, {**fields, "source": f"raw/{nid}.md"}, body)
            self.vault.write_text(raw, raw_text)

    def _open_page(self, kind: str, nid: str) -> bool:
        """Whether an assessment is still pending, or a track still going (a dup worth asking
        about); a page that cannot be read counts as open."""
        try:
            n = self.vault.read(kind, nid)
        except VaultError:
            return True
        if kind == "track":
            return not planner.ended(n)
        return n.fields.get("outcome", "pending") == "pending"

    def _assessment_links(self, title: str, fields: dict) -> dict:
        """fields.concepts (names) and the names in fields.tests become `tests` weights on
        `<kind>:<id>` (a known domain, area or concept, else a concept made by _link_names; a
        refused name goes to inbox.md), so the planner and the graph see them. With no
        `application`, the public application of the same company is linked."""
        fields, hide = dict(fields), self._hidden()
        concepts, tests = fields.pop("concepts", None), fields.get("tests")
        names = _names_in(concepts)
        if isinstance(tests, list):
            names, tests = [*tests, *names], {}
        weights, todo = self._known_tests(tests, hide)
        todo += [(str(n), 1) for n in names]
        self._link_unknown(weights, todo, hide)
        if weights or tests is not None:
            fields["tests"] = weights
        if not fields.get("application"):
            me = {**fields, "title": title}
            apps = [
                n.id
                for n in self.vault.iter_notes("application")
                if not is_private(n) and _same_company(me, n.fields)
            ]
            if apps:
                fields["application"] = f"[[{apps[0]}]]"
        return fields

    def _known_tests(self, tests: Any, hide) -> tuple[dict, list]:
        """Split a `tests` dict into weights on pages Keepfold knows, and the (name, weight)
        pairs it does not know yet."""
        out, todo = {}, []
        for k, w in tests.items() if isinstance(tests, dict) else ():
            try:
                i = self.catalog.resolve(_target(k) or str(k), CATALOG_KINDS, skip=hide)
                out[f"{self.catalog.entries[i].kind}:{i}"] = w
            except VaultError:
                if ":" in str(k):
                    out[k] = w  # an id key Keepfold does not know (yet): kept as written
                else:
                    todo.append((str(k), w))
        return out, todo

    def _link_unknown(self, out: dict, todo: list, hide) -> None:
        """Weight each unknown (name, weight) on a concept, in `out`; a name that cannot be
        one goes to inbox.md."""
        for (name, w), (_, cid, _) in zip(
            todo, self._link_names([n for n, _ in todo], hide), strict=True
        ):
            if cid:
                out.setdefault(f"concept:{cid}", w)
            else:
                inbox_add(self.vault, name, "tested by an assessment")

    def _application_links(self, title: str, fields: dict) -> dict:
        """fields.assessment(s) as `[[id]]` links when the page exists (by id or title slug),
        plus every public assessment of the same company."""
        fields = dict(fields)
        one, many = fields.pop("assessment", None), fields.get("assessments")
        names = [*_names_in(many), *([one] if one else [])]
        found = {n.id: n for n in self.vault.iter_notes("assessment") if not is_private(n)}
        me = {**fields, "title": title}
        links = [
            f"[[{t}]]"
            if (t := _target(n) or existing_id(str(n), found.__contains__)) in found
            else str(n)
            for n in names
        ]
        links += [f"[[{i}]]" for i, n in found.items() if _same_company(me, n.fields)]
        if links:
            fields["assessments"] = list(dict.fromkeys(links))
        return fields

    def _page_id(self, ref) -> str | None:
        """The page `ref` (an id or `[[id]]`) names, if it exists (private pages too: the
        owner's own vault), else None."""
        t = _target(ref)
        return (
            t
            if t and any(self.vault.path_for(k, t).is_file() for k in self.vault.KIND_DIRS)
            else None
        )

    def _cue_fields(self, fields: dict) -> dict:
        """A loop's `trigger`, `blocker` and `evidence` checked and stored as one-line text and
        `[[id]]` links (`expires` is dated by the caller); a refusal names the field."""
        fields = dict(fields)
        for name, limit in (("trigger", loops.TRIGGER_CHARS), ("blocker", loops.BLOCKER_CHARS)):
            if fields.get(name) is not None:
                fields[name] = _cue_line(name, limit, fields[name])
        if (t := fields.get("trigger")) and loops._DATE.match(t) and not loops.parse_day(t):
            raise invalid("trigger looks like a date but is not one; use YYYY-MM-DD.")
        if (b := fields.get("blocker")) and (m := loops._WIKI_ID.fullmatch(b)):
            fields["blocker"] = self._blocker_link(m[1])
        if (ev := fields.get("evidence")) is not None:
            fields["evidence"] = self._evidence_links(ev if isinstance(ev, list) else [ev])
        if ("blocker" in fields or "expires" in fields) and "trigger" not in fields:
            raise invalid("blocker and expires belong to a trigger; give fields.trigger too.")
        return fields

    def _blocker_link(self, ref: str) -> str:
        """A blocker's `[[id]]` as the page's own id, or a refusal naming the missing page."""
        if not (page := self._page_id(ref)):
            raise invalid(
                f"blocker [[{ref}]] is not a page; give an existing page id, "
                "or free text without [[ ]]."
            )
        return f"[[{page}]]"

    def _evidence_links(self, evidence: list) -> list[str]:
        """Evidence entries as `[[id]]` links, each an existing page; at most EVIDENCE_MAX."""
        ids = [self._page_id(e) if isinstance(e, str) else None for e in evidence]
        if not ids or len(ids) > loops.EVIDENCE_MAX or None in ids:
            bad = [str(e) for e, i in zip(evidence, ids, strict=False) if i is None]
            raise invalid(
                f"evidence must be 1 to {loops.EVIDENCE_MAX} existing page ids"
                + (f"; no such page: {', '.join(bad)}." if bad else ".")
            )
        return [f"[[{i}]]" for i in dict.fromkeys(ids)]

    def _wiki_fields(self, kind: str, fields: dict, raw_text: str | None) -> dict:
        """Defaults, [[link]] form and the rules for a new resource/note/project/decision."""
        fields = {**WIKI_DEFAULTS[kind], **fields}
        if kind in ("decision", "loop"):
            fields.setdefault("date", local_day(self._now()))
        for name in ("date", "due", "review_on", "expires"):
            if fields.get(name) is not None and not loops.parse_day(fields[name]):
                raise invalid(f"{name} must be a date like 2026-11-30.")
        if kind == "loop":
            fields = self._cue_fields(fields)
            check_minute("remind_at", fields.get("remind_at", ""))  # "" (none) passes
        fields = _checked_cues(fields)  # only a loop or decision may hold `cues` (ADD_FIELDS)
        if kind == "decision":  # follow up REVIEW_DAYS after the decision
            _check_options(fields)
            fields.setdefault("review_on", _review_day(fields["date"]))
        _check_series(fields)
        _link_forms(fields)
        if fields.get("source") is not None:
            if raw_text is not None:
                raise invalid("Pass raw_text or fields.source, not both.")
            self._raw_path(str(fields["source"]))
        if raw_text is not None:
            scan_secrets(raw_text)  # before the note exists, so a refusal leaves nothing behind
        if fields.get("note_type") == "permanent":
            self._check_permanent_links(fields)
        return fields

    def _check_permanent_links(self, fields: dict) -> None:
        """A permanent note links to an existing page, unless the vault has no note yet."""
        linked = any(
            self.vault.path_for(k, t).is_file()
            for t in _edge_targets(fields["related"])
            for k in self.vault.KIND_DIRS
        )
        root = self.vault.root
        empty = not any(
            any((root / d).glob("*.md")) for k in ("note", "concept") for d in self.vault.dirs(k)
        )
        if not linked and not empty:
            raise invalid(
                "A permanent note must link to at least one existing page: pass "
                "fields.related with page ids, then give each link a short reason "
                "in ## Links."
            )
