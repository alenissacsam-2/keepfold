"""Per-model fusion weights and cosine floors for `recall`.

`fusion(embed)` is the `Fusion` row of an embedding model: the cosine under which a page is not
similar at all, the weights of the cosine and keyword arms, and the factor for imported chats.
The numbers were fitted on `scripts/bench_search.py`."""

from __future__ import annotations

from typing import NamedTuple

from keepfold.textnorm import mostly_non_latin

from . import embedder, presets

__all__ = [
    "RRF_K",
    "W_PHON",
    "Fusion",
    "FUSION",
    "DEFAULT_FUSION",
    "_model_name",
    "fusion",
    "min_cos",
    "gate_cuts",
    "cosine_counts",
    "MIN_KW_COVER",
]

RRF_K = 60

W_PHON = 0.6  # the phonetic arm's weight, as a share of the keyword arm's (w_kw)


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
    None: words alone. `peak` and `fam`: the cuts of `familiarity.gate`, the best page's cosine
    minus the fifth's under which no page stands out, and the best cosine under which the brain
    has little on the subject; None (a model not measured): no gate."""

    floor: float
    w_cos: float
    w_kw: float
    chat: float
    english: bool = False
    low: float | None = None
    update: float | None = None
    rests: float | None = None
    peak: float | None = None
    fam: float | None = None


# Per-model fusion weights, on scripts/bench_search.py (fitted on its even-numbered questions,
# the odd ones held out). Only the floor differs per model: w_cos 0.4-0.7 fitted within 0.01
# on both, so the weights stay 0.7/0.3. bge-small: with the query prefix it scores unrelated pages
# ~0.45-0.56 and real matches >= 0.7 (a real vault); 0.62 is the quantile where the same share of
# (page, query) pairs passes as heads did at 0.6 (3.6%, 30 queries on a 5,214-page vault), and the
# bench's English zero-hit questions need it (at 0.58 one of them gets a hit). EmbeddingGemma 2 sits
# higher (unrelated ~0.52-0.62, answers ~0.63-0.86): 0.66. Chat pages x0.8, not 0.6: the old weight
# cost 0.03-0.04 nDCG@10 on both models; 1.0 scored higher still, but the made-up fixture often has
# the chat as the answer, so they keep a light down-rank. Measured on the search benchmark
# (`scripts/bench_search.py`), same fit split, the 38 held-out questions read only after choosing:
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
# `peak` and `fam` (22 Dec, `familiarity.signals`: the best and fifth-best cosine over the pages
# that are not chats or hubs, the first message of 400 sampled chats against a 6,354-page vault
# copy, the chat itself left out): bge-small's best cosine is under 0.585 for the lowest 15% of
# them, and a chat with no topic hub was 3.2 times as likely there as above it (H Experiment 3 found
# the same cut, 0.585, on title and summary alone); `peak` 0.0153 is the lowest 20% of the best
# minus the fifth (Experiment 3: 0.0209). EmbeddingGemma 2 is not measured: no gate.
# `rests` (6 Dec, each changed me/profile or me/goals line of the lifecycle worlds, and the goal
# lines naming what it dropped, against every plan's "title: summary"): bge-small puts plans that
# do not rest on the line at most 0.59 (the anti-trap "Clinical skills revision" against the
# dropped NCLEX goal), the ones that do 0.62-0.72; with review.MARGIN only the top plan of a line
# can pass. EmbeddingGemma 2 is not measured: words alone.
FUSION = {
    "BAAI/bge-small-en-v1.5": Fusion(
        floor=0.62,
        w_cos=0.7,
        w_kw=0.3,
        chat=0.8,
        english=True,
        low=0.56,
        update=0.72,
        rests=0.62,
        peak=0.0153,
        fam=0.585,
    ),
    "onnx-community/embeddinggemma-2-ONNX": Fusion(
        floor=0.66, w_cos=0.7, w_kw=0.3, chat=0.9, update=0.81
    ),
}
DEFAULT_FUSION = Fusion(floor=0.62, w_cos=0.7, w_kw=0.3, chat=0.8)  # a model not measured


def _model_name() -> str:
    """The model this process embeds with, the key of FUSION: the loaded embedder's
    (`load_embedder`), else the fast preset's. Tests and the bench replace it."""
    m = getattr(embedder._embedder, "model", None)
    return m if isinstance(m, str) else presets.MODEL


def fusion(embed=None) -> Fusion:
    """The FUSION entry of `embed`'s model (a real embedder carries `model`), else of
    `_model_name()`; DEFAULT_FUSION for a model it does not list."""
    m = getattr(embed, "model", None)
    return FUSION.get(m if isinstance(m, str) else _model_name(), DEFAULT_FUSION)


def min_cos(embed=None) -> float:
    """The model's cosine floor (`fusion`): under it a page is not similar to the query."""
    return fusion(embed).floor


def gate_cuts(embed) -> tuple[float, float] | None:
    """(`peak`, `fam`) of the embedder's model, or None for a model not measured and for an
    embedder that names no model (a test's: its cosines mean nothing to a cut)."""
    row = FUSION.get(getattr(embed, "model", None))
    return (row.peak, row.fam) if row and row.peak is not None and row.fam is not None else None


def cosine_counts(text: str, embed=None) -> bool:
    """Whether the model's cosine (`fusion`) means anything for `text`: not for a question mostly
    in a non-Latin script under an English-only model (bge-small), which recall then ranks by
    its keyword and phonetic arms alone."""
    return not (fusion(embed).english and mostly_non_latin(text))


MIN_KW_COVER = 0.5  # under the floor, a keyword hit must match this share of the query's terms
