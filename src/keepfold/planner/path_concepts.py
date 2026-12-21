"""Which concepts a learning path holds. A concept may sit in several paths. A path's concepts
are the union of four sets:

- tested: what its tests weigh (the `tests` map, `tested_concepts` and `concepts` links);
- planned: what its tracks link, a problem counting as its concepts;
- subject: every concept of a track's `subject` (a name, or a list of names), else, when no
  name is known, of the one domain whose title shares two word stems with the track's own
  words or one whole word with its title or aliases (never the "From chats" drawer);
- learned: concepts of the path's domains studied while one of its phases was open.

Hidden concepts (private ones and what hangs under them) are in none of them.
"""

from __future__ import annotations

import re

from keepfold.catalog import slugify
from keepfold.index import STOPWORDS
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
    return {w[:5].rstrip("s") for w in _words(text)}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if w not in _GENERIC | STOPWORDS}


def junk_domain() -> str:
    """The id of the catch-all domain a concept falls into when a chat names no area."""
    from keepfold import safety_net  # safety_net imports planner, so not at module level

    return slugify(safety_net.DOMAIN)


def _stem_domains(catalog, text: str) -> list[str]:
    """The one domain that clearly matches `text`: the unique best by shared word stems, with at
    least two of them or a whole word in its title or aliases. A tie, or the junk drawer, gives
    none."""
    want, words, junk = _stems(text), _words(text), junk_domain()
    score, whole = {}, set()
    for e in catalog.entries.values():
        if e.kind != "domain" or e.id == junk:
            continue
        names = " ".join([e.title, *e.aliases])
        score[e.id] = len(want & _stems(names))
        if words & _words(names):
            whole.add(e.id)
    best = max(score.values(), default=0)
    top = [d for d, n in score.items() if n and n == best]
    return top if len(top) == 1 and (best >= 2 or top[0] in whole) else []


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
