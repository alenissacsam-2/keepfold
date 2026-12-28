"""The process's embedder, and the embed functions handed to callers.

`load_embedder` and `embedder_at` return `embed(texts) -> array` for the preset in use, or None
when its model is not downloaded. `_embedder` (read through `keepfold.semantic`) is set only by a
load outside `background()`. `loaded_embedder` returns an embed only while a model is already in
memory, and never loads one."""

from __future__ import annotations

import threading
from pathlib import Path

from keepfold._lazynp import lazy_np
from keepfold.vault import VaultError

from . import model_load, model_memory, presets, vector_fill

np = lazy_np(globals())  # numpy loads on first use

__all__ = [
    "NOT_SET_UP",
    "_embedder",
    "_EMBED_LOCK",
    "load_embedder",
    "embedder_at",
    "warm_up",
    "embedder_for",
    "_embedder_for",
    "NotLoaded",
    "_prefixed",
    "_run",
    "_real",
    "_quiet",
    "_REAL",
    "_QUIET",
    "_embed_real",
    "_embed_quiet",
    "loaded_embedder",
]

NOT_SET_UP = "semantic search not set up; run `keepfold model download`"

_embedder = None
_EMBED_LOCK = threading.Lock()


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
        p = presets.chosen() if download else presets.active()
        if _embedder is not None and _embedder.preset == p:
            return _embedder
        embed = _embedder_for(p, download)
        if embed is not None and not getattr(model_memory._bg, "on", False):
            _embedder = embed
        return embed


def embedder_at(root: Path | None):
    """`load_embedder()` for the vault at `root`, the one this call serves (None: the config's):
    the model `active(root)` names, whichever vault the config points at (`keepfold mcp
    --vault`, a command's --vault, Chat's test vault). The vault rides in a context variable,
    so `load_embedder` (which tests replace) keeps its arguments, and threads do not mix."""
    with presets.serving(root):
        return load_embedder()


def warm_up(root: Path | None) -> None:
    """Off the first search's path (the MCP server after its handshake, the app at start): load
    the model search uses for the vault at `root`, run one query through it, and read the
    visit items' vectors. Never a download: with no model there, nothing loads."""
    embed = embedder_at(root)
    if embed is None or getattr(embed, "preset", None) is None:  # none, or a test's fake
        return
    vector_fill.query_vector(
        embed, presets.QUERY_PREFIX + "keepfold"
    )  # onnxruntime's first run sets itself up
    if root is not None:
        from keepfold.browse import items, store
        from keepfold.vault import Vault

        v = Vault(Path(root))
        if store.exists(v):
            items._vectors(v, presets.PRESETS[embed.preset]["dim"], embed.model)


def embedder_for(preset: str, download: bool = False):
    """`preset`'s model as `embed(texts) -> array`, or None when it is not downloaded (only
    `download` may fetch it); as `load_embedder`, but `_embedder` stays as it is (the build of
    a preset search does not use yet)."""
    with _EMBED_LOCK:
        return _embedder_for(preset, download)


def _embedder_for(preset: str, download: bool):
    if not download and (not presets.models_dir().is_dir() or presets.changed(preset)):
        return None  # no model, or its files changed: as not installed
    if not download and getattr(model_memory._bg, "on", False):
        return _REAL[preset] if presets.downloaded(preset) else None
    main = model_memory._held(preset)[0]
    if download or main.model is None:  # one copy of each model
        try:
            model = model_load._load_model(preset, download)
        except Exception:
            if download:
                raise
            return None
        main.put(model)
    return _REAL[preset]


class NotLoaded(VaultError):
    """Background work's first embed found the model's files whole but not loading (corrupt):
    the caller goes on without the model, as when load_embedder returns None."""

    def __init__(self):
        super().__init__("not_set_up", NOT_SET_UP)


def _prefixed(spec: presets.Preset, texts) -> list[str]:
    """`texts` with the model's own prefixes: a text starting with QUERY_PREFIX is a query (every
    caller adds it to a query), anything else a passage."""
    if spec["query"] == presets.QUERY_PREFIX and not spec["passage"]:
        return list(texts)
    n = len(presets.QUERY_PREFIX)
    return [
        spec["query"] + t[n:] if t.startswith(presets.QUERY_PREFIX) else spec["passage"] + t
        for t in texts
    ]


def _run(m, spec: presets.Preset, texts) -> np.ndarray:
    kw = {"batch_size": spec["batch"]} if spec.get("batch") else {}
    return np.asarray(list(m.embed(_prefixed(spec, texts), **kw)), dtype=np.float32)


def _real(preset: str):
    """The real embed of `preset`'s model: in `background()` the capped copy, when it loads."""
    spec = presets.PRESETS[preset]

    def embed(texts) -> np.ndarray:
        main, capped = model_memory._held(preset)
        bg = getattr(model_memory._bg, "on", False)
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

    embed.__dict__.update(preset=preset, model=spec["model"])  # the attributes `model_of` reads
    return embed


def _quiet(preset: str):
    """The main model for background work that found it in memory (`loaded_embedder`): its use
    does not restart the idle clock, so only a person's own use keeps the model loaded."""
    spec = presets.PRESETS[preset]

    def embed(texts) -> np.ndarray:
        with model_memory._held(preset)[0].use(touch=False) as m:
            return _run(m, spec, texts)

    embed.__dict__.update(preset=preset, model=spec["model"])  # the attributes `model_of` reads
    return embed


_REAL = {p: _real(p) for p in presets.PRESETS}
_QUIET = {p: _quiet(p) for p in presets.PRESETS}
_embed_real, _embed_quiet = _REAL[presets.DEFAULT], _QUIET[presets.DEFAULT]


def loaded_embedder():
    """For work that embeds only with a model already in memory (the safety net, review's
    scorer): the quiet embed of `_embedder`'s preset (DEFAULT without one) while its main model
    is loaded, else None; never a load. An `_embedder` other than a real model's (a test's) is
    returned as it is.
    shortcut: a drop between this check and the embed loads it again for that call (dropped at
    the next idle check, as its clock was not restarted)."""
    p = presets.DEFAULT if _embedder is None else getattr(_embedder, "preset", None)
    if p is None:
        return _embedder
    return _QUIET[p] if model_memory._held(p)[0].model else None
