"""What prime folds without the prompt, memoized per vault while the me/ pages are unchanged."""

from __future__ import annotations

import os
from types import SimpleNamespace

from keepfold import (
    claims,
    review,
    xray,
)
from keepfold.events import _VIEWS, EventLog, View
from keepfold.vault import (
    Vault,
)

from . import claimlines
from .claimlines import held, served_claims

__all__ = [
    "use_order",
    "MEMO",
    "MEMO_VAULTS",
    "_MEMO",
    "view_sig",
    "log_view",
    "_stat",
    "stats",
    "fold_ctx",
    "_pages",
    "_folds",
    "_use",
]


def use_order(
    vault: Vault, events, today: str, known: dict | None = None, back: dict | None = None
) -> dict[str, int]:
    """G5b-4: {`^c-…` id: use bucket}: the log2 of how often a line was used before `today`
    (review.use; `back`: its `reinforced` fold when the caller has it), so the calls of one day
    leave prime's order as it was that morning."""
    return {
        xray.claim(c): x["n"].bit_length()
        for c, x in review.use(vault, events, today, known, back).items()
    }


# D12 B3, R72: core's prompt-free folds. They come from the K memos of foldcache (claims, review
# and prime_specs: each keyed by the digests of the event kinds it reads, so a `touch` or chat
# turn leaves them valid), over the log's View. A list that is not the log's own View is folded
# afresh; so is every call with MEMO off.
MEMO = True  # off only to compare the two (tests/test_prime_memo.py)
MEMO_VAULTS = 8  # past this many vaults the page memo starts over
_MEMO: dict = {}  # str(vault root) -> (stats, X-ray settings, claim ids): what the me/ pages decide


def view_sig(events: list[dict], where: str | None = None) -> tuple | None:
    """D12 B3: the signature (EventLog.signature's, as iter_events took it) of the cached event
    view `events` was copied from: one with the same ids in the same order, under `where` (its
    events folder) or, without it, the only such view; None for any other list. R72: only
    harvest.quiet (the list form) still asks; core uses `log_view`."""
    hits = [
        sig
        for w, (sig, evs) in list(_VIEWS.items())
        if (where is None or w == where)
        and len(evs) == len(events)
        and all(a.get("id") == b["id"] for a, b in zip(events, evs, strict=True))
    ]
    return hits[0] if len(hits) == 1 else None


def log_view(vault: Vault, events) -> View | None:
    """The log's View that `events` is: itself, or a list that has the ids of the current View in
    its order (what `iter_events` returns, a copy of it); None for any other list."""
    if isinstance(events, View):
        return events
    view = EventLog(vault).view()
    if len(events) == view.n and all(
        a.get("id") == b["id"] for a, b in zip(events, view.events, strict=True)
    ):
        return view
    return None


def _stat(path) -> tuple:
    try:
        st = os.stat(path)
    except OSError:
        return ()
    return st.st_ino, st.st_size, st.st_mtime_ns


def stats(vault: Vault) -> tuple:
    """Every file the folds read that is neither the log nor an indexed page, with its stat: the
    me/ pages, the X-ray settings and the R5a guard baseline. Stat only: nothing is read."""
    return tuple(
        (str(p), _stat(p))
        for p in [
            *sorted(vault.note_paths("me")),
            vault.root / xray.SETTINGS,
            vault.root / review.GUARD_FILE,
        ]
    )


def fold_ctx(vault: Vault, today: str, client: str | None = None, *gen):
    """What the K folds take as `ctx`: the vault, the day, the client and a page generation made
    of the vault's root, the me/ pages' stats (read from disk each call, as the folds do) and `gen`
    (the index generation, for a caller that has an index). The root keeps two vaults' results
    apart (an empty log has the same digest in both)."""
    return SimpleNamespace(
        vault=vault,
        today=today,
        client=client,
        index=SimpleNamespace(gen=(str(vault.root), stats(vault), *gen)),
    )


def _pages(vault: Vault, stat: tuple) -> tuple[dict, dict]:
    """(xray.settings, claim_ids) of the vault while `stat` (its `stats`) holds."""
    hit = _MEMO.get(str(vault.root))
    if hit is not None and hit[0] == stat:
        return hit[1], hit[2]
    xs, ids = xray.settings(vault), claimlines.claim_ids(vault)
    if len(_MEMO) >= MEMO_VAULTS:
        _MEMO.clear()
    _MEMO[str(vault.root)] = (stat, xs, ids)
    return xs, ids


def _folds(vault: Vault, events, view: View | None, day: str, client: str | None) -> dict:
    """D12 B3: what core folds that no prompt changes: the claim rows, the served labels, the held
    and cross-app ids and the reinforcement fold. With the log's `view` (and MEMO on) each is a
    K memo (R72), so only the `stats` (a stat per me/ page) and the memos' own digests are read;
    else (or with MEMO off) folded afresh over `events`. `cross` (by app) and `rules` are filled
    as core needs them. `ctx`: fold_ctx's, None without a view."""
    if MEMO and view is not None:
        from keepfold import prime_specs

        ctx = fold_ctx(vault, day, client)  # taken before the folds: a change meanwhile misses next
        again = review.cached_reinforced(view, ctx)
        xs, ids = _pages(vault, ctx.index.gen[1])
        return {
            "rows": claims.cached_tiers(view, ctx),
            "served": prime_specs.cached_served_claims(view, ctx),
            "xs": xs,
            "ids": ids,
            "held": prime_specs.cached_held(view, ctx),
            "known": review.cached_known_texts(view, ctx),
            "again": again,
            "back": {xray.claim(c): x["last"] for c, x in again.items()},
            "cross": None,
            "ctx": ctx,
        }
    events = list(events)
    rows = claims.tiers(vault, events)
    known = review.known_texts(vault)
    again = review.reinforced(events, known)
    return {
        "rows": rows,
        "served": served_claims(vault, events, rows, day),
        "xs": xray.settings(vault),
        "ids": claimlines.claim_ids(vault),
        "held": held(vault, events, day, rows),
        "known": known,
        "again": again,
        "back": {xray.claim(c): x["last"] for c, x in again.items()},
        "cross": None,
        "ctx": None,
    }


def _use(vault: Vault, f: dict, view: View | None, events, day: str) -> dict[str, int]:
    """use_order from the folds: the log's reconfirms and voids (the K memo of `reinforced` behind
    them) and the X-ray ring as it is now."""
    if f["ctx"] is not None:
        return {
            xray.claim(c): x["n"].bit_length()
            for c, x in review.cached_use(view, f["ctx"], day).items()
        }
    return use_order(vault, events, day, f["known"], f["again"])
