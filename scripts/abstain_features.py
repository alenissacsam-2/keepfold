"""The abstention study's features beyond tier 0, as pure functions (no index, no model call):

- query performance prediction (`qpp`): the shape of the page-score list of one question;
- passage entity cover (`passage_features`): do the question's names, numbers and dates (or, with
  none, its content words) sit together in one window of a top hit's chunk, exactly or by the same
  phonetic skeleton (so a romanised word meets its script spelling);
- the embedding residual (`v_perp`, `eras`): how much of the question's vector lies outside the
  span of the top chunks, with and without its missing words.

scripts/bench_abstain.py calls them per question and writes the numbers into its rows;
scripts/abstain_fit.py fits gates over them. The definitions are fixed in
docs/benchmarks/prereg/E-ABS.md; change them only with a new pre-registration.
"""

from __future__ import annotations

import functools
import math
import re
from bisect import bisect_left
from collections import defaultdict

import numpy as np

from keepfold import translit
from keepfold.textnorm import WORD_RE, normalize_for_search

WINDOW, STRIDE = 300, 100  # characters: a window of the chunk, and where the next one starts
SKELETON_MIN = 3  # a shorter skeleton meets too many words
ERAS_MIN_WORDS = 4  # the residual is read only for a question this long that has a gap
SENTENCE_END = re.compile(r"[.!?]")


@functools.lru_cache(maxsize=1 << 18)
def skeleton(token: str) -> str:
    """The phonetic skeleton of one token, "" when it is too short to meet words by sound."""
    s = translit.skeleton(token)
    return s if len(s) >= SKELETON_MIN else ""


# --- query performance prediction -------------------------------------------------------------


def qpp(scores: list[float], n_words: int) -> dict[str, float | None]:
    """The five score-shape numbers of the page hits `scores` (best first, up to 50):
    nqc_10, smv_10 and pot_margin read the top 10 (or fewer, from 2 hits); wig_10 and med_mad_z
    compare the top with the rest of the pool and need 11 or more hits."""
    out: dict[str, float | None] = dict.fromkeys(
        ("nqc_10", "wig_10", "smv_10", "pot_margin", "med_mad_z")
    )
    top = np.array(scores[:10], dtype=float)
    if len(top) < 2 or top.min() <= 0:
        return out
    mean = float(top.mean())
    out["nqc_10"] = float(top.std()) / mean
    logs = np.log(top)
    out["smv_10"] = float(np.mean(top * np.abs(logs - logs.mean()))) / mean
    out["pot_margin"] = float((top[0] - top[1]) / top[0])
    if len(scores) >= 11:
        pool = np.array(scores[:50], dtype=float)
        out["wig_10"] = (mean - float(pool[10:].mean())) / math.sqrt(max(n_words, 1))
        mad = float(np.median(np.abs(pool - np.median(pool))))
        out["med_mad_z"] = float((pool[0] - np.median(pool)) / (1.4826 * mad + 1e-9))
    return out


# --- passage entity cover ---------------------------------------------------------------------


def query_spans(
    query: str,
    content: set[str],
    frame: frozenset[str],
    calendar: frozenset[str],
    fallback: list[str],
) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]]]:
    """(all spans, name spans) of `query`. A span is each run of capitalised tokens that does not
    start a sentence, is one of the query's `content` words (`query_words._words`: no stop word)
    and no `frame` word (a name), each token holding a digit (a number) and each `calendar` word (a
    date). With none of the three, every one of `fallback` (3+ letters) is a span, which is how a
    caseless script or a lowercase romanised question is read."""
    norm = normalize_for_search(query)
    spans: list[tuple[str, ...]] = []
    names: list[tuple[str, ...]] = []
    run: list[str] = []
    end, seen = 0, False
    for m in WORD_RE.finditer(norm):
        tok = m.group(0)
        low = tok.lower()
        opens = not seen or bool(SENTENCE_END.search(norm[end : m.start()]))
        seen, end = True, m.end()
        if any(c.isdigit() for c in low) or low in calendar:
            _close(run, spans, names)
            spans.append((low,))
        elif tok[0].isupper() and not opens and low in content and low not in frame:
            run.append(low)
        else:
            _close(run, spans, names)
    _close(run, spans, names)
    spans = list(dict.fromkeys(spans))
    if not spans:
        spans = [(w,) for w in dict.fromkeys(fallback) if len(w) >= 3]
    return spans, list(dict.fromkeys(names))


def _close(run: list[str], spans: list, names: list) -> None:
    """End the name run being read: it becomes a name span (and is cleared)."""
    if run:
        spans.append(tuple(run))
        names.append(tuple(run))
        run.clear()


class Chunk:
    """The tokens of one chunk with their character positions, by token and (built on first use)
    by skeleton."""

    def __init__(self, text: str):
        norm = normalize_for_search(text.lower())
        self.length = len(norm)
        self.by_token: dict[str, list[int]] = defaultdict(list)
        for m in WORD_RE.finditer(norm):
            self.by_token[m.group()].append(m.start())
        self._by_skeleton: dict[str, list[int]] | None = None
        self._where: dict[str, list[int]] = {}

    def positions(self, word: str) -> list[int]:
        """Where `word` occurs, exactly or by skeleton, sorted."""
        if (found := self._where.get(word)) is None:
            if self._by_skeleton is None:
                self._by_skeleton = defaultdict(list)
                for tok, at in self.by_token.items():
                    if s := skeleton(tok):
                        self._by_skeleton[s].extend(at)
            found = set(self.by_token.get(word, ()))
            if s := skeleton(word):
                found.update(self._by_skeleton.get(s, ()))
            found = self._where[word] = sorted(found)
        return found

    def holds(self, span: tuple[str, ...]) -> bool:
        """Whether every token of `span` occurs somewhere in the chunk."""
        return all(self.positions(w) for w in span)

    def best_window(self, spans: list[tuple[str, ...]]) -> int:
        """The most spans one WINDOW-character window holds in full (every token of the span in
        the same window); windows start every STRIDE characters."""
        where = [[self.positions(w) for w in span] for span in spans]
        if not any(all(p) for p in where):
            return 0
        best = 0
        for start in range(0, max(self.length, 1), STRIDE):
            stop = start + WINDOW
            got = sum(
                all((i := bisect_left(p, start)) < len(p) and p[i] < stop for p in span)
                for span in where
            )
            best = max(best, got)
        return best


def passage_features(
    spans: list[tuple[str, ...]],
    names: list[tuple[str, ...]],
    rare: list[str],
    texts: list[str],
) -> dict[str, float | None]:
    """pent_cover, pent_rare and pent_missing_name over the chunk `texts` of the top hits (see the
    pre-registration): the best share of spans, and of rare terms, in one window of one chunk, and
    1 when a name span is in none of the chunks."""
    chunks = [Chunk(t) for t in texts]
    out: dict[str, float | None] = dict.fromkeys(("pent_cover", "pent_rare"))
    if not chunks:
        return {**out, "pent_missing_name": None}
    if spans:
        out["pent_cover"] = max(c.best_window(spans) for c in chunks) / len(spans)
    if rare:
        singles = [(w,) for w in rare]
        out["pent_rare"] = max(c.best_window(singles) for c in chunks) / len(rare)
    out["pent_missing_name"] = float(any(not any(c.holds(n) for c in chunks) for n in names))
    return out


# --- the embedding residual -------------------------------------------------------------------


def v_perp(u: np.ndarray, chunks: np.ndarray) -> float:
    """The length of the part of the unit vector `u` that lies outside the span of the rows of
    `chunks` (their directions; a duplicate or near-duplicate row adds nothing)."""
    basis, s, _ = np.linalg.svd(chunks.T, full_matrices=False)
    basis = basis[:, s > 1e-6 * max(float(s.max()), 1e-12)]
    return float(np.linalg.norm(u - basis @ (basis.T @ u)))


def eras(query_vec: np.ndarray, masked_vec: np.ndarray, chunks: np.ndarray) -> float:
    """v_perp of the query minus v_perp of the query without its missing words: how much the
    missing words add to what the top chunks cannot explain."""
    return v_perp(query_vec, chunks) - v_perp(masked_vec, chunks)
