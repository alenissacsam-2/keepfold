"""The local model's long, resumable pass over the sites (`deepen`) and the private browse
vectors' update (`update_vectors`). `deepen` can move a site into a sensitive category, never out of
one; every call hears only what the page's audience may see."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from keepfold.browse import privacy
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault, VaultError, secret_pattern

from .browse_lock import held
from .day_counts import CACHE, _save, load_cache, load_days
from .page_model import Page, _sides, _valid_desc, pages
from .page_write import write
from .site_keys import LABELS, _h, site_category

log = logging.getLogger(__name__)

__all__ = [
    "DESC_PROMPT",
    "LLM_CANDIDATES",
    "LLM_TITLES",
    "SAVE_EVERY",
    "VECTOR_BUDGET_S",
    "_clean",
    "_hubs",
    "deepen",
    "update_vectors",
]


# a description made with an older prompt is made again on the next deepen
DESC_PROMPT = 2


LLM_TITLES, LLM_CANDIDATES = 20, 40


SAVE_EVERY = 20  # deepen saves its cache this often, so a stop loses little


VECTOR_BUDGET_S = 120.0  # a background run's private-search embedding; the next run goes on


def _hubs(vault: Vault) -> dict[str, str]:
    """{hub title (lowercased): hub id} of the owner's topic hubs."""
    from keepfold import topics
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    try:
        t = topics.tree(Index(vault, Catalog.load(vault)))
    except Exception as e:  # a vault the index cannot read: no topic links, the rest goes on
        log.warning("browse: topic hubs not read: %s", type(e).__name__)
        return {}
    return {str(t.title.get(h, h)).strip().lower(): h for h in t.parent if h != topics.ROOT}


def _clean(text) -> str | None:
    """A model's text cleaned for a page: links, tags and markup out, 200 characters; None when
    empty or secret-like."""
    if not isinstance(text, str):
        return None
    s = re.sub(r"https?://\S+|www\.\S+|<[^>]*>|[*_`#>\[\]|]", "", text)
    s = " ".join(s.split())[:200].strip()
    return s if s and not secret_pattern(s) else None


@dataclass
class _Deepening:
    """What the sites of one `deepen` pass share: who is asked and how, the cached model output
    (`llm`), the stored counts, the owner's topic hubs and every page, most visited first."""

    runner: Any
    budget: Any
    settings: Settings
    pick: Any
    fresh: Any
    llm: dict
    days: dict
    hubs: dict[str, str]
    names: dict[str, str]
    order: list[Page]
    shown: Any = None


@dataclass
class _Question:
    """What one site's call is shown: the titles read on it, the sites it may name as related
    and the topic hubs it may name."""

    titles: list[str]
    pool: list[Page]
    cands: list[str]
    topics: list[str]


def _shown_now(d: _Deepening):
    """`shown(page)`: every count of visible page `page` is still visible under the settings
    of now (`fresh()`, else the pass's own); re-judged when the settings changed."""
    now: list = [None, None, {}]  # the settings last judged with, their side(), page verdicts

    def shown(q: Page) -> bool:
        s = d.fresh() if d.fresh else d.settings
        if s != now[0]:
            now[:] = [s, _sides(s, d.llm, d.days)[0], {}]
        if q.id not in now[2]:
            now[2][q.id] = all(now[1](day, k) is False for day, k in q.src)
        return now[2][q.id]

    return shown


def _to_describe(order: list[Page], llm: dict) -> list[Page]:
    """The pages with a title to describe whose description is missing, stale or made with an
    older prompt."""
    todo = []
    for p in order:
        if not p.titles(1):
            continue
        e = (llm.get(p.site) or {}).get("h" if p.hidden else "v")
        if _valid_desc(e, p) is None or e.get("pv") != DESC_PROMPT:
            todo.append(p)
    return todo


def _question(d: _Deepening, p: Page, cloud: bool) -> _Question:
    """What to show the model about page `p`. A call to the cloud hears only the candidate
    sites still visible and only the hubs this site is linked to, never the owner's list."""
    pool = [q for q in d.order if q.site != p.site and (p.hidden or not q.hidden)]
    near = sorted(
        pool, key=lambda q: (-p.co.get(q.id, 0), q.category != p.category, -q.visits, q.site)
    )
    cands = list(dict.fromkeys(q.site for q in near if not cloud or d.shown(q)))[:LLM_CANDIDATES]
    topics = sorted(d.names[h] for h in p.hubs if h in d.names) if cloud else sorted(d.hubs)[:60]
    return _Question(p.titles(LLM_TITLES), pool, cands, topics)


def _known_names(answer, known: dict[str, str]) -> list[str]:
    """The first three entries of the model's list that name something in `known` (matched
    in lower case), once each, as `known` spells them."""
    names = (
        known[x.strip().lower()]
        for x in answer
        if isinstance(x, str) and x.strip().lower() in known
    )
    return list(dict.fromkeys(names))[:3]


def _store_answer(d: _Deepening, p: Page, entry: dict, got: dict, q: _Question) -> None:
    """Keep the model's answer for page `p` in its cache entry. The model may place a site the
    rules do not; it never moves one out of a sensitive category (`site_category` checks the
    host first) and only names a known category."""
    cat = got.get("category")
    cat = cat.strip().lower() if isinstance(cat, str) else None
    if cat in LABELS and site_category(p.site, {}) == "other":
        entry["category"] = cat
    related = got.get("related") if isinstance(got.get("related"), list) else []
    # a small model pads the list: keep a site only if it shares the category or a hub
    like = {x.site for x in q.pool if x.category == p.category or set(x.hubs) & set(p.hubs)}
    by_name = {site.lower(): site for site in q.cands if site in like}
    topics = got.get("topics") if isinstance(got.get("topics"), list) else []
    entry["h" if p.hidden else "v"] = {
        "desc": _clean(got.get("description")) or "",
        "fed": [_h(t) for t in q.titles],
        "pv": DESC_PROMPT,
        "related": _known_names(related, by_name),
        "topics": _known_names(topics, d.hubs),
    }


def _describe(d: _Deepening, p: Page, counts: Counter) -> bool:
    """Ask the model about page `p` and keep its answer; False when nobody could be asked or
    the answer was not usable. Who may see the page is asked again before every call."""
    runner = d.pick("local" if p.hidden or not d.shown(p) else "cloud") if d.pick else d.runner
    if runner is None:
        counts["no_runner"] += 1
        return False
    counts["asked"] += 1
    q = _question(d, p, cloud=runner is not d.runner)
    got = runner.site(p.site, q.titles, list(LABELS), q.cands, q.topics, budget=d.budget)
    entry = d.llm.setdefault(p.site, {})
    if not isinstance(got, dict):
        counts["failed"] += 1
        return False
    _store_answer(d, p, entry, got, q)
    counts["described"] += 1
    return True


def _skipped_categories(llm: dict, settings: Settings) -> frozenset[str]:
    """The Don't-save categories the model filed sites under after they were stored. Any such
    entry counts, so a pass stopped after saving the category is caught by the next one."""
    skip = set()
    for site, e in llm.items():
        if isinstance(e, dict) and e.get("category"):
            category = site_category(site, llm)
            if privacy.audience(category, settings) == "skip":
                skip.add(category)
    return frozenset(skip)


def _describe_all(vault: Vault, d: _Deepening, todo: list[Page], hashes: dict, say) -> Counter:
    """Ask about each page of `todo` until the budget runs out; the cache is saved every
    SAVE_EVERY calls, so a stopped pass loses little."""
    counts: Counter = Counter()
    for n, p in enumerate(todo):
        if d.budget is not None and not d.budget.ok():
            counts["left"] = len(todo) - n
            break
        if _describe(d, p, counts) and counts["asked"] % SAVE_EVERY == 0:
            _save(vault, CACHE, {"llm": d.llm, "hashes": hashes})
            say(f"deepen: {counts['asked']} of {len(todo)} asked, {counts['described']} described")
    return counts


@held
def deepen(
    vault: Vault, runner, budget, settings: Settings, *, tz=None, say=None, pick=None, fresh=None
) -> dict:
    """For each site page, most visits first, until `budget` runs out: ask the local LLM once
    for a category (kept only for a site the table and the sensitive rules do not place), a
    one-line description, related sites (from the candidates it was shown) and topic hubs.
    A visible page's call hears only that page's titles and visible candidate sites. With
    `pick(audience)` (browse_serve.runner_for) the runner is chosen per page: a hidden page is
    "local", a visible one "cloud" while the settings of that moment (`fresh()`, default
    `settings`) still show all of it, else "local"; a page with no runner is left for next
    time. A call to a runner other than `runner` (the cloud) hears only the topic hubs the
    local index linked that site to, and only candidate sites still visible. The answers are
    saved to `.keepfold/browse/sites.json` as they come, so a stopped pass resumes where it
    was; then the pages are rewritten. Counts only."""
    say = say or (lambda s: None)
    cache = load_cache(vault)
    llm = cache["llm"]
    days, bad = load_days(vault)
    allp = pages(vault, settings, days, llm)
    order = sorted(allp.values(), key=lambda p: (-p.visits, p.site, p.hidden))
    hubs = _hubs(vault)
    names = {h: t for t, h in hubs.items()}
    d = _Deepening(runner, budget, settings, pick, fresh, llm, days, hubs, names, order)
    d.shown = _shown_now(d)
    todo = _to_describe(order, llm)
    say(f"deepen: {len(order)} site pages, {len(todo)} to describe")
    c = _describe_all(vault, d, todo, cache["hashes"], say)
    _save(vault, CACHE, {"llm": llm, "hashes": cache["hashes"]})
    say(
        f"deepen: {c['described']} described, {c['failed']} unanswered, "
        f"{c.get('left', 0)} left for next time"
    )
    written, gone = _rewrite_pages(
        vault, d, fresh() if fresh else settings, tz=tz, say=say, bad=bad
    )
    return {
        "asked": c["asked"],
        "described": c["described"],
        "failed": c["failed"],
        "left": c.get("left", 0),
        "no_runner": c["no_runner"],
        **written,
        **{f"purged_{k}": n for k, n in gone.items()},
    }


def _rewrite_pages(
    vault: Vault, d: _Deepening, settings: Settings, *, tz, say, bad: str | None
) -> tuple[dict, Counter]:
    """Write the pages again under `settings` (the report of `write`, and the counts of what
    was forgotten). A site the model filed under a Don't-save category after it was stored
    leaves every store now (the private day pages too), not at the next settings change."""
    days = d.days
    gone: Counter = Counter()
    skip = _skipped_categories(d.llm, settings)
    if skip:
        gone, days, bad = _purge_skipped(vault, skip)
    written = write(vault, settings, tz, say=say, days=days, bad=bad)
    if gone:
        from keepfold.browse import build, forget

        build.write_index(vault, visible=settings.visible_to_claude)
        gone.update(forget.prune_vectors(vault))
    return written, gone


def _purge_skipped(vault: Vault, skip: frozenset[str]) -> tuple[Counter, dict, str | None]:
    """Forget what the Don't-save categories `skip` match (the browse lock is reentrant per
    Vault and thread, so `purge`'s own take passes); (the counts, the stored days read again,
    the name an unreadable counts file was set aside as)."""
    from keepfold.browse import forget  # forget imports this package

    gone = forget.purge(vault, forget.Rule(cats=skip), write=False)
    days, bad = load_days(vault)
    return gone, days, bad


def update_vectors(vault: Vault, say=None, background: bool = False) -> dict | None:
    """The private browse vectors (keepfold.browse.vectors), then the visit items'
    (keepfold.browse.items), brought up to date; the first's counts returned; a failure is
    reported by type, never raised (the pages are already written). `background` (the
    receiver's and the app's runs): only while the PC is idle, for at most VECTOR_BUDGET_S,
    stopping when the owner is back; the next run goes on."""
    say = say or (lambda s: None)
    try:
        from keepfold.browse import titles, vectors

        if not background:
            out = vectors.update(vault, progress=say)
        elif not titles.idle():
            say("private search: left for when the PC is idle")
            return None
        else:
            out = vectors.update(vault, progress=say, budget=VECTOR_BUDGET_S, gate=titles.idle)
    except Exception as e:
        say(
            "private browse search not updated: "
            + (str(e) if isinstance(e, VaultError) else type(e).__name__)
        )
        return None
    try:  # the visit items (keepfold.browse.items): the same run, budget and idle gate
        from keepfold.browse import items, titles

        got = items.update_vectors(
            vault, say, *((VECTOR_BUDGET_S, titles.idle) if background else ())
        )
        say(
            f"visit search: {got['embedded']} of {got['items']} items embedded"
            + (f", {got['left']} left for the next run" if got.get("left") else "")
        )
    except Exception as e:
        say(
            "visit search not updated: "
            + (str(e) if isinstance(e, VaultError) else type(e).__name__)
        )
    return out
