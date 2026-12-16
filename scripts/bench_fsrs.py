"""S13: how well Keepfold's FSRS retrievability (`predicted_p`) forecasts public review logs,
by the open srs-benchmark's method.

Method, taken from github.com/open-spaced-repetition/srs-benchmark at commit
57c0b0700c8a63cc7b68ffb9c8270271db8fd021 (read-only; files `script.py`, `data_loader.py`,
`utils.py`, `evaluate.py`, `features/base.py`), the "without same-day reviews" setting (no
`--short`, the one behind the published 0.346 log loss):

- Data: `<DIR>/revlogs/user_id=<id>/*.parquet` of `open-spaced-repetition/anki-revlogs-10k`;
  columns read: `card_id`, `rating`, `elapsed_days`. `review_th` is the row order (1..N).
- Per user: sort by (card_id, review_th); drop ratings outside 1..4; drop reviews at position
  > 128 in their card (`2 * max_seq_len`); `delta_t = max(0, elapsed_days)`; drop reviews with
  `elapsed_days == 0` (same-day); label `y = rating > 1`; `rmse_bins_lapse` = earlier Again
  reviews of the card with `delta_t != 0`; `i` = 1 + reviews of the card with
  `elapsed_days > 0` before this one; drop the card-second-review outliers by first rating and
  `delta_t` (`_handle_outliers_and_continuity`), then every review after a gap in `i`; the
  evaluated rows are those with `delta_t > 0` (a card's first review is history, never
  scored); users with fewer than 6 such rows are skipped.
- Split: sklearn `TimeSeriesSplit(n_splits=5)` over those rows in `review_th` order: test size
  `n // 6`, the test folds are the last `5 * (n // 6)` rows (the first sixth is train only).
  The two untrained rows below need no training, so they score exactly those rows.
- Metrics per user (`utils.evaluate`): log loss (probabilities clipped at 1e-15), RMSE(bins)
  (bins of `delta_t`, `i`, lapses, sizes as weights), AUC (None, and left out of the mean, when
  a user has one class only). Added here, not in srs-benchmark: Brier. Per-user averaging as in
  `evaluate.py`: every user counts once (not weighted by reviews).
- Deviations: the 99% interval is mean +- 2.576 * sd / sqrt(users) (srs-benchmark uses a BCa
  bootstrap); the user set is a seeded sample, not all 10k users; `is_lapse` uses the integer
  `delta_t != 0` branch.

Rows:
1. `keepfold`: Keepfold as shipped. Steps a card with `levels._new_scheduler(levels.RETENTION)`
   (no learning steps, no fuzzing, default FSRS-6 parameters, the same as `levels._schedule`)
   and reads R with `levels._retrievability` before each review. `levels._schedule` itself
   replays a whole card per call (quadratic here) and takes Keepfold items, not public
   ratings; the rating map is the identity (Again/Hard/Good/Easy = 1..4), which
   `tests/test_bench_fsrs.py` pins against `levels._day_rating`. Review times are noon on
   the review day, as `levels._review_at`.
2. `fsrs6_default`: the `fsrs` package's `Scheduler(enable_fuzzing=False)` and
   `get_card_retrievability`, the package defaults (21 FSRS-6 parameters, not fitted).
3. Per-user optimised FSRS-6: SKIPPED. py-fsrs ships its optimiser only in the extra
   `fsrs[optimizer]`, which needs torch, pandas and tqdm (not in `uv.lock`; a heavy new
   dependency), so no row is run.
Rows 1 and 2 are expected to agree to float noise at whole-day intervals (the script prints
their largest difference): Keepfold ships default parameters. Published srs-benchmark FSRS-6
is fitted per user, so it should beat both rows.

Rerun (pyarrow only through `--with`, never a project dependency; at most 3 processes):

    uv run --with pyarrow python scripts/bench_fsrs.py \\
        --data path/to/anki-revlogs-10k --users 200 --seed 13

Read-only on the data; writes nothing but an optional `--json FILE` of per-user numbers.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

SPLITS = 5
MIN_ROWS = 6
MAX_I = 128  # srs-benchmark `max_seq_len` (64) * 2
EPS = 1e-15
ROWS = ("keepfold", "fsrs6_default")
PUBLISHED = {  # srs-benchmark README, FSRS-6, 21 parameters, without same-day reviews
    "LogLoss": "0.3460+-0.0042",
    "RMSE(bins)": "0.0653+-0.0011",
    "AUC": "0.7034+-0.0023",
}
EPOCH = datetime(2000, 1, 1, 12, tzinfo=UTC)


def prepare(card_ids, ratings, elapsed):
    """srs-benchmark preprocessing. Returns (history, scored) or None.
    history: per card, its kept reviews as (th, rating, delta_t, i, lapse) in time order;
    scored: the (card_index, row_index) of rows with delta_t > 0 sorted by review_th."""
    n = len(card_ids)
    order = sorted((k for k in range(n) if 1 <= ratings[k] <= 4), key=lambda k: (card_ids[k], k))
    cards: list[list[tuple]] = []  # rows: (th, rating, elapsed, delta_t)
    prev = None
    for k in order:
        if card_ids[k] != prev:
            cards.append([])
            prev = card_ids[k]
        if len(cards[-1]) < MAX_I:  # position > 128 dropped (before same-day removal)
            cards[-1].append((k + 1, ratings[k], elapsed[k], max(0, elapsed[k])))
    # same-day removal, then the label columns
    rows: list[list[list]] = []  # [th, rating, delta_t, i, lapse, first_rating]
    for card in cards:
        live = [x for x in card if x[2] != 0]
        out, lapses, gt0 = [], 0, 0
        for th, r, e, dt in live:
            gt0 += e > 0
            out.append([th, r, dt, gt0 + 1, lapses, live[0][1]])
            lapses += r == 1 and dt != 0
        rows.append(out)
    rows = _outliers(rows)
    if rows is None:
        return None
    history = [[tuple(r[:5]) for r in card] for card in rows]
    scored = sorted(
        ((c, j) for c, card in enumerate(history) for j, r in enumerate(card) if r[2] > 0),
        key=lambda cj: history[cj[0]][cj[1]][0],
    )
    return (history, scored) if len(scored) >= MIN_ROWS else None


def _rare_intervals(sub: list[tuple[int, int]], rows: list, first_rating: int) -> set[int]:
    """The `delta_t` values to drop among the second reviews `sub` of one first rating: the
    rarest ones, until 5 percent (at least 20 rows) are kept."""
    counts: dict[int, int] = {}
    for c, j in sub:
        counts[rows[c][j][2]] = counts.get(rows[c][j][2], 0) + 1
    threshold = max(len(sub) * 0.05, 20.0)
    removed: set[int] = set()
    taken = 0
    for dt, cnt in sorted(counts.items(), key=lambda kv: (kv[1], -kv[0])):
        if taken + cnt >= threshold:
            if cnt < 6 or dt > (365 if first_rating == 4 else 100):
                removed.add(dt)
                taken += cnt
        else:
            removed.add(dt)
            taken += cnt
    return removed


def _outliers(rows):
    """`_handle_outliers_and_continuity`: rows with i == 2 grouped by first rating drop the
    rarest `delta_t` values, then every row after a gap in `i` inside a card goes."""
    second = [(c, j) for c, card in enumerate(rows) for j, r in enumerate(card) if r[3] == 2]
    if not second:
        return None
    drop: set[tuple[int, int]] = set()
    kept_any = False
    for fr in (1, 2, 3, 4):
        sub = [(c, j) for c, j in second if rows[c][j][5] == fr]
        if not sub:
            continue
        removed = _rare_intervals(sub, rows, fr)
        drop |= {(c, j) for c, j in sub if rows[c][j][2] in removed}
        kept_any |= any(rows[c][j][2] not in removed for c, j in sub)
    if not kept_any:
        return None
    out = []
    for c, card in enumerate(rows):
        live = [r for j, r in enumerate(card) if (c, j) not in drop]
        cut = next((j for j in range(1, len(live)) if live[j][3] - live[j - 1][3] != 1), None)
        out.append(live if cut is None else live[:cut])
    return out


def test_rows(n: int) -> range:
    """sklearn TimeSeriesSplit(n_splits=5): the test folds together are the last 5*(n//6) rows."""
    return range(n - SPLITS * (n // (SPLITS + 1)), n)


def _noon(days: int) -> datetime:
    return EPOCH + timedelta(days=days)


def replay(history, scored, row: str) -> dict[tuple[int, int], float]:
    """R before each scored test row, from its card's kept history, for `row`."""
    from fsrs import Card, Rating, Scheduler

    from keepfold import levels

    if row == "keepfold":
        sched = levels._new_scheduler(levels.RETENTION)

        def read(card, now):
            return levels._retrievability(sched, card, now)
    else:
        sched = Scheduler(enable_fuzzing=False)

        def read(card, now):
            return sched.get_card_retrievability(card, now)

    wanted = {scored[k] for k in test_rows(len(scored))}
    out = {}
    for c, card in enumerate(history):
        if not any((c, j) in wanted for j in range(len(card))):
            continue
        state, day = Card(card_id=c), 0
        for j, (_, rating, dt, _, _) in enumerate(card):
            day += dt
            now = _noon(day)
            if (c, j) in wanted:
                out[(c, j)] = read(state, now)
            state, _ = sched.review_card(state, Rating(rating), now)
    return out


def log_loss(y, p):
    clipped = [min(max(q, EPS), 1 - EPS) for q in p]
    return -sum(math.log(q if t else 1 - q) for t, q in zip(y, clipped, strict=True)) / len(y)


def brier(y, p):
    return sum((q - t) ** 2 for t, q in zip(y, p, strict=True)) / len(y)


def auc(y, p):
    """Rank AUC, ties averaged (sklearn `roc_auc_score`); None with one class."""
    pos = sum(y)
    if pos in (0, len(y)):
        return None
    order = sorted(range(len(y)), key=lambda k: p[k])
    rank_sum, k = 0.0, 0
    while k < len(order):
        m = k
        while m + 1 < len(order) and p[order[m + 1]] == p[order[k]]:
            m += 1
        rank_sum += ((k + m) / 2 + 1) * sum(y[order[q]] for q in range(k, m + 1))
        k = m + 1
    return (rank_sum - pos * (pos + 1) / 2) / (pos * (len(y) - pos))


def rmse_bins(y, p, delta_t, i, lapse):
    """`utils.rmse_matrix`: group by binned (delta_t, i, lapses); weighted RMSE of group means."""
    bins: dict[tuple, list[float]] = {}
    for t, q, d, n, la in zip(y, p, delta_t, i, lapse, strict=True):
        key = (
            round(2.48 * 3.62 ** math.floor(math.log(max(d, 1e-6)) / math.log(3.62)), 2),
            round(1.99 * 1.89 ** math.floor(math.log(n) / math.log(1.89)), 0),
            round(1.65 * 1.73 ** math.floor(math.log(la) / math.log(1.73)), 0) if la else 0,
        )
        b = bins.setdefault(key, [0.0, 0.0, 0])
        b[0] += t
        b[1] += q
        b[2] += 1
    total = sum(b[2] for b in bins.values())
    return math.sqrt(sum((b[0] / b[2] - b[1] / b[2]) ** 2 * b[2] for b in bins.values()) / total)


def metrics(y, p, delta_t, i, lapse) -> dict:
    return {
        "LogLoss": log_loss(y, p),
        "Brier": brier(y, p),
        "RMSE(bins)": rmse_bins(y, p, delta_t, i, lapse),
        "AUC": auc(y, p),
    }


def run_user(card_ids, ratings, elapsed) -> dict | None:
    """Both rows for one user's raw columns; None when srs-benchmark would skip the user."""
    got = prepare(card_ids, ratings, elapsed)
    if got is None:
        return None
    history, scored = got
    keys = [scored[k] for k in test_rows(len(scored))]
    cols = [history[c][j] for c, j in keys]
    y = [int(r[1] > 1) for r in cols]
    res = {"size": len(keys)}
    preds = {}
    for row in ROWS:
        preds[row] = replay(history, scored, row)
        res[row] = metrics(
            y,
            [preds[row][k] for k in keys],
            [r[2] for r in cols],
            [r[3] for r in cols],
            [r[4] for r in cols],
        )
    res["max_diff"] = max(abs(preds[ROWS[0]][k] - preds[ROWS[1]][k]) for k in keys)
    return res


def _load(args):
    import pyarrow.parquet as pq

    data, uid = args
    t = pq.read_table(
        Path(data) / "revlogs" / f"user_id={uid}", columns=["card_id", "rating", "elapsed_days"]
    )
    res = run_user(*(t.column(c).to_pylist() for c in ("card_id", "rating", "elapsed_days")))
    return uid, res


def users(data: Path, count: int, seed: int) -> list[int]:
    ids = sorted(
        int(d.name.split("=", 1)[1])
        for d in (data / "revlogs").iterdir()
        if d.is_dir() and d.name.startswith("user_id=")
    )
    return sorted(random.Random(seed).sample(ids, min(count, len(ids))))


def mean_ci(values):
    """Mean and 99% half-width (normal approximation), users counted once each."""
    v = [x for x in values if x is not None]
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else 0.0
    return m, 2.576 * sd / math.sqrt(len(v))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True, help="dir holding revlogs/user_id=*/")
    ap.add_argument("--users", type=int, default=200)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--workers", type=int, default=3, help="processes, capped at 3")
    ap.add_argument("--json", type=Path, help="write per-user numbers here")
    a = ap.parse_args(argv)
    ids = users(a.data, a.users, a.seed)
    with ProcessPoolExecutor(max_workers=max(1, min(a.workers, 3))) as pool:
        done = dict(pool.map(_load, [(str(a.data), u) for u in ids], chunksize=1))
    ok = {u: r for u, r in done.items() if r}
    print(
        f"users asked {len(ids)} (seed {a.seed}), scored {len(ok)}, "
        f"test reviews {sum(r['size'] for r in ok.values())}"
    )
    print("| Row | Log Loss | Brier | RMSE(bins) | AUC |\n| --- | --- | --- | --- | --- |")
    for row in ROWS:
        cells = [
            f"{m:.4f}+-{h:.4f}"
            for k in ("LogLoss", "Brier", "RMSE(bins)", "AUC")
            for m, h in [mean_ci([r[row][k] for r in ok.values()])]
        ]
        print(f"| {row} | " + " | ".join(cells) + " |")
    print(
        "| srs-benchmark FSRS-6 (published) | "
        + PUBLISHED["LogLoss"]
        + " | n/a | "
        + PUBLISHED["RMSE(bins)"]
        + " | "
        + PUBLISHED["AUC"]
        + " |"
    )
    print(
        "Published row: FSRS-6 fitted per user, all ~10k users, without same-day reviews, "
        "BCa 99% interval; ours: defaults, a seeded sample, normal 99% interval; per-user "
        "optimised row skipped (needs torch)."
    )
    print(f"largest |p keepfold - p fsrs6_default|: {max(r['max_diff'] for r in ok.values()):.2e}")
    if a.json:
        a.json.write_text(json.dumps(ok), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
