"""Download, verify and load the search model's files.

This is the only semantic module that uses the network or writes files: `_snapshot`, `prefetch`,
`verify`, `seal`, `_text_embedding` and `_load_model` (the egress registry and the vault-write
allowlist each have one row for it). Only `keepfold model download` may fetch, and a search never
does. The fast model runs through `_Light` (onnxruntime and tokenizers, without fastembed's
import)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from keepfold._lazynp import lazy_np
from keepfold.vault import VaultError

from . import presets

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

__all__ = [
    "_sha256",
    "_snapshot",
    "mirror",
    "prefetch",
    "verify",
    "seal",
    "LIGHT",
    "ORT_LEVEL",
    "session_options",
    "_Light",
    "_fast_folder",
    "PROVIDERS",
    "_provider_kw",
    "_text_embedding",
    "_load_model",
    "ARENA",
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


MIRROR_ENV = "KEEPFOLD_MODEL_MIRROR"  # overrides `models.mirror` in config.yaml
_MIRROR_HOST = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?")
_NOT_MIRROR = (
    "The model mirror must be an https web address such as https://hf-mirror.com (no user "
    f"name, password, query or IP number). Fix `models.mirror` in config.yaml or {MIRROR_ENV}, "
    "or remove it to download from huggingface.co."
)


def mirror() -> str | None:
    """The opt-in download mirror for the pinned model files, `https://host[:port][/path]`
    without a trailing slash, or None (the default: huggingface.co). From the env var
    KEEPFOLD_MODEL_MIRROR, else `models.mirror` in config.yaml (never from tool input). Any
    other value raises VaultError invalid_argument, and the text never repeats it (it may hold
    a password). The pinned hashes are checked after the download whatever the host."""
    raw = os.environ.get(MIRROR_ENV)
    if raw is None:
        from keepfold import taint

        models = taint.config().get("models")  # the literal key keeps `unknown_keys` quiet
        raw = models.get("mirror") if isinstance(models, dict) else None
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    bad = VaultError("invalid_argument", _NOT_MIRROR)
    if not isinstance(raw, str) or len(raw) > 200:
        raise bad
    try:
        parts = urlsplit(raw.strip())
        host, _port = (parts.hostname or "").lower(), parts.port  # a bad port raises ValueError
    except ValueError:
        raise bad from None
    if (
        parts.scheme != "https"
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[\w/.~-]*", parts.path)
        or not _MIRROR_HOST.fullmatch(host)
        or _is_ip(host)
    ):
        raise bad
    return urlunsplit(("https", parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _snapshot(repo: str, revision: str, files: list[str]) -> None:
    """Fetch `files` of `repo` at `revision` into models_dir() (tests replace it), from the
    mirror when one is set; the caller hashes the files (`seal`) either way."""
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo,
        revision=revision,
        allow_patterns=files,
        cache_dir=str(presets.models_dir()),
        endpoint=mirror(),
    )


def prefetch(preset: str) -> None:
    """Fetch the pinned revision's files, so fastembed finds them in its cache."""
    s = presets.PRESETS[preset]
    _snapshot(s.get("hf", s["model"]), s["revision"], list(s["sha256"]))


FAILED = "verify-failed.incomplete"  # left in the model folder by a failed verify()


def verify(preset: str) -> None:
    """Hash every pinned file of every snapshot folder of `preset` against its sha256; the
    pinned revision's folder must hold them all. A bad file is deleted and VaultError raised."""
    s = presets.PRESETS[preset]
    snaps = presets.models_dir() / presets._folder(s.get("hf", s["model"])) / "snapshots"
    bad = False
    for d in snaps.iterdir() if snaps.is_dir() else ():
        for rel, want in s["sha256"].items():
            f = d / rel
            if f.is_file() and _sha256(f) != want:
                f.unlink(missing_ok=True)
                bad = True
    pinned = snaps / s["revision"]
    flag = snaps.parent / FAILED
    if bad or not all((pinned / rel).is_file() for rel in s["sha256"]):
        # The unmarked-folder walk of an older fast download counts any folder without
        # `*.incomplete`; leave one (and drop a stale marker) so this half folder never reads whole.
        if snaps.parent.is_dir():
            flag.touch()
        (presets.models_dir() / presets.marker(preset)).unlink(missing_ok=True)
        presets.forget_downloaded()
        raise VaultError("model_mismatch", presets.MISMATCH)
    flag.unlink(missing_ok=True)


def seal(preset: str) -> None:
    """After a download: verify it, then write the marker as JSON {revision, sha256}."""
    verify(preset)
    s = presets.PRESETS[preset]
    (presets.models_dir() / presets.marker(preset)).write_text(
        json.dumps({"revision": s["revision"], "sha256": s["sha256"]}) + "\n", encoding="utf-8"
    )
    presets.forget_downloaded()


# Import stays light: heavy libraries load at first use. The fast preset loads without
# fastembed, whose import alone (huggingface_hub, httpx,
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
            out = cast(
                "np.ndarray", self.model.run(None, feed)[0]
            )  # a dense array: no sparse output asked
            out = out[:, 0] if out.ndim == 3 else out
            yield from out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)


def _fast_folder() -> Path | None:
    """The fast preset's pinned snapshot folder when it holds every pinned file (`seal` hashed
    them); None for an older download without the pin, which fastembed's lookup still finds."""
    s = presets.PRESETS[presets.DEFAULT]
    d = presets.models_dir() / presets._folder(s["hf"]) / "snapshots" / s["revision"]
    whole = all((d / rel).is_file() for rel in s["sha256"])
    return d if whole and not presets.changed(presets.DEFAULT) else None


# onnxruntime's execution providers; the GPU worker sets it before it loads a model. A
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
        presets.MODEL,
        cache_dir=str(presets.models_dir()),
        local_files_only=not download,
        threads=threads,
        enable_cpu_mem_arena=ARENA,
        **_provider_kw(),
    )


def _load_model(preset: str, download: bool = False, threads: int | None = None):
    """`preset`'s fastembed model from models_dir() (only `download` may fetch it); a model
    fastembed does not list is registered first and loaded for its text only, as the bench
    loads it (scripts/bench_search.py `embedder`)."""
    if preset == presets.DEFAULT:
        return _text_embedding(download, threads)  # looked up here: tests replace it
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    spec = presets.PRESETS[preset]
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
            cache_dir=str(presets.models_dir()),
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
            presets.models_dir().glob(
                f"{presets._folder(spec['model'])}/snapshots/*/tokenizer_config.json"
            )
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


# onnxruntime's CPU arena keeps the largest batch's buffers for the session's life (after an
# index build, 1.6 GB); without it a run frees them. A query is no slower; bulk embedding is
# 7-40% slower (docs/benchmarks/memory.md)
ARENA = False
