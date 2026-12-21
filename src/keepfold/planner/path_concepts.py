"""Which concepts a learning path holds. A concept may sit in several paths. A path's concepts
are the union of four sets:

- tested: what its tests weigh (the `tests` map, `tested_concepts` and `concepts` links);
- planned: what its tracks link, a problem counting as its concepts;
- subject: every concept of a track's `subject` (a name, or a list of names), else, when no
  name is known, of the domain whose title shares a word stem with the track's own words;
- learned: concepts of the path's domains studied while one of its phases was open.

Hidden concepts (private ones and what hangs under them) are in none of them.
"""

from __future__ import annotations

import re

from keepfold.index_cols import edge_targets
from keepfold.planner.assessments import _concepts, _weights
from keepfold.planner.path_activity import Activity
from keepfold.planner.plans import subject_ids

OPEN_END = "9999-12-31"  # the end of a phase that has not ended
_WORD = re.compile(r"[^\W\d_]{4,}")  # letters only, four or more
# words that name a kind of plan, not a topic: they must not pull in a domain
_GENERIC = frozenset(
    "master syllabus sprint phase study plan prep preparation course learn learning path guide "
    "basics complete advanced introduction fundamentals practice revision notes".split()
)


def tested(catalog, test) -> set[str]:
    """The concepts one assessment note tests."""
    f = test.fields
    ids = {c for c, w in _weights(catalog, f.get("tests")).items() if w > 0}
    for key in ("tested_concepts", "concepts"):
        for name in edge_targets(f.get(key) or []):
            if name in catalog.entries:
                ids.update(_concepts(catalog, name))
    return ids


def planned(catalog, pcs: dict, links: set[str]) -> set[str]:
    """The concepts the linked ids stand for: a concept, an area or domain's concepts, a
    problem's concepts."""
    ids: set[str] = set()
    for target in links:
        ids.update(pcs.get(target) or [])
        if target in catalog.entries:
            ids.update(_concepts(catalog, target))
    return ids


def _stems(text: str) -> set[str]:
    """The word stems of `text`: its first five letters, a plural s cut. shortcut: crude, but it
    only has to tell "political" from "politics" (both "polit"); revisit if a real vault needs
    a language-aware stemmer."""
    return {w[:5].rstrip("s") for w in _WORD.findall(text.casefold()) if w not in _GENERIC}


def _stem_domains(catalog, text: str) -> list[str]:
    """The domains whose title or aliases share the most word stems with `text`."""
    want = _stems(text)
    score = {
        e.id: len(want & _stems(" ".join([e.title, *e.aliases])))
        for e in catalog.entries.values()
        if e.kind == "domain"
    }
    best = max(score.values(), default=0)
    return [d for d, n in score.items() if n and n == best]


def subject_concepts(catalog, track) -> set[str]:
    """The concepts of the track's `subject`. An explicit name the catalog knows always wins;
    only when none is known are the title and subject words matched to a domain."""
    ids = subject_ids(catalog, track)
    if not ids:
        words = f"{track.fields.get('title') or ''} {_text(track.fields.get('subject'))}"
        ids = _stem_domains(catalog, words)
    return {c for i in ids for c in _concepts(catalog, i)}


def _text(value) -> str:
    """A `subject` field (a string or a list of them) as one string."""
    return " ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def learned(
    catalog, activity: Activity, domains: set[str], spans: list[tuple[str, str]]
) -> set[str]:
    """Concepts of `domains` with study evidence on a day inside one of the phase `spans`."""
    return {
        c
        for c, days in activity.days.items()
        if (e := catalog.entries.get(c)) is not None
        and e.kind == "concept"
        and e.domain in domains
        and any(lo <= d <= hi for d in days for lo, hi in spans)
    }
