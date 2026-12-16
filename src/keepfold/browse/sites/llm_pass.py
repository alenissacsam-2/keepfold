"""The local model's long, resumable pass over the sites (`deepen`) and the private browse
vectors' update (`update_vectors`). `deepen` can move a site into a sensitive category, never out of
one; every call hears only what the page's audience may see."""

from __future__ import annotations

import logging
import re
from collections import Counter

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
    if not isinstance(text, str):
        return None
    s = re.sub(r"https?://\S+|www\.\S+|<[^>]*>|[*_`#>\[\]|]", "", text)
    s = " ".join(s.split())[:200].strip()
    return s if s and not secret_pattern(s) else None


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
    hubs = _hubs(vault)
    names = {h: t for t, h in hubs.items()}
    now: list = [None, None, {}]  # the settings last judged with, their side(), page verdicts

    def shown(q: Page) -> bool:
        """Every count of visible page `q` is still visible under the settings of now."""
        s = fresh() if fresh else settings
        if s != now[0]:
            now[:] = [s, _sides(s, llm, days)[0], {}]
        if q.id not in now[2]:
            now[2][q.id] = all(now[1](d, k) is False for d, k in q.src)
        return now[2][q.id]

    order = sorted(allp.values(), key=lambda p: (-p.visits, p.site, p.hidden))
    todo = [
        p
        for p in order
        if p.titles(1)
        and (
            _valid_desc(e := (llm.get(p.site) or {}).get("h" if p.hidden else "v"), p) is None
            or e.get("pv") != DESC_PROMPT
        )
    ]
    say(f"deepen: {len(order)} site pages, {len(todo)} to describe")
    c: Counter = Counter()
    for n, p in enumerate(todo):
        if budget is not None and not budget.ok():
            c["left"] = len(todo) - n
            break
        # S3: who may see the page is asked again before every call, as runner_for does
        r = pick("local" if p.hidden or not shown(p) else "cloud") if pick else runner
        if r is None:
            c["no_runner"] += 1
            continue
        c["asked"] += 1
        cloud = r is not runner
        titles = p.titles(LLM_TITLES)
        pool = [q for q in order if q.site != p.site and (p.hidden or not q.hidden)]
        near = sorted(
            pool, key=lambda q: (-p.co.get(q.id, 0), q.category != p.category, -q.visits, q.site)
        )
        cands = list(dict.fromkeys(q.site for q in near if not cloud or shown(q)))[:LLM_CANDIDATES]
        # S6: the cloud hears only the hubs this site is linked to, never the owner's list
        topics = sorted(names[h] for h in p.hubs if h in names) if cloud else sorted(hubs)[:60]
        got = r.site(p.site, titles, list(LABELS), cands, topics, budget=budget)
        entry = llm.setdefault(p.site, {})
        if not isinstance(got, dict):
            c["failed"] += 1
            continue
        cat = got.get("category")
        cat = cat.strip().lower() if isinstance(cat, str) else None
        # the LLM may place a site the rules do not; it never moves one out of a sensitive
        # category (site_category checks the host first), and only names a known category
        if cat in LABELS and site_category(p.site, {}) == "other":
            entry["category"] = cat
        rel = got.get("related") if isinstance(got.get("related"), list) else []
        # a small model pads the list: keep a site only if it shares the category or a hub
        like = {q.site for q in pool if q.category == p.category or set(q.hubs) & set(p.hubs)}
        by = {s.lower(): s for s in cands if s in like}
        tops = got.get("topics") if isinstance(got.get("topics"), list) else []
        entry["h" if p.hidden else "v"] = {
            "desc": _clean(got.get("description")) or "",
            "fed": [_h(t) for t in titles],
            "pv": DESC_PROMPT,
            "related": list(
                dict.fromkeys(
                    by[x.strip().lower()]
                    for x in rel
                    if isinstance(x, str) and x.strip().lower() in by
                )
            )[:3],
            "topics": list(
                dict.fromkeys(
                    hubs[x.strip().lower()]
                    for x in tops
                    if isinstance(x, str) and x.strip().lower() in hubs
                )
            )[:3],
        }
        c["described"] += 1
        if c["asked"] % SAVE_EVERY == 0:
            _save(vault, CACHE, {"llm": llm, "hashes": cache["hashes"]})
            say(f"deepen: {c['asked']} of {len(todo)} asked, {c['described']} described")
    _save(vault, CACHE, {"llm": llm, "hashes": cache["hashes"]})
    say(
        f"deepen: {c['described']} described, {c['failed']} unanswered, "
        f"{c.get('left', 0)} left for next time"
    )
    s = fresh() if fresh else settings
    # a site the model filed under a Don't-save category after it was stored leaves every
    # store now (the private day pages too), not at the next settings change; any such entry
    # counts, so a pass stopped after saving the category is caught by the next one
    skip = frozenset(
        cat
        for site, e in llm.items()
        if isinstance(e, dict)
        and e.get("category")
        and privacy.audience(cat := site_category(site, llm), s) == "skip"
    )
    gone: Counter = Counter()
    if skip:
        from keepfold.browse import forget  # forget imports this module

        # the browse lock is reentrant per Vault and thread, so purge's own take passes
        gone = forget.purge(vault, forget.Rule(cats=skip), write=False)
        days, bad = load_days(vault)
    r = write(vault, s, tz, say=say, days=days, bad=bad)
    if gone:
        from keepfold.browse import build, forget

        build.write_index(vault, visible=s.visible_to_claude)
        gone.update(forget.prune_vectors(vault))
    return {
        "asked": c["asked"],
        "described": c["described"],
        "failed": c["failed"],
        "left": c.get("left", 0),
        "no_runner": c["no_runner"],
        **r,
        **{f"purged_{k}": n for k, n in gone.items()},
    }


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
