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

from types import ModuleType
from typing import TYPE_CHECKING

from keepfold import _lazynp, pkgforward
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
_LIVE: dict[str, ModuleType] = {
    "_embedder": embedder,
    "_watching": model_memory,
    "_ROWS": vector_cache,
}

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .chunking import (  # noqa: F401
        _FENCE,
        _HEAD,
        _HEAD_LINE,
        _SENTENCE,
        _TURN,
        BODY_CHARS,
        CHUNK_CHARS,
        CHUNK_OVERLAP,
        CHUNKING,
        HEADER_CHARS,
        PASSAGE,
        TEXT_VERSION,
        _chunk_text,
        _chunks,
        _cut,
        _filled,
        _header,
        _heads,
        _text,
        passage,
    )
    from .embedder import (  # noqa: F401
        _EMBED_LOCK,
        _QUIET,
        _REAL,
        NOT_SET_UP,
        NotLoaded,
        _embed_quiet,
        _embed_real,
        _embedder,
        _embedder_for,
        _prefixed,
        _quiet,
        _real,
        _run,
        embedder_at,
        embedder_for,
        load_embedder,
        loaded_embedder,
        warm_up,
    )
    from .explain import explained, unmatched  # noqa: F401
    from .fusion_table import (  # noqa: F401
        DEFAULT_FUSION,
        FUSION,
        MIN_KW_COVER,
        RRF_K,
        W_PHON,
        Fusion,
        _model_name,
        cosine_counts,
        fusion,
        gate_cuts,
        min_cos,
    )
    from .hit_slots import (  # noqa: F401
        DECAY,
        ENTITY_SLOTS,
        ENTITY_W,
        _entities,
        _entity_bridges,
        _fill_bridge_slots,
        _fill_linked_slots,
        _fill_spare,
        _graph_walk,
        _hit_rows,
        _merge_reserved,
        _split_slots,
    )
    from .keyword_arm import (  # noqa: F401
        _cover,
        _is_roman,
        _keyword,
        _marks,
        _phon_terms,
        _phonetic,
        _scaled,
        _top_one,
        phonetic_ids,
    )
    from .links import _WORD, MENTIONED_BY, _holds, _names, _neighbours, _says, linked  # noqa: F401
    from .model_load import (  # noqa: F401
        ARENA,
        LIGHT,
        ORT_LEVEL,
        PROVIDERS,
        _fast_folder,
        _Light,
        _load_model,
        _provider_kw,
        _sha256,
        _snapshot,
        _text_embedding,
        mirror,
        prefetch,
        seal,
        session_options,
        verify,
    )
    from .model_memory import (  # noqa: F401
        _OTHER,
        _WATCH_LOCK,
        BG_THREADS,
        HOLD,
        IDLE_CHECK,
        IDLE_UNLOAD,
        TRIM,
        _bg,
        _capped,
        _capped_load,
        _cpu_capped,
        _Held,
        _held,
        _main,
        _others,
        _trim_if_none,
        _watch,
        _watching,
        background,
        drop_idle,
        idle_pass,
    )
    from .page_weights import (  # noqa: F401
        _CURRENT,
        CURRENT_BOOST,
        CURRENT_DAYS,
        FADED_WEIGHT,
        HUB_WEIGHT,
        OVERDUE_WEIGHT,
        RECENT_BOOST,
        RECENT_DAYS,
        STALE,
        STALE_WEIGHT,
        Older,
        _chat_page,
        _factors,
        _import_header,
        _older_versions,
        _older_versions_walk,
        _plain,
        _today,
        _w_max,
        _weight,
        is_chat,
        is_current,
        older_versions,
    )
    from .preset_build import BUILD_SAVE_S, build, progress  # noqa: F401
    from .presets import (  # noqa: F401
        _SERVED,
        CACHE,
        CHANGED,
        DEFAULT,
        MARKER,
        MISMATCH,
        MODEL,
        NPZ,
        PRESETS,
        QUERY_PREFIX,
        _folder,
        _vault_root,
        active,
        active_model,
        changed,
        chosen,
        complete,
        downloaded,
        forget_downloaded,
        marker,
        model_files,
        model_of,
        models_dir,
        serving,
        store_rel,
    )
    from .query_words import QUESTION_WORDS, ZH_QUESTION, _quoted, _terms, _words, roman_urdu  # noqa: F401
    from .rank import (  # noqa: F401
        _PRE_KEEP,
        _PRUNE,
        MAX_LIMIT,
        RANK_K,
        _own_pages,
        _rank,
        _top_ids,
        prefetch_queries,
        recall,
        search,
    )
    from .vector_cache import (  # noqa: F401
        _DONE,
        _FAST,
        _MEM,
        _ROWS,
        _code_heads_once,
        _connect,
        _mem_key,
        _npz_read,
        _pages,
        _read,
        _row_of,
        _save,
        _stack,
        _sync,
        _unit,
        _want,
        heads,
        prune,
        release,
        same,
        stamp,
        stores,
    )
    from .vector_fill import (  # noqa: F401
        _FILL_LOCK,
        _FILLS,
        _QUERIES,
        _QUERIES_LOCK,
        BATCH,
        FILL_LATER,
        FILL_SAVE_S,
        HEAD_BUDGET,
        INDEXING_MIN,
        PROGRESS_S,
        QUERY_LRU,
        RECALL_BUDGET,
        TAIL_BATCH,
        _embed,
        _fill,
        _newest,
        _rows_unit,
        _vectors,
        best_chunks,
        embed_all,
        fill_later,
        indexing,
        query_vector,
        query_vectors,
        search_vectors,
        vectors,
    )
    from .weak_check import (  # noqa: F401
        _KIN_JOIN,
        _KIN_PAIRS,
        _KIN_WORDS,
        _ZH_KIN,
        _ZH_KIN_HEAD,
        _ZH_PAIR,
        CHAT_WORDS,
        INSTRUCTION_WORDS,
        ML_LIST,
        ML_QUESTION,
        POSS,
        POSS_MAXW,
        ROMAN_FRAME,
        WEAK_COVER,
        ZH_FRAME,
        ZH_FUNC,
        ZH_FUNC_CH,
        _capitalised,
        _frame,
        _one_edit,
        _outside_pair,
        _poss_heads,
        _units,
        weak_word,
    )
    from .win_threads import _BELOW_NORMAL, _kernel32, _lower, _priority, _threads, _trim  # noqa: F401

pkgforward.install(__name__, _MODULES, live=_LIVE)
