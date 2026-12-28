"""Today's 5: AI-app use breaks ties inside the contradiction-pair tier only."""

from types import SimpleNamespace

from keepfold.review import board, repeats


def _pair(key: str, a: str, b: str) -> dict:
    return {"key": key, "left": {"id": a}, "right": {"id": b}}


def _order(monkeypatch, pairs, use, contra=()):
    monkeypatch.setattr(repeats, "use", lambda *a, **k: {c: {"n": n} for c, n in use.items()})
    monkeypatch.setattr(board.producers, "answered_today", lambda *a: 0)
    ctx = SimpleNamespace(rows=[], events=[], vault=None, today="2026-12-28", known={})
    boards = {
        "unsafe": [],
        "outside": [],
        "stale": [],
        "pending": [],
        "rules": [],
        "contra": list(contra),
        "conflicts": pairs,
    }
    cards, _ = board._today_cards(ctx, boards)
    return [c["key"] for c in cards]


def test_more_used_pair_first_equal_keeps_order(monkeypatch):
    pairs = [_pair("p1", "a", "b"), _pair("p2", "c", "d"), _pair("p3", "e", "f")]
    assert _order(monkeypatch, pairs, {"c": 3, "d": 1}) == ["p2", "p1", "p3"]
    assert _order(monkeypatch, pairs, {}) == ["p1", "p2", "p3"]


def test_tier_order_is_unchanged(monkeypatch):
    pairs = [_pair("p1", "a", "b"), _pair("p2", "c", "d")]
    contra = [{"key": "k1"}]
    assert _order(monkeypatch, pairs, {"c": 9}, contra) == ["p2", "p1", "k1"]
