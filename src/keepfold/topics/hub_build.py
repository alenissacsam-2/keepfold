"""Regenerate the parts of hub pages and month pages that `build` owns, in place."""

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
    "_watched",
    "build",
    "_Unsafe",
    "_maybe_lock",
    "_month_jobs",
)


def _watched(body: str) -> list[str]:
    lines = body.splitlines()
    sec = _find(lines, (WATCHED,))
    return [ln[2:].strip() for ln in lines[sec[0] : sec[1]] if ln.startswith("- ")] if sec else []


def build(vault: Vault, index: Index, dry_run: bool = False, only=None) -> Counter:
    """Regenerate the generated hub parts and the month pages' `## Links` in place. A page whose
    hand-owned text would change is skipped and counted as `unsafe`. Returns counts: hubs and
    months changed, unchanged, unsafe. `only` limits it to those hubs and skips the months."""
    t = tree(index)
    mem = members(index, t)
    notes = index._notes
    info = {
        p: (
            page_date(p, notes[p]["fields"], notes[p]["body"]),
            page_source(notes[p]["body"]),
            notes[p]["title"],
        )
        for ps in mem.values()
        for p in ps
    }
    acts = {h: _watched(notes[h]["body"]) for h in t.parent}
    kids = t.kids
    memo: dict[str, frozenset] = {}

    def sub(h: str) -> frozenset:
        if h not in memo:
            memo[h] = frozenset(mem.get(h, ())).union(*(sub(k) for k in kids.get(h, [])))
        return memo[h]

    def span(h: str) -> tuple[str, str, int]:
        a = [x for k in [h, *kids.get(h, [])] for x in acts[k]]
        ds = sorted(
            [info[p][0] for p in sub(h) if info[p][0]] + [x[1:8] for x in a if x.startswith("[")]
        ) or ["?"]
        return ds[0], ds[-1], len(sub(h)) + len(a)

    def convs(h: str) -> list[str]:
        return [
            conv_line(p, info[p][2], info[p][0], info[p][1])
            for p in sorted(mem.get(h, ()), key=lambda p: (info[p][0], p))
        ]

    def subs_of(h: str) -> list[str]:
        return sorted((s for s in kids.get(h, []) if sub(s) or acts[s]), key=lambda s: -span(s)[2])

    plans: dict[str, tuple] = {}  # hub -> (Part of line or None, [(heading, rows, alts)])
    for h in t.parent:
        p = t.parent[h]
        if h == ROOT:
            rows = []
            for d in kids.get(h, []):
                if ss := subs_of(d):
                    rows.append(
                        f"- [[{d}|{alias(t.title[d])}]]: {len(ss)} subtopics, "
                        f"{sum(span(s)[2] for s in ss)} items"
                    )
            plans[h] = (None, [("Areas", rows, ())])
            continue
        if p == ROOT:
            ss = subs_of(h)
            rows = []
            for s in ss:
                a, b, c = span(s)
                nk = len([k for k in kids.get(s, []) if sub(k)])
                rows.append(
                    f"- [[{s}|{alias(t.title[s])}]]: {c} items, {a[:7]} to {b[:7]}"
                    + (f" ({nk} sub-topics)" if nk else "")
                )
            partof = f"Part of [[{ROOT}]]."
            plans[h] = (
                partof,
                [("Subtopics", rows, ()), (CONV[1] if ss else CONV[0], convs(h), CONV)],
            )
            continue
        first, last, count = span(h)
        ks = sorted((k for k in kids.get(h, []) if sub(k)), key=lambda k: -span(k)[2])
        by_src = Counter(info[x][1] or "other" for x in sub(h))
        if acts[h]:
            by_src["YouTube/Google"] = len(acts[h])
        partof = None
        if p is not None:
            partof = f"Part of [[{p}|{alias(t.title[p])}]]" + (
                f" · first explored {first} · last {last} · "
                + ", ".join(f"{c} {n}" for c, n in by_src.most_common())
                if count
                else ""
            )
        rows = [
            f"- [[{k}|{alias(t.title[k])}]]: {span(k)[2]} conversations, "
            f"{span(k)[0][:7]} to {span(k)[1][:7]}"
            for k in ks
        ]
        plans[h] = (
            partof,
            [("Sub-topics", rows, ()), (CONV[1] if ks else CONV[0], convs(h), CONV)],
        )

    def hub_change(plan):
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
                    tuple(a for a in alts if a != name),
                    before=(*CONV, WATCHED) if name not in CONV else (WATCHED,),
                )
            if _owned(new, heads_) != _owned(body, heads_):
                raise _Unsafe
            return prefix + new

        return change

    done: Counter = Counter()
    jobs = [
        (vault.path_for("note", h), hub_change(plans[h]), "hubs")
        for h in sorted(plans)
        if only is None or h in only
    ]
    if only is None:
        jobs += _month_jobs(vault, index, t, mem, info)
    with _maybe_lock(vault, dry_run):
        for path, change, what in jobs:
            try:
                text = path.read_bytes().decode("utf-8")
                if change(text) == text:
                    done["unchanged"] += 1
                    continue
                if not dry_run:
                    vault._mutate(path, change)
            except _Unsafe:
                done["unsafe"] += 1
                continue
            done[what] += 1
    return done


class _Unsafe(Exception):
    """A rebuild would change text that `build` does not own."""


def _maybe_lock(vault: Vault, dry_run: bool):
    from contextlib import nullcontext

    return nullcontext() if dry_run else vault.lock()  # a dry run writes nothing, not even a lock


def _month_jobs(vault: Vault, index: Index, t: Tree, mem: dict, info: dict) -> list:
    """`## Links` on each month page: topics that month rolled up to depth 2, most pages first,
    and projects its digest lines name (ported from the import's build_hubs)."""

    def top(h: str) -> str:
        while t.depth(h) > 2:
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
    projects = []
    for pid, n in sorted(index._notes.items()):
        if n["kind"] == "project":
            words = [w for w in re.split(r"[-_]", pid) if len(w) > 3]
            if words:
                projects.append((pid, re.compile("|".join(map(re.escape, words)), re.IGNORECASE)))
    jobs = []
    for mid, n in sorted(index._notes.items()):
        if n["kind"] != "journal" or not MONTH_RE.match(mid):
            continue
        links = [f"- [[{h}|{t.title[h]}]] ({c})" for h, c in month_topics[mid[:7]].most_common(15)]

        def change(text: str, links=links) -> str:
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

        jobs.append((vault.path_for("journal", mid), change, "months"))
    return jobs
