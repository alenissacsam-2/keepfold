"""Regenerate the parts of hub pages and month pages that `build` owns, in place.

`build` rewrites the `Part of` line, the sub-topic and conversation sections of every hub and the
`## Links` of month pages. A page whose hand-written text would change is skipped and counted
as unsafe. A dry run writes nothing, not even a lock."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from keepfold.index import Index
from keepfold.vault import Vault, _newline

from . import page_text
from .consts import CONV, MONTH_RE, ROOT, WATCHED
from .hub_tree import Tree, members, tree
from .page_facts import alias, conv_line, page_date, page_source
from .page_text import _find, _owned, _parts, _set_section

__all__ = (
    "_Unsafe",
    "_Rollup",
    "_watched",
    "build",
    "_maybe_lock",
    "_month_jobs",
)

MONTH_TOPICS = 15  # topics a month page lists
MONTH_DEPTH = 2  # a month page names topics rolled up to this depth


class _Unsafe(Exception):
    """A rebuild would change text that `build` does not own."""


def _watched(body: str) -> list[str]:
    lines = body.splitlines()
    sec = _find(lines, (WATCHED,))
    return [ln[2:].strip() for ln in lines[sec[0] : sec[1]] if ln.startswith("- ")] if sec else []


class _Rollup:
    """What `build` reads off the tree for each hub: the pages at or below it, their dates and
    sources (`info`: page -> day, source, title) and what it watched (`acts`)."""

    def __init__(self, t: Tree, mem: dict, info: dict, acts: dict):
        self.t, self.mem, self.info, self.acts = t, mem, info, acts
        self.kids = t.kids
        self._below: dict[str, frozenset] = {}

    def sub(self, h: str) -> frozenset:
        """The pages filed at `h` or under it."""
        if h not in self._below:
            self._below[h] = frozenset(self.mem.get(h, ())).union(
                *(self.sub(k) for k in self.kids.get(h, []))
            )
        return self._below[h]

    def span(self, h: str) -> tuple[str, str, int]:
        """(first month, last month, items) of the hub's pages and its children's watched lines."""
        a = [x for k in [h, *self.kids.get(h, [])] for x in self.acts[k]]
        ds = sorted(
            [self.info[p][0] for p in self.sub(h) if self.info[p][0]]
            + [x[1:8] for x in a if x.startswith("[")]
        ) or ["?"]
        return ds[0], ds[-1], len(self.sub(h)) + len(a)

    def convs(self, h: str) -> list[str]:
        """The hub's own pages as conversation lines, oldest first."""
        return [
            conv_line(p, self.info[p][2], self.info[p][0], self.info[p][1])
            for p in sorted(self.mem.get(h, ()), key=lambda p: (self.info[p][0], p))
        ]

    def live_kids(self, h: str) -> list[str]:
        """Children with pages at or under them."""
        return [k for k in self.kids.get(h, []) if self.sub(k)]

    def subs_of(self, h: str) -> list[str]:
        """Children with pages or watched lines, biggest first."""
        return sorted(
            (s for s in self.kids.get(h, []) if self.sub(s) or self.acts[s]),
            key=lambda s: -self.span(s)[2],
        )


def _areas_plan(r: _Rollup, root: str) -> tuple:
    rows = []
    for d in r.kids.get(root, []):
        if ss := r.subs_of(d):
            rows.append(
                f"- [[{d}|{alias(r.t.title[d])}]]: {len(ss)} subtopics, "
                f"{sum(r.span(s)[2] for s in ss)} items"
            )
    return None, [("Areas", rows, ())]


def _area_plan(r: _Rollup, h: str) -> tuple:
    ss = r.subs_of(h)
    rows = []
    for s in ss:
        a, b, c = r.span(s)
        nk = len(r.live_kids(s))
        rows.append(
            f"- [[{s}|{alias(r.t.title[s])}]]: {c} items, {a[:7]} to {b[:7]}"
            + (f" ({nk} sub-topics)" if nk else "")
        )
    sections = [("Subtopics", rows, ()), (CONV[1] if ss else CONV[0], r.convs(h), CONV)]
    return f"Part of [[{ROOT}]].", sections


def _topic_partof(r: _Rollup, h: str, parent: str) -> str:
    first, last, count = r.span(h)
    by_src = Counter(r.info[x][1] or "other" for x in r.sub(h))
    if r.acts[h]:
        by_src["YouTube/Google"] = len(r.acts[h])
    line = f"Part of [[{parent}|{alias(r.t.title[parent])}]]"
    if count:
        line += f" · first explored {first} · last {last} · "
        line += ", ".join(f"{c} {n}" for c, n in by_src.most_common())
    return line


def _topic_plan(r: _Rollup, h: str, parent: str | None) -> tuple:
    ks = sorted(r.live_kids(h), key=lambda k: -r.span(k)[2])
    partof = None if parent is None else _topic_partof(r, h, parent)
    rows = [
        f"- [[{k}|{alias(r.t.title[k])}]]: {r.span(k)[2]} conversations, "
        f"{r.span(k)[0][:7]} to {r.span(k)[1][:7]}"
        for k in ks
    ]
    return partof, [("Sub-topics", rows, ()), (CONV[1] if ks else CONV[0], r.convs(h), CONV)]


def _plans(r: _Rollup) -> dict[str, tuple]:
    """hub -> (the `Part of` line or None, [(heading, rows, alternative headings)])."""
    plans: dict[str, tuple] = {}
    for h, parent in r.t.parent.items():
        if h == ROOT:
            plans[h] = _areas_plan(r, h)
        elif parent == ROOT:
            plans[h] = _area_plan(r, h)
        else:
            plans[h] = _topic_plan(r, h, parent)
    return plans


def _hub_change(plan: tuple):
    """The text edit that brings one hub page to its plan, or raises `_Unsafe`."""
    partof, secs = plan
    heads_ = [x for name, _, alts in secs for x in (name, *alts)]

    def change(text: str) -> str:
        prefix, body = _parts(text)
        nl = _newline(text)
        new = page_text._set_partof(body, partof, nl) if partof else body
        for name, rows, alts in secs:
            new = _set_section(
                new,
                name,
                rows,
                nl,
                alts=tuple(a for a in alts if a != name),
                before=(*CONV, WATCHED) if name not in CONV else (WATCHED,),
            )
        if _owned(new, heads_) != _owned(body, heads_):
            raise _Unsafe
        return prefix + new

    return change


def _page_info(index: Index, mem: dict) -> dict[str, tuple[str, str, str]]:
    """page -> (day, source app, title) for every page filed under a hub."""
    notes = index._notes
    return {
        p: (
            page_date(p, notes[p]["fields"], notes[p]["body"]),
            page_source(notes[p]["body"]),
            notes[p]["title"],
        )
        for ps in mem.values()
        for p in ps
    }


def _maybe_lock(vault: Vault, dry_run: bool):
    from contextlib import nullcontext

    # a dry run writes nothing, not even a lock; a real one lands whole or not at all
    return nullcontext() if dry_run else vault.transaction()


def _apply_job(vault: Vault, path, change, what: str, dry_run: bool) -> str:
    """Do one edit; the count it goes under: unchanged, unsafe, or `what`."""
    try:
        text = path.read_bytes().decode("utf-8")
        if change(text) == text:
            return "unchanged"
        if not dry_run:
            vault._mutate(path, change)
    except _Unsafe:
        return "unsafe"
    return what


def build(vault: Vault, index: Index, dry_run: bool = False, only=None) -> Counter:
    """Regenerate the generated hub parts and the month pages' `## Links` in place. A page whose
    hand-owned text would change is skipped and counted as `unsafe`. Returns counts: hubs and
    months changed, unchanged, unsafe. `only` limits it to those hubs and skips the months."""
    t = tree(index)
    mem = members(index, t)
    info = _page_info(index, mem)
    acts = {h: _watched(index._notes[h]["body"]) for h in t.parent}
    plans = _plans(_Rollup(t, mem, info, acts))
    jobs = [
        (vault.path_for("note", h), _hub_change(plans[h]), "hubs")
        for h in sorted(plans)
        if only is None or h in only
    ]
    if only is None:
        jobs += _month_jobs(vault, index, t, mem, info)
    done: Counter = Counter()
    with _maybe_lock(vault, dry_run):
        for path, change, what in jobs:
            done[_apply_job(vault, path, change, what, dry_run)] += 1
    return done


def _month_topics(t: Tree, mem: dict, info: dict) -> dict[str, Counter]:
    """month -> how many pages of that month each depth-2 topic holds."""

    def top(h: str) -> str:
        while t.depth(h) > MONTH_DEPTH:
            h = t.parent[h]
        return h

    by_page: dict[str, set[str]] = defaultdict(set)
    for h, ps in mem.items():
        for p in ps:
            by_page[p].add(top(h))
    month_topics: dict[str, Counter] = defaultdict(Counter)
    for p, tops in sorted(by_page.items()):
        if info[p][0]:
            month_topics[info[p][0][:7]].update(sorted(tops))
    return month_topics


def _project_patterns(index: Index) -> list[tuple[str, re.Pattern]]:
    """(project id, a pattern of its name's words): a digest naming two of them mentions it."""
    projects = []
    for pid, n in sorted(index._notes.items()):
        if n["kind"] == "project":
            words = [w for w in re.split(r"[-_]", pid) if len(w) > 3]
            if words:
                projects.append((pid, re.compile("|".join(map(re.escape, words)), re.IGNORECASE)))
    return projects


def _links_change(links: list[str], projects: list):
    """The text edit that rewrites a month page's `## Links` section."""

    def change(text: str) -> str:
        base = re.split(r"\n## Links\n", text)[0].rstrip() + "\n"
        digest = "\n".join(ln for ln in base.splitlines() if " digest " in ln)
        proj = [
            f"- [[{pid}]]"
            for pid, rx in projects
            if digest and len({x.lower() for x in rx.findall(digest)}) >= 2
        ]
        if not (links or proj):
            return text
        return (
            base
            + "\n## Links\n"
            + ("Topics this month:\n" + "\n".join(links) + "\n" if links else "")
            + ("Projects mentioned:\n" + "\n".join(proj) + "\n" if proj else "")
        )

    return change


def _month_jobs(vault: Vault, index: Index, t: Tree, mem: dict, info: dict) -> list:
    """`## Links` on each month page: topics that month rolled up to depth 2, most pages first,
    and projects its digest lines name (ported from the import's build_hubs)."""
    month_topics = _month_topics(t, mem, info)
    projects = _project_patterns(index)
    jobs = []
    for mid, n in sorted(index._notes.items()):
        if n["kind"] != "journal" or not MONTH_RE.match(mid):
            continue
        counts = month_topics[mid[:7]].most_common(MONTH_TOPICS)
        links = [f"- [[{h}|{t.title[h]}]] ({c})" for h, c in counts]
        jobs.append((vault.path_for("journal", mid), _links_change(links, projects), "months"))
    return jobs
