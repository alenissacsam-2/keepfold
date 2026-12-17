"""scripts/bench_fsrs.py on a hand-made revlog (columns card_id, rating, elapsed_days as the
anki-revlogs-10k parquet ships them): the metrics against hand-computed numbers, the same-day
and outlier filters, the split, and the replay of both rows."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest
from fsrs import Card, Rating

from keepfold import levels

_spec = importlib.util.spec_from_file_location(
    "bench_fsrs", Path(__file__).resolve().parents[1] / "scripts" / "bench_fsrs.py"
)
bf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bf)

CARDS = 30  # >= 20 second reviews per first rating, or srs-benchmark drops them all as outliers


def revlog():
    """30 cards of 5 reviews each: ratings 3,3,3,3,1; elapsed -1 (new), 1, 2, 0 (same day), 3."""
    ids, ratings, elapsed = [], [], []
    for c in range(1, CARDS + 1):
        ids += [c] * 5
        ratings += [3, 3, 3, 3, 1]
        elapsed += [-1, 1, 2, 0, 3]
    return ids, ratings, elapsed


def test_log_loss_and_brier_by_hand():
    y, p = [1, 0], [0.8, 0.4]
    assert bf.log_loss(y, p) == pytest.approx(-(math.log(0.8) + math.log(0.6)) / 2)
    assert bf.log_loss(y, p) == pytest.approx(0.366985, abs=1e-6)
    assert bf.brier(y, p) == pytest.approx((0.04 + 0.16) / 2)


def test_rmse_bins_by_hand():
    # same bin: means y 0.5, p 0.6 -> 0.1
    assert bf.rmse_bins([1, 0], [0.8, 0.4], [1, 1], [2, 2], [0, 0]) == pytest.approx(0.1)
    # delta_t 1 and 10 fall in different bins: (2*0.1^2 + 1*0.5^2) / 3 = 0.09 -> 0.3
    got = bf.rmse_bins([1, 0, 1], [0.9, 0.3, 0.5], [1, 1, 10], [2, 2, 2], [0, 0, 0])
    assert got == pytest.approx(0.3)


def test_auc_with_ties_and_one_class():
    assert bf.auc([1, 0], [0.8, 0.4]) == 1.0
    assert bf.auc([1, 0], [0.5, 0.5]) == 0.5
    assert bf.auc([1, 0, 1, 0], [0.9, 0.2, 0.3, 0.4]) == pytest.approx(0.75)
    assert bf.auc([1, 1], [0.5, 0.6]) is None


def test_prepare_drops_same_day_and_labels():
    history, scored = bf.prepare(*revlog())
    assert len(history) == CARDS and len(scored) == 3 * CARDS
    # first review is history (delta_t 0), the same-day review (elapsed 0) is gone
    assert [(r[1], r[2], r[3], r[4]) for r in history[0]] == [
        (3, 0, 1, 0),
        (3, 1, 2, 0),
        (3, 2, 3, 0),
        (1, 3, 4, 0),
    ]
    assert [history[c][j][0] for c, j in scored] == sorted(history[c][j][0] for c, j in scored)


def test_prepare_skips_a_user_with_too_few_or_outlier_rows():
    assert bf.prepare([1, 1, 1], [3, 3, 3], [-1, 1, 1]) is None  # 2 scored rows, no cards at 20
    ids, ratings, elapsed = revlog()
    ids, ratings, elapsed = ids[:25], ratings[:25], elapsed[:25]  # 5 cards: second reviews < 20
    assert bf.prepare(ids, ratings, elapsed) is None


def test_invalid_ratings_are_dropped():
    ids, ratings, elapsed = revlog()
    ratings[1] = 0  # card 1's second review is not a review
    history, _ = bf.prepare(ids, ratings, elapsed)
    # its next review (2 days) is now the card's second: a rare delta_t, so the outlier rule
    # drops it and, with it, the rest of the card (non-continuous rows)
    assert len(history[0]) == 1 and len(history[1]) == 4


def test_split_is_the_last_five_sixths_tail():
    assert list(bf.test_rows(90)) == list(range(15, 90))
    assert list(bf.test_rows(7)) == list(range(2, 7))  # n // 6 = 1 -> last 5 rows


def test_replay_matches_the_forgetting_curve_and_both_rows_agree():
    history, scored = bf.prepare(*revlog())
    keep = bf.replay(history, scored, "keepfold")
    default = bf.replay(history, scored, "fsrs6_default")
    assert keep.keys() == default.keys() and len(keep) == 75
    decay = -0.1542
    first = scored[15]  # card 6, its second review: one day after a Good (initial stability w[2])
    assert history[first[0]][first[1]][2] == 1
    s0 = 2.3065
    expect = (1 + (0.9 ** (1 / decay) - 1) * 1 / s0) ** decay
    assert keep[first] == pytest.approx(expect, abs=1e-6)
    assert all(abs(keep[k] - default[k]) < 1e-9 for k in keep)


def test_run_user_end_to_end():
    res = bf.run_user(*revlog())
    assert res["size"] == 75 and res["max_diff"] < 1e-9
    for row in bf.ROWS:
        m = res[row]
        assert 0 < m["LogLoss"] < 5 and 0 <= m["Brier"] <= 1 and m["RMSE(bins)"] >= 0


def test_rating_map_is_the_identity():
    """The script feeds public ratings 1..4 straight in; Keepfold's own day rating of one cold
    item per verdict gives the same four ratings."""

    def day(verdict, hints=0, confidence=None):
        item = levels._Item(
            ev={"day": "2026-01-02"},
            concept="c",
            verdict=verdict,
            hints=hints,
            confidence=confidence,
        )
        return levels._day_rating([item], Card(card_id=1))

    assert day("wrong") == Rating.Again
    assert day("partial") == Rating.Hard
    assert day("correct") == Rating.Good
    assert day("correct", confidence=4) == Rating.Easy


def test_parquet_loader(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    ids, ratings, elapsed = revlog()
    for uid in (1, 2):
        d = tmp_path / "revlogs" / f"user_id={uid}"
        d.mkdir(parents=True)
        pq.write_table(
            pa.table({"card_id": ids, "rating": ratings, "elapsed_days": elapsed}),
            d / "data.parquet",
        )
    assert bf.users(tmp_path, 5, 13) == [1, 2]
    uid, res = bf._load((str(tmp_path), 1))
    assert uid == 1 and res["size"] == 75
