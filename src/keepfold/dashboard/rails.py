"""The Brain's action rails: what to look at first, as pure folds over the page rows.

`build` takes the shown pages and topics (never a private page), the concept graph's due days and
every note id, and returns small capped lists: This week (the topics that turned most), Orphans
(pages with no link, each with a suggested one for "Link it"), Gaps (two topics that share a
tag and have no link between them), Due (concepts whose review has come) and Stubs (a link cited
by two or more pages that no page answers). Nothing here is stored: each list is a fold over the
rows the home was just built from, and every title stays a row's own already-plain title. Called by
`dashboard.data`.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from keepfold.index_cols import link_targets

ROWS = 8  # the rows each rail lists; its `n` still counts them all
WEEK_TOPICS, STUB_CAP, STUB_CITERS = 3, 30, 3
WEEK_DAYS = 6  # today and the six days before it
GAP_MIN_PAGES = 3  # a topic this small is not a system with a missing lane
# the owner's own kinds: an imported chat, a receipt or a roll-up has no link to offer
_OWN_KINDS = frozenset({"note", "concept", "project", "decision", "resource"})
_WORDS = re.compile(r"\w{4,}")


def _is_own(page: dict) -> bool:
    return page["kind"] in _OWN_KINDS and not page.get("source")


def _degrees(pages: list[dict]) -> Counter:
    """Every page's links in and out (a page it links to counts once for each end)."""
    degree: Counter = Counter()
    for page in pages:
        for target in page["links"]:
            degree[page["id"]] += 1
            degree[target] += 1
    return degree


def _words(page: dict) -> set[str]:
    return {w.casefold() for w in _WORDS.findall(page["title"])}


def _suggest(
    page: dict, pool: list[dict], degree: Counter, words: dict[str, set[str]]
) -> str | None:
    """The page in the same topic that shares most with `page`: a tag counts 3, a title word 1,
    then the busier page, then the id. None when nothing is shared: no guess is offered."""
    tags = set(page["tags"])
    best: tuple | None = None
    for other in pool:
        if other["id"] == page["id"] or other["cluster"] != page["cluster"]:
            continue
        score = 3 * len(tags & set(other["tags"])) + len(words[page["id"]] & words[other["id"]])
        if score:
            key = (-score, -degree[other["id"]], other["id"])
            best = key if best is None or key < best else best
    return best[2] if best else None


def _orphans(pages: list[dict], degree: Counter) -> dict:
    """Own pages that no page links to and that link to none; each with a suggested link."""
    lonely = sorted((p for p in pages if _is_own(p) and not degree[p["id"]]), key=lambda p: p["id"])
    pool = [p for p in pages if _is_own(p) and degree[p["id"]]]
    words = {p["id"]: _words(p) for p in lonely + pool}
    rows = []
    for page in lonely[:ROWS]:
        row = {"id": page["id"]}
        if (to := _suggest(page, pool, degree, words)) is not None:
            row["to"] = to
        rows.append(row)
    return {"n": len(lonely), "rows": rows}


def _week(pages: list[dict], today: date) -> list[dict]:
    """The topics with most pages saved or changed in the last week (session receipts left out)."""
    since = (today - timedelta(days=WEEK_DAYS)).isoformat()
    turned = Counter(
        p["cluster"]
        for p in pages
        if p["cluster"]
        and p["kind"] != "session"
        and since <= (p["updated"] or "") <= today.isoformat()
    )
    ranked = sorted(turned.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"c": cluster, "n": n} for cluster, n in ranked[:WEEK_TOPICS]]


def _gaps(pages: list[dict], clusters: list[dict]) -> dict:
    """Pairs of topics that share a tag but have no link from one to the other, most tags first."""
    topics = {
        c["id"]
        for c in clusters
        if c["kind"] in ("topic", "domain") and c["count"] >= GAP_MIN_PAGES
    }
    owner = {p["id"]: p["cluster"] for p in pages}
    tied = {(a, owner.get(t)) for p in pages if (a := p["cluster"]) in topics for t in p["links"]}
    tied |= {(b, a) for a, b in tied}
    tags: dict[str, set[str]] = defaultdict(set)
    for page in pages:
        if page["cluster"] in topics:
            for tag in page["tags"]:
                tags[page["cluster"]].add(tag.casefold())
    pairs = []
    ids = sorted(topics)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            shared = sorted(tags[a] & tags[b])
            if shared and (a, b) not in tied:
                pairs.append((-len(shared), a, b, shared[0]))
    pairs.sort()
    return {
        "n": len(pairs),
        "rows": [{"a": a, "b": b, "tag": tag} for _, a, b, tag in pairs[:ROWS]],
    }


def _due(pages: list[dict], nodes: list[dict], day: str) -> dict:
    """Shown concepts whose next review day is today or earlier, the longest waiting first."""
    shown = {p["id"] for p in pages if p["kind"] == "concept"}
    due = sorted(
        (n["next_due"], n["id"])
        for n in nodes
        if n["id"] in shown and n["next_due"] and str(n["next_due"]) <= day
    )
    return {"n": len(due), "rows": [{"id": i} for _, i in due[:ROWS]]}


def _stubs(pages: list[dict], known: set[str]) -> dict:
    """Link targets no note answers, cited by two or more shown pages (once each)."""
    cited: dict[str, list[str]] = defaultdict(list)
    for page in pages:
        for target in dict.fromkeys(link_targets(page["body"])):
            if target not in known:
                cited[target].append(page["id"])
    ranked = sorted(
        ((t, by) for t, by in cited.items() if len(by) >= 2), key=lambda kv: (-len(kv[1]), kv[0])
    )
    return {
        "n": len(ranked),
        "rows": [
            {"id": t, "n": len(by), "by": sorted(by)[:STUB_CITERS]} for t, by in ranked[:STUB_CAP]
        ],
    }


def build(
    pages: list[dict], clusters: list[dict], nodes: list[dict], known: set[str], day: str
) -> dict:
    """The five rails. `known` is every note id, private and hidden ones too, so a link to a page
    that exists but is not shown is never offered as a missing one."""
    degree = _degrees(pages)
    return {
        "week": _week(pages, date.fromisoformat(day)),
        "orphans": _orphans(pages, degree),
        "gaps": _gaps(pages, clusters),
        "due": _due(pages, nodes, day),
        "stubs": _stubs(pages, known),
    }
