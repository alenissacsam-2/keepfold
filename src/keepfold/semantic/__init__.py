"""Semantic recall, local only by the user's choice: vector cosine + FTS BM25, then graph
neighbours.

The embedder is injected as `embed(texts) -> (n, d) array`, so tests use a fake one and never
download the model. The real one is `BAAI/bge-small-en-v1.5` in ~/.keepfold/models (run by `_Light`,
without fastembed's import; fastembed for the other presets), fetched only by `keepfold model
download`. A page is embedded as chunks (`_chunks`: its head,
then overlapping windows over the rest of the body) and scores by its best chunk. Vectors are a
disposable per-vault cache, the SQLite store `.keepfold/vectors.db` (`keepfold.vecstore`: a row per
page with its manifest (path, mtime_ns, size), chunk starts and float16 vectors; a save writes
the changed pages only); only pages whose file changed are re-embedded. A process reads the
store on its first query into one float32 matrix and then only the rows other processes saved
since. A damaged store is moved aside and started again (keepfold.quarantine). The older
`.keepfold/vectors-v3.npz` is read into it once and never written again; a prune that finds
rows of pages that went or changed in it deletes it (the store holds every row). A recall
embeds nothing (FILL_LATER): it scores the stored rows and `fill_later` embeds the missing
chunks on a background thread; `keepfold model build` builds them too.
Private pages and raw/ never enter the index, so they are never embedded. Background work (the
browse import) runs inside `background()`: a copy of the model capped at half the cores, at
below-normal priority; a query never waits on the cap. Each model (the embedder, the capped
copy) is dropped after IDLE_UNLOAD seconds unused and loaded again on its next
use, and runs without onnxruntime's CPU arena (ARENA), so an idle process gives its memory back
(docs/benchmarks/memory.md). Only a person's use keeps a model: background work loads nothing
until it embeds, drops the capped copy when it ends and never restarts the main model's idle
clock (`_Held.use(touch=False)`, `loaded_embedder`). When the last model goes (an idle drop or
a background run's end), the process empties its working set (TRIM, `_trim_if_none`).

The weighted sum's floor and weights are per model (`FUSION`, `fusion()`). `fuse="rrf"` is an
eval-only alternative to the weighted sum.

Presets (`PRESETS`), each with its own vector stores: `fast` (the default, bge-small) and
`meaning` (EmbeddingGemma 2), picked by `search_model` in the config (`chosen`). Each model has
its own stores: the fast one today's file names, any other one the same names with its tag
(`store_rel`); a store's settings name its model and dims, so two models never mix. Search uses
`active()`: the chosen preset once its stores for the vault are complete (`build` marks them),
else the fast one, so a switch never leaves search without vectors and never re-embeds on its
own. Queries carry QUERY_PREFIX as today; a model with other prefixes swaps it for its own
(`_prefixed`).

The code lives in the submodules below. Callers and tests keep using `keepfold.semantic.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module,
so a patch or an assignment on `keepfold.semantic` reaches the module that reads the name.
Without that, `monkeypatch.setattr(semantic, "RANK_K", 3)` would change a copy that no code
reads, and the test would pass while testing nothing.
"""

import sys
import types

from keepfold import _lazynp
from keepfold.index import STOPWORDS, _one_line  # noqa: F401  (callers read them through here)
from keepfold.textnorm import WORD_RE, normalize_for_search  # noqa: F401  (same)

from . import (
    chunking,
    embedder,
    explain,
    fusion_table,
    hit_slots,
    keyword_arm,
    links,
    model_load,
    model_memory,
    page_weights,
    preset_build,
    presets,
    query_words,
    rank,
    vector_cache,
    vector_fill,
    weak_check,
    win_threads,
)

np = _lazynp.lazy_np(globals())  # `semantic.np` still loads numpy at first use

# Dependency order: each module imports only the ones before it.
_MODULES = (
    presets,
    model_load,
    win_threads,
    model_memory,
    embedder,
    fusion_table,
    page_weights,
    chunking,
    vector_cache,
    vector_fill,
    preset_build,
    query_words,
    keyword_arm,
    weak_check,
    links,
    hit_slots,
    rank,
    explain,
)
# Names a module rebinds with `global`, so a copy here would go stale: read them live.
_LIVE = {"_embedder": embedder, "_watching": model_memory, "_ROWS": vector_cache}

_OWNER: dict[str, types.ModuleType] = {}
for _m in _MODULES:
    for _name in _m.__all__:
        assert _name not in _OWNER, f"{_name} is defined in two semantic modules"
        _OWNER[_name] = _m
        if _name not in _LIVE:
            globals()[_name] = getattr(_m, _name)
# A submodule name that was also a public name would be hidden by the module itself.
assert not _OWNER.keys() & {m.__name__.rpartition(".")[2] for m in _MODULES}


class _Package(types.ModuleType):
    """The package's module class: a write or delete of a public name goes to its owner too.
    The names in `_LIVE` are properties that read and write the owner alone."""

    def __setattr__(self, name: str, value) -> None:
        owner = _OWNER.get(name)
        if owner is not None and name not in _LIVE:
            setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:  # mock.patch's exit deletes, then sets the old value
        owner = _OWNER.get(name)
        if owner is not None and name not in _LIVE:
            delattr(owner, name)
        super().__delattr__(name)


def _live_name(name: str, owner: types.ModuleType) -> property:
    """A property reading `owner.name` live. It has a setter and a deleter, so pytest's
    monkeypatch sees a data descriptor and restores the value by setting it back."""
    return property(
        lambda self: getattr(owner, name),
        lambda self, value: setattr(owner, name, value),
        lambda self: delattr(owner, name),
    )


for _name, _owner in _LIVE.items():
    setattr(_Package, _name, _live_name(_name, _owner))
sys.modules[__name__].__class__ = _Package
