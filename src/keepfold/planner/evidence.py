"""The resume evidence map: for each open application (a target role), the concepts it asks for
and which of your projects and solved problems prove each one, so what is missing shows.

A role's concepts are what it links (a concept, an area or domain's concepts, a problem's
concepts) plus what its linked tests weigh. A project proves the concepts it links; a problem
proves its concepts once it is solved. Read only, over notes; levels are not touched. Hidden
(private) concepts, projects, problems and roles are in none of it. Titles are raw note text:
the caller escapes them.
"""

from __future__ import annotations

from keepfold import levels
from keepfold.planner import path_concepts
from keepfold.planner.paths import _links
from keepfold.planner.placement import CLOSED_STAGES, _linked_tests
from keepfold.planner.visibility import hidden
from keepfold.vault import is_private


def _title(role) -> str:
    f = role.fields
    named = f"{f['role']} at {f['company']}" if f.get("role") and f.get("company") else None
    return str(f.get("title") or named or f.get("role") or f.get("company") or role.id)


def fold(vault, catalog) -> list[dict]:
    """[{id, title, concepts: [{id, title, projects: [id], problems: [id]}], missing: [concept
    id]}], one per open role with concepts, by id; `missing` are the concepts nothing proves."""
    hide = hidden(vault, catalog)
    pcs = levels.problem_concepts(vault)
    projects = [n for n in vault.iter_notes("project") if not is_private(n) and n.id not in hide]
    solved = [
        n
        for n in vault.iter_notes("problem")
        if not is_private(n) and n.id not in hide and n.fields.get("status") == "solved"
    ]
    tests = {n.id: n for n in vault.iter_notes("assessment") if not is_private(n)}
    out = []
    for role in sorted(vault.iter_notes("application"), key=lambda n: n.id):
        if is_private(role) or role.id in hide or role.fields.get("status") in CLOSED_STAGES:
            continue
        wanted = path_concepts.planned(catalog, pcs, _links(role))
        for test in _linked_tests(role, tests):
            wanted |= path_concepts.tested(catalog, test)
        wanted = sorted(c for c in wanted if c in catalog.entries and c not in hide)
        if not wanted:
            continue
        rows = [
            {
                "id": c,
                "title": catalog.entries[c].title,
                "projects": sorted(p.id for p in projects if c in _links(p)),
                "problems": sorted(p.id for p in solved if c in pcs.get(p.id, [])),
            }
            for c in wanted
        ]
        out.append(
            {
                "id": role.id,
                "title": _title(role),
                "concepts": rows,
                "missing": [r["id"] for r in rows if not r["projects"] and not r["problems"]],
            }
        )
    return out
