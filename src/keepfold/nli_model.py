"""The optional NLI model of the night pass `nli` (Tier M).

Two pinned specs, picked by the edition (`spec`): A, mDeBERTa-v3-base-xnli (student and personal;
MIT, partly trained on ANLI) and B, multilingual-MiniLMv2-L6-mnli-xnli (business; MIT, MNLI and
XNLI only, because ANLI is non-commercial data). Only `keepfold model download nli` fetches it
(`download`); a tick never does. `.complete-nli` sits in the model's folder and is written by
`seal` after every file's sha256 matches; no marker (nothing, or a half-written download) means
Tier R alone, silently. `load` hashes the files again and refuses a mismatch.

`Model` is the `model(pairs) -> list[bool]` seam of `night.nli.run` (with a `revision`). A pair goes
to the network only when both of its forms are switched on in `GATE` (the go/no-go per form of
docs/benchmarks/contra.md; none passed on 14 Dec 2026, so every form is off). It scores both
directions and takes the smaller contradiction probability, so a one-way artefact does not
flag. The onnxruntime session (CPUExecutionProvider only, 2 threads) loads on the first gated
pair and `close` drops it.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from keepfold import flags, langpack, semantic
from keepfold.textnorm import WORD_RE
from keepfold.vault import VaultError

MARKER = ".complete-nli"
THREADS, MAX_LEN, BATCH = 2, 256, 16  # statements are at most 300 characters
THRESHOLD = 0.9  # no dev threshold met the bar for either spec, so it stays
FORMS = ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh")
# a form is on only when the model arm met the bar on it; none did, A or B
GATE: dict[str, bool] = dict.fromkeys(FORMS, False)

MISMATCH = (
    "The downloaded disagreement model did not match the expected file. Run `keepfold "
    "model download nli` again; if it fails twice, report it."
)


class Spec(NamedTuple):
    tag: str
    repo: str
    revision: str  # the commit read from the Hugging Face API at build time
    sha256: dict[str, str]  # every file to fetch: path in the repo -> sha256
    model: str  # onnx file, tokenizer file: keys of `sha256`
    tokenizer: str
    licence: str
    size_mb: int


A = Spec(
    "A",
    "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
    "b5113eb38ab63efdd7f280f8c144ea8b13f978ce",
    {
        "onnx/model_quantized.onnx": "18307c3bcb5d896a624c077af061b259d341829f3d13c8b3d49a044e28d4f"
        "e6a",
        "tokenizer.json": "e23095eb61ba944c7be3a5d3e8ec19e37ce7ced0daa03550bde03e83c21b3f8a",
        "spm.model": "13c8d666d62a7bc4ac8f040aab68e942c861f93303156cc28f5c7e885d86d6e3",
        "config.json": "bc7b85f164a17c1b007d87fb99d3676f4a4d2e6511d2288dd3f5334dc0f34e6b",
        "special_tokens_map.json": "311de3f4eed9d76a43bf0d71f10e62e086ca65ccce9f15d5da0d2098bf519ec"
        "c",
        "tokenizer_config.json": "25e9f84c6b43da7bff43a0aee8eeee2c8a39d246823d8464b9275ef704eab42f",
    },
    "onnx/model_quantized.onnx",
    "tokenizer.json",
    "MIT",
    359,
)
B = Spec(
    "B",
    "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli",
    "0a71e92a985b6e1ad1828cf67ce9c459639c1dca",
    {
        "onnx/model.onnx": "79f8cda2b1230585a95ea0514a6f1bd21c5c986ba0529bb3261213a3e195fa6e",
        "onnx/tokenizer.json": "b2116c05e7305eea30394284760789681c5b3440dd4cd9a8c77539da68f9e8a6",
        "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db286"
        "5",
        "config.json": "79862295be1538a947e0f56d495ef8d658c3eaebcfb42c7ad96229d195ca745d",
        "special_tokens_map.json": "06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067"
        "f",
        "tokenizer_config.json": "86139ce1f39e814bcdb99a6fe30c0c4983911508aad07417e616d994fb74eb25",
    },
    "onnx/model.onnx",
    "onnx/tokenizer.json",
    "MIT",
    450,
)


def spec(edition: str | None = None) -> Spec:
    """B for the business edition (`flags.edition`, the config's `edition`), else A."""
    return B if (edition or flags.edition()) == "business" else A


def _folder(s: Spec) -> Path:
    return semantic.models_dir() / semantic._folder(s.repo)


def _snap(s: Spec) -> Path:
    return _folder(s) / "snapshots" / s.revision


def _marker(s: Spec) -> dict:
    return {"revision": s.revision, "sha256": s.sha256}


def state(s: Spec, deep: bool = False) -> str:
    """ "ready", "missing" (no marker, a marker of other pins, or a file gone) or, with `deep`
    (every file hashed), "mismatch"."""
    try:
        if json.loads((_folder(s) / MARKER).read_text(encoding="utf-8")) != _marker(s):
            return "missing"
    except OSError, ValueError:
        return "missing"
    files = {rel: _snap(s) / rel for rel in s.sha256}
    if not all(f.is_file() for f in files.values()):
        return "missing"
    if deep and any(semantic._sha256(f) != s.sha256[rel] for rel, f in files.items()):
        return "mismatch"
    return "ready"


def download(s: Spec) -> None:
    """Fetch the pinned files (the only fetch of this model), then `seal`."""
    (_folder(s) / MARKER).unlink(missing_ok=True)  # back only once every hash matches
    semantic._snapshot(s.repo, s.revision, list(s.sha256))
    seal(s)


def seal(s: Spec) -> None:
    """Hash every pinned file of the pinned revision; a bad file is deleted and VaultError
    raised; else write the marker."""
    bad = False
    for rel, want in s.sha256.items():
        f = _snap(s) / rel
        if f.is_file() and semantic._sha256(f) != want:
            f.unlink(missing_ok=True)
            bad = True
    if bad or not all((_snap(s) / rel).is_file() for rel in s.sha256):
        raise VaultError("model_mismatch", MISMATCH)
    (_folder(s) / MARKER).write_text(json.dumps(_marker(s)) + "\n", encoding="utf-8")


# ---- forms --------------------------------------------------------------------------------

_DEVA, _MLYM, _HAN = (re.compile(p) for p in ("[ऀ-ॿ]", "[ഀ-ൿ]", "[一-鿿]"))
# shortcut: a Latin line is Roman Hindi or Malayalam only when it holds one of these words;
# the gate is off for every form until it is measured, upgrade with a real language id then
_HI_ROMAN = frozenset("hai hain nahi nahin mein hota hoti karta karti kya bhi aur yeh woh".split())
_ML_ROMAN = frozenset("aanu und undu illa alla ente njan".split())


@functools.cache
def _marker_forms() -> tuple[dict[str, str], frozenset[str]]:
    """({marker: form}, the markers) of the language packs (Bengali, Urdu, Marathi, Telugu, Tamil,
    Nepali): "bn-roman" for a marker in Latin letters, "bn-beng" for one in script. A marker that
    two packs hold names neither (it would be a guess)."""
    forms: dict[str, str | None] = {}
    for code, words in langpack.per_pack("markers").items():
        script = langpack.load(code)["@meta"]["scripts"][0].lower()
        for w in words:
            form = f"{code}-{'roman' if w.isascii() else script}"
            w = w.casefold()
            forms[w] = form if forms.get(w, form) == form else None
    named = {w: f for w, f in forms.items() if f}
    return named, frozenset(named)


def _marked(text: str, latin: set[str]) -> str | None:
    """The pack form whose markers `text` holds most of (the first found on a tie), else None.
    `latin`: the lower-case Latin words of `text`."""
    marks, words = _marker_forms()
    if not text.isascii():
        latin = latin | set(WORD_RE.findall(text.casefold()))
    if latin.isdisjoint(words):
        return None
    found = [marks[w] for w in latin if w in marks]
    return max(found, key=found.count)


def form_of(text: str) -> str:
    """One of FORMS: the first script present (Devanagari, Malayalam, Han), else Latin. A text in
    Devanagari, in Latin letters that are neither Roman Hindi nor Roman Malayalam, or in another
    script, that holds a marker of a language pack reads as that language ("bn-roman", "mr-deva",
    "ta-taml"): not a form of `GATE`, so the model arm skips it."""
    for rx, form in ((_DEVA, "hi-deva"), (_MLYM, "ml-mlym"), (_HAN, "zh")):
        if rx.search(text):
            return (_marked(text, set()) or form) if form == "hi-deva" else form
    words = set(re.findall(r"[a-z]+", text.casefold()))
    if words & _HI_ROMAN:
        return "hi-roman"
    if words & _ML_ROMAN:
        return "ml-roman"
    return (
        "en"
        if text.isascii() and words.isdisjoint(_marker_forms()[1])
        else _marked(text, words) or "en"
    )


# ---- scoring ------------------------------------------------------------------------------


class _Onnx:
    """The pinned files as `backend(pairs) -> P(contradiction)` per (premise, hypothesis)."""

    def __init__(self, s: Spec) -> None:
        if state(s, deep=True) != "ready":  # a gone file, a bad hash: never load it
            raise VaultError("model_mismatch", MISMATCH)
        import onnxruntime as ort
        from tokenizers import Tokenizer

        d = _snap(s)
        self.tok = Tokenizer.from_file(str(d / s.tokenizer))
        pad = next(t for t in ("[PAD]", "<pad>") if self.tok.token_to_id(t) is not None)
        self.tok.enable_truncation(MAX_LEN)
        self.tok.enable_padding(pad_id=self.tok.token_to_id(pad), pad_token=pad)
        self.sess = ort.InferenceSession(
            str(d / s.model), semantic.session_options(THREADS), providers=["CPUExecutionProvider"]
        )  # never the GPU: it belongs to the local model
        self.want = {i.name for i in self.sess.get_inputs()}
        labels = json.loads((d / "config.json").read_text(encoding="utf-8"))["id2label"]
        self.contra = int(next(k for k, v in labels.items() if v == "contradiction"))

    def __call__(self, pairs: list[tuple[str, str]]) -> list[float]:
        import numpy as np

        out: list[float] = []
        for i in range(0, len(pairs), BATCH):
            enc = self.tok.encode_batch(pairs[i : i + BATCH])
            feeds = {
                "input_ids": [e.ids for e in enc],
                "attention_mask": [e.attention_mask for e in enc],
                "token_type_ids": [e.type_ids for e in enc],
            }
            logits = self.sess.run(
                None, {k: np.array(v, dtype=np.int64) for k, v in feeds.items() if k in self.want}
            )[0]
            e = np.exp(logits - logits.max(axis=1, keepdims=True))
            out += (e[:, self.contra] / e.sum(axis=1)).tolist()
        return out


class Model:
    """`model(pairs) -> list[bool]` for `night.nli.run`; `revision` joins its ledger `ext`.
    `backend`: tests pass a fake; else the session loads (and is hash-checked) on the first
    gated pair. `gate`: a form -> bool table, GATE when None (read at each call)."""

    def __init__(
        self,
        s: Spec,
        gate: dict[str, bool] | None = None,
        threshold: float = THRESHOLD,
        backend: Callable[[list[tuple[str, str]]], list[float]] | None = None,
    ) -> None:
        self.spec, self.revision, self.threshold = s, s.revision, threshold
        self._gate, self._fake = gate, backend
        self._backend = backend

    def score(self, pairs: list[tuple[str, str]]) -> list[float]:
        """The smaller of the two directions' contradiction probabilities."""
        if self._backend is None:
            self._backend = _Onnx(self.spec)
        fwd, back = self._backend(pairs), self._backend([(b, a) for a, b in pairs])
        return [min(x, y) for x, y in zip(fwd, back, strict=True)]

    def __call__(self, pairs: list[tuple[str, str]]) -> list[bool]:
        gate = GATE if self._gate is None else self._gate
        keep = [
            i for i, (a, b) in enumerate(pairs) if gate.get(form_of(a)) and gate.get(form_of(b))
        ]
        out = [False] * len(pairs)
        if keep:
            for i, p in zip(keep, self.score([pairs[i] for i in keep]), strict=True):
                out[i] = p >= self.threshold
        return out

    def close(self) -> None:
        """Drop the session (end of the tick); the next gated pair loads it again."""
        self._backend = self._fake


def lazy(edition: str | None = None, **kw) -> Model | None:
    """A `Model` of the edition's spec when its download is whole (a cheap look, nothing hashed
    or loaded), else None: Tier R alone."""
    s = spec(edition)
    return Model(s, **kw) if state(s) == "ready" else None
