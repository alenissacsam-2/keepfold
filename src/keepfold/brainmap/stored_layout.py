"""The layout a build starts from: what the stored file remembers and which lobes need a site.

`read_old` reads `.keepfold/brain-layout.json` (through `store`) and pulls out the stamps that
outlive a relayout. `start_layout` decides whether this build lays everything out again
(`full`) and gives every lobe a site, a ring body or a host region.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import numpy as np

from keepfold import cachedir
from keepfold.vault import VaultError

from . import lobe_regions, store, vectors

log = logging.getLogger(__name__)

__all__ = ["RELAYOUT_SHARE", "Old", "read_old", "start_layout", "save_layout"]

RELAYOUT_SHARE = 0.2  # a build lays out afresh when more than this share of the pages changed


@dataclass
class Old:
    """What a stored layout (or its text, when it no longer applies) remembers."""

    text: str  # the file's text, to skip a write that changes nothing
    st: dict | None  # the layout when it still applies
    had: set | None  # the pages it holds; None for a first layout (nothing is new then)
    added: dict  # when each page first entered the layout
    born: dict  # each page's first day
    slot: dict  # each lobe's colour slot, by lobe id


def read_old(root, memo: dict | None) -> Old:
    """The stored layout of `root` and the stamps in it that outlive a relayout."""
    text, st = store._read_layout(root, memo)
    # when each page first entered the layout: none for an old layout's pages or a first layout
    added = st.get("added") if st is not None else None
    if not isinstance(added, dict):
        added = {}
    added = {i: v for i, v in added.items() if isinstance(v, str)}
    had = set(st["pages"]) if st is not None else None
    return Old(text, st, had, added, _old_born(st, text), _old_slots(st, text))


def _stored(st: dict | None, text: str) -> dict:
    """`st`, or the stored text parsed when the layout no longer applies (a parameter change)."""
    return st if st is not None else json.loads(text or "{}")


def _old_born(st: dict | None, text: str) -> dict:
    """`born` outlives a relayout and a parameter change: it is read from the old text too."""
    try:
        return store._born_days(_stored(st, text).get("born"))
    except ValueError, AttributeError:
        return {}


def _old_slots(st: dict | None, text: str) -> dict:
    """A lobe's colour slot outlives a relayout and a parameter change too, by lobe id."""
    try:
        return {
            i: e["slot"]
            for i, e in _stored(st, text).get("lobes", {}).items()
            if type(e.get("slot")) is int
        }
    except ValueError, AttributeError, TypeError:
        return {}


def start_layout(t, old: Old, *, relayout: bool, auto_relayout: bool):
    """The layout this build works on: (st, full, ring).

    `full` is a layout from scratch, asked for or because more than RELAYOUT_SHARE of the pages
    changed lobe or got a vector since the stored one. Otherwise the stored pages of lobes that
    still hold them stay. `ring` marks the lobes whose body is the chats' ring."""
    st: dict | None = old.st
    plid = [t.lid[k] for k in t.pl.tolist()]  # each page's lobe id
    full = (
        relayout or st is None or (auto_relayout and _changed(t, st, plid) > RELAYOUT_SHARE * t.n)
    )
    if full:
        st = {
            "version": store.VERSION,
            "params_hash": store.PARAMS_HASH,
            "pages": {},
            "lobes": lobe_regions._sites(t.clusters, t.base, t.archive, t.aff),
        }
    else:
        st["pages"] = {
            i: s for k, i in enumerate(t.ids) if (s := st["pages"].get(i)) and s[3] == plid[k]
        }
    lobes = st["lobes"]
    _add_guests(lobes, t)
    if full:  # stored for `_slots`, which holds each while it scores SLOT_FLOOR or more
        for i, v in old.slot.items():
            if i in lobes:
                lobes[i]["slot"] = v
    ring = np.array([lobes[i]["body"] == "ring" for i in t.lid], bool)
    return st, full, ring


def _changed(t, st: dict, plid: list[str]) -> int:
    """Pages new, moved to another lobe or embedded since the stored layout."""
    hasl = t.has.tolist()
    return sum(
        1
        for k, i in enumerate(t.ids)
        if (s := st["pages"].get(i)) is None or s[3] != plid[k] or (hasl[k] and not s[4])
    )


def _add_guests(lobes: dict, t) -> None:
    """A lobe new since the last layout is a guest in its most affine lobe's region (or on the
    ring, when it is an archive lobe or nothing has a site yet)."""
    for k in range(t.nl):
        if t.lid[k] in lobes:
            continue
        owners = [h for h in range(t.nl) if "site" in lobes.get(t.lid[h], {})]
        sited = sorted(i for i, e in lobes.items() if "site" in e)
        if t.archive[k] or not sited:
            lobes[t.lid[k]] = {"body": "ring"}
        else:
            host = t.lid[max(owners, key=lambda h: (t.aff[k, h], -h))] if owners else sited[0]
            lobes[t.lid[k]] = {"body": lobes[host]["body"], "host": host}


def save_layout(
    vault, t, old: Old, st: dict, *, pos: np.ndarray, moved: set, memo: dict | None
) -> dict:
    """Record the pages' positions and stamps in `st` and write it when its text changed.

    A page new to the layout, or one in `moved`, gets its position stored. `st["added"]` holds
    when each page first entered the layout, kept through rewrites and relayouts. Returns each
    page's first day (`born`)."""
    for k, i in enumerate(t.ids):
        s = st["pages"].get(i)
        if s is None or k in moved:
            st["pages"][i] = [
                *(float(x) for x in pos[k]),
                t.lid[t.pl[k]],
                int(t.has[k]) if s is None else s[4],
            ]
    now = store._now() if old.had is not None and any(i not in old.had for i in t.ids) else None
    st["added"] = {
        i: v
        for i in t.ids
        if (v := old.added.get(i) or (now if old.had is not None and i not in old.had else None))
    }
    born = st["born"] = store._stamp_born(vault, t.pages, old.born)
    text = json.dumps(st, sort_keys=True, separators=(",", ":"))
    if text != old.text:
        _write(vault, text, st, memo)
    return born


def _write(vault, text: str, st: dict, memo: dict | None) -> None:
    """Write the layout file; a failure only costs the next build a layout from the pages."""
    path = cachedir.at(vault.root, store.LAYOUT)
    try:
        vault.write_text(path, text)
        if memo is not None:  # what was just written is what the next build reads
            memo["layout"] = (vectors._stamp(path), text, st)
    except (VaultError, OSError) as e:  # a view cache: the next build lays it out again
        log.warning("brain layout not saved: %s", e)
