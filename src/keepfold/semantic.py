"""Semantic recall (SPEC §0 U7): vector cosine + FTS BM25, then graph neighbours.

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

SEARCH4c, presets (`PRESETS`): `fast` (the default, bge-small) and `meaning` (EmbeddingGemma 2),
picked by `search_model` in the config (`chosen`). Each model has its own stores: the fast one
today's file names, any other one the same names with its tag (`store_rel`); a store's settings
name its model and dims, so two models never mix. Search uses `active()`: the chosen preset once
its stores for the vault are complete (`build` marks them), else the fast one, so a switch never
leaves search without vectors and never re-embeds on its own. Queries carry QUERY_PREFIX as
today; a model with other prefixes swaps it for its own (`_prefixed`).
"""

from __future__ import annotations

import bisect
import copy
import gc
import hashlib
import heapq
import json
import logging
import math
import os
import re
import sqlite3
import sys
import threading
import time
import weakref
from collections import OrderedDict
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NamedTuple

from keepfold import ann, callgate, graph, quarantine, seams, translit, vecmap, vecstore
from keepfold._lazynp import lazy_np
from keepfold.events import local_day
from keepfold.index import (
    PHON_SCRIPT,
    STOPWORDS,
    Index,
    _one_line,
    aliases,
    fts_excluded,
    han_terms,
)
from keepfold.textnorm import (
    HAN_RE,
    MARKS,
    WORD_RE,
    han_bigrams,
    han_fold,
    mostly_non_latin,
    normalize_for_search,
)
from keepfold.topics import is_hub, page_date, page_source
from keepfold.vault import VaultError

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

MODEL = "BAAI/bge-small-en-v1.5"
RRF_K = 60
NOT_SET_UP = "semantic search not set up; run `keepfold model download`"
CACHE = ".keepfold/vectors.db"  # the vector store (keepfold.vecstore)
# the cache before the store: read into it once; `prune` deletes it
NPZ = ".keepfold/vectors-v3.npz"
BODY_CHARS = 1500
CHUNK_CHARS, CHUNK_OVERLAP = 1000, 200  # ~250-300 tokens: well under bge-small's 512
TEXT_VERSION = 5  # bump when _text or _chunks change, so cached vectors are rebuilt
CHUNKING = [BODY_CHARS, CHUNK_CHARS, CHUNK_OVERLAP]  # in the cache meta: a change rebuilds
RECALL_BUDGET = 1.0  # seconds of extra-chunk embedding per call that embeds (FILL_LATER off)
HEAD_BUDGET = 1.0  # seconds of missing chunk-0 embedding per such call (a lost cache, an import)
TAIL_BATCH = 8  # chunks per embed call under a budget, so it overshoots by about one second
# A search (find, recall, prime, Chat) never embeds a page while the user waits (a batch of
# EmbeddingGemma chunks took 4-16 s): it scores the rows stored, the keyword arm still finds the
# rest, and `fill_later` embeds them on a background thread. Off (tests): a search embeds within
# the budgets above, as before.
FILL_LATER = True
FILL_SAVE_S = 5.0  # seconds between the background fill's saves, so a search sees its rows soon
QUERY_LRU = 64  # query vectors kept (`query_vector`): recall, visits and the topic hub share one
W_PHON = 0.6  # SEARCH3b: the phonetic arm's weight, as a share of the keyword arm's (w_kw)


class Fusion(NamedTuple):
    """How `recall` fuses its arms for one embedding model (`fusion`): `floor`, the cosine
    under which a page is not similar at all (each model has its own cosine scale); `w_cos`
    and `w_kw`, the weights of the cosine and of BM25 scaled to the query's best hit;
    `chat`, an imported chat page's score factor (`_factors`) unless `chats`; `english`, an
    English-only model, whose cosine for a question mostly in another script is noise
    (`cosine_counts`); `low`, `recall(near=True)`'s floor once some page reaches `floor`
    (None: `floor`), so a question with a real match also gets its near misses, and one with
    none still gets nothing. Every other caller and floor reader (`min_cos`) keeps `floor`.
    `update`: the cosine of two about-me lines from which review.collision takes the new one
    as an update of the old; None (a model not measured): it guesses by words alone. `rests`:
    the cosine from which cascade.guess takes a plan as resting on a changed about-me line;
    None: words alone."""

    floor: float
    w_cos: float
    w_kw: float
    chat: float
    english: bool = False
    low: float | None = None
    update: float | None = None
    rests: float | None = None


# SEARCH4b, on scripts/bench_search.py (fitted on its even-numbered questions, the odd ones held
# out). Only the floor differs per model: w_cos 0.4-0.7 fitted within 0.01 on both, so the
# weights stay 0.7/0.3. bge-small: with the query prefix it scores unrelated pages ~0.45-0.56 and
# real matches >= 0.7 (a real vault); 0.62 is the quantile where the same share of (page, query)
# pairs passes as heads did at 0.6 (3.6%, 30 queries on a 5,214-page vault), and the bench's
# English zero-hit questions need it (at 0.58 one of them gets a hit). EmbeddingGemma 2
# sits higher (unrelated ~0.52-0.62, answers ~0.63-0.86): 0.66. Chat pages x0.8, not 0.6: the
# old weight cost 0.03-0.04 nDCG@10 on both models; 1.0 scored higher still, but the made-up
# fixture often has the chat as the answer, so they keep a light down-rank.
# SQ2 (0.9.0), same fit split, the 38 held-out questions read only after choosing:
# bge-small low 0.56 (the gate stays 0.62, so zero-hit questions keep Empty .50; a plain floor
# under 0.61 drops it to .25): fit .749 -> .769, all .743 -> .764; lows 0.50-0.56 all score
# .764-.766, 0.56 is the plateau's top, the edge of the real-vault unrelated range. Only
# keepfold_recall's own ranked list reads it (`near`): a date filter or sort over the wider pool
# picked near misses as "the first" (recall's path questions .521 -> .480), and Chat lost on the
# fit split (.554 -> .545), so they and every other caller keep `floor`. Gemma: a low floor costs
# it (0.60-0.64 all under 0.66 at every chat weight), chat 0.9 wins: fit .851 -> .872, all .855
# -> .869. Tried and not taken: w_cos 0.5-0.8 for bge, W_PHON 0.3-1.0 (within .005), a floor of the
# query's median + 0.06-0.14 (bge all .742-.750, Malayalam down .02-.05), gemma w_cos 0.8-0.9
# (fit +.003-.006, the grid's edge).
# `update` (5 Dec, every about-me line of scripts/bench_lifecycle.py's worlds against the lines
# of its page): bge-small scores lines about different things at most 0.67 in Latin script and
# the updates written with no `supersedes` 0.81-0.88 (0.72 is review.COS, kept); EmbeddingGemma 2
# scores different things up to 0.79 (0.83 with another line as close: review.MARGIN) and those
# updates 0.84-0.93.
# `rests` (6 Dec, each changed me/profile or me/goals line of the lifecycle worlds, and the goal
# lines naming what it dropped, against every plan's "title: summary"): bge-small puts plans that
# do not rest on the line at most 0.59 (the anti-trap "Clinical skills revision" against the
# dropped NCLEX goal), the ones that do 0.62-0.72; with review.MARGIN only the top plan of a line
# can pass. EmbeddingGemma 2 is not measured: words alone.
FUSION = {
    "BAAI/bge-small-en-v1.5": Fusion(
        floor=0.62, w_cos=0.7, w_kw=0.3, chat=0.8, english=True, low=0.56, update=0.72, rests=0.62
    ),
    "onnx-community/embeddinggemma-2-ONNX": Fusion(
        floor=0.66, w_cos=0.7, w_kw=0.3, chat=0.9, update=0.81
    ),
}
DEFAULT_FUSION = Fusion(floor=0.62, w_cos=0.7, w_kw=0.3, chat=0.8)  # a model not measured


def _model_name() -> str:
    """The model this process embeds with, the key of FUSION: the loaded embedder's
    (`load_embedder`), else the fast preset's. Tests and the bench replace it."""
    m = getattr(_embedder, "model", None)
    return m if isinstance(m, str) else MODEL


def fusion(embed=None) -> Fusion:
    """The FUSION entry of `embed`'s model (a real embedder carries `model`), else of
    `_model_name()`; DEFAULT_FUSION for a model it does not list."""
    m = getattr(embed, "model", None)
    return FUSION.get(m if isinstance(m, str) else _model_name(), DEFAULT_FUSION)


def min_cos(embed=None) -> float:
    """The model's cosine floor (`fusion`): under it a page is not similar to the query."""
    return fusion(embed).floor


def cosine_counts(text: str, embed=None) -> bool:
    """Whether the model's cosine (`fusion`) means anything for `text`: not for a question mostly
    in a non-Latin script under an English-only model (bge-small), which recall then ranks by
    its keyword and phonetic arms alone."""
    return not (fusion(embed).english and mostly_non_latin(text))


MIN_KW_COVER = 0.5  # under the floor, a keyword hit must match this share of the query's terms
# PLAN-0.7 §5.0 fix 2: a question's frame ("how many", "did I", "remember") is in almost no
# answer page, so it held the right page's keyword cover under MIN_KW_COVER; these words leave
# the cover and the BM25 (`_terms`) unless the query is nothing else (D20 F2's frame list).
QUESTION_WORDS = frozenset(
    "what which who whom whose when where why how did do does done was were have has had ever "
    "remember recall know knew tell show find found give about any anything something "
    "everything please many much long one two three four five six seven eight nine ten first "
    "second third last different named called say says said kind type vault note notes "
    "mine".split()
)
# The same in Devanagari and Malayalam script: postpositions, pronouns, helper verbs and
# question words, chosen from the grammar and not from the bench's questions. Few pages share
# a script, so BM25 weighed "की" or "എന്തൊക്കെ" like a rare word (bench, 2 Dec 2026: nDCG all
# bge .764 -> .780, Gemma .868 -> .873, Gemma Empty .50 -> .75, held-out up on both; the same
# words romanised, "kya", "mein", went nowhere or down, so they stay).
QUESTION_WORDS |= frozenset(
    normalize_for_search(w)
    for w in (
        "का की के को में मे से पर ने है हैं था थी थे हो हूँ हूं और या भी तो ही एक यह वह ये वे इस उस "
        "इन उन क्या कैसे कैसा कैसी कौन कब कहाँ कहां क्यों लिए लिये अपने अपना अपनी मैं मेरा मेरी मेरे "
        "मुझे हम हमें हमारा तुम आप कि जो कुछ वाला वाले वाली करना करें करने करते चाहिए होता होती होते "
        "बारे "
        "എന്ത് എന്താണ് എന്തൊക്കെ എങ്ങനെ എവിടെ എപ്പോൾ എന്തിന് എന്തുകൊണ്ട് ആര് ഏത് ഏതാണ് ഒരു ഈ ആ "
        "ആണ് ഉണ്ട് ഇല്ല വേണം എന്ന് എന്നാൽ അത് ഇത് എന്റെ എനിക്ക് ഞാൻ നമ്മുടെ നിങ്ങൾ കൂടെ പോലെ മാത്രം"
    ).split()
)
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge, queries only
# SEARCH4c: the search model presets. `tag` names the model's stores (`store_rel`; "" keeps
# today's names); `batch` is fastembed's batch per model call (its peak RAM); `onnx`, how to
# load an export fastembed does not list (as scripts/bench_search.py). Sizes and RAM: the
# SEARCH4a bench (docs/design/v11/SEARCH-PLAN.md); licences: the Hugging Face cards, 29 Nov 2026.
DEFAULT = "fast"
# G11: `revision` and `sha256` pin what `keepfold model download` fetches, taken 11 Dec 2026 from
# https://huggingface.co/api/models/<repo>/revision/main?blobs=true (the commit sha, the LFS
# sha256 of each weight file); the small files (not LFS) hashed from their /resolve/<revision>/
# URLs. meaning's tokenizer_config.json is left out: `_load_model` adds model_max_length to it.
PRESETS = {
    "fast": {
        "model": MODEL,
        "hf": "Qdrant/bge-small-en-v1.5-onnx-Q",  # what fastembed fetches
        "revision": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
        "sha256": {
            "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f24"
            "31",
            "config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
            "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a35"
            "0503a",
            "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
            "tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029"
            "f53",
        },
        "dim": 384,
        "query": QUERY_PREFIX,
        "passage": "",
        "tag": "",
        "gpu": True,
        "gpu_mb": 800,  # R64 G0: 77x on the GPU, +621 MB of VRAM
        "size": "about 65 MB",
        "ram": "about 0.5 GB",
        "languages": "English",
        "licence": "MIT",
        "licence_url": "https://huggingface.co/BAAI/bge-small-en-v1.5",
    },
    "meaning": {
        "model": "onnx-community/embeddinggemma-2-ONNX",
        "dim": 768,
        "revision": "daa72c51243991dfcaf9f9137d2c573d8f7790c0",
        "sha256": {
            "onnx/model_q4.onnx": "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a"
            "9",
            "onnx/model_q4.onnx_data": "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac"
            "3df49",
            "tokenizer.json": "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
            "config.json": "8d011bfe08b5e345bbe0b81e5c6fd02c381920b345b986047bc2a33ce7b90d1d",
            "preprocessor_config.json": "9344893f8d0573a46ebb2ca54c03f56d044cea194c8dcfb1f4d652240a"
            "c21daa",
        },
        "query": "task: search result | query: ",
        "passage": "title: none | text: ",
        "tag": "embeddinggemma-2",
        "size": "about 200 MB",
        "ram": "about 2 GB",
        "languages": "many languages, Hindi and Malayalam among them",
        "licence": "Apache 2.0",
        "licence_url": "https://ai.google.dev/gemma/docs/gemma_4_license",
        # its base model's card (google/embeddinggemma-2): "Deployments must adhere to
        # the Gemma Prohibited Use Policy"; neither card is gated or asks to accept terms
        "policy": "the Gemma Prohibited Use Policy",
        "policy_url": "https://ai.google.dev/gemma/prohibited_use_policy",
        # peak RAM of a background build (29 Nov 2026): 150 short pages 518 MB at 8, 711
        # at 16, 1128 at 32, 1967 at 64 (fastembed's default), all in 31-35 s; 40 long
        # notes (218 full chunks) 1234 MB at 8, 2177 at 16, 142 vs 147 s
        "batch": 8,
        "gpu": True,
        "gpu_mb": 3800,  # R64 G0: 20x on the GPU, +3.4 GB of VRAM
        "onnx": {
            "file": "onnx/model_q4.onnx",
            "extra": ["onnx/model_q4.onnx_data"],
            "output": "sentence_embedding",
            "gb": 0.17,
            "max_len": 2048,
            "empty": ["image_features", "video_features", "audio_features"],
        },
    },
}
MARKER = ".complete"  # doctor.MODEL_READY: `keepfold model download` writes it when done
DECAY = 0.5  # score factor per graph hop
ENTITY_W = 0.5  # R60 D5: a bridge weighs DECAY x this x p, under a 1-hop explicit link
# R60 G2 follow-up: compete is the default (reserved displaced chat_eval Q55's gold
# page; G3 benches decide). "reserved" is the alternative: bridges take a linked slot
ENTITY_SLOTS = "compete"
_entities = graph.neighbours  # tests swap it
MAX_LIMIT = 20
# a page whose status says it no longer holds, so an old decision never outranks its successor
STALE_WEIGHT = 0.5
STALE = {
    ("decision", "superseded"),
    ("decision", "retired"),
    ("project", "archived"),
    ("loop", "dropped"),
}
RECENT_BOOST, RECENT_DAYS = 0.12, 180  # a dated journal or chat page: up to +12%, fading
# a query asking how things are now: any dated page, up to +30%, fading faster
CURRENT_BOOST, CURRENT_DAYS = 0.3, 90
_CURRENT = re.compile(
    r"\b(?:current|currently|now|still|latest|nowadays|anymore|these days"
    r"|at the moment)\b",
    re.IGNORECASE,
)


def is_current(query: str) -> bool:
    """Whether `query` asks how things stand now (`_factors`' stronger recency)."""
    return bool(_CURRENT.search(query or ""))


BATCH = 64
PROGRESS_S = 5.0  # a long embedding pass says how far it got
# vault root -> (the store's stamp as last seen, cache, stacked rows or None)
_MEM: dict[Path, tuple] = {}
_embedder = None
_EMBED_LOCK = threading.Lock()


def models_dir() -> Path:
    """Beside ~/.keepfold/config.yaml (the vault pointer, cli._pointer)."""
    return Path.home() / ".keepfold" / "models"


def chosen() -> str:
    """The preset `search_model` in ~/.keepfold/config.yaml names; DEFAULT when it is missing or
    unknown."""
    from keepfold.taint import config

    p = config().get("search_model")
    return p if isinstance(p, str) and p in PRESETS else DEFAULT


def marker(preset: str) -> str:
    """The file in models_dir() a finished `keepfold model download` of `preset` leaves."""
    return MARKER if preset == DEFAULT else f"{MARKER}-{PRESETS[preset]['tag']}"


def _folder(model: str) -> str:
    """fastembed's (Hugging Face's) cache folder of the repo `model` in models_dir()."""
    return f"models--{model.replace('/', '--')}"


def model_files(preset: str) -> list[Path]:
    """`preset`'s files in models_dir() (its download and its marker), those that exist."""
    s, d = PRESETS[preset], models_dir()
    return [p for p in (d / _folder(s.get("hf", s["model"])), d / marker(preset)) if p.exists()]


MISMATCH = (
    "The downloaded search model did not match the expected file. Run `keepfold model "
    "download` again; if it fails twice, report it."
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _snapshot(repo: str, revision: str, files: list[str]) -> None:
    """Fetch `files` of `repo` at `revision` into models_dir() (tests replace it)."""
    from huggingface_hub import snapshot_download

    snapshot_download(repo, revision=revision, allow_patterns=files, cache_dir=str(models_dir()))


def prefetch(preset: str) -> None:
    """Fetch the pinned revision's files, so fastembed finds them in its cache."""
    s = PRESETS[preset]
    _snapshot(s.get("hf", s["model"]), s["revision"], list(s["sha256"]))


def verify(preset: str) -> None:
    """Hash every pinned file of every snapshot folder of `preset` against its sha256; the
    pinned revision's folder must hold them all. A bad file is deleted and VaultError raised."""
    s = PRESETS[preset]
    snaps = models_dir() / _folder(s.get("hf", s["model"])) / "snapshots"
    bad = False
    for d in snaps.iterdir() if snaps.is_dir() else ():
        for rel, want in s["sha256"].items():
            f = d / rel
            if f.is_file() and _sha256(f) != want:
                f.unlink(missing_ok=True)
                bad = True
    pinned = snaps / s["revision"]
    if bad or not all((pinned / rel).is_file() for rel in s["sha256"]):
        raise VaultError("model_mismatch", MISMATCH)


def seal(preset: str) -> None:
    """After a download: verify it, then write the marker as JSON {revision, sha256}."""
    verify(preset)
    s = PRESETS[preset]
    (models_dir() / marker(preset)).write_text(
        json.dumps({"revision": s["revision"], "sha256": s["sha256"]}) + "\n", encoding="utf-8"
    )


def downloaded(preset: str) -> bool:
    """`preset`'s model is whole: its download finished (`marker`). The fast preset's older
    downloads have no marker; they count when models_dir() holds files of it, none left
    half-written (Hugging Face's `*.incomplete`); another preset's files do not count."""
    d = models_dir()
    if (d / marker(preset)).is_file():
        return True
    if preset != DEFAULT or not d.is_dir():
        return False
    others = {
        n for p, s in PRESETS.items() if p != DEFAULT for n in (marker(p), _folder(s["model"]))
    }
    mine = [x for x in d.iterdir() if x.name not in others]
    return bool(mine) and not any(
        x.name.endswith(".incomplete") or (x.is_dir() and next(x.rglob("*.incomplete"), None))
        for x in mine
    )


def store_rel(rel: str, model: str = MODEL) -> str:
    """The store `rel` (a .db under .keepfold) of `model`: the fast preset's under `rel` itself,
    so its users never rebuild; another model's with its tag (vectors-embeddinggemma-2.db)."""
    tag = next(
        (s["tag"] for s in PRESETS.values() if s["model"] == model),
        re.sub(r"[^\w.-]+", "-", model.rsplit("/", 1)[-1]).lower(),
    )
    return f"{rel[:-3]}-{tag}.db" if tag else rel


def model_of(embed, dim: int | None = None) -> str:
    """The model `embed` is (its `model`; a test's fake is the fast one).
    A wrapper keeps it with functools.wraps (app.actions' watched_embed does).
    shortcut: an embed without `model` is told by its dims; a new preset with the fast one's
    dims would need its wrappers to carry `model`."""
    if (m := getattr(embed, "model", None)) is not None:
        return m
    return next((s["model"] for p, s in PRESETS.items() if p != DEFAULT and s["dim"] == dim), MODEL)


_SERVED: ContextVar[Path | None] = ContextVar("keepfold_served_vault", default=None)


def _vault_root(root: Path | None) -> Path | None:
    """`root`, else the vault being served (`embedder_at`), else the vault KEEPFOLD_VAULT or the
    config's pointer names (cli._vault's rule without --vault)."""
    if root is not None:
        return Path(root)
    if (served := _SERVED.get()) is not None:
        return served
    from keepfold.taint import config

    v = os.environ.get("KEEPFOLD_VAULT") or config().get("vault")
    return Path(v) if isinstance(v, str) and v else None


def complete(preset: str, root: Path | None = None) -> bool:
    """`build` finished `preset`'s stores for the vault at `root` (`_vault_root`): its notes'
    store says so (a store emptied for new settings, or made again, does not)."""
    model = PRESETS[preset]["model"]
    root = _vault_root(root)
    p = root / store_rel(CACHE, model) if root is not None else None
    if p is None or not p.is_file():
        return False
    try:
        with closing(vecstore.connect(p, create=False)) as con:
            return (
                vecstore.get_meta(con, "complete") is True
                and (vecstore.get_meta(con, "settings") or {}).get("model") == model
            )
    except sqlite3.Error:
        return False


def active(root: Path | None = None) -> str:
    """The preset whose vectors search uses now: the chosen one once downloaded and (but for
    DEFAULT) its stores for the vault complete; else DEFAULT when downloaded; else another
    complete one; else DEFAULT (keyword only until a model is downloaded, as before presets).
    `root` None: the vault of `_vault_root` (the one `embedder_at` serves, else the config's)."""
    for p in dict.fromkeys([chosen(), DEFAULT, *PRESETS]):
        if downloaded(p) and (p == DEFAULT or complete(p, root)):
            return p
    return DEFAULT


def active_model(root: Path | None = None) -> str:
    """The repo name of the model whose vectors search uses now (`active`)."""
    return PRESETS[active(root)]["model"]


def load_embedder(download: bool = False):
    """The active preset's model (`active`) as `embed(texts) -> array`, or None when it is not
    downloaded; with `download=True` (the `keepfold model download` command, the only caller
    that may fetch it) the chosen preset's. The function stays; the model behind it is dropped
    when idle and loaded again by its next call (`_Held`). Inside `background()` it loads
    nothing: the function, when the download is whole (`downloaded`), and its first embed
    loads the capped copy; files that do not load raise `NotLoaded` there. `_embedder` (what
    prime and review take as "this process has it") is set only by a load outside
    `background()`; once `active()` moves to another preset, the next call loads that one.
    Callers that serve a vault call `embedder_at(its root)`, which comes here."""
    global _embedder
    with _EMBED_LOCK:  # the server's warm-up thread and a first tool call may race
        if _embedder is not None and getattr(_embedder, "preset", None) is None:
            return _embedder  # a test's fake
        p = chosen() if download else active()
        if _embedder is not None and _embedder.preset == p:
            return _embedder
        embed = _embedder_for(p, download)
        if embed is not None and not getattr(_bg, "on", False):
            _embedder = embed
        return embed


def embedder_at(root: Path | None):
    """`load_embedder()` for the vault at `root`, the one this call serves (None: the config's):
    the model `active(root)` names, whichever vault the config points at (`keepfold mcp
    --vault`, a command's --vault, Chat's test vault). The vault rides in a context variable,
    so `load_embedder` (which tests replace) keeps its arguments, and threads do not mix."""
    with serving(root):
        return load_embedder()


def warm_up(root: Path | None) -> None:
    """Off the first search's path (the MCP server after its handshake, the app at start): load
    the model search uses for the vault at `root`, run one query through it, and read the
    visit items' vectors. Never a download: with no model there, nothing loads."""
    embed = embedder_at(root)
    if embed is None or getattr(embed, "preset", None) is None:  # none, or a test's fake
        return
    query_vector(embed, QUERY_PREFIX + "keepfold")  # onnxruntime's first run sets itself up
    if root is not None:
        from keepfold.browse import items, store
        from keepfold.vault import Vault

        v = Vault(Path(root))
        if store.exists(v):
            items._vectors(v, PRESETS[embed.preset]["dim"], embed.model)


@contextmanager
def serving(root: Path | None):
    """Inside it, `load_embedder()` (and `active()` without a root) answer for the vault at
    `root` (None: the config's); for a helper that loads the embedder without a vault."""
    token = _SERVED.set(Path(root) if root is not None else None)
    try:
        yield
    finally:
        _SERVED.reset(token)


def embedder_for(preset: str, download: bool = False):
    """`preset`'s model as `embed(texts) -> array`, or None when it is not downloaded (only
    `download` may fetch it); as `load_embedder`, but `_embedder` stays as it is (the build of
    a preset search does not use yet)."""
    with _EMBED_LOCK:
        return _embedder_for(preset, download)


def _embedder_for(preset: str, download: bool):
    if not download and not models_dir().is_dir():
        return None
    if not download and getattr(_bg, "on", False):
        return _REAL[preset] if downloaded(preset) else None
    main = _held(preset)[0]
    if download or main.model is None:  # one copy of each model
        try:
            model = _load_model(preset, download)
        except Exception:
            if download:
                raise
            return None
        main.put(model)
    return _REAL[preset]


# R57: the fast preset loads without fastembed, whose import alone (huggingface_hub, httpx,
# requests, tqdm, rich) took 1.5-4 s of a cold start (docs/benchmarks/search.md "Embedder cold
# start"); `_Light` runs the pinned files with onnxruntime and tokenizers. False: fastembed.
LIGHT = True
# ENABLE_EXTENDED makes the session ~250 ms sooner, but the first embed then takes ~80 ms more
# (net 0) and the vectors move by up to 4e-4; ENABLE_ALL is fastembed's and keeps them identical
ORT_LEVEL = "ORT_ENABLE_ALL"


def session_options(threads: int | None = None):
    """onnxruntime SessionOptions for a model session: `ORT_LEVEL`, no CPU arena unless ARENA,
    `threads` for the intra- and inter-op pools (None: onnxruntime's own)."""
    import onnxruntime as ort

    so = ort.SessionOptions()
    so.graph_optimization_level = getattr(ort.GraphOptimizationLevel, ORT_LEVEL)
    so.enable_cpu_mem_arena = ARENA
    if threads is not None:
        so.intra_op_num_threads = so.inter_op_num_threads = threads
    return so


class _Light:
    """bge-small (`PRESETS['fast']`) as `embed(texts, batch_size) -> rows`, as fastembed's
    TextEmbedding made them: its tokenizer set-up (truncation, batch-longest padding), the
    CLS row of the last hidden state, L2-normalised. Reads the files `seal` verified."""

    def __init__(self, folder: Path, threads: int | None = None):
        import onnxruntime as ort
        from tokenizers import AddedToken, Tokenizer

        cfg = json.loads((folder / "tokenizer_config.json").read_text("utf-8"))
        tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        side = cfg.get("truncation_side") or (tok.truncation or {}).get("direction", "right")
        tok.enable_truncation(max_length=cfg["model_max_length"], direction=side)
        for v in json.loads((folder / "special_tokens_map.json").read_text("utf-8")).values():
            for t in v if isinstance(v, list) else [v]:
                tok.add_special_tokens([AddedToken(**t) if isinstance(t, dict) else t])
        pad = tok.padding or {}
        pad_token = pad.get("pad_token") or cfg["pad_token"]
        pad_id = pad.get("pad_id")
        tok.enable_padding(
            direction=cfg.get("padding_side") or pad.get("direction", "right"),
            pad_id=tok.token_to_id(pad_token) if pad_id is None else pad_id,
            pad_type_id=pad.get("pad_type_id", 0),
            pad_token=pad_token,
        )
        self.tokenizer = tok
        self.model = ort.InferenceSession(
            str(folder / "model_optimized.onnx"),
            providers=PROVIDERS,
            sess_options=session_options(threads),
        )
        self._names = {n.name for n in self.model.get_inputs()}

    def embed(self, documents, batch_size: int = 256, **_):
        docs = [documents] if isinstance(documents, str) else list(documents)
        for i in range(0, len(docs), batch_size):
            enc = self.tokenizer.encode_batch(docs[i : i + batch_size])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            feed = {"input_ids": ids}
            if "attention_mask" in self._names:
                feed["attention_mask"] = np.array([e.attention_mask for e in enc], dtype=np.int64)
            if "token_type_ids" in self._names:
                feed["token_type_ids"] = np.zeros_like(ids)
            out = self.model.run(None, feed)[0]
            out = out[:, 0] if out.ndim == 3 else out
            yield from out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)


def _fast_folder() -> Path | None:
    """The fast preset's pinned snapshot folder when it holds every pinned file (`seal` hashed
    them); None for an older download without the pin, which fastembed's lookup still finds."""
    s = PRESETS[DEFAULT]
    d = models_dir() / _folder(s["hf"]) / "snapshots" / s["revision"]
    return d if all((d / rel).is_file() for rel in s["sha256"]) else None


# onnxruntime's execution providers; the GPU worker (R64) sets it before it loads a model. A
# fastembed call gets `providers=` only when it is not this default: today's call stays as it was.
PROVIDERS: list = ["CPUExecutionProvider"]


def _provider_kw() -> dict:
    return {} if PROVIDERS == ["CPUExecutionProvider"] else {"providers": PROVIDERS}


def _text_embedding(download: bool = False, threads: int | None = None):
    if LIGHT and not download and (folder := _fast_folder()) is not None:
        try:
            return _Light(folder, threads)
        except Exception as e:  # an odd onnxruntime or file: fastembed is the proven path
            log.warning("light embedder not used: %s", type(e).__name__)
    from fastembed import TextEmbedding  # slow import: keep it off CLI and server start

    return TextEmbedding(
        MODEL,
        cache_dir=str(models_dir()),
        local_files_only=not download,
        threads=threads,
        enable_cpu_mem_arena=ARENA,
        **_provider_kw(),
    )


def _load_model(preset: str, download: bool = False, threads: int | None = None):
    """`preset`'s fastembed model from models_dir() (only `download` may fetch it); a model
    fastembed does not list is registered first and loaded for its text only, as the bench
    loads it (scripts/bench_search.py `embedder`)."""
    if preset == DEFAULT:
        return _text_embedding(download, threads)  # looked up here: tests replace it
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    spec = PRESETS[preset]
    o = spec["onnx"]
    if not any(m["model"] == spec["model"] for m in TextEmbedding.list_supported_models()):
        TextEmbedding.add_custom_model(
            spec["model"],
            pooling=PoolingType.DISABLED,
            normalization=True,
            sources=ModelSource(hf=spec["model"]),
            dim=spec["dim"],
            model_file=o["file"],
            size_in_gb=o["gb"],
            additional_files=o["extra"],
            output_name=o["output"],
        )

    def make():
        return TextEmbedding(
            spec["model"],
            cache_dir=str(models_dir()),
            local_files_only=not download,
            threads=threads,
            enable_cpu_mem_arena=ARENA,
            **_provider_kw(),
        )

    try:
        m = make()
    except ValueError:
        # the export's tokenizer_config.json names no model_max_length, which fastembed needs
        found = list(
            models_dir().glob(f"{_folder(spec['model'])}/snapshots/*/tokenizer_config.json")
        )
        if not found:
            raise
        for p in found:
            p.write_text(
                json.dumps(json.loads(p.read_text("utf-8")) | {"model_max_length": o["max_len"]}),
                encoding="utf-8",
            )
        m = make()
    inner = m.model  # a multimodal graph: text only, so no image, video or audio rows
    pre = inner._preprocess_onnx_input
    inner._preprocess_onnx_input = lambda feed, **kw: (
        pre(feed, **kw) | {n: np.zeros((0, 512), np.float32) for n in o["empty"]}
    )
    return m


class NotLoaded(VaultError):
    """Background work's first embed found the model's files whole but not loading (corrupt):
    the caller goes on without the model, as when load_embedder returns None."""

    def __init__(self):
        super().__init__("not_set_up", NOT_SET_UP)


def _prefixed(spec: dict, texts) -> list[str]:
    """`texts` with the model's own prefixes: a text starting with QUERY_PREFIX is a query (every
    caller adds it to a query), anything else a passage."""
    if spec["query"] == QUERY_PREFIX and not spec["passage"]:
        return list(texts)
    n = len(QUERY_PREFIX)
    return [
        spec["query"] + t[n:] if t.startswith(QUERY_PREFIX) else spec["passage"] + t for t in texts
    ]


def _run(m, spec: dict, texts) -> np.ndarray:
    kw = {"batch_size": spec["batch"]} if spec.get("batch") else {}
    return np.asarray(list(m.embed(_prefixed(spec, texts), **kw)), dtype=np.float32)


def _real(preset: str):
    """The real embed of `preset`'s model: in `background()` the capped copy, when it loads."""
    spec = PRESETS[preset]

    def embed(texts) -> np.ndarray:
        main, capped = _held(preset)
        bg = getattr(_bg, "on", False)
        if bg:
            with capped.use() as m:
                if m:
                    return _run(m, spec, texts)
        try:
            with main.use(touch=not bg) as m:
                return _run(m, spec, texts)
        except Exception as e:
            if bg and main.model is None:  # its load failed, not an embed
                raise NotLoaded() from e
            raise

    embed.preset, embed.model = preset, spec["model"]
    return embed


def _quiet(preset: str):
    """The main model for background work that found it in memory (`loaded_embedder`): its use
    does not restart the idle clock, so only a person's own use keeps the model loaded."""
    spec = PRESETS[preset]

    def embed(texts) -> np.ndarray:
        with _held(preset)[0].use(touch=False) as m:
            return _run(m, spec, texts)

    embed.preset, embed.model = preset, spec["model"]
    return embed


_REAL = {p: _real(p) for p in PRESETS}
_QUIET = {p: _quiet(p) for p in PRESETS}
_embed_real, _embed_quiet = _REAL[DEFAULT], _QUIET[DEFAULT]


def loaded_embedder():
    """For work that embeds only with a model already in memory (the safety net, review's
    scorer): the quiet embed of `_embedder`'s preset (DEFAULT without one) while its main model
    is loaded, else None; never a load. An `_embedder` other than a real model's (a test's) is
    returned as it is.
    shortcut: a drop between this check and the embed loads it again for that call (dropped at
    the next idle check, as its clock was not restarted)."""
    p = DEFAULT if _embedder is None else getattr(_embedder, "preset", None)
    if p is None:
        return _embedder
    return _QUIET[p] if _held(p)[0].model else None


# ---- idle unload: a model unused for IDLE_UNLOAD seconds is dropped ---------------------------

IDLE_UNLOAD = 600.0  # seconds unused before a model is dropped; its next use loads it again
IDLE_CHECK = 60.0  # seconds between the idle thread's checks
# the Keepfold app's window is open (app.desktop sets it): the idle thread drops nothing, so a
# search there never waits on a reload; the headless MCP server never sets it
HOLD = False
# onnxruntime's CPU arena keeps the largest batch's buffers for the session's life (after an
# index build, 1.6 GB); without it a run frees them. A query is no slower; bulk embedding is
# 7-40% slower (docs/benchmarks/memory.md)
ARENA = False
# Windows: once the last model is dropped, the idle process empties its working set (`_trim`)
TRIM = True


class _Held:
    """A model made by `load()` on first use and dropped by `drop_idle` once unused for
    IDLE_UNLOAD seconds; never while a call holds it (`use`). A load that returned a falsy
    model (the capped copy that failed) stays as it is: never dropped, never tried again.
    A use with `touch=False` (background work) leaves the idle clock where a person's last use
    set it: background work never keeps a model, and one no person used goes at the next
    check."""

    def __init__(self, load):
        self.load, self.lock = load, threading.Lock()
        self.model, self.used, self.busy = None, 0.0, 0

    def put(self, model) -> None:
        with self.lock:
            self.model, self.used = model, time.monotonic()
        _watch()

    @contextmanager
    def use(self, touch: bool = True):
        with self.lock:  # one load, not two: a racing call waits for it
            if self.model is None:
                self.model = self.load()
                _watch()
            self.busy += 1
            m = self.model
        try:
            yield m
        finally:
            with self.lock:
                self.busy -= 1
                if touch:
                    self.used = time.monotonic()

    def drop(self, now: float) -> bool:
        with self.lock:
            if not self.model or self.busy or now - self.used < IDLE_UNLOAD:
                return False
            m, self.model = self.model, None
        if close := getattr(m, "close", None):  # the GPU embedder ends its child (R64)
            close()
        return True


def drop_idle(now: float | None = None) -> list[str]:
    """Drop every model unused for IDLE_UNLOAD seconds (`_watch`'s thread calls it every
    IDLE_CHECK); the names of those dropped."""
    now = time.monotonic() if now is None else now
    return [
        name
        for name, h in (("embedder", _main), ("background copy", _capped), *_others())
        if h.drop(now)
    ]


def _others() -> list[tuple[str, _Held]]:
    """The other presets' models made so far, named for `drop_idle`."""
    return [
        x
        for p, (m, c) in list(_OTHER.items())
        for x in ((f"{p} embedder", m), (f"{p} background copy", c))
    ]


def idle_pass(now: float | None = None) -> list[str]:
    """One check of the idle thread: `drop_idle` (none while HOLD), then, when that dropped the
    last model held, `_trim`. The names of the models dropped."""
    if HOLD:
        return []
    dropped = drop_idle(now)
    if dropped:
        _trim_if_none()
    return dropped


def _trim_if_none() -> None:
    """`_trim` once no model is held (TRIM): after an idle drop or a background run's end."""
    if TRIM and not any(h.model for h in (_main, _capped, *(h for _, h in _others()))):
        _trim()


def _trim() -> None:
    """Empty this process's working set (Windows; nothing elsewhere). Its pages go to the
    standby list, where other programs may have them; the next call faults back only what it
    touches. Private bytes do not change: what the process still holds is in them
    (docs/benchmarks/memory.md, M3)."""
    if sys.platform != "win32":
        return
    import ctypes

    k = ctypes.WinDLL("kernel32")  # its own instance: the argtypes below stay local
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    k.K32EmptyWorkingSet(k.GetCurrentProcess())


_WATCH_LOCK = threading.Lock()
_watching = False


def _watch() -> None:
    """Start the idle thread (once per process, on the first model load)."""
    global _watching
    with _WATCH_LOCK:
        if _watching:
            return
        _watching = True

    def loop():
        while True:
            time.sleep(IDLE_CHECK)
            idle_pass()

    threading.Thread(target=loop, name="keepfold-model-idle", daemon=True).start()


# ---- background embedding: half the cores, below-normal priority -----------------------------

BG_THREADS = max(1, (os.cpu_count() or 2) // 2)  # a background build leaves the rest to the owner
_bg = threading.local()


@contextmanager
def background():
    """Embedding in this thread is background work while inside: the real model's calls go to
    a second copy capped at BG_THREADS threads, all at below-normal priority (Windows), so the
    PC stays quick. A query in another thread keeps the full model. Nests. The outermost exit
    drops the copy (unless another thread's background work holds it): it served only this.
    When that leaves no model, the working set is emptied too (`_trim_if_none`)."""
    if getattr(_bg, "on", False):
        yield
        return
    _bg.on = True
    old = _priority(_BELOW_NORMAL)
    try:
        yield
    finally:
        _bg.on = False
        if any([h.drop(math.inf) for h in (_capped, *(c for _, c in list(_OTHER.values())))]):
            _trim_if_none()
        if old is not None:
            _priority(old)


def _capped_load(preset: str = DEFAULT):
    """The capped copy of `preset`'s model (made on first background use, again after an idle
    drop), or False when it cannot be loaded: the full model does background work then. R64: a
    preset on the GPU allow list gets the sidecar when `gpu.client.open` returns one (every D7
    check lives there), wrapped so a GPU failure goes on with today's copy."""
    if PRESETS[preset].get("gpu"):
        try:
            from keepfold.gpu import client  # lazy: no GPU code at import

            if (c := client.open(preset)) is not None:
                return client.Embedder(c, lambda: _cpu_capped(preset) or _load_model(preset))
        except Exception as e:  # D9: silent, the type name only
            log.warning("GPU embedding not used: %s", type(e).__name__)
    return _cpu_capped(preset)


def _cpu_capped(preset: str):
    before = _threads()
    try:
        m = _load_model(preset, threads=BG_THREADS)
        list(m.embed(["keepfold"]))  # onnxruntime has made its threads by now
    except Exception as e:
        log.warning("background embedding uses the full model: %s", type(e).__name__)
        return False
    # shortcut: a thread another part of the process made in this second is lowered
    # too; harmless, as background work is all this process does then
    _lower(_threads() - before)
    return m


# the lambdas look the loaders up at load time, so tests can replace them
_main = _Held(lambda: _text_embedding())
_capped = _Held(lambda: _capped_load())
_OTHER: dict[str, tuple[_Held, _Held]] = {}  # another preset -> (its model, its capped copy)


def _held(preset: str) -> tuple[_Held, _Held]:
    """(the model, the capped copy) of `preset`; the fast one's are `_main` and `_capped`."""
    if preset == DEFAULT:
        return _main, _capped
    if preset not in _OTHER:
        _OTHER.setdefault(
            preset, (_Held(lambda: _load_model(preset)), _Held(lambda: _capped_load(preset)))
        )
    return _OTHER[preset]


_BELOW_NORMAL = -1  # THREAD_PRIORITY_BELOW_NORMAL


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32")  # its own instance: the argtypes below stay local
    H = wintypes.HANDLE
    k.GetCurrentThread.restype = k.OpenThread.restype = H
    k.CreateToolhelp32Snapshot.restype = H
    k.SetThreadPriority.argtypes = [H, ctypes.c_int]
    k.GetThreadPriority.argtypes = k.CloseHandle.argtypes = [H]
    k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.Thread32First.argtypes = k.Thread32Next.argtypes = [H, ctypes.c_void_p]
    return k


def _priority(p: int) -> int | None:
    """Set this thread's priority (Windows); the one it had, None elsewhere."""
    if sys.platform != "win32":
        return None
    k = _kernel32()
    h = k.GetCurrentThread()
    old = k.GetThreadPriority(h)
    k.SetThreadPriority(h, p)
    return old


def _threads() -> set[int]:
    """The ids of this process's threads (Windows; empty elsewhere)."""
    if sys.platform != "win32":
        return set()
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):  # THREADENTRY32
        _fields_ = [
            ("size", wintypes.DWORD),
            ("usage", wintypes.DWORD),
            ("tid", wintypes.DWORD),
            ("pid", wintypes.DWORD),
            ("base", wintypes.LONG),
            ("delta", wintypes.LONG),
            ("flags", wintypes.DWORD),
        ]

    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
    if not snap or snap == ctypes.c_void_p(-1).value:
        return set()
    out, e, pid = set(), Entry(), k.GetCurrentProcessId()
    e.size = ctypes.sizeof(Entry)
    try:
        ok = k.Thread32First(snap, ctypes.byref(e))
        while ok:
            if e.pid == pid:
                out.add(e.tid)
            ok = k.Thread32Next(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def _lower(tids) -> None:
    """Below-normal priority for these threads of this process (Windows)."""
    if not tids:
        return
    k = _kernel32()
    for t in tids:
        if h := k.OpenThread(0x0020, False, t):  # THREAD_SET_INFORMATION
            k.SetThreadPriority(h, _BELOW_NORMAL)
            k.CloseHandle(h)


def is_chat(n: dict) -> bool:
    """An imported chat page: a resource whose `Timeline:` line names its `Source:` app."""
    return n["kind"] == "resource" and bool(page_source(n["body"]))


def _chat_page(index: Index, id: str, n: dict) -> bool:
    """`is_chat(n)`; a lazy index (its bodies are store reads) remembers it per page until a page
    changes, so ranking a few thousand resource candidates reads each body once, not per query."""
    if n["kind"] != "resource" or not index.lazy_bodies:
        return is_chat(n)
    seen = index._store._memo("is_chat", dict)
    if id not in seen:
        seen[id] = is_chat(n)
    return seen[id]


def _today() -> str:
    """The local day recency counts from (tests patch it)."""
    return local_day(datetime.now(UTC))


def older_versions(index: Index) -> frozenset[str]:
    """RR-18: imported pages a newer import of the same file replaced: the same `Source:`
    label, `From:` origin and title on the header line (sources.HEADER) and an older Date
    (`x-2` is newer than `x` on the same day). A read-time fold, kept while no page changes
    (`Index.memo`) and, across changes, per page (R71 B8: `Index.folded` parses a page that was
    added or changed, not every resource body); nothing is stored."""
    return index.memo("older_versions", lambda: _older_versions(index))


def _import_header(title: str, body: str):
    """((source label, origin, title), date) of a resource whose header line names its origin."""
    from keepfold.sources import HEADER  # lazy: sources pulls in the import machinery

    if (m := HEADER.search(body[:2000])) and m.group(3):
        return (m.group(1), m.group(3), title), m.group(2)


def _older_versions(index: Index) -> frozenset[str]:
    groups: dict[tuple, list] = {}
    for id, (key, day) in index.folded("older_versions", "resource", _import_header).items():
        groups.setdefault(key, []).append((day, len(id), id))
    return frozenset(i for g in groups.values() for *_, i in sorted(g)[:-1])


def _older_versions_walk(index: Index) -> frozenset[str]:
    """`_older_versions` by the plain walk over every resource body: what the tests compare to."""
    groups: dict[tuple, list] = {}
    for id, n in index.iter_notes(("resource",)):
        if (h := _import_header(n["title"], n["body"])) is not None:
            groups.setdefault(h[0], []).append((h[1], len(id), id))
    return frozenset(i for g in groups.values() for *_, i in sorted(g)[:-1])


def _factors(
    index: Index,
    id: str,
    chats: bool,
    quiet: dict[str, float] | None,
    current: bool = False,
    older: frozenset[str] = frozenset(),
) -> dict:
    """A page's score factors other than 1 after the floors: `quiet`, its harvest.quiet weight
    (0 hides a folded copy even with `chats`), else `chat`, `fusion().chat` for a chat page (`chats`
    lifts both but 0); `status`, STALE_WEIGHT for a STALE status; `older_version`, STALE_WEIGHT
    for a page in `older` (`older_versions`); `recency`, up to
    1 + RECENT_BOOST for a journal or chat page dated in the last months, or with `current`
    (`is_current` query) up to 1 + CURRENT_BOOST for any dated page."""
    q = (quiet or {}).get(id)
    if q == 0:
        return {"quiet": 0.0}
    n = index._notes[id]
    chat = _chat_page(index, id, n)
    f = {}
    if q is not None:
        if not chats:
            f["quiet"] = q
    elif chat and not chats:
        f["chat"] = fusion().chat
    if (n["kind"], str(n["fields"].get("status"))) in STALE:  # str: a YAML list is unhashable
        f["status"] = STALE_WEIGHT
    if id in older:
        f["older_version"] = STALE_WEIGHT
    if (current or chat or n["kind"] == "journal") and (d := page_date(id, n["fields"], n["body"])):
        boost, days = (CURRENT_BOOST, CURRENT_DAYS) if current else (RECENT_BOOST, RECENT_DAYS)
        try:
            age = max(0, (date.fromisoformat(_today()) - date.fromisoformat(d)).days)
            f["recency"] = 1 + boost * math.exp(-age / days)
        except ValueError:  # a malformed day (2026-13-45) gets no boost
            pass
    return f


def _plain(index: Index, id: str, seen: dict[str, bool]) -> bool:
    """A page `_factors` gives nothing on its own: no chat, no STALE status, not a journal (its
    recency). Kept in `seen` (`Index.memo`: one entry per page until a page changes), so a broad
    query that weighs thousands of keyword hits reads each page once."""
    if (p := seen.get(id)) is None:
        n = index._notes[id]
        p = seen[id] = (
            n["kind"] != "journal"
            and not _chat_page(index, id, n)
            and (n["kind"], str(n["fields"].get("status"))) not in STALE
        )
    return p


def _weight(
    index: Index,
    id: str,
    chats: bool,
    quiet: dict[str, float] | None,
    current: bool = False,
    older: frozenset[str] = frozenset(),
) -> float:
    """The product of the page's `_factors`; 0 drops it."""
    return math.prod(_factors(index, id, chats, quiet, current, older).values(), start=1.0)


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) or 1.0)


def _filled(body: str) -> str:
    """The body without headings of empty sections: template headings ("## How I write to
    them" on a fresh people page) otherwise match queries they say nothing about."""
    lines, out = body.splitlines(), []
    for i, line in enumerate(lines):
        if h := _HEAD.match(line):
            nxt = next((x for x in lines[i + 1 :] if x.strip()), "")
            sub = _HEAD.match(nxt)
            if not nxt or (sub and len(sub[1]) <= len(h[1])):  # nothing under it
                continue
        out.append(line)
    return "\n".join(out)


_HEAD = re.compile(r"^(#{1,6})\s")


def _text(n: dict) -> str:
    summary = n["fields"].get("summary") or ""
    return f"{n['title']}\n{summary}\n{_filled(n['body'].strip())[:BODY_CHARS]}"


HEADER_CHARS = 150


def _header(title: str, path: list[str], day: str, kind: str) -> str:
    """A deep chunk's first line, `title › heading path · day · kind`, at most HEADER_CHARS
    (the title and path are cut first), so a chunk read alone says where it is from."""
    tail = " · ".join(x for x in (day, kind) if x)
    head = " › ".join([" ".join(title.split()), *path])
    return f"{head[: HEADER_CHARS - len(tail) - 3]} · {tail}" if tail else head[:HEADER_CHARS]


def _heads(body: str, code: bool = False):
    """The heading lines of `body` outside fenced code blocks; with `code`, the heading-like
    lines inside them instead (a "# install deps" comment: no heading, C13)."""
    fences = [m.start() for m in _FENCE.finditer(body)]  # inside one: an odd count before
    return (h for h in _HEAD_LINE.finditer(body) if bisect.bisect(fences, h.start()) % 2 == code)


def _chunks(n: dict) -> list[tuple[int, str]]:
    """(start in the filled body, text) per chunk. Chunk 0 is `_text` (start 0). The rest are
    windows of about CHUNK_CHARS over the body from BODY_CHARS - CHUNK_OVERLAP on, each under
    a `_header` line (the last 2 levels of headings above the window start), overlapping the
    one before by CHUNK_OVERLAP and cut at the best boundary in the window's final
    CHUNK_OVERLAP characters (`_cut`: turn, paragraph, line, sentence, then space)."""
    body = _filled(n["body"].strip())
    out = [(0, _text(n))]
    if len(body) <= BODY_CHARS:
        return out
    day = page_date("", n["fields"], n["body"])
    heads = _heads(body)
    h, stack = next(heads, None), []  # [(level, "## heading")] open above the window start

    def header(s: int) -> str:
        nonlocal h
        while h is not None and h.start() < s:  # one pass: windows only move forward
            stack[:] = [x for x in stack if x[0] < len(h[1])] + [(len(h[1]), h[0].strip())]
            h = next(heads, None)
        path = [t for _, t in stack if t.lstrip("#").strip() != n["title"]]  # not "# Title"
        return _header(n["title"], path[-2:], day, n["kind"])

    s = BODY_CHARS - CHUNK_OVERLAP
    while True:
        end = s + CHUNK_CHARS
        if end >= len(body) - CHUNK_OVERLAP:  # the rest, rather than a short last window
            out.append((s, f"{header(s)}\n{body[s:]}"))
            break
        cut = _cut(body[end - CHUNK_OVERLAP : end])
        if cut > 0:
            end += cut - CHUNK_OVERLAP
        out.append((s, f"{header(s)}\n{body[s:end]}"))
        s = end - CHUNK_OVERLAP
    return out


def _cut(seg: str) -> int:
    """Where in `seg` (a window's last CHUNK_OVERLAP characters) the window ends, by a ladder:
    before the last turn, else at a paragraph break, a line end, after a sentence's end, a
    space, so a word is never split; -1 (a hard cut) only when `seg` has none of them."""
    turns = [m.start() for m in _TURN.finditer(seg)]
    if turns:
        return turns[-1]
    for at in (
        seg.rfind("\n\n"),
        seg.rfind("\n"),
        max((m.end() for m in _SENTENCE.finditer(seg)), default=-1),
        seg.rfind(" "),
    ):
        if at > 0:
            return at
    return -1


_SENTENCE = re.compile(r"[.!?][\"')\]]*(?=\s)")
_HEAD_LINE = re.compile(r"^(#{1,6})[ \t][^\n]*", re.MULTILINE)
_FENCE = re.compile(r"^[ \t]*(?:```|~~~)", re.MULTILINE)
# a turn starts at its `### <time>` line when it has one, else at `**Me:**`
_TURN = re.compile(r"\n(?:### [^\n]*\n)?\*\*Me:\*\*|\n### ")


PASSAGE = 300  # RR-12: characters of a recall hit's best passage


def passage(n: dict, at: int, query: str) -> tuple[int, str]:
    """RR-12: (offset in the page body, at a line start; the best passage, one line of at
    most PASSAGE characters) from the best chunk starting at `at` (an offset in the filled
    body): its first line holding a query word, else its start; else the first line holding
    a query word, else the body's start."""
    body = n["body"]
    words = [t for t in WORD_RE.findall(query.lower()) if len(t) > 2 and t not in STOPWORDS]
    # the matching line, not the chunk's first: a chunk starts up to CHUNK_CHARS before its
    # match, and its first 60 characters may repeat earlier in the page (a log's same line)
    chunk = _chunk_text(n, at).split("\n", 1)[-1] if at else ""  # without the header line
    line = next(
        (
            ln.strip()
            for ln in chunk.splitlines()
            if ln.strip() and any(w in ln.lower() for w in words)
        ),
        "",
    )
    probe = line or (_filled(body.strip())[at : at + 60] if at else "")
    pos = body.find(probe) if probe.strip() else -1
    if pos < 0:
        low = body.lower()
        found = [i for t in words if (i := low.find(t)) >= 0]
        pos = min(found) if found else len(body) - len(body.lstrip())
    pos = body.rfind("\n", 0, pos) + 1
    return pos, _one_line(body[pos : pos + 2 * PASSAGE], PASSAGE)


def _chunk_text(n: dict, at: int) -> str:
    """The text of the chunk starting at `at`, as embedded; chunk 0 when there is none."""
    return next((t for s, t in _chunks(n) if s == at), _text(n)) if at else _text(n)


def _pages(index: Index) -> dict[str, tuple]:
    """Page id -> its manifest (relpath, mtime_ns, size), kept while no page changes (callers
    must not change it)."""
    return index.memo(
        "pages",
        lambda: {
            id: (index._rel(p), *index._stats[p])  # not relative_to: most of a warm query
            for p, id in callgate.paced(index._ids.items())
            if id in index._notes
        },
    )


# The cache: page id -> (manifest (path, mtime_ns, size), full (every chunk built), chunk
# starts int32 (k,), unit vectors (k, dim)); chunk 0 is always the first row. In memory the
# vectors are views of the mapped float16 file (`vecmap`), or of one float32 matrix
# (`vecstore.stack`) when there is none; on disk, the rows of CACHE.


def _want(dim: int, model: str = MODEL) -> dict:
    return {"model": model, "text": TEXT_VERSION, "chunk": CHUNKING, "dim": dim}


def _mem_key(root: Path, model: str):
    """`_MEM`'s key of `root`'s store of `model` (the fast one's is the root alone, as before)."""
    return root if model == MODEL else (root, model)


def _npz_read(root: Path) -> dict:
    """The .npz cache from before the store, or {} when it is missing, unreadable or built
    with other settings."""
    try:
        with np.load(root / NPZ, allow_pickle=False) as z:
            meta = json.loads(z["meta"].item())
            if [meta.get("model"), meta.get("text"), meta.get("chunk")] == [
                MODEL,
                TEXT_VERSION,
                CHUNKING,
            ]:
                ids, full, page = [str(i) for i in z["ids"]], z["full"], z["page"]
                start, vecs = z["start"], z["vecs"].astype(np.float32)
                cut = np.searchsorted(page, np.arange(len(ids) + 1))
                return {
                    i: (
                        tuple(meta["pages"][i]),
                        bool(full[k]),
                        start[cut[k] : cut[k + 1]],
                        vecs[cut[k] : cut[k + 1]],
                    )
                    for k, i in enumerate(ids)
                }
    except (OSError, ValueError, KeyError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("the old vector cache is unreadable: %s", e)
    return {}


def _connect(root: Path, dim: int, write: bool = True, vault=None, model: str = MODEL):
    """The store of `model`, its settings checked (other ones empty it; a damaged one is moved
    aside through `vault` and made again) and, the fast one's, the .npz read into it once (never
    written again: `prune` deletes it). With `write` False (a dry run) nothing is made, moved or
    changed: None when there is no store or it holds other settings."""
    p = root / store_rel(CACHE, model)
    if not write:
        if not p.is_file():
            return None
        con = vecstore.connect(p, create=False)
        if vecstore.get_meta(con, "settings") != _want(dim, model):
            con.close()
            return None
        return con
    con = vecstore.connect(p, vault=vault)
    try:
        vecstore.prepare(con, _want(dim, model))
        # idempotent: a rerun upserts the same rows; the .npz was made by the fast model
        if model == MODEL and not vecstore.get_meta(con, "migrated"):
            vecstore.put(
                con,
                {
                    i: (json.dumps(list(e[0])), e[1], e[2], e[3])
                    for i, e in _npz_read(root).items()
                    if e[3].shape[1] == dim
                },
            )
            with vecstore.tx(con):
                vecstore.set_meta(con, "migrated", True)
    except BaseException:
        con.close()
        raise
    return con


def _code_heads_once(con, index: Index) -> None:
    """Once per store: delete the rows of pages with a "# line" in a fenced code block, whose
    chunk headers C13 changed (the manifest key would keep their old vectors until an edit);
    the refresh re-embeds just those. The "c13" meta flag makes it run once; the deletes bump
    the store's stamp, so every process's `_sync` drops the rows from memory too."""
    if vecstore.get_meta(con, "c13"):
        return
    vecstore.delete(
        con,
        [
            i
            for i in vecstore.manifests(con)
            if i in index._notes
            and next(_heads(_filled(index._notes[i]["body"].strip()), code=True), None)
        ],
    )
    with vecstore.tx(con):
        vecstore.set_meta(con, "c13", True)


def _sync(con, dim: int, st0, cache: dict) -> tuple[tuple, bool]:
    return vecstore.sync(con, dim, st0, cache, lambda m: tuple(json.loads(m)))


def _save(con, cache: dict, changed: set, gone) -> None:
    """Upsert the `changed` pages and delete the `gone` ones; a disposable cache, so a failure
    is a warning (a later call embeds what is missing)."""
    try:
        vecstore.delete(con, [i for i in gone if i not in cache])  # a changed page: upserted
        # id order, not the set's (PYTHONHASHSEED): rows land in the mapped file in this order,
        # and a BLAS cosine moves a float32 bit with its row's place
        vecstore.put(
            con,
            {
                i: (json.dumps(list(cache[i][0])), *cache[i][1:])
                for i in sorted(changed)
                if i in cache
            },
        )
    except sqlite3.Error as e:
        log.warning("vector cache not saved: %s", e)


def _read(root: Path, model: str = MODEL) -> dict:
    """Every stored row of `model`'s store: {id: (manifest, full, starts, float32 vectors)}; {}
    without a store."""
    p = root / store_rel(CACHE, model)
    if not p.is_file():
        return {}
    with closing(vecstore.connect(p, create=False)) as con:
        dim = (vecstore.get_meta(con, "settings") or {}).get("dim")
        return (
            {
                i: (tuple(json.loads(m)), full, s, v.astype(np.float32))
                for i, m, full, s, v in vecstore.rows(con, dim)
            }
            if dim
            else {}
        )


def stamp(root: Path, model: str | None = None) -> tuple | None:
    """The change stamp of the store of `model` (None: the one search uses, `active_model`),
    None when there is none or it is unreadable (the brain map's cache key)."""
    p = root / store_rel(CACHE, model or active_model(root))
    if not p.is_file():
        return None
    try:
        with closing(vecstore.connect(p, create=False)) as con:
            return vecstore.stamp(con)
    except sqlite3.Error:
        return None


def heads(root: Path, model: str | None = None) -> tuple[list[str], np.ndarray]:
    """(ids, float32 chunk-0 vectors) of every page in the store of `model` (None: the one
    search uses), read now (the brain map's input: one row per page, not the whole matrix).
    FileNotFoundError without a store."""
    if not seams.allowed(root, "read"):
        return [], np.zeros((0, 0), np.float32)
    p = root / store_rel(CACHE, model or active_model(root))
    if not p.is_file():
        raise FileNotFoundError(p)
    with closing(vecstore.connect(p, create=False)) as con:
        dim = (vecstore.get_meta(con, "settings") or {}).get("dim")
        return vecstore.heads(con, dim) if dim else ([], np.zeros((0, 0), np.float32))


def stores(root: Path, rel: str = CACHE) -> list[Path]:
    """The stores `rel` of every preset's model that exist under `root`."""
    return [p for s in PRESETS.values() if (p := root / store_rel(rel, s["model"])).is_file()]


def prune(vault) -> int:
    """Delete the rows of pages that went or changed from every model's store, with no model
    needed (a forget or a settings change must not leave a page's vectors behind; a changed
    page is embedded again later). The old .npz is deleted when it holds such a row: the store
    read it in, so it only kept forgotten pages (G-5-5). Rows deleted from the stores."""
    from keepfold.catalog import Catalog

    root = vault.root
    have = stores(root)
    if not (have or (root / NPZ).is_file()):
        return 0
    pages = _pages(Index(vault, Catalog.load(vault)))
    n = 0
    for p in have:
        with closing(vecstore.connect(p, vault=vault)) as con:
            n += vecstore.delete(
                con,
                [
                    i
                    for i, m in vecstore.manifests(con).items()
                    if pages.get(i) != tuple(json.loads(m))
                ],
            )
    if any(pages.get(i) != e[0] for i, e in _npz_read(root).items()):
        vault.remove(root / NPZ)
    return n


def _embed(embed, texts: list[str]) -> np.ndarray:
    return _rows_unit(np.asarray(embed(texts), dtype=np.float32))


def _rows_unit(v: np.ndarray) -> np.ndarray:
    return v / np.where((n := np.linalg.norm(v, axis=1, keepdims=True)) > 0, n, 1.0)


_QUERIES: OrderedDict = OrderedDict()  # (embed, text) -> its float32 vector, as embed made it
_QUERIES_LOCK = threading.Lock()


def query_vector(embed, text: str) -> np.ndarray:
    """`embed([text])[0]` as float32, read-only, from a small LRU (QUERY_LRU) keyed by the embed
    (one per model) and the exact text, so a call's recall, visits search and topic hub embed a
    prompt once."""
    key = (embed, text)
    with _QUERIES_LOCK:
        if (v := _QUERIES.get(key)) is not None:
            _QUERIES.move_to_end(key)
            return v
    v = np.asarray(embed([text])[0], dtype=np.float32)
    v.flags.writeable = False  # shared by every caller
    with _QUERIES_LOCK:
        _QUERIES[key] = v
        while len(_QUERIES) > QUERY_LRU:
            _QUERIES.popitem(last=False)
    return v


def embed_all(
    embed, texts: list[str], batch: int = BATCH, say=None, what: str = "texts"
) -> np.ndarray:
    """`_embed` of many texts in batches, shortest first so a batch pads little (the vectors
    are the same; 1.4x faster on titles), returned in input order. `say` gets a counts-only
    line every PROGRESS_S seconds."""
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    parts, last = [], time.monotonic()
    for s in range(0, len(order), batch):
        parts.append(_embed(embed, [texts[i] for i in order[s : s + batch]]))
        if say and time.monotonic() - last >= PROGRESS_S:
            say(f"embedded {s + len(parts[-1])} of {len(texts)} {what}")
            last = time.monotonic()
    if not parts:
        return np.zeros((0, 1), np.float32)
    got = np.concatenate(parts)
    out = np.empty_like(got)
    out[order] = got
    return out


def vectors(
    index: Index,
    embed,
    dim: int,
    budget: float | None = None,
    save_every: float | None = None,
    progress=None,
    heads: float | None = None,
    only: set[str] | None = None,
    save: bool = True,
    newest: bool = False,
    keep: bool = True,
    out: dict | None = None,
):
    """Bring the vault's cache of `embed`'s model (`model_of`: its own store) up to date and
    return (page ids, row -> page index, row chunk start, unit row vectors), rows grouped by
    page.

    Chunk 0 of new and changed pages gets at most `heads` seconds per call (None: all of
    them); a page without it is left out of the rows until a later call or `keepfold model
    build` embeds it. Gone pages are dropped. The other chunks get at most `budget` seconds
    per call (None: no limit, for `keepfold model build`); until all of a page's chunks are
    built it scores by those it has.
    With `save_every` (seconds) the build saves as it goes, so an interrupted one resumes;
    `progress(done, total)` counts the chunks built in this call. With `only` (page ids) the
    missing chunk 0 of no other page is embedded in this call (the browse import needs the hub
    members only; recall and `keepfold model build` embed the rest). With `save=False` (a dry
    run) nothing is written and the in-memory cache is left as it was. With `newest` (`build`)
    chunk 0 goes newest page first (`_newest`) and, with `save_every`, is saved as it goes too.
    With `keep` False (`fill_later`'s thread) the process's copy (`_MEM`) is only read, never
    replaced, and None is returned. `out` (a dict) gets `missing`: whether a page still lacks
    a chunk.

    The store is read lazily: the whole of it on a process's first call, then only the rows
    other processes saved since (its change stamp); a save writes the changed pages only."""
    root = index.vault.root
    if not seams.allowed(root, "read"):  # nor a save: with no pages every stored row looks gone
        return vecstore.stack({}, dim)
    model = model_of(embed, dim)
    k = _mem_key(root, model)
    # A pass that found nothing missing, with this Index unchanged (`Index.gen`) and no process
    # having saved since (the stamp), would walk every page again to change nothing.
    mem = _MEM.get(k)
    if (
        save
        and keep
        and progress is None
        and (d := _DONE.get(k)) is not None
        and mem is not None
        and d[0]() is index
        and d[1] == index.gen
        and d[2]() is mem[2][3]
        and stamp(root, model) == mem[0]
    ):
        if out is not None:
            out["missing"] = False
        return mem[2]
    pages = _pages(index)
    st, cache, stack = _MEM.get(k, (None, {}, None))
    cache = dict(cache)
    con = None
    try:
        con = _connect(root, dim, save, index.vault, model)
        if save and con is not None:
            _code_heads_once(con, index)
        if con is None:  # a dry run with no usable store: nothing cached
            st, cache, stack = None, {}, None
        else:
            st, moved = _sync(con, dim, st, cache)
            stack = None if moved else stack
    except (sqlite3.Error, OSError) as e:  # a disposable cache: embed what this call can
        log.warning("vector cache not read: %s", e)
        if con is not None:
            con.close()
        con = None
        if save and quarantine.torn(e):  # damaged past the first open: the next call starts over
            vecstore.heal(root / store_rel(CACHE, model), e, index.vault)
    try:
        return _vectors(
            index,
            embed,
            dim,
            pages,
            st,
            cache,
            stack,
            con,
            budget,
            save_every,
            progress,
            heads,
            only,
            save,
            newest,
            _mem_key(root, model) if keep else None,
            out,
        )
    finally:
        if con is not None:
            con.close()


def _newest(index: Index, pages: dict, i: str) -> tuple[str, int]:
    """A page's place in a newest-first build: its day (`page_date`), else its file's, then its
    file's time."""
    n, mtime = index._notes[i], pages[i][1]
    day = (
        page_date(i, n["fields"], n["body"])
        or datetime.fromtimestamp(mtime / 1e9, UTC).date().isoformat()
    )
    return day, mtime


def _vectors(
    index: Index,
    embed,
    dim: int,
    pages: dict,
    st,
    cache: dict,
    stack,
    con,
    budget,
    save_every,
    progress,
    heads,
    only,
    save: bool,
    newest: bool,
    key,
    out=None,
):
    save = save and con is not None
    gone = [i for i, e in callgate.paced(cache.items()) if pages.get(i) != e[0]]  # went, changed
    for i in gone:  # or private now
        del cache[i]
    dirty, changed = bool(gone), set()
    todo = [i for i in callgate.paced(pages) if i not in cache and (only is None or i in only)]
    if newest:  # the keys first, a rest for a running tool call every few pages (R71 B8)
        order = {i: _newest(index, pages, i) for i in callgate.paced(todo, 4)}
        todo.sort(key=order.__getitem__, reverse=True)
    t0 = last = time.monotonic()
    step = BATCH if heads is None else TAIL_BATCH
    for s in range(0, len(todo), step):
        if heads is not None and time.monotonic() - t0 >= heads:
            break
        callgate.yield_now()  # the fill thread only: rests while a tool call runs
        batch = todo[s : s + step]
        vecs = _embed(embed, [_text(index._notes[i]) for i in batch])  # outside a transaction
        for i, v in zip(batch, vecs, strict=True):
            cache[i] = (pages[i], False, np.zeros(1, np.int32), v[None])
        changed.update(batch)
        dirty = True
        if newest and save and save_every is not None and time.monotonic() - last >= save_every:
            _save(con, cache, changed, gone)  # one short transaction: a stop resumes from here
            changed, gone = set(), []
            last = time.monotonic()
    pending = [i for i in callgate.paced(pages) if i in cache and not cache[i][1]]
    work = {}
    if progress:  # counted up front only for the CLI build
        lazy, total = index.lazy_bodies, -sum(len(cache[i][2]) for i in pending)
        for i in pending:
            chunks = _chunks(index._notes[i])
            total += len(chunks)
            if not lazy:  # lazy bodies: chunked again below, not all kept
                work[i] = chunks
    t0 = last = time.monotonic()
    done, step = 0, (BATCH if budget is None else TAIL_BATCH)
    for i in callgate.paced(pending, 8):
        meta, _, have, vecs = cache[i]
        built = set(have.tolist())
        rest = [c for c in work.pop(i, None) or _chunks(index._notes[i]) if c[0] not in built]
        if not rest:  # short page: chunk 0 is all of it
            cache[i], dirty = (meta, True, have, vecs), True
            changed.add(i)
        while rest and (budget is None or time.monotonic() - t0 < budget):
            callgate.yield_now()
            part, rest = rest[:step], rest[step:]
            have = np.concatenate([have, np.array([s for s, _ in part], np.int32)])
            vecs = np.concatenate([vecs, _embed(embed, [t for _, t in part])])
            cache[i], dirty, done = (meta, not rest, have, vecs), True, done + len(part)
            changed.add(i)
            if progress:
                progress(done, total)
            if save and save_every is not None and time.monotonic() - last >= save_every:
                _save(con, cache, changed, gone)
                changed, gone = set(), []
                last = time.monotonic()
        if budget is not None and time.monotonic() - t0 >= budget:
            break
    if save and (changed or gone):
        _save(con, cache, changed, gone)
    if save and dirty:  # read back what this call and any other process saved since
        try:
            st = _sync(con, dim, st, cache)[0]
        except sqlite3.Error as e:
            log.warning("vector cache not read back: %s", e)
        for i in [i for i, e in cache.items() if pages.get(i) != e[0]]:
            del cache[i]  # another process's newer page: in the store, not in this index yet
    missing = any(i not in cache for i in todo) or any(
        i in cache and not cache[i][1] for i in pending
    )
    if out is not None:
        out["missing"] = missing
    if key is None:  # fill_later's thread: the searches' copy stays theirs
        return None
    if dirty or stack is None:
        stack = _stack(index.vault.root, model_of(embed, dim), dim, cache, save and con)
    if save:
        _MEM[key] = (st, cache, stack)
        if only is None and not missing and progress is None:
            _DONE[key] = (weakref.ref(index), index.gen, weakref.ref(stack[3]))
    return stack


def _stack(root: Path, model: str, dim: int, cache: dict, con) -> tuple:
    """`vecstore.stack(cache, dim)`, with the rows in the mapped float16 file (`vecmap`) when
    the store is saved and the file holds the cache's pages as they are: no float32 copy per
    process. A dry run (nothing saved, `con` falsy), a file that does not match, or
    KEEPFOLD_VECMAP=0 (an escape hatch: a store on a network drive, a bench comparison) keeps
    the float32 stack."""
    if con and os.environ.get("KEEPFOLD_VECMAP") != "0":
        try:
            mx = vecmap.Matrix.open(root / store_rel(CACHE, model), dim)
            mx.sync()
            if (got := mx.stack(cache)) is not None:
                return got
        except (sqlite3.Error, OSError, ValueError) as e:  # a disposable cache
            log.warning("vector file not used: %s", type(e).__name__)
    return vecstore.stack(cache, dim)


def release(root: Path | None = None) -> None:
    """Drop this process's copy of `root`'s vectors (None: every vault's), so the mapped
    float16 files (`vecmap`) close: Windows cannot delete or move a vault folder while one is
    mapped. The next search reads the store again."""
    global _ROWS
    _ROWS = (None, {})
    for d in (_MEM, _FAST, _DONE):
        for k in [k for k in d if root is None or (k[0] if isinstance(k, tuple) else k) == root]:
            del d[k]
    if (t := sys.modules.get("keepfold.topics")) is not None:
        t._PRIMED = (None, None, None)  # the hub prompt's copy of the last stack
    gc.collect()


# _MEM key -> (weakref to the Index, its gen, weakref to the stack's rows) of the last full pass
# that found nothing missing (`vectors`) and of the last search (`search_vectors`); weak, so a
# cleared _MEM lets the mapped file go
_DONE: dict = {}
_FAST: dict = {}
_FILLS: dict = {}  # _MEM key -> its fill_later thread
_FILL_LOCK = threading.Lock()


def search_vectors(index: Index, embed, dim: int, save: bool = True):
    """`vectors` for a search (find, recall, prime, Chat): the rows stored now. With FILL_LATER
    nothing is embedded in the call: a page without vectors is still found by its keywords, and
    `fill_later` embeds what is missing. The same Index with no page changed (`Index.gen`) and
    an unchanged store (its stamp) gets the last stack as it is, with no walk over the pages."""
    root, model = index.vault.root, model_of(embed, dim)
    if not seams.allowed(root, "read"):  # before _MEM, which holds the last search's stack
        return vecstore.stack({}, dim)
    key, gen = _mem_key(root, model), index.gen
    f, mem = _FAST.get(key), _MEM.get(key)
    # mem must be the very one this index's last search left (another Index may hold other pages)
    if (
        save
        and f is not None
        and mem is not None
        and f[0]() is index
        and f[1] == gen
        and f[2]() is mem[2][3]
        and stamp(root, model) == mem[0]
    ):
        return mem[2]
    out: dict = {}
    if FILL_LATER:
        stack = vectors(index, embed, dim, 0.0, heads=0.0, save=save, out=out)
    else:
        stack = vectors(index, embed, dim, RECALL_BUDGET, heads=HEAD_BUDGET, save=save, out=out)
    if save and out.get("missing") and FILL_LATER:
        fill_later(index, embed, dim)
    if save and (mem := _MEM.get(key)) is not None and (FILL_LATER or not out.get("missing")):
        _FAST[key] = (weakref.ref(index), gen, weakref.ref(mem[2][3]))
    return stack


def fill_later(index: Index, embed, dim: int) -> threading.Thread | None:
    """Embed the pages' missing chunks on a thread, as background work (`background()`: half
    the cores, below-normal priority): chunk 0 newest page first, then the rest, saved every
    FILL_SAVE_S, so the next search scores them. One thread per store at a time (None when one
    runs). It works on a copy of the index's page tables: the caller's refresh may change the
    index meanwhile."""
    key = _mem_key(index.vault.root, model_of(embed, dim))
    snap = copy.copy(index)
    snap._notes, snap._ids, snap._stats = dict(index._notes), dict(index._ids), dict(index._stats)
    snap._memo = {}
    with _FILL_LOCK:
        if (t := _FILLS.get(key)) is not None and t.is_alive():
            return None
        t = _FILLS[key] = threading.Thread(
            target=_fill, args=(snap, embed, dim), daemon=True, name="keepfold-vector-fill"
        )
        t.start()
    return t


def _fill(index: Index, embed, dim: int) -> None:
    try:
        with background(), callgate.background():  # R71 B8: rests while a tool call runs
            vectors(index, embed, dim, save_every=FILL_SAVE_S, newest=True, keep=False)
    except Exception as e:  # noqa: BLE001  (the next search starts it again; the type only)
        log.warning("background embedding stopped: %s", type(e).__name__)


# ---- building a preset's stores while search uses another (SEARCH4c) --------------------------

BUILD_SAVE_S = 0.0  # seconds between saves of the notes' first chunks: every batch


def build(vault, preset: str | None = None, say=None) -> dict:
    """Build `preset`'s stores (default: the chosen one) as background work (`background()`:
    half the cores, below-normal priority, never a download): the notes' chunk 0 newest first,
    a short transaction per batch (`vectors(newest=True)`: search keeps reading the store it
    uses, and a stopped build goes on from the saved rows), then the private browse vectors
    and the visit items; then the notes' store is marked complete, so `active()` serves it
    from its next call, and the notes' other chunks follow (as `keepfold model build`).
    VaultError not_set_up when the model is not downloaded. Counts only: {preset, pages,
    complete, chunks}."""
    from keepfold.browse import items
    from keepfold.browse import vectors as browse_vectors
    from keepfold.catalog import Catalog

    p = preset or chosen()
    say = say or (lambda s: None)
    with background():
        embed = embedder_for(p)
        if embed is None:
            raise VaultError("not_set_up", NOT_SET_UP)
        dim = _embed(embed, ["keepfold"]).shape[1]
        idx = Index(vault, Catalog.load(vault))
        say(f"{p}: the notes' first chunks, newest first")
        ids = vectors(idx, embed, dim, budget=0.0, save_every=BUILD_SAVE_S, newest=True)[0]
        browse_vectors.update(vault, say, embed=embed)
        items.update_vectors(vault, say, embed=embed)
        done = len(ids) >= len(_pages(idx))
        if done:
            with closing(_connect(vault.root, dim, vault=vault, model=model_of(embed, dim))) as con:
                with vecstore.tx(con):
                    vecstore.set_meta(con, "complete", True)
            say(f"{p}: complete; search uses it from now on")
        say(f"{p}: the notes' other chunks")
        rows = vectors(idx, embed, dim, save_every=60.0)[1]
    return {"preset": p, "pages": len(ids), "complete": done, "chunks": len(rows)}


def progress(vault, preset: str) -> dict:
    """How far `preset`'s stores for `vault` are built, read only: {pages: (with chunk 0,
    notes), browse: (stored, browse pages), items: (stored, visit items), complete}."""
    from keepfold.browse import items
    from keepfold.browse import vectors as browse_vectors
    from keepfold.catalog import Catalog

    model, root = PRESETS[preset]["model"], vault.root

    def stored(rel: str) -> dict:
        p = root / store_rel(rel, model)
        if not p.is_file():
            return {}
        with closing(vecstore.connect(p, create=False)) as con:
            ok = (vecstore.get_meta(con, "settings") or {}).get("model") == model
            return vecstore.manifests(con) if ok else {}

    pages = _pages(Index(vault, Catalog.load(vault)))
    have = stored(CACHE)
    top = root / "browse"
    return {
        "pages": (sum(pages.get(i) == tuple(json.loads(m)) for i, m in have.items()), len(pages)),
        "browse": (
            len(stored(browse_vectors.CACHE)),
            sum(1 for _ in top.rglob("*.md")) if top.is_dir() else 0,
        ),
        "items": (len(stored(items.CACHE)), len(items._texts(vault))),
        "complete": complete(preset, root),
    }


def best_chunks(
    page: np.ndarray, start: np.ndarray, sims: np.ndarray, n: int
) -> tuple[np.ndarray, np.ndarray]:
    """Per page (rows grouped by page; every page has chunk 0): the best chunk's cosine and
    its start offset."""
    if not n:
        return np.zeros(0, np.float32), np.zeros(0, np.int32)
    best = np.maximum.reduceat(sims, np.searchsorted(page, np.arange(n)))
    rows = np.flatnonzero(sims == best[page])
    _, first = np.unique(page[rows], return_index=True)
    return best, start[rows[first]]


# Chinese question words and sentence-final particles (Simplified and Traditional), glued to
# the content in a Han run; idea from textfold. Longest first; a particle only at the run's
# end, so 吗啡 (morphine) and 呢子 (woollen cloth) stay whole.
ZH_QUESTION = re.compile(
    "为什么|為什麼|为何|為何|怎么样|怎麼樣|怎么|怎麼|怎样|怎樣|如何|什么|什麼|"
    "哪里|哪裡|哪儿|哪兒|哪个|哪個|哪些|多少|(?:吗|嗎|呢)$"
)
# the zh twin of ROMAN_FRAME: the "can you tell me / I want to know" frame of a Chinese question,
# left out of the content words of origin's paste overlap (never of search ranking)
ZH_FRAME = re.compile("你能告诉我|你可以告诉我|能告诉我|请告诉我|告诉我|我想知道|请问|你知道")
# function words a Chinese question glues into its bigrams (我现 在住 分别): cut in weak_word only
ZH_FUNC = re.compile("现在|分别|是不是")
ZH_FUNC_CH = frozenset("的和是在我你了吗呢们与及")


def _words(query: str) -> list[str]:
    """The query's words without stopwords and, unless nothing else is left, QUESTION_WORDS
    (and the Chinese question words inside a Han word, ZH_QUESTION)."""
    words = [
        t
        for t in WORD_RE.findall(normalize_for_search((query or "").lower()))
        if t not in STOPWORDS
    ]
    kept = [t for t in words if t not in QUESTION_WORDS]
    kept = [s for t in kept if (s := ZH_QUESTION.sub("", t) if HAN_RE.search(t) else t)]
    return kept or words


def _quoted(words) -> list[str]:
    """Distinct FTS terms; short words match exactly: a prefix like "i"* would hit most of
    the vault."""
    return list(
        dict.fromkeys(
            x
            for t in words
            for x in (
                han_terms(t) if HAN_RE.search(t) else [f'"{t}"' + ("*" if len(t) > 3 else "")]
            )
        )
    )


def _terms(query: str) -> list[str]:
    return _quoted(_words(query))


def _phon_terms(index: Index, query: str) -> list[tuple[str, str]]:
    """The phonetic arm's terms: per skeleton of `_words`, its `phon` match and its `phw`
    match ("" for none). A word in script searches every phon column, and phw (the other Latin
    words' skeletons) exactly; a Latin word the Devanagari and Malayalam words'
    (index.PHON_SCRIPT), and the Latin names' and phw exactly only when the keyword arm finds
    no page for it ("biriyani" meets "biryani"), so English never counts twice. A skeleton
    under VARIANT_MIN letters never meets Latin words. shortcut: so with "biryani" and
    "biriyani" both in a vault, each finds only its own spelling by sound (the other by
    meaning); matching per page (phw rowid NOT IN the word's fts match) would, at the cost of
    English sound-alikes (card and cart, sleep and slip)."""
    out = []
    for w in _words(query):
        script = translit.INDIC.search(w)
        for s in WORD_RE.findall(translit.skeleton(w)):
            if HAN_RE.search(s):  # Han has no sound skeleton: the han columns cover it
                continue
            t = f"{'{names body latin}' if script else PHON_SCRIPT} : {_quoted([s])[0]}"
            variant = len(s) >= translit.VARIANT_MIN and (
                script or not index.fts_any(" OR ".join(_quoted([w])))
            )
            out.append(
                (
                    f'({t} OR latin : "{s}")' if variant and not script else f"({t})",
                    f'"{s}"' if variant else "",
                )
            )
    return list(dict.fromkeys(out))


def _cover(index: Index, query: str, phon: bool = False) -> dict[str, float]:
    """Page id -> share of the query's terms it matches (pages matching none are absent);
    `phon`: of its phonetic terms, in the phonetic arm."""

    def ids(table: str, match: str) -> set[str]:
        if not match:
            return set()
        if table == "phw":
            return set(index.phw_match(match))
        if table == "fts":
            return set(index.fts_ids(match))
        return {i for i, _ in index.phon_match(match)}

    hits = (
        [ids("phon", p) | ids("phw", w) for p, w in _phon_terms(index, query)]
        if phon
        else [ids("fts", t) for t in _terms(query)]
    )
    n: dict[str, int] = {}
    for h in hits:
        for i in h:
            n[i] = n.get(i, 0) + 1
    return {i: c / len(hits) for i, c in n.items()}


WEAK_COVER = 0.45  # the share of the query's IDF weight a top hit needs to not be weak
# what a request asks an AI app to do, not what it is about: "review my SQL query" is about SQL
# (keepfold_prime gets requests; loop_eval's Related lost a page to "review", 2 Dec)
INSTRUCTION_WORDS = frozenset(
    (
        "write",
        "make",
        "help",
        "explain",
        "review",
        "recommend",
        "suggest",
        "plan",
        "create",
        "build",
        "draft",
        "check",
        "debug",
        "find",
        "list",
        "summarise",
        "summarize",
        "compare",
        "convert",
        "translate",
        "generate",
        "prepare",
        "improve",
        "update",
        "quiz",
        "teach",
        "solve",
        "revise",
        "practise",
        "practice",
        "study",
        "learn",
        "please",
        "need",
        "want",
        "give",
        "tell",
        "show",
        "using",
        "setup",
    )
) | frozenset(
    normalize_for_search(w)
    for w in (
        # the same request verbs in Hindi and Malayalam, in their common forms (search, find, tell,
        # explain, show, write, make, remember), from the grammar
        "खोज खोजो खोजें खोजना खोजने खोजिए ढूंढ ढूंढो ढूंढें ढूंढना ढूंढने ढूंढिए ढूँढो बताओ बताएं "
        "बताइए बताना समझाओ समझाइए समझाना दिखाओ दिखाइए लिखो लिखिए बनाओ बनाइए याद "
        "കണ്ടെത്തുക കണ്ടെത്തൂ കണ്ടെത്തുന്ന കണ്ടെത്തി തിരയുക തിരയൂ പറയൂ പറയുക പറഞ്ഞു തരൂ "
        "കാണിക്കൂ കാണിക്കുക വിശദീകരിക്കുക വിശദീകരിക്കൂ എഴുതൂ എഴുതുക ഓർമ്മ"
    ).split()
)
# the chat around a request: greetings, politeness, request framing, connectives, time adverbs.
# Chosen by category before measuring (G1b, 2 Dec): a lead-in such as "sorry to bother you
# again, ..." flagged 16 of 147 answerable bench questions weak on "sorry"; without these, 0
CHAT_WORDS = frozenset(
    """hey hello thanks thank sorry kindly okay quick quickly short brief
briefly simple simply question questions asking ask asked wondering curious bother again also
just really because since though although while before after during until unless whether today
tomorrow yesterday tonight now later soon already still yet morning evening night week""".split()
)


# The same frame romanised, for weak_word only (the ranking keeps these words: "kya", "mein"
# went nowhere or down there, see QUESTION_WORDS): a Hinglish or Manglish question's question
# words, pronouns, postpositions, helper verbs and request verbs, chosen from the grammar. A page
# holds almost none of them, so each counted as a missing word of top IDF weight, and a question
# whose content words the top page holds still read as weak ("mera commute ka shuttle pass kaun
# sa hai"). weak_word drops one that no page holds; one a page holds counts as any word. `nu`,
# `ine`, `yude`... are the case suffixes of "dinner-nu", "doctor-ine" (WORD_RE splits at the
# hyphen).
ROMAN_FRAME = frozenset(
    """
kya kaun kaunsa kaunsi kaunse kis kisne kisko kisi kahan kab kaise kyun kyon kitna kitni kitne
jahan wahan yahan jab tab us un unke unka uski uska iska iske isliye is ye woh wo unhe unko sa
si ne ko ka ki ke mein me par pe se hai hain tha thi hoga hogi honge ho hoon hun aur ya bhi toh
ab mera meri mere mujhe main hum humne aap tum apna apni apne baare liye
kar karo karna karne kijiye bata batao bataiye batana bana banao banau banaiye
sakte sakta sakti sakein
entha enthanu enthu enthokke entokke ethu ethokke ethanu evide evideya eppozha eppozhaanu eppol
eppozhekku engane aaru aano aanu aanennu undu undo illa illaa oru ee aa ente enikku enne njan
njaan ninte nee ningal ivayokke athu ithu ippo ippol ennu ennaal
parayamo parayoo parayu tharamo tharoo cheyyamo cheyyoo cheyyaan
nu inu ine ode yude ude ile yil ilaanu
""".split()
)


def _units(word: str) -> list[str]:
    """`word` as weak_word weighs it: a word with Han as its Latin bits and its Han runs'
    bigrams, the terms the index matches (`han_terms`). Whole, an unspaced Chinese question is
    one word, and some page always holds one of its bigrams, so it could never be missing."""
    if not HAN_RE.search(word):
        return [word]
    return [
        u
        for i, p in enumerate(re.split(f"({HAN_RE.pattern})", word))
        if p
        for u in (han_bigrams(han_fold(p)) if i % 2 else [p])
    ]


def _capitalised(query: str) -> set[str]:
    """The query's words written with a capital (Amazon, KPMG, GraphQL), lowercased as `_words`
    has them: names, which a page about the same thing would hold, by letters or sound."""
    return {
        t.lower()
        for t in WORD_RE.findall(HAN_RE.sub(" ", normalize_for_search(query)))
        if t[0].isupper()
    }


# A Malayalam question word glued to its suffix (എന്താണെന്ന്, എവിടെയാണ്) or to the request
# ending ാമോ ("could you say"), and the list word എന്നിവ: frame, as the bare forms are. ആര (who)
# is left out: it starts ആരോഗ്യം (health).
ML_QUESTION = re.compile("^(?:എന്ത|എവിട|എപ്പോ|എത്ര|ഏത)|ാമോ$")
ML_LIST = frozenset((normalize_for_search("എന്നിവ"),))
# first-person possessives: the word after one is what the question is about (R1)
POSS = frozenset(normalize_for_search(w) for w in "my mera meri mere ente मेरा मेरी मेरे എന്റെ".split())
POSS_MAXW = 5  # fitted on MemLife dev: 95 of the 96 S5 questions have at most 5 content words


# Two kin words side by side name a pair of relatives, not either one ("mom and dad", "माँ-पापा",
# "mummy-papa"): a chat line about the parents holds "mom" and says nothing about her (S5 q028:
# 10 of 96 S5 misses, "meri mummy ka naam" read as answered). Each tuple is one pair's two sides.
_KIN_PAIRS = tuple(
    (
        frozenset(normalize_for_search(w) for w in a.split()),
        frozenset(normalize_for_search(w) for w in b.split()),
    )
    for a, b in (
        (
            "mom mum mummy mommy mama mother maa mataji माँ मां मॉम मम्मी मा माता माताजी अम्मा",
            "dad daddy papa pappa father baap pitaji पापा पिता पिताजी बाप बापू अब्बा",
        ),
        ("brother bro bhai bhaiya भाई भैया भइया", "sister sis behen behan didi बहन बहिन दीदी"),
        ("grandmother grandma dadi nani दादी नानी", "grandfather grandpa dada nana दादा नाना"),
    )
)
_KIN_WORDS = frozenset().union(*(a | b for a, b in _KIN_PAIRS))
_KIN_JOIN = frozenset(normalize_for_search(w) for w in "and aur n और व तथा".split())
# the same in Han: a pair glued into one word, and the kin terms that take no 的 after 我
_ZH_PAIR = re.compile(
    "爸爸妈妈|妈妈爸爸|爸爸和妈妈|妈妈和爸爸|爸妈|妈爸|父母|爹妈|爹娘|兄弟姐妹|"
    "哥哥姐姐|姐姐哥哥|兄妹|姐弟|兄弟|姐妹|爷爷奶奶|奶奶爷爷|外公外婆|外婆外公"
)
_ZH_KIN = (
    "妈妈|爸爸|姐姐|哥哥|弟弟|妹妹|爷爷|奶奶|外公|外婆|姥姥|姥爷|叔叔|阿姨|舅舅|姑姑|姨妈|"
    "伯父|伯母|儿子|女儿|老公|老婆|丈夫|妻子|妈|爸|姐|哥|弟|妹"
)
_ZH_KIN_HEAD = re.compile(f"我({_ZH_KIN})(?=的)")


def _outside_pair(index: Index, id: str, w: str) -> bool:
    """Whether page `id` holds the kin word `w` other than as half of a kin pair (_KIN_PAIRS,
    _ZH_PAIR). A page with no pair is as `held` has it. shortcut: a pair split by a line break
    or a longer list ("mom, dad and Sam") still counts as the pair, never as the mother."""
    text = han_fold(normalize_for_search(index._notes[id]["body"].lower()))
    text = re.sub(r"\w+-(?:…|\.\.\.)", " ", text)  # a title cut mid-pair: "mummy-…"
    toks = WORD_RE.findall(text)
    drop = set()
    for i, t in enumerate(toks):
        j = i + 1 + (i + 1 < len(toks) and toks[i + 1] in _KIN_JOIN)
        if j < len(toks) and any(
            (t in a and toks[j] in b) or (t in b and toks[j] in a) for a, b in _KIN_PAIRS
        ):
            drop |= {i, j}
    rest = [
        _ZH_PAIR.sub(" ", t) if HAN_RE.search(t) else t for i, t in enumerate(toks) if i not in drop
    ]
    if HAN_RE.search(w):
        return any(w in t for t in rest)
    # a looser spelling ("mumy") counts at 4+ letters only; a page whose other "माँ" sits in a
    # cut title ("माँ-…", dropped above) shows no token, so it holds nothing
    return any(t == w or (min(len(t), len(w)) >= 4 and _one_edit(t, w)) for t in rest)


def _one_edit(a: str, b: str) -> bool:
    """Whether `a` and `b` differ by at most one letter changed, added or dropped."""
    i = len(os.path.commonprefix([a, b]))
    return a[i + 1 :] == b[i + 1 :] or a[i + 1 :] == b[i:] or a[i:] == b[i + 1 :]


def _frame(w: str) -> bool:
    """A word of the question's grammar, not its topic (see ROMAN_FRAME)."""
    if w in ROMAN_FRAME or w in ML_LIST or ML_QUESTION.search(w):
        return True
    return len(w) == 2 and bool(HAN_RE.fullmatch(w)) and not ZH_FUNC_CH.isdisjoint(w)


def _poss_heads(query: str, words: list[str]) -> tuple[list[str], list[str]]:
    """The content words (of `words`) right after a first-person possessive ("my passport":
    passport), and the 1-2 Han characters after 我的 up to the next 的 ("我的护照到期日": 护照).
    The next token alone is no head: "my four road trips", "my own" have none."""
    toks = WORD_RE.findall(normalize_for_search(query.lower()))
    latin = [
        t
        for a, t in zip(toks, toks[1:], strict=False)
        if a in POSS and t in words and not _frame(t)
    ]
    han = [
        h
        for run in HAN_RE.findall(han_fold(query))
        for j in range(len(run))
        if run.startswith("我的", j) and (h := run[j + 2 :].split("的")[0][:2])
    ]
    han += [m[1] for run in HAN_RE.findall(han_fold(query)) for m in _ZH_KIN_HEAD.finditer(run)]
    return latin, han


def weak_word(index: Index, query: str, hits: list[dict], embed=None) -> str:
    """A query word of 4+ letters (a Han bigram counts as one, `_units`) that no page has, by
    letters or sound, when none of the top 3 `hits` holds WEAK_COVER of the query's IDF weight
    or a query word in its title (a Han title: 3 characters of the query in a row) ("" otherwise).
    A name in no page (`_capitalised`) ends the title escape: "when is my Amazon interview" shares
    only "interview" with the title "Infosys interview". With a counting cosine only such a
    name counts, since the cosine of a near miss clears the floor (R12, 6 Dec: the lifecycle
    bench's "did I ever" questions, 12 of 17 words-only fails by the title escape, 3 Chinese
    with no missing word ever). Measured on the bench (2 Dec): it flags 3 of the 5 no-answer
    questions that get hits ("piano class fees" in Malayalam) and 3 of 135 answered ones,
    where "any word in no page" alone flagged 48.
    The possessed head (R1, S5): a short question's word right after "my" (`_poss_heads`; 3
    letters count) that no page has is the missing word whatever the cover or the titles, since
    "my passport expiry date" is about the passport and a page that shares only "expiry" and
    "date" is a neighbour. A question over POSS_MAXW content words keeps today's verdict. A label
    only: the hits stay."""
    if not hits:
        return ""
    q = han_fold(query) if HAN_RE.search(query) else query
    qw = ZH_FUNC.sub(" ", ZH_FRAME.sub(" ", q)) if HAN_RE.search(q) else q
    words = list(dict.fromkeys(w for w in _words(qw) if w not in INSTRUCTION_WORDS))
    words = [w for w in words if w not in CHAT_WORDS] or words
    runs = [r for w in words for r in HAN_RE.findall(han_fold(w))]
    words = list(dict.fromkeys(u for w in words for u in _units(w)))
    names = _capitalised(query)
    counting = embed is not None and cosine_counts(query, embed)
    has: dict[str, set[str]] = {}

    def held(w: str) -> set[str]:
        if w not in has:
            has[w] = set(_cover(index, w)) | set(_cover(index, w, phon=True))
        return has[w]

    def held_head(w: str) -> bool:
        """`held`, but a page that holds a kin word only as half of a pair does not (S5 q028)."""
        kin = w in _KIN_WORDS or (HAN_RE.search(w) and any(c in _ZH_KIN for c in w))
        return any(not kin or _outside_pair(index, i, w) for i in held(w))

    if sum(not _frame(w) for w in words) <= POSS_MAXW:
        latin, han = _poss_heads(query, words)
        # a Han head is absent when no query bigram holding its first character is held
        if (h := next((w for w in latin if len(w) >= 3 and not held_head(w)), "")) or (
            h := next(
                (
                    h
                    for h in han
                    if not any(
                        held_head(u)
                        for u in dict.fromkeys(u for w in _words(q) for u in _units(w))
                        if h[0] in u
                    )
                ),
                "",
            )
        ):
            return h
    if counting and not names.intersection(words):
        return ""
    for w in words:
        held(w)
    # a frame word no page holds is no evidence: it weighs top IDF and could be the missing word
    words = [w for w in words if has[w] or not _frame(w)]
    gaps = [w for w in words if not has[w] and len(w) * (1 + bool(HAN_RE.match(w))) >= 4]
    name = next((w for w in gaps if w in names), "")
    if not gaps or counting and not name:
        return ""
    n = len(index._notes)
    # a frame word is no evidence either way ("entha", "parayamo" are in few pages, so rare)
    idf = {w: 0.0 if _frame(w) else math.log((n + 1) / (1 + len(has[w]))) for w in words}
    total = sum(idf.values()) or 1.0
    # a Han title shares 3+ characters: 阿里 of 阿里巴巴 (Alibaba) is in 阿里云 (Aliyun)
    tris = {r[i : i + 3] for r in runs for i in range(len(r) - 2)}
    for h in hits[:3]:
        got = [w for w in words if h["id"] in has[w]]
        title = normalize_for_search(index._notes.get(h["id"], {}).get("title", "").lower())
        if sum(idf[w] for w in got) / total >= WEAK_COVER:
            return ""
        title = han_fold(title) if tris else title
        # a frame word ("ente") heads a romanised chat page's title and every question: no topic
        if not name and (
            any(w in title for w in got if not HAN_RE.match(w) and not _frame(w))
            or any(t in title for t in tris)
        ):
            return ""
    return name or gaps[0]


def _keyword(index: Index, query: str) -> dict[str, float]:
    """BM25 over the FTS index, any non-stopword term (OR), scaled so the best hit is 1. The last
    query's scores are kept per index generation: the anchor (anchor.serve) asks again for the
    query the search just ranked, and a common word's posting list costs ~70 ms at 10k pages.
    Callers only read the dict."""
    slot = index.memo("keyword_last", lambda: [None])
    hit = slot[0]
    if hit is None or hit[0] != query:
        hit = slot[0] = (query, _scaled(index, _terms(query)))
    return hit[1]


def _phonetic(index: Index, query: str) -> dict[str, float]:
    """SEARCH3b: `_keyword` over the phonetic shadow (index.PHON_BM25), so "bharat" finds
    "भारत" and "भारत" finds a page named "Bharat". SEARCH5: a page meets each skeleton once,
    by phon or else by its Latin words (phw, index.PHW_BM25), so a name a page has in its title
    and body does not count twice. (Summing each term's BM25 is the ORed query's BM25.)"""
    s: dict[str, float] = {}
    for p, w in _phon_terms(index, query):
        hit = dict(index.phon_match(p))
        for i, b in index.phw(w) if w else ():
            hit.setdefault(i, b)
        for i, b in hit.items():
            s[i] = s.get(i, 0.0) - b
    return _top_one(s)


def _scaled(index: Index, terms: list[str]) -> dict[str, float]:
    if not terms:
        return {}
    got = index.fts_scores(f"({' OR '.join(terms)})")
    top = max((-b for _, b in got), default=0.0)  # _top_one, in one pass
    return {i: -b / top for i, b in got} if top > 0 else {}


def _top_one(s: dict[str, float]) -> dict[str, float]:
    top = max(s.values(), default=0.0)
    return {i: v / top for i, v in s.items()} if top > 0 else {}


def _neighbours(index: Index, id: str):
    return index.edges_of(id)


MENTIONED_BY = 8  # R3a: the pages saying a page's name that count as linked, best BM25 first
# a hyphenated id is one word ("dec-x" is not in "dec-x-v2"); Indic marks stay inside a word
_WORD = re.compile(rf"[\w{MARKS}-]+")


def _names(id: str, title: str, also: list[str] = ()) -> list[tuple[str, ...]]:
    """The words a page is named by in other pages' text: its title without a trailing
    "(…)" ("Paper (PDF)" is said "Paper") and an id with a hyphen and a letter; a one-word
    name only of 5+ characters. R13d: `also` (its `aliases:`) are names too, of 2+ characters
    (an owner chose them: "DSA" names the page), matched as whole words like the rest."""
    out = []
    for name in (
        re.sub(r"\s*\([^)]*\)\s*$", "", title),
        id if "-" in id and re.search(r"[^\W\d_]", id) else "",
    ):
        w = tuple(_WORD.findall(name.lower()))
        if (len(w) > 1 or (w and len(w[0]) >= 5)) and w not in out:
            out.append(w)
    for name in also:
        w = tuple(_WORD.findall(name.lower()))
        if len("".join(w)) >= 2 and w not in out:
            out.append(w)
    return out


def _holds(words: list[str], name: tuple[str, ...]) -> bool:
    return any(tuple(words[k : k + len(name)]) == name for k, w in enumerate(words) if w == name[0])


def _says(index: Index, name: tuple[str, ...]) -> list[str]:
    """The MENTIONED_BY pages whose body says `name` most (an FTS phrase, BM25 order)."""
    # word characters only: no FTS syntax
    phrase = " ".join(WORD_RE.findall(normalize_for_search(" ".join(name))))
    return [] if not phrase else index.fts_best(f'body : "{phrase}"', MENTIONED_BY)


def linked(
    index: Index,
    ids: list[str],
    quiet: dict[str, float] | None = None,
    rank: dict[str, float] | None = None,
) -> list[str]:
    """R3a: the pages linked with those in `ids` by the most kinds of link (summed over
    `ids`), then by `rank` (higher first: how well each answers the question), then in the
    order of `ids`. The kinds: an edge either way (wiki links, front-matter keys), the page
    saying another's name (`_names`) and another saying the page's name (`_says`). `ids`,
    quiet pages (weight 0), pages the index lacks and the pages Keepfold builds over many
    others (rollups, topic hubs: they link everything) are left out."""
    if not seams.allowed(index.vault.root, "read"):
        return []

    def words(i: str) -> list[str]:
        return _WORD.findall(index._notes[i]["body"].lower())

    def names(i: str) -> list[tuple[str, ...]]:
        return _names(i, index._notes[i]["title"], aliases(index._notes[i]["fields"]))

    def first(text: str) -> str:
        return (m := _WORD.search(text.lower())) and m[0]

    count: dict[str, list] = {}  # id -> [links, first seed]
    for s, seed in enumerate(ids):
        if seed not in index._notes:
            continue
        w = words(seed)
        have = set(w)  # a name's first word must be here: skips _names for most pages
        got = [
            {n for n, _ in _neighbours(index, seed)},
            {
                i
                for i, n in index._notes.items()
                if (
                    i in have
                    or first(n["title"]) in have
                    or any(first(a) in have for a in aliases(n["fields"]))
                )
                and any(_holds(w, name) for name in names(i))
            },
            {
                i
                for name in names(seed)
                for i in _says(index, name)
                if i in index._notes and _holds(words(i), name)
            },
        ]
        for i in set().union(*got):
            if (
                i not in ids
                and i in index._notes
                and (quiet or {}).get(i) != 0
                and index._notes[i]["kind"] != "rollup"
                and not is_hub(index._notes[i])
            ):
                c = count.setdefault(i, [0, s])
                c[0] += sum(i in g for g in got)
    return sorted(count, key=lambda i: (-count[i][0], -(rank or {}).get(i, 0.0), count[i][1], i))


def recall(
    index: Index,
    query: str,
    embed=None,
    limit: int = 8,
    hops: int = 1,
    fuse: str = "weighted",
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
) -> list[dict]:
    """Hybrid hits (the model's `fusion()`: w_cos x cosine + w_kw x BM25 + W_PHON x w_kw x
    phonetic BM25 (`_phonetic`); keyword only when `embed` is None or the cosine does not
    count for the query (`cosine_counts`); a cosine under the model's floor (with `near`, its
    `low` once some page reaches the floor: keepfold_recall's ranked list, never a pool a date
    filter or sort reads as a set of matches) counts as 0,
    and such a page is a hit only through a keyword match of at least MIN_KW_COVER of the
    query's terms, or phonetic terms; a page with no vector yet, which `fill_later` has not
    reached, ranks as keyword search ranks it), plus graph
    neighbours of the seeds within `hops` (score x0.5 per hop, `via` names the edge). Up to a
    quarter of the `limit` slots go to linked pages. With `near` and `chats`, a question with a
    hit fills its free slots with the best other pages, scored without the floors and listed
    after every hit (match "near"). Returns
    [{id, kind, title, summary, score, match: similar|keyword|linked|near, via?, at?}], best first;
    `at` is the start of the page's best chunk in its filled body (absent for chunk 0).
    Imported chat pages (`is_chat`) score x the fusion's `chat` after the floors, unless `chats`;
    `quiet` ({id: weight}, harvest.quiet) overrides that weight, and weight 0 drops the page,
    from the graph neighbours too, even with `chats`. A STALE page or an older version of an
    imported file (`older_versions`) scores x STALE_WEIGHT and a
    recent journal or chat page up to x(1 + RECENT_BOOST), or any recent dated page up to
    x(1 + CURRENT_BOOST) for an `is_current` query (`_factors`).
    `explain` (a dict) is filled with the score parts for `explained`. With `save` False (the
    app's dry run) the vector cache is read, never written (`vectors`). With `keep` (page id ->
    bool) only pages it accepts are scored or linked in, so a filter picks from every match,
    not from the top `limit` overall."""
    limit = max(1, min(MAX_LIMIT, int(limit)))
    hops = max(0, min(2, int(hops)))
    return _rank(index, query, embed, limit, hops, fuse, chats, quiet, explain, save, near, keep)


RANK_K = 4  # `_rank` scores this many x limit pages by cosine first, and doubles on a doubt
_PRUNE = True  # the keyword-only `_rank` weighs hits best raw score first and stops once none can
# reach the top; tests set it False to prove the pruned rank returns what the full pass does

_ROWS: tuple = (None, {})  # the last stack's ids list and its id -> row


def _row_of(ids: list) -> dict[str, int]:
    """id -> row of a stack's page list, built when the list is a new one (`search_vectors`
    hands out the same list until its cache changes, `release` drops it)."""
    global _ROWS
    got = _ROWS
    if got[0] is not ids:
        got = _ROWS = (ids, {i: r for r, i in enumerate(ids)})
    return got[1]


def _w_max(quiet: dict[str, float] | None, current: bool) -> float:
    """The largest product `_factors` can give: the best of a quiet weight and the chat weight
    (only one applies), x the two STALE_WEIGHTs, x the recency boost; STALE_WEIGHT can only
    lower a page, so under 1 it counts as 1."""
    stale = max(1.0, STALE_WEIGHT) ** 2
    return (
        max(1.0, fusion().chat, *(quiet or {}).values())
        * stale
        * (1 + (CURRENT_BOOST if current else RECENT_BOOST))
    )


def _top_ids(best: np.ndarray, ids: list, k: int) -> set[str]:
    """The k pages of the best cosines, ties by id (what heapq.nsmallest over the dict of
    {id: cosine} with key (-cosine, id) gives, without building the dict)."""
    n = len(best)
    if k >= n:
        return set(ids)
    t = np.partition(best, n - k)[n - k]
    above = np.flatnonzero(best > t).tolist()
    tied = sorted(ids[r] for r in np.flatnonzero(best == t).tolist())[: k - len(above)]
    return {ids[r] for r in above} | set(tied)


def _own_pages(index: Index, query: str) -> set[str]:
    """implicit.own_pages over the vault, for a first-person query: a note about someone else
    ("Arjun lives near Hinjewadi now") never outranks the user's own claim that answers it."""
    from keepfold import implicit

    private = index._private  # own `private: true`, a private parent, what this view withholds
    return {
        i for i in implicit.own_pages(index.vault, query) if i in index._notes and i not in private
    }


def _rank(
    index: Index,
    query: str,
    embed,
    limit: int,
    hops: int,
    fuse: str,
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
) -> list[dict]:
    if not seams.allowed(index.vault.root, "read"):
        return []
    if match := fts_excluded(query):  # RR-33: a -word drops every page holding it, graph pages too
        gone = set(index.fts_ids(match))
        keep = lambda i, k=keep: i not in gone and (k is None or k(i))  # noqa: E731
    fu = fusion(embed)
    floor = fu.floor
    kw = raw_kw = _keyword(index, query)
    ph = raw_ph = _phonetic(index, query)
    cos: dict[str, float] = {}
    raw_cos: dict[str, float] = {}  # the candidate set's cosines (every page's when `full`)
    cover: dict[str, float] = {}
    ph_cover: dict[str, float] = {}
    at: dict[str, int] = {}  # page -> start of its best chunk (explain only; `at_of` otherwise)
    use_cos = embed is not None and bool((query or "").strip()) and cosine_counts(query, embed)
    shown = index.memo("shown_ids", lambda: frozenset(index._notes))  # one membership test per page
    unread: set[str] = set()  # keyword hits the background fill has not embedded yet
    full = explain is not None or fuse == "rrf"  # both read every page's cosine
    rowof: dict[str, int] = {}
    if use_cos:
        q = _unit(query_vector(embed, QUERY_PREFIX + query))
        ids, page, start, m = search_vectors(index, embed, len(q), save=save)
        best, where = best_chunks(page, start, m @ q, len(ids))
        rowof = _row_of(ids)
        if explain is not None:
            at = dict(zip(ids, where.tolist(), strict=True))
        # A page with no vector yet (an import's first hour: fill_later embeds newest first) has
        # no cosine, which is not a low one: it ranks as keyword search ranks it, with no cover
        # floor and the keyword-only weights. Before, it needed half the query's terms and then
        # 0.3 of its keyword score had to beat every embedded page's 0.7 x cosine. bench_search
        # --fill (5 Dec, docs/design/v12/research/PARTIAL-VECTORS-5DEC.md), nDCG@10 over all 179
        # questions at 75% / 50% / 25% filled: bge-small .725/.672/.635 -> .798/.790/.789,
        # gemma2 .726/.656/.597 -> .862/.840/.819, words alone .781; fully filled, unchanged.
        # Dropping the meaning arm under 95% filled (memhtml's rule) gave .781/.786 throughout.
        unread = {i for i in kw.keys() | ph.keys() if i not in rowof}
        if fu.low is not None and near and (float(best.max()) if len(best) else 0.0) >= fu.floor:
            floor = min(fu.low, fu.floor)  # a floor set under `low` (tests, the bench) wins
        cover = _cover(index, query) if kw else {}
        ph_cover = _cover(index, query, phon=True) if ph else {}
    w_cos, w_kw = (fu.w_cos, fu.w_kw) if use_cos else (0.0, 1.0)
    w_ph = W_PHON * w_kw
    own = _own_pages(index, query)  # the user's own line that answers the question leads
    now, older = is_current(query), older_versions(index)
    weights: dict[str, float] = {}
    plain = index.memo("weigh_plain", dict)  # id -> no page-borne factor (per generation)

    def weigh(i: str) -> float:
        if i not in weights:
            weights[i] = (
                1.0
                if not now
                and i not in older
                and (quiet or {}).get(i) is None
                and _plain(index, i, plain)
                else _weight(index, i, chats, quiet, now, older)
            )
        return weights[i]

    prune = _PRUNE and not use_cos and explain is None and fuse != "rrf"
    raw: dict[str, float] = {}  # prune: every hit's unweighted score

    def settle(i: str, sc: float) -> float:  # the full pass's score of a page: 0.0 when it drops
        return sc * w if i in shown and (keep is None or keep(i)) and (w := weigh(i)) else 0.0

    def rc(i: str) -> float:  # a page's cosine, 0 for one with no vector
        return float(best[rowof[i]]) if i in rowof else 0.0

    def at_of(i: str) -> int:
        return int(where[rowof[i]]) if i in rowof else 0

    k = RANK_K * limit
    while True:
        bound = None  # a page outside the candidate set scores at most this (None: none does)
        if use_cos:
            n = len(best)
            if full or k >= n:
                rows = np.arange(n)
            else:
                db = index.vault.root / store_rel(CACHE, model_of(embed, len(q)))
                rows, t = ann.top_rows(
                    best,
                    k,
                    np.fromiter(
                        (rowof[i] for i in raw_kw.keys() | raw_ph.keys() | own if i in rowof),
                        np.intp,
                    ),
                    ann.choose(len(m), ann.base(db), ann.stamp_of(m)),
                    q,
                    rowof,
                )
                if t >= floor:  # under it a page outside scores nothing
                    bound = max(0.0, w_cos * float(t) * _w_max(quiet, now) * (1 + 1e-9))
            raw_cos = dict(
                zip(map(ids.__getitem__, rows.tolist()), best[rows].tolist(), strict=True)
            )
            # under the floor a page is only a hit through a keyword match of most query terms,
            # so one shared common word ("best") is no hit, while an exact id or title still is
            cos = {i: c for i, c in raw_cos.items() if c >= floor}
            kw = {
                i: v
                for i, v in raw_kw.items()
                if i in cos or i in unread or cover.get(i, 0.0) >= MIN_KW_COVER
            }
            ph = {
                i: v
                for i, v in raw_ph.items()
                if i in cos or i in unread or ph_cover.get(i, 0.0) >= MIN_KW_COVER
            }
        if prune:  # a weight is at most `_w_max`: past the k-th best score no later hit can enter
            raw = {
                i: w_cos * cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
                for i in kw.keys() | ph.keys()
            }
            kk, cap, best_k, score = limit + len(own), _w_max(quiet, now) * (1 + 1e-9), [], {}
            for i in sorted(raw, key=raw.__getitem__, reverse=True):
                if len(best_k) >= kk and raw[i] * cap < best_k[0]:
                    break
                if (sc := settle(i, raw[i])) > 0:
                    score[i] = sc
                    if len(best_k) < kk:
                        heapq.heappush(best_k, sc)
                    elif sc > best_k[0]:
                        heapq.heapreplace(best_k, sc)
            for i in own & raw.keys() - score.keys():  # the boost below needs their score
                if (sc := settle(i, raw[i])) > 0:
                    score[i] = sc
        else:
            score = {
                i: kw.get(i, 0.0) + W_PHON * ph.get(i, 0.0)
                if i in unread
                else w_cos * cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
                for i in set(cos) | set(kw) | set(ph)
                if i in shown
            }
            if fuse == "rrf":  # reciprocal rank fusion of the lists (eval only)
                score = dict.fromkeys(score, 0.0)
                for d in (cos, kw, ph):
                    for r, i in enumerate(sorted(d, key=lambda i: (-d[i], i))):
                        if i in score:
                            score[i] += 1 / (RRF_K + r + 1)
            fused = score
            # after the floors, so a chat page that is the only match still shows
            score = {
                i: sc * w
                for i, sc in score.items()
                if (keep is None or keep(i)) and (w := weigh(i))
            }
        top = max(score.values(), default=0.0)
        if bound is not None and top <= bound:  # `top` below must be the whole vault's
            k *= 2
            continue
        if own:
            score = {i: s + top if i in own else s for i, s in score.items()} | {
                i: top or 1.0
                for i in own
                if i not in score and (keep is None or keep(i)) and weigh(i)
            }  # a model that cannot read the
            # page's script (bge-small, Devanagari) matched it by no word: its own line still did
        # exact only if `limit` candidates beat every page outside the set
        if bound is not None and sum(s > bound for s in score.values()) < limit:
            k *= 2
            continue
        break
    if explain is not None:
        explain.update(
            cos=raw_cos,
            kw=raw_kw,
            ph=raw_ph,
            cover=cover,
            ph_cover=ph_cover,
            at=at,
            fused=fused,
            score=score,
            chats=chats,
            quiet=quiet,
            current=now,
            w=(w_cos, w_kw),
            w_ph=w_ph,
            older=older,
            floor=floor,
        )

    def match(i):
        return (
            "keyword"
            if w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0) > w_cos * cos.get(i, 0.0)
            else "similar"
        )

    ranked = heapq.nsmallest(
        limit,
        (i for i in score if score[i] > 0),  # sorted()[:limit], faster
        key=lambda i: (-score[i], i),
    )
    n_linked = min(max(1, limit // 4), limit - 1) if hops else 0
    kept, spare = ranked[: limit - n_linked], ranked[limit - n_linked :]
    hits = {i: (score[i], match(i), None) for i in kept}
    linked: dict[str, tuple[float, str]] = {}
    for seed in kept:
        seen, frontier = {seed}, [seed]
        for h in range(1, hops + 1):
            nxt = []
            for f in frontier:
                for n, typ in _neighbours(index, f):
                    if (
                        n in seen
                        or n not in index._notes
                        or (quiet or {}).get(n) == 0
                        or keep is not None
                        and not keep(n)
                    ):
                        continue
                    seen.add(n)
                    nxt.append(n)
                    sc = score[seed] * DECAY**h
                    if n not in hits and sc > linked.get(n, (0.0, ""))[0]:
                        linked[n] = (sc, f"{f} ({typ})")
            frontier = nxt
    ent: dict[str, tuple[float, str]] = {}  # R60 D5: pages that share a rare name with a seed
    if hops and kept:
        graph.ensure(index._store)
        for seed, got in _entities(index, kept).items():
            for n, p in got:
                if (
                    n in hits
                    or n not in index._notes
                    or (quiet or {}).get(n) == 0
                    or keep is not None
                    and not keep(n)
                ):
                    continue
                if (sc := score[seed] * DECAY * ENTITY_W * p) > ent.get(n, (0.0, ""))[0]:
                    ent[n] = (sc, f"{seed} (entity)")
    if explain is not None:
        explain["entity"] = {i: (sc, via.split(" ")[0]) for i, (sc, via) in ent.items()}
    if prune:  # a linked page the walk dropped: scored as the full pass would
        for i in (linked.keys() | ent.keys()) - score.keys():
            if i in raw and (sc := settle(i, raw[i])) > 0:
                score[i] = sc
    compete = ENTITY_SLOTS == "compete"
    if not compete:
        for i, v in ent.items():
            if v[0] > linked.get(i, (0.0, ""))[0]:
                linked[i] = v
    if use_cos:  # a linked page outside the candidate set: scored as the full pass would
        for i in (linked.keys() | ent.keys()) - raw_cos.keys():
            if (
                (r := rowof.get(i)) is not None
                and (c := float(best[r])) >= floor
                and (w := weigh(i))
            ):
                cos[i] = c
                score[i] = w_cos * c * w
    for i, (sc, via) in sorted(linked.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n_linked]:
        hits[i] = (score[i], match(i), None) if score.get(i, 0.0) > sc else (sc, "linked", via)
    if compete:  # a bridge takes a free slot only above the spare page it would displace
        pool = [(score[i], i, (score[i], match(i), None)) for i in spare] + [
            (sc, i, (sc, "linked", via)) for i, (sc, via) in ent.items() if score.get(i, 0.0) <= sc
        ]
        for _, i, v in sorted(pool, key=lambda t: (-t[0], t[1])):
            if len(hits) >= limit:
                break
            hits.setdefault(i, v)
    for i in spare:
        if len(hits) >= limit:
            break
        hits.setdefault(i, (score[i], match(i), None))
    # LoCoMo (4 Dec): over chats, a question's answer sits in a long dialog chunk that scores
    # under the floor, so keepfold_recall's list stopped at a hit or two. Once a question has a
    # hit, the free slots go to the best of the rest without the floors, after every hit and
    # marked "near"; a question with no hit still gets none.
    if near and chats and use_cos and hits and len(hits) < limit:
        # shortcut: the candidates are each arm's 4 x limit best (a full pass that sums the
        # arms per page cost ~20 ms on 5,000 pages); sum over every page if one ever belongs
        k = 4 * limit + len(hits)
        pool = _top_ids(best, ids, k) | {
            i for d in (raw_kw, raw_ph) for i in heapq.nsmallest(k, d, key=lambda i: (-d[i], i))
        }  # ties: by id
        rest = {
            i: s
            for i in pool
            if i not in hits
            and i in index._notes
            and (keep is None or keep(i))
            and (
                s := (w_cos * rc(i) + w_kw * raw_kw.get(i, 0.0) + w_ph * raw_ph.get(i, 0.0))
                * weigh(i)
            )
            > 0
        }
        last, top = min(v[0] for v in hits.values()), max(rest.values(), default=1.0)
        for i in sorted(rest, key=lambda i: (-rest[i], i))[: limit - len(hits)]:
            hits[i] = (last * DECAY * rest[i] / top, "near", None)
    out = []
    for i, (sc, how, via) in sorted(hits.items(), key=lambda kv: (-kv[1][0], kv[0])):
        n = index._notes[i]
        summary = n["fields"].get("summary")
        out.append(
            {
                "id": i,
                "kind": n["kind"],
                "title": n["title"],
                "summary": _one_line(str(summary)) if summary else "",
                "score": round(sc, 3),
                "match": how,
                **({"via": via} if via else {}),
                **({"at": a} if (a := at_of(i)) else {}),
            }
        )
    return out


def search(
    index: Index,
    query: str,
    limit: int = 8,
    hops: int = 1,
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
) -> tuple[list[dict], str]:
    """`recall` with the downloaded model; without the embedder, keyword + graph and the
    NOT_SET_UP notice (never a download)."""
    embed = embedder_at(index.vault.root)
    return recall(
        index,
        query,
        embed,
        limit,
        hops,
        chats=chats,
        quiet=quiet,
        explain=explain,
        save=save,
        near=near,
        keep=keep,
    ), "" if embed else NOT_SET_UP


def explained(
    index: Index, explain: dict, hits: list[dict], misses: int = 0
) -> tuple[list[dict], list[dict]]:
    """The score parts of each hit, and of the `misses` best pages that missed the cut, from a
    `recall(explain=...)` dict: {id, cos (raw best-chunk cosine, None without the model), kw
    (BM25 scaled to the best hit), cover (share of query terms), ph and ph_cover (the same
    for the phonetic arm, `_phonetic`), fused (the arms' weighted sum after the floors),
    weight, factors (`_factors`, whose product is the weight), score, at,
    chunk (its text without the title line), via?, reason (misses only)}. Read-only."""
    if not seams.allowed(index.vault.root, "read"):  # its recall returned before `explain`
        return [], []
    raw_cos, kw, cover = explain["cos"], explain["kw"], explain["cover"]
    ph, ph_cover, fused = explain["ph"], explain["ph_cover"], explain["fused"]
    score, (w_cos, w_kw) = explain["score"], explain["w"]
    w_ph = explain["w_ph"]

    def weight(i: str) -> float:
        return (
            _weight(
                index,
                i,
                explain["chats"],
                explain["quiet"],
                explain.get("current", False),
                explain.get("older", frozenset()),
            )
            or 0.0
        )

    def parts(i: str, h: dict | None = None) -> dict:
        at = explain["at"].get(i, 0)
        chunk = _chunk_text(index._notes[i], at).split("\n", 1)[-1] if raw_cos else ""
        f = _factors(
            index,
            i,
            explain["chats"],
            explain["quiet"],
            explain.get("current", False),
            explain.get("older", frozenset()),
        )
        return {
            "id": i,
            "cos": raw_cos.get(i),
            "kw": kw.get(i, 0.0),
            "cover": cover.get(i),
            "ph": ph.get(i, 0.0),
            "ph_cover": ph_cover.get(i),
            "fused": round(fused.get(i, 0.0), 3),
            "weight": weight(i),
            "factors": {k: round(v, 3) for k, v in f.items()},
            "score": h["score"] if h else round(score.get(i, 0.0), 3),
            "at": at,
            "chunk": _one_line(chunk)[:80],
            **({"via": h["via"]} if h and "via" in h else {}),
        }

    def reason(p: dict) -> str:
        if not p["weight"]:
            return "hidden (harvest quiet weight 0)"
        if p["id"] in score:
            return "below limit"
        why = (
            []
            if p["cos"] is None
            else [f"cosine {p['cos']:.3f} < MIN_COS {explain.get('floor', min_cos())}"]
        )
        if p["kw"]:
            why.append(f"keyword cover {p['cover'] or 0.0:.2f} < MIN_KW_COVER {MIN_KW_COVER}")
        if p["ph"]:
            why.append(f"phonetic cover {p['ph_cover'] or 0.0:.2f} < MIN_KW_COVER {MIN_KW_COVER}")
        return ", ".join(why) or "no signal"

    def would(i: str) -> float:  # the fused score without the floors: the order of the misses
        return (
            w_cos * raw_cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
        ) * weight(i)

    shown = {h["id"] for h in hits}
    cand = sorted(
        (i for i in set(raw_cos) | set(kw) | set(ph) if i in index._notes and i not in shown),
        key=lambda i: (-would(i), i),
    )[:misses]
    return (
        [parts(h["id"], h) for h in hits],
        [{**(p := parts(i)), "reason": reason(p)} for i in cand],
    )
