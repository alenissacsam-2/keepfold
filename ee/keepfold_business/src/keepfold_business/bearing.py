"""Recorded team decisions that bear on a shared page, shown before an edit to it is decided.

`for_page` reads the caller's own index view of the space (`spaces.Indexes.get`): the decision
pages that link the page, or that it links (`related`, a decision's `project`, a body [[link]]),
newest first, at most `LIMIT`, as `{id, title, date, status}`. No index of its own, no stored
state. A page the view withholds is in neither the edges nor `_notes`, so a decision the caller
may not read is neither named nor counted: the list only ever holds what a plain read would show.
The callers add the key to every reply for a patch (an empty list included), so a missing page, a
page with no decisions and a page whose decisions are hidden answer alike.

Off with `show_decisions: false` in team.yaml (on by default)."""

from __future__ import annotations

from keepfold import origin
from keepfold.render import plain
from keepfold.vault import VaultError
from keepfold_business import config as cfgmod

LIMIT = 3
KEY = "show_decisions"


def enabled(root) -> bool:
    """Is the team's `show_decisions` switch on? An unreadable team.yaml leaves it on (the list
    holds nothing the caller could not read anyway)."""
    try:
        return cfgmod.load(root).extra.get(KEY, True) is not False
    except cfgmod.ConfigError:
        return True


def for_page(idx, view, sid: str, page: str) -> list[dict]:
    """The decisions in space `sid` that bear on `page`, as the View may read them; [] when `sid`
    is not readable or the space cannot be indexed. `idx` is a `spaces.Indexes`."""
    if sid not in view.read:
        return []
    try:
        index, lock = idx.get(view, sid)
        with lock:
            found = []
            for other in {o for o, _t in index.edges_of(page)} - {page}:
                n = index._notes.get(other)
                if n is not None and n["kind"] == "decision":
                    f = n["fields"]
                    found.append(
                        {
                            "id": f"@{sid}/{other}",
                            "title": plain(
                                origin.neutral(str(n["title"])), 120
                            ),  # no forged [you] tags
                            "date": str(f.get("date") or "")[:10],
                            "status": str(f.get("status") or "proposed"),
                        }
                    )
    except VaultError:
        return []
    return sorted(found, key=lambda d: (d["date"], d["id"]), reverse=True)[:LIMIT]
