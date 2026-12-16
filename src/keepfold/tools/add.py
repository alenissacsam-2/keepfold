"""keepfold_add: a new page (concept, problem, note, resource, decision, ...) and its links.
A mixin of `keepfold.tools.keepfold.Keepfold`."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

from keepfold import access, claims, loops, people, planner, prime, render
from keepfold.catalog import KINDS as CATALOG_KINDS
from keepfold.catalog import inbox_add, page_slug
from keepfold.events import check_assessment_result, local_day
from keepfold.index import _edge_targets, _target, _wrap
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
from keepfold.vault import ENUMS, VaultError, check_page_size, invalid, is_private, scan_secrets

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

AREAS_LEFT = "Saved without the areas: only a concept takes areas. "
NO_DATE = (
    "No date yet: ask the user for it, then keepfold_patch set_field date (YYYY-MM-DD); "
    "a date only in the text is never seen. "
)
# 3 Dec: wrong-kind hints; the page is still written, so "prepare stories for interviews" can
# stay a loop. Where a model reads an exam or a sprint as a loop, project or note, it says so.
EXAM_HINT = (
    "If this is an exam, test, OA or interview itself, add it as an assessment with "
    "fields.date and set this {kind}'s status dropped (a project: archived). "
)
PLAN_HINT = (
    "A study plan or sprint is a track (kind=track), not a {kind}: if so, add it as one "
    "and set this one's status dropped (a project: archived). "
)
# fields.kind spellings seen in a vault, folded to the four an assessment takes
ASSESSMENT_KIND_FOLD = {"online assessment": "oa", "aptitude": "oa", "exam": "test"}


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


class AddTools:
    """keepfold_add and the pages it writes."""

    def keepfold_add(
        self,
        kind: Literal[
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
        ],
        title: str,
        parent: str | None = None,
        areas: list[str] | None = None,
        fields: dict[str, Any] | None = None,
        raw_text: str | None = None,
        force: bool = False,
        key: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        # L1: a <private> span is never written; relative dates get their day
        title, raw_text = _unprivate(title), _unprivate(raw_text)
        fields = {k: _unprivate(v) for k, v in (fields or {}).items()}
        if kind == "handoff":
            return self._add_handoff(title, parent, raw_text, fields)
        if kind in PIN_KINDS and (today := _pin_day(self)):
            from keepfold import dates  # its rules take ~0.1 s to compile: off the MCP start

            title = dates.pin(title, today)
            if isinstance(fields.get("summary"), str):
                fields["summary"] = dates.pin(fields["summary"], today)
        # 29 Nov: Chat models send areas with every kind; refusing cost a failed call each time
        left = AREAS_LEFT if areas and kind != "concept" else ""
        areas = areas if kind == "concept" else None
        if raw_text is not None and kind != "resource":
            raise invalid("raw_text is only for kind resource.")
        if raw_text is not None:
            check_page_size(raw_text)  # the raw/ copy is a page too (G23)
        if kind == "note" and fields.get("note_type") == "fleeting":
            # a fleeting note is one inbox.md line, not a file (phase4-wiki.md §2a)
            nid = inbox_add(self.vault, title, "fleeting")
            hint = self.sessions.note(
                "added",
                change={
                    "tool": "add",
                    "id": nid,
                    "kind": kind,
                    "op": "create",
                    "target": None,
                    "note_type": "fleeting",
                },
            )
            return {"id": nid, "path": "inbox.md", "next": left + self._next(MORE_NEXT) + hint}
        if kind == "person":  # V4: private unless fields.private is false; id people/<slug>
            pid = people.add(self.vault, title, fields)
            hint = self.sessions.note(
                "added",
                change={"tool": "add", "id": pid, "kind": kind, "op": "create", "target": None},
            )
            return {
                "id": pid,
                "path": f"{pid}.md",
                "next": left + "Fill '## Who they are to me' and '## How I write to them' "
                f"with keepfold_patch(id='{pid}') from what the user tells you." + hint,
            }
        if kind in CATALOG_KINDS:
            if self.session.mode == "review":
                raise VaultError(
                    "read_only_mode",
                    f"Review mode cannot add a {kind}; note it and add it in a learn session.",
                )
            extra = set(fields) - {"aliases", "requires"}
            if extra:
                raise invalid(f"A {kind} takes only aliases and requires in fields.")
            nid = self.catalog.add(
                kind,
                title,
                parent,
                fields.get("aliases") or [],
                fields.get("requires") or [],
                force,
                areas or [],
            )
        else:  # G-Q9-15: a page added after the chat read outside text says so (`exposed`)
            if kind == "assessment" and isinstance(k := fields.get("kind"), str):
                k = k.strip().lower()
                k = fields["kind"] = ASSESSMENT_KIND_FOLD.get(k, k)
                if k not in ASSESSMENT_KINDS:
                    left += f"fields.kind {k!r} is not oa, mock, interview or test. "
            nid = self._add_note(
                kind, title, parent, fields, force, raw_text, exposed=self.session.exposed
            )
        adopted = kind in CATALOG_KINDS and self.catalog.adopted
        hint = self.sessions.note(
            "added",
            nid if kind == "concept" else None,
            change={
                "tool": "add",
                "id": nid,
                "kind": kind,
                "op": "adopt" if adopted else "create",
                "target": None,
                **({"note_type": fields.get("note_type")} if kind == "note" else {}),
            },
        )
        path = self.vault.path_for(kind, nid).relative_to(self.vault.root).as_posix()
        left += kind_hint(kind, title) + (
            NO_DATE if kind == "assessment" and not fields.get("date") else ""
        )
        if kind == "application" and access.scope_page(self._scopes(), "profile"):
            left += eligible_next(self.vault, fields, local_day(self._now()))
        out = {"id": nid, "path": path, "next": left + self._next(MORE_NEXT) + hint}
        if kind in ("resource", "note"):
            auto = self._auto_topic(kind, nid, fields)
            out["next"] = auto.pop("next", "") + out["next"]
            out.update(auto)
        if kind == "note" and PLAYBOOK_TAG in (fields.get("tags") or ()):
            out["next"] = (
                "Fill ## Cue, ## Steps and ## Evidence with keepfold_patch "
                "append_to_section (Evidence: [[page]] links or event ids, plus a "
                "one-line contrast), then ask the user to confirm it. "
            ) + out["next"]
        if kind == "note" and fields.get("note_type") == "permanent":
            out["next"] = (
                "Append each link with a short reason under ## Links "
                "(keepfold_patch append_to_section). "
            ) + out["next"]
        if adopted:
            out["adopted"] = True  # the hand-made note was registered in the catalog as is
        return out

    def _add_handoff(self, text: str, parent, raw_text, fields: dict) -> dict[str, Any]:
        """HANDOFF: a short note for the user's next AI app (title is its text; fields.scope,
        default all, limits it to apps whose profile has that scope). Not a page: one file
        under .keepfold/handoff/ (prime.handoff_save), served once, gone after 7 days. The
        sender is the session's client, stamped here; the text is never logged."""
        if parent or raw_text is not None or set(fields) - {"scope"}:
            raise invalid("A handoff takes only title (its text) and fields.scope.")
        # fail closed: another app would read the note, so outside text or private browsing
        # must not be able to write one
        if self.session.exposed:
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
            self.vault, text, fields.get("scope", "all"), self.sessions.client, self._now()
        )
        hint = self.sessions.note("added")
        return {
            "id": hid,
            "next": "Saved. The user's next AI app gets it once, in its first "
            f"prime, within {prime.HANDOFF_DAYS} days; this app does not. " + hint,
        }

    def _auto_topic(self, kind: str, nid: str, fields: dict) -> dict:
        """REVIEW-1005 §5.4: file a new public resource or note under its nearest topic hub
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
        raw_text: str | None = None,
        exposed: bool = False,
    ) -> str:
        extra = set(fields) - ADD_FIELDS[kind]
        problems = (
            [
                f"Fields not allowed on a {kind}: {', '.join(sorted(extra))}; allowed: "
                f"{', '.join(sorted(ADD_FIELDS[kind]))}."
            ]
            if extra
            else []
        )
        problems += [
            f"{name} must be one of {', '.join(sorted(allowed))}."
            for name, value in fields.items()
            if (allowed := ENUMS.get((kind, name)))
            and (not isinstance(value, str) or value not in allowed)
        ]
        if problems:  # all at once: a client fixes its call in one retry, not one per field
            raise invalid(" ".join(problems))
        if kind == "note" and "scope" in fields and fields["scope"] not in access.SCOPES:
            raise invalid(f"scope must be one of {', '.join(access.SCOPES)}.")  # G4 playbooks
        if kind == "assessment":
            check_assessment_result(fields.get("score"), fields.get("date"))
        if kind == "application":
            fields = planner.check_rules(fields)
        if kind in WIKI_DEFAULTS:
            fields = self._wiki_fields(kind, fields, raw_text)
        if kind == "problem" and fields.get("concepts") is not None:  # B9: unknown -> did_you_mean
            v = fields["concepts"]
            fields = {
                **fields,
                "concepts": [
                    f"[[{self._concept(_target(n) or str(n))}]]"
                    for n in (v if isinstance(v, list) else [v])
                ],
            }
        slug = page_slug(title)
        if not slug:
            raise invalid("The title needs at least one letter or digit.")
        if kind == "mistake" and parent:
            cid = self._concept(parent)
            domain = self.catalog.entries[cid].domain
            slug = f"{domain}.{slug}" if domain else slug
            fields.setdefault("concepts", [f"[[{cid}]]"])
        base = slug[:81].rstrip("-.")
        self.index.refresh()
        dups = self.index.title_matches(title, kind, 3)
        exists = self.vault.path_for(kind, base).is_file()
        if exists and base not in dups:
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
        raw = self.vault.root / "raw"
        nid, n = base, 2
        while self.vault.path_for(kind, nid).is_file() or (
            raw_text is not None and (raw / f"{nid}.md").exists()
        ):
            nid = f"{base[:78].rstrip('-.')}-{n}"
            n += 1
        if kind == "assessment":  # after the duplicate check: these may create concepts
            fields = self._assessment_links(title, fields)
        elif kind == "application":
            fields = self._application_links(title, fields)
        body = f"# {title}\n\n## Notes\n"
        if kind == "decision":
            body = f"# {title}{DECISION_BODY}"
        elif kind == "track":  # a study plan or sprint: `- [ ] ` steps (planner.plans)
            body = f"# {title}\n\n## Steps\n"
        elif fields.get("note_type") == "permanent" and kind == "note":
            body += "\n## Links\n"
        elif kind == "note" and PLAYBOOK_TAG in (fields.get("tags") or ()):
            body = (
                f"# {title}\n\n## Cue\n\n## Steps\n\n## Pitfalls\n\n## Done when\n\n"
                "## Evidence\n\n## Confidence\n"
            )  # G4 + R82 L1, filled by patch
        if kind in WIKI_DEFAULTS:
            fields = {"kind": kind, **fields}
        if exposed:  # server-stamped: never in ADD_FIELDS, so never from tool input
            fields = {**fields, "exposed": True}
        if raw_text is None:
            self.vault.create_note(kind, nid, {"title": title, **fields}, body)
            return nid
        with self.vault.lock():  # raw/ files are written once and never overwritten
            if (raw / f"{nid}.md").exists():
                raise invalid(f"raw/{nid}.md already exists; retry the add.")
            self.vault.create_note(
                kind, nid, {"title": title, **fields, "source": f"raw/{nid}.md"}, body
            )
            self.vault.write_text(raw / f"{nid}.md", raw_text)
        return nid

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
        cs, tests = fields.pop("concepts", None), fields.get("tests")
        names = [cs] if isinstance(cs, str) else cs if isinstance(cs, list) else []
        if isinstance(tests, list):
            names, tests = [*tests, *names], {}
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
        todo += [(str(n), 1) for n in names]
        for (name, w), (_, cid, _) in zip(
            todo, self._link_names([n for n, _ in todo], hide), strict=True
        ):
            if cid:
                out.setdefault(f"concept:{cid}", w)
            else:
                inbox_add(self.vault, name, "tested by an assessment")
        if out or tests is not None:
            fields["tests"] = out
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

    def _application_links(self, title: str, fields: dict) -> dict:
        """fields.assessment(s) as `[[id]]` links when the page exists (by id or title slug),
        plus every public assessment of the same company."""
        fields = dict(fields)
        one, v = fields.pop("assessment", None), fields.get("assessments")
        names = [
            *([v] if isinstance(v, str) else v if isinstance(v, list) else []),
            *([one] if one else []),
        ]
        found = {n.id: n for n in self.vault.iter_notes("assessment") if not is_private(n)}
        me = {**fields, "title": title}
        links = [
            f"[[{t}]]" if (t := _target(n) or page_slug(str(n))) in found else str(n) for n in names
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
        """R08: a loop's `trigger`, `blocker` and `evidence` checked and stored as one-line
        text and `[[id]]` links (`expires` is dated by the caller); a refusal names the field."""
        fields = dict(fields)
        for name, limit in (("trigger", loops.TRIGGER_CHARS), ("blocker", loops.BLOCKER_CHARS)):
            v = fields.get(name)
            if v is None:
                continue
            v = " ".join(v.split()) if isinstance(v, str) else ""
            if not v or len(v) > limit:
                raise invalid(
                    f"{name} must be one line of 1 to {limit} characters"
                    + (
                        ": a date like 2026-12-10, a topic phrase or an app name."
                        if name == "trigger"
                        else ": a [[page id]] or free text."
                    )
                )
            if why := claims.unsafe(v):
                raise invalid(f"{name} cannot hold {why}.")
            fields[name] = v
        if (t := fields.get("trigger")) and loops._DATE.match(t) and not loops.parse_day(t):
            raise invalid("trigger looks like a date but is not one; use YYYY-MM-DD.")
        if (b := fields.get("blocker")) and (m := loops._WIKI_ID.fullmatch(b)):
            if not self._page_id(m[1]):
                raise invalid(
                    f"blocker [[{m[1]}]] is not a page; give an existing page id, "
                    "or free text without [[ ]]."
                )
            fields["blocker"] = f"[[{self._page_id(m[1])}]]"
        if (ev := fields.get("evidence")) is not None:
            ev = ev if isinstance(ev, list) else [ev]
            ids = [self._page_id(e) if isinstance(e, str) else None for e in ev]
            if not ids or len(ids) > loops.EVIDENCE_MAX or None in ids:
                bad = [str(e) for e, i in zip(ev, ids, strict=False) if i is None]
                raise invalid(
                    f"evidence must be 1 to {loops.EVIDENCE_MAX} existing page ids"
                    + (f"; no such page: {', '.join(bad)}." if bad else ".")
                )
            fields["evidence"] = [f"[[{i}]]" for i in dict.fromkeys(ids)]
        if ("blocker" in fields or "expires" in fields) and "trigger" not in fields:
            raise invalid("blocker and expires belong to a trigger; give fields.trigger too.")
        return fields

    def _wiki_fields(self, kind: str, fields: dict, raw_text: str | None) -> dict:
        """Defaults, [[link]] form and the §2a rules for a new resource/note/project/decision."""
        fields = {**WIKI_DEFAULTS[kind], **fields}
        if kind in ("decision", "loop"):
            fields.setdefault("date", local_day(self._now()))
        for name in ("date", "due", "review_on", "expires"):
            if fields.get(name) is not None and not loops.parse_day(fields[name]):
                raise invalid(f"{name} must be a date like 2026-11-30.")
        if kind == "loop":
            fields = self._cue_fields(fields)
        if kind == "decision":  # SPEC §0 U7: follow up 21 days after the decision
            opts, chosen = fields.get("options"), fields.get("chosen")
            if opts is not None and not (
                isinstance(opts, list)
                and 2 <= len(opts) <= 6
                and all(isinstance(o, str) and 0 < len(o.strip()) <= 80 for o in opts)
            ):
                raise invalid("options must be a list of 2 to 6 strings of 80 characters or fewer.")
            if chosen is not None and (opts is None or chosen not in opts):
                raise invalid("chosen must be one of options (and needs options).")
            fields.setdefault(
                "review_on",
                (loops.parse_day(fields["date"]) + timedelta(days=loops.REVIEW_DAYS)).isoformat(),
            )
        for name in (n for n in LINK_FIELDS if n in fields):  # WIKI_DEFAULTS set each kind's own
            v = fields.get(name)
            items = v if isinstance(v, list) else [v] if v else []
            fields[name] = [s if s.startswith("[[") else f"[[{s}]]" for s in map(str, items)]
        if fields.get("project"):
            t = _edge_targets(fields["project"])
            fields["project"] = f"[[{t[0]}]]" if t else str(fields["project"])
        if fields.get("source") is not None:
            if raw_text is not None:
                raise invalid("Pass raw_text or fields.source, not both.")
            self._raw_path(str(fields["source"]))
        if raw_text is not None:
            scan_secrets(raw_text)  # before the note exists, so a refusal leaves nothing behind
        if fields.get("note_type") == "permanent":
            linked = any(
                self.vault.path_for(k, t).is_file()
                for t in _edge_targets(fields["related"])
                for k in self.vault.KIND_DIRS
            )
            r = self.vault.root
            empty = not any((r / "notes").glob("*.md")) and not any((r / "concepts").glob("*.md"))
            if not linked and not empty:
                raise invalid(
                    "A permanent note must link to at least one existing page: pass "
                    "fields.related with page ids, then give each link a short reason "
                    "in ## Links."
                )
        return fields
