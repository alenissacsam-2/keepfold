"""The local model's verdicts on titles and searches, applied before any page is written.

`vet` sends the records no word list could classify to the local model (`local_only`: the
loopback model, never a cloud runner) and applies its labels: a sensitive label makes the record
that category, "ordinary" clears it, and no verdict keeps a title local. Verdicts are saved by
text hash in the store, never the text. `keepfold.browse.build` runs this as phase 3 of an
import and re-exports these names.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

from keepfold.browse import lists, privacy, sites
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault

if TYPE_CHECKING:
    from keepfold.browse.daypages import Item

VET_LABELS = (*lists.CATEGORIES, "ordinary")


def local_only(runner):
    """`runner` when it is the loopback local model, else None: never cloudllm's CloudRunner
    (a Runner subclass, so `isinstance` would pass it) nor a stand-in. The app's Cancel
    wrapper (`_inner`) is looked through."""
    from keepfold import localllm

    inner = getattr(runner, "_inner", runner)
    if type(inner) is not localllm.Runner:
        return None
    try:
        localllm._check_url(inner.base)
    except ValueError:
        return None
    return runner


def vet(
    vault: Vault,
    items: list[Item],
    settings: Settings,
    runner,
    budget,
    *,
    ask: bool = True,
    save: bool = True,
    con=None,
    keep_local: bool | None = None,
    step=None,
) -> tuple[list[Item], Counter]:
    """Before any page is written: an uncategorised record's title or search term goes
    to the local model (`local_only(runner)`; only when `ask`), newest first, in batches
    (`titles.check`), and each batch's labels are saved by text hash in the store (`con`; a
    stop keeps them). A sensitive label makes it that category (skip drops it, a hidden one
    makes it private); "ordinary" clears it. With a local model set up (`keep_local`: default,
    a local runner given) and no verdict (not loaded, budget spent, no answer) a title stays
    local (`Kept.local`); without one, a title is judged by the word lists only. A search
    term is never shown on a visible page without an "ordinary" verdict (`sites._shown`).
    `step(done, total)` per batch. Counts only."""
    local = local_only(runner)
    keep = local is not None if keep_local is None else keep_local
    verdicts = sites.load_verdicts(vault)
    c: Counter = Counter()
    need = _unvetted(items, verdicts, {}) if local is not None and ask else {}
    c.update(_ask(vault, need, local, budget, verdicts, save=save, con=con, step=step))
    return _apply(items, verdicts, settings, keep, c), c


def _unvetted(items: list[Item], verdicts: dict, need: dict[str, str]) -> dict[str, str]:
    """Add to `need` the texts of `items` (newest first) the local model has no verdict on:
    {text hash: text}. Only uncategorised, not private records."""
    from keepfold.browse import store

    for it in reversed(items):
        k = it.k
        text = store.text_of(k)
        if (
            k.category is None
            and not k.private
            and text
            and (h := privacy.text_key(text)) not in verdicts
        ):
            need.setdefault(h, text)
    return need


def _ask(
    vault: Vault, need: dict[str, str], local, budget, verdicts: dict, *, save: bool, con, step
) -> Counter:
    """The local model's verdicts on `need` (`titles.check`), each batch's saved in the store
    (`con`) as it comes, and added to `verdicts`. Counts."""
    from keepfold.browse import store, titles

    c: Counter = Counter()
    if not need:
        return c
    got, n = titles.check(
        need,
        local,
        list(VET_LABELS),
        budget,
        step=step,
        save=((lambda lab: store.put_verdicts(con, lab)) if save and con is not None else None),
    )
    c["vet_asked"] += n["asked"]
    c["vet_calls"] += n["calls"]
    verdicts.update(got)
    if save and con is None and got:
        with closing(store.connect(vault)) as c2:
            store.put_verdicts(c2, got)
    return c


def _apply(
    items: list[Item], verdicts: dict, settings: Settings, keep: bool, c: Counter
) -> list[Item]:
    """`items` with the local model's `verdicts` applied (see `vet`); counts into `c`."""
    from keepfold.browse import store

    out = []
    for it in items:
        k = it.k
        text = store.text_of(k)
        if k.category is not None or k.private or not text:
            out.append(it)
            continue
        v = verdicts.get(privacy.text_key(text))
        if v in lists.CATEGORIES:
            k = privacy.apply(replace(k, category=v, maybe=True), settings=settings)
            c["vet_sensitive"] += 1
            if k is None:
                c["dropped"] += 1
                continue
        elif v != "ordinary" and keep and not k.search:
            k = replace(k, private=True, local=True)
            c["vet_unsure"] += 1
        it.k = k
        out.append(it)
    return out
