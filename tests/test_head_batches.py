"""Chunk-0 batches are length-sorted inside a window: same pages, same vectors, less padding."""

import numpy as np

from keepfold.semantic import vector_fill


def _texts(n=100):
    rng = np.random.default_rng(0)
    return {f"p{i}": "w" * int(rng.integers(1, 1500)) for i in range(n)}


def _pad_cost(batches):
    return sum(len(b) * max(len(t) for t in b) for b in batches)


def test_every_page_once_with_its_own_text_and_batch_cap():
    texts = _texts()
    got = list(vector_fill._head_batches(list(texts), texts.get, 8, 64))
    ids = [i for b, _ in got for i in b]
    assert sorted(ids) == sorted(texts) and len(ids) == len(set(ids))
    assert all(len(b) <= 8 and [texts[i] for i in b] == t for b, t in got)


def test_window_order_kept_and_padding_drops():
    texts = _texts()
    todo = list(texts)
    got = list(vector_fill._head_batches(todo, texts.get, 8, 64))
    first = {i for b, _ in got[:8] for i in b}
    assert first == set(todo[:64])  # the first window is done before the second starts
    plain = [[texts[i] for i in todo[s : s + 8]] for s in range(0, len(todo), 8)]
    assert _pad_cost([t for _, t in got]) < _pad_cost(plain)


def test_vectors_equal_to_unsorted_per_text_embed():
    texts = _texts(40)
    embed = lambda ts: np.array([[len(t), sum(map(ord, t[:3]))] for t in ts], np.float32)  # noqa: E731
    by_id = {}
    for b, t in vector_fill._head_batches(list(texts), texts.get, 8, 64):
        by_id.update(zip(b, embed(t), strict=True))
    want = embed([texts[i] for i in texts])
    assert all(np.array_equal(by_id[i], want[k]) for k, i in enumerate(texts))


def test_window_of_one_batch_keeps_priority_order():
    texts = _texts(20)
    got = [i for b, _ in vector_fill._head_batches(list(texts), texts.get, 8, 8) for i in b]
    assert got == list(texts)
