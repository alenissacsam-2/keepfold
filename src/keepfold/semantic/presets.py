"""Which search model each vault uses, and where that model's files and vector store live.

The presets (`PRESETS`) are `fast` (the default) and `meaning`. `active` picks the one search
uses for a vault; `store_rel` names its vector store. Callers read this through
`keepfold.semantic`. Nothing here downloads or loads a model: see `model_load` and `embedder`."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import NotRequired, TypedDict

from keepfold import cachedir, vecstore

__all__ = [
    "MODEL",
    "CACHE",
    "NPZ",
    "QUERY_PREFIX",
    "DEFAULT",
    "PRESETS",
    "MARKER",
    "models_dir",
    "chosen",
    "marker",
    "_folder",
    "model_files",
    "MISMATCH",
    "CHANGED",
    "changed",
    "downloaded",
    "forget_downloaded",
    "store_rel",
    "model_of",
    "_SERVED",
    "_vault_root",
    "complete",
    "active",
    "active_model",
    "serving",
]

MODEL = "BAAI/bge-small-en-v1.5"

CACHE = ".keepfold/vectors.db"  # the vector store (keepfold.vecstore)
# the cache before the store: read into it once; `prune` deletes it
NPZ = ".keepfold/vectors-v3.npz"

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge, queries only
# The search model presets. `tag` names the model's stores (`store_rel`; "" keeps
# today's names); `batch` is fastembed's batch per model call (its peak RAM); `onnx`, how to
# load an export fastembed does not list (as scripts/bench_search.py). Sizes and RAM: the
# model catalogue's bench; licences: the Hugging Face cards, 29 Nov 2026.


class OnnxSpec(TypedDict):
    """How to load an export fastembed does not list (the `onnx` key of a preset)."""

    file: str
    extra: list[str]
    output: str
    gb: float
    max_len: int
    empty: list[str]


class Preset(TypedDict):
    """One search model preset; the keys only one preset sets are NotRequired."""

    model: str
    dim: int
    revision: str
    sha256: dict[str, str]
    bytes: dict[str, int]
    query: str
    passage: str
    tag: str
    size: str
    ram: str
    languages: str
    covers: tuple[str, ...]
    pool: str
    mb: int
    licence: str
    licence_url: str
    gpu: bool
    gpu_mb: int
    hf: NotRequired[str]
    min_ram_gb: NotRequired[int]
    policy: NotRequired[str]
    policy_url: NotRequired[str]
    batch: NotRequired[int]
    onnx: NotRequired[OnnxSpec]


DEFAULT = "fast"
# The Indian languages the language picker offers besides English, Hindi and Malayalam: the
# language packs (assets/lang) of the subcontinent. `covers` lists the languages a preset reads.
INDIC = (
    "bn", "ta", "te", "mr", "gu", "kn", "pa", "or", "as", "ur", "ne", "sd", "ks", "sa",
    "bho", "mai", "kok", "doi", "brx", "mni", "sat",
)  # fmt: skip
# Model files are pinned by hash: `revision` and `sha256` pin what `keepfold model download`
# fetches, taken 11 Dec 2026 from
# https://huggingface.co/api/models/<repo>/revision/main?blobs=true (the commit sha, the LFS
# sha256 of each weight file); the small files (not LFS) hashed from their /resolve/<revision>/
# URLs. meaning's tokenizer_config.json is left out: `_load_model` adds model_max_length to it.
PRESETS: dict[str, Preset] = {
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
        "bytes": {
            "model_optimized.onnx": 66465124,
            "config.json": 706,
            "special_tokens_map.json": 695,
            "tokenizer.json": 711396,
            "tokenizer_config.json": 1242,
        },
        "dim": 384,
        "query": QUERY_PREFIX,
        "passage": "",
        "tag": "",
        "gpu": True,
        "gpu_mb": 800,  # 77x on the GPU, +621 MB of VRAM
        "size": "about 65 MB",
        "ram": "about 0.5 GB",
        "languages": "English",
        "covers": ("en",),
        "pool": "cls",
        "mb": 65,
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
        "bytes": {
            "onnx/model_q4.onnx": 490742,
            "onnx/model_q4.onnx_data": 174028800,
            "tokenizer.json": 32170510,
            "config.json": 5031,
            "preprocessor_config.json": 560,
        },
        "query": "task: search result | query: ",
        "passage": "title: none | text: ",
        "tag": "embeddinggemma-2",
        "size": "about 200 MB",
        "ram": "about 2 GB",
        "languages": "many languages, Hindi and Malayalam among them",
        "covers": ("en", "hi", "ml", *INDIC),
        "pool": "export",  # the ONNX export pools itself (output sentence_embedding)
        "mb": 200,
        "min_ram_gb": 8,  # the Setup card's warning below this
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
        "gpu_mb": 3800,  # 20x on the GPU, +3.4 GB of VRAM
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


CHANGED = (
    "The search model's files changed on disk (a pinned file has the wrong size). Run "
    "`keepfold model download` again."
)


def changed(preset: str) -> list[str]:
    """The pinned files of `preset`'s pinned snapshot whose size on disk is not the pinned size
    (a stale or edited copy would load and change the vectors); stat only, no hashing. A missing
    file or folder is not listed: that is the not-downloaded path."""
    s = PRESETS[preset]
    d = models_dir() / _folder(s.get("hf", s["model"])) / "snapshots" / s["revision"]
    out = []
    for rel, n in s["bytes"].items():
        try:
            if (d / rel).stat().st_size != n:
                out.append(rel)
        except OSError:
            pass
    return out


_UNMARKED: dict[Path, tuple[int, bool]] = {}  # models_dir -> (its mtime_ns, `_unmarked_whole`)
_SETTLED_NS = 1_000_000_000  # a folder changed less than this long ago is read again, not cached


def forget_downloaded() -> None:
    """A model download or removal ended in this process: `downloaded` reads the folder again."""
    _UNMARKED.clear()


def downloaded(preset: str) -> bool:
    """`preset`'s model is whole: its download finished (`marker`). The fast preset's older
    downloads have no marker; they count when models_dir() holds files of it, none left
    half-written (Hugging Face's `*.incomplete`); another preset's files do not count.
    A prime asks 4 times; the marker is one stat, but the unmarked folder walk (up to a quarter of
    a prime) is kept per process while the folder's mtime stays and it has settled: a download
    or removal that ends here (`forget_downloaded`) or adds or removes an entry of the folder
    changes the answer."""
    if changed(preset):
        return False
    d = models_dir()
    if (d / marker(preset)).is_file():
        return True
    if preset != DEFAULT or not d.is_dir():
        return False
    mtime = d.stat().st_mtime_ns  # read before the walk: a change during it is read again next time
    got = _UNMARKED.get(d)
    if got is not None and got[0] == mtime:
        return got[1]
    whole = _unmarked_whole(d)
    if time.time_ns() - mtime > _SETTLED_NS:  # same-tick edits (coarse timestamps) are not trusted
        _UNMARKED[d] = (mtime, whole)
    return whole


def _unmarked_whole(d: Path) -> bool:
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
    p = cachedir.at(root, store_rel(CACHE, model)) if root is not None else None
    if p is None or not p.is_file():
        return False
    try:
        with closing(vecstore.connect(p, create=False)) as conn:
            return (
                vecstore.get_meta(conn, "complete") is True
                and (vecstore.get_meta(conn, "settings") or {}).get("model") == model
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


@contextmanager
def serving(root: Path | None):
    """Inside it, `load_embedder()` (and `active()` without a root) answer for the vault at
    `root` (None: the config's); for a helper that loads the embedder without a vault."""
    token = _SERVED.set(Path(root) if root is not None else None)
    try:
        yield
    finally:
        _SERVED.reset(token)
