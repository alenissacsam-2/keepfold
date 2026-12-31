"""A track's `syllabus`: the units and lessons of a subject, filed in one call.

A mixin of `keepfold.tools.add.AddTools`. Each unit becomes an area under the subject's domain,
each lesson a concept in it (a lesson that starts with a number gets that number as an alias),
and the track body gets `## <unit>` with one
`- [ ] [[concept]] lesson` step per lesson. A repeat call with the title of an open track appends
its units to that track, and a lesson already filed under the same domain is linked, not made again.

The lesson order is a suggested sequence (the track's steps), not a prerequisite: a lesson gets no
`requires` from it, so "needed first" never fires for a lesson the student has not reached. A
real prerequisite is one the AI app or the user states (a concept's `requires`). Tracks filed
before 1.0.1 have the lesson-before edge; `keepfold.topic_gaps` forgives it on read.
"""

from __future__ import annotations

import re
from typing import Any

from keepfold.catalog import existing_id, page_slug
from keepfold.tools.host import ToolHost
from keepfold.tools.limits import SYLLABUS_MAX
from keepfold.topic_gaps import SUGGESTED
from keepfold.vault import VaultError, invalid

NUMBER = re.compile(r"(\d+(?:\.\d+)*)[.):]?\s")  # "1.2 Checks and balances": alias "1.2"
UNIT_HEADING = re.compile(r"^## (.+?)\s*$", re.MULTILINE)


def clean(raw: Any, what: str) -> tuple[str, str]:
    """(tidied name, "") or ("", the problem) for a unit, lesson or subject name: plain text with
    a letter, as short as a concept's name."""
    from keepfold.safety_net import NAME_CHARS, NAME_WORDS  # safety_net imports the planner

    text = " ".join(raw.split()) if isinstance(raw, str) else ""
    if not re.search(r"[^\W\d_]", text) or "[" in text or "]" in text:
        return "", f"{what} {raw!r} must be plain text with a letter in it."
    if len(text) > NAME_CHARS or len(text.split()) > NAME_WORDS:
        return "", (
            f"{what} {text!r} has {len(text)} characters and {len(text.split())} words; "
            f"the limit is {NAME_CHARS} and {NAME_WORDS}."
        )
    return text, ""


def check(syllabus: Any) -> list[tuple[str, list[str]]]:
    """The syllabus as [(unit, [lesson, ...])] with every name tidied, or one refusal naming
    every problem, so a client fixes its call in one retry."""
    if not isinstance(syllabus, list) or not syllabus:
        raise invalid("syllabus must be a list of {unit, lessons: [...]}, one per unit, in order.")
    problems: list[str] = []
    units = []
    for i, item in enumerate(syllabus, 1):
        lessons = item.get("lessons") if isinstance(item, dict) else None
        if not isinstance(lessons, list) or not lessons:
            problems.append(f"syllabus[{i}] must be {{unit: <title>, lessons: [<title>, ...]}}.")
            continue
        named = [clean(item.get("unit"), f"unit {i}")] + [clean(x, "lesson") for x in lessons]
        problems += [p for _, p in named if p]
        units.append((named[0][0], [n for n, _ in named[1:]]))
    total = sum(len(lessons) for _, lessons in units)
    if total > SYLLABUS_MAX:
        problems.append(
            f"{total} lessons; one call takes at most {SYLLABUS_MAX}: send the rest in a second "
            "call with the same title, which appends."
        )
    if problems:
        raise invalid(" ".join(problems))
    return units


class SyllabusTools(ToolHost):
    """The filing of a track's syllabus (used by keepfold_add)."""

    def _add_track_syllabus(
        self, title: str, fields: dict, syllabus: Any, force: bool
    ) -> tuple[str, int, bool]:
        """Add the track `title` (or append to the open one of that title) with `syllabus`; a new
        track's `fields.subject` is set to the domain id, in place. Returns (track id, lessons
        filed, whether an open track was appended to). Everything that can be refused is checked
        before anything is written."""
        from keepfold.tools.add import _note_problems  # add imports this module

        units = check(syllabus)
        if problems := _note_problems("track", fields):
            raise invalid(" ".join(problems))
        base = existing_id(title, lambda s: self.vault.path_for("track", s).is_file())[:81].rstrip(
            "-."
        )
        old = base if base and self._appendable(base) else None
        subject = self._syllabus_subject(title, fields, old)
        if old is None:
            self._refuse_duplicates("track", title, base, force)
        domain = self._syllabus_domain(subject)
        if old is None:
            fields["subject"] = domain
            nid = self._add_note(
                "track", title, None, fields, force, exposed=self.live_session.exposed
            )
        else:
            nid = old
        with self.catalog.batch():  # one catalog read and write for every area and lesson
            lessons = self._file_units(nid, domain, units)
        return nid, lessons, old is not None

    def _appendable(self, nid: str) -> bool:
        """Is `nid` an open, visible track a repeat call may add units to?"""
        return (
            self.vault.path_for("track", nid).is_file()
            and nid not in self._hidden()
            and self._open_page("track", nid)
        )

    def _syllabus_subject(self, title: str, fields: dict, old: str | None) -> str:
        """The name of the domain the lessons belong to: `fields.subject`, else the open track's,
        else the title. One name, as short as a concept's."""
        given = fields.get("subject")
        if given is None and old:
            given = self.vault.read("track", old).fields.get("subject")
        names = given if isinstance(given, list) else [given]
        subject, problem = clean(names[0] if names and names[0] else title, "subject")
        if problem:
            raise invalid(
                problem + " With a syllabus, subject names one domain: make one track per field."
            )
        return subject

    def _syllabus_domain(self, subject: str) -> str:
        """The domain `subject` names (an area's own domain too), made when it names none."""
        try:
            e = self.catalog.entries[
                self.catalog.resolve(subject, ("domain", "area"), skip=self._hidden())
            ]
        except VaultError as err:
            if err.code != "unknown_id":
                raise
            return self.catalog.add("domain", subject)
        return e.id if e.kind == "domain" else e.domain

    def _file_units(self, track: str, domain: str, units: list[tuple[str, list[str]]]) -> int:
        """Make each unit's area and lessons and add their steps to the track; returns the
        number of lessons. A lesson already linked from the track gets no second step."""
        body = self.vault.read("track", track).body
        headings = set(UNIT_HEADING.findall(body))
        linked = set(re.findall(r"\[\[([^\]|#^]+)", body))
        count = 0
        for unit, lessons in units:
            area = self._syllabus_area(domain, unit)
            steps = []
            for lesson in lessons:
                cid = self._syllabus_concept(domain, area, lesson, (track, unit))
                count += 1
                if cid not in linked:
                    linked.add(cid)
                    steps.append(f"- [ ] [[{cid}]] {lesson}")
            if steps:
                self._put_unit(track, unit, steps, unit in headings)
                headings.add(unit)
        return count

    def _syllabus_area(self, domain: str, unit: str) -> str:
        """The area of `domain` titled `unit`, made when there is none."""
        slug = page_slug(unit)
        for e in self.catalog.entries.values():
            if e.kind == "area" and e.parent == domain and page_slug(e.title) == slug:
                return e.id
        return self.catalog.add("area", unit, domain, force=True)

    def _syllabus_concept(self, domain: str, area: str, lesson: str, plan: tuple[str, str]) -> str:
        """The concept for `lesson`: the one of that name already in `domain`, else a new one
        under `area`. Its page says which plan it belongs to,
        so a lesson nobody has taught yet is not a pending concept."""
        known = self.catalog.entries.get(existing_id(lesson, self.catalog.entries.__contains__))
        if known and known.kind == "concept" and known.domain == domain:
            return known.id
        number = NUMBER.match(lesson + " ")
        cid = self.catalog.add(
            "concept",
            lesson,
            area,
            [number[1]] if number else [],
            (),
            True,  # a title close to another lesson's is still its own lesson
        )
        self.sessions.note(  # the app's write: the page reads [AI], not typed by the user
            "added",
            cid,
            change={"tool": "add", "id": cid, "kind": "concept", "op": "create", "target": None},
        )
        track, unit = plan
        line = f"Lesson in [[{track}]], unit {unit}. {SUGGESTED} only, no prerequisite."
        self.vault.append_to_section("concept", cid, "Notes", line)
        return cid

    def _put_unit(self, track: str, unit: str, steps: list[str], exists: bool) -> None:
        """Add `steps` under the track's `## unit` heading, made at the end when it is new."""
        text = "\n".join(steps)
        if exists:
            self.vault.append_to_section("track", track, unit, text)
            return
        self.vault.update_text(
            self.vault.path_for("track", track),
            lambda page: f"{page.rstrip()}\n\n## {unit}\n{text}\n",
        )
